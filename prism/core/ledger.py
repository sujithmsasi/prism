"""A small local record of loaded files, runs and schema events, kept beside the warehouse.

Week 2 moves this into the metadata database (run, recon_result, test_result, schema_event tables).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class Ledger:
    def __init__(self, warehouse: Path):
        self.dir = warehouse / "_prism"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.loaded_path = self.dir / "loaded_files.json"

    def _loaded(self) -> dict[str, dict[str, Any]]:
        if self.loaded_path.exists():
            return json.loads(self.loaded_path.read_text(encoding="utf-8"))
        return {}

    def loaded_before(self, table: str, file_hash: str) -> dict[str, Any] | None:
        return self._loaded().get(f"{table}:{file_hash}")

    def loaded_by_hash(self, file_hash: str) -> list[dict[str, Any]]:
        """Every table (any engine) that loaded a file with this content, oldest first: {table, engine_scope, ...}."""
        out = []
        for k, v in self._loaded().items():
            table, _, h = k.rpartition(":")
            if h == file_hash:
                scope, _, name = table.rpartition("/")
                out.append({**v, "table": name, "engine_scope": scope})
        return sorted(out, key=lambda r: str(r.get("time") or ""))

    def mark_loaded(self, table: str, file_hash: str, info: dict[str, Any]) -> None:
        data = self._loaded()
        data[f"{table}:{file_hash}"] = info
        self.loaded_path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")

    def rename_object(self, old_object: str, new_object: str, old_table: str, new_table: str) -> None:
        """Move an object's loaded files, runs and schema events to its new name (D45)."""
        loaded = {(f"{new_table}:{k.split(':', 1)[1]}" if k.split(":", 1)[0] == old_table else k): v
                  for k, v in self._loaded().items()}
        self.loaded_path.write_text(json.dumps(loaded, indent=2, default=str), encoding="utf-8")
        for name in ("runs.jsonl", "schema_events.jsonl"):
            records = self._read(name)
            for r in records:
                if r.get("object") == old_object:
                    r["object"] = new_object
                    if r.get("table") == old_table:
                        r["table"] = new_table
            (self.dir / name).write_text("".join(json.dumps(r, default=str) + "\n" for r in records),
                                         encoding="utf-8")

    def rename_table(self, old_table: str, new_table: str) -> None:
        """The runs of a child table, whose object is renamed with it (D178)."""
        runs = self._read("runs.jsonl")
        for r in runs:
            if r.get("table") == old_table:
                r["table"] = new_table
        (self.dir / "runs.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in runs),
                                             encoding="utf-8")

    def forget_object(self, obj: str, table: str) -> None:
        """An object was deleted (D72): forget its loaded files (every engine's scope), runs and schema events."""
        loaded = {k: v for k, v in self._loaded().items() if k.split(":", 1)[0].rsplit("/", 1)[-1] != table}
        self.loaded_path.write_text(json.dumps(loaded, indent=2, default=str), encoding="utf-8")
        for name in ("runs.jsonl", "schema_events.jsonl"):
            records = [r for r in self._read(name) if r.get("object") != obj]
            (self.dir / name).write_text("".join(json.dumps(r, default=str) + "\n" for r in records),
                                         encoding="utf-8")

    def forget_spark_files(self, table: str) -> None:
        """The Spark engine's loaded-file records of a table whose Spark tables were dropped (D75)."""
        loaded = {k: v for k, v in self._loaded().items() if k.split(":", 1)[0] != f"spark/{table}"}
        self.loaded_path.write_text(json.dumps(loaded, indent=2, default=str), encoding="utf-8")

    def _append(self, name: str, record: dict[str, Any]) -> None:
        with (self.dir / name).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")

    def record_run(self, record: dict[str, Any]) -> None:
        self._append("runs.jsonl", record)

    def update_run(self, record: dict[str, Any]) -> None:
        """Write the record of a run again: its batch waited in staging and is loaded now (D212)."""
        before = self.runs()
        if not any(r.get("batch_id") == record["batch_id"] for r in before):
            return self.record_run(record)
        runs = [record if r.get("batch_id") == record["batch_id"] else r for r in before]
        (self.dir / "runs.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in runs), encoding="utf-8")

    def add_run_rows(self, batch_id: str, **rows: int) -> None:
        """Add counts found after a run was recorded, such as records closed once every part had loaded."""
        runs = self.runs()
        for r in runs:
            if r.get("batch_id") == batch_id:
                counts = r.setdefault("rows", {})
                for k, v in rows.items():
                    counts[k] = counts.get(k, 0) + v
        path = self.dir / "runs.jsonl"
        path.write_text("".join(json.dumps(r, default=str) + "\n" for r in runs), encoding="utf-8")

    def record_schema_event(self, record: dict[str, Any]) -> None:
        self._append("schema_events.jsonl", record)

    def _read(self, name: str) -> list[dict[str, Any]]:
        path = self.dir / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def runs(self) -> list[dict[str, Any]]:
        return self._read("runs.jsonl")

    def schema_events(self) -> list[dict[str, Any]]:
        return self._read("schema_events.jsonl")

    def update_schema_event(self, batch_id: str, **fields: Any) -> None:
        events = self.schema_events()
        for e in events:
            if e.get("batch_id") == batch_id:
                e.update(fields)
        path = self.dir / "schema_events.jsonl"
        path.write_text("".join(json.dumps(e, default=str) + "\n" for e in events), encoding="utf-8")
