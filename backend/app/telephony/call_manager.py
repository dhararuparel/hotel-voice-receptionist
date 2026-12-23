"""Isolated call session management and Exotel <-> Gemini Live audio bridging."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
import json
import logging
from threading import Lock
import time
from typing import Any
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.tool_declarations import execute_hotel_tool
from app.config import Settings, get_settings
from app.database.session import SessionLocal
from app.models.hotel import PhoneCall
from app.telephony.audio import (
    AudioFormatError,
    ExotelAudioChunker,
    SUPPORTED_SAMPLE_RATES,
    decode_base64_pcm,
    encode_base64_pcm,
    mask_phone_number,
    resample_pcm16,
)
from app.telephony.schemas import (
    PhoneCallListResponse,
    PhoneCallResponse,
    TelephonyStatusResponse,
    TransferDecisionResponse,
)
from app.telephony.voice_engine import (
    GEMINI_LIVE_INPUT_RATE,
    GEMINI_LIVE_OUTPUT_RATE,
    GeminiLiveVoiceSession,
    LiveVoiceEvent,
    RealtimeVoiceSession,
)
from app.tools.hotel_tools import submit_guest_request

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _load_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    except json.JSONDecodeError:
        pass
    return []


def _serialize_call(record: PhoneCall) -> PhoneCallResponse:
    return PhoneCallResponse(
        provider_call_id=record.provider_call_id,
        session_id=record.session_id,
        provider=record.provider,
        caller_masked=record.caller_masked,
        called_number=record.called_number,
        status=record.status,  # type: ignore[arg-type]
        started_at=record.started_at,
        ended_at=record.ended_at,
        duration_seconds=record.duration_seconds,
        escalation_requested=bool(record.escalation_requested),
        transfer_status=record.transfer_status,  # type: ignore[arg-type]
        transfer_target_masked=record.transfer_target_masked,
        booking_references=_load_json_list(record.booking_references),
        request_references=_load_json_list(record.request_references),
        tools_executed=_load_json_list(record.tools_executed),
        error_summary=record.error_summary,
    )


class ActiveCallState:
    """In-memory isolated runtime state for a single live phone call."""

    def __init__(self, provider_call_id: str, session_id: str, sample_rate: int) -> None:
        self.provider_call_id = provider_call_id
        self.session_id = session_id
        self.stream_sid: str | None = None
        self.sample_rate = sample_rate if sample_rate in SUPPORTED_SAMPLE_RATES else 8000
        self.chunker = ExotelAudioChunker(sample_rate=self.sample_rate)
        self.tool_in_flight = False
        self.has_prior_turn = False
        self.recent_caller_text: list[str] = []
        self.current_turn_caller_buffer: str = ""
        self.cancelled_tool_ids: set[str] = set()
        self.executed_tool_ids: set[str] = set()
        self.booking_refs: list[str] = []
        self.request_refs: list[str] = []
        self.tools_executed: list[str] = []
        self.escalation_requested = False
        self.transfer_status = "not_requested"
        self.should_end_after_turn = False
        self.playback_generation = 0
        self.turn_counter = 0
        self.turn_started_monotonic: float | None = None
        self.first_audio_sent_for_turn = False
        self.response_latencies_ms: list[int] = []
        self.interruption_count = 0
        self.audio_bytes_in = 0
        self.audio_bytes_out = 0
        self.pending_marks: dict[str, float] = {}
        self.closed = False

    def record_turn_start(self) -> None:
        self.turn_started_monotonic = time.monotonic()
        self.first_audio_sent_for_turn = False

    def record_first_audio_chunk(self) -> int | None:
        if self.first_audio_sent_for_turn or self.turn_started_monotonic is None:
            return None
        self.first_audio_sent_for_turn = True
        latency_ms = max(0, int((time.monotonic() - self.turn_started_monotonic) * 1000))
        self.response_latencies_ms.append(latency_ms)
        if len(self.response_latencies_ms) > 50:
            del self.response_latencies_ms[:-50]
        return latency_ms

    def append_caller_transcript(self, chunk: str) -> None:
        cleaned = chunk.strip()
        if not cleaned:
            return
        if self.current_turn_caller_buffer:
            self.current_turn_caller_buffer = f"{self.current_turn_caller_buffer} {cleaned}"
        else:
            self.current_turn_caller_buffer = cleaned

    def latest_caller_utterance(self) -> str:
        if self.current_turn_caller_buffer.strip():
            return self.current_turn_caller_buffer.strip()
        if self.recent_caller_text:
            return self.recent_caller_text[-1]
        return ""

    def finalize_caller_turn(self) -> None:
        text = self.current_turn_caller_buffer.strip()
        if text:
            self.recent_caller_text.append(text)
            if len(self.recent_caller_text) > 10:
                del self.recent_caller_text[:-10]
            self.current_turn_caller_buffer = ""
        self.has_prior_turn = True


class CallManager:
    """Manages active call sessions, persistence, audio bridging, and escalation."""

    def __init__(
        self,
        settings: Settings | None = None,
        db_session_factory: Callable[[], Session] | None = None,
        voice_session_factory: Callable[[Settings], RealtimeVoiceSession] | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._db_session_factory = db_session_factory or SessionLocal
        self._voice_session_factory = (
            voice_session_factory or (lambda s: GeminiLiveVoiceSession(s))
        )
        self._active_calls: dict[str, ActiveCallState] = {}
        self._lock = Lock()

    def active_call_count(self) -> int:
        with self._lock:
            return len(self._active_calls)

    def get_status(self) -> TelephonyStatusResponse:
        with self._db_session_factory() as db:
            recent_count = db.query(PhoneCall).count()
        active_count = self.active_call_count()

        setup_notes: list[str] = []
        if not self._settings.exotel_configured:
            setup_notes.append(
                "Exotel credentials and TELEPHONY_WEBHOOK_SECRET are required for live inbound calls."
            )
            setup_notes.append(
                "AgentStream / Voicebot WebSocket access must be enabled on your Exotel account."
            )
        if not self._settings.voice_live_configured:
            setup_notes.append(
                "GEMINI_API_KEY and VOICE_MODEL must be configured for real-time audio."
            )
        if not self._settings.human_transfer_number.strip():
            setup_notes.append(
                "HUMAN_TRANSFER_NUMBER is optional; if unset, escalations record a callback request."
            )

        if active_count > 0:
            state = "in_call"
        elif self._settings.exotel_configured and self._settings.voice_live_configured:
            state = "available"
        elif self._settings.voice_live_configured or self._settings.exotel_configured:
            state = "degraded"
        else:
            state = "unconfigured"

        return TelephonyStatusResponse(
            status=state,  # type: ignore[arg-type]
            provider="exotel",
            telephony_configured=self._settings.exotel_configured,
            voice_provider=self._settings.voice_provider,
            voice_model=self._settings.voice_model,
            voice_live_configured=self._settings.voice_live_configured,
            configured_number_masked=mask_phone_number(self._settings.exotel_caller_id),
            transfer_configured=bool(self._settings.human_transfer_number.strip()),
            sample_rate_hz=self._settings.exotel_sample_rate,
            active_call_count=active_count,
            recent_call_count=recent_count,
            setup_notes=setup_notes,
        )

    def register_or_get_call(
        self,
        *,
        provider_call_id: str,
        caller_number: str | None = None,
        called_number: str | None = None,
        stream_sid: str | None = None,
    ) -> PhoneCallResponse:
        cleaned_call_id = provider_call_id.strip()
        if not cleaned_call_id:
            raise ValueError("provider_call_id is required.")

        with self._db_session_factory() as db:
            existing = db.scalar(
                select(PhoneCall).where(PhoneCall.provider_call_id == cleaned_call_id)
            )
            if existing is not None:
                if stream_sid and not existing.stream_sid:
                    existing.stream_sid = stream_sid
                if caller_number and not existing.caller_masked:
                    existing.caller_masked = mask_phone_number(caller_number)
                if called_number and not existing.called_number:
                    existing.called_number = called_number.strip()
                db.commit()
                db.refresh(existing)
                return _serialize_call(existing)

            record = PhoneCall(
                provider_call_id=cleaned_call_id,
                stream_sid=stream_sid,
                session_id=f"call-{uuid4().hex}",
                provider="exotel",
                caller_masked=mask_phone_number(caller_number),
                called_number=called_number.strip() if called_number else None,
                status="connecting",
                started_at=_utc_now(),
                transfer_status="not_requested",
            )
            db.add(record)
            db.commit()
            db.refresh(record)
            return _serialize_call(record)

    def update_call_status_from_provider(
        self,
        *,
        provider_call_id: str,
        provider_status: str,
        duration_seconds: int | None = None,
    ) -> PhoneCallResponse | None:
        normalized = provider_status.strip().lower()
        status_map = {
            "in-progress": "in_call",
            "ringing": "connecting",
            "completed": "completed",
            "busy": "failed",
            "no-answer": "failed",
            "failed": "failed",
            "canceled": "failed",
            "cancelled": "failed",
        }
        mapped = status_map.get(normalized)
        with self._db_session_factory() as db:
            record = db.scalar(
                select(PhoneCall).where(PhoneCall.provider_call_id == provider_call_id)
            )
            if record is None:
                return None
            if mapped is not None:
                if record.transfer_status == "pending_transfer" and mapped == "completed":
                    record.status = "transferred"
                    record.transfer_status = "transferred"
                else:
                    record.status = mapped
            if record.status in {"completed", "failed", "transferred"} and record.ended_at is None:
                record.ended_at = _utc_now()
            if duration_seconds is not None and duration_seconds >= 0:
                record.duration_seconds = duration_seconds
            db.commit()
            db.refresh(record)
            return _serialize_call(record)

    def get_transfer_decision(self, provider_call_id: str) -> TransferDecisionResponse:
        transfer_available = bool(self._settings.human_transfer_number.strip())
        with self._db_session_factory() as db:
            record = db.scalar(
                select(PhoneCall).where(PhoneCall.provider_call_id == provider_call_id)
            )
            if record is None:
                return TransferDecisionResponse(
                    provider_call_id=provider_call_id,
                    transfer_requested=False,
                    transfer_status="not_requested",
                    transfer_available=transfer_available,
                    action="end_call",
                )
            should_transfer = (
                bool(record.escalation_requested)
                and transfer_available
                and record.transfer_status in {"pending_transfer", "transferred"}
            )
            if should_transfer and record.transfer_status == "pending_transfer":
                record.transfer_status = "transferred"
                record.status = "transferred"
                db.commit()
            return TransferDecisionResponse(
                provider_call_id=provider_call_id,
                transfer_requested=bool(record.escalation_requested),
                transfer_status=record.transfer_status,  # type: ignore[arg-type]
                transfer_available=transfer_available,
                action="transfer" if should_transfer else "end_call",
            )

    def list_calls(self, *, limit: int = 25) -> PhoneCallListResponse:
        bounded_limit = max(1, min(limit, 100))
        with self._db_session_factory() as db:
            rows = list(
                db.scalars(
                    select(PhoneCall)
                    .order_by(PhoneCall.started_at.desc(), PhoneCall.id.desc())
                    .limit(bounded_limit)
                ).all()
            )
        return PhoneCallListResponse(
            count=len(rows),
            active_count=self.active_call_count(),
            calls=[_serialize_call(row) for row in rows],
        )

    def get_call_detail(self, identifier: str) -> PhoneCallResponse | None:
        cleaned = identifier.strip()
        if not cleaned:
            return None
        with self._db_session_factory() as db:
            record = db.scalar(
                select(PhoneCall).where(
                    (PhoneCall.provider_call_id == cleaned)
                    | (PhoneCall.session_id == cleaned)
                )
            )
            if record is None:
                return None
            return _serialize_call(record)

    def _persist_call_update(self, state: ActiveCallState, **fields: Any) -> None:
        with self._db_session_factory() as db:
            record = db.scalar(
                select(PhoneCall).where(
                    PhoneCall.provider_call_id == state.provider_call_id
                )
            )
            if record is None:
                return
            for key, value in fields.items():
                setattr(record, key, value)
            db.commit()

    def _execute_phone_tool(
        self,
        state: ActiveCallState,
        tool_name: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute existing hotel tools or phone-specific escalation against SQLite."""
        with self._db_session_factory() as db:
            if tool_name == "request_human_transfer":
                reason = str(args.get("reason") or "Caller requested a human receptionist.").strip()
                guest_name = args.get("guest_name")
                callback_note = str(args.get("callback_note") or "").strip()

                state.escalation_requested = True
                if tool_name not in state.tools_executed:
                    state.tools_executed.append(tool_name)

                target = self._settings.human_transfer_number.strip()
                if target:
                    state.transfer_status = "pending_transfer"
                    state.should_end_after_turn = True
                    self._persist_call_update(
                        state,
                        escalation_requested=True,
                        transfer_status="pending_transfer",
                        transfer_target_masked=mask_phone_number(target),
                        tools_executed=json.dumps(state.tools_executed),
                    )
                    return {
                        "success": True,
                        "transfer_status": "pending_transfer",
                        "message": (
                            "Human receptionist transfer is queued. Politely tell the caller "
                            "that you are connecting them to our front desk team now."
                        ),
                    }

                # Fallback when no transfer number is configured: log a REAL callback request.
                description = f"Phone escalation callback requested. Reason: {reason}"
                if callback_note:
                    description = f"{description} Note: {callback_note}"
                req_res = submit_guest_request(
                    db=db,
                    request_type="general_assistance",
                    description=description,
                    guest_name=str(guest_name) if guest_name else None,
                )
                if req_res.success and req_res.data:
                    ref = str(req_res.data.get("request_reference", ""))
                    if ref and ref not in state.request_refs:
                        state.request_refs.append(ref)
                state.transfer_status = "callback_scheduled" if req_res.success else "unavailable"
                self._persist_call_update(
                    state,
                    escalation_requested=True,
                    transfer_status=state.transfer_status,
                    request_references=json.dumps(state.request_refs),
                    tools_executed=json.dumps(state.tools_executed),
                )
                return {
                    "success": req_res.success,
                    "transfer_status": state.transfer_status,
                    "request_reference": req_res.data.get("request_reference") if req_res.data else None,
                    "message": (
                        "Direct live transfer is not configured right now. "
                        + (
                            f"A callback request has been saved with reference {req_res.data.get('request_reference')}. "
                            if req_res.success and req_res.data
                            else "Please apologize and offer the caller to try the front desk again."
                        )
                        + "Do NOT claim the call was transferred."
                    ),
                }

            result = execute_hotel_tool(
                db=db,
                tool_name=tool_name,
                args=args,
                has_prior_turn=state.has_prior_turn,
                latest_user_message=state.latest_caller_utterance(),
            )
            if tool_name not in state.tools_executed:
                state.tools_executed.append(tool_name)
            if tool_name == "create_booking" and result.success and result.data:
                ref = str(result.data.get("booking_reference", ""))
                if ref and ref not in state.booking_refs:
                    state.booking_refs.append(ref)
            elif tool_name == "submit_guest_request" and result.success and result.data:
                ref = str(result.data.get("request_reference", ""))
                if ref and ref not in state.request_refs:
                    state.request_refs.append(ref)

            self._persist_call_update(
                state,
                booking_references=json.dumps(state.booking_refs),
                request_references=json.dumps(state.request_refs),
                tools_executed=json.dumps(state.tools_executed),
            )
            return result.model_dump(mode="json")

    async def handle_exotel_stream(self, websocket: WebSocket) -> None:
        """Bridge an authenticated Exotel Voicebot/AgentStream WebSocket with Gemini Live."""
        if self.active_call_count() >= self._settings.telephony_max_active_calls:
            await websocket.close(code=1013, reason="Maximum active call capacity reached.")
            return

        await websocket.accept()
        state: ActiveCallState | None = None
        voice_session: RealtimeVoiceSession | None = None
        voice_reader_task: asyncio.Task[None] | None = None
        final_status = "completed"
        error_summary: str | None = None

        async def _send_exotel_media(pcm_chunk: bytes, expected_gen: int) -> None:
            if (
                state is None
                or state.closed
                or not state.stream_sid
                or state.playback_generation != expected_gen
            ):
                return
            state.audio_bytes_out += len(pcm_chunk)
            measured = state.record_first_audio_chunk()
            if measured is not None:
                logger.info(
                    "Phone call %s first audio latency=%dms",
                    state.provider_call_id,
                    measured,
                )
            await websocket.send_json(
                {
                    "event": "media",
                    "stream_sid": state.stream_sid,
                    "media": {"payload": encode_base64_pcm(pcm_chunk)},
                }
            )

        async def _send_exotel_clear() -> None:
            if state is None or state.closed or not state.stream_sid:
                return
            await websocket.send_json(
                {
                    "event": "clear",
                    "stream_sid": state.stream_sid,
                }
            )

        async def _pump_voice_to_exotel() -> None:
            assert state is not None and voice_session is not None
            async for event in voice_session.receive_events():
                if state.closed:
                    return
                await _handle_voice_event(event)

        async def _handle_voice_event(event: LiveVoiceEvent) -> None:
            assert state is not None and voice_session is not None

            if event.kind == "interrupted":
                # Instant barge-in: advance playback generation so stale chunks drop immediately.
                state.playback_generation += 1
                state.interruption_count += 1
                state.chunker.clear()
                state.pending_marks.clear()
                state.record_turn_start()
                await _send_exotel_clear()
                return

            if event.kind == "input_transcript" and event.text:
                state.append_caller_transcript(event.text)
                state.record_turn_start()
                return

            if event.kind == "audio" and event.audio_pcm24k:
                gen = state.playback_generation
                resampled = resample_pcm16(
                    event.audio_pcm24k,
                    GEMINI_LIVE_OUTPUT_RATE,
                    state.sample_rate,
                )
                for chunk in state.chunker.push(resampled):
                    await _send_exotel_media(chunk, gen)
                return

            if event.kind == "turn_complete":
                gen = state.playback_generation
                for chunk in state.chunker.flush():
                    await _send_exotel_media(chunk, gen)
                state.finalize_caller_turn()
                state.turn_counter += 1
                if state.stream_sid:
                    mark_name = f"turn_{state.turn_counter}_complete"
                    state.pending_marks[mark_name] = time.monotonic()
                    await websocket.send_json(
                        {
                            "event": "mark",
                            "stream_sid": state.stream_sid,
                            "mark": {"name": mark_name},
                        }
                    )
                if state.should_end_after_turn:
                    state.closed = True
                    if state.stream_sid:
                        await websocket.send_json(
                            {"event": "stop", "stream_sid": state.stream_sid}
                        )
                    await websocket.close(code=1000, reason="Transferring call.")
                return

            if event.kind == "tool_call_cancellation":
                state.cancelled_tool_ids.update(event.cancelled_ids)
                return

            if event.kind == "tool_call" and event.tool_calls:
                state.tool_in_flight = True
                try:
                    self._persist_call_update(state, status="processing")
                    responses: list[dict[str, Any]] = []
                    for tc in event.tool_calls:
                        tc_id = tc.get("id")
                        tc_id_str = str(tc_id) if tc_id is not None else None
                        if tc_id_str and tc_id_str in state.cancelled_tool_ids:
                            state.cancelled_tool_ids.discard(tc_id_str)
                            continue
                        if tc_id_str and tc_id_str in state.executed_tool_ids:
                            logger.info(
                                "Skipping duplicate tool call id=%s on call %s",
                                tc_id_str,
                                state.provider_call_id,
                            )
                            continue
                        if tc_id_str:
                            state.executed_tool_ids.add(tc_id_str)
                        tc_name = str(tc.get("name") or "")
                        tc_args = dict(tc.get("args") or {})
                        logger.info(
                            "Phone call %s executing tool: %s",
                            state.provider_call_id,
                            tc_name,
                        )
                        result = self._execute_phone_tool(state, tc_name, tc_args)
                        responses.append(
                            {
                                "id": tc_id,
                                "name": tc_name,
                                "response": result,
                            }
                        )
                    if responses and not state.closed:
                        await voice_session.send_tool_responses(responses)
                    if not state.closed:
                        self._persist_call_update(state, status="in_call")
                finally:
                    state.tool_in_flight = False
                return

            if event.kind == "error":
                nonlocal final_status, error_summary
                final_status = "failed"
                error_summary = event.text or "Real-time voice model error."
                state.closed = True
                if state.stream_sid:
                    await websocket.send_json(
                        {"event": "stop", "stream_sid": state.stream_sid}
                    )

        try:
            while True:
                raw_message = await websocket.receive_json()
                event_type = str(raw_message.get("event") or "").lower()

                if event_type == "connected":
                    continue

                if event_type == "start":
                    start_info = raw_message.get("start") or {}
                    stream_sid = str(
                        raw_message.get("stream_sid")
                        or raw_message.get("streamSid")
                        or start_info.get("stream_sid")
                        or start_info.get("streamSid")
                        or ""
                    ).strip()
                    call_sid = str(
                        start_info.get("call_sid")
                        or start_info.get("callSid")
                        or stream_sid
                        or f"call-{uuid4().hex[:12]}"
                    ).strip()
                    media_format = start_info.get("media_format") or {}
                    try:
                        reported_rate = int(
                            media_format.get("sample_rate")
                            or self._settings.exotel_sample_rate
                        )
                    except (TypeError, ValueError):
                        reported_rate = self._settings.exotel_sample_rate

                    caller_from = start_info.get("from")
                    called_to = start_info.get("to")

                    registered = self.register_or_get_call(
                        provider_call_id=call_sid,
                        caller_number=str(caller_from) if caller_from else None,
                        called_number=str(called_to) if called_to else None,
                        stream_sid=stream_sid or None,
                    )
                    state = ActiveCallState(
                        provider_call_id=registered.provider_call_id,
                        session_id=registered.session_id,
                        sample_rate=reported_rate,
                    )
                    state.stream_sid = stream_sid or None
                    with self._lock:
                        self._active_calls[state.provider_call_id] = state

                    self._persist_call_update(
                        state,
                        status="in_call",
                        stream_sid=state.stream_sid,
                    )

                    voice_session = self._voice_session_factory(self._settings)
                    await voice_session.connect()
                    voice_reader_task = asyncio.create_task(_pump_voice_to_exotel())
                    state.record_turn_start()
                    await voice_session.send_prompt(
                        f"A guest just called Grand Horizon Resort. Greet them warmly with: {self._settings.voice_greeting}"
                    )
                    continue

                if event_type == "media":
                    if state is None or voice_session is None or state.closed:
                        continue
                    # Pause streaming audio while a tool call executes to prevent Gemini Live 1008 errors.
                    if state.tool_in_flight:
                        continue
                    media = raw_message.get("media") or {}
                    payload = media.get("payload")
                    if not isinstance(payload, str):
                        continue
                    try:
                        raw_pcm = decode_base64_pcm(payload)
                    except AudioFormatError:
                        logger.warning("Ignoring malformed media frame on call %s", state.provider_call_id)
                        continue
                    state.audio_bytes_in += len(raw_pcm)
                    pcm16k = resample_pcm16(
                        raw_pcm,
                        state.sample_rate,
                        GEMINI_LIVE_INPUT_RATE,
                    )
                    await voice_session.send_audio(pcm16k)
                    continue

                if event_type == "mark":
                    if state is not None:
                        mark_name = str((raw_message.get("mark") or {}).get("name") or "")
                        if mark_name and mark_name in state.pending_marks:
                            state.pending_marks.pop(mark_name, None)
                    continue

                if event_type == "dtmf":
                    continue

                if event_type == "stop":
                    if state is not None:
                        state.closed = True
                    break
        except WebSocketDisconnect:
            logger.info("Exotel WebSocket disconnected.")
        except Exception as exc:
            logger.error("Telephony bridge error: %s", type(exc).__name__)
            final_status = "failed"
            error_summary = "Unexpected call streaming error."
        finally:
            if state is not None:
                state.closed = True
                state.chunker.clear()
            if voice_reader_task is not None and not voice_reader_task.done():
                voice_reader_task.cancel()
                try:
                    await voice_reader_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass
            if voice_session is not None:
                await voice_session.close()
            if state is not None:
                with self._lock:
                    self._active_calls.pop(state.provider_call_id, None)
                ended = _utc_now()
                with self._db_session_factory() as db:
                    record = db.scalar(
                        select(PhoneCall).where(
                            PhoneCall.provider_call_id == state.provider_call_id
                        )
                    )
                    if record is not None:
                        started = record.started_at
                        if started.tzinfo is None:
                            started = started.replace(tzinfo=timezone.utc)
                        duration = max(0, int((ended - started).total_seconds()))
                        record.ended_at = ended
                        record.duration_seconds = duration
                        if state.transfer_status == "pending_transfer":
                            record.status = "processing"
                            record.transfer_status = "pending_transfer"
                        elif final_status == "failed":
                            record.status = "failed"
                            record.error_summary = error_summary
                        else:
                            record.status = "completed"
                        db.commit()
