"""Modular real-time telephony package (Exotel AgentStream + Gemini Live)."""

from app.telephony.audio import (
    AudioFormatError,
    ExotelAudioChunker,
    SUPPORTED_SAMPLE_RATES,
    decode_base64_pcm,
    encode_base64_pcm,
    frame_bytes_for_rate,
    mask_phone_number,
    resample_pcm16,
    validate_pcm16,
)
from app.telephony.call_manager import ActiveCallState, CallManager
from app.telephony.schemas import (
    PhoneCallListResponse,
    PhoneCallResponse,
    TelephonyStatusResponse,
    TransferDecisionResponse,
)
from app.telephony.security import (
    SimpleRateLimiter,
    verify_hmac_signature,
    verify_webhook_token,
)
from app.telephony.voice_engine import (
    GEMINI_LIVE_INPUT_RATE,
    GEMINI_LIVE_OUTPUT_RATE,
    GeminiLiveVoiceSession,
    LiveVoiceEvent,
    PHONE_TOOL_DECLARATIONS,
    RealtimeVoiceSession,
    build_phone_system_prompt,
)

__all__ = [
    "ActiveCallState",
    "AudioFormatError",
    "CallManager",
    "ExotelAudioChunker",
    "GEMINI_LIVE_INPUT_RATE",
    "GEMINI_LIVE_OUTPUT_RATE",
    "GeminiLiveVoiceSession",
    "LiveVoiceEvent",
    "PHONE_TOOL_DECLARATIONS",
    "PhoneCallListResponse",
    "PhoneCallResponse",
    "RealtimeVoiceSession",
    "SUPPORTED_SAMPLE_RATES",
    "SimpleRateLimiter",
    "TelephonyStatusResponse",
    "TransferDecisionResponse",
    "build_phone_system_prompt",
    "decode_base64_pcm",
    "encode_base64_pcm",
    "frame_bytes_for_rate",
    "mask_phone_number",
    "resample_pcm16",
    "validate_pcm16",
    "verify_hmac_signature",
    "verify_webhook_token",
]
