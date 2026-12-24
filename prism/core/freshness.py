"""How often a table should be refreshed (D183): intervals such as "30 minutes", and the standard of each latency.

People read "latency" on every screen; code and the register export still say `speed` (D206).

A spec names a speed (`freshness_tier`) and may name its own refresh and allowed delay. A blank value uses the
standard of that speed from the `freshness:` block of config.yaml. These settings describe what is expected of a
table. They do not start or time a run yet.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:  # config is plain data; the spec models import this module
    from prism.core.config import Settings

_log = logging.getLogger("prism")

Tier = Literal["end_of_day", "intraday", "near_real_time"]
TIERS: tuple[Tier, ...] = ("end_of_day", "intraday", "near_real_time")  # slowest first
TIER_LABELS = {"end_of_day": "End of day", "intraday": "Intraday", "near_real_time": "Near real time"}

DAY = 1440
# A month counts as 31 days when two refreshes are compared; exports carry the calendar month (P1M).
_MINUTES = {"minute": 1, "hour": 60, "day": DAY, "week": 7 * DAY, "month": 31 * DAY}
_ISO = {"minute": "PT{}M", "hour": "PT{}H", "day": "P{}D", "week": "P{}W", "month": "P{}M"}
_INTERVAL = re.compile(r"(\d{1,4})\s+(minute|hour|day|week|month)s?")

STANDARDS: dict[str, dict[str, str]] = {
    "near_real_time": {"every": "5 minutes", "allowed_delay": "5 minutes", "slowest": "15 minutes"},
    "intraday": {"every": "30 minutes", "allowed_delay": "15 minutes", "slowest": "1 hour"},
    "end_of_day": {"every": "1 day", "allowed_delay": "4 hours"},  # weekly and monthly tables are end of day too
}


def _parts(text: str) -> tuple[int, str]:
    match = _INTERVAL.fullmatch(str(text).strip().lower())
    if match is None:
        raise ValueError(f'{text!r} is not a time PRISM can read. Write a number and a unit, for example "30 minutes" '
                         'or "1 month"')
    return int(match[1]), match[2]


def interval(text: str, *, zero: bool = False) -> str:
    """The canonical text of an interval: "30 minutes", "1 day". Zero is only for an allowed delay."""
    n, unit = _parts(text)
    if n == 0 and not zero:
        raise ValueError("the refresh must be at least 1 minute")
    return f"{n} {unit}" + ("" if n == 1 else "s")


def minutes(text: str) -> int:
    n, unit = _parts(text)
    return n * _MINUTES[unit]


def iso(text: str | None) -> str | None:
    """The ISO 8601 duration, for other tools: PT30M, P1D, P1M."""
    if text is None:
        return None
    n, unit = _parts(text)
    return _ISO[unit].format(n)


def rank(tier: str) -> int:
    """0 for end of day, higher for a faster speed."""
    return TIERS.index(tier)  # type: ignore[arg-type]


def check_every(tier: str | None, every: str | None) -> None:
    """Refuse a refresh that cannot belong to its speed. The finer limits are standards and only raise a flag."""
    if every is None:
        return
    if tier is None:
        raise ValueError("choose a latency before you set how often the table is refreshed")
    if tier == "end_of_day" and minutes(every) < DAY:
        raise ValueError(f"an end of day table is refreshed once a day or slower, not every {every}. Choose "
                         "Intraday or Near real time, or a longer time")
    if tier != "end_of_day" and minutes(every) >= DAY:
        name = "an intraday" if tier == "intraday" else "a near real time"
        raise ValueError(f"{name} table is refreshed more than once a day, not every {every}. Choose End of day, or a "
                         "shorter time")


def standards(settings: Settings) -> dict[str, dict[str, str | None]]:
    """The standard refresh, allowed delay and slowest refresh of each speed: built in, changed by config.yaml. A
    value that cannot be read, or does not fit its speed, is logged and the built-in one is used."""
    out: dict[str, dict[str, str | None]] = {}
    for tier in TIERS:
        block = settings.freshness.get(tier)
        given = block if isinstance(block, dict) else {}
        row: dict[str, str | None] = {}
        for field in ("every", "allowed_delay", "slowest"):
            value: str | None = STANDARDS[tier].get(field)
            if given.get(field) is not None:
                try:
                    new = interval(given[field], zero=field == "allowed_delay")
                    if field == "every":
                        check_every(tier, new)
                    value = new
                except ValueError as exc:
                    _log.warning("config.yaml freshness.%s.%s is not used: %s", tier, field, exc)
            row[field] = value
        if row["slowest"] and minutes(row["every"]) > minutes(row["slowest"]):
            _log.warning("config.yaml freshness.%s: the standard refresh (every %s) is longer than the slowest one "
                         "allowed (%s), so every table on the standard is flagged", tier, row["every"], row["slowest"])
        out[tier] = row
    return out


def effective(settings: Settings, tier: str | None, refresh: Any = None,
              known: dict[str, dict[str, str | None]] | None = None) -> dict[str, Any]:
    """The refresh a table really has: its own values, else the standard of its speed. No speed, no refresh. A caller
    with many tables passes the standards it already read (`known`)."""
    own_every = getattr(refresh, "every", None)
    own_delay = getattr(refresh, "allowed_delay", None)
    standard = (known or standards(settings))[tier] if tier else {"every": None, "allowed_delay": None}
    every = own_every or standard["every"]
    delay = own_delay or standard["allowed_delay"]
    return {"speed": tier, "every": every, "every_iso": iso(every), "every_from": _origin(own_every, every),
            "allowed_delay": delay, "allowed_delay_iso": iso(delay), "allowed_delay_from": _origin(own_delay, delay)}


def _origin(own: str | None, used: str | None) -> str | None:
    return "spec" if own else "standard" if used else None
