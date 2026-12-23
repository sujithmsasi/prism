"""The hashes PRISM keeps on a model's rows (D51, D94): `key_hash` finds a row again, `record_hash` says whether it
changed. Tables hold these values, so the text behind them must stay the same. The Spark engine makes the same
text in Spark SQL for the common types (`SparkIcebergEngine.with_hashes`) and calls this module for the others.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from decimal import Decimal
from typing import Any

SEPARATOR = "\x1f"


def _sha(parts: list[str]) -> str:
    return hashlib.sha256(SEPARATOR.join(parts).encode()).hexdigest()


def _text(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    return value.isoformat() if isinstance(value, (datetime, date)) else value


def key_hash(row: dict[str, Any], key: list[str]) -> str:
    """The key columns in the model's order, a blank one as ''."""
    return _sha(["" if row.get(k) is None else str(row[k]) for k in key])


def record_hash(row: dict[str, Any], columns: list[str]) -> str:
    """A stable hash of the business columns (sorted by name), so a column order change does not change it."""
    return _sha([f"{c}={'' if row.get(c) is None else _text(row[c])}" for c in sorted(columns)])


def spark_text(value: Any) -> str | None:
    """The text of a value as Spark hands it to Python, for the types Spark SQL writes in another way: a floating
    point number or a list. Records and maps are first made what Arrow gives for them."""
    def plain(v: Any) -> Any:
        if hasattr(v, "asDict"):
            return {k: plain(x) for k, x in v.asDict().items()}
        if isinstance(v, dict):
            return [(plain(k), plain(x)) for k, x in v.items()]
        return [plain(x) for x in v] if isinstance(v, list) else v

    return None if value is None else str(plain(value))


def decimal_text(value: str | None) -> str | None:
    """A decimal with a long scale, which Python writes as 1E-10 and Spark as 0.0000000001."""
    return None if value is None else str(Decimal(value))
