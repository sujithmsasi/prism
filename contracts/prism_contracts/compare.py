"""Compare the rows a run wrote with a golden sample's expected rows. Standard library only.

Engines hand back the same value in different Python types: Spark gives naive datetimes and Decimal('10.500000')
where DuckDB gives aware datetimes and Decimal('10.50'). `canonical` turns each value into one text form, so the
same data compares equal whatever engine wrote it:

- None stays None; True and False stay booleans;
- numbers (int, float, Decimal) become their shortest decimal text: 5 -> "5", Decimal("10.50") -> "10.5";
- datetimes become ISO 8601 in UTC with a Z: "2026-11-20T06:00:00Z" (microseconds only when not zero). A naive
  datetime is taken as UTC, because every PRISM timestamp is UTC;
- dates become "YYYY-MM-DD"; bytes become hex; lists and tuples become lists of canonical values;
- anything else becomes str(value).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable


def canonical(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
        text = format(number.normalize(), "f")
        return "0" if text in ("-0", "") else text
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        text = value.isoformat(timespec="microseconds" if value.microsecond else "seconds")
        return text + "Z"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    return str(value)


def canonical_rows(rows: Iterable[dict[str, Any]], columns: list[str], *, sort_by: list[str],
                   unordered_lists: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Rows reduced to `columns`, each value canonical, sorted by `sort_by`. A column in `unordered_lists` holds a
    list whose order the engine does not promise (for example collect_set), so its items are sorted."""
    unordered = set(unordered_lists)
    out = []
    for row in rows:
        item = {}
        for c in columns:
            v = canonical(row.get(c))
            if c in unordered and isinstance(v, list):
                v = sorted(v, key=lambda x: (x is None, json.dumps(x)))
            item[c] = v
        out.append(item)
    return sorted(out, key=lambda r: [(r[k] is None, json.dumps(r[k])) for k in sort_by])


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def dump_jsonl(rows: Iterable[dict[str, Any]]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows)


def differences(actual: Iterable[dict[str, Any]], expected: list[dict[str, Any]], *, columns: list[str],
                sort_by: list[str], unordered_lists: Iterable[str] = (), limit: int = 10) -> list[str]:
    """What differs between the rows a run wrote and the expected rows; empty when they match. `actual` may hold
    raw engine values; `expected` is read from the sample's .jsonl file (already canonical)."""
    got = canonical_rows(actual, columns, sort_by=sort_by, unordered_lists=unordered_lists)
    want = canonical_rows(expected, columns, sort_by=sort_by, unordered_lists=unordered_lists)
    out = []
    if len(got) != len(want):
        out.append(f"expected {len(want)} rows, found {len(got)}")
    for i, (g, w) in enumerate(zip(got, want)):
        for c in columns:
            if g[c] != w[c]:
                key = {k: w[k] for k in sort_by}
                out.append(f"row {i} {key}: column {c} expected {w[c]!r}, found {g[c]!r}")
        if len(out) >= limit:
            break
    return out[:limit]
