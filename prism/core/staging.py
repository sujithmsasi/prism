"""Type raw rows with the spec and compute the null-safe business key."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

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
