"""Pydantic schemas and typed exceptions for hotel operations and tools."""

from datetime import date, datetime
from decimal import Decimal
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.hotel import (
    BookingStatus,
    REQUEST_TYPES,
    ROOM_TYPES,
    RequestStatus,
    RequestType,
    RoomStatus,
    RoomType,
)

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_REGEX = re.compile(r"^[0-9+\-().\s]{6,32}$")


class ToolError(Exception):
    """Base domain error raised by hotel tool operations."""

    status_code: int = 500
    error_code: str = "tool_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ValidationToolError(ToolError):
    """Raised when tool or API input fails domain validation."""

    status_code = 400
    error_code = "validation_error"


class NotFoundToolError(ToolError):
    """Raised when a requested room, booking, or record does not exist."""

    status_code = 404
    error_code = "not_found"


class ConflictToolError(ToolError):
    """Raised when a room is unavailable or a booking conflict occurs."""

    status_code = 409
    error_code = "conflict"


class DatabaseToolError(ToolError):
    """Raised when a database operation fails unexpectedly."""

    status_code = 503
    error_code = "database_error"


class ToolResult(BaseModel):
    """Uniform return contract for receptionist domain tools."""

    tool_name: str
    operational: bool
    success: bool = True
    message: str
    data: dict[str, Any] | None = None
    error_code: str | None = None


def normalize_room_type(value: str | None) -> RoomType | None:
    """Normalize a room type string to Standard, Deluxe, or Suite."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    lookup = {item.lower(): item for item in ROOM_TYPES}
    normalized = lookup.get(cleaned.lower())
    if normalized is None:
        raise ValidationToolError(
            f"Invalid room_type '{value}'. Allowed values are: {', '.join(ROOM_TYPES)}."
        )
    return normalized  # type: ignore[return-value]


def normalize_request_type(value: str) -> RequestType:
    """Normalize a guest request type to a supported enum string."""
    cleaned = value.strip().lower().replace("-", "_").replace(" ", "_")
    if cleaned not in REQUEST_TYPES:
        raise ValidationToolError(
            f"Invalid request_type '{value}'. Allowed values are: {', '.join(REQUEST_TYPES)}."
        )
    return cleaned  # type: ignore[return-value]


def parse_iso_date(value: str | date, field_name: str) -> date:
    """Parse an ISO date (YYYY-MM-DD) or validate a date instance."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValidationToolError(f"{field_name} is required in YYYY-MM-DD format.")
    cleaned = value.strip()
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValidationToolError(
            f"Invalid {field_name} '{value}'. Please use YYYY-MM-DD format."
        ) from exc


def validate_stay_dates(
    check_in: str | date,
    check_out: str | date,
    *,
    require_future_or_today: bool = True,
) -> tuple[date, date, int]:
    """Validate check-in/check-out dates and return (check_in, check_out, nights)."""
    in_date = parse_iso_date(check_in, "check_in")
    out_date = parse_iso_date(check_out, "check_out")
    if require_future_or_today and in_date < date.today():
        raise ValidationToolError(
            f"check_in ({in_date.isoformat()}) cannot be in the past."
        )
    if out_date <= in_date:
        raise ValidationToolError(
            "check_out must be at least one day after check_in."
        )
    nights = (out_date - in_date).days
    if nights > 365:
        raise ValidationToolError("Stay duration cannot exceed 365 nights.")
    return in_date, out_date, nights


def validate_email(value: str) -> str:
    """Validate and normalize a guest email address."""
    if not isinstance(value, str):
        raise ValidationToolError("guest_email must be a valid email address.")
    cleaned = value.strip().lower()
    if not cleaned or len(cleaned) > 254 or not EMAIL_REGEX.match(cleaned):
        raise ValidationToolError(
            f"Invalid guest_email '{value}'. Please provide a valid email address."
        )
    return cleaned


def validate_phone(value: str | None) -> str | None:
    """Validate and normalize an optional guest phone number."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 32 or not PHONE_REGEX.match(cleaned):
        raise ValidationToolError(
            "Invalid guest_phone format. Please enter 6-32 digits and standard phone symbols."
        )
    return cleaned


def mask_email(email: str) -> str:
    """Mask an email address for non-authenticated lookup responses."""
    if "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    if len(local) <= 1:
        return f"*@{domain}"
    return f"{local[0]}{'*' * min(3, len(local) - 1)}@{domain}"


class RoomResponse(BaseModel):
    """Serialized room record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    room_number: str
    room_type: RoomType
    description: str
    capacity: int
    price_per_night: float
    status: RoomStatus


class RoomListResponse(BaseModel):
    """Response body for GET /api/rooms."""

    count: int
    rooms: list[RoomResponse]


class RoomAvailabilityItem(RoomResponse):
    """Available room enriched with calculated stay pricing."""

    nights: int
    total_price: float


class RoomAvailabilityResponse(BaseModel):
    """Response body for GET /api/rooms/availability."""

    check_in: date
    check_out: date
    nights: int
    number_of_guests: int
    room_type: RoomType | None = None
    available_count: int
    available_rooms: list[RoomAvailabilityItem]


class RoomPriceOption(BaseModel):
    """Pricing breakdown for a specific room matching the requested type."""

    room_id: int
    room_number: str
    capacity: int
    description: str
    price_per_night: float
    nights: int
    total_price: float


class RoomPricingResponse(BaseModel):
    """Response body for GET /api/rooms/pricing."""

    room_type: RoomType
    check_in: date
    check_out: date
    nights: int
    currency: Literal["USD"] = "USD"
    min_price_per_night: float
    max_price_per_night: float
    min_total_price: float
    max_total_price: float
    options: list[RoomPriceOption]


class BookingCreateRequest(BaseModel):
    """Incoming request body for POST /api/bookings."""

    guest_name: str = Field(..., min_length=2, max_length=120)
    guest_email: str = Field(..., min_length=3, max_length=254)
    guest_phone: str | None = Field(default=None, max_length=32)
    room_id: int = Field(..., ge=1)
    check_in: date
    check_out: date
    number_of_guests: int = Field(..., ge=1, le=20)

    @field_validator("guest_name")
    @classmethod
    def clean_guest_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("guest_name must be at least 2 characters.")
        return cleaned

    @field_validator("guest_email")
    @classmethod
    def clean_guest_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not EMAIL_REGEX.match(cleaned):
            raise ValueError("guest_email must be a valid email address.")
        return cleaned

    @field_validator("guest_phone")
    @classmethod
    def clean_guest_phone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not PHONE_REGEX.match(cleaned):
            raise ValueError("guest_phone format is invalid.")
        return cleaned


class BookingSummaryResponse(BaseModel):
    """Booking summary returned on confirmation and reference lookup."""

    booking_reference: str
    guest_name: str
    masked_email: str
    room_id: int
    room_number: str
    room_type: RoomType
    check_in: date
    check_out: date
    nights: int
    number_of_guests: int
    price_per_night: float
    total_price: float
    currency: Literal["USD"] = "USD"
    booking_status: BookingStatus
    created_at: datetime


class GuestRequestCreateRequest(BaseModel):
    """Incoming request body for POST /api/guest-requests."""

    guest_name: str | None = Field(default=None, max_length=120)
    room_number: str | None = Field(default=None, max_length=16)
    request_type: RequestType
    description: str = Field(..., min_length=3, max_length=2000)

    @field_validator("guest_name", "room_number")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("description must be at least 3 characters.")
        return cleaned


class GuestRequestResponse(BaseModel):
    """Serialized guest service request record."""

    model_config = ConfigDict(from_attributes=True)

    request_reference: str
    guest_name: str | None = None
    room_number: str | None = None
    request_type: RequestType
    description: str
    status: RequestStatus
    created_at: datetime


class GuestRequestListResponse(BaseModel):
    """Response body for GET /api/guest-requests."""

    count: int
    requests: list[GuestRequestResponse]


def to_float(value: Decimal | float | int) -> float:
    """Convert numeric money values to 2-decimal floats for JSON serialization."""
    return float(Decimal(str(value)).quantize(Decimal("0.01")))
