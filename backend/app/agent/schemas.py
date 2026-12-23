"""Pydantic schemas for receptionist chat API and Gemini structured output."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.tools.schemas import BookingSummaryResponse, GuestRequestResponse

IntentType = Literal[
    "greeting",
    "hotel_information",
    "room_availability",
    "room_pricing",
    "booking",
    "guest_request",
    "complaint",
    "general_question",
    "human_assistance",
]

VALID_INTENTS: tuple[IntentType, ...] = (
    "greeting",
    "hotel_information",
    "room_availability",
    "room_pricing",
    "booking",
    "guest_request",
    "complaint",
    "general_question",
    "human_assistance",
)


class ReceptionistLLMOutput(BaseModel):
    """Structured JSON output format supported alongside natural tool replies."""

    reply: str = Field(..., min_length=1, description="Natural receptionist reply")
    intent: IntentType = Field(..., description="Primary classified guest intent")

    @field_validator("reply")
    @classmethod
    def strip_reply(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Model reply cannot be empty.")
        return cleaned


class ChatRequest(BaseModel):
    """Incoming request body for POST /api/chat."""

    session_id: str = Field(..., min_length=1, max_length=128)
    message: str = Field(..., min_length=1, max_length=2000)

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("session_id must not be empty.")
        allowed = set(
            "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."
        )
        if not all(ch in allowed for ch in cleaned):
            raise ValueError(
                "session_id may only contain letters, numbers, hyphens, underscores, and dots."
            )
        return cleaned

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("message must not be empty.")
        return cleaned


class ChatResponse(BaseModel):
    """Successful response body for POST /api/chat."""

    session_id: str
    reply: str
    intent: IntentType
    success: bool = True
    tools_used: list[str] = Field(default_factory=list)
    booking: BookingSummaryResponse | None = None
    guest_request: GuestRequestResponse | None = None


class ChatErrorResponse(BaseModel):
    """Structured error response body for POST /api/chat failures."""

    session_id: str | None = None
    error: str
    success: bool = False
