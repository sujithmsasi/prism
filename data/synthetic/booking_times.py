"""Seeded synthetic booking times, the records PRISM's demo REST API answers with (D177).

Every guest, site and amount is made up. The dates are fixed, so two starts of the app give the same records.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

COUNT = 240
SITES = [("S01", "Central"), ("S02", "Riverside"), ("S03", "Airport"), ("S04", "Old Town")]
STATUSES = ["confirmed", "confirmed", "confirmed", "completed", "cancelled"]
FIRST_CHANGE = datetime(2026, 10, 1, 6, 0, tzinfo=timezone.utc)
FIRST_BOOKING = datetime(2026, 10, 5, 12, 0, tzinfo=timezone.utc)
NEW_FIELD = "channel"  # sent by the demo API only after its records are changed


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def booking(number: int, created: datetime, booked_for: datetime, rng: random.Random) -> dict[str, Any]:
    code, name = rng.choice(SITES)
    party = rng.randint(1, 8)
    return {
        "id": f"BT-{number:06d}",
        "booking_time": iso(booked_for),
        "site": {"code": code, "name": name},
        "party_size": party,
        "deposit": {"amount": Decimal(party * rng.choice([500, 750, 1050])) / 100, "currency": "GBP"},
        "status": rng.choice(STATUSES),
        "guest": {"name": f"Guest {number:04d}", "email": f"guest{number:04d}@example.com"},
        "slots": [{"table": f"T{rng.randint(1, 30)}", "minutes": rng.choice([60, 90, 120])}
                  for _ in range(1 if party <= 4 else 2)],
        "notes": rng.choice([None, None, None, "Window seat", "High chair"]),
        "created_at": iso(created),
        "updated_at": iso(created + timedelta(minutes=rng.randint(0, 600))),
    }


def bookings(count: int = COUNT, seed: int = 17) -> list[dict[str, Any]]:
    """Bookings in the order they were made, changed over about eight weeks."""
    rng = random.Random(seed)
    out = []
    for i in range(count):
        created = FIRST_CHANGE + timedelta(hours=5 * i, minutes=rng.randint(0, 59))
        booked_for = FIRST_BOOKING + timedelta(hours=rng.randint(0, 24 * 80), minutes=rng.choice([0, 30]))
        out.append(booking(i + 1, created, booked_for, rng))
    return out
