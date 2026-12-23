"""Dedicated real-time browser speech-to-speech WebSocket powered by Gemini Live API.

No telephony provider, phone numbers, or browser SpeechSynthesis are used.
- Client -> Server: raw binary PCM16 (16 kHz, mono, LE) + JSON control messages.
- Server -> Client: raw binary PCM16 (24 kHz, mono, LE) + JSON state/transcript/tool events.
"""

import asyncio
from collections.abc import Callable
from datetime import date
import json
import logging
from threading import Lock
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agent.hotel_knowledge import format_knowledge_for_prompt
from app.agent.tool_declarations import HOTEL_TOOL_DECLARATIONS, execute_hotel_tool
from app.config import Settings, get_settings
from app.database.session import SessionLocal
from app.telephony.security import SimpleRateLimiter
from app.telephony.voice_engine import (
    GEMINI_LIVE_INPUT_RATE,
    GEMINI_LIVE_OUTPUT_RATE,
    GeminiLiveVoiceSession,
    LiveVoiceEvent,
    RealtimeVoiceSession,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/voice", tags=["voice-live"])

MAX_AUDIO_FRAME_BYTES = 65_536
MAX_ACTIVE_VOICE_SESSIONS = 20
_ALLOWED_DEV_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
_ws_rate_limiter = SimpleRateLimiter(max_requests=40, window_seconds=60.0)


class LiveVoiceStatusResponse(BaseModel):
    """Non-secret readiness summary for the browser real-time voice interface."""

    configured: bool
    provider: str
    model: str
    input_rate: int
    output_rate: int
    active_sessions: int


def build_web_voice_system_prompt(settings: Settings, *, today: date | None = None) -> str:
    """Build natural, concise spoken instructions for real-time browser voice calls."""
    active_date = today or date.today()
    knowledge_text = format_knowledge_for_prompt()
    return f"""You are Alex, the real-time AI receptionist for Grand Horizon Resort, speaking directly with a guest through their web browser.
Today's date is {active_date.isoformat()}.

Personality & Identity:
- Warm, polished, natural, patient, concise, and genuinely helpful—like an attentive luxury hotel front-desk host.
- If asked whether you are human or AI, honestly confirm that you are Grand Horizon Resort's AI receptionist.

Natural Spoken Conversation Rules:
1. Keep replies short and conversational (1 to 2 natural sentences per turn).
2. Ask ONE useful follow-up question at a time. Never list multiple questions at once.
3. Never speak markdown, bullet points, asterisks, raw JSON, or emojis.
4. Remember every detail the guest already shared in this conversation. Never repeat questions they already answered.
5. Handle topic switches, follow-up questions, and corrections smoothly while preserving prior booking context.
6. Handle interruptions naturally—immediately address whatever the guest says next.
7. Convert natural dates like "this Friday" or "December 25 to December 27" into YYYY-MM-DD relative to today ({active_date.isoformat()}) when calling tools.
8. Room types at Grand Horizon Resort are: `Standard`, `Deluxe`, and `Suite`.
9. Never invent availability, rates, total prices, booking references, or request references. Always call the backend tools and speak only verified results.

Booking Workflow (STRICT):
- Collect check-in date, check-out date, number of guests, and preferred room type.
- Call `check_room_availability` (and `get_room_price` when discussing rates).
- Share clear options with room number/type, nightly rate, and total price.
- Collect the guest's full name and email address (phone number is optional).
- Before calling `create_booking`, summarize all details (room, dates, guest count, backend total price, name, email) and ask for explicit verbal confirmation.
- ONLY call `create_booking` after the guest unambiguously confirms in a subsequent turn (never on "maybe" or "let me think").
- Once confirmed, speak the exact `booking_reference` clearly.

Guest Service Requests:
- For extra towels, housekeeping, room service, maintenance, or general assistance, call `submit_guest_request` and read the actual `request_reference` aloud.

Opening Greeting:
"Hello! Welcome to Grand Horizon Resort. I'm Alex, your AI receptionist. How can I help you today?"

--- HOTEL KNOWLEDGE BASE (DEMO DATA) ---
{knowledge_text}
--- END HOTEL KNOWLEDGE BASE ---"""


def _is_origin_allowed(origin: str | None, settings: Settings) -> bool:
    """Validate WebSocket Origin against configured CORS origins and local dev hosts."""
    if not origin:
        # Non-browser clients (e.g., automated TestClient without Origin header) are allowed in dev.
        return True
    cleaned = origin.strip().rstrip("/")
    allowed = {o.rstrip("/") for o in settings.cors_origins}
    if cleaned in allowed:
        return True
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if host in _ALLOWED_DEV_HOSTS and parsed.scheme in {"http", "https"}:
        return True
    return False


class LiveVoiceManager:
    """Manages isolated browser real-time voice sessions and enforces limits."""

    def __init__(
        self,
        settings: Settings | None = None,
        db_session_factory: Callable[[], Session] | None = None,
        voice_session_factory: Callable[[Settings], RealtimeVoiceSession] | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._db_session_factory = db_session_factory or SessionLocal
        self._voice_session_factory = voice_session_factory or (
            lambda s: GeminiLiveVoiceSession(
                s,
                tools=HOTEL_TOOL_DECLARATIONS,
                system_instruction=build_web_voice_system_prompt(s),
            )
        )
        self._active_sessions: set[str] = set()
        self._lock = Lock()

    def active_session_count(self) -> int:
        with self._lock:
            return len(self._active_sessions)

    def get_status(self) -> LiveVoiceStatusResponse:
        return LiveVoiceStatusResponse(
            configured=self._settings.voice_live_configured,
            provider=self._settings.voice_provider,
            model=self._settings.voice_model,
            input_rate=GEMINI_LIVE_INPUT_RATE,
            output_rate=GEMINI_LIVE_OUTPUT_RATE,
            active_sessions=self.active_session_count(),
        )

    def _try_acquire_session(self, session_id: str) -> bool:
        with self._lock:
            if len(self._active_sessions) >= MAX_ACTIVE_VOICE_SESSIONS:
                return False
            self._active_sessions.add(session_id)
            return True

    def _release_session(self, session_id: str) -> None:
        with self._lock:
            self._active_sessions.discard(session_id)

    def _execute_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        has_prior_turn: bool,
        latest_user_text: str,
    ) -> dict[str, Any]:
        with self._db_session_factory() as db:
            result = execute_hotel_tool(
                db=db,
                tool_name=tool_name,
                args=args,
                has_prior_turn=has_prior_turn,
                latest_user_message=latest_user_text,
            )
            return result.model_dump(mode="json")

    async def handle_browser_session(self, websocket: WebSocket) -> None:
        """Run one isolated real-time speech-to-speech session for a browser client."""
        if not self._settings.voice_live_configured:
            await websocket.close(
                code=1011,
                reason="Real-time voice model is not configured on the server.",
            )
            return

        session_id = f"webvoice-{uuid4().hex}"
        if not self._try_acquire_session(session_id):
            await websocket.close(
                code=1013,
                reason="Maximum concurrent voice sessions reached.",
            )
            return

        await websocket.accept()
        voice_session: RealtimeVoiceSession | None = None
        reader_task: asyncio.Task[None] | None = None

        closed = False
        tool_in_flight = False
        has_prior_turn = False
        caller_turn_buffer = ""
        recent_caller_texts: list[str] = []
        cancelled_tool_ids: set[str] = set()
        executed_tool_ids: set[str] = set()
        playback_generation = 0
        assistant_speaking = False
        reconnect_attempts = 0
        ended_sent = False
        end_reason = "client_ended"

        async def _send_json_safe(payload: dict[str, Any]) -> None:
            if closed:
                return
            try:
                await websocket.send_json(payload)
            except Exception:
                pass

        async def _send_audio_safe(pcm24k: bytes, expected_gen: int) -> None:
            if closed or playback_generation != expected_gen:
                return
            try:
                await websocket.send_bytes(pcm24k)
            except Exception:
                pass

        def _latest_caller_text() -> str:
            if caller_turn_buffer.strip():
                return caller_turn_buffer.strip()
            return recent_caller_texts[-1] if recent_caller_texts else ""

        async def _handle_voice_event(event: LiveVoiceEvent) -> None:
            nonlocal closed, tool_in_flight, has_prior_turn, caller_turn_buffer
            nonlocal playback_generation, assistant_speaking, end_reason

            if closed or voice_session is None:
                return

            if event.kind == "interrupted":
                playback_generation += 1
                assistant_speaking = False
                await _send_json_safe({"type": "interrupted"})
                await _send_json_safe({"type": "state", "state": "listening"})
                return

            if event.kind == "input_transcript" and event.text:
                if event.text.strip():
                    caller_turn_buffer = f"{caller_turn_buffer}{event.text}"
                    await _send_json_safe(
                        {"type": "transcript", "role": "user", "text": event.text}
                    )
                return

            if event.kind == "output_transcript" and event.text:
                if event.text.strip():
                    await _send_json_safe(
                        {"type": "transcript", "role": "assistant", "text": event.text}
                    )
                return

            if event.kind == "audio" and event.audio_pcm24k:
                if not assistant_speaking:
                    assistant_speaking = True
                    await _send_json_safe({"type": "state", "state": "speaking"})
                await _send_audio_safe(event.audio_pcm24k, playback_generation)
                return

            if event.kind == "turn_complete":
                assistant_speaking = False
                if caller_turn_buffer.strip():
                    recent_caller_texts.append(caller_turn_buffer.strip())
                    if len(recent_caller_texts) > 10:
                        del recent_caller_texts[:-10]
                    caller_turn_buffer = ""
                has_prior_turn = True
                await _send_json_safe({"type": "turn_complete"})
                await _send_json_safe({"type": "state", "state": "listening"})
                return

            if event.kind == "tool_call_cancellation":
                cancelled_tool_ids.update(event.cancelled_ids)
                return

            if event.kind == "tool_call" and event.tool_calls:
                tool_in_flight = True
                try:
                    await _send_json_safe({"type": "state", "state": "thinking"})
                    responses: list[dict[str, Any]] = []
                    for tc in event.tool_calls:
                        tc_id = tc.get("id")
                        tc_id_str = str(tc_id) if tc_id is not None else None
                        if tc_id_str and tc_id_str in cancelled_tool_ids:
                            cancelled_tool_ids.discard(tc_id_str)
                            continue
                        if tc_id_str and tc_id_str in executed_tool_ids:
                            continue
                        if tc_id_str:
                            executed_tool_ids.add(tc_id_str)

                        tc_name = str(tc.get("name") or "")
                        tc_args = dict(tc.get("args") or {})
                        logger.info("Web voice %s executing tool: %s", session_id, tc_name)
                        result = self._execute_tool(
                            tc_name,
                            tc_args,
                            has_prior_turn=has_prior_turn,
                            latest_user_text=_latest_caller_text(),
                        )
                        responses.append(
                            {"id": tc_id, "name": tc_name, "response": result}
                        )

                        if result.get("success") and result.get("data"):
                            if tc_name == "create_booking":
                                await _send_json_safe(
                                    {
                                        "type": "tool_result",
                                        "tool_name": tc_name,
                                        "booking": result["data"],
                                        "guest_request": None,
                                    }
                                )
                            elif tc_name == "submit_guest_request":
                                await _send_json_safe(
                                    {
                                        "type": "tool_result",
                                        "tool_name": tc_name,
                                        "booking": None,
                                        "guest_request": result["data"],
                                    }
                                )

                    if responses and not closed:
                        await voice_session.send_tool_responses(responses)
                finally:
                    tool_in_flight = False
                return

            if event.kind == "error":
                raise RuntimeError(event.text or "Live voice stream interrupted.")

        async def _connect_and_pump() -> None:
            nonlocal voice_session, reconnect_attempts, closed, end_reason, ended_sent
            while not closed:
                try:
                    voice_session = self._voice_session_factory(self._settings)
                    await voice_session.connect()
                    if reconnect_attempts == 0:
                        await _send_json_safe(
                            {
                                "type": "ready",
                                "session_id": session_id,
                                "model": self._settings.voice_model,
                                "input_rate": GEMINI_LIVE_INPUT_RATE,
                                "output_rate": GEMINI_LIVE_OUTPUT_RATE,
                            }
                        )
                        await _send_json_safe({"type": "state", "state": "listening"})
                        await voice_session.send_prompt(
                            "A guest just started a voice call with Grand Horizon Resort. "
                            'Greet them warmly in one natural sentence: '
                            '"Hello! Welcome to Grand Horizon Resort. I\'m Alex, your AI receptionist. How can I help you today?"'
                        )
                    else:
                        await _send_json_safe({"type": "state", "state": "listening"})

                    async for event in voice_session.receive_events():
                        if closed:
                            return
                        await _handle_voice_event(event)
                    return
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    logger.warning("Web voice session %s error: %s", session_id, type(exc).__name__)
                    if voice_session is not None:
                        await voice_session.close()
                        voice_session = None
                    if closed:
                        return
                    if reconnect_attempts < 1:
                        reconnect_attempts += 1
                        await _send_json_safe({"type": "state", "state": "reconnecting"})
                        await asyncio.sleep(0.5)
                        continue
                    end_reason = "model_error"
                    await _send_json_safe(
                        {
                            "type": "error",
                            "message": "The live voice connection was interrupted. Please try starting a new call.",
                        }
                    )
                    closed = True
                    if not ended_sent:
                        ended_sent = True
                        try:
                            await websocket.send_json({"type": "ended", "reason": end_reason})
                        except Exception:
                            pass
                    try:
                        await websocket.close(code=1011, reason="Voice model disconnected.")
                    except Exception:
                        pass
                    return

        async def _receive_from_client() -> None:
            nonlocal end_reason, playback_generation, assistant_speaking
            while not closed:
                message = await websocket.receive()
                msg_type = message.get("type")

                if msg_type == "websocket.disconnect":
                    end_reason = "client_disconnected"
                    return

                raw_bytes = message.get("bytes")
                if raw_bytes is not None:
                    if (
                        voice_session is None
                        or tool_in_flight
                        or len(raw_bytes) == 0
                        or len(raw_bytes) > MAX_AUDIO_FRAME_BYTES
                        or len(raw_bytes) % 2 != 0
                    ):
                        continue
                    await voice_session.send_audio(raw_bytes)
                    continue

                raw_text = message.get("text")
                if raw_text is not None:
                    try:
                        payload = json.loads(raw_text)
                    except json.JSONDecodeError:
                        continue
                    cmd = str(payload.get("type") or "").lower()
                    if cmd == "end":
                        end_reason = "client_ended"
                        return
                    if cmd == "ping":
                        await _send_json_safe({"type": "pong"})
                    elif cmd == "interrupt":
                        playback_generation += 1
                        assistant_speaking = False
                        await _send_json_safe({"type": "interrupted"})
                        await _send_json_safe({"type": "state", "state": "listening"})

        client_task: asyncio.Task[None] | None = None
        try:
            reader_task = asyncio.create_task(_connect_and_pump())
            client_task = asyncio.create_task(_receive_from_client())
            done, pending = await asyncio.wait(
                {reader_task, client_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            for task in done:
                exc = task.exception()
                if exc is not None:
                    raise exc
        except WebSocketDisconnect:
            end_reason = "client_disconnected"
        except Exception as exc:
            logger.error("Browser voice WS failure (%s): %s", session_id, type(exc).__name__)
            end_reason = "server_error"
            await _send_json_safe(
                {
                    "type": "error",
                    "message": "Unexpected voice connection error. Please start a new call.",
                }
            )
        finally:
            closed = True
            for task in (reader_task, client_task):
                if task is not None and not task.done():
                    task.cancel()
                    try:
                        await task
                    except (asyncio.CancelledError, Exception):
                        pass
            if voice_session is not None:
                await voice_session.close()
            self._release_session(session_id)
            if not ended_sent:
                ended_sent = True
                try:
                    await websocket.send_json({"type": "ended", "reason": end_reason})
                except Exception:
                    pass
            try:
                await websocket.close(code=1000)
            except Exception:
                pass


_default_manager: LiveVoiceManager | None = None


def get_live_voice_manager() -> LiveVoiceManager:
    """Provide a singleton LiveVoiceManager tracking active browser voice calls."""
    global _default_manager
    if _default_manager is None:
        _default_manager = LiveVoiceManager(settings=get_settings())
    return _default_manager


@router.get("/status", response_model=LiveVoiceStatusResponse)
def get_live_voice_status(
    manager: LiveVoiceManager = Depends(get_live_voice_manager),
) -> LiveVoiceStatusResponse:
    """Return non-secret readiness metadata for the browser live voice service."""
    return manager.get_status()


@router.websocket("/live")
async def live_voice_websocket(
    websocket: WebSocket,
    manager: LiveVoiceManager = Depends(get_live_voice_manager),
    settings: Settings = Depends(get_settings),
) -> None:
    """Real-time bidirectional speech-to-speech WebSocket endpoint for the website."""
    origin = websocket.headers.get("origin")
    if not _is_origin_allowed(origin, settings):
        logger.warning("Rejected live voice WS from disallowed origin.")
        await websocket.close(code=1008, reason="Origin not allowed.")
        return

    client_host = websocket.client.host if websocket.client else "unknown"
    if not _ws_rate_limiter.allow(client_host):
        await websocket.close(code=1008, reason="Rate limit exceeded.")
        return

    await manager.handle_browser_session(websocket)
