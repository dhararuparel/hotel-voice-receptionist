"""SQLAlchemy ORM models for Grand Horizon Resort hotel operations."""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base

ROOM_TYPES: tuple[str, ...] = ("Standard", "Deluxe", "Suite")
RoomType = Literal["Standard", "Deluxe", "Suite"]

ROOM_STATUSES: tuple[str, ...] = ("available", "maintenance", "out_of_service")
RoomStatus = Literal["available", "maintenance", "out_of_service"]

BOOKING_STATUSES: tuple[str, ...] = ("confirmed", "cancelled")
BookingStatus = Literal["confirmed", "cancelled"]

REQUEST_TYPES: tuple[str, ...] = (
    "housekeeping",
    "maintenance",
    "room_service",
    "general_assistance",
)
RequestType = Literal[
    "housekeeping",
    "maintenance",
    "room_service",
    "general_assistance",
]

REQUEST_STATUSES: tuple[str, ...] = ("pending", "in_progress", "completed")
RequestStatus = Literal["pending", "in_progress", "completed"]

CALL_STATUSES: tuple[str, ...] = (
    "connecting",
    "in_call",
    "processing",
    "completed",
    "failed",
    "transferred",
)
CallStatus = Literal[
    "connecting",
    "in_call",
    "processing",
    "completed",
    "failed",
    "transferred",
]

TRANSFER_STATUSES: tuple[str, ...] = (
    "not_requested",
    "pending_transfer",
    "transferred",
    "callback_scheduled",
    "unavailable",
)
TransferStatus = Literal[
    "not_requested",
    "pending_transfer",
    "transferred",
    "callback_scheduled",
    "unavailable",
]


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class Room(Base):
    """Hotel room inventory record."""

    __tablename__ = "rooms"
    __table_args__ = (
        CheckConstraint(
            "room_type IN ('Standard', 'Deluxe', 'Suite')",
            name="ck_rooms_room_type",
        ),
        CheckConstraint("capacity >= 1", name="ck_rooms_capacity_positive"),
        CheckConstraint("price_per_night > 0", name="ck_rooms_price_positive"),
        CheckConstraint(
            "status IN ('available', 'maintenance', 'out_of_service')",
            name="ck_rooms_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    room_number: Mapped[str] = mapped_column(
        String(16), unique=True, nullable=False, index=True
    )
    room_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    price_per_night: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="available", server_default="available"
    )

    bookings: Mapped[list["Booking"]] = relationship(
        "Booking", back_populates="room"
    )


class Booking(Base):
    """Persisted guest reservation record."""

    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("check_out > check_in", name="ck_bookings_valid_dates"),
        CheckConstraint(
            "number_of_guests >= 1", name="ck_bookings_guests_positive"
        ),
        CheckConstraint("total_price > 0", name="ck_bookings_total_price_positive"),
        CheckConstraint(
            "booking_status IN ('confirmed', 'cancelled')",
            name="ck_bookings_status",
        ),
        Index(
            "ix_bookings_room_status_dates",
            "room_id",
            "booking_status",
            "check_in",
            "check_out",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    booking_reference: Mapped[str] = mapped_column(
        String(24), unique=True, nullable=False, index=True
    )
    guest_name: Mapped[str] = mapped_column(String(120), nullable=False)
    guest_email: Mapped[str] = mapped_column(String(254), nullable=False)
    guest_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    room_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("rooms.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    check_in: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    check_out: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    number_of_guests: Mapped[int] = mapped_column(Integer, nullable=False)
    total_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    booking_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="confirmed", server_default="confirmed"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    room: Mapped["Room"] = relationship("Room", back_populates="bookings")


class GuestRequest(Base):
    """Persisted guest service or assistance request."""

    __tablename__ = "guest_requests"
    __table_args__ = (
        CheckConstraint(
            "request_type IN ('housekeeping', 'maintenance', 'room_service', 'general_assistance')",
            name="ck_guest_requests_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'in_progress', 'completed')",
            name="ck_guest_requests_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_reference: Mapped[str] = mapped_column(
        String(24), unique=True, nullable=False, index=True
    )
    guest_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    room_number: Mapped[str | None] = mapped_column(String(16), nullable=True)
    request_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default="pending"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class PhoneCall(Base):
    """Metadata record for an inbound AI phone call (no raw audio stored)."""

    __tablename__ = "phone_calls"
    __table_args__ = (
        CheckConstraint(
            "status IN ('connecting', 'in_call', 'processing', 'completed', 'failed', 'transferred')",
            name="ck_phone_calls_status",
        ),
        CheckConstraint(
            "transfer_status IN ('not_requested', 'pending_transfer', 'transferred', 'callback_scheduled', 'unavailable')",
            name="ck_phone_calls_transfer_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_call_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    stream_sid: Mapped[str | None] = mapped_column(String(128), nullable=True)
    session_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="exotel", server_default="exotel"
    )
    caller_masked: Mapped[str | None] = mapped_column(String(32), nullable=True)
    called_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="connecting", server_default="connecting", index=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    escalation_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )
    transfer_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_requested",
        server_default="not_requested",
    )
    transfer_target_masked: Mapped[str | None] = mapped_column(String(32), nullable=True)
    booking_references: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_references: Mapped[str | None] = mapped_column(Text, nullable=True)
    tools_executed: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_summary: Mapped[str | None] = mapped_column(String(256), nullable=True)
