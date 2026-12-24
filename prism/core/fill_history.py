"""Fill the past of a table that keeps history (D217): the versions from before its first run, out of the datalake.

The datalake keeps every version of an object, with its start and its end. So PRISM can read each object as it was at the end of a
past day, build the model from that, and write the versions as a run on that day does. A model behind this one is worked out from
its own inputs in the same way.

The versions go into a table beside the real one. It takes the place of the real table in one save at the end, so a fill that
stops or fails changes nothing. One fill can take hours: it runs in the background, and other runs go on between two builds.
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

import pyarrow.compute as pc

from prism.core import catalog, day_check_models, live_model, model_history, model_steps, modelling, run_log, standard_columns
from prism.core.config import Settings
from prism.core.model_spec import BUILTIN_PARAMS, ModelSpec
from prism.core.modelling import ModelError

Every = Literal["day", "month"]
SIDE = "__fill"  # the table that a fill writes, beside the real one
_CLOCK = re.compile(r"\b(current_date|current_timestamp|current_time|localtimestamp|localtime|today\s*\(\s*\)|now\s*\(\s*\)|"
                    r"get_current_timestamp\s*\(|transaction_timestamp\s*\()", re.IGNORECASE)
_running: dict[tuple[str, str, str], dict[str, Any]] = {}  # by warehouse, domain and model
_guard = threading.Lock()


class _Stopped(Exception):
    """A person stopped the fill."""


# What a fill needs ----------------------------------------------------------------------------------------------------

@dataclass
class _Behind:
    """What stands behind a model, also through other models."""

    objects: set[str] = field(default_factory=set)
    of_run: bool = False  # a value of the run goes into the rows, such as the business date
    models: dict[str, str] = field(default_factory=dict)  # each model, and the print of its rows
    keep: list[str] = field(default_factory=list)  # models whose table keeps keys that their inputs do not give any more


def _behind(settings: Settings, spec: ModelSpec, found: _Behind | None = None, on_way: tuple[str, ...] = ()) -> _Behind:
    """Raises ModelError when a past day cannot be built."""
    found, name = found or _Behind(), spec.model
    if name in on_way or len(on_way) > modelling.MAX_DEPTH:
        raise ModelError(f"The models read each other in a circle, or too many stand behind each other: {' > '.join((*on_way, name))}")
    texts = [*day_check_models._texts(spec.build.model_dump(exclude_none=True)), *(i.filter or "" for i in spec.inputs)]  # noqa: SLF001
    if clock := next((m for t in texts if (m := _CLOCK.search(t))), None):
        raise ModelError(f"{name} uses the clock ({clock[0]}), so each past day would get the date of today. Use :business_date there")
    if on_way and spec.load is not None and spec.load.pattern == "append":
        raise ModelError(f"{name} adds rows on each run, so PRISM cannot work out its rows of a past day")
    if on_way and day_check_models._keeps_other_rows(day_check_models._Facts(settings, published=True), spec):  # noqa: SLF001
        raise ModelError(f"The table of {name} keeps rows of earlier runs, so PRISM cannot work out its rows of a past day")
    if on_way and spec.load is not None and spec.load.pattern == "merge" and not spec.load.delete_missing and name not in found.keep:
        found.keep.append(name)
    found.of_run |= bool(live_model._params_used(spec) & BUILTIN_PARAMS.keys())  # noqa: SLF001
    found.models[name] = modelling.rows_print(settings, spec)
    for_links = {spec.versions_for(k) for k in spec.links if k.as_of}
    for i in spec.inputs:
        if i.kind == "object" and i.read != "live":
            found.objects.add(i.ref)
        elif i.kind == "model" and i.read == "history" and i.alias in for_links and not any(re.search(rf"\b{i.alias}\b", t) for t in texts):
            continue  # the link itself looks for the version of the time
        elif i.kind == "model" and i.read in ("current", "changes"):
            behind, status = modelling.load_model(settings, spec.domain, i.ref)
            if status == "draft":
                raise ModelError(f"Publish or discard the draft of {i.ref} first. The past is built with it too")
            _behind(settings, behind, found, (*on_way, name))
        else:
            raise ModelError(f"{name} reads {'every version' if i.read == 'history' else 'the waiting rows'} of {i.ref}. PRISM cannot fill "
                             "the past of such a model")
    return found


def _days_of(settings: Settings, engine: str, table_name: str) -> set[date]:
    """The days on which a datalake table got or lost a version. Only two columns are read, without a Spark session."""
    from prism.engine.spark_iceberg import static_table

    def read(tbl: Any) -> set[date] | None:
        if tbl is None or tbl.current_snapshot() is None:
            return None
        old = {new: name for name, new in standard_columns.earlier_names(settings, tbl.schema().column_names).items()}
        start, end = (old.get(n, n) for n in model_history.names(settings)[:2])
        if start not in tbl.schema().column_names or end not in tbl.schema().column_names:
            raise ModelError(f"The datalake keeps no history of {table_name}, so its rows of a past day are gone")
        days: set[date] = set()
        for part in tbl.scan(selected_fields=(start, end)).to_arrow_batch_reader():
            for c in (start, end):
                days |= set(pc.unique(pc.strftime(pc.drop_null(part.column(c)), "%Y-%m-%d")).to_pylist())
        return {date.fromisoformat(d) for d in days} - {settings.scd2_open_end.date()}

    if engine == "spark":
        days = read(static_table(settings, "datalake", table_name))
    else:
        with catalog.engine_session(settings, engine) as eng:
            days = read(eng.stored("datalake", table_name))
    if not days:
        where = "on Spark" if engine == "spark" else "on the local engine"
        raise ModelError(f"The datalake has no rows of {table_name} {where}. Load it there first")
    return days


def _ends(first: date, today: date, every: Every) -> list[date]:
    """The last day of each step, up to yesterday. The run of now gives the rows of today."""
    days = [first + timedelta(n) for n in range((today - first).days)]
    return days if every == "day" else [d for d in days if (d + timedelta(1)).month != d.month]


def _steps(first: date, today: date, every: Every, changed: Iterable[date], of_run: bool) -> list[date]:
    """The days to build. A day on which no object changed gives the same rows as the day before, so it is left out, unless
    the model uses a value of the run."""
    out, last, changed = [], date.min, sorted(changed)
    for end in _ends(first, today, every):
        if of_run or any(last < d <= end for d in changed):
            out.append(end)
        last = end
    return out


def _refused(settings: Settings, spec: ModelSpec, status: str, engine: str) -> None:
    table = f"{spec.layer}.{spec.model}"
    if not spec.keeps_history:
        raise ModelError(f"{table} keeps no history. Turn on Keep history first")
    if status == "draft":
        raise ModelError("Publish the draft first. The past is built with the published model")
    if old := (_count(settings, engine, spec) or (0, 0))[1]:
        raise ModelError(f"{table} has {old} old {'version' if old == 1 else 'versions'} already. The past can be filled only in a table "
                         "without old versions")


def _count(settings: Settings, engine: str, spec: ModelSpec) -> tuple[int, int | None] | None:
    """The latest rows and the old versions of the table on this engine, without a Spark session."""
    from prism.engine.spark_iceberg import static_table

    if engine == "spark":
        tbl = static_table(settings, spec.layer, spec.model)
        return model_history.count(settings, tbl) if tbl is not None and tbl.current_snapshot() is not None else None
    with catalog.engine_session(settings, engine) as eng:
        return eng.count_versions(spec.layer, spec.model)


def plan(settings: Settings, domain: str, model: str, engine: str | None = None, first: date | None = None,
         every: Every = "day") -> dict[str, Any]:
    """What a fill will do, before it starts. `why`: the reason when it cannot. `builds` has the run of now too. `seconds`: a guess
    from the last run, None when there is none on this engine."""
    engine = catalog.resolve_engine(settings, engine)
    spec, status = modelling.load_model(settings, domain, model)
    out: dict[str, Any] = {"why": None, "earliest": None, "first": None, "every": every, "builds": 0, "seconds": None, "engine": engine,
                           "notes": []}
    try:
        _refused(settings, spec, status, engine)
        behind, days, earliest = _known(settings, spec, engine)
        first = first or earliest
        out |= {"earliest": earliest.isoformat(), "first": first.isoformat()}
        out["builds"] = len(_chosen(days, earliest, behind.of_run, first, every)) + 1
        out["notes"] = [f"The table of {n} keeps keys that its inputs do not give any more. The past is built without them." for n in behind.keep]
    except (ModelError, catalog.NotFound, catalog.EngineUnavailable) as exc:
        return {**out, "why": str(exc)}
    out["seconds"] = _guess(settings, domain, model, engine, out["builds"])
    return out


def _known(settings: Settings, spec: ModelSpec, engine: str) -> tuple[_Behind, set[date], date]:
    """What stands behind the model, the days with a change, and the first day on which each object has rows."""
    behind = _behind(settings, spec)
    if not behind.objects:
        raise ModelError(f"No object stands behind {spec.model}, so the datalake has no past of it")
    by_object = [_days_of(settings, engine, catalog.load_table_spec(settings, spec.domain, o).table_name) for o in sorted(behind.objects)]
    return behind, set().union(*by_object), max(min(d) for d in by_object)


def _chosen(days: set[date], earliest: date, of_run: bool, first: date, every: Every) -> list[date]:
    if first < earliest:
        raise ModelError(f"The datalake has all inputs of this model only since {earliest.isoformat()}. Choose that day or a later one")
    steps = _steps(first, datetime.now(UTC).date(), every, days, of_run)
    if not steps:
        raise ModelError("There is no past to fill: no step ends before today" if every == "month" else
                         "There is no past to fill: the datalake has only the rows of today")
    return steps


def _guess(settings: Settings, domain: str, model: str, engine: str, builds: int) -> int | None:
    for r in modelling._runs(settings, domain, model):
        if r.get("status") == "passed" and r.get("engine") == engine and not r.get("filled"):
            took = datetime.fromisoformat(r["finished"]) - datetime.fromisoformat(r["started"])
            return max(1, round(took.total_seconds() * builds))
    return None


# The fill -------------------------------------------------------------------------------------------------------------

def progress(settings: Settings, domain: str, model: str) -> dict[str, Any] | None:
    """The fill that runs now: the builds that are done, all builds, and the day it builds."""
    found = _running.get((str(settings.warehouse), domain, model))
    return {k: found[k] for k in ("done", "builds", "day", "stopping")} if found else None


def stop(settings: Settings, domain: str, model: str) -> dict[str, Any] | None:
    """Stop the fill after the build that runs now. The table stays as it is."""
    if found := _running.get((str(settings.warehouse), domain, model)):
        found["stopping"] = True
    return progress(settings, domain, model)


def start(settings: Settings, domain: str, model: str, engine: str | None = None, first: date | None = None,
          every: Every = "day") -> dict[str, Any]:
    """Start a fill in the background. Its record is with the runs of the model when it ends."""
    ready = _prepare(settings, domain, model, engine, first, every)
    threading.Thread(target=_fill, args=(settings, domain, model, *ready), name=f"prism-fill-{model}", daemon=True).start()
    return progress(settings, domain, model) or {}


def fill(settings: Settings, domain: str, model: str, engine: str | None = None, first: date | None = None,
         every: Every = "day") -> dict[str, Any]:
    """The same, and wait for the end. Returns the record of the run."""
    return _fill(settings, domain, model, *_prepare(settings, domain, model, engine, first, every))


def _prepare(settings: Settings, domain: str, model: str, engine: str | None, first: date | None, every: Every
             ) -> tuple[str, ModelSpec, list[date], Every]:
    engine = catalog.resolve_engine(settings, engine)
    spec, status = modelling.load_model(settings, domain, model)
    _refused(settings, spec, status, engine)
    behind, days, earliest = _known(settings, spec, engine)
    steps = _chosen(days, earliest, behind.of_run, first or earliest, every)
    key = (str(settings.warehouse), domain, model)
    with _guard:
        if key in _running:
            raise ModelError(f"PRISM fills the past of {spec.layer}.{model} already")
        _running[key] = {"done": 0, "builds": len(steps) + 1, "day": steps[0].isoformat(), "stopping": False}
    return engine, spec, steps, every


def _fill(settings: Settings, domain: str, model: str, engine: str, spec: ModelSpec, steps: list[date], every: Every) -> dict[str, Any]:
    now, started, run_id = _running[(str(settings.warehouse), domain, model)], datetime.now(UTC), uuid.uuid4().hex[:12]
    record: dict[str, Any] = {"run_id": run_id, "started": started.isoformat(), "spec_status": "published", "table": f"{spec.layer}.{model}",
                              "engine": engine, "mode": spec.build.mode, "load": spec.load.model_dump(), "inputs": [], "tests": [], "rows_out": 0,
                              "filled": {"first": steps[0].isoformat(), "every": every, "builds": len(steps) + 1}}
    with run_log.capture(f"fill-{run_id}"):
        try:
            run_log.log(f"Fill the past of {spec.layer}.{model} on the {engine} engine: {len(steps)} past "
                        f"{'day' if len(steps) == 1 else 'days'}, and the rows of now")
            record |= _build_all(settings, engine, spec, steps, run_id, now, record["filled"])
        except _Stopped:
            record |= {"status": "skipped", "message": f"Stopped after {now['done']} of {now['builds']} builds. The table is as it was before."}
        except (ModelError, model_history.HistoryError, model_steps.StepError, catalog.NotFound, catalog.EngineUnavailable) as exc:
            record |= {"status": "failed", "message": f"The past is not filled, and the table is as it was before. {exc}"}
        except Exception:
            logging.getLogger("prism").exception("fill of %s.%s", domain, model)
            record |= {"status": "failed", "message": "The past is not filled, and the table is as it was before. See App logs for the error."}
        finally:
            modelling.finish_record(settings, domain, model, record)
            _running.pop((str(settings.warehouse), domain, model), None)
    return record


def _build_all(settings: Settings, engine: str, spec: ModelSpec, steps: list[date], run_id: str, now: dict[str, Any],
               said: dict[str, Any]) -> dict[str, Any]:
    """Every step into the table beside the real one, and then the swap."""
    side, models = spec.model_copy(update={"model": spec.model + SIDE}), _behind(settings, spec).models
    left_out: list[str] = []
    _drop(settings, engine, side)
    try:
        for n, day in enumerate([*steps, None]):
            now |= {"done": n, "day": day.isoformat() if day else None}
            if now["stopping"]:
                raise _Stopped
            done = _one(settings, engine, spec, side, day, run_id)
            if done["status"] != "passed" and day is None:
                raise ModelError(done["message"])
            if done["status"] != "passed":  # a run on that day would have written nothing either
                left_out.append(day.isoformat())
            run_log.log(f"{day or 'Now'} ({n + 1} of {now['builds']}): {done['message']}", "info" if done["status"] == "passed" else "warn")
        if now["stopping"]:
            raise _Stopped
        with modelling._model_session(settings, engine) as eng:  # noqa: SLF001
            now_there, status = modelling.load_model(settings, spec.domain, spec.model)
            if status == "draft" or _behind(settings, now_there).models != models:
                raise ModelError("The model, or a model behind it, was changed in the meantime. Fill the past again")
            if (_count(settings, engine, spec) or (0, 0))[1]:
                raise ModelError("A run wrote old versions in the meantime")
            if not spec.load.delete_missing and (lost := eng.keys_only_in(spec.layer, spec.model, side.model)):
                raise ModelError(f"The table has {lost} {'row' if lost == 1 else 'rows'} that the datalake does not give any more. "
                                 "They would be lost")
            eng.take_place_of(spec.layer, spec.model, side.model, spec.load.table_format)
    finally:
        _drop(settings, engine, side)
    rows, old = _count(settings, engine, spec) or (0, 0)
    said["left_out"] = left_out
    words = f" {len(left_out)} {'day is' if len(left_out) == 1 else 'days are'} left out, because the run of that day would have stopped: " \
            f"{', '.join(left_out[:5])}{' and others' if len(left_out) > 5 else ''}." if left_out else ""
    links = sorted(n for n in modelling.model_names(settings, spec.domain)
                   if any(k.model == spec.model and k.as_of for k in modelling.load_model(settings, spec.domain, n)[0].links))
    after = f" {', '.join(links)} {'links' if len(links) == 1 else 'link'} to the versions of this table. Build all rows there again." \
        if links else ""
    return {"status": "passed", "built_from": modelling.rows_print(settings, spec), **{k: done[k] for k in ("inputs", "tests", "rows_out", "params")},
            "versions": {"latest": rows, "old": old or 0},
            "message": f"Filled the past from {steps[0].isoformat()} with {len(steps) + 1} builds: {rows} latest {'row' if rows == 1 else 'rows'} and "
                       f"{old or 0} old {'version' if old == 1 else 'versions'} in the table.{words}{after}"}


def _one(settings: Settings, engine: str, spec: ModelSpec, side: ModelSpec, day: date | None, run_id: str) -> dict[str, Any]:
    """One build, as a run at the end of this day, or now. The engine is free between two builds."""
    at = datetime.combine(day, time(23, 59, 59, 999000), UTC) if day else datetime.now(UTC)
    params = model_steps.resolve_params(spec, {"business_date": at.date()}, run_id=run_id)
    in_spark = engine == "spark"
    with modelling._model_session(settings, engine) as eng, ExitStack() as run:  # noqa: SLF001
        eng.as_of = at if day else None
        try:
            built = run.enter_context(modelling._build_in_spark(settings, eng, spec, params, None)) if in_spark else \
                modelling._build(settings, eng, spec, params=params)  # noqa: SLF001
            about = {**modelling.about_build(built), "params": {k: catalog._json_value(v) for k, v in params.items()}}
            if why := modelling.why_not_written(spec, built):
                return {**about, **why}
            return {**about, **(modelling._write_in_spark(eng, side, spec.load, built, at) if in_spark else  # noqa: SLF001
                                modelling._write_declared(eng, side, spec.load, built["output"], at))}  # noqa: SLF001
        finally:
            eng.as_of = None


def _drop(settings: Settings, engine: str, side: ModelSpec) -> None:
    with catalog.engine_session(settings, engine) as eng:
        eng.drop_table(side.layer, side.model)
