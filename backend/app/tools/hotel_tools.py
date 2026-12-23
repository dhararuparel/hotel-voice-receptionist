"""Database-backed hotel operations and tool implementations."""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal
import logging
import secrets
from threading import Lock
from typing import Iterator

from sqlalchemy import and_, exists, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, joinedload

from app.agent.hotel_knowledge import get_hotel_knowledge as _lookup_hotel_knowledge
from app.models.hotel import Booking, GuestRequest, ROOM_STATUSES, REQUEST_STATUSES, Room
from app.tools.schemas import (
    BookingSummaryResponse,
    ConflictToolError,
    DatabaseToolError,
    GuestRequestListResponse,
    GuestRequestResponse,
    NotFoundToolError,
    RoomAvailabilityItem,
    RoomAvailabilityResponse,
    RoomListResponse,
    RoomPriceOption,
    RoomPricingResponse,
    RoomResponse,
    ToolResult,
    ValidationToolError,
    mask_email,
    normalize_request_type,
    normalize_room_type,
    to_float,
    validate_email,
    validate_phone,
    validate_stay_dates,
)

logger = logging.getLogger(__name__)

_REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_WRITE_LOCKS_GUARD = Lock()
_WRITE_LOCKS: dict[str, Lock] = {}


def _get_write_lock(db: Session) -> Lock:
    bind = db.get_bind()
    key = str(getattr(bind, "url", id(bind)))
    with _WRITE_LOCKS_GUARD:
        lock = _WRITE_LOCKS.get(key)
        if lock is None:
            lock = Lock()
            _WRITE_LOCKS[key] = lock
        return lock


@contextmanager
def _booking_write_transaction(db: Session) -> Iterator[None]:
    """Serialize booking availability check + insert across threads and SQLite writers."""
    lock = _get_write_lock(db)
    with lock:
        bind = db.get_bind()
        is_sqlite = bind.dialect.name == "sqlite"
        if is_sqlite:
            # Roll back any implicit read transaction so BEGIN IMMEDIATE starts cleanly.
            if db.in_transaction():
                db.rollback()
            conn = db.connection()
            # Ensure we issue BEGIN IMMEDIATE before reading availability.
            if conn.in_transaction():
                # SQLAlchemy autobegun a deferred transaction; rollback and re-execute via raw driver.
                db.rollback()
                raw_conn = db.connection().connection.driver_connection
                if raw_conn is not None and raw_conn.in_transaction:
                    raw_conn.rollback()
                db.execute(text("BEGIN IMMEDIATE"))
            else:
                db.execute(text("BEGIN IMMEDIATE"))
        yield


def _generate_unique_reference(
    db: Session,
    model: type[Booking] | type[GuestRequest],
    column_name: str,
    prefix: str,
    length: int = 8,
) -> str:
    column = getattr(model, column_name)
    for _ in range(10):
        token = "".join(secrets.choice(_REF_ALPHABET) for _ in range(length))
        candidate = f"{prefix}-{token}"
        existing = db.scalar(select(model.id).where(column == candidate))
        if existing is None:
            return candidate
    raise DatabaseToolError("Unable to generate a unique reference code. Please try again.")


def _serialize_room(room: Room) -> RoomResponse:
    return RoomResponse(
        id=room.id,
        room_number=room.room_number,
        room_type=room.room_type,  # type: ignore[arg-type]
        description=room.description,
        capacity=room.capacity,
        price_per_night=to_float(room.price_per_night),
        status=room.status,  # type: ignore[arg-type]
    )


def _serialize_booking(booking: Booking, room: Room) -> BookingSummaryResponse:
    nights = (booking.check_out - booking.check_in).days
    return BookingSummaryResponse(
        booking_reference=booking.booking_reference,
        guest_name=booking.guest_name,
        masked_email=mask_email(booking.guest_email),
        room_id=booking.room_id,
        room_number=room.room_number,
        room_type=room.room_type,  # type: ignore[arg-type]
        check_in=booking.check_in,
        check_out=booking.check_out,
        nights=nights,
        number_of_guests=booking.number_of_guests,
        price_per_night=to_float(room.price_per_night),
        total_price=to_float(booking.total_price),
        booking_status=booking.booking_status,  # type: ignore[arg-type]
        created_at=booking.created_at,
    )


def _serialize_guest_request(req: GuestRequest) -> GuestRequestResponse:
    return GuestRequestResponse(
        request_reference=req.request_reference,
        guest_name=req.guest_name,
        room_number=req.room_number,
        request_type=req.request_type,  # type: ignore[arg-type]
        description=req.description,
        status=req.status,  # type: ignore[arg-type]
        created_at=req.created_at,
    )


def list_rooms(
    db: Session,
    room_type: str | None = None,
    status: str | None = None,
) -> RoomListResponse:
    """List rooms from the database with optional filtering."""
    normalized_type = normalize_room_type(room_type)
    stmt = select(Room)
    if normalized_type is not None:
        stmt = stmt.where(Room.room_type == normalized_type)
    if status is not None and status.strip():
        cleaned_status = status.strip().lower()
        if cleaned_status not in ROOM_STATUSES:
            raise ValidationToolError(
                f"Invalid status '{status}'. Allowed values: {', '.join(ROOM_STATUSES)}."
            )
        stmt = stmt.where(Room.status == cleaned_status)
    stmt = stmt.order_by(Room.room_type.asc(), Room.room_number.asc())
    rooms = list(db.scalars(stmt).all())
    serialized = [_serialize_room(room) for room in rooms]
    return RoomListResponse(count=len(serialized), rooms=serialized)


def query_room_availability(
    db: Session,
    check_in: str | date,
    check_out: str | date,
    number_of_guests: int,
    room_type: str | None = None,
) -> RoomAvailabilityResponse:
    """Find genuinely available rooms matching capacity and non-overlapping bookings."""
    in_date, out_date, nights = validate_stay_dates(check_in, check_out)
    if not isinstance(number_of_guests, int) or isinstance(number_of_guests, bool) or number_of_guests < 1:
        raise ValidationToolError("number_of_guests must be a positive integer.")
    if number_of_guests > 20:
        raise ValidationToolError("For groups larger than 20 guests, please contact the front desk.")

    normalized_type = normalize_room_type(room_type)

    overlapping_booking_exists = exists(
        select(Booking.id).where(
            and_(
                Booking.room_id == Room.id,
                Booking.booking_status == "confirmed",
                Booking.check_in < out_date,
                Booking.check_out > in_date,
            )
        )
    )

    stmt = (
        select(Room)
        .where(
            Room.status == "available",
            Room.capacity >= number_of_guests,
            ~overlapping_booking_exists,
        )
    )
    if normalized_type is not None:
        stmt = stmt.where(Room.room_type == normalized_type)
    stmt = stmt.order_by(Room.price_per_night.asc(), Room.room_number.asc())

    available_rooms = list(db.scalars(stmt).all())
    items: list[RoomAvailabilityItem] = []
    for room in available_rooms:
        total = (Decimal(room.price_per_night) * nights).quantize(Decimal("0.01"))
        items.append(
            RoomAvailabilityItem(
                id=room.id,
                room_number=room.room_number,
                room_type=room.room_type,  # type: ignore[arg-type]
                description=room.description,
                capacity=room.capacity,
                price_per_night=to_float(room.price_per_night),
                status=room.status,  # type: ignore[arg-type]
                nights=nights,
                total_price=to_float(total),
            )
        )

    return RoomAvailabilityResponse(
        check_in=in_date,
        check_out=out_date,
        nights=nights,
        number_of_guests=number_of_guests,
        room_type=normalized_type,
        available_count=len(items),
        available_rooms=items,
    )


def query_room_pricing(
    db: Session,
    room_type: str,
    check_in: str | date,
    check_out: str | date,
) -> RoomPricingResponse:
    """Calculate actual room rates and totals from the database."""
    normalized_type = normalize_room_type(room_type)
    if normalized_type is None:
        raise ValidationToolError("room_type is required (Standard, Deluxe, or Suite).")
    in_date, out_date, nights = validate_stay_dates(check_in, check_out)

    stmt = (
        select(Room)
        .where(Room.room_type == normalized_type, Room.status == "available")
        .order_by(Room.price_per_night.asc(), Room.room_number.asc())
    )
    rooms = list(db.scalars(stmt).all())
    if not rooms:
        raise NotFoundToolError(
            f"No active rooms found for room_type '{normalized_type}'."
        )

    options: list[RoomPriceOption] = []
    nightly_rates: list[Decimal] = []
    totals: list[Decimal] = []
    for room in rooms:
        rate = Decimal(room.price_per_night).quantize(Decimal("0.01"))
        total = (rate * nights).quantize(Decimal("0.01"))
        nightly_rates.append(rate)
        totals.append(total)
        options.append(
            RoomPriceOption(
                room_id=room.id,
                room_number=room.room_number,
                capacity=room.capacity,
                description=room.description,
                price_per_night=to_float(rate),
                nights=nights,
                total_price=to_float(total),
            )
        )

    return RoomPricingResponse(
        room_type=normalized_type,
        check_in=in_date,
        check_out=out_date,
        nights=nights,
        min_price_per_night=to_float(min(nightly_rates)),
        max_price_per_night=to_float(max(nightly_rates)),
        min_total_price=to_float(min(totals)),
        max_total_price=to_float(max(totals)),
        options=options,
    )


def create_booking_record(
    db: Session,
    guest_name: str,
    guest_email: str,
    room_id: int,
    check_in: str | date,
    check_out: str | date,
    number_of_guests: int,
    guest_phone: str | None = None,
) -> BookingSummaryResponse:
    """Validate, re-check availability atomically, calculate price, and commit a booking."""
    if not isinstance(guest_name, str) or len(guest_name.strip()) < 2:
        raise ValidationToolError("guest_name is required (at least 2 characters).")
    cleaned_name = guest_name.strip()
    if len(cleaned_name) > 120:
        raise ValidationToolError("guest_name cannot exceed 120 characters.")

    cleaned_email = validate_email(guest_email)
    cleaned_phone = validate_phone(guest_phone)

    if not isinstance(room_id, int) or isinstance(room_id, bool) or room_id < 1:
        raise ValidationToolError("room_id must be a positive integer.")

    if (
        not isinstance(number_of_guests, int)
        or isinstance(number_of_guests, bool)
        or number_of_guests < 1
    ):
        raise ValidationToolError("number_of_guests must be a positive integer.")

    in_date, out_date, nights = validate_stay_dates(check_in, check_out)

    try:
        with _booking_write_transaction(db):
            room = db.scalar(select(Room).where(Room.id == room_id))
            if room is None:
                raise NotFoundToolError(f"Room with id {room_id} was not found.")
            if room.status != "available":
                raise ConflictToolError(
                    f"Room {room.room_number} is currently unavailable ({room.status})."
                )
            if number_of_guests > room.capacity:
                raise ValidationToolError(
                    f"Room {room.room_number} ({room.room_type}) accommodates up to "
                    f"{room.capacity} guest(s), but {number_of_guests} were requested."
                )

            overlap_id = db.scalar(
                select(Booking.id)
                .where(
                    and_(
                        Booking.room_id == room.id,
                        Booking.booking_status == "confirmed",
                        Booking.check_in < out_date,
                        Booking.check_out > in_date,
                    )
                )
                .limit(1)
            )
            if overlap_id is not None:
                raise ConflictToolError(
                    f"Room {room.room_number} is already booked for overlapping dates "
                    f"between {in_date.isoformat()} and {out_date.isoformat()}."
                )

            # Backend database is the sole source of truth for pricing.
            total_price = (Decimal(room.price_per_night) * nights).quantize(
                Decimal("0.01")
            )
            reference = _generate_unique_reference(
                db, Booking, "booking_reference", "GHR"
            )

            booking = Booking(
                booking_reference=reference,
                guest_name=cleaned_name,
                guest_email=cleaned_email,
                guest_phone=cleaned_phone,
                room_id=room.id,
                check_in=in_date,
                check_out=out_date,
                number_of_guests=number_of_guests,
                total_price=total_price,
                booking_status="confirmed",
            )
            db.add(booking)
            db.commit()
            db.refresh(booking)
            return _serialize_booking(booking, room)
    except (ValidationToolError, NotFoundToolError, ConflictToolError, DatabaseToolError):
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        logger.warning("Integrity error while creating booking: %s", type(exc).__name__)
        raise ConflictToolError(
            "Unable to complete reservation due to a booking conflict. Please try again."
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("Database error while creating booking: %s", type(exc).__name__)
        raise DatabaseToolError(
            "A database error occurred while saving your reservation. No booking was confirmed."
        ) from exc


def get_booking_by_reference(
    db: Session,
    booking_reference: str,
) -> BookingSummaryResponse:
    """Retrieve a booking summary by its unique reference code."""
    cleaned_ref = booking_reference.strip().upper()
    if not cleaned_ref:
        raise ValidationToolError("booking_reference is required.")

    booking = db.scalar(
        select(Booking)
        .options(joinedload(Booking.room))
        .where(Booking.booking_reference == cleaned_ref)
    )
    if booking is None or booking.room is None:
        raise NotFoundToolError(
            f"No reservation found with reference '{cleaned_ref}'."
        )
    return _serialize_booking(booking, booking.room)


def create_guest_request_record(
    db: Session,
    request_type: str,
    description: str,
    guest_name: str | None = None,
    room_number: str | None = None,
) -> GuestRequestResponse:
    """Validate and persist a guest service request."""
    normalized_type = normalize_request_type(request_type)
    if not isinstance(description, str) or len(description.strip()) < 3:
        raise ValidationToolError("description is required (at least 3 characters).")
    cleaned_desc = description.strip()
    if len(cleaned_desc) > 2000:
        raise ValidationToolError("description cannot exceed 2000 characters.")

    cleaned_name = guest_name.strip() if isinstance(guest_name, str) and guest_name.strip() else None
    if cleaned_name and len(cleaned_name) > 120:
        raise ValidationToolError("guest_name cannot exceed 120 characters.")

    cleaned_room = room_number.strip() if isinstance(room_number, str) and room_number.strip() else None
    if cleaned_room and len(cleaned_room) > 16:
        raise ValidationToolError("room_number cannot exceed 16 characters.")

    try:
        reference = _generate_unique_reference(
            db, GuestRequest, "request_reference", "REQ"
        )
        guest_request = GuestRequest(
            request_reference=reference,
            guest_name=cleaned_name,
            room_number=cleaned_room,
            request_type=normalized_type,
            description=cleaned_desc,
            status="pending",
        )
        db.add(guest_request)
        db.commit()
        db.refresh(guest_request)
        return _serialize_guest_request(guest_request)
    except (ValidationToolError, DatabaseToolError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("Database error while creating guest request: %s", type(exc).__name__)
        raise DatabaseToolError(
            "A database error occurred while submitting your request. Please try again."
        ) from exc


def list_guest_requests(
    db: Session,
    status: str | None = None,
    request_type: str | None = None,
    room_number: str | None = None,
) -> GuestRequestListResponse:
    """List guest service requests with optional filters."""
    stmt = select(GuestRequest)
    if status is not None and status.strip():
        cleaned_status = status.strip().lower()
        if cleaned_status not in REQUEST_STATUSES:
            raise ValidationToolError(
                f"Invalid status '{status}'. Allowed values: {', '.join(REQUEST_STATUSES)}."
            )
        stmt = stmt.where(GuestRequest.status == cleaned_status)
    if request_type is not None and request_type.strip():
        stmt = stmt.where(
            GuestRequest.request_type == normalize_request_type(request_type)
        )
    if room_number is not None and room_number.strip():
        stmt = stmt.where(GuestRequest.room_number == room_number.strip())

    stmt = stmt.order_by(GuestRequest.created_at.desc(), GuestRequest.id.desc())
    rows = list(db.scalars(stmt).all())
    serialized = [_serialize_guest_request(row) for row in rows]
    return GuestRequestListResponse(count=len(serialized), requests=serialized)


# ---------------------------------------------------------------------------
# Uniform receptionist domain tools (returning ToolResult for Gemini/agents)
# ---------------------------------------------------------------------------


def get_hotel_information(topic: str | None = None) -> ToolResult:
    """Tool 1: Retrieve structured hotel information from the knowledge base."""
    info = _lookup_hotel_knowledge(topic)
    return ToolResult(
        tool_name="get_hotel_information",
        operational=True,
        success=True,
        message="Retrieved Grand Horizon Resort information.",
        data=info,
    )


def check_room_availability(
    db: Session,
    check_in: str,
    check_out: str,
    number_of_guests: int,
    room_type: str | None = None,
) -> ToolResult:
    """Tool 2: Check genuine room availability against the SQLite database."""
    try:
        result = query_room_availability(
            db=db,
            check_in=check_in,
            check_out=check_out,
            number_of_guests=number_of_guests,
            room_type=room_type,
        )
        summary = (
            f"Found {result.available_count} available room(s) for {number_of_guests} guest(s) "
            f"from {result.check_in.isoformat()} to {result.check_out.isoformat()} "
            f"({result.nights} night(s))."
            if result.available_count > 0
            else (
                f"No rooms are available for {number_of_guests} guest(s) from "
                f"{result.check_in.isoformat()} to {result.check_out.isoformat()}."
            )
        )
        return ToolResult(
            tool_name="check_room_availability",
            operational=True,
            success=True,
            message=summary,
            data=result.model_dump(mode="json"),
        )
    except Exception as exc:
        if hasattr(exc, "error_code") and hasattr(exc, "message"):
            return ToolResult(
                tool_name="check_room_availability",
                operational=True,
                success=False,
                message=exc.message,
                error_code=exc.error_code,
            )
        logger.error("Unexpected error in check_room_availability: %s", type(exc).__name__)
        return ToolResult(
            tool_name="check_room_availability",
            operational=True,
            success=False,
            message="Unable to check room availability right now.",
            error_code="database_error",
        )


def get_room_price(
    db: Session,
    room_type: str,
    check_in: str,
    check_out: str,
) -> ToolResult:
    """Tool 3: Retrieve live room rates and calculated stay totals from SQLite."""
    try:
        result = query_room_pricing(
            db=db,
            room_type=room_type,
            check_in=check_in,
            check_out=check_out,
        )
        if result.min_total_price == result.max_total_price:
            summary = (
                f"{result.room_type} rooms are ${result.min_price_per_night:.2f}/night "
                f"(${result.min_total_price:.2f} total for {result.nights} night(s))."
            )
        else:
            summary = (
                f"{result.room_type} rooms range from ${result.min_price_per_night:.2f} to "
                f"${result.max_price_per_night:.2f}/night "
                f"(${result.min_total_price:.2f} to ${result.max_total_price:.2f} total "
                f"for {result.nights} night(s))."
            )
        return ToolResult(
            tool_name="get_room_price",
            operational=True,
            success=True,
            message=summary,
            data=result.model_dump(mode="json"),
        )
    except Exception as exc:
        if hasattr(exc, "error_code") and hasattr(exc, "message"):
            return ToolResult(
                tool_name="get_room_price",
                operational=True,
                success=False,
                message=exc.message,
                error_code=exc.error_code,
            )
        logger.error("Unexpected error in get_room_price: %s", type(exc).__name__)
        return ToolResult(
            tool_name="get_room_price",
            operational=True,
            success=False,
            message="Unable to retrieve room pricing right now.",
            error_code="database_error",
        )


def create_booking(
    db: Session,
    guest_name: str,
    guest_email: str,
    room_id: int,
    check_in: str,
    check_out: str,
    number_of_guests: int,
    guest_phone: str | None = None,
) -> ToolResult:
    """Tool 4: Create a confirmed reservation atomically in SQLite."""
    try:
        booking = create_booking_record(
            db=db,
            guest_name=guest_name,
            guest_email=guest_email,
            guest_phone=guest_phone,
            room_id=room_id,
            check_in=check_in,
            check_out=check_out,
            number_of_guests=number_of_guests,
        )
        return ToolResult(
            tool_name="create_booking",
            operational=True,
            success=True,
            message=(
                f"Reservation confirmed! Booking reference {booking.booking_reference} "
                f"for Room {booking.room_number} ({booking.room_type}) from "
                f"{booking.check_in.isoformat()} to {booking.check_out.isoformat()}, "
                f"total ${booking.total_price:.2f}."
            ),
            data=booking.model_dump(mode="json"),
        )
    except Exception as exc:
        if hasattr(exc, "error_code") and hasattr(exc, "message"):
            return ToolResult(
                tool_name="create_booking",
                operational=True,
                success=False,
                message=exc.message,
                error_code=exc.error_code,
            )
        logger.error("Unexpected error in create_booking: %s", type(exc).__name__)
        return ToolResult(
            tool_name="create_booking",
            operational=True,
            success=False,
            message="Unable to create the booking right now. No reservation was confirmed.",
            error_code="database_error",
        )


def submit_guest_request(
    db: Session,
    request_type: str,
    description: str,
    guest_name: str | None = None,
    room_number: str | None = None,
) -> ToolResult:
    """Tool 5: Save a guest service request in SQLite and return its reference."""
    try:
        req = create_guest_request_record(
            db=db,
            guest_name=guest_name,
            room_number=room_number,
            request_type=request_type,
            description=description,
        )
        return ToolResult(
            tool_name="submit_guest_request",
            operational=True,
            success=True,
            message=(
                f"Guest request submitted successfully. Reference: {req.request_reference} "
                f"(status: {req.status})."
            ),
            data=req.model_dump(mode="json"),
        )
    except Exception as exc:
        if hasattr(exc, "error_code") and hasattr(exc, "message"):
            return ToolResult(
                tool_name="submit_guest_request",
                operational=True,
                success=False,
                message=exc.message,
                error_code=exc.error_code,
            )
        logger.error("Unexpected error in submit_guest_request: %s", type(exc).__name__)
        return ToolResult(
            tool_name="submit_guest_request",
            operational=True,
            success=False,
            message="Unable to submit the guest request right now.",
            error_code="database_error",
        )
