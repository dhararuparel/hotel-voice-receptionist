"""Provider-agnostic real-time voice engine with Gemini Live native-audio adapter."""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import date
import logging
from typing import Any, Literal, Protocol

from google import genai
from google.genai import types

from app.agent.hotel_knowledge import format_knowledge_for_prompt
from app.agent.tool_declarations import HOTEL_TOOL_DECLARATIONS
from app.config import Settings

logger = logging.getLogger(__name__)

GEMINI_LIVE_INPUT_RATE = 16000
GEMINI_LIVE_OUTPUT_RATE = 24000

REQUEST_HUMAN_TRANSFER_DECLARATION = types.FunctionDeclaration(
    name="request_human_transfer",
    description=(
        "Escalate or transfer the caller to a human front-desk receptionist. "
        "Use ONLY when the guest asks for a human/manager, when you cannot resolve "
        "an issue after reasonable attempts, for serious complaints/billing disputes, "
        "or when repeated booking failures occur."
    ),
    parameters=types.Schema(
        type=types.Type.OBJECT,
        properties={
            "reason": types.Schema(
                type=types.Type.STRING,
                description="Brief summary of why the caller needs human assistance.",
            ),
            "guest_name": types.Schema(
                type=types.Type.STRING,
                description="Optional guest name if already provided.",
            ),
            "callback_note": types.Schema(
                type=types.Type.STRING,
                description="Optional note for callback if direct transfer is unavailable.",
            ),
        },
        required=["reason"],
    ),
)

PHONE_TOOL_DECLARATIONS: list[types.FunctionDeclaration] = [
    *HOTEL_TOOL_DECLARATIONS,
    REQUEST_HUMAN_TRANSFER_DECLARATION,
]


@dataclass(frozen=True)
class LiveVoiceEvent:
    """Normalized event yielded by a real-time bidirectional voice model."""

    kind: Literal[
        "audio",
        "interrupted",
        "turn_complete",
        "input_transcript",
        "output_transcript",
        "tool_call",
        "tool_call_cancellation",
        "error",
    ]
    audio_pcm24k: bytes | None = None
    text: str | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    cancelled_ids: list[str] = field(default_factory=list)


class RealtimeVoiceSession(Protocol):
    """Protocol allowing future voice models/providers to swap cleanly."""

    async def connect(self) -> None: ...

    async def send_audio(self, pcm16k_bytes: bytes) -> None: ...

    async def send_prompt(self, text: str) -> None: ...

    async def send_tool_responses(
        self, responses: list[dict[str, Any]]
    ) -> None: ...

    def receive_events(self) -> AsyncIterator[LiveVoiceEvent]: ...

    async def close(self) -> None: ...


def build_phone_system_prompt(settings: Settings, *, today: date | None = None) -> str:
    """Build concise, natural spoken instructions for the real-time phone receptionist."""
    active_date = today or date.today()
    knowledge_text = format_knowledge_for_prompt()
    return f"""You are Alex, the real-time AI phone receptionist for Grand Horizon Resort.
Today's date is {active_date.isoformat()}.

Identity & Transparency:
- Speak naturally, warmly, and concisely like an experienced luxury hotel front-desk host on a telephone call.
- If a caller asks whether you are human or AI, honestly confirm that you are Grand Horizon Resort's AI receptionist, and offer to connect them with a human receptionist if they prefer.

Phone Conversation Rules:
1. Keep every spoken turn short and conversational (1 to 2 natural sentences at a time).
2. Ask ONE relevant follow-up question at a time. Never list multiple questions together.
3. Never read markdown, bullet points, raw JSON, asterisks, or emojis aloud.
4. Remember every detail the caller already gave during this call. Never ask twice for information they already provided.
5. Handle corrections and interruptions smoothly—respond directly to the caller's latest statement.
6. Convert natural dates like "this Friday" or "December 25 to December 27" into YYYY-MM-DD using today's date ({active_date.isoformat()}) when calling tools.
7. Room types are `Standard`, `Deluxe`, and `Suite`.
8. Never invent room availability, nightly rates, total prices, booking references, or request references. Always call the backend tools and speak ONLY verified tool results.

Booking Workflow (STRICT):
- Collect check-in date, check-out date, number of guests, and preferred room type.
- Call `check_room_availability` (and `get_room_price` when discussing rates).
- Once a room is available, offer it clearly with room number/type, nightly rate, and total price.
- Collect guest full name and email address (optional phone number).
- Summarize all details clearly and ask for EXPLICIT verbal confirmation:
  e.g., "Just to confirm, a Deluxe room for two guests from Friday to Sunday, total $420. Shall I go ahead and confirm the reservation?"
- ONLY call `create_booking` AFTER the caller unambiguously confirms in a subsequent turn.
- Read the exact `booking_reference` returned by the database aloud slowly and clearly.

Guest Requests & Escalation:
- For towels, housekeeping, room service, maintenance, or general assistance, call `submit_guest_request` and read the real `request_reference` aloud.
- If the caller asks for a human, becomes frustrated with a complaint/billing issue, or a tool repeatedly fails, call `request_human_transfer` with a brief reason.
- Never claim a call was transferred or a booking succeeded unless the tool result explicitly confirms it.

Opening Greeting:
"{settings.voice_greeting}"

--- HOTEL KNOWLEDGE BASE (DEMO DATA) ---
{knowledge_text}
--- END HOTEL KNOWLEDGE BASE ---"""


class GeminiLiveVoiceSession:
    """Real-time bidirectional native-audio session using Google Gemini Live API."""

    def __init__(
        self,
        settings: Settings,
        *,
        client_factory: Callable[[Settings], Any] | None = None,
        tools: list[types.FunctionDeclaration] | None = None,
        system_instruction: str | None = None,
    ) -> None:
        self._settings = settings
        self._client_factory = client_factory or self._default_client_factory
        self._tools = tools if tools is not None else PHONE_TOOL_DECLARATIONS
        self._system_instruction = system_instruction
        self._client: Any | None = None
        self._cm: Any | None = None
        self._session: Any | None = None
        self._closed = False

    @staticmethod
    def _default_client_factory(settings: Settings) -> genai.Client:
        # Verified live with gemini-3.8-live on the default google-genai async live endpoint.
        return genai.Client(api_key=settings.gemini_api_key)

    def _build_config(self) -> types.LiveConnectConfig:
        return types.LiveConnectConfig(
            response_modalities=[types.Modality.AUDIO],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self._settings.voice_name
                    )
                )
            ),
            system_instruction=(
                self._system_instruction
                if self._system_instruction is not None
                else build_phone_system_prompt(self._settings)
            ),
            tools=[types.Tool(function_declarations=self._tools)],
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    disabled=False,
                    prefix_padding_ms=150,
                    silence_duration_ms=550,
                )
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
            temperature=0.35,
        )

    async def connect(self) -> None:
        if not self._settings.gemini_api_key.strip():
            raise RuntimeError("GEMINI_API_KEY is not configured for Gemini Live.")
        if self._client is None:
            self._client = self._client_factory(self._settings)
        config = self._build_config()
        self._cm = self._client.aio.live.connect(
            model=self._settings.voice_model,
            config=config,
        )
        self._session = await self._cm.__aenter__()
        self._closed = False

    async def send_audio(self, pcm16k_bytes: bytes) -> None:
        if self._closed or self._session is None or not pcm16k_bytes:
            return
        await self._session.send_realtime_input(
            audio=types.Blob(
                data=pcm16k_bytes,
                mime_type=f"audio/pcm;rate={GEMINI_LIVE_INPUT_RATE}",
            )
        )

    async def send_prompt(self, text: str) -> None:
        if self._closed or self._session is None or not text.strip():
            return
        await self._session.send_client_content(
            turns=types.Content(
                role="user",
                parts=[types.Part.from_text(text=text.strip())],
            ),
            turn_complete=True,
        )

    async def send_tool_responses(self, responses: list[dict[str, Any]]) -> None:
        if self._closed or self._session is None or not responses:
            return
        fn_responses = [
            types.FunctionResponse(
                id=item.get("id"),
                name=item["name"],
                response=item["response"],
            )
            for item in responses
        ]
        await self._session.send_tool_response(function_responses=fn_responses)

    async def receive_events(self) -> AsyncIterator[LiveVoiceEvent]:
        if self._session is None:
            return
        while not self._closed:
            try:
                async for message in self._session.receive():
                    if self._closed:
                        return
                    for event in self._parse_server_message(message):
                        yield event
            except Exception as exc:
                if self._closed:
                    return
                logger.error("Gemini Live receive error: %s", type(exc).__name__)
                yield LiveVoiceEvent(
                    kind="error",
                    text="Real-time voice session disconnected unexpectedly.",
                )
                return

    @staticmethod
    def _parse_server_message(message: Any) -> list[LiveVoiceEvent]:
        events: list[LiveVoiceEvent] = []

        server_content = getattr(message, "server_content", None)
        if server_content is not None:
            if getattr(server_content, "interrupted", False):
                events.append(LiveVoiceEvent(kind="interrupted"))

            input_tx = getattr(server_content, "input_transcription", None)
            if input_tx and getattr(input_tx, "text", None):
                events.append(
                    LiveVoiceEvent(kind="input_transcript", text=str(input_tx.text))
                )

            output_tx = getattr(server_content, "output_transcription", None)
            if output_tx and getattr(output_tx, "text", None):
                events.append(
                    LiveVoiceEvent(kind="output_transcript", text=str(output_tx.text))
                )

            model_turn = getattr(server_content, "model_turn", None)
            if model_turn is not None:
                for part in getattr(model_turn, "parts", None) or []:
                    inline_data = getattr(part, "inline_data", None)
                    data = getattr(inline_data, "data", None) if inline_data else None
                    if isinstance(data, (bytes, bytearray)) and len(data) > 0:
                        events.append(
                            LiveVoiceEvent(kind="audio", audio_pcm24k=bytes(data))
                        )

            if getattr(server_content, "turn_complete", False):
                events.append(LiveVoiceEvent(kind="turn_complete"))

        tool_call = getattr(message, "tool_call", None)
        if tool_call is not None:
            raw_calls = getattr(tool_call, "function_calls", None) or []
            parsed_calls = [
                {
                    "id": getattr(fc, "id", None),
                    "name": str(getattr(fc, "name", "") or ""),
                    "args": dict(getattr(fc, "args", None) or {}),
                }
                for fc in raw_calls
            ]
            if parsed_calls:
                events.append(LiveVoiceEvent(kind="tool_call", tool_calls=parsed_calls))

        cancellation = getattr(message, "tool_call_cancellation", None)
        if cancellation is not None:
            ids = [str(i) for i in (getattr(cancellation, "ids", None) or [])]
            events.append(
                LiveVoiceEvent(kind="tool_call_cancellation", cancelled_ids=ids)
            )

        return events

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception as exc:
                logger.warning("Error closing Gemini Live session: %s", type(exc).__name__)
            finally:
                self._cm = None
                self._session = None
