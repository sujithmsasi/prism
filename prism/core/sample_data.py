"""Seeded synthetic rows made from an object spec, for model previews of objects with no loaded data (D51).

The rows are deterministic per object, keys are unique, and id columns share one small range (1..N) across
objects, so a join such as gl_journal_line.account_id = gl_account.account_id finds matches. Currency
columns use a few ISO codes. Synthetic only: nothing here comes from a real system.
"""

from __future__ import annotations

import random
import zlib
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pyarrow as pa

from prism.core.spec import ObjectSpec, parse_type
from prism.core.types import arrow_type

SAMPLE_ROWS = 20
CURRENCIES = ["EUR", "USD", "GBP", "SEK", "NOK", "DKK", "CHF", "PLN", "CZK", "HUF",
              "JPY", "AUD", "CAD", "NZD", "SGD", "HKD", "CNY", "INR", "BRL", "MXN"]
START = date(2026, 1, 1)


def _is_code(name: str) -> bool:
    return name.endswith(("_id", "_code", "_number", "_ref", "_reference")) or name in {"id", "code"}


def _key_index(i: int, pos: int, size: int) -> int:
    """Unique combinations for composite keys: the last key column cycles 1..3, the first counts up."""
    if size == 1:
        return i + 1
    if pos == size - 1:
        return i % 3 + 1
    if pos == 0:
        return i // 3 + 1
    return 1


def _value(name: str, type_name: str, idx: int | None, rng: random.Random, row: int, pattern: str | None) -> Any:
    kind, _precision, scale = parse_type(type_name)
    n = SAMPLE_ROWS
    ref = idx if idx is not None else rng.randint(1, n)
    if "currency" in name and idx is None:
        ref = rng.randint(1, 4)  # mostly the common currencies
    if kind in ("int", "bigint"):
        if idx is not None or _is_code(name):
            return ref
        if "year" in name:
            return 2026
        return rng.randint(1, 100)
    if kind == "string":
        if "currency" in name or (pattern or "") == "^[A-Z]{3}$":
            return CURRENCIES[(ref - 1) % len(CURRENCIES)]
        if idx is not None or _is_code(name):
            stem = "".join(p[0] for p in name.split("_")[:-1] if p).upper() or name[:3].upper()
            return f"{stem}{ref:04d}"
        if "status" in name:
            return rng.choice(["open", "closed", "posted"])
        if "type" in name:
            return rng.choice(["A", "B", "C"])
        return f"{name.replace('_', ' ')} {row + 1}"
    if kind == "boolean":
        return rng.random() < 0.8
    if kind == "date":
        return START + timedelta(days=(ref if idx is not None else rng.randint(0, 120)))
    if kind == "timestamp":
        return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=rng.randint(0, 60 * 24 * 120))
    q = Decimal(1).scaleb(-(scale or 0))
    return Decimal(str(rng.uniform(1, 5000))).quantize(q)


def sample_rows(spec: ObjectSpec, rows: int = SAMPLE_ROWS) -> list[dict[str, Any]]:
    rng = random.Random(zlib.crc32(f"{spec.domain}.{spec.object}".encode()))
    keys = list(spec.key)
    out = []
    for i in range(rows):
        row = {}
        for c in spec.columns:
            idx = _key_index(i, keys.index(c.name), len(keys)) if c.name in keys else None
            row[c.name] = _value(c.name, c.type, idx, rng, i, c.pattern)
        out.append(row)
    return out


def sample_table(spec: ObjectSpec, rows: int = SAMPLE_ROWS) -> pa.Table:
    schema = pa.schema([pa.field(c.name, arrow_type(c.type)) for c in spec.columns])
    return pa.Table.from_pylist(sample_rows(spec, rows), schema=schema)
