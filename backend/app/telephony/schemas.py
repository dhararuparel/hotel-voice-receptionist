"""Pydantic response schemas for phone receptionist status and call history APIs."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.hotel import CallStatus, TransferStatus

PhoneReceptionistState = Literal[
    "available",
    "unconfigured",
    "in_call",
    "degraded",
]


class TelephonyStatusResponse(BaseModel):
    """Non-secret configuration and live status summary for the phone system."""

    status: PhoneReceptionistState
    provider: str = "exotel"
    telephony_configured: bool
    voice_provider: str
    voice_model: str
    voice_live_configured: bool
    configured_number_masked: str | None = None
    transfer_configured: bool
    sample_rate_hz: int
    active_call_count: int
    recent_call_count: int
    setup_notes: list[str] = Field(default_factory=list)


class PhoneCallResponse(BaseModel):
    """Serialized metadata for an inbound phone call (no raw audio or PII)."""

    provider_call_id: str
    session_id: str
    provider: str
    caller_masked: str | None = None
    called_number: str | None = None
    status: CallStatus
    started_at: datetime
    ended_at: datetime | None = None
    duration_seconds: int | None = None
    escalation_requested: bool
    transfer_status: TransferStatus
    transfer_target_masked: str | None = None
    booking_references: list[str] = Field(default_factory=list)
    request_references: list[str] = Field(default_factory=list)
    tools_executed: list[str] = Field(default_factory=list)
    error_summary: str | None = None


class PhoneCallListResponse(BaseModel):
    """Response body for GET /api/telephony/calls."""

    count: int
    active_count: int
    calls: list[PhoneCallResponse]


class TransferDecisionResponse(BaseModel):
    """Decision metadata for Exotel Passthru call transfer routing."""

    provider_call_id: str
    transfer_requested: bool
    transfer_status: TransferStatus
    transfer_available: bool
    action: Literal["transfer", "end_call"]
