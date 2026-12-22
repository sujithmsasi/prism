"""REST API objects whose lists have tables of their own (D179): load one pulled window into all of them.

The parts of the window go through the same table loader as a JSON file (`json_source.TableLoad`, D178): each record
becomes one row, and one row per list item in every child table. An item its record no longer has is closed, and so
are the items of a deleted record. One run is kept for each table, whatever the number of parts.

A window that stops halfway is pulled and loaded again by the next run. Rows that are the same add no version.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

from prism.connectors.file_csv import file_sha256
from prism.connectors.file_json import Part, SplitResult
from prism.connectors.file_json.flatten import TablePlan
from prism.connectors.rest_api.reader import is_deleted, part_records
from prism.core import json_path
from prism.core.config import Settings
from prism.core.json_source import Records, TableLoad
from prism.core.pipeline import FAILED, SUCCEEDED, TESTS_FAILED, make_batch_id
from prism.core.run_log import lines_since, log, mark, save
from prism.core.spec import ObjectSpec


class _RestRecords(Records):
    def deleted(self, record: dict[str, Any]) -> bool:
        return is_deleted(self.spec, record)


class _RestLoad(TableLoad):
    records_from = "from the API"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen: set[str] = set()  # the key hash of every record in the window
        self.live = 0  # and how many of them are not marked as deleted

    def _records(self, plan: TablePlan) -> Records:
        return _RestRecords(self.spec, plan)

    def _by_key(self, part: Part) -> dict[str, dict[str, Any]]:
        self.path = part.path  # the rows say which part they came from
        found: dict[str, dict[str, Any]] = {}
        for record in part_records(self.spec, part.path):  # the pull took out the ones that came twice
            key = self.records.key_hash(record)
            if key in self.seen:
                raise ValueError(f"two records have the same key, {self._key_text(record)}. Pick another key")
            self.seen.add(key)
            found[key] = record
            self.live += not self.records.deleted(record)
        return found

    def _key_text(self, record: dict[str, Any]) -> str:
        return ", ".join(f"{k} {json_path.to_text(json_path.get(record, self.spec.column(k).source))}"
                         for k in self.spec.key)

    def lists_gone(self) -> list[str]:
        """Lists that no record of the window has items in, although such rows were current until now."""
        return [] if self.live < 2 else [t.plan.list_path for t in self.tables[1:] if t.closed and not t.results]


def load_window(settings: Settings, spec: ObjectSpec, engine, paths: list[Path], records: list[int],
                info: dict[str, Any], now: datetime, business_date: date | None, *, compare: bool,
                too_many_gone: Callable[[set[str]], str | None]) -> tuple[bool, dict[str, Any]]:
    """(whether the whole window loaded, the run of the object's own table). `records` is the count in each part.
    `compare`: close what a full pull no longer returned, unless `too_many_gone` says why not."""
    start = mark()
    batch_id = make_batch_id(spec, file_sha256(paths[0]), now)
    load = _RestLoad(settings, spec, engine, paths[0], "", now, business_date or now.date(), batch_id)
    split = SplitResult(records=sum(records), changed=sum(records),
                        parts=[Part(i, path, n) for i, (path, n) in enumerate(zip(paths, records), start=1)])
    status, message, gone = SUCCEEDED, f"{split.records:,} records from the API loaded", 0
    try:
        for part in split.parts:
            if len(paths) > 1:
                log(f"REST API: loading part {part.number} of {len(paths)}")
            stopped = load.load_part(part, len(paths))
            if stopped is not None:
                status, message = stopped.status, stopped.message
                if len(paths) > 1:
                    message = f"part {part.number} of {len(paths)}: {message}"
                break
        if compare and status == SUCCEEDED:
            refused = too_many_gone(load.seen)
            if refused:
                status, message = TESTS_FAILED, refused
            elif spec.datalake.history == "scd2":
                gone = load.close_records(set(engine.current_keys(spec)) - load.seen)
                log(f"Datalake: {gone} record(s) closed because the API no longer returns them")
    except Exception as exc:  # noqa: BLE001 - recorded in the ledger and shown in the UI
        status, message = FAILED, f"load failed: {exc}"
    if gone:
        message += f", {gone:,} closed because the API no longer returns them"
    if status == SUCCEEDED and (lists := load.lists_gone()):
        message += (f". No record has items in {', '.join(lists)} any more, so their rows are closed. Check that the "
                    "API still sends them")
    log(f"REST API: {message}", "info" if status == SUCCEEDED else "error" if status == FAILED else "warn")
    save(settings.warehouse, batch_id, lines_since(start))
    results = [load.merged(table, split, status, message) for table in load.tables]
    for result in results:
        result.rows.pop("unchanged_records", None)  # every record of a pull is compared by the merge itself
        if len(paths) > 1:
            result.file = f"{spec.source.request.path} (REST API)"
    details = {**info, "part": len(paths), "parts": len(paths), "tables": load.changes(results)}
    return status == SUCCEEDED, load.record(results, {"rest_api": details})
