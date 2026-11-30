from datetime import datetime, timezone
from decimal import Decimal

import pyarrow as pa
import pytest

from prism.core.types import ParseError, arrow_type, parse_value


def test_blank_is_none():
    assert parse_value("  ", "int") is None
    assert parse_value(None, "string") is None


def test_decimal_keeps_scale():
    assert parse_value("12.5", "decimal(18,2)") == Decimal("12.50")


@pytest.mark.parametrize("raw,type_name", [
    ("1.234", "decimal(18,2)"), ("abc", "decimal(18,2)"), ("NaN", "decimal(18,2)"),
    ("1.5", "int"), ("99999999999", "int"), ("maybe", "boolean"), ("2026-13-01", "date"),
    ("yesterday", "timestamp"),
])
def test_bad_values_raise(raw, type_name):
    with pytest.raises(ParseError):
        parse_value(raw, type_name)


def test_timestamp_converted_to_utc_from_source_zone():
    value = parse_value("2026-11-02 10:00:00", "timestamp", "CET")
    assert value == datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)


def test_timestamp_without_zone_is_utc():
    assert parse_value("2026-11-02 10:00:00", "timestamp") == datetime(2026, 11, 2, 10, tzinfo=timezone.utc)


def test_unknown_zone_raises():
    with pytest.raises(ParseError):
        parse_value("2026-11-02 10:00:00", "timestamp", "Mars/Olympus")


def test_arrow_types():
    assert arrow_type("decimal(18,2)") == pa.decimal128(18, 2)
    assert arrow_type("timestamp") == pa.timestamp("us", tz="UTC")
