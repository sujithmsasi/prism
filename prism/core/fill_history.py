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
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

import pyarrow.compute as pc

from prism.core import (catalog, code_lists, day_check_models, live_model, model_history, model_steps, modelling, past_join, run_log,
                        sql_reach, standard_columns, surrogate_keys)
from prism.core.config import Settings
from prism.core.model_spec import BUILTIN_PARAMS, ModelSpec
from prism.core.modelling import ModelError
from prism.core.row_hash import MODEL_COLUMNS

Every = Literal["day", "month"]
SIDE = "__fill"  # the table that a fill writes, beside the real one
_WORDS = {"description", "owner", "agent", "tags"}  # parts of a spec that change no row and no check
_running: dict[tuple[str, str, str], dict[str, Any]] = {}  # by warehouse, domain and model
_guard = threading.Lock()


class _Stopped(Exception):
    """A person stopped the fill."""


def _today() -> date:
    return datetime.now(UTC).date()


# What a fill needs ----------------------------------------------------------------------------------------------------

@dataclass
class _Behind:
    """What stands behind a model, also through other models."""

    objects: set[str] = field(default_factory=set)
    of_run: bool = False  # a value of the run goes into the rows, such as the business date
    specs: dict[str, Any] = field(default_factory=dict)  # each model, object and code list, as it is published now
    linked: dict[str, str] = field(default_factory=dict)  # models whose versions are looked up, and the model with that link
    keep: list[str] = field(default_factory=list)  # models whose table keeps keys that their inputs do not give any more


def _behind(settings: Settings, spec: ModelSpec, found: _Behind | None = None, on_way: tuple[str, ...] = ()) -> _Behind:
    """Raises ModelError when a past day cannot be built."""
    found, name = found or _Behind(), spec.model
    if name in on_way or len(on_way) > modelling.MAX_DEPTH:
        raise ModelError(f"The models read each other in a circle, or too many stand behind each other: {' > '.join((*on_way, name))}")
    texts = [*day_check_models._texts(spec.build.model_dump(exclude_none=True)), *(i.filter or "" for i in spec.inputs)]  # noqa: SLF001
    if other := next((why for t in texts if (why := _other_value(t))), None):
        raise ModelError(f"In {name}, {other}")
    if on_way and spec.load is not None and spec.load.pattern == "append":
        raise ModelError(f"{name} adds rows on each run, so PRISM cannot work out its rows of a past day")
    if on_way and day_check_models._keeps_other_rows(day_check_models._Facts(settings, published=True), spec):  # noqa: SLF001
        raise ModelError(f"The table of {name} keeps rows of earlier runs, so PRISM cannot work out its rows of a past day")
    if on_way and spec.load is not None and spec.load.pattern == "merge" and not spec.load.delete_missing and name not in found.keep:
        found.keep.append(name)
    found.of_run |= bool(live_model._params_used(spec) & BUILTIN_PARAMS.keys())  # noqa: SLF001
    found.specs[name] = spec.model_dump(mode="json", exclude=_WORDS)
    for use in spec.codes:  # a new version of a list is new logic too (D218)
        try:
            pairs = code_lists.published(settings, spec.domain, use.list).pairs(use.system, use.gives)
        except code_lists.CodeListError as exc:
            raise ModelError(str(exc)) from exc
        found.specs[f"code list {use.list} {use.system} {use.gives}"] = pairs
    for_links = {spec.versions_for(k) for k in spec.links if k.as_of}
    for i in spec.inputs:
        if i.kind == "object" and i.read != "live":
            found.objects.add(i.ref)
            found.specs[f"object {i.ref}"] = catalog.load_table_spec(settings, spec.domain, i.ref).model_dump(mode="json", exclude=_WORDS)
        elif i.kind == "model" and i.read == "history" and i.alias in for_links and not any(re.search(rf"\b{i.alias}\b", t) for t in texts):
            found.linked[i.ref] = name
            continue  # the link itself looks for the version of the time
        elif i.kind == "model" and i.read in ("current", "changes"):
            _behind(settings, surrogate_keys.published_first(settings, spec.domain, i.ref), found, (*on_way, name))
        else:
            raise ModelError(f"{name} reads {'every version' if i.read == 'history' else 'the waiting rows'} of {i.ref}. PRISM cannot fill "
                             "the past of such a model")
    return found


def _other_value(text: str) -> str | None:
    """Why a text of the model gives another value in each run. Parts of SQL are read as a SELECT too."""
    if not re.search(r"[a-z]", text, re.IGNORECASE):
        return None
    sql = model_steps.to_duckdb_params(text)
    return next((why for t in (sql, f"SELECT {sql}", f"SELECT 1 WHERE {sql}") if (why := sql_reach.not_repeatable(t))), None)


def _days_of(settings: Settings, engine: str, spec: Any) -> set[date]:
    """The days on which the datalake table of an object got or lost a version. Only two columns are read, without a Spark session."""
    from prism.engine.spark_iceberg import static_table

    table_name, no_history = spec.table_name, f"The datalake keeps no history of {spec.table_name}, so its rows of a past day are gone"
    if spec.datalake.history != "scd2":
        raise ModelError(no_history)

    def read(tbl: Any) -> set[date] | None:
        if tbl is None or tbl.current_snapshot() is None:
            return None
        old = {new: name for name, new in standard_columns.earlier_names(settings, tbl.schema().column_names).items()}
        start, end = (old.get(n, n) for n in model_history.names(settings)[:2])
        if start not in tbl.schema().column_names or end not in tbl.schema().column_names:
            raise ModelError(no_history)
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
    if spec.model + SIDE in modelling.model_names(settings, spec.domain):
        raise ModelError(f"PRISM needs the name {spec.model + SIDE} for the fill. Give that model another name first")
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
                           "notes": [], "first_build": None, "every_day": False}
    try:
        _refused(settings, spec, status, engine)
        behind, days, earliest = _known(settings, spec, engine)
        first = first or earliest
        out |= {"earliest": earliest.isoformat(), "first": first.isoformat()}
        steps = _chosen(days, earliest, behind.of_run, first, every)
        out |= {"builds": len(steps) + 1, "first_build": steps[0].isoformat(), "every_day": behind.of_run}
        out["notes"] = [f"The table of {n} keeps keys that its inputs do not give any more. The past is built without them." for n in behind.keep]
    except (ModelError, catalog.NotFound, catalog.EngineUnavailable) as exc:
        return {**out, "why": str(exc)}
    out["seconds"] = _guess(settings, domain, model, engine, out["builds"])
    return out


def _known(settings: Settings, spec: ModelSpec, engine: str) -> tuple[_Behind, set[date], date]:
    """What stands behind the model, the days with a change, and the first day on which each object has rows."""
    behind = _behind(settings, spec)
    for ref, by in behind.linked.items():
        other = surrogate_keys.published_first(settings, spec.domain, ref)
        if _count(settings, engine, other) is None:
            raise ModelError(f"{by} links to a version in {other.layer}.{ref}, which has no table yet. Run {ref} first, or fill its past first")
    if not behind.objects:
        raise ModelError(f"No object stands behind {spec.model}, so the datalake has no past of it")
    by_object = [_days_of(settings, engine, catalog.load_table_spec(settings, spec.domain, o)) for o in sorted(behind.objects)]
    return behind, set().union(*by_object), max(min(d) for d in by_object)


def _chosen(days: set[date], earliest: date, of_run: bool, first: date, every: Every) -> list[date]:
    if first < earliest:
        raise ModelError(f"The datalake has all inputs of this model only since {earliest.isoformat()}. Choose that day or a later one")
    if first >= _today():
        raise ModelError("Choose a first day before today")
    steps = _steps(first, _today(), every, days, of_run)
    if not steps:
        raise ModelError("There is no past to fill: no step ends before today" if every == "month" else
                         "There is no past to fill: the datalake has only the rows of today")
    return steps


def _guess(settings: Settings, domain: str, model: str, engine: str, builds: int) -> int | None:
    for r in modelling._runs(settings, domain, model):
        all_rows = (r.get("built") or {}).get("mode", "all") == "all"  # each build of a fill builds all rows
        if r.get("status") == "passed" and r.get("engine") == engine and not r.get("filled") and all_rows:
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


def wait_for_it(settings: Settings, domain: str, model: str) -> None:
    """While a fill runs, the model is not run and not deleted: a run would write versions that the fill replaces."""
    if found := progress(settings, domain, model):
        raise ModelError(f"PRISM fills the past of {model} now ({found['done']} of {found['builds']} builds are done). Its last build gives the rows "
                         "of now too. Wait for the end, or stop the fill on the page of the model")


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
    with run_log.capture(f"fill-{run_id}", own=True):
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
    side, behind = spec.model_copy(update={"model": spec.model + SIDE}), _behind(settings, spec)
    links = _links_to(settings, spec)
    left_out: list[str] = []
    first_built: datetime | None = None
    waiting: list[date | None] = [*steps, None]
    built_from, today = modelling.rows_print(settings, spec), _today()
    with catalog.engine_session(settings, engine) as eng:
        eng.drop_table(side.layer, side.model)  # of a fill that could not end
    try:
        while waiting:
            day = waiting.pop(0)
            if day is None and (more := _ends(today, _today(), said["every"])):  # days that ended since the start
                today, steps, waiting, day = _today(), [*steps, *more], [*more[1:], None], more[0]
                now["builds"] = said["builds"] = len(steps) + 1
            now["day"] = day.isoformat() if day else None
            if now["stopping"]:
                raise _Stopped
            with modelling._model_session(settings, engine) as eng:  # noqa: SLF001
                _still_the_same(settings, spec, behind)
                if now["done"] == 0:
                    modelling._check_tables(settings, eng, spec)  # noqa: SLF001
                    said_there = eng.table_says(spec.layer, spec.model, model_history.KEYS)
                    modelling._check_links(settings, spec, eng.table_columns(spec.layer, spec.model) or [], said_there)  # noqa: SLF001
                done = _one(settings, eng, spec, side, day, run_id)
                if day is None:  # in the same session as the last build, so no other run writes in between
                    if done["status"] != "passed":
                        raise ModelError(done["message"])
                    if (_count(settings, engine, spec) or (0, 0))[1]:
                        raise ModelError("A run wrote old versions in the meantime")
                    eng.take_place_of(spec.layer, spec.model, side.model, spec.load.table_format, _join(eng, spec, side, first_built, done["at"]))
            if done["status"] == "passed":
                first_built = first_built or done["at"]
            else:  # a run on that day would have written nothing either
                left_out.append(day.isoformat())
            now["done"] += 1
            run_log.log(f"{day or 'Now'} ({now['done']} of {now['builds']}): {done['message']}", "info" if done["status"] == "passed" else "warn")
    finally:
        _drop(settings, engine, side)
    rows = old = 0
    with suppress(Exception):  # the table has the past now, whatever happens here
        rows, old = _count(settings, engine, spec) or (0, 0)
    said["left_out"] = left_out
    words = f" {len(left_out)} {'day is' if len(left_out) == 1 else 'days are'} left out, because the run of that day would have stopped: " \
            f"{', '.join(left_out[:5])}{' and others' if len(left_out) > 5 else ''}." if left_out else ""
    after = f" {', '.join(links)} {'links' if len(links) == 1 else 'link'} to the versions of this table. Build all rows there again." \
        if links else ""
    return {"status": "passed", "built_from": built_from, **{k: done[k] for k in ("inputs", "tests", "rows_out", "params")}, "versions": {"latest": rows, "old": old},
            "message": f"Filled the past from {steps[0].isoformat()} with {now['builds']} builds: {rows} latest {'row' if rows == 1 else 'rows'} and "
                       f"{old} old {'version' if old == 1 else 'versions'} in the table.{words}{after}"}


def _links_to(settings: Settings, spec: ModelSpec) -> list[str]:
    """The models that link to a version of this one."""
    out = []
    for n in modelling.model_names(settings, spec.domain):
        with suppress(Exception):  # a model that cannot be read says so on its own page
            if any(k.model == spec.model and k.as_of for k in surrogate_keys.published_first(settings, spec.domain, n).links):
                out.append(n)
    return sorted(out)


def _still_the_same(settings: Settings, spec: ModelSpec, behind: _Behind) -> None:
    if _behind(settings, surrogate_keys.published_first(settings, spec.domain, spec.model)).specs != behind.specs:
        raise ModelError("The model, or something behind it, was changed in the meantime. Fill the past again")


def _join(eng: Any, spec: ModelSpec, side: ModelSpec, first: datetime | None, now: datetime) -> past_join.PastJoin:
    """What the filled rows and the rows of the table are joined with at the end."""
    before, print_now = (eng.table_says(spec.layer, m, model_history.PROPERTY) for m in (spec.model, side.model))
    numbers = eng.table_says(spec.layer, spec.model, model_history.VERSION_NUMBER)
    own = {*model_history.names(eng.settings), *MODEL_COLUMNS, *(spec.versions.not_for if spec.versions else [])}
    if spec.surrogate_key:
        own |= {spec.surrogate_key, surrogate_keys.version_column(spec.surrogate_key)}
    other_logic = before is not None and before != print_now
    corrects = spec.versions is None or spec.versions.new_logic == "correct"
    return past_join.PastJoin(eng.settings, spec, first or now, now, tuple(c for c in eng.table_columns(side.layer, side.model) if c not in own),
                              other_logic and corrects, other_logic and not corrects, numbers or None)


def _end_of(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59, 999000), UTC)


def _one(settings: Settings, eng: Any, spec: ModelSpec, side: ModelSpec, day: date | None, run_id: str) -> dict[str, Any]:
    """One build, as a run at the end of this day, or now."""
    at = _end_of(day) if day else modelling._ms(datetime.now(UTC))  # noqa: SLF001
    params = model_steps.resolve_params(spec, {"business_date": at.date()}, run_id=run_id)
    in_spark = eng.name == "spark_iceberg"
    eng.as_of, eng.from_inputs = at if day else None, True
    try:
        with ExitStack() as run:
            built = run.enter_context(modelling._build_in_spark(settings, eng, spec, params, None)) if in_spark else \
                modelling._build(settings, eng, spec, params=params)  # noqa: SLF001
            about = {**modelling.about_build(built), "params": {k: catalog._json_value(v) for k, v in params.items()}}  # noqa: SLF001
            if why := modelling.why_not_written(spec, built):
                return {**about, **why}
            return {**about, "at": at, **(modelling._write_in_spark(eng, side, spec.load, built, at) if in_spark else  # noqa: SLF001
                                modelling._write_declared(eng, side, spec.load, built["output"], at))}  # noqa: SLF001
    except modelling.BehindFailed as exc:
        return {"status": "failed", "message": str(exc)}
    finally:
        eng.as_of, eng.from_inputs = None, False


def _drop(settings: Settings, engine: str, side: ModelSpec) -> None:
    try:
        with catalog.engine_session(settings, engine) as eng:
            eng.drop_table(side.layer, side.model)
    except Exception:  # noqa: BLE001 - it says nothing about the real table, and the next fill removes it
        logging.getLogger("prism").exception("the table %s.%s stays", side.layer, side.model)
