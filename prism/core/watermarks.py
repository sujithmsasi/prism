"""Where the last loaded pull of each object ended, one small JSON file per connector (D120, D177).

    warehouse/_prism/<connector>_watermarks.json      {table name: {"window_end": ..., "batch_id": ..., ...}}

A pull saves its window end only after everything it read has loaded, so a failed run is read again. LUMEN keeps the
same facts in its control table.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from prism.core.config import Settings


STORES = ("salesforce", "rest_api")


def rename_table(settings: Settings, old: str, new: str) -> None:
    for name in STORES:
        WatermarkStore(settings, name).rename(old, new)


class WatermarkStore:
    def __init__(self, settings: Settings, name: str):
        self.path: Path = settings.warehouse / "_prism" / f"{name}_watermarks.json"

    def read(self) -> dict[str, Any]:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def item(self, table_name: str) -> dict[str, Any]:
        return self.read().get(table_name) or {}

    def window_end(self, table_name: str) -> datetime | None:
        value = self.item(table_name).get("window_end")
        return datetime.fromisoformat(value) if value else None

    def save(self, table_name: str, window_end: datetime, **facts: Any) -> None:
        state = self.read()
        state[table_name] = {"window_end": window_end.isoformat(), **facts}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def rename(self, old: str, new: str) -> None:
        """The table has a new name. What it already loaded stays known, and the old name starts again from nothing."""
        state = self.read()
        if old != new and old in state:
            state[new] = state.pop(old)
            self.path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def forget(self, table_name: str) -> None:
        state = self.read()
        if state.pop(table_name, None) is not None:
            self.path.write_text(json.dumps(state, indent=2), encoding="utf-8")
