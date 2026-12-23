from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agent import (
    ChatErrorResponse,
    ChatRequest,
    ChatResponse,
    ReceptionistAgent,
    ReceptionistError,
)
from app.config import get_settings
from app.database import get_db
from app.tools import (
    BookingCreateRequest,
    BookingSummaryResponse,
    GuestRequestCreateRequest,
    GuestRequestListResponse,
    GuestRequestResponse,
    RoomAvailabilityResponse,
    RoomListResponse,
    RoomPricingResponse,
    ToolError,
    create_booking_record,
    create_guest_request_record,
    get_booking_by_reference,
    list_guest_requests,
    list_rooms,
    query_room_availability,
    query_room_pricing,
)

router = APIRouter(prefix="/api")


class HealthResponse(BaseModel):
    status: str
    service: str


@lru_cache
def get_receptionist_agent() -> ReceptionistAgent:
    """Provide a singleton receptionist agent holding bounded session memory."""
    return ReceptionistAgent(settings=get_settings())


def _raise_http_for_tool_error(exc: ToolError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/health", response_model=HealthResponse, tags=["health"])
def health_check() -> HealthResponse:
    """Return service health status."""
    settings = get_settings()
    return HealthResponse(status="ok", service=settings.app_name)


@router.post(
    "/chat",
    response_model=ChatResponse,
    responses={
        429: {"model": ChatErrorResponse},
        502: {"model": ChatErrorResponse},
        503: {"model": ChatErrorResponse},
    },
    tags=["chat"],
)
def chat_with_receptionist(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    agent: ReceptionistAgent = Depends(get_receptionist_agent),
) -> ChatResponse | JSONResponse:
    """Send a guest message to the Grand Horizon Resort AI receptionist."""
    try:
        return agent.handle_message(
            session_id=payload.session_id,
            message=payload.message,
            db=db,
        )
    except ReceptionistError as exc:
        error_payload = ChatErrorResponse(
            session_id=payload.session_id,
            error=exc.public_message,
            success=False,
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload.model_dump(),
        )


@router.get("/rooms", response_model=RoomListResponse, tags=["rooms"])
def get_rooms(
    room_type: str | None = Query(
        default=None,
        description="Optional filter: Standard, Deluxe, or Suite.",
    ),
    room_status: str | None = Query(
        default=None,
        alias="status",
        description="Optional filter: available, maintenance, or out_of_service.",
    ),
    db: Session = Depends(get_db),
) -> RoomListResponse:
    """List hotel rooms from the database."""
    try:
        return list_rooms(db=db, room_type=room_type, status=room_status)
    except ToolError as exc:
        _raise_http_for_tool_error(exc)


@router.get(
    "/rooms/availability",
    response_model=RoomAvailabilityResponse,
    tags=["rooms"],
)
def get_room_availability(
    check_in: str = Query(..., description="Check-in date (YYYY-MM-DD)."),
    check_out: str = Query(..., description="Check-out date (YYYY-MM-DD)."),
    number_of_guests: int = Query(..., ge=1, le=20, description="Number of guests."),
    room_type: str | None = Query(
        default=None,
        description="Optional room type filter: Standard, Deluxe, or Suite.",
    ),
    db: Session = Depends(get_db),
) -> RoomAvailabilityResponse:
    """Check available rooms for the given dates, capacity, and optional room type."""
    try:
        return query_room_availability(
            db=db,
            check_in=check_in,
            check_out=check_out,
            number_of_guests=number_of_guests,
            room_type=room_type,
        )
    except ToolError as exc:
        _raise_http_for_tool_error(exc)


@router.get(
    "/rooms/pricing",
    response_model=RoomPricingResponse,
    tags=["rooms"],
)
def get_room_pricing(
    room_type: str = Query(..., description="Room type: Standard, Deluxe, or Suite."),
    check_in: str = Query(..., description="Check-in date (YYYY-MM-DD)."),
    check_out: str = Query(..., description="Check-out date (YYYY-MM-DD)."),
    db: Session = Depends(get_db),
) -> RoomPricingResponse:
    """Retrieve live room rates and calculated stay pricing from the database."""
    try:
        return query_room_pricing(
            db=db,
            room_type=room_type,
            check_in=check_in,
            check_out=check_out,
        )
    except ToolError as exc:
        _raise_http_for_tool_error(exc)


@router.post(
    "/bookings",
    response_model=BookingSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["bookings"],
)
def create_booking_endpoint(
    payload: BookingCreateRequest,
    db: Session = Depends(get_db),
) -> BookingSummaryResponse:
    """Create a confirmed hotel booking with backend pricing and overlap checks."""
    try:
        return create_booking_record(
            db=db,
            guest_name=payload.guest_name,
            guest_email=payload.guest_email,
            guest_phone=payload.guest_phone,
            room_id=payload.room_id,
            check_in=payload.check_in,
            check_out=payload.check_out,
            number_of_guests=payload.number_of_guests,
        )
    except ToolError as exc:
        _raise_http_for_tool_error(exc)


@router.get(
    "/bookings/{booking_reference}",
    response_model=BookingSummaryResponse,
    tags=["bookings"],
)
def get_booking_endpoint(
    booking_reference: str,
    db: Session = Depends(get_db),
) -> BookingSummaryResponse:
    """Retrieve non-sensitive booking confirmation details by booking reference."""
    try:
        return get_booking_by_reference(db=db, booking_reference=booking_reference)
    except ToolError as exc:
        _raise_http_for_tool_error(exc)


@router.post(
    "/guest-requests",
    response_model=GuestRequestResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["guest-requests"],
)
def create_guest_request_endpoint(
    payload: GuestRequestCreateRequest,
    db: Session = Depends(get_db),
) -> GuestRequestResponse:
    """Submit a new guest service request."""
    try:
        return create_guest_request_record(
            db=db,
            guest_name=payload.guest_name,
            room_number=payload.room_number,
            request_type=payload.request_type,
            description=payload.description,
        )
    except ToolError as exc:
        _raise_http_for_tool_error(exc)


@router.get(
    "/guest-requests",
    response_model=GuestRequestListResponse,
    tags=["guest-requests"],
)
def get_guest_requests_endpoint(
    request_status: str | None = Query(
        default=None,
        alias="status",
        description="Optional filter: pending, in_progress, or completed.",
    ),
    request_type: str | None = Query(
        default=None,
        description="Optional filter: housekeeping, maintenance, room_service, or general_assistance.",
    ),
    room_number: str | None = Query(
        default=None,
        description="Optional room number filter.",
    ),
    db: Session = Depends(get_db),
) -> GuestRequestListResponse:
    """List persisted guest service requests."""
    try:
        return list_guest_requests(
            db=db,
            status=request_status,
            request_type=request_type,
            room_number=room_number,
        )
    except ToolError as exc:
        _raise_http_for_tool_error(exc)
