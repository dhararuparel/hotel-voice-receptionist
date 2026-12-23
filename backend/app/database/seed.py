"""Idempotent fictional seed data for Grand Horizon Resort rooms."""

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

SEED_ROOMS: list[dict[str, Any]] = [
    {
        "room_number": "101",
        "room_type": "Standard",
        "description": (
            "Cozy Standard Garden Room with one queen bed, garden-facing window, "
            "walk-in rain shower, smart TV, and complimentary high-speed Wi-Fi."
        ),
        "capacity": 2,
        "price_per_night": Decimal("120.00"),
        "status": "available",
    },
    {
        "room_number": "102",
        "room_type": "Standard",
        "description": (
            "Bright Standard Twin Room with two single beds, work desk, tea and "
            "coffee station, and courtyard views."
        ),
        "capacity": 2,
        "price_per_night": Decimal("125.00"),
        "status": "available",
    },
    {
        "room_number": "103",
        "room_type": "Standard",
        "description": (
            "Refined Standard Courtyard Queen Room overlooking the palm courtyard "
            "with plush bedding, rainfall shower, and laptop safe."
        ),
        "capacity": 2,
        "price_per_night": Decimal("130.00"),
        "status": "available",
    },
    {
        "room_number": "104",
        "room_type": "Standard",
        "description": (
            "Spacious Standard Family Room with one queen bed and one daybed, "
            "ideal for small families visiting Grand Horizon Resort."
        ),
        "capacity": 3,
        "price_per_night": Decimal("155.00"),
        "status": "available",
    },
    {
        "room_number": "201",
        "room_type": "Deluxe",
        "description": (
            "Deluxe Ocean View Room featuring a king bed, private furnished balcony "
            "with bay views, rain shower, espresso machine, and smart TV."
        ),
        "capacity": 2,
        "price_per_night": Decimal("210.00"),
        "status": "available",
    },
    {
        "room_number": "202",
        "room_type": "Deluxe",
        "description": (
            "Deluxe Balcony King Room on the upper coastal wing with sunset balcony "
            "seating, marble vanity, and complimentary robe service."
        ),
        "capacity": 2,
        "price_per_night": Decimal("220.00"),
        "status": "available",
    },
    {
        "room_number": "203",
        "room_type": "Deluxe",
        "description": (
            "Deluxe Lagoon View Room with one king bed, convertible lounge sofa, "
            "wide sliding doors opening to lagoon views, and deep soaking shower."
        ),
        "capacity": 3,
        "price_per_night": Decimal("245.00"),
        "status": "available",
    },
    {
        "room_number": "204",
        "room_type": "Deluxe",
        "description": (
            "Deluxe Coastal Family Room with one king bed and two twin beds, "
            "seating nook, dual sinks, and generous closet space."
        ),
        "capacity": 4,
        "price_per_night": Decimal("275.00"),
        "status": "available",
    },
    {
        "room_number": "301",
        "room_type": "Suite",
        "description": (
            "Horizon Junior Suite offering an open-plan living lounge, king bedroom, "
            "private ocean-breeze terrace, soaking tub, and curated minibar."
        ),
        "capacity": 3,
        "price_per_night": Decimal("340.00"),
        "status": "available",
    },
    {
        "room_number": "302",
        "room_type": "Suite",
        "description": (
            "Premier Lagoon Suite with separate living room, lagoon-facing terrace, "
            "freestanding soaking tub, espresso station, and evening turndown."
        ),
        "capacity": 3,
        "price_per_night": Decimal("380.00"),
        "status": "available",
    },
    {
        "room_number": "303",
        "room_type": "Suite",
        "description": (
            "Oceanfront Family Suite featuring a king master bedroom, second twin "
            "sleeping alcove, dining area, and panoramic balcony seating."
        ),
        "capacity": 4,
        "price_per_night": Decimal("430.00"),
        "status": "available",
    },
    {
        "room_number": "304",
        "room_type": "Suite",
        "description": (
            "Grand Penthouse Suite on the top floor with two king bedrooms, "
            "expansive living and dining salons, panoramic ocean views, and priority concierge."
        ),
        "capacity": 4,
        "price_per_night": Decimal("590.00"),
        "status": "available",
    },
]


def seed_rooms(db: Session) -> int:
    """Insert missing demonstration room records without duplicating existing rows."""
    from app.models.hotel import Room

    existing_numbers = set(db.scalars(select(Room.room_number)).all())
    added = 0
    for item in SEED_ROOMS:
        if item["room_number"] in existing_numbers:
            continue
        db.add(Room(**item))
        added += 1

    if added > 0:
        db.commit()
    return added
