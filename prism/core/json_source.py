"""JSON files as a source (D178): split the file part by part, open each part into the object's tables, load them.

One run loads one delivered file into the object's own table and all its child tables:

1. Split (`connectors/file_json/splitter`): one pass over the file. Records that did not change since the last load
   are skipped, and the rest go to small part files. A file that is cut off or broken stops here, with nothing loaded.
2. Load, one part at a time: each record becomes one row, and one row per list item in every child table. The rows
   go through the usual staging tests and the datalake's SCD2 merge.
3. Child rows follow their record: an item the record no longer has is closed.

A run that stops halfway is simply run again. The parts already in the datalake are skipped, as their records are now
unchanged. The first load of several parts goes a quicker way: see `json_first_load`.
"""

from __future__ import annotations

import gzip
import json
import shutil
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from prism.connectors.file_csv import FileRead, SchemaChange, file_sha256, record_hash
from prism.connectors.file_csv.connector import OP_DELETE, OP_INSERT, hashed_columns
from prism.connectors.file_json import (JsonFileError, Part, RecordIndex, SplitResult, no_garbage_checks,
                                        split_file, table_plans)
from prism.connectors.file_json.flatten import (FlattenError, TablePlan, Values, attribute_paths, item_paths, matches,
                                                  read_value, spec_digest)
from prism.connectors.file_json.index import text_hash
from prism.connectors.file_json.splitter import PART_BYTES, PART_RECORDS
from prism.core import json_first_load, json_path
from prism.core.change_list import Load
from prism.core.checks import CheckResult
from prism.core.config import Settings
from prism.core.json_path import IN_ITEM
from prism.core.ledger import Ledger
from prism.core.pipeline import (FAILED, SKIPPED, SUCCEEDED, RunResult, _run_control, make_batch_id,
                                 record_run_control, run_file, skip_message)
from prism.core.run_log import lines_since, log, mark, save
from prism.core.spec import PARENT_KEY, ObjectSpec
from prism.core.staging import effective_time, key_hash
from prism.core.types import ParseError, parse_value

PROGRESS_BYTES = 500_000_000
WALK_ALL = 2000  # records of a part checked for new attributes one by one; after that every WALK_EVERY-th
WALK_EVERY = 50
KINDS_NAMED = 3  # kinds of left-out records the run log names; the rest are counted together
KINDS_COUNTED = 1000  # different kinds counted one by one, so a poor choice of field cannot fill the memory
KIND_LENGTH = 60
OTHER_KIND = "\0other"


def _number(settings: Settings, name: str, default: int) -> int:
    try:
        return max(1, int(settings.json_files.get(name) or default))
    except (TypeError, ValueError):
        return default


def part_limits(settings: Settings) -> tuple[int, int]:
    """The most records and the most bytes of JSON text in one part."""
    return (_number(settings, "part_records", PART_RECORDS),
            _number(settings, "part_mb", PART_BYTES // 2**20) * 2**20)


def _state(settings: Settings, folder: str, engine, spec: ObjectSpec, suffix: str = "") -> Path:
    scope = getattr(engine, "ledger_scope", "").replace("/", "_")
    return settings.warehouse / "_prism" / folder / f"{scope}{spec.table_name}{suffix}"


def forget(settings: Settings, table: str) -> None:
    """The object was deleted or its tables were dropped: forget what was loaded, on every engine."""
    for scope in ("", "spark_"):
        (settings.warehouse / "_prism" / "json_index" / f"{scope}{table}.db").unlink(missing_ok=True)
        (settings.warehouse / "_prism" / "json_paths" / f"{scope}{table}.json").unlink(missing_ok=True)
        shutil.rmtree(settings.warehouse / "_prism" / "json_parts" / f"{scope}{table}", ignore_errors=True)


def learn(settings: Settings, spec: ObjectSpec, paths: list[str]) -> None:
    """Remember the attributes of the sample an object was drafted from. The first load then flags the ones the
    sample did not have. The others were on screen, so leaving one out was a choice."""
    for scope in ("", "spark_"):
        path = settings.warehouse / "_prism" / "json_paths" / f"{scope}{spec.table_name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict.fromkeys(paths, "sample"), indent=1, sort_keys=True, ensure_ascii=False),
                        encoding="utf-8")


def learned(settings: Settings, engine, spec: ObjectSpec) -> set[str]:
    """The attributes of the sample an object was drafted from, and of earlier loads of a JSON file."""
    path = _state(settings, "json_paths", engine, spec, ".json")
    return set(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else set()


def rename(settings: Settings, old: str, new: str) -> None:
    for scope in ("", "spark_"):
        for folder, suffix in (("json_index", ".db"), ("json_paths", ".json")):
            path = settings.warehouse / "_prism" / folder / f"{scope}{old}{suffix}"
            if folder == "json_index" and scope:
                path.unlink(missing_ok=True)  # Spark tables may not follow a rename: compare every record again
            elif path.exists():
                path.replace(path.with_name(f"{scope}{new}{suffix}"))


# Records ---------------------------------------------------------------------------------------------------------

class Records:
    """What the spec says about a record: which ones to keep, which mean a delete, and the record's key."""

    def __init__(self, spec: ObjectSpec, plan: TablePlan):
        self.spec = spec
        self.values: Values | None = plan.values
        src = spec.source
        self._keep, self._gone = (self._rule(getattr(src, name, None)) for name in ("keep", "deleted_when"))
        self.other_kinds: Counter[str] = Counter()  # what the records left out have in place of the kind to load
        readers = {r.name: r for r in plan.columns}
        self._key = [(spec.column(k), readers[k], readers.get(spec.column(k).time_zone_from or "")) for k in spec.key]

    @staticmethod
    def _rule(m) -> tuple[tuple[str, ...], set[str], str] | None:
        return (json_path.parse_path(m.path), m.wanted, m.path) if m else None

    def _is(self, record: dict[str, Any], rule) -> bool:
        steps, wanted, path = rule
        return matches(record, steps, wanted, self.values, path)

    def kept(self, record: dict[str, Any]) -> bool:
        """Is it of the kind the spec loads? A delete may come without its kind, and it counts too."""
        if self._keep is None or self._is(record, self._keep):
            return True
        steps, _, path = self._keep
        kind = json_path.to_text(read_value(record, steps, None, self.values, path))
        if self.deleted(record) and not kind:
            return True
        known = kind in self.other_kinds or len(self.other_kinds) < KINDS_COUNTED
        self.other_kinds[kind if known and len(kind or "") <= KIND_LENGTH else OTHER_KIND] += 1
        return False

    def why_left_out(self) -> str:
        """Which records the spec loads, and what the others had there. Empty when none was left out."""
        if not self.other_kinds:
            return ""
        keep = self.spec.source.keep
        wanted = keep.equals if isinstance(keep.equals, str) else " or ".join(keep.equals)
        named = [(k, n) for k, n in self.other_kinds.most_common() if k != OTHER_KIND][:KINDS_NAMED]
        shown = [f"{n:,} with {k or 'no value'}" for k, n in named]
        if rest := self.other_kinds.total() - sum(n for _, n in named):
            shown.append(f"{rest:,} with other values")
        return f"The spec loads only records where {keep.path} is {wanted}. Left out: {', '.join(shown)}."

    def deleted(self, record: dict[str, Any]) -> bool:
        return self._gone is not None and self._is(record, self._gone)

    def key_hash(self, record: dict[str, Any]) -> str:
        row = {}
        for column, reader, zone in self._key:
            text = reader.text(record, self.values)
            try:
                row[column.name] = parse_value(text, column.type, zone.text(record, self.values) if zone else None)
            except ParseError as exc:
                raise ValueError(f"key {column.name}: {exc}") from exc
            if row[column.name] is None and column.required:
                raise ValueError(f"no value for the key {column.name} at {column.source}")
        return key_hash(self.spec, row)

    def short_key(self, record: dict[str, Any]) -> bytes:
        return bytes.fromhex(self.key_hash(record))[:16]


def _short(key: str) -> bytes:
    return bytes.fromhex(key)[:16]


# New attributes --------------------------------------------------------------------------------------------------

class _Attributes:
    """Attributes seen in the records, to report the ones that are new since earlier loads (D178)."""

    def __init__(self, path: Path, spec: ObjectSpec, values: Values | None):
        self.path = path
        self.values = values
        self.known: dict[str, str] | None = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        src = spec.source
        self.declared = [json_path.parse_path(p) for p in (
            *(c.source for c in spec.columns), *(t.path for t in spec.child_tables if not json_path.split_item_path(t.path)[0]),
            *(m.path for m in (getattr(src, "keep", None), src.deleted_when) if m))]
        # For each list with a table: the paths declared inside its items, also the lists in them that have a table
        self.lists = {t.path: [json_path.parse_path(c.source) for c in t.columns if c.source.startswith("$")]
                      for t in spec.child_tables}
        for path in self.lists:
            around, inside = json_path.split_item_path(path)
            if around in self.lists:
                self.lists[around].append(json_path.parse_path(inside))
        self.found: set[str] = set()

    def look(self, record: dict[str, Any]) -> None:
        for path, value in attribute_paths(record, self.values):
            if value == []:
                continue  # nothing to load yet, so nothing to report
            self.found.add(path)
            if path in self.lists and isinstance(value, list):
                self.found.update(item_paths(path, value, self.values, self.lists))

    def _is_declared(self, path: str) -> bool:
        where, inside = json_path.split_item_path(path)
        steps = json_path.parse_path(inside)
        declared = self.lists.get(where, []) if where else self.declared
        return any(steps[: len(d)] == d or d[: len(steps)] == steps for d in declared)

    def _is_new_list(self, path: str) -> bool:
        """The first time a child table is loaded, the attributes of its items are learned, not reported."""
        where = json_path.split_item_path(path)[0]
        return bool(where) and not any(k.startswith(where + IN_ITEM) for k in self.known or ())

    def new(self) -> list[str]:
        """Attributes not seen before and not in the spec. With nothing known from a sample or an earlier load, the
        load only learns what there is."""
        if self.known is None:
            return []
        return sorted(p for p in self.found
                      if p not in self.known and not self._is_declared(p) and not self._is_new_list(p))

    def save(self, today: str) -> None:
        known = {**{p: today for p in self.found}, **(self.known or {})}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(known, indent=1, sort_keys=True, ensure_ascii=False), encoding="utf-8")


# Loading ---------------------------------------------------------------------------------------------------------

@dataclass
class _Table:
    """One table's part of the run: the rows of the part being loaded, and the results of the parts so far."""

    plan: TablePlan
    hashed: list[bool]
    rows: list[dict[str, Any]] = field(default_factory=list)
    results: list[tuple[int, RunResult]] = field(default_factory=list)
    closed: int = 0

    @property
    def spec(self) -> ObjectSpec:
        return self.plan.spec


class TableLoad:
    """One run of one object: its records, part by part, into its own table and its child tables. REST API objects
    use it too, with their own way to read a part (D179)."""

    records_from = "in the file"

    def __init__(self, settings: Settings, spec: ObjectSpec, engine, path: Path, file_hash: str, now: datetime,
                 business_date: date, batch_id: str):
        self.settings, self.spec, self.engine, self.path = settings, spec, engine, path
        self.file_hash, self.now, self.business_date, self.batch_id = file_hash, now, business_date, batch_id
        plans = table_plans(spec)
        self.records = self._records(plans[0])
        carried = set(spec._carried()) - set(spec.key)
        self.tables = []
        for i, plan in enumerate(plans):
            keep = hashed_columns(spec) if i == 0 else {c.name for c in plan.spec.columns if not c.staging_only} - carried
            self.tables.append(_Table(plan, [c.name in keep for c in plan.spec.columns]))
        self.attributes = _Attributes(_state(settings, "json_paths", engine, spec, ".json"), spec, plans[0].values)
        self.repeated = 0
        self.part_of: Callable[[bytes], int | None] | None = None  # set when parts are opened at the same time

    def _records(self, plan: TablePlan) -> Records:
        return Records(self.spec, plan)

    def _row(self, table: _Table, values: list[str], batch_id: str, op: str) -> dict[str, Any]:
        c = self.settings.col
        row: dict[str, Any] = dict(zip((col.name for col in table.spec.columns), values))
        row[c("batch_id")] = batch_id
        row[c("load_timestamp")] = self.now
        row[c("record_hash")] = record_hash([v for v, hashed in zip(values, table.hashed) if hashed])
        row[c("op_type")] = op
        row[c("etl_business_date")] = self.business_date
        row[c("schema_version")] = self.spec.spec_version
        row[c("source_file")] = self.path.name
        return row

    def _by_key(self, part: Part) -> dict[str, dict[str, Any]]:
        """The records of a part by the hash of their key. When one is in it more than once, the last one is kept."""
        found: dict[str, dict[str, Any]] = {}
        with gzip.open(part.path, "rb") as fh:
            for i, line in enumerate(fh):
                record = json_path.loads(line)
                if i < WALK_ALL or i % WALK_EVERY == 0:
                    self.attributes.look(record)
                key = self.records.key_hash(record)
                last = self.part_of(_short(key)) if self.part_of else part.number
                if last is None:  # counting it as repeated would lose it
                    raise RuntimeError("the list of the records in this file is not complete. Load the file again")
                if last != part.number:
                    self.repeated += 1  # a later part has this record again
                    continue
                if found.pop(key, None) is not None:
                    self.repeated += 1
                found[key] = record
        return found

    @no_garbage_checks()
    def _read(self, part: Part, batch_id: str) -> dict[str, datetime]:
        """Open a part into rows of every table. Returns the keys of its records, each with the time that dates it."""
        found = self._by_key(part)
        for table in self.tables:
            table.rows = []
        for key, record in found.items():
            gone = self.records.deleted(record)
            for table in self.tables[:1] if gone else self.tables:
                for values in table.plan.rows(record, key):
                    table.rows.append(self._row(table, values, batch_id, OP_DELETE if gone else OP_INSERT))
        return dict(zip(found, (self._dated(row) for row in self.tables[0].rows)))

    def _dated(self, row: dict[str, Any]) -> datetime:
        """record_effective_date of this record's new version: list items it no longer has close at that time."""
        name = self.spec.datalake.effective_date_column if self.spec.datalake.effective_date == "column" else None
        if name:
            column = self.spec.column(name)
            try:
                row = {**row, name: parse_value(row[name], column.type, row.get(column.time_zone_from or ""))}
            except ParseError:
                return self.now  # the staging tests stop this part before anything is closed
        return effective_time(self.settings, self.spec, row, self.now)

    def part_batch_id(self, number: int, total: int) -> str:
        return self.batch_id if total == 1 else f"{self.batch_id}_p{number:05d}"

    def load_part(self, part: Part, total: int) -> RunResult | None:
        """Load one part into every table. Returns the result that stopped the run, or None when all loaded."""
        batch_id = self.part_batch_id(part.number, total)
        parents = self._read(part, batch_id)
        for table in self.tables:
            keys: set[str] = set()
            if table.rows:
                spec = table.spec.model_copy(update={"load_mode": "incremental_file"})  # gone records close at the end
                header = [c.source for c in spec.columns]
                given = FileRead(self.path, self.file_hash, header, table.rows, SchemaChange())
                result = run_file(self.settings, spec, self.path, self.engine, given=given, batch_id=batch_id,
                                  now=self.now, business_date=self.business_date, part=(part.number, total),
                                  keys_seen=keys)
                table.results.append((part.number, result))
                table.rows = []
                if result.status != SUCCEEDED:
                    return result
            if table.plan.list_steps is not None:
                self.close(table, PARENT_KEY, parents, keys)
        return None

    def close(self, table: _Table, column: str, values: dict[str, datetime], keep: set[str]) -> int:
        if table.spec.datalake.history != "scd2":
            return 0
        n = self.engine.close_rows(table.spec, column, values, keep,
                                   Load(self.batch_id, self.now, self.business_date))
        table.closed += n
        return n

    def close_gone(self, index: RecordIndex) -> int:
        """A full export: close the records the file no longer has."""
        if self.spec.datalake.history != "scd2":
            return 0
        by_short = {_short(k): k for k in self.engine.current_keys(self.spec)}
        gone = index.not_seen(by_short)
        if not gone:
            return 0
        index.forget(gone)
        return self.close_records(by_short[k] for k in gone)

    def close_records(self, gone: Iterable[str]) -> int:
        """Close records the source no longer has, by the hash of their key, and their child rows. The records close
        last, so a run that stops halfway finds them again."""
        by_run = self.spec.datalake.effective_date in ("business_date", "file_name")
        at = self._dated({self.settings.col("etl_business_date"): self.business_date,
                          self.settings.col("source_file"): self.path.name}) if by_run else self.now
        keys = dict.fromkeys(gone, at)
        for table in self.tables[1:]:
            self.close(table, PARENT_KEY, keys, set())
        return self.close(self.tables[0], "key_hash", keys, set())

    # Results ------------------------------------------------------------------------------------------------

    def merged(self, table: _Table, split: SplitResult, status: str, message: str) -> RunResult:
        """One result per table for the whole file, whatever the number of parts."""
        first = table is self.tables[0]
        out = RunResult(batch_id=self.batch_id, file=self.path.name, status=status, message=message,
                        started=self.now.isoformat(), finished=datetime.now(timezone.utc).isoformat(),
                        spec_version=self.spec.spec_version, etl_business_date=self.business_date.isoformat(),
                        engine=getattr(self.engine, "name", ""))
        rows: dict[str, int] = {"file": 0, "staging": 0, "datalake": 0, "datalake_inserted": 0, "datalake_updated": 0,
                                "datalake_skipped": 0}
        for _, r in table.results:
            for name, n in r.rows.items():
                rows[name] = n if name == "base_total" else rows.get(name, 0) + n
        if table.closed or rows.get("datalake_deleted"):
            rows["datalake_deleted"] = rows.get("datalake_deleted", 0) + table.closed
        out.checks = _merge_checks(table.results, len(split.parts))
        if first:
            loaded = rows["file"]
            if status == SUCCEEDED:
                extra = f" + {self.repeated:,} repeated" if self.repeated else ""
                out.checks.append(CheckResult(
                    "changed_records_loaded", "recon", split.changed == loaded + self.repeated,
                    f"{split.changed:,} new or changed records {self.records_from} = {loaded:,} rows loaded{extra}"))
            rows.update(file=split.records, unchanged_records=split.unchanged)
            if split.left_out:
                rows["left_out_records"] = split.left_out
        out.rows = rows
        return out

    def changes(self, results: list[RunResult]) -> list[dict[str, Any]]:
        """What changed in each table, for the run's details on the page."""
        return [{"ref": t.spec.object, "table": t.spec.table_name,
                 "new": r.rows["datalake_inserted"], "changed": r.rows["datalake_updated"],
                 "unchanged": r.rows["datalake_skipped"], "closed": r.rows.get("datalake_deleted", 0)}
                for t, r in zip(self.tables, results)]

    def record(self, results: list[RunResult], details: dict[str, Any], *, reprocess: bool = False) -> dict[str, Any]:
        """Keep one run for each table that got rows. Returns the run of the object's own table, with the details."""
        ledger = Ledger(self.settings.warehouse)
        first: dict[str, Any] = {}
        for i, (table, result) in enumerate(zip(self.tables, results)):
            if i and not table.results and not table.closed:
                continue  # nothing reached this child table: no run to show for it
            control = _run_control(self.settings)
            if control is not None:
                try:
                    result.run_type, _ = control.run_type(control.object_id(table.spec), self.business_date,
                                                          reprocess=reprocess)
                    record_run_control(control, table.spec, result, self.engine)
                except Exception as exc:  # noqa: BLE001 - the run itself stands; say the record failed
                    result.message += f" (run control not recorded: {exc})"
            record = {**result.to_dict(), **(details if i == 0 else {})}
            ledger.record_run({"object": self.spec.object, "table": table.spec.table_name, **record})
            first = first or record
        return first


def _merge_checks(results: list[tuple[int, RunResult]], parts: int) -> list[CheckResult]:
    merged: dict[tuple[str, str], list[tuple[int, CheckResult]]] = {}
    for number, r in results:
        for c in r.checks:
            merged.setdefault((c.layer, c.name), []).append((number, c))
    out = []
    for (layer, name), items in merged.items():
        bad = [(n, c) for n, c in items if not c.passed]
        if len(items) == 1 and parts == 1:
            out.append(items[0][1])
        elif bad:
            n, c = bad[0]
            out.append(CheckResult(name, layer, False, f"part {n}: {c.detail}", c.samples, c.blocking))
        else:
            out.append(CheckResult(name, layer, True, f"passed in all {len(items)} parts loaded", [],
                                   items[0][1].blocking))
    return out


class JsonSplitError(ValueError):
    """The file cannot be split; the message is safe to show."""


def split_only(path: str | Path, out: str | Path, *, key: str | None = None, records_path: str | None = None,
               index: str | Path | None = None, part_records: int = PART_RECORDS, part_mb: int = PART_BYTES // 2**20,
               progress: Callable[[SplitResult], None] | None = None) -> tuple[SplitResult, dict[str, Any]]:
    """Split a file into parts without a spec or a table, to try a real file. The key and the place of the records
    are found from the first records when they are not given. With an index file, a later file gives only the
    records that are new or changed since the one before."""
    from prism.core import json_onboard

    found = json_onboard.profile(path, records_path=records_path, limit=500)
    where = found["records_path"]
    key = key or found["candidate_key"][0]
    steps = json_path.parse_path(key)

    def key_of(record: dict[str, Any]) -> bytes:
        text = json_path.to_text(json_path.get(record, steps))
        if not text:
            raise ValueError(f"no value for the key at {key}")
        return text_hash(text.encode())

    kept = RecordIndex(index, f"{where} {key}") if index else None
    try:
        result = split_file(path, out, key_of=key_of, records_path=where, index=kept, part_records=part_records,
                            part_bytes=part_mb * 2**20, progress=progress)
        if kept:
            kept.start_loading()
        for part in result.parts if kept else ():
            kept.part_loaded(part.number)
    except JsonFileError as exc:
        raise JsonSplitError(str(exc)) from exc
    finally:
        if kept:
            kept.close()
    return result, {**found, "key": key}


def run(settings: Settings, spec: ObjectSpec, engine, files: list[Path], *, force: bool = False,
        business_date: date | None = None) -> list[dict[str, Any]]:
    """Load the files one after another. Returns one result per file: the object's own table, with the counts of its
    child tables under `json`."""
    return [run_json_file(settings, spec, engine, f, force=force, business_date=business_date) for f in files]


def run_json_file(settings: Settings, spec: ObjectSpec, engine, path: str | Path, *, force: bool = False,
                  now: datetime | None = None, business_date: date | None = None) -> dict[str, Any]:
    path = Path(path)
    now = now or datetime.now(timezone.utc)
    business_date = business_date or now.date()
    ledger = Ledger(settings.warehouse)
    ledger_table = getattr(engine, "ledger_scope", "") + spec.table_name
    start = mark()
    file_hash = file_sha256(path)
    batch_id = make_batch_id(spec, file_hash, now)
    load = TableLoad(settings, spec, engine, path, file_hash, now, business_date, batch_id)
    split = SplitResult()
    log(f"{path.name}: {path.stat().st_size / 1e6:,.1f} MB, run on the {getattr(engine, 'name', 'local')} engine, "
        f"business date {business_date}, batch {batch_id}")
    previous = ledger.loaded_before(ledger_table, file_hash)

    first = False

    def finish(status: str, message: str) -> dict[str, Any]:
        level = "info" if status in (SUCCEEDED, SKIPPED) else "error" if status == FAILED else "warn"
        log(f"{path.name}: {status.replace('_', ' ')}: {message}", level)
        save(settings.warehouse, batch_id, lines_since(start))
        results = [load.merged(t, split, status, message) for t in load.tables]
        details = {"layout": split.layout, "records": split.records, "changed": split.changed,
                   "unchanged": split.unchanged, "left_out": split.left_out,
                   "left_out_why": split.left_out_why, "parts": len(split.parts),
                   "megabytes": round(split.bytes_read / 1e6, 1), "split_seconds": round(split.seconds, 1),
                   "first_load": first, "tables": load.changes(results)}
        if previous:
            for result in results:
                result.reprocessed_from = previous["batch_id"] if status != SKIPPED else None
        return load.record(results, {"json": details}, reprocess=bool(previous))

    if previous and not force:
        return finish(SKIPPED, skip_message(spec, previous))

    parts_dir = _state(settings, "json_parts", engine, spec)
    full = spec.load_mode == "full_file"
    index_path = _state(settings, "json_index", engine, spec, ".db")
    index = RecordIndex(index_path, spec_digest(spec))
    plan = json_first_load.Plan(parts_dir, settings, spec, path, file_hash, business_date)
    keep_parts = False  # after a stop in a first load, so the next run carries on
    told = 0

    def progress(s: SplitResult) -> None:
        nonlocal told
        if s.bytes_read - told >= PROGRESS_BYTES:
            told = s.bytes_read
            log(f"Split: {s.bytes_read / 1e9:.1f} GB read, {s.records:,} records, {s.unchanged:,} unchanged, "
                f"{len(s.parts)} parts so far ({s.mb_per_second:.0f} MB a second)")

    try:
        if not engine.count(spec, "datalake"):  # new, emptied or dropped tables: nothing counts as loaded
            index.forget_all()
        ready = None if force else plan.read(index)
        if ready and json_first_load.fits(settings, spec, engine, plan.id):
            split = ready
            log(f"Split: the {len(split.parts)} parts of the run that stopped are still here, so the file is not read again")
        else:
            json_first_load.clear_unfinished(engine, spec)
            try:
                part_records, part_bytes = part_limits(settings)
                split = split_file(path, plan.clear(), key_of=load.records.short_key, records_path=spec.source.records_path,
                                   keep=load.records.kept, index=index, track_seen=full, reload_all=force,
                                   part_records=part_records, part_bytes=part_bytes, progress=progress)
                split.left_out_why = load.records.why_left_out()
            except (JsonFileError, FlattenError) as exc:
                return finish(FAILED, f"{exc}. Nothing was loaded")
        log(f"Split: {split.records:,} records in {split.seconds:.1f} seconds ({split.layout}): {split.changed:,} new "
            f"or changed in {len(split.parts)} parts, {split.unchanged:,} unchanged")
        if split.left_out:
            are = "record is" if split.left_out == 1 else "records are"
            log(f"Split: {split.left_out:,} {are} left out. {split.left_out_why}")
        if not split.records:
            return finish("stopped_empty_file", "file has no records")
        if full and split.left_out == split.records:
            return finish("stopped_empty_file", f"none of the {split.records:,} records in the file is of the kind the "
                                                "spec loads, so nothing was closed")
        index.start_loading()
        first = plan.started or (len(split.parts) > 1 and json_first_load.fits(settings, spec, engine))
        if first:
            if not plan.started:
                plan.start(split, now, index)
            keep_parts = True
            stopped = json_first_load.run(load, split, plan, index_path)
            if stopped is not None:
                return finish(stopped.status, stopped.message)
            index.part_loaded(len(split.parts))
            keep_parts = False
        for part in () if first else split.parts:
            log(f"Load: part {part.number} of {len(split.parts)}, {part.records:,} records")
            stopped = load.load_part(part, len(split.parts))
            if stopped is not None:
                before = part.number - 1
                kept = f" The {before} parts before it are loaded and will be skipped next time." if before else ""
                return finish(stopped.status, f"part {part.number} of {len(split.parts)}: {stopped.message}.{kept}")
            index.part_loaded(part.number)
            part.path.unlink(missing_ok=True)
        gone = load.close_gone(index) if full else 0
        if gone:
            log(f"Datalake: {gone:,} records are no longer in the file, so they are closed")
        for table in load.tables:  # after the last part: base follows the datalake (D215)
            engine.match_base(table.spec, now, engine.datalake_save(table.spec))
        ledger.mark_loaded(ledger_table, file_hash, {"batch_id": batch_id, "file": path.name, "time": now.isoformat(),
                                                     "spec_version": spec.spec_version})
        note = _flag_new_attributes(ledger, load)
        done = (f"{split.changed:,} new or changed records loaded, {split.unchanged:,} unchanged" if split.changed
                else f"all {split.unchanged:,} records are unchanged")
        return finish(SUCCEEDED, f"{done}{f', {gone:,} no longer in the file' if gone else ''}{note}")
    except Exception as exc:  # noqa: BLE001 - recorded in the ledger and shown in the UI
        log(f"{type(exc).__name__}: {exc}", "error")
        return finish(FAILED, f"load failed: {exc}")
    finally:
        index.close()
        if not keep_parts:
            shutil.rmtree(parts_dir, ignore_errors=True)


def _flag_new_attributes(ledger: Ledger, load: TableLoad) -> str:
    """Report attributes that were never seen before. The load does not stop: the landed file keeps them (D178)."""
    new = load.attributes.new()
    load.attributes.save(load.now.date().isoformat())
    if not new:
        return ""
    ledger.record_schema_event({
        "object": load.spec.object, "file": load.path.name, "batch_id": load.batch_id, "time": load.now.isoformat(),
        "added": new, "missing": [], "decision": "pending", "policy": "load_and_flag",
        "engine": getattr(load.engine, "name", "")})
    log(f"New attributes, not loaded yet: {', '.join(new)}", "warn")
    return f". {len(new)} new attribute{'s' if len(new) > 1 else ''} to review"
