"""Automated tests for Exotel AgentStream telephony, audio pipeline, and Gemini Live bridge."""

import asyncio
from collections.abc import AsyncIterator, Generator
from datetime import date, timedelta
import hashlib
import hmac
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from starlette.websockets import WebSocketDisconnect

from app.api.telephony_routes import get_call_manager
from app.config import Settings, get_settings
from app.database import get_db, init_db
from app.main import app
from app.models import Booking, GuestRequest, PhoneCall, Room
from app.agent.tool_declarations import is_explicit_confirmation
from app.telephony import (
    AudioFormatError,
    CallManager,
    ExotelAudioChunker,
    LiveVoiceEvent,
    decode_base64_pcm,
    encode_base64_pcm,
    frame_bytes_for_rate,
    mask_phone_number,
    resample_pcm16,
    validate_pcm16,
    verify_hmac_signature,
    verify_webhook_token,
)

TEST_SECRET = "test-webhook-secret-token-12345"


class FakeLiveVoiceSession:
    """Mocked real-time bidirectional Gemini Live session for deterministic testing."""

    def __init__(self, scripted_events: list[LiveVoiceEvent] | None = None) -> None:
        self.connected = False
        self.closed = False
        self.received_audio: list[bytes] = []
        self.received_prompts: list[str] = []
        self.received_tool_responses: list[list[dict[str, Any]]] = []
        self._queue: asyncio.Queue[LiveVoiceEvent | None] = asyncio.Queue()
        for evt in scripted_events or []:
            self._queue.put_nowait(evt)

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


def _make_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "gemini_api_key": "test-dummy-key",
        "voice_provider": "gemini_live",
        "voice_model": "gemini-2.5-flash-native-audio-preview-12-2025",
        "exotel_account_sid": "test_sid",
        "exotel_api_key": "test_key",
        "exotel_api_token": "test_token",
        "exotel_caller_id": "+918047491899",
        "exotel_sample_rate": 8000,
        "telephony_webhook_secret": TEST_SECRET,
        "human_transfer_number": "+918011112222",
    }
    defaults.update(overrides)
    return Settings(**defaults)


@pytest.fixture()
def isolated_telephony(
    tmp_path: Path,
) -> Generator[tuple[sessionmaker[Session], Settings, list[FakeLiveVoiceSession], CallManager, TestClient], None, None]:
    db_file = tmp_path / "telephony_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    init_db(engine, seed=True)
    sf = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    settings = _make_settings()
    sessions: list[FakeLiveVoiceSession] = []

    def _voice_factory(_s: Settings) -> FakeLiveVoiceSession:
        sess = FakeLiveVoiceSession()
        sessions.append(sess)
        return sess

    manager = CallManager(
        settings=settings,
        db_session_factory=sf,
        voice_session_factory=_voice_factory,
    )

    def _override_db() -> Generator[Session, None, None]:
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_call_manager] = lambda: manager

    try:
        with TestClient(app) as client:
            yield sf, settings, sessions, manager, client
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_audio_validation_resampling_and_exotel_chunker() -> None:
    # Base64 validation
    valid_pcm = b"\x00\x01" * 160  # 320 bytes PCM16
    assert validate_pcm16(valid_pcm) is True
    assert decode_base64_pcm(encode_base64_pcm(valid_pcm)) == valid_pcm

    with pytest.raises(AudioFormatError):
        decode_base64_pcm("!!!not-base64!!!")
    with pytest.raises(AudioFormatError):
        decode_base64_pcm(encode_base64_pcm(b"\x01\x02\x03"))  # odd byte length
    with pytest.raises(AudioFormatError):
        decode_base64_pcm("")

    # Resampling 8kHz -> 16kHz -> 24kHz -> 8kHz
    pcm8k = b"\x10\x00" * 800  # 100ms at 8kHz (1600 bytes)
    pcm16k = resample_pcm16(pcm8k, 8000, 16000)
    assert len(pcm16k) == 3200
    pcm24k = resample_pcm16(pcm16k, 16000, 24000)
    assert len(pcm24k) == 4800
    back_to_8k = resample_pcm16(pcm24k, 24000, 8000)
    assert len(back_to_8k) == 1600

    # Exotel chunker alignment: >= 3200 bytes, multiple of 320, <= 9600 bytes
    chunker = ExotelAudioChunker()
    assert chunker.push(b"\x00" * 1600) == []
    assert chunker.buffered_bytes == 1600
    ready = chunker.push(b"\x00" * 2000)  # total 3600 -> emits 3520, buffers 80
    assert len(ready) == 1
    assert len(ready[0]) == 3520
    assert len(ready[0]) % 320 == 0
    assert len(ready[0]) >= 3200
    flushed = chunker.flush()
    assert len(flushed) == 1
    assert len(flushed[0]) == 3200
    assert len(flushed[0]) % 320 == 0

    # Clear discards buffered audio on barge-in
    chunker.push(b"\x00" * 1000)
    chunker.clear()
    assert chunker.buffered_bytes == 0
    assert chunker.flush() == []

    # Sample-rate-aware 20 ms frame alignment (8k->320, 16k->640, 24k->960)
    assert frame_bytes_for_rate(8000) == 320
    assert frame_bytes_for_rate(16000) == 640
    assert frame_bytes_for_rate(24000) == 960
    chunker_24k = ExotelAudioChunker(sample_rate=24000)
    out_24k = chunker_24k.push(b"\x00" * 4000)
    assert len(out_24k) == 1
    assert len(out_24k[0]) == 3840
    assert len(out_24k[0]) % 960 == 0
    assert len(out_24k[0]) >= 3200

    # Strict ambiguous confirmation rejection
    assert is_explicit_confirmation("Yes, confirm the booking.") is True
    assert is_explicit_confirmation("Maybe, let me think about it.") is False
    assert is_explicit_confirmation("Sure, wait let me check with my partner.") is False
    assert is_explicit_confirmation("Not sure yet, maybe later.") is False

    # Masking phone numbers
    assert mask_phone_number("+919876543210") == "+91******3210"
    assert mask_phone_number(None) is None


def test_webhook_and_hmac_authentication_helpers() -> None:
    assert verify_webhook_token(TEST_SECRET, TEST_SECRET) is True
    assert verify_webhook_token("wrong", TEST_SECRET) is False
    assert verify_webhook_token(TEST_SECRET, "") is False

    body = b'{"CallSid":"CA123"}'
    sig = "sha256=" + hmac.new(TEST_SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert verify_hmac_signature(body, sig, TEST_SECRET) is True
    assert verify_hmac_signature(body, "sha256=deadbeef", TEST_SECRET) is False


def test_inbound_webhook_auth_and_status_endpoints(
    isolated_telephony: tuple[sessionmaker[Session], Settings, list[FakeLiveVoiceSession], CallManager, TestClient],
) -> None:
    _sf, _settings, _sessions, _manager, client = isolated_telephony

    # Unauthenticated webhook rejected (401).
    bad = client.get("/api/telephony/exotel/inbound", params={"CallSid": "CA001"})
    assert bad.status_code == 401

    # Valid token accepted (200) and caller number masked.
    ok = client.get(
        "/api/telephony/exotel/inbound",
        params={
            "token": TEST_SECRET,
            "CallSid": "CA001",
            "CallFrom": "+919876543210",
            "CallTo": "+918047491899",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["provider_call_id"] == "CA001"

    # Status endpoint never exposes secrets.
    status_res = client.get("/api/telephony/status")
    assert status_res.status_code == 200
    st = status_res.json()
    assert st["status"] == "available"
    assert st["telephony_configured"] is True
    assert TEST_SECRET not in str(st)
    assert "test_token" not in str(st)
    assert "test-dummy-key" not in str(st)

    # Call list masks caller number.
    calls_res = client.get("/api/telephony/calls")
    assert calls_res.status_code == 200
    assert calls_res.json()["count"] == 1
    assert calls_res.json()["calls"][0]["caller_masked"] == "+91******3210"
    assert "+919876543210" not in str(calls_res.json())

    # Status callback updates lifecycle.
    cb = client.post(
        "/api/telephony/exotel/status",
        params={"token": TEST_SECRET},
        data={"CallSid": "CA001", "CallStatus": "completed", "ConversationDuration": "45"},
    )
    assert cb.status_code == 200
    detail = client.get("/api/telephony/calls/CA001")
    assert detail.status_code == 200
    assert detail.json()["status"] == "completed"
    assert detail.json()["duration_seconds"] == 45


def test_websocket_rejects_unauthenticated_connection(
    isolated_telephony: tuple[sessionmaker[Session], Settings, list[FakeLiveVoiceSession], CallManager, TestClient],
) -> None:
    _sf, _settings, _sessions, _manager, client = isolated_telephony
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/telephony/exotel/stream?token=invalid"):
            pass


def test_websocket_bidirectional_audio_barge_in_and_cleanup(
    isolated_telephony: tuple[sessionmaker[Session], Settings, list[FakeLiveVoiceSession], CallManager, TestClient],
) -> None:
    sf, _settings, sessions, manager, client = isolated_telephony

    with client.websocket_connect(f"/api/telephony/exotel/stream?token={TEST_SECRET}") as ws:
        ws.send_json({"event": "connected"})
        ws.send_json(
            {
                "event": "start",
                "stream_sid": "MZ_STREAM_1",
                "start": {
                    "stream_sid": "MZ_STREAM_1",
                    "call_sid": "CA_LIVE_1",
                    "from": "+919811122233",
                    "to": "+918047491899",
                    "media_format": {"encoding": "audio/x-raw", "sample_rate": "8000", "bit_rate": "16"},
                },
            }
        )

        # Wait briefly via inbound media send so session is connected.
        caller_pcm8k = b"\x01\x00" * 800  # 1600 bytes at 8kHz
        ws.send_json(
            {
                "event": "media",
                "stream_sid": "MZ_STREAM_1",
                "media": {"payload": encode_base64_pcm(caller_pcm8k)},
            }
        )

        # Push malformed media frame (must be safely ignored).
        ws.send_json(
            {
                "event": "media",
                "stream_sid": "MZ_STREAM_1",
                "media": {"payload": "not_valid_base64!!!"},
            }
        )

        # Simulate Gemini Live emitting audio (24kHz) -> resampled to 8kHz Exotel chunk.
        sess = sessions[0]
        sess.push_event(LiveVoiceEvent(kind="audio", audio_pcm24k=b"\x02\x00" * 4800))  # 200ms 24k -> 3200 bytes 8k
        msg = ws.receive_json()
        assert msg["event"] == "media"
        assert msg["stream_sid"] == "MZ_STREAM_1"
        decoded_out = decode_base64_pcm(msg["media"]["payload"])
        assert len(decoded_out) == 3200
        assert len(decoded_out) % 320 == 0

        # Simulate barge-in interruption -> must emit `clear` immediately.
        sess.push_event(LiveVoiceEvent(kind="interrupted"))
        clear_msg = ws.receive_json()
        assert clear_msg["event"] == "clear"
        assert clear_msg["stream_sid"] == "MZ_STREAM_1"

        ws.send_json({"event": "stop", "stream_sid": "MZ_STREAM_1"})

    assert sessions[0].connected is True
    assert sessions[0].closed is True
    assert len(sessions[0].received_audio) == 1
    assert len(sessions[0].received_audio[0]) == 3200  # resampled 8k->16k
    assert manager.active_call_count() == 0

    with sf() as db:
        call = db.scalar(select(PhoneCall).where(PhoneCall.provider_call_id == "CA_LIVE_1"))
        assert call is not None
        assert call.status == "completed"
        assert call.duration_seconds is not None


def test_phone_tool_execution_booking_guard_and_guest_request(
    isolated_telephony: tuple[sessionmaker[Session], Settings, list[FakeLiveVoiceSession], CallManager, TestClient],
) -> None:
    sf, _settings, sessions, _manager, client = isolated_telephony
    with sf() as db:
        room = db.scalar(select(Room).where(Room.room_number == "201"))
        assert room is not None
        room_201_id = room.id

    check_in = _future(6)
    check_out = _future(8)

    with client.websocket_connect(f"/api/telephony/exotel/stream?token={TEST_SECRET}") as ws:
        ws.send_json(
            {
                "event": "start",
                "stream_sid": "MZ_BOOK_1",
                "start": {"call_sid": "CA_BOOK_1", "from": "+919900001111", "to": "+918047491899"},
            }
        )
        # Send one media frame so startup completes cleanly before pushing tool calls.
        ws.send_json(
            {
                "event": "media",
                "stream_sid": "MZ_BOOK_1",
                "media": {"payload": encode_base64_pcm(b"\x00\x00" * 160)},
            }
        )
        sess = sessions[0]

        # 1) Availability check
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "tc-1",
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
        # 2) Premature booking attempt WITHOUT caller confirmation -> blocked!
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "tc-2",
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
        sess.push_event(LiveVoiceEvent(kind="turn_complete"))
        mark1 = ws.receive_json()
        assert mark1["event"] == "mark"

        # 3) Explicit verbal confirmation + create_booking -> succeeds!
        sess.push_event(LiveVoiceEvent(kind="input_transcript", text="Yes, confirm the booking."))
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "tc-3",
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
        # 4) Duplicate booking attempt -> conflict!
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "tc-4",
                        "name": "create_booking",
                        "args": {
                            "guest_name": "Bob",
                            "guest_email": "bob@example.com",
                            "room_id": room_201_id,
                            "check_in": check_in,
                            "check_out": check_out,
                            "number_of_guests": 2,
                        },
                    }
                ],
            )
        )
        # 5) Guest request submission
        sess.push_event(
            LiveVoiceEvent(
                kind="tool_call",
                tool_calls=[
                    {
                        "id": "tc-5",
                        "name": "submit_guest_request",
                        "args": {
                            "request_type": "housekeeping",
                            "description": "Two extra towels",
                            "room_number": "201",
                        },
                    }
                ],
            )
        )
        sess.push_event(LiveVoiceEvent(kind="turn_complete"))
        mark2 = ws.receive_json()
        assert mark2["event"] == "mark"
        ws.send_json({"event": "stop", "stream_sid": "MZ_BOOK_1"})

    tool_resps = {r["id"]: r["response"] for batch in sess.received_tool_responses for r in batch}
    assert tool_resps["tc-1"]["success"] is True
    assert tool_resps["tc-2"]["success"] is False
    assert tool_resps["tc-2"]["error_code"] == "confirmation_required"
    assert tool_resps["tc-3"]["success"] is True
    assert tool_resps["tc-3"]["data"]["total_price"] == 420.0
    assert tool_resps["tc-4"]["success"] is False
    assert tool_resps["tc-4"]["error_code"] == "conflict"
    assert tool_resps["tc-5"]["success"] is True

    with sf() as db:
        assert db.query(Booking).count() == 1
        assert db.query(GuestRequest).count() == 1
        call = db.scalar(select(PhoneCall).where(PhoneCall.provider_call_id == "CA_BOOK_1"))
        assert call is not None
        assert tool_resps["tc-3"]["data"]["booking_reference"] in (call.booking_references or "")
        assert tool_resps["tc-5"]["data"]["request_reference"] in (call.request_references or "")


def test_human_escalation_transfer_decision_and_callback_fallback(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "esc_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    init_db(engine, seed=True)
    sf = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    # Case A: transfer number configured -> returns 302 Found for Exotel Connect applet.
    s_transfer = _make_settings(human_transfer_number="+918011112222")
    sessions_a: list[FakeLiveVoiceSession] = []
    mgr_a = CallManager(
        settings=s_transfer,
        db_session_factory=sf,
        voice_session_factory=lambda _s: sessions_a.append(FakeLiveVoiceSession()) or sessions_a[-1],
    )
    app.dependency_overrides[get_call_manager] = lambda: mgr_a
    app.dependency_overrides[get_settings] = lambda: s_transfer
    try:
        with TestClient(app) as client:
            with client.websocket_connect(f"/api/telephony/exotel/stream?token={TEST_SECRET}") as ws:
                ws.send_json(
                    {"event": "start", "stream_sid": "MZ_T1", "start": {"call_sid": "CA_T1"}}
                )
                ws.send_json(
                    {"event": "media", "stream_sid": "MZ_T1", "media": {"payload": encode_base64_pcm(b"\x00\x00" * 160)}}
                )
                sessions_a[0].push_event(
                    LiveVoiceEvent(
                        kind="tool_call",
                        tool_calls=[
                            {"id": "esc-1", "name": "request_human_transfer", "args": {"reason": "Billing dispute"}}
                        ],
                    )
                )
                sessions_a[0].push_event(LiveVoiceEvent(kind="turn_complete"))
                # Expect mark then stop before WS closes.
                assert ws.receive_json()["event"] == "mark"
                assert ws.receive_json()["event"] == "stop"

            dec = client.get(
                "/api/telephony/exotel/transfer-decision",
                params={"token": TEST_SECRET, "CallSid": "CA_T1"},
                follow_redirects=False,
            )
            assert dec.status_code == 302
            assert dec.json()["action"] == "transfer"
    finally:
        app.dependency_overrides.clear()

    # Case B: no transfer number configured -> logs real callback GuestRequest and returns 200.
    s_cb = _make_settings(human_transfer_number="")
    sessions_b: list[FakeLiveVoiceSession] = []
    mgr_b = CallManager(
        settings=s_cb,
        db_session_factory=sf,
        voice_session_factory=lambda _s: sessions_b.append(FakeLiveVoiceSession()) or sessions_b[-1],
    )
    app.dependency_overrides[get_call_manager] = lambda: mgr_b
    app.dependency_overrides[get_settings] = lambda: s_cb
    try:
        with TestClient(app) as client:
            with client.websocket_connect(f"/api/telephony/exotel/stream?token={TEST_SECRET}") as ws:
                ws.send_json(
                    {"event": "start", "stream_sid": "MZ_T2", "start": {"call_sid": "CA_T2"}}
                )
                ws.send_json(
                    {"event": "media", "stream_sid": "MZ_T2", "media": {"payload": encode_base64_pcm(b"\x00\x00" * 160)}}
                )
                sessions_b[0].push_event(
                    LiveVoiceEvent(
                        kind="tool_call",
                        tool_calls=[
                            {"id": "esc-2", "name": "request_human_transfer", "args": {"reason": "Need manager"}}
                        ],
                    )
                )
                sessions_b[0].push_event(LiveVoiceEvent(kind="turn_complete"))
                assert ws.receive_json()["event"] == "mark"
                ws.send_json({"event": "stop", "stream_sid": "MZ_T2"})

            dec_b = client.get(
                "/api/telephony/exotel/transfer-decision",
                params={"token": TEST_SECRET, "CallSid": "CA_T2"},
            )
            assert dec_b.status_code == 200
            assert dec_b.json()["action"] == "end_call"
            assert dec_b.json()["transfer_status"] == "callback_scheduled"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_session_isolation_and_model_failure_handling(
    isolated_telephony: tuple[sessionmaker[Session], Settings, list[FakeLiveVoiceSession], CallManager, TestClient],
) -> None:
    sf, _settings, sessions, _manager, client = isolated_telephony

    with client.websocket_connect(f"/api/telephony/exotel/stream?token={TEST_SECRET}") as ws1:
        ws1.send_json({"event": "start", "stream_sid": "MZ_ERR", "start": {"call_sid": "CA_ERR"}})
        ws1.send_json({"event": "media", "stream_sid": "MZ_ERR", "media": {"payload": encode_base64_pcm(b"\x00\x00" * 160)}})
        sessions[0].push_event(LiveVoiceEvent(kind="error", text="Model stream dropped."))
        stop_msg = ws1.receive_json()
        assert stop_msg["event"] == "stop"

    with sf() as db:
        call = db.scalar(select(PhoneCall).where(PhoneCall.provider_call_id == "CA_ERR"))
        assert call is not None
        assert call.status == "failed"
        assert call.error_summary == "Model stream dropped."
