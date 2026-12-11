"""Parse source strings into spec types and map spec types to Arrow."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyarrow as pa

from prism.core.spec import parse_type

TIMESTAMP_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S%z",
                     "%Y-%m-%dT%H:%M:%S.%f%z")  # Salesforce: 2026-12-01T08:00:00.000Z or .000+0000 (D112)
TRUE_VALUES = {"true", "t", "yes", "y", "1"}
FALSE_VALUES = {"false", "f", "no", "n", "0"}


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
def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ParseError(f"unknown time zone {name!r}") from exc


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
        return parsed.astimezone(timezone.utc)
    raise ParseError(f"unsupported type {type_name!r}")  # pragma: no cover
