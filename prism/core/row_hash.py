"""The hashes PRISM keeps on a model's rows (D51, D94): `key_hash` finds a row again, `record_hash` says whether it
changed ('' and a blank count as the same value). Tables hold these values, so the text behind them must stay the same. The Spark engine makes the same
text in Spark SQL for the common types (`SparkIcebergEngine.with_hashes`) and calls this module for the others.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from decimal import Decimal, localcontext
from functools import lru_cache
from typing import Any

SEPARATOR = "\x1f"
MODEL_COLUMNS = ("key_hash", "record_hash", "created_ts", "updated_ts")  # what PRISM adds to a model's rows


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


def repeated_keys(extra: int) -> str:
    return f"{extra} rows have the key of another row. One row for each key is written"


def in_python(dtype: Any) -> tuple[Any, Any]:
    """For a type that Spark SQL writes in another way (a floating point number, a list, a long decimal): the type to
    send a value in, and the function that gives its text. The value first becomes what Arrow gives for it: a record
    is a dict, a map a list of pairs, a decimal has its full scale, and a time has its zone. Times are sent without
    a zone, because Spark hands the others over in the time zone of the machine."""
    from pyspark.sql import types as T

    def sent(t: Any) -> Any:
        if isinstance(t, T.TimestampType):
            return T.TimestampNTZType()
        if isinstance(t, T.ArrayType):
            return T.ArrayType(sent(t.elementType), t.containsNull)
        if isinstance(t, T.MapType):
            return T.MapType(sent(t.keyType), sent(t.valueType), t.valueContainsNull)
        if isinstance(t, T.StructType):
            return T.StructType([T.StructField(f.name, sent(f.dataType), f.nullable) for f in t.fields])
        return t

    def text(value: Any) -> str | None:
        return None if value is None else str(_as_arrow(value, dtype))

    return sent(dtype), text


def _as_arrow(value: Any, dtype: Any) -> Any:
    kind = dtype.typeName()
    if value is None:
        return None
    if kind == "timestamp":
        return value.replace(tzinfo=_arrow_utc())
    if kind == "decimal":
        with localcontext(prec=76):
            return Decimal(value).quantize(Decimal(1).scaleb(-dtype.scale))
    if kind == "array":
        return [_as_arrow(v, dtype.elementType) for v in value]
    if kind == "map":
        return [(_as_arrow(k, dtype.keyType), _as_arrow(v, dtype.valueType)) for k, v in value.items()]
    if kind == "struct":
        return {f.name: _as_arrow(v, f.dataType) for f, v in zip(dtype.fields, value)}
    return bytes(value) if kind == "binary" else value


@lru_cache(maxsize=1)
def _arrow_utc() -> Any:
    """The zone object Arrow puts on a time: its name is part of the text of a list of times."""
    import pyarrow as pa

    return pa.scalar(0, pa.timestamp("us", tz="UTC")).as_py().tzinfo
