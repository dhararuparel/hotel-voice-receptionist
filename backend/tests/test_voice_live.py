"""Automated tests for browser real-time WebSocket voice service (/api/voice/live)."""

import asyncio
from collections.abc import AsyncIterator, Generator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.api.voice_live_routes import LiveVoiceManager, get_live_voice_manager
from app.config import Settings, get_settings
from app.database import init_db
from app.main import app
from app.models import Booking, GuestRequest, Room
from app.telephony.voice_engine import LiveVoiceEvent


class FakeLiveVoiceSession:
    """Mocked Gemini Live session for deterministic automated tests."""

    def __init__(self, *, fail_on_receive: bool = False) -> None:
        self.connected = False
        self.closed = False
        self.fail_on_receive = fail_on_receive
        self.received_audio: list[bytes] = []
        self.received_prompts: list[str] = []
        self.received_tool_responses: list[list[dict[str, Any]]] = []
        self._queue: asyncio.Queue[LiveVoiceEvent | None] = asyncio.Queue()

    def push_event(self, event: LiveVoiceEvent) -> None:
        self._queue.put_nowait(event)

    async def connect(self) -> None:
        self.connected = True

    async def send_audio(self, pcm16k_bytes: bytes) -> None:
        self.received_audio.append(pcm16k_bytes)

    async def send_prompt(self, text: str) -> None:
        self.received_prompts.append(text)

    async def send_tool_responses(self, responses: list[dict[str, Any]]) -> None:
        self.received_tool_responses.append(responses)

    async def receive_events(self) -> AsyncIterator[LiveVoiceEvent]:
        if self.fail_on_receive:
            yield LiveVoiceEvent(kind="error", text="Simulated disconnect")
            return
        while not self.closed:
            evt = await self._queue.get()
            if evt is None:
                return
            yield evt

    async def close(self) -> None:
        self.closed = True
        self._queue.put_nowait(None)


def _future(days: int) -> str:
    return (date.today() + timedelta(days=days)).isoformat()


@pytest.fixture()
def isolated_voice(
    tmp_path: Path,
) -> Generator[tuple[sessionmaker[Session], list[FakeLiveVoiceSession], LiveVoiceManager, TestClient], None, None]:
    db_file = tmp_path / "voice_live_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    init_db(engine, seed=True)
    sf = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    settings = Settings(
        gemini_api_key="test-dummy-key",
        voice_provider="gemini_live",
        voice_model="gemini-3.8-live",
        frontend_url="http://localhost:3000",
    )
    sessions: list[FakeLiveVoiceSession] = []

    def _factory(_s: Settings) -> FakeLiveVoiceSession:
        sess = FakeLiveVoiceSession()
        sessions.append(sess)
        return sess

    manager = LiveVoiceManager(
        settings=settings,
        db_session_factory=sf,
        voice_session_factory=_factory,
    )

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_live_voice_manager] = lambda: manager
    try:
        with TestClient(app) as client:
            yield sf, sessions, manager, client
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_voice_status_endpoint_hides_secrets(
    isolated_voice: tuple[sessionmaker[Session], list[FakeLiveVoiceSession], LiveVoiceManager, TestClient],
) -> None:
    _sf, _sessions, _manager, client = isolated_voice
    res = client.get("/api/voice/status")
    assert res.status_code == 200
    body = res.json()
    assert body["configured"] is True
    assert body["model"] == "gemini-3.8-live"
    assert body["input_rate"] == 16000
    assert body["output_rate"] == 24000
    assert body["active_sessions"] == 0
    assert "test-dummy-key" not in str(body)


def test_voice_websocket_rejects_disallowed_origin(
    isolated_voice: tuple[sessionmaker[Session], list[FakeLiveVoiceSession], LiveVoiceManager, TestClient],
) -> None:
    _sf, _sessions, _manager, client = isolated_voice
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            "/api/voice/live", headers={"origin": "https://evil.example.com"}
        ):
            pass


def test_voice_streaming_interruption_and_cleanup(
    isolated_voice: tuple[sessionmaker[Session], list[FakeLiveVoiceSession], LiveVoiceManager, TestClient],
) -> None:
    _sf, sessions, manager, client = isolated_voice

    with client.websocket_connect(
        "/api/voice/live", headers={"origin": "http://localhost:3000"}
    ) as ws:
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        assert ready["model"] == "gemini-3.8-live"
        assert ws.receive_json() == {"type": "state", "state": "listening"}

        # Send valid 16 kHz PCM chunk + invalid odd-byte chunk (ignored).
        pcm16k = b"\x01\x00" * 640
        ws.send_bytes(pcm16k)
        ws.send_bytes(b"\x01\x02\x03")

        sess = sessions[0]
        # AI emits transcript + 24 kHz PCM binary chunk.
        sess.push_event(LiveVoiceEvent(kind="output_transcript", text="Hello! Welcome to Grand Horizon Resort."))
        sess.push_event(LiveVoiceEvent(kind="audio", audio_pcm24k=b"\x02\x00" * 1200))

        assert ws.receive_json()["type"] == "transcript"
        assert ws.receive_json() == {"type": "state", "state": "speaking"}
        audio_out = ws.receive_bytes()
        assert audio_out == b"\x02\x00" * 1200

        # Barge-in interruption.
        sess.push_event(LiveVoiceEvent(kind="interrupted"))
        assert ws.receive_json() == {"type": "interrupted"}
        assert ws.receive_json() == {"type": "state", "state": "listening"}

        ws.send_json({"type": "end"})
        ended = ws.receive_json()
        assert ended["type"] == "ended"

    assert sess.connected is True
    assert sess.closed is True
    assert len(sess.received_audio) == 1
    assert sess.received_audio[0] == pcm16k
    assert manager.active_session_count() == 0


def test_voice_hotel_tools_booking_guard_and_guest_request(
    isolated_voice: tuple[sessionmaker[Session], list[FakeLiveVoiceSession], LiveVoiceManager, TestClient],
) -> None:
    sf, sessions, manager, client = isolated_voice
    with sf() as db:
        room = db.scalar(select(Room).where(Room.room_number == "201"))
        assert room is not None
        room_201_id = room.id

    check_in = _future(4)
    check_out = _future(6)

    with client.websocket_connect("/api/voice/live") as ws:
        assert ws.receive_json()["type"] == "ready"
        assert ws.receive_json() == {"type": "state", "state": "listening"}
        sess = sessions[0]

        # 1) Check availability
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "wtc-1",
                        "name": "check_room_availability",
                        "args": {
                            "check_in": check_in,
                            "check_out": check_out,
                            "number_of_guests": 2,
                            "room_type": "Deluxe",
                        },
                    }
                ],
            )
        )
        assert ws.receive_json() == {"type": "state", "state": "thinking"}

        # 2) Premature booking with ambiguous transcript ("Maybe, let me think") -> BLOCKED!
        sess.push_event(LiveVoiceEvent(kind="input_transcript", text="Maybe, let me think about it."))
        assert ws.receive_json()["type"] == "transcript"
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "wtc-2",
                        "name": "create_booking",
                        "args": {
                            "guest_name": "Dhara",
                            "guest_email": "dhara@example.com",
                            "room_id": room_201_id,
                            "check_in": check_in,
                            "check_out": check_out,
                            "number_of_guests": 2,
                        },
                    }
                ],
            )
        )
        assert ws.receive_json() == {"type": "state", "state": "thinking"}

        # 3) Explicit confirmation -> booking succeeds and emits tool_result with real booking!
        sess.push_event(LiveVoiceEvent(kind="turn_complete"))
        assert ws.receive_json()["type"] == "turn_complete"
        assert ws.receive_json() == {"type": "state", "state": "listening"}

        sess.push_event(LiveVoiceEvent(kind="input_transcript", text="Yes, please confirm the booking."))
        assert ws.receive_json()["type"] == "transcript"
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "wtc-3",
                        "name": "create_booking",
                        "args": {
                            "guest_name": "Dhara",
                            "guest_email": "dhara@example.com",
                            "room_id": room_201_id,
                            "check_in": check_in,
                            "check_out": check_out,
                            "number_of_guests": 2,
                        },
                    }
                ],
            )
        )
        assert ws.receive_json() == {"type": "state", "state": "thinking"}
        booking_evt = ws.receive_json()
        assert booking_evt["type"] == "tool_result"
        assert booking_evt["tool_name"] == "create_booking"
        assert booking_evt["booking"]["booking_reference"].startswith("GHR-")
        assert booking_evt["booking"]["total_price"] == 420.0

        # 4) Guest request submission
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "wtc-4",
                        "name": "submit_guest_request",
                        "args": {
                            "request_type": "housekeeping",
                            "description": "Extra towels please",
                            "room_number": "201",
                        },
                    }
                ],
            )
        )
        assert ws.receive_json() == {"type": "state", "state": "thinking"}
        req_evt = ws.receive_json()
        assert req_evt["type"] == "tool_result"
        assert req_evt["guest_request"]["request_reference"].startswith("REQ-")

        ws.send_json({"type": "end"})
        assert ws.receive_json()["type"] == "ended"

    resps = {r["id"]: r["response"] for batch in sess.received_tool_responses for r in batch}
    assert resps["wtc-1"]["success"] is True
    assert resps["wtc-2"]["success"] is False
    assert resps["wtc-2"]["error_code"] == "confirmation_required"
    assert resps["wtc-3"]["success"] is True
    assert resps["wtc-4"]["success"] is True

    with sf() as db:
        assert db.query(Booking).count() == 1
        assert db.query(GuestRequest).count() == 1
    assert manager.active_session_count() == 0


def test_voice_reconnect_on_model_error_and_cleanup(tmp_path: Path) -> None:
    db_file = tmp_path / "voice_err.db"
    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    init_db(engine, seed=True)
    sf = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    settings = Settings(gemini_api_key="test-dummy-key", voice_model="gemini-3.8-live")

    attempts = 0

    def _failing_factory(_s: Settings) -> FakeLiveVoiceSession:
        nonlocal attempts
        attempts += 1
        return FakeLiveVoiceSession(fail_on_receive=True)

    manager = LiveVoiceManager(
        settings=settings,
        db_session_factory=sf,
        voice_session_factory=_failing_factory,
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_live_voice_manager] = lambda: manager
    try:
        with TestClient(app) as client:
            with client.websocket_connect("/api/voice/live") as ws:
                assert ws.receive_json()["type"] == "ready"
                assert ws.receive_json() == {"type": "state", "state": "listening"}
                assert ws.receive_json() == {"type": "state", "state": "reconnecting"}
                assert ws.receive_json() == {"type": "state", "state": "listening"}
                err = ws.receive_json()
                assert err["type"] == "error"
                ended = ws.receive_json()
                assert ended["type"] == "ended"
                assert ended["reason"] == "model_error"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()

    assert attempts == 2
    assert manager.active_session_count() == 0
