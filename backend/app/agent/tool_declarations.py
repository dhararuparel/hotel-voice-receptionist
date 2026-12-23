"""Google Gen AI function declarations and backend tool dispatcher."""

import re
from typing import Any

from google.genai import types
from sqlalchemy.orm import Session

from app.tools.hotel_tools import (
    check_room_availability,
    create_booking,
    get_hotel_information,
    get_room_price,
    submit_guest_request,
)
from app.tools.schemas import ToolResult

HOTEL_TOOL_DECLARATIONS: list[types.FunctionDeclaration] = [
    types.FunctionDeclaration(
        name="get_hotel_information",
        description=(
            "Retrieve structured information about Grand Horizon Resort including "
            "check-in/check-out hours, breakfast, swimming pool, restaurants, spa, "
            "policies, Wi-Fi, parking, guest services, and room category overviews."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "topic": types.Schema(
                    type=types.Type.STRING,
                    description=(
                        "Optional topic such as 'hours', 'facilities', 'dining', "
                        "'policies', 'services', or 'rooms'. Omit for all information."
                    ),
                ),
            },
        ),
    ),
    types.FunctionDeclaration(
        name="check_room_availability",
        description=(
            "Check genuinely available hotel rooms in the database for specific dates "
            "and guest count. Always call this before claiming rooms are available or "
            "before calling create_booking."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "check_in": types.Schema(
                    type=types.Type.STRING,
                    description="Check-in date in YYYY-MM-DD format.",
                ),
                "check_out": types.Schema(
                    type=types.Type.STRING,
                    description="Check-out date in YYYY-MM-DD format (must be after check_in).",
                ),
                "number_of_guests": types.Schema(
                    type=types.Type.INTEGER,
                    description="Total number of guests staying (positive integer).",
                ),
                "room_type": types.Schema(
                    type=types.Type.STRING,
                    enum=["Standard", "Deluxe", "Suite"],
                    description="Optional room type filter: Standard, Deluxe, or Suite.",
                ),
            },
            required=["check_in", "check_out", "number_of_guests"],
        ),
    ),
    types.FunctionDeclaration(
        name="get_room_price",
        description=(
            "Retrieve live nightly room rates and calculated total price breakdown "
            "from the database for a room type and date range. Never invent prices."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "room_type": types.Schema(
                    type=types.Type.STRING,
                    enum=["Standard", "Deluxe", "Suite"],
                    description="Room category: Standard, Deluxe, or Suite.",
                ),
                "check_in": types.Schema(
                    type=types.Type.STRING,
                    description="Check-in date in YYYY-MM-DD format.",
                ),
                "check_out": types.Schema(
                    type=types.Type.STRING,
                    description="Check-out date in YYYY-MM-DD format.",
                ),
            },
            required=["room_type", "check_in", "check_out"],
        ),
    ),
    types.FunctionDeclaration(
        name="create_booking",
        description=(
            "Create a confirmed reservation in the SQLite database. ONLY call this tool "
            "AFTER: (1) checking room availability with check_room_availability, "
            "(2) collecting guest_name, guest_email, room_id, check_in, check_out, and "
            "number_of_guests, (3) summarizing all details and exact database total price "
            "to the guest, and (4) receiving explicit confirmation from the guest in a "
            "subsequent message. Never pass a price; total price is computed by the backend."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "guest_name": types.Schema(
                    type=types.Type.STRING,
                    description="Full name of the guest.",
                ),
                "guest_email": types.Schema(
                    type=types.Type.STRING,
                    description="Valid email address of the guest.",
                ),
                "room_id": types.Schema(
                    type=types.Type.INTEGER,
                    description="Exact numeric id of an available room returned by check_room_availability.",
                ),
                "check_in": types.Schema(
                    type=types.Type.STRING,
                    description="Check-in date in YYYY-MM-DD format.",
                ),
                "check_out": types.Schema(
                    type=types.Type.STRING,
                    description="Check-out date in YYYY-MM-DD format.",
                ),
                "number_of_guests": types.Schema(
                    type=types.Type.INTEGER,
                    description="Total number of guests staying.",
                ),
                "guest_phone": types.Schema(
                    type=types.Type.STRING,
                    description="Optional guest phone number.",
                ),
            },
            required=[
                "guest_name",
                "guest_email",
                "room_id",
                "check_in",
                "check_out",
                "number_of_guests",
            ],
        ),
    ),
    types.FunctionDeclaration(
        name="submit_guest_request",
        description=(
            "Persist a guest service request (housekeeping, maintenance, room_service, "
            "or general_assistance) in the database and return its real request reference."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "request_type": types.Schema(
                    type=types.Type.STRING,
                    enum=[
                        "housekeeping",
                        "maintenance",
                        "room_service",
                        "general_assistance",
                    ],
                    description="Category of guest request.",
                ),
                "description": types.Schema(
                    type=types.Type.STRING,
                    description="Clear description of what the guest needs.",
                ),
                "guest_name": types.Schema(
                    type=types.Type.STRING,
                    description="Optional guest name.",
                ),
                "room_number": types.Schema(
                    type=types.Type.STRING,
                    description="Optional room number (e.g., '201').",
                ),
            },
            required=["request_type", "description"],
        ),
    ),
]

HOTEL_GEMINI_TOOL = types.Tool(function_declarations=HOTEL_TOOL_DECLARATIONS)

_NEGATION_PATTERN = re.compile(
    r"\b(no|not yet|don't|do not|cancel|wait|hold on|stop|change|never mind|wrong|incorrect|"
    r"maybe|perhaps|let me think|not sure|unsure|might|later|i'll think|ill think|don't know|dont know)\b",
    re.IGNORECASE,
)
_CONFIRMATION_PATTERN = re.compile(
    r"\b(yes|yeah|yep|yup|confirm|confirmed|go ahead|book it|please book|proceed|"
    r"sounds good|looks good|that's right|thats right|correct|sure|definitely|absolutely|"
    r"ok|okay|please do|finalize)\b",
    re.IGNORECASE,
)


def is_explicit_confirmation(message: str) -> bool:
    """Return True if the guest message expresses clear, non-negated confirmation."""
    cleaned = message.strip()
    if not cleaned:
        return False
    if _NEGATION_PATTERN.search(cleaned):
        return False
    return bool(_CONFIRMATION_PATTERN.search(cleaned))


def _coerce_int(value: Any, field_name: str) -> tuple[int | None, str | None]:
    if isinstance(value, bool):
        return None, f"{field_name} must be an integer."
    if isinstance(value, int):
        return value, None
    if isinstance(value, float) and value.is_integer():
        return int(value), None
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip()), None
    return None, f"{field_name} must be a valid integer."


def execute_hotel_tool(
    db: Session,
    tool_name: str,
    args: dict[str, Any],
    *,
    has_prior_turn: bool,
    latest_user_message: str,
) -> ToolResult:
    """Execute a declared Gemini tool against the real backend and database."""
    if tool_name == "get_hotel_information":
        topic = args.get("topic")
        if topic is not None and not isinstance(topic, str):
            topic = str(topic)
        return get_hotel_information(topic=topic)

    if tool_name == "check_room_availability":
        check_in = str(args.get("check_in") or "").strip()
        check_out = str(args.get("check_out") or "").strip()
        guests, err = _coerce_int(args.get("number_of_guests"), "number_of_guests")
        if err or guests is None:
            return ToolResult(
                tool_name=tool_name,
                operational=True,
                success=False,
                message=err or "number_of_guests is required.",
                error_code="validation_error",
            )
        room_type = args.get("room_type")
        return check_room_availability(
            db=db,
            check_in=check_in,
            check_out=check_out,
            number_of_guests=guests,
            room_type=str(room_type) if room_type is not None else None,
        )

    if tool_name == "get_room_price":
        room_type = str(args.get("room_type") or "").strip()
        check_in = str(args.get("check_in") or "").strip()
        check_out = str(args.get("check_out") or "").strip()
        return get_room_price(
            db=db,
            room_type=room_type,
            check_in=check_in,
            check_out=check_out,
        )

    if tool_name == "create_booking":
        # Backend safety guard: require prior turn + explicit guest confirmation.
        if not has_prior_turn or not is_explicit_confirmation(latest_user_message):
            return ToolResult(
                tool_name=tool_name,
                operational=True,
                success=False,
                message=(
                    "Booking was NOT created yet because explicit guest confirmation "
                    "is required before finalizing a reservation. Summarize the exact room, "
                    "room number, check-in/check-out dates, guest count, total price from "
                    "the database, guest name, and email, then ask the guest to explicitly "
                    "confirm."
                ),
                error_code="confirmation_required",
            )

        room_id, err = _coerce_int(args.get("room_id"), "room_id")
        if err or room_id is None:
            return ToolResult(
                tool_name=tool_name,
                operational=True,
                success=False,
                message=err or "room_id is required.",
                error_code="validation_error",
            )
        guests, err = _coerce_int(args.get("number_of_guests"), "number_of_guests")
        if err or guests is None:
            return ToolResult(
                tool_name=tool_name,
                operational=True,
                success=False,
                message=err or "number_of_guests is required.",
                error_code="validation_error",
            )
        guest_phone = args.get("guest_phone")
        return create_booking(
            db=db,
            guest_name=str(args.get("guest_name") or ""),
            guest_email=str(args.get("guest_email") or ""),
            guest_phone=str(guest_phone) if guest_phone is not None else None,
            room_id=room_id,
            check_in=str(args.get("check_in") or ""),
            check_out=str(args.get("check_out") or ""),
            number_of_guests=guests,
        )

    if tool_name == "submit_guest_request":
        guest_name = args.get("guest_name")
        room_number = args.get("room_number")
        return submit_guest_request(
            db=db,
            request_type=str(args.get("request_type") or ""),
            description=str(args.get("description") or ""),
            guest_name=str(guest_name) if guest_name is not None else None,
            room_number=str(room_number) if room_number is not None else None,
        )

    return ToolResult(
        tool_name=tool_name,
        operational=False,
        success=False,
        message=f"Unknown tool '{tool_name}'.",
        error_code="unknown_tool",
    )


def build_tool_context_note(results: list[ToolResult]) -> str | None:
    """Distill verified DB tool facts so multi-turn booking stays accurate."""
    notes: list[str] = []
    for res in results:
        if not res.success or not res.data:
            continue
        if res.tool_name == "check_room_availability":
            rooms = res.data.get("available_rooms", [])
            compact_rooms = [
                f"room_id={r['id']} Room {r['room_number']} ({r['room_type']}, cap={r['capacity']}, ${r['price_per_night']:.2f}/night, total=${r['total_price']:.2f})"
                for r in rooms[:6]
            ]
            notes.append(
                f"Verified availability for {res.data.get('check_in')} to {res.data.get('check_out')}, "
                f"{res.data.get('number_of_guests')} guest(s): "
                + ("; ".join(compact_rooms) if compact_rooms else "none available")
            )
        elif res.tool_name == "get_room_price":
            notes.append(
                f"Verified pricing ({res.data.get('room_type')}, {res.data.get('check_in')} to "
                f"{res.data.get('check_out')}, {res.data.get('nights')} night(s)): "
                f"${res.data.get('min_price_per_night'):.2f}-${res.data.get('max_price_per_night'):.2f}/night, "
                f"total ${res.data.get('min_total_price'):.2f}-${res.data.get('max_total_price'):.2f}"
            )
        elif res.tool_name == "create_booking":
            notes.append(
                f"CONFIRMED booking_reference={res.data.get('booking_reference')}, "
                f"room_id={res.data.get('room_id')} Room {res.data.get('room_number')} ({res.data.get('room_type')}), "
                f"{res.data.get('check_in')} to {res.data.get('check_out')}, "
                f"guests={res.data.get('number_of_guests')}, total=${res.data.get('total_price'):.2f}"
            )
        elif res.tool_name == "submit_guest_request":
            notes.append(
                f"SUBMITTED request_reference={res.data.get('request_reference')}, "
                f"type={res.data.get('request_type')}, room={res.data.get('room_number')}, "
                f"status={res.data.get('status')}"
            )
    if not notes:
        return None
    return " | ".join(notes)


def infer_intent(tools_used: list[str], message: str) -> str:
    """Derive chat intent accurately from executed tools and message cues."""
    if "create_booking" in tools_used:
        return "booking"
    if "submit_guest_request" in tools_used:
        return "guest_request"
    if "get_room_price" in tools_used:
        return "room_pricing"
    if "check_room_availability" in tools_used:
        return "room_availability"
    if "get_hotel_information" in tools_used:
        return "hotel_information"

    lower = message.lower()
    if any(word in lower for word in ("manager", "human", "real person", "agent", "speak to someone")):
        return "human_assistance"
    if any(word in lower for word in ("complaint", "noisy", "dirty", "terrible", "angry", "refund", "dispute")):
        return "complaint"
    if any(word in lower for word in ("book", "reserve", "reservation")):
        return "booking"
    if any(word in lower for word in ("price", "cost", "rate", "how much", "pricing")):
        return "room_pricing"
    if any(word in lower for word in ("available", "availability", "vacant", "free room")):
        return "room_availability"
    if any(word in lower for word in ("towel", "clean", "housekeeping", "broken", "ac ", "room service", "food to my room", "pillow")):
        return "guest_request"
    if any(word in lower for word in ("breakfast", "pool", "spa", "check-in", "check-out", "wifi", "parking", "restaurant", "policy", "hours")):
        return "hotel_information"
    if any(word in lower for word in ("hi", "hello", "hey", "good morning", "good evening", "thank")):
        return "greeting"
    return "general_question"
