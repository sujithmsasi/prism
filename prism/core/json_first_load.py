"""The first load of a JSON object, into tables that are still empty (D178).

Every record of a first load is new, so there is nothing to compare with the datalake. Part after part would still
write to every table once per part: 57 parts and 50 tables make thousands of small saves, and they take most of the
time. Here the parts are prepared at the same time, each in its own process:

1. A process opens one part, runs the usual staging tests and writes one Parquet file for each table.
2. When every part is ready, the small files of each table are joined, and the table takes them in one save. The
   record's own table is last.

Until step 2 nothing is in the tables, so wrong data in one part loads nothing. The part files and the finished work
stay in the state folder: after a stop, the next run of the same file prepares only the parts that are missing.

Each save carries the mark of its load. So a later run knows which tables took their rows, also when the state folder
is lost: the same load does not save them again, and any other load empties them first (`clear_unfinished`).
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import shutil
import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from prism.connectors.file_json import Part, RecordIndex, SplitResult
from prism.core.change_list import Load
from prism.core.checks import CheckResult
from prism.core.config import Settings
from prism.core.pipeline import SUCCEEDED, RunResult
from prism.core.run_log import log
from prism.core.spec import ObjectSpec
from prism.engine.local_iceberg import LocalIcebergEngine

MOST_WORKERS = 4  # each holds one part in memory, up to about 1 GB
PLAN = "plan.json"
PLAN_VERSION = 1  # raise it when the files in the state folder change, so work of an older PRISM is not used
MARK = "prism.first-load"  # on the save of each table: the load that made it
FILE_BYTES = 128 * 1024 * 1024  # size of one file in a table, at most
GROUP_BYTES = 64 * 1024 * 1024  # rows held in memory while files are joined


def workers(settings: Settings) -> int:
    """How many parts to prepare at the same time. 0 loads one part after another, also into an empty table."""
    try:
        return max(0, int(settings.json_files["workers"]))
    except (KeyError, TypeError, ValueError):
        return min(MOST_WORKERS, os.cpu_count() or 1)


def fits(settings: Settings, spec: ObjectSpec, engine, load_id: str | None = None) -> bool:
    """Only for the local engine, and only while the tables are empty (or hold what this load already saved)."""
    return (workers(settings) > 0 and isinstance(engine, LocalIcebergEngine) and not spec.base.enabled
            and all(not engine.count(t, "datalake") or (load_id and saved_by(engine, t) == load_id)
                    for t in (spec, *spec.child_specs())))


def saved_by(engine: LocalIcebergEngine, spec: ObjectSpec) -> str | None:
    """The first load that made the last save of this table, or None when anything else did."""
    last = engine.table(spec, "datalake").current_snapshot()
    return last.summary[MARK] if last and last.summary else None


def clear_unfinished(engine, spec: ObjectSpec) -> None:
    """A first load that stopped between two saves leaves child tables with rows and the record's own table empty.
    A load that does not carry it on starts from empty tables, else those rows would stay without their record."""
    if not isinstance(engine, LocalIcebergEngine) or engine.count(spec, "datalake"):
        return
    for child in spec.child_specs():
        if engine.count(child, "datalake") and saved_by(engine, child):
            log(f"First load: {child.table_name} has rows of a load that stopped, so it is emptied")
            engine.table(child, "datalake").delete()


# What is kept on disk between two runs ------------------------------------------------------------------------------

def _shape(settings: Settings, spec: ObjectSpec) -> str:
    """Changes with anything that decides how rows look or which tests they must pass."""
    return hashlib.sha256(json.dumps([
        PLAN_VERSION, spec.model_dump(mode="json"), settings.landing_columns, settings.scd2_columns,
        settings.scd2_flags, settings.scd2_open_end], sort_keys=True, default=str).encode()).hexdigest()


class Plan:
    """The split parts and what is ready, so a run after a stop carries on. Each load has a folder of its own inside the
    object's state folder, so a process left from an earlier load can never add to this one."""

    def __init__(self, root: Path, settings: Settings, spec: ObjectSpec, path: Path, file_hash: str, business_date: date):
        self.root, self.path = root, root / PLAN
        self.same = {"file": path.name, "file_hash": file_hash, "business_date": business_date.isoformat(),
                     "shape": _shape(settings, spec)}
        self.data: dict[str, Any] = {}

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def folder(self) -> Path:
        return self.root / self.id

    @property
    def now(self) -> datetime:
        """The load time of every row, also of the parts a later run prepares: a stop may cross midnight."""
        return datetime.fromisoformat(self.data["now"])

    def read(self, index: RecordIndex) -> SplitResult | None:
        """The split of an earlier run over the same file with the same spec, when all of it is still there: its files,
        and the index that says which part has the last version of a record."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if {k: data[k] for k in self.same} != self.same or data["waiting"] != index.waiting():
                return None
            split = SplitResult(**{**data["split"], "checkpoint": None, "parts": [
                Part(**{**p, "path": self.root / data["id"] / p["path"]}) for p in data["split"]["parts"]]})
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if not all(p.path.exists() for p in split.parts):
            return None
        self.data = data
        return split

    def clear(self) -> Path:
        """Forget any earlier run. Returns the folder for the parts of a new one."""
        self.path.unlink(missing_ok=True)
        shutil.rmtree(self.root, ignore_errors=True)
        self.data = {"id": uuid.uuid4().hex[:12]}
        return self.folder

    def start(self, split: SplitResult, now: datetime, index: RecordIndex) -> None:
        parts = [{**asdict(p), "path": p.path.name} for p in split.parts]
        self.data = {**self.same, "id": self.id, "now": now.isoformat(), "waiting": index.waiting(),
                     "split": {**asdict(split), "parts": parts, "checkpoint": None}}
        _write_whole(self.path, self.data)

    @property
    def started(self) -> bool:
        return "now" in self.data

    def ready(self, number: int) -> dict[str, Any] | None:
        """What is known of a prepared part, or None when it is not there yet."""
        try:
            return json.loads(_ready(self.folder, number).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def _ready(folder: Path, number: int) -> Path:
    return folder / f"ready-{number:05d}.json"


def _write_whole(path: Path, data: Any) -> None:
    """A stop while writing never leaves half a file under the final name."""
    draft = path.with_name(f"{path.name}.{_own()}")
    draft.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    draft.replace(path)


def _own() -> str:
    """For the names of files, so two processes never write the same one."""
    return uuid.uuid4().hex[:12]


# One part, in its own process ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Job:
    settings: Settings
    spec: str  # as JSON: a spec is not made for pickle
    folder: Path
    index: Path
    path: Path
    file_hash: str
    now: datetime
    business_date: date
    batch_id: str
    number: int
    total: int


@dataclass
class _File:
    """Stands in for an empty Iceberg table: what is appended goes to one Parquet file."""

    path: Path
    written: Callable[[str], None]

    def scan(self, **_: Any) -> _File:
        return self

    def to_arrow(self) -> pa.Table:
        return pa.table({})  # an empty table has no current rows

    @contextmanager
    def transaction(self) -> Iterator[_File]:
        yield self

    def append(self, rows: pa.Table, **_: Any) -> None:
        if rows.num_rows:
            pq.write_table(rows, self.path, compression="zstd")
            self.written(self.path.name)

    overwrite = append


@dataclass
class _PartEngine(LocalIcebergEngine):
    """The local engine over empty tables, writing files. The rows are made by the same code as in any other load."""

    settings: Settings
    job: Job
    files: dict[str, dict[str, str]] = field(default_factory=lambda: {"staging": {}, "datalake": {}})

    def table(self, spec: ObjectSpec, layer: str) -> _File:
        name = f"{layer}-{spec.table_name}-{self.job.number:05d}-{_own()}.parquet"
        return _File(self.job.folder / name, lambda file: self.files[layer].update({spec.table_name: file}))

    def write_staging(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> int:
        if self.job.number == self.job.total:  # staging holds the last part, as in any other load
            super().write_staging(spec, rows)
        return len(rows)

    def close_rows(self, *_: Any) -> int:
        return 0  # nothing is there to close

    def _list_changes(self, *_: Any) -> dict[str, str]:
        return {}  # the save of the whole table writes it (add_files)


def prepare_part(job: Job) -> int:
    """Open a part, test it and write its Parquet files. The result goes to disk, for this run or the next one."""
    from prism.core.json_source import TableLoad

    spec = ObjectSpec.model_validate_json(job.spec)
    engine = _PartEngine(job.settings, job)
    load = TableLoad(job.settings, spec, engine, job.path, job.file_hash, job.now, job.business_date, job.batch_id)
    index = RecordIndex.read_only(job.index)
    try:
        load.part_of = index.part_of
        stopped = load.load_part(Part(job.number, job.folder / f"part-{job.number:05d}.jsonl.gz"), job.total)
    finally:
        index.close()
    _write_whole(_ready(job.folder, job.number), {
        "batch_id": job.batch_id, "stopped": stopped is not None, "repeated": load.repeated,
        "attributes": sorted(load.attributes.found), "files": engine.files,
        "tables": {t.spec.object: r.to_dict() for t in load.tables for _, r in t.results}})
    return job.number


def _result(data: dict[str, Any]) -> RunResult:
    checks = [CheckResult(**{k: v for k, v in c.items() if k != "status"}) for c in data["checks"]]
    return RunResult(**{**data, "checks": checks})


# The whole load -----------------------------------------------------------------------------------------------------

def run(load, split: SplitResult, plan: Plan, index: Path) -> RunResult | None:
    """Prepare the parts that are not ready, then save every table. Returns the result that stopped the run, or None."""
    total = len(split.parts)
    ready = {p.number: done for p in split.parts if (done := plan.ready(p.number)) and not done["stopped"]}
    missing = [Job(load.settings, load.spec.model_dump_json(), plan.folder, index, load.path, load.file_hash, plan.now,
                   load.business_date, load.batch_id, p.number, total) for p in split.parts if p.number not in ready]
    many = min(workers(load.settings), len(missing))
    log(f"First load: {total} parts, {len(ready)} ready from an earlier run, {many} at the same time")
    with closing(_at_the_same_time(many, prepare_part, [(j,) for j in missing])) as numbers:
        for number in numbers:
            done = plan.ready(number)
            if done is None:
                raise RuntimeError(f"part {number} was prepared, but its result is not in {plan.folder}")
            if done["stopped"]:
                return _stopped(load, number, total, done)
            ready[number] = done
            log(f"First load: part {number} is ready ({len(ready)} of {total})")

    saved = {t.spec.object for t in load.tables if saved_by(load.engine, t.spec) == plan.id}
    for number, done in sorted(ready.items()):
        if done["batch_id"] != load.batch_id and not saved:
            done = ready[number] = _relabel(load, plan.folder, number, total, done)
        load.repeated += done["repeated"]
        load.attributes.found.update(done["attributes"])
        for table in load.tables:
            if table.spec.object in done["tables"]:
                table.results.append((number, _result(done["tables"][table.spec.object])))
    _save(load, plan, [done["files"] for _, done in sorted(ready.items())], saved)
    return None


def _stopped(load, number: int, total: int, done: dict[str, Any]) -> RunResult:
    """The result of the part that stopped the run. Its rows, and those of the other parts, reached no table."""
    for table in load.tables:
        if table.spec.object in done["tables"]:
            result = _result(done["tables"][table.spec.object])
            result.rows = {name: 0 if name.startswith("datalake") else n for name, n in result.rows.items()}
            table.results.append((number, result))
            if result.status != SUCCEEDED:
                result.message = f"part {number} of {total}: {result.message}. Nothing was loaded"
                return result
    raise RuntimeError(f"part {number} of {total} stopped without a reason")


def _relabel(load, folder: Path, number: int, total: int, done: dict[str, Any]) -> dict[str, Any]:
    """Rows made by the run that stopped are loaded by this one, so they carry the batch of this one."""
    column, batch_id = load.settings.col("batch_id"), load.part_batch_id(number, total)
    files: dict[str, dict[str, str]] = {}
    for layer, names in done["files"].items():
        files[layer] = {}
        for table, name in names.items():
            rows = pq.read_table(folder / name)
            at = rows.schema.get_field_index(column)
            files[layer][table] = f"{layer}-{table}-{number:05d}-{_own()}.parquet"
            pq.write_table(rows.set_column(at, rows.schema.field(at), pa.array([batch_id] * rows.num_rows, pa.string())),
                           folder / files[layer][table], compression="zstd")
    tables = {name: {**result, "batch_id": batch_id} for name, result in done["tables"].items()}
    changed = {**done, "batch_id": load.batch_id, "files": files, "tables": tables}
    _write_whole(_ready(folder, number), changed)
    return changed


def _at_the_same_time(many: int, work: Callable[..., Any], calls: list[tuple]) -> Iterator[Any]:
    """The results of the calls, each as soon as it is there."""
    if many <= 1:
        yield from (work(*c) for c in calls)
        return
    # A fresh process each: a copy of a running server would also copy its open connections and locks.
    with ProcessPoolExecutor(many, mp_context=multiprocessing.get_context("spawn"), initializer=_end_with_the_run) as pool:
        waiting = [pool.submit(work, *c) for c in calls]
        try:
            for ready in as_completed(waiting):
                yield ready.result()
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise


def _end_with_the_run() -> None:
    """When the run is killed, its processes end too. Else they would go on with work that nobody waits for."""
    run = multiprocessing.parent_process()

    def watch() -> None:
        run.join()
        os._exit(1)

    threading.Thread(target=watch, daemon=True).start()


def join_files(folder: Path, files: list[Path]) -> list[Path]:
    """Write the rows of many small files into as few as possible, holding little in memory. A table with one file for
    each part would make every later load slow, because each file is looked into."""
    folder.mkdir(parents=True)
    groups: list[list[Path]] = []
    size = 0
    for file in files:
        if not groups or size + file.stat().st_size > FILE_BYTES:
            groups.append([])
            size = 0
        groups[-1].append(file)
        size += file.stat().st_size
    out = []
    for n, group in enumerate(groups, start=1):
        out.append(folder / f"{n:05d}.parquet")
        with pq.ParquetWriter(out[-1], pq.read_schema(group[0]), compression="zstd") as writer:
            held: list[pa.Table] = []
            for file in group:
                held.append(pq.read_table(file))
                if sum(t.nbytes for t in held) >= GROUP_BYTES:
                    writer.write_table(pa.concat_tables(held).combine_chunks())
                    held = []
            if held:
                writer.write_table(pa.concat_tables(held).combine_chunks())
    return out


def _save(load, plan: Plan, parts: list[dict[str, dict[str, str]]], saved: set[str]) -> None:
    """One save for each table. The record's own table is last: while it is empty, the load counts as not done."""
    engine = load.engine

    def files(layer: str, spec: ObjectSpec) -> list[Path]:
        return [plan.folder / p[layer][spec.table_name] for p in parts if spec.table_name in p[layer]]

    for old in plan.folder.glob("joined-*"):  # left by a run that stopped here
        shutil.rmtree(old, ignore_errors=True)
    waiting = [t for t in (*load.tables[1:], load.tables[0]) if t.spec.object not in saved]
    joined = {t.spec.object: plan.folder / f"joined-{t.spec.table_name}-{_own()}" for t in waiting}
    calls = [(joined[t.spec.object], small) for t in waiting if (small := files("datalake", t.spec))]
    for _ in _at_the_same_time(min(workers(load.settings), len(calls)), join_files, calls):
        pass
    for table in waiting:  # all of them before the first save
        table_files = sorted(joined[table.spec.object].glob("*.parquet"))
        found = sum(pq.read_metadata(f).num_rows for f in table_files)
        wanted = sum(r.rows.get("datalake_inserted", r.rows["datalake"]) for _, r in table.results)
        if found != wanted:
            plan.path.unlink(missing_ok=True)  # so the next run starts from the file again
            raise RuntimeError(f"the files for {table.spec.table_name} have {found:,} rows, and the parts have "
                               f"{wanted:,}. Nothing more was saved")
    for table in waiting:
        table_files = sorted(joined[table.spec.object].glob("*.parquet"))
        if table_files:
            add_files(engine, table.spec, table_files, plan.id,
                      Load(load.batch_id, plan.now, load.business_date))
    for table in load.tables:
        for file in files("staging", table.spec):
            engine.table(table.spec, "staging").overwrite(
                pq.read_table(file, schema=engine.schema(table.spec, "staging")))
    log(f"First load: saved {len(load.tables)} tables")


def add_files(engine: LocalIcebergEngine, spec: ObjectSpec, files: list[Path], load_id: str, load: Load) -> None:
    """Copy the files into the table's own folder and add them to the table in one save, with the mark of this load."""
    table = engine.table(spec, "datalake")
    names = [f"{table.location()}/data/first-{load_id}-{_own()}.parquet" for _ in files]
    for file, name in zip(files, names):
        with open(file, "rb") as source, table.io.new_output(name).create() as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
    listed = engine._list_changes(spec, table, load, load.at, list)  # an empty table: one row that says everything
    table.add_files(names, snapshot_properties={MARK: load_id, **listed})
