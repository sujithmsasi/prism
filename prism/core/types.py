"""Parse source strings into spec types and map spec types to Arrow."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyarrow as pa

from prism.core.spec import parse_type

TIMESTAMP_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S%z",
                     "%Y-%m-%dT%H:%M:%S.%f%z")  # Salesforce: 2026-12-01T08:00:00.000Z or .000+0000 (D112)
TRUE_VALUES = {"true", "t", "yes", "y", "1"}
FALSE_VALUES = {"false", "f", "no", "n", "0"}


# Codes a file can send for a time zone that the time zone database does not take as a name (D220). A code is one fixed
# offset: CEST is always two hours ahead of UTC. EST to PDT are the North American zones, as in the email standard (RFC 5322).
ZONE_CODES = {code: timedelta(hours=hours) for code, hours in {
    "WEST": 1, "BST": 1, "CEST": 2, "EEST": 3, "SAST": 2,
    "EST": -5, "EDT": -4, "CST": -6, "CDT": -5, "MST": -7, "MDT": -6, "PST": -8, "PDT": -7, "AKST": -9, "AKDT": -8,
    "SGT": 8, "HKT": 8, "JST": 9, "KST": 9, "AWST": 8, "ACST": 9.5, "ACDT": 10.5, "AEST": 10, "AEDT": 11, "NZST": 12, "NZDT": 13,
}.items()}
# Codes that countries use for different times: PRISM does not guess, because a wrong guess moves a time by hours
MANY_MEANINGS = {"IST": "India, Ireland and Israel"}
_OFFSET = re.compile(r"(?:UTC|GMT)?([+-])(\d{1,2})(?::?([0-5]\d))?")


class ParseError(ValueError):
    pass


def arrow_type(type_name: str) -> pa.DataType:
    kind, precision, scale = parse_type(type_name)
    return {
        "string": pa.string(),
        "int": pa.int32(),
        "bigint": pa.int64(),
        "boolean": pa.bool_(),
        "date": pa.date32(),
        "timestamp": pa.timestamp("us", tz="UTC"),
    }.get(kind) or pa.decimal128(precision, scale)


@lru_cache(maxsize=64)
def _zone(name: str) -> tzinfo:
    """The time zone a file names: a code such as CEST, an offset such as +02:00, or a name such as Europe/Amsterdam."""
    code = name.strip().upper()
    if code in ZONE_CODES:
        return timezone(ZONE_CODES[code])
    if code in MANY_MEANINGS:
        raise ParseError(f"the time zone {code} has more than one meaning ({MANY_MEANINGS[code]}). Ask the source to send a "
                         "full name, such as Asia/Kolkata")
    offset = _OFFSET.fullmatch(code)
    if offset and int(offset[2]) <= 14:
        ahead = timedelta(hours=int(offset[2]), minutes=int(offset[3] or 0))
        return timezone(ahead if offset[1] == "+" else -ahead)
    for text in (name.strip(), code):  # Europe/Amsterdam as it is; cet and utc as CET and UTC
        try:
            return ZoneInfo(text)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            continue
    raise ParseError(f"PRISM does not know the time zone {name!r}. Ask the source for a full name, such as "
                     "Europe/Amsterdam, or an offset, such as +02:00")


def parse_value(raw: str | None, type_name: str, tz_name: str | None = None):
    """Parse one source value. Blank strings become None. Raises ParseError on bad input."""
    if raw is None:
        return None
    text = raw.strip()
    if text == "":
        return None
    kind, precision, scale = parse_type(type_name)
    if kind == "string":
        return text
    if kind in ("int", "bigint"):
        try:
            value = int(text)
        except ValueError as exc:
            raise ParseError(f"not a whole number: {text!r}") from exc
        limit = 2**31 if kind == "int" else 2**63
        if not -limit <= value < limit:
            raise ParseError(f"out of range for {kind}: {text!r}")
        return value
    if kind == "decimal":
        try:
            value = Decimal(text)
        except InvalidOperation as exc:
            raise ParseError(f"not a decimal: {text!r}") from exc
        if not value.is_finite():
            raise ParseError(f"not a finite decimal: {text!r}")
        quantized = value.quantize(Decimal(1).scaleb(-scale))
        if quantized != value:
            raise ParseError(f"more than {scale} decimal places: {text!r}")
        if len(quantized.as_tuple().digits) > precision:
            raise ParseError(f"too many digits for decimal({precision},{scale}): {text!r}")
        return quantized
    if kind == "boolean":
        low = text.lower()
        if low in TRUE_VALUES:
            return True
        if low in FALSE_VALUES:
            return False
        raise ParseError(f"not a yes or no value (true or false): {text!r}")
    if kind == "date":
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ParseError(f"not a date: {text!r}") from exc
    if kind == "timestamp":
        for fmt in TIMESTAMP_FORMATS:
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            raise ParseError(f"not a timestamp: {text!r}")
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=_zone(tz_name) if tz_name else timezone.utc)
        try:
            return parsed.astimezone(timezone.utc)
        except OverflowError as exc:  # the last day of the calendar, 9999-12-31, in a zone behind UTC
            raise ParseError(f"this time is outside the calendar in UTC: {text!r}") from exc
    raise ParseError(f"unsupported type {type_name!r}")  # pragma: no cover
