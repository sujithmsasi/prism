"""Type raw rows with the spec and compute the null-safe business key."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from typing import Any

from prism.core.config import Settings
from prism.core.spec import ObjectSpec
from prism.core.types import ParseError, parse_value


@dataclass
class ParseIssue:
    row: int  # 1-based data row in the file
    column: str
    value: str
    message: str


@dataclass
class TypedRows:
    rows: list[dict[str, Any]]
    issues: list[ParseIssue] = field(default_factory=list)


def key_hash(spec: ObjectSpec, row: dict[str, Any]) -> str:
    """Null-safe key: blank or null key parts hash as empty strings (decision D18)."""
    parts = []
    for name in spec.key:
        value = row.get(name)
        parts.append("" if value is None else str(value).strip())
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def effective_time(settings: Settings, spec: ObjectSpec, row: dict[str, Any], now: datetime) -> datetime:
    """record_effective_date of a new version (D59): arrival time by default, else the run's business
    date, a date or timestamp column, or a date in the file name."""
    dl = spec.datalake
    how = dl.effective_date or "arrival"
    if how == "business_date":
        day = row.get(settings.col("etl_business_date"))
        return datetime.combine(day, time(), timezone.utc) if day else now
    if how == "column":
        value = row.get(dl.effective_date_column)
        if isinstance(value, datetime):
            return value
        if isinstance(value, date):
            return datetime.combine(value, time(), timezone.utc)
        return now
    if how == "file_name":
        name = str(row.get(settings.col("source_file")) or "")
        m = re.search(dl.effective_date_pattern or "", name)
        if not m:
            raise ValueError(f"file name {name!r} does not match datalake.effective_date_pattern "
                             f"{dl.effective_date_pattern!r}")
        return datetime.strptime(m.group(1), dl.effective_date_format or "%Y%m%d").replace(tzinfo=timezone.utc)
    return now


def type_rows(spec: ObjectSpec, raw_rows: list[dict[str, Any]]) -> TypedRows:
    issues: list[ParseIssue] = []
    out: list[dict[str, Any]] = []
    business = {c.name for c in spec.columns}
    for i, raw in enumerate(raw_rows, start=1):
        typed: dict[str, Any] = {k: v for k, v in raw.items() if k not in business}
        for col in spec.columns:
            value = raw.get(col.name)
            tz = None
            if col.time_zone_from:
                tz = (raw.get(col.time_zone_from) or "").strip() or None
            try:
                typed[col.name] = parse_value(value, col.type, tz)
            except ParseError as exc:
                typed[col.name] = None
                issues.append(ParseIssue(i, col.name, str(value), str(exc)))
        out.append(typed)
    return TypedRows(out, issues)
