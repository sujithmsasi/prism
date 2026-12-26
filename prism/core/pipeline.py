"""Run one landed file through staging, datalake and base, with tests and reconciliation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from prism.connectors.file_csv import FileRead, file_sha256, read_file
from prism.core import waiting
from prism.core.checks import (CheckResult, Reconciliation, base_checks, business_checks, current_key_unique,
                               rule_checks, staging_checks)
from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.run_log import lines_since, log, mark, save, saved
from prism.core.spec import ObjectSpec
from prism.core.staging import key_hash, type_rows
from prism.engine.base import MergeResult

# Run statuses
SUCCEEDED = "succeeded"
SKIPPED = "skipped_already_loaded"
SCHEMA_CHANGE = "stopped_schema_change"
TESTS_FAILED = "stopped_tests_failed"
EMPTY = "stopped_empty_file"
FAILED = "failed"
WAITING = "waiting_in_staging"  # loaded to staging only: the next load takes the rows to the datalake (D212)


@dataclass
class RunResult:
    batch_id: str
    file: str
    status: str
    message: str = ""
    rows: dict[str, int] = field(default_factory=dict)
    checks: list[CheckResult] = field(default_factory=list)
    schema_change: dict[str, Any] | None = None
    started: str = ""
    finished: str = ""
    spec_version: int | None = None
    reprocessed_from: str | None = None  # batch that loaded the same file before a reprocess (D44)
    etl_business_date: str | None = None  # the business date this run loaded (run control, D58)
    engine: str = ""  # the engine that loaded it: local_iceberg or spark_iceberg (D64)
    run_type: str = ""  # manual, reprocess or backfill (run control, D64)
    layout_version: int | None = None  # the earlier published spec version whose columns the file has (D106)
    blank_columns: list[str] = field(default_factory=list)  # spec columns the file lacked, loaded blank (D106)
    staged: str | None = None  # when the rows came to staging, for a batch that waited there (D212)

    @property
    def ok(self) -> bool:
        return self.status in (SUCCEEDED, SKIPPED, WAITING)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["checks"] = [{**asdict(c), "status": c.status} for c in self.checks]
        return d

    @classmethod
    def of(cls, record: dict[str, Any]) -> "RunResult":
        """The result behind a record of the ledger."""
        known = {f.name for f in fields(cls)}
        checks = [CheckResult(**{k: v for k, v in c.items() if k != "status"}) for c in record.get("checks") or []]
        return cls(**{**{k: v for k, v in record.items() if k in known}, "checks": checks})


@dataclass
class _Run:
    """One batch on its way, with the places that keep its record."""

    settings: Settings
    spec: ObjectSpec
    engine: Any
    result: RunResult
    ledger: Ledger
    control: Any
    log_start: int
    kept_by_caller: bool = False  # the caller keeps the records of the run (D178)
    recorded: bool = False  # the batch waited in staging, so its run has a record already (D212)

    def finish(self, status: str, message: str) -> RunResult:
        result, warehouse = self.result, self.settings.warehouse
        result.status, result.message = status, message
        result.finished = datetime.now(timezone.utc).isoformat()
        if self.kept_by_caller:
            return result
        level = "info" if result.ok else "error" if status == FAILED else "warn"
        log(f"{result.file}: {status.replace('_', ' ')}: {message}", level)
        before = saved(warehouse, result.batch_id) or [] if self.recorded else []
        save(warehouse, result.batch_id, [*before, *lines_since(self.log_start)])
        if self.control is not None:
            try:
                record_run_control(self.control, self.spec, result, self.engine)
            except Exception as exc:  # noqa: BLE001 - the run itself stands; say the record failed
                result.message += f" (run control not recorded: {exc})"
        record = {"object": self.spec.object, "table": self.spec.table_name, **result.to_dict()}
        self.ledger.update_run(record) if self.recorded else self.ledger.record_run(record)
        return result

    def stopped(self, exc: Exception) -> RunResult:
        """An engine error becomes a failed run with its message, not a crash of the caller."""
        kind = "not supported yet" if isinstance(exc, NotImplementedError) else "failed"
        log(f"{type(exc).__name__}: {exc}", "error")
        return self.finish(FAILED, f"load {kind}: {exc}")


def skip_message(spec: ObjectSpec, previous: dict[str, Any]) -> str:
    """Say why the file was skipped, and whether the spec changed since it was loaded (D44)."""
    msg = f"same file content already loaded in batch {previous['batch_id']}"
    loaded_v = previous.get("spec_version")
    if loaded_v is not None and loaded_v != spec.spec_version:
        return (f"{msg} with spec version {loaded_v}; the live spec is version {spec.spec_version}. "
                "Reprocess to run it again with the new spec")
    return f"{msg}. Reprocess to run it again"


def make_batch_id(spec: ObjectSpec, file_hash: str, now: datetime) -> str:
    return f"{spec.table_name}_{now.strftime('%Y%m%dT%H%M%S%fZ')}_{file_hash[:8]}"


def blank_problem(spec: ObjectSpec, missing: list[str]) -> str | None:
    """Why the columns a file lacks cannot load blank: a required or key column (D106). None when they can."""
    by_source = {c.source: c for c in spec.columns}
    cols = [by_source[m] for m in missing if m in by_source]
    key = [c.name for c in cols if c.name in spec.key]
    required = [c.name for c in cols if c.required and c.name not in spec.key]
    parts = []
    if key:
        parts.append(f"key column{'s' if len(key) > 1 else ''} {', '.join(key)}")
    if required:
        parts.append(f"required column{'s' if len(required) > 1 else ''} {', '.join(required)}")
    if not parts:
        return None
    return (f"the file lacks the {' and the '.join(parts)}, which cannot be blank; ask the source for the "
            "column, or change the spec so it no longer expects it")


def earlier_layout(settings: Settings, spec: ObjectSpec, header: list[str]) -> int | None:
    """The newest earlier published version of the spec whose source columns are exactly the file's (D106)."""
    try:
        from prism.core.catalog import earlier_layouts

        layouts = earlier_layouts(settings, spec)
    except Exception:  # noqa: BLE001 - an object outside the catalog (tests, ad hoc specs) has no history
        return None
    columns = set(header)
    return next((v for v, sources in sorted(layouts, reverse=True) if sources == columns), None)


def run_file(settings: Settings, spec: ObjectSpec, path: str | Path, engine, *, force: bool = False,
             now: datetime | None = None, business_date: date | None = None,
             part: tuple[int, int] | None = None, keys_seen: set[str] | None = None,
             accept_missing: bool = False, given: FileRead | None = None,
             batch_id: str | None = None, staging_only: bool = False) -> RunResult:
    """Load one landed file. business_date is the run's etl_business_date (default: today in UTC); it is
    written on every row and can drive record_effective_date (datalake.effective_date business_date).

    part (n, total) marks one part of a chunked extract (D69): checks that read the whole base table run only on
    the last part. keys_seen, when given, collects the key hash of every row loaded.

    A file whose columns are those of an earlier published version loads with the later columns blank, when
    none of them is required or in the key (D106). accept_missing loads any file that only lacks such columns:
    the person chose Load with blanks on its schema change flag.

    given and batch_id load rows the caller has already read, as one step of a bigger run: a JSON file loads part by
    part into several tables (D178). The caller then keeps the records of the run, so nothing is written to the
    ledger, the run control or the saved logs here.

    staging_only stops after the staging tests, and the rows wait there (D212). Any other load first takes the rows that
    wait, in the order in which they came."""
    if staging_only:
        waiting.check(spec, force=force)
    last_part = part is None or part[0] >= part[1]
    path = Path(path)
    now = now or datetime.now(timezone.utc)
    business_date = business_date or now.date()
    ledger = Ledger(settings.warehouse)
    file_hash = given.file_hash if given else file_sha256(path)
    batch_id = batch_id or make_batch_id(spec, file_hash, now)
    result = RunResult(batch_id=batch_id, file=path.name, status=FAILED, started=now.isoformat(),
                       spec_version=spec.spec_version, etl_business_date=business_date.isoformat(),
                       engine=getattr(engine, "name", ""))
    # Each engine keeps its own tables, so it keeps its own record of loaded files too (D64).
    ledger_table = getattr(engine, "ledger_scope", "") + spec.table_name
    control = None if given else _run_control(settings)
    run = _Run(settings, spec, engine, result, ledger, control, mark(), kept_by_caller=given is not None)
    finish = run.finish
    if not given:
        log(f"{path.name}: run on the {result.engine or 'local'} engine, business date {business_date}, "
            f"batch {batch_id}")

    # Landing checks: arrived, not loaded before (unless reprocessing), not empty
    previous = None if given else ledger.loaded_before(ledger_table, file_hash)
    if previous and not force:
        if copied := engine.match_base(spec, now, engine.datalake_save(spec)) if spec.base.enabled else 0:
            result.rows["base_caught_up"] = copied
        return finish(SKIPPED, f"{skip_message(spec, previous)}{caught_up(result)}")
    waits = [] if given else waiting.batches(settings, spec, result.engine)
    here = next((b for b in waits if b["file_hash"] == file_hash), None)
    if staging_only and here:
        return finish(SKIPPED, f"This file waits in staging already, in batch {here['batch_id']}. Load the waiting rows to take it "
                               "to the datalake")
    if waits and not staging_only:
        done = load_waiting(settings, spec, engine, upto=here["batch_id"] if here else None)
        if here and done[-1].batch_id == here["batch_id"]:
            return done[-1]
        if any(b["batch_id"] == done[-1].batch_id for b in waiting.batches(settings, spec, result.engine)):
            return finish(FAILED, "Older rows still wait in staging, and they must load before this file. One of them did not "
                                  f"load: {done[-1].message}")
    if previous:
        result.reprocessed_from = previous["batch_id"]
    if control is not None:
        try:
            result.run_type, _ = control.run_type(control.object_id(spec), business_date, reprocess=bool(previous))
        except Exception:  # noqa: BLE001 - run control is a record, never a reason to stop a load
            result.run_type = "reprocess" if previous else "manual"

    read = given or read_file(settings, spec, path, batch_id, now, business_date)
    result.rows["file"] = len(read.rows)
    if not given:
        log(f"Landing: read {len(read.rows)} rows from {path.name}")
    if not read.header or not read.rows:
        return finish(EMPTY, "file has no header or no data rows")

    # Schema-change check, before anything reaches the lake
    change = read.schema_change
    blanks_ok = bool(change.missing) and not change.added and blank_problem(spec, change.missing) is None
    layout = earlier_layout(settings, spec, read.header) if blanks_ok else None
    if blanks_ok and (layout is not None or accept_missing):
        # Not drift: a layout the spec had before, or a file the person accepted with blanks (D106)
        by_source = {c.source: c.name for c in spec.columns}
        result.layout_version = layout
        result.blank_columns = [by_source[m] for m in change.missing]
        why = f"the file has the columns of spec version {layout}" if layout is not None else \
            "Load with blanks was chosen for this file"
        log(f"Landing: {why}; {', '.join(result.blank_columns)} load blank")
    elif change.breaking:
        result.schema_change = asdict(change)
        ledger.record_schema_event({
            "object": spec.object, "file": path.name, "batch_id": batch_id, "time": now.isoformat(),
            "added": change.added, "missing": change.missing, "decision": "pending",
            "policy": spec.schema_change, "engine": result.engine,
        })
        if spec.schema_change == "stop_and_flag" or change.missing:
            return finish(SCHEMA_CHANGE, f"schema change: {change.summary()}; load stopped before staging")

    try:
        # Staging: type with the spec, run generated tests
        typed = type_rows(spec, read.rows)
        log(f"Staging: typed {len(typed.rows)} rows with spec version {spec.spec_version}; writing staging.{spec.table_name}")
        result.rows["staging"] = engine.write_staging(spec, typed.rows)
        result.checks += staging_checks(spec, typed.rows, typed.issues, record_hash_col=settings.col("record_hash"),
                                        op_type_col=settings.col("op_type"))
        result.checks += rule_checks(spec, typed.rows)
        _log_checks("Staging tests", result.checks)
        if any(not c.passed and c.blocking for c in result.checks):
            discard = getattr(engine, "discard_staging_batch", None)
            if discard:  # an engine with persistent staging must never load this batch later (D64)
                discard(spec, batch_id)
            return finish(TESTS_FAILED, "staging tests failed; nothing written to datalake or base")

        if staging_only:
            control.add_waiting(control.object_id(spec), engine.name, batch_id=batch_id, file=path.name, file_hash=file_hash,
                                rows=len(typed.rows), etl_business_date=business_date.isoformat(), staged_at=now.isoformat(),
                                snapshot_id=engine.staging_snapshot)
            return finish(WAITING, f"{waiting.note(len(typed.rows))}. The next load takes {'it' if len(typed.rows) == 1 else 'them'} "
                                   "to the datalake.")

        # keys_seen: a part of a chunked full extract, where the caller closes missing keys at the end
        stopped = _to_datalake(run, typed.rows, now, last_part=last_part, keys_seen=keys_seen)
        if stopped:
            return stopped
        return finish(SUCCEEDED, f"loaded and reconciled{caught_up(result)}") if given else _loaded(run, file_hash)
    except Exception as exc:  # noqa: BLE001 - recorded in the ledger and shown in the UI
        return run.stopped(exc)


def _to_datalake(run: _Run, rows: list[dict[str, Any]], now: datetime, *, last_part: bool = True,
                 keys_seen: set[str] | None = None) -> RunResult | None:
    """The second half of a load: the rows of a tested batch to the datalake and base, with their checks. Returns the result when
    the run stops here."""
    settings, spec, engine, result = run.settings, run.spec, run.engine, run.result
    batch_id = result.batch_id
    # Datalake: SCD2 by standard (new versions for new and changed rows), or append-only
    log(f"Datalake: {spec.datalake.history} into datalake.{spec.table_name}")
    # A base table that was off gets the rows it missed first (D215). One whole file has every row itself
    full = spec.load_mode == "full_file" and keys_seen is None
    before = engine.datalake_save(spec) if spec.base.enabled else None
    copied = engine.match_base(spec, now, before) if before is not None and not full else 0
    lake = engine.merge_datalake(spec, rows, now)
    log(f"Datalake: {lake.inserted} new, {lake.updated} changed, {lake.skipped} unchanged, {lake.deleted} closed")
    scd2 = spec.datalake.history == "scd2"
    result.rows["datalake"] = lake.inserted + lake.updated + lake.skipped  # rows of this batch the datalake took
    if scd2:
        result.rows.update(datalake_inserted=lake.inserted, datalake_updated=lake.updated,
                           datalake_skipped=lake.skipped)
        if lake.deleted:
            result.rows["datalake_deleted"] = lake.deleted

    # CDC key_unique after the changes apply (D109): one current row per key, else stop before base
    if scd2 and spec.source.connector == "cdc" and "key_unique" in spec.tests.generated:
        found = [current_key_unique(_duplicate_current_keys(engine, spec), "datalake",
                                    settings.scd2("is_current"), getattr(engine, "duplicate_key_limit", None))]
        result.checks += found
        _log_checks("Datalake tests", found)
        if not found[0].passed:
            return run.finish(FAILED, "datalake tests failed (key_unique); base not loaded")

    # Datalake controls (engines that have them, D64): a fail control stops the run before base
    controls = getattr(engine, "layer_controls", None)
    if controls:
        found = controls(spec, "datalake", batch_id)
        result.checks += found
        _log_checks("Datalake controls", found)
        failed = [c.name for c in found if not c.passed and c.blocking]
        if failed:
            return run.finish(FAILED, f"datalake controls failed ({', '.join(failed)}); base not loaded")

    if keys_seen is not None:  # a part of a chunked full extract: the caller closes missing keys at the end
        keys_seen.update(key_hash(spec, r) for r in rows)

    # Base: an optional 1:1 MERGE of the batch (D71); base and master tables are otherwise models (D50)
    with_base = spec.base.enabled
    if with_base:
        log(f"Base: {spec.base.history} MERGE into base.{spec.table_name}")
        merge = engine.merge_base(spec, rows, now)
        result.rows.update(base_inserted=merge.inserted, base_updated=merge.updated, base_skipped=merge.skipped)
        log(f"Base: {merge.inserted} inserted, {merge.updated} updated, {merge.skipped} skipped")
        copied += engine.match_base(spec, now, None if lake.others else before, closes=full)
        if copied:
            result.rows["base_caught_up"] = copied
        if controls:
            found = controls(spec, "base", batch_id)
            result.checks += found
            _log_checks("Base controls", found)
    else:
        merge = MergeResult(0, 0, 0)
        log("Base: no 1:1 base table for this object; the load ends at the datalake")

    recon = Reconciliation(
        file_rows=result.rows["file"], staging_rows=result.rows["staging"],
        datalake_rows=lake.inserted + lake.updated + lake.skipped,
        base_inserted=merge.inserted, base_updated=merge.updated, base_skipped=merge.skipped,
        datalake_split=(lake.inserted, lake.updated, lake.skipped) if scd2 else None, base=with_base,
    )
    result.checks += recon.checks()
    _log_checks("Reconciliation", recon.checks())

    batches = {r.get("batch_number") for r in rows}
    if with_base and last_part:  # whole-table checks read base once, after the last part of a chunked load
        base_rows = engine.read_table(spec, "base")
        base_rows = [r for r in base_rows if engine.is_current(r)]  # SCD2: current versions only
        result.rows["base_total"] = len(base_rows)
        result.checks += base_checks(spec, base_rows)
        result.checks += business_checks(spec, [r for r in base_rows if r.get("batch_number") in batches])
    elif not with_base:
        result.checks += business_checks(spec, rows)

    if any(not c.passed and c.blocking for c in result.checks):
        return run.finish(FAILED, "loaded, but base tests or reconciliation failed")
    return None


def _loaded(run: _Run, file_hash: str) -> RunResult:
    """The datalake has the file: remember that, and say how it loaded."""
    spec, result = run.spec, run.result
    # Each engine keeps its own tables, so it keeps its own record of loaded files too (D64).
    run.ledger.mark_loaded(getattr(run.engine, "ledger_scope", "") + spec.table_name, file_hash, {
        "batch_id": result.batch_id, "file": result.file, "time": result.staged or result.started, "spec_version": result.spec_version})
    blanks = _resolve_blank_load(run.ledger, spec, result)
    if result.reprocessed_from:
        return run.finish(SUCCEEDED, f"reprocessed with spec version {spec.spec_version} and reconciled "
                                     f"(first loaded in batch {result.reprocessed_from}){blanks}{caught_up(result)}")
    return run.finish(SUCCEEDED, f"loaded and reconciled{blanks}{caught_up(result)}")


def caught_up(result: RunResult) -> str:
    n = result.rows.get("base_caught_up")
    return f". The 1:1 base table also got {n:,} {'row' if n == 1 else 'rows'} that the datalake had already" if n else ""


def load_waiting(settings: Settings, spec: ObjectSpec, engine, upto: str | None = None) -> list[RunResult]:
    """Take the batches that wait in staging to the datalake, oldest first, each as if it had loaded when it came (D212). When an
    error stops one, it waits on, and so do the ones after it, because the order must stay. `upto`: the last batch to take."""
    out: list[RunResult] = []
    while found := waiting.batches(settings, spec, engine.name):
        if out and out[-1].batch_id in (upto, found[0]["batch_id"]):
            break
        out.append(_load_batch(settings, spec, engine, found[0]))
    return out


def _load_batch(settings: Settings, spec: ObjectSpec, engine, batch: dict[str, Any]) -> RunResult:
    """A batch leaves the list when it is loaded, or when a check stops it as it would stop any load. After an error, such as a
    full disk, it stays, and the next try does all steps again: they add nothing twice."""
    from prism.core import jdbc_source

    if spec.load_mode == "full_file":  # the spec changed since: this file has only some keys, so no other key may close
        spec = spec.model_copy(update={"load_mode": "incremental_file"})
    ledger, control, batch_id = Ledger(settings.warehouse), _run_control(settings), batch["batch_id"]
    result = _staged_run(spec, batch, ledger)
    run = _Run(settings, spec, engine, result, ledger, control, mark(), recorded=True)
    try:
        log(f"Staging: load the {batch['rows']:,} waiting rows of {batch['file']}, batch {batch_id}")
        control.try_waiting(batch_id)
        rows = engine.staged_rows(spec, batch)
        if len(rows) != batch["rows"]:
            stopped = run.finish(FAILED, f"The staging table has {len(rows):,} of the {batch['rows']:,} rows of this batch, so nothing "
                                         "was loaded. Run the object again")
        else:
            stopped = _to_datalake(run, rows, datetime.fromisoformat(batch["staged_at"]))
        if stopped:
            control.forget_waiting_watermarks(batch_id)
        else:
            jdbc_source.keep_watermark(settings, spec, batch)
        done = stopped or _loaded(run, batch["file_hash"])
        control.not_waiting(batch_id)
        return done
    except Exception as exc:  # noqa: BLE001 - recorded in the ledger and shown in the UI
        return run.stopped(exc)


def _staged_run(spec: ObjectSpec, batch: dict[str, Any], ledger: Ledger) -> RunResult:
    """The run that brought a waiting batch to staging, without what an earlier try to load it left."""
    record = next((r for r in ledger.runs() if r.get("batch_id") == batch["batch_id"]), None) or {
        "batch_id": batch["batch_id"], "file": batch["file"], "status": WAITING, "started": batch["staged_at"],
        "finished": batch["staged_at"], "spec_version": spec.spec_version, "etl_business_date": batch["etl_business_date"],
        "engine": batch["engine"], "run_type": "manual", "rows": {"file": batch["rows"], "staging": batch["rows"]}}
    result = RunResult.of(record)
    result.staged = result.staged or record["finished"]
    result.rows = {k: n for k, n in result.rows.items() if k in ("file", "staging")}
    result.checks = [c for c in result.checks if c.layer == "staging"]
    return result


def _resolve_blank_load(ledger: Ledger, spec: ObjectSpec, result: RunResult) -> str:
    """After a load with blank columns: close the file's pending flags and say what loaded blank (D106)."""
    if not result.blank_columns:
        return ""
    for e in ledger.schema_events():
        if e.get("object") == spec.object and e.get("file") == result.file and e.get("decision") == "pending" \
                and not e.get("added"):
            ledger.update_schema_event(e["batch_id"], decision="loaded_with_blanks",
                                       resolved_in_batch=result.batch_id)
    cols = ", ".join(result.blank_columns)
    if result.layout_version is not None:
        return f"; the file is in the layout of spec version {result.layout_version}, so {cols} loaded blank"
    return f"; loaded with {cols} blank (Load with blanks)"


def _duplicate_current_keys(engine, spec: ObjectSpec) -> list[str]:
    """key_hash values with more than one current datalake row; engines without the query read the table."""
    query = getattr(engine, "duplicate_current_keys", None)
    if query is not None:
        return query(spec, "datalake")
    counts: dict[str, int] = {}
    for r in engine.read_table(spec, "datalake"):
        if engine.is_current(r):
            counts[r["key_hash"]] = counts.get(r["key_hash"], 0) + 1
    return [k for k, n in counts.items() if n > 1]


def _log_checks(title: str, checks: list[CheckResult]) -> None:
    if not checks:
        return
    failed = [c for c in checks if not c.passed]
    log(f"{title}: {len(checks) - len(failed)} of {len(checks)} passed",
        "error" if any(c.blocking for c in failed) else "warn" if failed else "info")
    for c in failed:
        log(f"  {c.status} {c.layer}.{c.name}: {c.detail}", "error" if c.blocking else "warn")


def _run_control(settings: Settings):
    try:
        from prism.core.run_control import RunControl

        return RunControl(settings.warehouse)
    except Exception:  # noqa: BLE001 - a read-only or locked folder must not stop the local demo
        return None


def record_run_control(control, spec: ObjectSpec, result: RunResult, engine) -> None:
    """Write the run_control row, the table_audit counts and the control_result rows for one run (D64)."""
    from prism.core.run_control import RUNNER_VERSION, audits_from_result, controls_from_result, object_key

    object_id = control.object_id(spec)
    _, attempt = control.run_type(object_id, date.fromisoformat(result.etl_business_date), reprocess=False,
                                  run_id=result.batch_id)
    audit = getattr(engine, "audit", None)
    extras = audit(spec) if audit and result.status not in (SKIPPED, EMPTY, SCHEMA_CHANGE) else {}
    control.record_run({
        "run_id": result.batch_id, "object_id": object_id, "object_key": object_key(spec),
        "etl_business_date": result.etl_business_date, "run_type": result.run_type or "manual",
        "attempt": attempt, "status": result.status, "engine": result.engine, "spec_version": result.spec_version,
        "runner_version": RUNNER_VERSION, "started_at": result.started, "finished_at": result.finished,
        "batch_ids": [result.batch_id] if "staging" in result.rows else [], "source_file": result.file,
        "message": result.message,
    }, audits_from_result(result, object_id, extras), controls_from_result(result, object_id))
