"""Automated tests for Phase 2 Gemini receptionist agent, memory, tools, and /api/chat."""

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from google.genai import errors
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.agent import (
    ConversationMemory,
    GeminiConfigurationError,
    ReceptionistAgent,
    build_receptionist_system_prompt,
    get_hotel_knowledge,
)
from app.api.routes import get_receptionist_agent
from app.config import Settings
from app.database import init_db
from app.main import app
from app.tools import (
    check_room_availability,
    create_booking,
    get_hotel_information,
    get_room_price,
    submit_guest_request,
)


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "gemini_api_key": "test-dummy-key",
        "llm_model": "gemini-2.5-flash",
        "chat_history_limit": 6,
        "max_chat_sessions": 3,
        "gemini_timeout_seconds": 5.0,
        "gemini_max_retries": 2,
        "gemini_retry_base_delay_seconds": 0.01,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _make_mock_client(side_effect: object) -> MagicMock:
    client = MagicMock()
    if isinstance(side_effect, list):
        client.models.generate_content.side_effect = side_effect
    else:
        client.models.generate_content.return_value = side_effect
    return client


def _make_api_error(code: int, message: str = "api error") -> errors.APIError:
    return errors.APIError(code, {"error": {"message": message, "status": str(code)}})


def test_gemini_configuration_missing_api_key() -> None:
    agent = ReceptionistAgent(settings=_make_settings(gemini_api_key=""))
    with pytest.raises(GeminiConfigurationError):
        agent.handle_message("session-no-key", "Hello")


def test_chat_endpoint_returns_503_when_unconfigured() -> None:
    unconfigured = ReceptionistAgent(settings=_make_settings(gemini_api_key=""))
    app.dependency_overrides[get_receptionist_agent] = lambda: unconfigured
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/chat",
                json={"session_id": "demo-001", "message": "Hello"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    body = response.json()
    assert body["success"] is False
    assert body["session_id"] == "demo-001"
    assert "GEMINI_API_KEY" in body["error"]


def test_successful_ai_response_and_schema() -> None:
    fake_response = SimpleNamespace(
        text='{"reply": "Welcome to Grand Horizon Resort! How may I help?", "intent": "greeting"}',
        parsed=None,
    )
    mock_client = _make_mock_client(fake_response)
    agent = ReceptionistAgent(
        settings=_make_settings(),
        client_factory=lambda _s: mock_client,
    )

    app.dependency_overrides[get_receptionist_agent] = lambda: agent
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/chat",
                json={"session_id": "demo-session-001", "message": "Hi there!"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "session_id": "demo-session-001",
        "reply": "Welcome to Grand Horizon Resort! How may I help?",
        "intent": "greeting",
        "success": True,
        "tools_used": [],
        "booking": None,
        "guest_request": None,
    }
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-2.5-flash"
    assert call_kwargs["config"].tools is not None
    assert len(call_kwargs["config"].tools) == 1


def test_hotel_information_prompt_and_response() -> None:
    prompt = build_receptionist_system_prompt()
    assert "Grand Horizon Resort" in prompt
    assert "2:00 PM" in prompt
    assert "11:00 AM" in prompt
    assert "7:00 AM - 10:30 AM" in prompt
    assert "6:00 AM - 9:00 PM" in prompt
    assert "7:00 AM - 11:00 PM" in prompt
    assert "Complimentary" in prompt
    assert "fictional demonstration data" in prompt.lower()

    fake_response = SimpleNamespace(
        text='{"reply": "Breakfast is served from 7:00 AM to 10:30 AM at The Horizon Terrace.", "intent": "hotel_information"}',
        parsed=None,
    )
    mock_client = _make_mock_client(fake_response)
    agent = ReceptionistAgent(
        settings=_make_settings(),
        client_factory=lambda _s: mock_client,
    )

    result = agent.handle_message("faq-001", "What time does breakfast start?")
    assert result.success is True
    assert result.intent == "hotel_information"
    assert "7:00 AM" in result.reply
    assert "10:30 AM" in result.reply


def test_session_context_preservation_and_isolation() -> None:
    responses = [
        SimpleNamespace(
            text='{"reply": "Nice to meet you, Maya! How may I assist you?", "intent": "greeting"}',
            parsed=None,
        ),
        SimpleNamespace(
            text='{"reply": "Of course, Maya. Breakfast is served from 7:00 AM to 10:30 AM.", "intent": "hotel_information"}',
            parsed=None,
        ),
        SimpleNamespace(
            text='{"reply": "Welcome to Grand Horizon Resort! Check-in begins at 2:00 PM.", "intent": "hotel_information"}',
            parsed=None,
        ),
    ]
    mock_client = _make_mock_client(responses)
    agent = ReceptionistAgent(
        settings=_make_settings(),
        client_factory=lambda _s: mock_client,
    )

    agent.handle_message("session-A", "Hi, my name is Maya.")
    agent.handle_message("session-A", "When is breakfast?")
    agent.handle_message("session-B", "What time is check-in?")

    calls = mock_client.models.generate_content.call_args_list
    assert len(calls) == 3

    # Second call for session-A must contain prior user and model turns.
    session_a_turn2_contents = calls[1].kwargs["contents"]
    assert len(session_a_turn2_contents) == 3
    assert session_a_turn2_contents[0].parts[0].text == "Hi, my name is Maya."
    assert session_a_turn2_contents[1].role == "model"
    assert session_a_turn2_contents[2].parts[0].text == "When is breakfast?"

    # Call for session-B must NOT contain any turns from session-A.
    session_b_contents = calls[2].kwargs["contents"]
    assert len(session_b_contents) == 1
    assert session_b_contents[0].parts[0].text == "What time is check-in?"


def test_bounded_conversation_memory_trims_and_evicts() -> None:
    memory = ConversationMemory(max_messages_per_session=4, max_sessions=2)
    memory.append_exchange("s1", "u1", "m1")
    memory.append_exchange("s1", "u2", "m2")
    memory.append_exchange("s1", "u3", "m3")

    history = memory.get_history("s1")
    assert len(history) == 4
    assert [t.text for t in history] == ["u2", "m2", "u3", "m3"]

    memory.append_exchange("s2", "a1", "b1")
    memory.get_history("s1")  # Touch s1 so s2 becomes least recently used.
    memory.append_exchange("s3", "c1", "d1")

    assert memory.session_count() == 2
    assert len(memory.get_history("s1")) == 4
    assert memory.get_history("s2") == []
    assert len(memory.get_history("s3")) == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"session_id": "demo-001", "message": ""},
        {"session_id": "demo-001", "message": "   "},
        {"session_id": "", "message": "Hello"},
        {"session_id": "invalid session id!", "message": "Hello"},
    ],
)
def test_invalid_chat_requests_rejected(payload: dict[str, str]) -> None:
    with TestClient(app) as client:
        response = client.post("/api/chat", json=payload)
    assert response.status_code == 422


def test_retries_transient_429_and_succeeds() -> None:
    sleeps: list[float] = []
    mock_client = _make_mock_client(
        [
            _make_api_error(429, "Rate limited"),
            _make_api_error(503, "Service unavailable"),
            SimpleNamespace(
                text='{"reply": "Our pool is open from 6:00 AM to 9:00 PM.", "intent": "hotel_information"}',
                parsed=None,
            ),
        ]
    )
    agent = ReceptionistAgent(
        settings=_make_settings(gemini_max_retries=2),
        client_factory=lambda _s: mock_client,
        sleep_fn=sleeps.append,
    )

    result = agent.handle_message("retry-session", "Pool hours?")
    assert result.success is True
    assert result.intent == "hotel_information"
    assert mock_client.models.generate_content.call_count == 3
    assert len(sleeps) == 2


def test_exhausted_503_returns_clean_error_without_polluting_memory() -> None:
    mock_client = _make_mock_client(
        [
            _make_api_error(503, "Unavailable"),
            _make_api_error(503, "Unavailable"),
        ]
    )
    agent = ReceptionistAgent(
        settings=_make_settings(gemini_max_retries=1),
        client_factory=lambda _s: mock_client,
        sleep_fn=lambda _d: None,
    )
    app.dependency_overrides[get_receptionist_agent] = lambda: agent
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/chat",
                json={"session_id": "err-503", "message": "Hello?"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    body = response.json()
    assert body["success"] is False
    assert "temporarily unavailable" in body["error"].lower()
    assert agent.memory.get_history("err-503") == []


def test_non_retryable_401_does_not_retry() -> None:
    sleeps: list[float] = []
    mock_client = _make_mock_client(_make_api_error(401, "Invalid API key"))
    agent = ReceptionistAgent(
        settings=_make_settings(gemini_max_retries=2),
        client_factory=lambda _s: mock_client,
        sleep_fn=sleeps.append,
    )
    app.dependency_overrides[get_receptionist_agent] = lambda: agent
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/chat",
                json={"session_id": "err-401", "message": "Hello"},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 502
    assert mock_client.models.generate_content.call_count == 1
    assert sleeps == []
    body = response.json()
    assert body["success"] is False
    assert "test-dummy-key" not in body["error"]


def test_malformed_model_output_returns_502() -> None:
    for bad_text in ('{"reply": }', "   "):
        mock_client = _make_mock_client(SimpleNamespace(text=bad_text, parsed=None))
        agent = ReceptionistAgent(
            settings=_make_settings(),
            client_factory=lambda _s: mock_client,
        )
        app.dependency_overrides[get_receptionist_agent] = lambda: agent
        try:
            with TestClient(app) as client:
                response = client.post(
                    "/api/chat",
                    json={"session_id": "bad-json", "message": "Hello"},
                )
        finally:
            app.dependency_overrides.clear()

        assert response.status_code == 502
        assert response.json()["success"] is False
        assert agent.memory.get_history("bad-json") == []


def test_tools_interfaces_and_knowledge_base(tmp_path: Path) -> None:
    kb = get_hotel_knowledge("dining")
    assert "dining" in kb

    info_res = get_hotel_information("hours")
    assert info_res.operational is True
    assert info_res.data is not None
    assert info_res.data["hours_and_essentials"]["check_in"] == "2:00 PM"

    db_file = tmp_path / "phase2_tools_test.db"
    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    init_db(test_engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    check_in = (date.today() + timedelta(days=5)).isoformat()
    check_out = (date.today() + timedelta(days=7)).isoformat()
    try:
        with session_factory() as db:
            avail_res = check_room_availability(
                db=db, check_in=check_in, check_out=check_out, number_of_guests=2
            )
            assert avail_res.operational is True
            assert avail_res.success is True
            assert avail_res.data is not None
            room_id = avail_res.data["available_rooms"][0]["id"]

            price_res = get_room_price(
                db=db, room_type="Deluxe", check_in=check_in, check_out=check_out
            )
            assert price_res.operational is True
            assert price_res.success is True

            booking_res = create_booking(
                db=db,
                guest_name="Test Guest",
                guest_email="guest@example.com",
                room_id=room_id,
                check_in=check_in,
                check_out=check_out,
                number_of_guests=2,
            )
            assert booking_res.operational is True
            assert booking_res.success is True

            req_res = submit_guest_request(
                db=db,
                request_type="housekeeping",
                description="Extra pillows please.",
                room_number="101",
            )
            assert req_res.operational is True
            assert req_res.success is True
    finally:
        test_engine.dispose()
