"""The first load of a JSON object, into tables that are still empty (D178).

Every record of a first load is new, so there is nothing to compare with the datalake. Part after part would still
write to every table once per part: 57 parts and 50 tables make thousands of small saves, and they take most of the
time. Here the parts are prepared at the same time, each in its own process:

1. A process opens one part, runs the usual staging tests and writes one Parquet file for each table.
2. When every part is ready, the small files of each table are joined, and the table takes them in one save. The
   record's own table is last.

Until step 2 nothing is in the tables, so wrong data in one part loads nothing. The part files and the finished work
stay in the state folder: after a stop, the next run of the same file prepares only the parts that are missing.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import shutil
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

import pyarrow as pa
import pyarrow.parquet as pq

from prism.connectors.file_json import Part, RecordIndex, SplitResult
from prism.core.checks import CheckResult
from prism.core.config import Settings
from prism.core.pipeline import SUCCEEDED, RunResult
from prism.core.run_log import log
from prism.core.spec import ObjectSpec
from prism.engine.local_iceberg import LocalIcebergEngine

MOST_WORKERS = 4  # each holds one part in memory, up to about 1 GB
PLAN = "plan.json"
FILE_BYTES = 128 * 1024 * 1024  # size of one file in a table, at most
GROUP_BYTES = 64 * 1024 * 1024  # rows held in memory while files are joined


def workers(settings: Settings) -> int:
    """How many parts to prepare at the same time. 0 loads one part after another, also into an empty table."""
    try:
        return max(0, int(settings.json_files["workers"]))
    except (KeyError, TypeError, ValueError):
        return min(MOST_WORKERS, os.cpu_count() or 1)


def fits(settings: Settings, spec: ObjectSpec, engine, saved: list[str] | None = None) -> bool:
    """Only for the local engine, and only while the tables are empty (or hold what this load already saved)."""
    return (workers(settings) > 0 and isinstance(engine, LocalIcebergEngine) and not spec.base.enabled
            and not any(engine.count(t, "datalake") for t in (spec, *spec.child_specs()) if t.object not in (saved or [])))


# What is kept on disk between two runs ------------------------------------------------------------------------------

class Plan:
    """The split parts and what is ready, so a run after a stop carries on."""

    def __init__(self, folder: Path, file_hash: str, digest: str, business_date: date):
        self.folder, self.path = folder, folder / PLAN
        self.same = {"file_hash": file_hash, "digest": digest, "business_date": business_date.isoformat()}
        self.data: dict[str, Any] = {}

    def read(self) -> SplitResult | None:
        """The split of an earlier run over the same file with the same spec, when all its files are still there."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if {k: data[k] for k in self.same} != self.same or not data["now"]:
                return None
            split = SplitResult(**{**data["split"], "checkpoint": None,
                                   "parts": [Part(**{**p, "path": self.folder / p["path"]}) for p in data["split"]["parts"]]})
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if not all(p.path.exists() for p in split.parts):
            return None
        self.data = data
        return split

    def start(self, split: SplitResult, now: datetime) -> None:
        parts = [{**asdict(p), "path": p.path.name} for p in split.parts]
        self.data = {**self.same, "split": {**asdict(split), "parts": parts, "checkpoint": None}, "saved": [],
                     "now": now.isoformat()}
        self._write()

    @property
    def now(self) -> datetime:
        """The load time of every row, also of the parts a later run prepares: a stop may cross midnight."""
        return datetime.fromisoformat(self.data["now"])

    @property
    def saved(self) -> list[str]:
        """The tables that already took their files."""
        return self.data.get("saved", [])

    def table_saved(self, table: str) -> None:
        self.data["saved"] = [*self.saved, table]
        self._write()

    def _write(self) -> None:
        _write_whole(self.path, self.data)


def _write_whole(path: Path, data: Any) -> None:
    """A stop while writing never leaves half a file under the final name."""
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    draft.replace(path)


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


class _Files:
    """Stands in for an empty Iceberg table: what is appended goes to one Parquet file."""

    def __init__(self, path: Path):
        self.path = path

    def scan(self, **_: Any) -> _Files:
        return self

    def to_arrow(self) -> pa.Table:
        return pa.table({})  # an empty table has no current rows

    @contextmanager
    def transaction(self) -> Iterator[_Files]:
        yield self

    def append(self, rows: pa.Table) -> None:
        if rows.num_rows:
            pq.write_table(rows, self.path, compression="zstd")

    overwrite = append


class _PartEngine(LocalIcebergEngine):
    """The local engine over empty tables, writing files. The rows are made by the same code as in any other load."""

    def __init__(self, settings: Settings, folder: Path, job: Job):
        self.settings, self.folder, self.job = settings, folder, job

    def table(self, spec: ObjectSpec, layer: str) -> _Files:
        return _Files(self.folder / f"{layer}-{spec.table_name}-{self.job.number:05d}.parquet")

    def write_staging(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> int:
        if self.job.number == self.job.total:  # staging holds the last part, as in any other load
            super().write_staging(spec, rows)
        return len(rows)

    def close_rows(self, *_: Any) -> int:
        return 0  # nothing is there to close


def _done(folder: Path, number: int) -> Path:
    return folder / f"ready-{number:05d}.json"


def prepare_part(job: Job) -> int:
    """Open a part, test it and write its Parquet files. The result goes to disk, for this run or the next one."""
    from prism.core.json_source import _Load

    spec = ObjectSpec.model_validate_json(job.spec)
    engine = _PartEngine(job.settings, job.folder, job)
    load = _Load(job.settings, spec, engine, job.path, job.file_hash, job.now, job.business_date, job.batch_id)
    index = RecordIndex.read_only(job.index)
    try:
        load.part_of = index.part_of
        stopped = load.load_part(Part(job.number, job.folder / f"part-{job.number:05d}.jsonl.gz"), job.total)
    finally:
        index.close()
    _write_whole(_done(job.folder, job.number), {
        "batch_id": job.batch_id, "stopped": stopped is not None, "repeated": load.repeated, "attributes": sorted(load.attributes.found),
        "tables": {t.spec.object: r.to_dict() for t in load.tables for _, r in t.results}})
    return job.number


def _result(data: dict[str, Any]) -> RunResult:
    checks = [CheckResult(**{k: v for k, v in c.items() if k != "status"}) for c in data["checks"]]
    return RunResult(**{**data, "checks": checks})


# The whole load -----------------------------------------------------------------------------------------------------

def run(load, split: SplitResult, plan: Plan, index: Path) -> RunResult | None:
    """Prepare the parts that are not ready, then save every table. Returns the result that stopped the run, or None."""
    total = len(split.parts)
    jobs = [Job(load.settings, load.spec.model_dump_json(), plan.folder, index, load.path, load.file_hash, plan.now,
                load.business_date, load.batch_id, p.number, total) for p in split.parts]
    missing = [j for j in jobs if not _done(plan.folder, j.number).exists()]
    many = min(workers(load.settings), len(missing)) if missing else 0
    log(f"First load: {total} parts, {total - len(missing)} ready from an earlier run, {many} at the same time")
    for n, number in enumerate(_prepared(missing, many), start=1):
        log(f"First load: part {number} is ready ({total - len(missing) + n} of {total})")

    for part in split.parts:
        done = json.loads(_done(plan.folder, part.number).read_text(encoding="utf-8"))
        if done["batch_id"] != load.batch_id and not plan.saved:
            _relabel(load, plan.folder, part.number, total, done)
        load.repeated += done["repeated"]
        load.attributes.found.update(done["attributes"])
        for table in load.tables:
            if table.spec.object in done["tables"]:
                table.results.append((part.number, _result(done["tables"][table.spec.object])))
        if done["stopped"]:
            result = next(t.results[-1][1] for t in load.tables
                          if t.results and t.results[-1][0] == part.number and t.results[-1][1].status != SUCCEEDED)
            result.message = f"part {part.number} of {total}: {result.message}. Nothing was loaded"
            return result
    _save(load, plan)
    return None


def _relabel(load, folder: Path, number: int, total: int, done: dict[str, Any]) -> None:
    """Rows made by the run that stopped are loaded by this one, so they carry the batch of this one."""
    column, batch_id = load.settings.col("batch_id"), load.part_batch_id(number, total)
    for file in folder.glob(f"datalake-*-{number:05d}.parquet"):
        rows = pq.read_table(file)
        at = rows.schema.get_field_index(column)
        draft = file.with_suffix(".tmp")
        pq.write_table(rows.set_column(at, rows.schema.field(at), pa.array([batch_id] * rows.num_rows, pa.string())),
                       draft, compression="zstd")
        draft.replace(file)
    for result in done["tables"].values():
        result["batch_id"] = batch_id
    _write_whole(_done(folder, number), {**done, "batch_id": load.batch_id})


def _prepared(jobs: list[Job], many: int) -> Iterator[int]:
    yield from _at_the_same_time(many, prepare_part, [(j,) for j in jobs])


def _at_the_same_time(many: int, work: Callable[..., Any], calls: list[tuple]) -> Iterator[Any]:
    """The results of the calls, each as soon as it is there."""
    if many <= 1:
        yield from (work(*c) for c in calls)
        return
    # A fresh process each: a copy of a running server would also copy its open connections and locks.
    with ProcessPoolExecutor(many, mp_context=multiprocessing.get_context("spawn")) as pool:
        waiting = [pool.submit(work, *c) for c in calls]
        try:
            for ready in as_completed(waiting):
                yield ready.result()
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise


def join_files(folder: Path, files: list[Path]) -> list[Path]:
    """Write the rows of many small files into as few as possible, holding little in memory. A table with one file for
    each part would make every later load slow, because each file is looked into."""
    shutil.rmtree(folder, ignore_errors=True)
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


def _save(load, plan: Plan) -> None:
    """One save for each table. The record's own table is last: while it is empty, the load counts as not done."""
    engine = load.engine
    waiting = {t.spec.table_name: sorted(plan.folder.glob(f"datalake-{t.spec.table_name}-?????.parquet"))
               for t in load.tables if t.spec.object not in plan.saved}
    calls = [(plan.folder / f"joined-{name}", files) for name, files in waiting.items() if files]
    for _ in _at_the_same_time(min(workers(load.settings), len(calls)), join_files, calls):
        pass
    for table in (*load.tables[1:], load.tables[0]):
        spec = table.spec
        if spec.object in plan.saved:
            continue
        files = sorted((plan.folder / f"joined-{spec.table_name}").glob("*.parquet"))
        if files:
            add_files(engine, spec, files)
        wanted = sum(r.rows.get("datalake_inserted", r.rows["datalake"]) for _, r in table.results)
        found = engine.count(spec, "datalake")
        if found != wanted:
            raise RuntimeError(f"{spec.table_name} has {found:,} rows after the save, and the parts have {wanted:,}")
        plan.table_saved(spec.object)
        for file in plan.folder.glob(f"staging-{spec.table_name}-?????.parquet"):
            staging = engine.table(spec, "staging")
            staging.overwrite(pq.read_table(file, schema=engine.schema(spec, "staging")))
    log(f"First load: saved {len(load.tables)} tables")


def local_path(location: str) -> Path:
    """The folder behind a table location: a file:// address, or a plain path on Windows."""
    return Path(url2pathname(unquote(urlparse(location).path)) if location.startswith("file:") else location)


def add_files(engine: LocalIcebergEngine, spec: ObjectSpec, files: list[Path]) -> None:
    """Copy the files into the table's own folder and add them to the table in one save."""
    table = engine.table(spec, "datalake")
    data = f"{table.location()}/data"
    folder = local_path(data)
    folder.mkdir(parents=True, exist_ok=True)
    names = [f"first-{plan_id(file)}-{file.name}" for file in files]
    for file, name in zip(files, names):
        shutil.copyfile(file, folder / name)
    table.add_files([f"{data}/{name}" for name in names])


def plan_id(file: Path) -> str:
    """Different for each load, so a file of an earlier load of a dropped table is never replaced."""
    return f"{file.stat().st_mtime_ns:x}"
