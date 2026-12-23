"""Structured fictional demonstration knowledge base for Grand Horizon Resort."""

from copy import deepcopy
from typing import Any

# NOTE: All details below are fictional demonstration data for Phase 2.
# Live room availability and dynamic pricing are NOT included here and must
# never be invented by the AI receptionist.
HOTEL_KNOWLEDGE: dict[str, Any] = {
    "demo_notice": (
        "This knowledge base contains fictional demonstration data for "
        "Grand Horizon Resort. It does not contain live room availability, "
        "confirmed pricing, or reservation records."
    ),
    "hotel_name": "Grand Horizon Resort",
    "hours_and_essentials": {
        "check_in": "2:00 PM",
        "check_out": "11:00 AM",
        "breakfast": "7:00 AM - 10:30 AM",
        "swimming_pool": "6:00 AM - 9:00 PM",
        "restaurant": "7:00 AM - 11:00 PM",
        "wifi": "Complimentary high-speed Wi-Fi throughout the resort",
        "parking": "Complimentary on-site guest parking (valet available on request)",
    },
    "facilities": [
        {
            "name": "Infinity Swimming Pool",
            "hours": "6:00 AM - 9:00 PM",
            "details": "Heated outdoor pool overlooking the bay with complimentary towels and loungers.",
        },
        {
            "name": "Horizon Spa & Wellness Center",
            "hours": "9:00 AM - 8:00 PM",
            "details": "Massages, facials, sauna, and steam rooms. Advance reservation recommended.",
        },
        {
            "name": "Fitness Studio",
            "hours": "24 hours",
            "details": "Cardio machines, free weights, and yoga mats accessible with guest room key.",
        },
        {
            "name": "Private Beach Access",
            "hours": "Sunrise - Sunset",
            "details": "Direct resort boardwalk access with sun loungers and umbrellas.",
        },
        {
            "name": "Business Lounge",
            "hours": "7:00 AM - 10:00 PM",
            "details": "Quiet workspaces, printing assistance, and small meeting rooms.",
        },
        {
            "name": "Horizon Kids Club",
            "hours": "9:00 AM - 6:00 PM",
            "details": "Supervised activities for children aged 4 to 12.",
        },
    ],
    "dining": [
        {
            "name": "The Horizon Terrace",
            "type": "All-day dining restaurant",
            "hours": "7:00 AM - 11:00 PM",
            "details": (
                "Serves the daily breakfast buffet from 7:00 AM to 10:30 AM, "
                "followed by international lunch and dinner service."
            ),
        },
        {
            "name": "Coastal Ember",
            "type": "Specialty seafood and grill (evening)",
            "hours": "6:00 PM - 10:30 PM",
            "details": "Oceanfront dining featuring grilled seafood and seasonal menus.",
        },
        {
            "name": "Poolside Lounge",
            "type": "Light bites and refreshments",
            "hours": "10:00 AM - 8:00 PM",
            "details": "Fresh juices, mocktails, salads, and casual snacks by the pool.",
        },
    ],
    "policies": {
        "check_in_policy": (
            "Standard check-in begins at 2:00 PM. Guests must present a valid "
            "government-issued photo ID upon arrival. Early check-in may be "
            "requested and is subject to availability."
        ),
        "check_out_policy": (
            "Standard check-out is 11:00 AM. Late check-out requests are "
            "subject to availability; please contact the front desk on the morning "
            "of departure."
        ),
        "cancellation_policy": (
            "Demo policy: Standard flexible bookings may typically be modified "
            "or cancelled up to 48 hours before arrival. Exact terms depend on "
            "the rate selected and must be confirmed by a human receptionist."
        ),
        "smoking_policy": (
            "All guest rooms, suites, and indoor areas are strictly non-smoking. "
            "Designated outdoor smoking areas are available."
        ),
        "pet_policy": (
            "Please contact the front desk team before arrival to confirm current "
            "pet accommodation policies and designated rooms."
        ),
    },
    "guest_services": [
        "24-hour front desk and concierge assistance",
        "In-room dining (7:00 AM - 11:00 PM)",
        "Daily housekeeping and evening turndown service on request",
        "Laundry and dry-cleaning service",
        "Airport transfer arrangements (advance notice required)",
        "Complimentary luggage storage before check-in and after check-out",
        "Extra pillows, towels, cribs, and iron available on request",
    ],
    "room_categories": [
        {
            "name": "Deluxe Ocean View Room",
            "occupancy": "Up to 2 guests",
            "bedding": "1 King bed or 2 Twin beds",
            "highlights": "Private balcony with partial or full ocean views, rain shower, smart TV, and complimentary Wi-Fi.",
        },
        {
            "name": "Premier Lagoon Suite",
            "occupancy": "Up to 3 guests",
            "bedding": "1 King bed + lounge sofa",
            "highlights": "Separate living area, lagoon-facing terrace, soaking tub, and espresso station.",
        },
        {
            "name": "Horizon Family Villa",
            "occupancy": "Up to 4 guests",
            "bedding": "1 King bed + 2 Twin beds",
            "highlights": "Two-bedroom layout, shaded patio, dining nook, and family-friendly garden access.",
        },
        {
            "name": "Grand Penthouse Suite",
            "occupancy": "Up to 4 guests",
            "bedding": "2 King bedrooms",
            "highlights": "Panoramic top-floor ocean views, expansive living room, private dining area, and dedicated concierge contact.",
        },
    ],
}


def get_hotel_knowledge(topic: str | None = None) -> dict[str, Any]:
    """Return full hotel knowledge or a specific section matching topic."""
    if not topic:
        return deepcopy(HOTEL_KNOWLEDGE)

    normalized = topic.strip().lower().replace("-", "_").replace(" ", "_")
    topic_aliases: dict[str, str] = {
        "hours": "hours_and_essentials",
        "essentials": "hours_and_essentials",
        "breakfast": "hours_and_essentials",
        "pool": "facilities",
        "swimming_pool": "facilities",
        "spa": "facilities",
        "amenities": "facilities",
        "restaurant": "dining",
        "food": "dining",
        "dining": "dining",
        "policy": "policies",
        "policies": "policies",
        "check_in": "policies",
        "check_out": "policies",
        "services": "guest_services",
        "guest_services": "guest_services",
        "rooms": "room_categories",
        "room_categories": "room_categories",
        "suites": "room_categories",
    }

    key = topic_aliases.get(normalized, normalized)
    if key in HOTEL_KNOWLEDGE:
        return {
            "hotel_name": HOTEL_KNOWLEDGE["hotel_name"],
            "demo_notice": HOTEL_KNOWLEDGE["demo_notice"],
            key: deepcopy(HOTEL_KNOWLEDGE[key]),
        }

    return deepcopy(HOTEL_KNOWLEDGE)


def format_knowledge_for_prompt() -> str:
    """Format the structured knowledge base into readable text for system instructions."""
    essentials = HOTEL_KNOWLEDGE["hours_and_essentials"]
    facilities_lines = "\n".join(
        f"- {item['name']} ({item['hours']}): {item['details']}"
        for item in HOTEL_KNOWLEDGE["facilities"]
    )
    dining_lines = "\n".join(
        f"- {item['name']} [{item['type']}] ({item['hours']}): {item['details']}"
        for item in HOTEL_KNOWLEDGE["dining"]
    )
    policy_lines = "\n".join(
        f"- {key.replace('_', ' ').title()}: {value}"
        for key, value in HOTEL_KNOWLEDGE["policies"].items()
    )
    service_lines = "\n".join(
        f"- {service}" for service in HOTEL_KNOWLEDGE["guest_services"]
    )
    room_lines = "\n".join(
        f"- {room['name']} ({room['occupancy']}, {room['bedding']}): {room['highlights']}"
        for room in HOTEL_KNOWLEDGE["room_categories"]
    )

    return f"""Hotel Name: {HOTEL_KNOWLEDGE['hotel_name']}
Note: {HOTEL_KNOWLEDGE['demo_notice']}

Hours & Essentials:
- Check-in: {essentials['check_in']}
- Check-out: {essentials['check_out']}
- Breakfast: {essentials['breakfast']}
- Swimming pool: {essentials['swimming_pool']}
- Restaurant: {essentials['restaurant']}
- Wi-Fi: {essentials['wifi']}
- Parking: {essentials['parking']}

Facilities:
{facilities_lines}

Dining & Restaurants:
{dining_lines}

Policies:
{policy_lines}

General Guest Services:
{service_lines}

Room Categories (overview only — use check_room_availability and get_room_price tools for live availability and rates):
{room_lines}"""
