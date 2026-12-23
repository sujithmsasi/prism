"""The text behind the hashes on model tables (D51, D94)."""

import hashlib
from datetime import datetime, timezone
from decimal import Decimal

from prism.core import row_hash


def test_the_hash_text_has_not_changed():
    """Tables already hold these hashes: a change here would write every row of every model again."""
    row = {"a": Decimal("1.50"), "b": datetime(2026, 1, 2, tzinfo=timezone.utc), "c": None, "d": True}
    text = "a=1.50\x1fb=2026-01-02T00:00:00+00:00\x1fc=\x1fd=True"
    assert row_hash.record_hash(row, ["d", "c", "b", "a"]) == hashlib.sha256(text.encode()).hexdigest()
    key = "1.50\x1f2026-01-02 00:00:00+00:00\x1f"
    assert row_hash.key_hash(row, ["a", "b", "c"]) == hashlib.sha256(key.encode()).hexdigest()
