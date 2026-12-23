"""Comprehensive Phase 3 tests for models, hotel tools, REST APIs, and Gemini function calling."""

from collections.abc import Generator
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from google.genai import types
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.agent import ReceptionistAgent
from app.api.routes import get_receptionist_agent
from app.config import Settings
from app.database import get_db, init_db, seed_rooms
from app.main import app
from app.models import Booking, GuestRequest, Room
from app.tools import ConflictToolError, create_booking_record


@pytest.fixture()
def isolated_db(tmp_path: Path) -> Generator[tuple[sessionmaker[Session], TestClient], None, None]:
    """Provide an isolated seeded SQLite DB and FastAPI TestClient wired to it."""
    db_file = tmp_path / "isolated_hotel.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    init_db(engine, seed=True)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def _override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield session_factory, client
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _future(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


def _make_settings() -> Settings:
    return Settings(
        gemini_api_key="test-dummy-key",
        llm_model="gemini-2.5-flash",
        chat_history_limit=20,
        max_chat_sessions=10,
        gemini_timeout_seconds=5.0,
        gemini_max_retries=0,
    )


def _fc_response(name: str, args: dict[str, object]) -> SimpleNamespace:
    fc = types.FunctionCall(name=name, args=args)
    content = types.Content(role="model", parts=[types.Part(function_call=fc)])
    return SimpleNamespace(
        function_calls=[fc],
        candidates=[SimpleNamespace(content=content)],
        text=None,
    )


def _text_response(text: str) -> SimpleNamespace:
    return SimpleNamespace(
        function_calls=None,
        candidates=[
            SimpleNamespace(
                content=types.Content(
                    role="model",
                    parts=[types.Part.from_text(text=text)],
                )
            )
        ],
        text=text,
    )


def test_seed_data_and_room_listing(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    session_factory, client = isolated_db

    # Reseeding must be idempotent.
    with session_factory() as db:
        added = seed_rooms(db)
        assert added == 0

    res = client.get("/api/rooms")
    assert res.status_code == 200
    body = res.json()
    assert body["count"] >= 10
    assert body["count"] == 12
    room_types = {r["room_type"] for r in body["rooms"]}
    assert room_types == {"Standard", "Deluxe", "Suite"}

    deluxe_res = client.get("/api/rooms", params={"room_type": "deluxe"})
    assert deluxe_res.status_code == 200
    assert all(r["room_type"] == "Deluxe" for r in deluxe_res.json()["rooms"])

    bad_type = client.get("/api/rooms", params={"room_type": "Presidential"})
    assert bad_type.status_code == 400


def test_room_pricing_endpoint_uses_database_rates(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    _sf, client = isolated_db
    check_in = _future(10)
    check_out = _future(13)  # 3 nights

    res = client.get(
        "/api/rooms/pricing",
        params={"room_type": "Deluxe", "check_in": check_in, "check_out": check_out},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["room_type"] == "Deluxe"
    assert body["nights"] == 3
    assert body["currency"] == "USD"
    assert body["min_price_per_night"] == 210.0
    assert body["min_total_price"] == 630.0
    assert len(body["options"]) == 4
    for opt in body["options"]:
        assert opt["total_price"] == round(opt["price_per_night"] * 3, 2)


def test_availability_capacity_and_overlap_filtering(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    session_factory, client = isolated_db

    # Find a Deluxe room with capacity 2 (room 201).
    with session_factory() as db:
        room_201 = db.scalar(select(Room).where(Room.room_number == "201"))
        room_202 = db.scalar(select(Room).where(Room.room_number == "202"))
        assert room_201 is not None and room_202 is not None
        room_202.status = "maintenance"
        db.commit()
        room_201_id = room_201.id
        room_202_id = room_202.id

    # Capacity 4 should exclude 2-guest rooms.
    cap_res = client.get(
        "/api/rooms/availability",
        params={
            "check_in": _future(20),
            "check_out": _future(22),
            "number_of_guests": 4,
        },
    )
    assert cap_res.status_code == 200
    assert all(r["capacity"] >= 4 for r in cap_res.json()["available_rooms"])
    assert room_201_id not in {r["id"] for r in cap_res.json()["available_rooms"]}

    # Book room 201 for days 20..24.
    book_res = client.post(
        "/api/bookings",
        json={
            "guest_name": "Dhara Patel",
            "guest_email": "dhara@example.com",
            "guest_phone": "+1 555 010 2020",
            "room_id": room_201_id,
            "check_in": _future(20),
            "check_out": _future(24),
            "number_of_guests": 2,
        },
    )
    assert book_res.status_code == 201

    # Partial overlap (22..26) excludes both booked 201 and maintenance 202.
    overlap_res = client.get(
        "/api/rooms/availability",
        params={
            "check_in": _future(22),
            "check_out": _future(26),
            "number_of_guests": 2,
            "room_type": "Deluxe",
        },
    )
    assert overlap_res.status_code == 200
    ids = {r["id"] for r in overlap_res.json()["available_rooms"]}
    assert room_201_id not in ids
    assert room_202_id not in ids

    # Back-to-back stay starting on check-out date (24..26) IS allowed.
    adj_res = client.get(
        "/api/rooms/availability",
        params={
            "check_in": _future(24),
            "check_out": _future(26),
            "number_of_guests": 2,
            "room_type": "Deluxe",
        },
    )
    assert adj_res.status_code == 200
    assert room_201_id in {r["id"] for r in adj_res.json()["available_rooms"]}

    # Cancelled booking does NOT block availability.
    with session_factory() as db:
        booking = db.scalar(select(Booking).where(Booking.room_id == room_201_id))
        assert booking is not None
        booking.booking_status = "cancelled"
        db.commit()

    after_cancel = client.get(
        "/api/rooms/availability",
        params={
            "check_in": _future(20),
            "check_out": _future(24),
            "number_of_guests": 2,
            "room_type": "Deluxe",
        },
    )
    assert after_cancel.status_code == 200
    assert room_201_id in {r["id"] for r in after_cancel.json()["available_rooms"]}


def test_booking_lifecycle_and_reference_retrieval(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    session_factory, client = isolated_db
    with session_factory() as db:
        room = db.scalar(select(Room).where(Room.room_number == "201"))
        assert room is not None
        room_id = room.id
        expected_total = float(Decimal(room.price_per_night) * 2)

    create_res = client.post(
        "/api/bookings",
        json={
            "guest_name": "Dhara",
            "guest_email": "dhara@example.com",
            "guest_phone": "9876543210",
            "room_id": room_id,
            "check_in": _future(3),
            "check_out": _future(5),
            "number_of_guests": 2,
            "total_price": 1.00,  # Must be ignored by backend schema/logic.
        },
    )
    assert create_res.status_code == 201
    created = create_res.json()
    assert created["booking_reference"].startswith("GHR-")
    assert created["booking_status"] == "confirmed"
    assert created["room_type"] == "Deluxe"
    assert created["room_number"] == "201"
    assert created["nights"] == 2
    assert created["total_price"] == expected_total
    assert "dhara@example.com" not in str(created)
    assert "9876543210" not in str(created)

    # Retrieve by booking reference (case-insensitive).
    lookup_res = client.get(f"/api/bookings/{created['booking_reference'].lower()}")
    assert lookup_res.status_code == 200
    assert lookup_res.json()["booking_reference"] == created["booking_reference"]
    assert lookup_res.json()["masked_email"] == "d***@example.com"

    # Non-existent reference returns 404.
    missing_res = client.get("/api/bookings/GHR-DOESNOTEX")
    assert missing_res.status_code == 404


def test_duplicate_and_concurrent_booking_prevention(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    session_factory, client = isolated_db
    with session_factory() as db:
        room = db.scalar(select(Room).where(Room.room_number == "301"))
        assert room is not None
        room_id = room.id

    check_in = _future(15)
    check_out = _future(18)

    # Sequential duplicate/overlap check via API.
    first = client.post(
        "/api/bookings",
        json={
            "guest_name": "Alice",
            "guest_email": "alice@example.com",
            "room_id": room_id,
            "check_in": check_in,
            "check_out": check_out,
            "number_of_guests": 2,
        },
    )
    assert first.status_code == 201

    dup = client.post(
        "/api/bookings",
        json={
            "guest_name": "Bob",
            "guest_email": "bob@example.com",
            "room_id": room_id,
            "check_in": _future(16),
            "check_out": _future(19),
            "number_of_guests": 2,
        },
    )
    assert dup.status_code == 409

    # Concurrent double-booking attempt across 5 threads on another room.
    with session_factory() as db:
        room_302 = db.scalar(select(Room).where(Room.room_number == "302"))
        assert room_302 is not None
        race_room_id = room_302.id

    barrier = threading.Barrier(5)
    outcomes: list[str] = []
    lock = threading.Lock()

    def _race(index: int) -> None:
        with session_factory() as db:
            barrier.wait()
            try:
                create_booking_record(
                    db=db,
                    guest_name=f"Guest {index}",
                    guest_email=f"guest{index}@example.com",
                    room_id=race_room_id,
                    check_in=_future(30),
                    check_out=_future(32),
                    number_of_guests=2,
                )
                with lock:
                    outcomes.append("confirmed")
            except ConflictToolError:
                with lock:
                    outcomes.append("conflict")

    threads = [threading.Thread(target=_race, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert outcomes.count("confirmed") == 1
    assert outcomes.count("conflict") == 4


def test_invalid_dates_capacity_and_missing_details(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    session_factory, client = isolated_db
    with session_factory() as db:
        room_101 = db.scalar(select(Room).where(Room.room_number == "101"))
        assert room_101 is not None
        room_101_id = room_101.id

    # Invalid dates on availability.
    assert (
        client.get(
            "/api/rooms/availability",
            params={
                "check_in": _future(-2),
                "check_out": _future(2),
                "number_of_guests": 2,
            },
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/rooms/availability",
            params={
                "check_in": _future(5),
                "check_out": _future(5),
                "number_of_guests": 2,
            },
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/rooms/availability",
            params={
                "check_in": _future(6),
                "check_out": _future(4),
                "number_of_guests": 2,
            },
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/rooms/availability",
            params={
                "check_in": "not-a-date",
                "check_out": _future(4),
                "number_of_guests": 2,
            },
        ).status_code
        == 400
    )

    # Exceeding capacity on room 101 (capacity 2).
    over_cap = client.post(
        "/api/bookings",
        json={
            "guest_name": "Large Group",
            "guest_email": "group@example.com",
            "room_id": room_101_id,
            "check_in": _future(4),
            "check_out": _future(6),
            "number_of_guests": 4,
        },
    )
    assert over_cap.status_code == 400

    # Missing guest email.
    missing_email = client.post(
        "/api/bookings",
        json={
            "guest_name": "No Email",
            "room_id": room_101_id,
            "check_in": _future(4),
            "check_out": _future(6),
            "number_of_guests": 2,
        },
    )
    assert missing_email.status_code == 422

    # Bad email format.
    bad_email = client.post(
        "/api/bookings",
        json={
            "guest_name": "Bad Email",
            "guest_email": "not-an-email",
            "room_id": room_101_id,
            "check_in": _future(4),
            "check_out": _future(6),
            "number_of_guests": 2,
        },
    )
    assert bad_email.status_code == 422

    # Unknown room id.
    unknown_room = client.post(
        "/api/bookings",
        json={
            "guest_name": "Missing Room",
            "guest_email": "test@example.com",
            "room_id": 99999,
            "check_in": _future(4),
            "check_out": _future(6),
            "number_of_guests": 2,
        },
    )
    assert unknown_room.status_code == 404


def test_guest_requests_api(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    _sf, client = isolated_db

    res = client.post(
        "/api/guest-requests",
        json={
            "guest_name": "Maya",
            "room_number": "204",
            "request_type": "housekeeping",
            "description": "Could we please get two extra bath towels?",
        },
    )
    assert res.status_code == 201
    created = res.json()
    assert created["request_reference"].startswith("REQ-")
    assert created["status"] == "pending"
    assert created["request_type"] == "housekeeping"

    list_res = client.get(
        "/api/guest-requests",
        params={"request_type": "housekeeping", "room_number": "204"},
    )
    assert list_res.status_code == 200
    assert list_res.json()["count"] == 1
    assert list_res.json()["requests"][0]["request_reference"] == created["request_reference"]

    invalid_res = client.post(
        "/api/guest-requests",
        json={
            "request_type": "invalid_type",
            "description": "Help please",
        },
    )
    assert invalid_res.status_code == 422


def test_gemini_function_calling_multistep_booking_and_confirmation_guard(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    session_factory, client = isolated_db
    with session_factory() as db:
        room_201 = db.scalar(select(Room).where(Room.room_number == "201"))
        assert room_201 is not None
        room_201_id = room_201.id

    check_in = _future(7)
    check_out = _future(9)

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        # Turn 1: check availability -> natural response
        _fc_response(
            "check_room_availability",
            {
                "check_in": check_in,
                "check_out": check_out,
                "number_of_guests": 2,
                "room_type": "Deluxe",
            },
        ),
        _text_response("Room 201 (Deluxe) is available for $210/night ($420 total). May I have your name and email?"),
        # Turn 2: model prematurely tries create_booking without explicit confirmation -> blocked!
        _fc_response(
            "create_booking",
            {
                "guest_name": "Dhara",
                "guest_email": "dhara@example.com",
                "room_id": room_201_id,
                "check_in": check_in,
                "check_out": check_out,
                "number_of_guests": 2,
            },
        ),
        _text_response("Before I book Room 201 for 2 guests ($420.00 total), please confirm."),
        # Turn 3: user explicitly confirms -> create_booking succeeds!
        _fc_response(
            "create_booking",
            {
                "guest_name": "Dhara",
                "guest_email": "dhara@example.com",
                "room_id": room_201_id,
                "check_in": check_in,
                "check_out": check_out,
                "number_of_guests": 2,
            },
        ),
        _text_response("Your reservation is confirmed!"),
    ]

    agent = ReceptionistAgent(
        settings=_make_settings(),
        client_factory=lambda _s: mock_client,
        db_session_factory=session_factory,
    )
    app.dependency_overrides[get_receptionist_agent] = lambda: agent

    try:
        # Turn 1: check availability
        t1 = client.post(
            "/api/chat",
            json={
                "session_id": "book-flow-1",
                "message": f"I need a Deluxe room for 2 guests from {check_in} to {check_out}.",
            },
        )
        assert t1.status_code == 200
        assert t1.json()["tools_used"] == ["check_room_availability"]
        assert t1.json()["intent"] == "room_availability"
        assert t1.json()["booking"] is None

        # Turn 2: guest provides details (no confirmation yet)
        t2 = client.post(
            "/api/chat",
            json={
                "session_id": "book-flow-1",
                "message": "My name is Dhara and my email is dhara@example.com.",
            },
        )
        assert t2.status_code == 200
        assert t2.json()["booking"] is None
        with session_factory() as db:
            assert db.query(Booking).count() == 0

        # Verify confirmation_required error was actually sent back to Gemini
        turn2_followup_contents = mock_client.models.generate_content.call_args_list[3].kwargs["contents"]
        fn_resp = turn2_followup_contents[-1].parts[0].function_response
        assert fn_resp.response["success"] is False
        assert fn_resp.response["error_code"] == "confirmation_required"

        # Turn 3: guest explicitly confirms
        t3 = client.post(
            "/api/chat",
            json={
                "session_id": "book-flow-1",
                "message": "Yes, please confirm the booking.",
            },
        )
        assert t3.status_code == 200
        body3 = t3.json()
        assert body3["intent"] == "booking"
        assert body3["tools_used"] == ["create_booking"]
        assert body3["booking"] is not None
        assert body3["booking"]["booking_reference"].startswith("GHR-")
        assert body3["booking"]["room_type"] == "Deluxe"
        assert body3["booking"]["total_price"] == 420.0

        with session_factory() as db:
            assert db.query(Booking).count() == 1
    finally:
        app.dependency_overrides.pop(get_receptionist_agent, None)


def test_gemini_function_calling_pricing_info_and_guest_request(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    session_factory, client = isolated_db
    check_in = _future(10)
    check_out = _future(12)

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        _fc_response("get_hotel_information", {"topic": "hours"}),
        _text_response("Check-in is at 2:00 PM and breakfast is 7:00 AM - 10:30 AM."),
        _fc_response(
            "get_room_price",
            {"room_type": "Suite", "check_in": check_in, "check_out": check_out},
        ),
        _text_response("Suites start at $340/night ($680 total for 2 nights)."),
        _fc_response(
            "submit_guest_request",
            {
                "request_type": "room_service",
                "description": "Two coffees and a fruit platter.",
                "room_number": "301",
            },
        ),
        _text_response("Your room service request has been submitted!"),
    ]

    agent = ReceptionistAgent(
        settings=_make_settings(),
        client_factory=lambda _s: mock_client,
        db_session_factory=session_factory,
    )
    app.dependency_overrides[get_receptionist_agent] = lambda: agent

    try:
        r_info = client.post(
            "/api/chat",
            json={"session_id": "ops-1", "message": "What time is check-in?"},
        )
        assert r_info.status_code == 200
        assert r_info.json()["intent"] == "hotel_information"
        assert r_info.json()["tools_used"] == ["get_hotel_information"]

        r_price = client.post(
            "/api/chat",
            json={"session_id": "ops-1", "message": "How much is a Suite for 2 nights?"},
        )
        assert r_price.status_code == 200
        assert r_price.json()["intent"] == "room_pricing"
        assert r_price.json()["tools_used"] == ["get_room_price"]

        r_req = client.post(
            "/api/chat",
            json={
                "session_id": "ops-1",
                "message": "Please send two coffees and a fruit platter to room 301.",
            },
        )
        assert r_req.status_code == 200
        body = r_req.json()
        assert body["intent"] == "guest_request"
        assert body["tools_used"] == ["submit_guest_request"]
        assert body["guest_request"] is not None
        assert body["guest_request"]["request_reference"].startswith("REQ-")

        with session_factory() as db:
            assert db.query(GuestRequest).count() == 1
    finally:
        app.dependency_overrides.pop(get_receptionist_agent, None)


def test_phase4_booking_voice_transcript_workflow(
    isolated_db: tuple[sessionmaker[Session], TestClient],
) -> None:
    """Verify the full multi-turn voice booking script shares session_id and commits to DB."""
    session_factory, client = isolated_db
    with session_factory() as db:
        room_201 = db.scalar(select(Room).where(Room.room_number == "201"))
        assert room_201 is not None
        room_201_id = room_201.id

    check_in = _future(3)
    check_out = _future(5)

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        _text_response("Certainly! How many guests will be staying?"),
        _text_response("What dates would you like to stay?"),
        _text_response("Would you prefer a Standard, Deluxe, or Suite room?"),
        _fc_response(
            "check_room_availability",
            {
                "check_in": check_in,
                "check_out": check_out,
                "number_of_guests": 2,
                "room_type": "Deluxe",
            },
        ),
        _text_response(
            "Room 201 (Deluxe) is available for $210 per night, $420 total. May I have your name and email address?"
        ),
        _text_response(
            f"To confirm: Room 201 (Deluxe) for 2 guests from {check_in} to {check_out}, total $420.00, for Dhara (dhara@example.com). Should I confirm this booking?"
        ),
        _fc_response(
            "create_booking",
            {
                "guest_name": "Dhara",
                "guest_email": "dhara@example.com",
                "room_id": room_201_id,
                "check_in": check_in,
                "check_out": check_out,
                "number_of_guests": 2,
            },
        ),
        _text_response("Your reservation has been confirmed with the backend reference."),
    ]

    agent = ReceptionistAgent(
        settings=_make_settings(),
        client_factory=lambda _s: mock_client,
        db_session_factory=session_factory,
    )
    app.dependency_overrides[get_receptionist_agent] = lambda: agent
    session_id = "voice-session-001"
    try:
        r1 = client.post("/api/chat", json={"session_id": session_id, "message": "Hello, I want to book a room."})
        r2 = client.post("/api/chat", json={"session_id": session_id, "message": "Two people."})
        r3 = client.post("/api/chat", json={"session_id": session_id, "message": f"{check_in} to {check_out}."})
        r4 = client.post("/api/chat", json={"session_id": session_id, "message": "Deluxe."})
        r5 = client.post("/api/chat", json={"session_id": session_id, "message": "My name is Dhara and my email is dhara@example.com."})
        r6 = client.post("/api/chat", json={"session_id": session_id, "message": "Yes, confirm the booking."})

        assert all(r.status_code == 200 for r in (r1, r2, r3, r4, r5, r6))
        assert r4.json()["tools_used"] == ["check_room_availability"]
        assert r5.json()["booking"] is None

        final_body = r6.json()
        assert final_body["tools_used"] == ["create_booking"]
        assert final_body["booking"] is not None
        ref = final_body["booking"]["booking_reference"]
        assert ref.startswith("GHR-")
        assert final_body["booking"]["total_price"] == 420.0

        # Confirm the booking actually exists in SQLite via GET endpoint.
        lookup = client.get(f"/api/bookings/{ref}")
        assert lookup.status_code == 200
        assert lookup.json()["booking_status"] == "confirmed"
    finally:
        app.dependency_overrides.pop(get_receptionist_agent, None)

