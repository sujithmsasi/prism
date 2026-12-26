"""The end of day check of base, master and mart tables (D209): the numbers of a model's table against its inputs.

A model names lines under `day_check`. Each line has two pieces of SQL that must give the same number: one over an input,
as the model reads it, and one over the model's own table. PRISM proposes the lines from the SQL of the model, and a
person accepts them. The same SQL runs for tables of both engines, over the few columns it needs.
"""

from __future__ import annotations

import functools
import logging
import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import pyarrow as pa
import sqlglot
from sqlglot import exp

from prism.core import (catalog, day_check, lineage, live_model, model_history, model_steps, modelling, pipeline, sensitive_data,
                        standard_columns, waiting)
from prism.core.config import Settings
from prism.core.day_check import BEHIND, BLANK, DIFFERENT, NOT_CHECKED, SAME, CannotCheck
from prism.core.model_spec import CheckLine, ModelInput, ModelSpec, model_sql, reads_live
from prism.core.spec import ObjectSpec
from prism.core.sql_lineage import CLOCK, _text as sql_text
from prism.core.types import arrow_type

_log = logging.getLogger("prism")
MAX_CODES = 50  # a column with more values than this is not a code column
CHANGES = ("added-records", "deleted-records", "added-position-deletes", "added-equality-deletes")


# One model ----------------------------------------------------------------------------------------------------------

def check_model(settings: Settings, spec: ModelSpec, day: date, engine: str | None = None) -> dict[str, Any]:
    """Check one model table for a business date. Without an engine, the one of its last run is used."""
    out = {"kind": "model", "layer": spec.layer, "name": spec.model, "table": spec.table_name, "system": None,
           "business_date": day.isoformat(), "engine": None, "word": NOT_CHECKED, "reason": "", "moved": 0, "keys": None,
           "lines": []}
    try:
        now = _now(settings, spec, engine)
        spec, out["engine"] = now.spec, now.engine
        found = _checked(settings, spec, day, now)
    except CannotCheck as exc:
        found = {"reason": str(exc)}
    except Exception:  # noqa: BLE001 - one table must not stop the check of the others
        # The message can hold a value of a row, so it stays in the log.
        _log.exception("day check of %s.%s", spec.domain, spec.model)
        found = {"reason": "PRISM could not finish this check. See App logs for the error."}
    return {**out, **found}


@dataclass
class _Input:
    """One input as the model reads it: its table (None before the first load), and the spec behind it."""

    inp: ModelInput
    spec: ObjectSpec | ModelSpec
    table: Any
    layer: str


@dataclass
class _Now:
    """The last run that wrote the table, the model it ran, the table and its inputs, all of one moment."""

    spec: ModelSpec
    engine: str
    run: dict[str, Any]
    later: str | None  # the status of the newest run after it, which wrote nothing
    table: Any
    inputs: dict[str, _Input]
    loaded_for: str | None  # the newest business date that any object behind the model was loaded for
    behind: list[str]  # why a live mart, or the model that it follows, is older than the loaded rows (D211)
    unlike: list[str]  # why the two can differ though no newer rows came: another business date, or a run that wrote nothing


def _now(settings: Settings, spec: ModelSpec, engine: str | None) -> _Now:
    with catalog._run_lock:  # noqa: SLF001 - wait for a load that is running
        runs = modelling._runs(settings, spec.domain, spec.model)  # noqa: SLF001 - newest first
        built = [r for r in runs if r.get("status") == "passed" and engine in (None, r.get("engine"))]
        if not built:
            raise CannotCheck("This model has not run yet. Run it, then check.")
        run = built[0]
        engine = run.get("engine") or "local"
        later = next((r["status"] for r in runs if r["started"] > run["started"] and r.get("engine") == engine), None)
        spec = _as_built(settings, spec, run)
        table = _table(settings, engine, spec.layer, spec.table_name)
        if table is None:
            raise CannotCheck("This model has no table yet. Run it, then check.")
        if _changed_after(table, datetime.fromisoformat(run["finished"])):  # a run does not take the lock of the loads
            raise CannotCheck("A run is still writing this table, or it stopped before its end. Check after the next run.")
        return _Now(spec, engine, run, later, table, _inputs(settings, spec, engine), _loaded_for(settings, spec),
                    *(_live_behind(settings, spec, engine, run) if reads_live(spec) else ([], [])))


def _live_behind(settings: Settings, spec: ModelSpec, engine: str, run: dict[str, Any]) -> tuple[list[str], list[str]]:
    """A live mart reads the objects and is compared with the saved table of the model it follows. So each of the two can be
    the older one, also when the model is behind because of another model in between. The second list has the reasons that count
    only when a number differs."""
    newer = [ref for ref in live_model.sources(settings, spec, own=False)
             if _object_changed(settings, spec.domain, ref, engine, datetime.fromisoformat(run["started"]))]
    out = [_newer_data(newer)] if newer else []
    seen: set[str] = set()
    unlike = [f"{ref} has rows that wait in staging, and only the live mart has them. Load the waiting rows, then check."
              for ref in live_model.sources(settings, spec, own=False) if waiting.batches(
                  settings, catalog.load_object(settings, spec.domain, catalog.table_owner(settings, spec.domain, ref)),
                  catalog.ENGINE_NAMES[engine])]
    day = (run.get("params") or {}).get("business_date")

    def look(ref: str) -> None:
        if ref in seen:
            return
        seen.add(ref)
        model = live_model.followed(settings, spec.domain, ref)
        runs = [r for r in modelling._runs(settings, spec.domain, ref) if r.get("engine") == engine]  # noqa: SLF001
        built = next((r for r in runs if r.get("status") == "passed"), None)
        if built is None:
            out.append(f"{ref} has not run yet. Run {ref}, then check.")
            return
        started = datetime.fromisoformat(built["started"])
        ran_for = (built.get("params") or {}).get("business_date")
        by_date = {"business_date", "is_month_end"} & live_model._params_used(model)  # noqa: SLF001
        if by_date and day and ran_for and ran_for != day:
            unlike.append(f"{ref} ran for {ran_for}, and this live mart for {day}. Run {ref} for {day}, then check.")
        changed = _changed_since(settings, model, built)
        late = []
        for i in model.inputs:
            if i.kind == "object" or i.read == "live":
                refs = [i.ref] if i.kind == "object" else live_model.sources(settings, model)
                late += [f"{r} was loaded" for r in refs if _object_changed(settings, spec.domain, r, engine, started)]
            else:
                look(i.ref)
                inner = live_model.followed(settings, spec.domain, i.ref)
                table = _table(settings, engine, inner.layer, inner.table_name)
                late += [f"{i.ref} ran"] if table is not None and _changed_after(table, started) else []
        if runs[0]["status"] in ("skipped", "failed"):  # a new run may do the same, so its runs are the place to look
            (out if late or changed else unlike).append(
                f"The last run of {ref} {'failed' if runs[0]['status'] == 'failed' else 'wrote nothing'}, so its table is from "
                f"an earlier run. See the runs of {ref}.")
        elif changed:
            out.append(changed)
        elif late:
            out.append(f"{ref} has not run since {' and '.join(dict.fromkeys(late))}. Run {ref}, then check.")

    for i in spec.inputs:
        if i.read == "live" and i.kind == "model":
            look(i.ref)
    return out, unlike


def _changed_since(settings: Settings, model: ModelSpec, built: dict[str, Any]) -> str | None:
    """What to do when the last good run of a followed model did not build its published version."""
    ref, built_from = model.model, built.get("built_from")
    if built_from in (None, _print_of(settings, model)):
        return None
    saved = _print_of(settings, modelling.load_model(settings, model.domain, ref)[0])
    if saved == _print_of(settings, model):
        return f"{ref} was changed after its last run. Run {ref}, then check."
    why = f"The last run of {ref} used its draft, and a live mart follows the published one" if built_from == saved else \
        f"{ref} was changed after its last run, and it has a draft, which a run uses"
    return f"{why}. Publish the draft or discard it. Then run {ref}, and check."


def _object_changed(settings: Settings, domain: str, ref: str, engine: str, moment: datetime) -> bool:
    table = _object_table(settings, engine, catalog.load_table_spec(settings, domain, ref))
    return table is not None and _changed_after(table, moment)


def _newer_data(refs: Iterable[str]) -> str:
    names = list(dict.fromkeys(refs))
    return (f"{' and '.join(names)} {'has' if len(names) == 1 else 'have'} newer data than the last run of this model. "
            "Run it, then check.")


def _as_built(settings: Settings, spec: ModelSpec, run: dict[str, Any]) -> ModelSpec:
    """The model that the run built: the saved one, or the published one when a draft was changed after the run. A run from
    before D209 does not say what it built."""
    if run.get("built_from") in (None, _print_of(settings, spec)):
        return spec
    try:
        published, _ = modelling.load_model(settings, spec.domain, spec.model, prefer_draft=False)
    except catalog.NotFound:
        published = None
    if published is None or run["built_from"] != _print_of(settings, published) or spec.day_check and not published.day_check:
        raise CannotCheck(f"This model{', or a model that it follows,' if reads_live(spec) else ''} was changed after the run "
                          "that built its table. Run it, then check.")
    return published


def _print_of(settings: Settings, spec: ModelSpec) -> str:
    try:
        return modelling.rows_print(settings, spec)
    except modelling.ModelError as exc:  # a live mart whose model cannot be read live any more; no row is read for this
        raise CannotCheck(str(exc)) from exc


def _table(settings: Settings, engine: str, layer: str, name: str) -> Any:
    """The table as it is now. A later run does not change what this check reads. None when it has no rows yet."""
    from prism.core.query import _Reader  # imports the engines, which the spec pages do not need

    with _Reader(settings, engine) as reader:
        tbl = reader.table(layer, name)
    return tbl if tbl is not None and tbl.current_snapshot() is not None else None


def _object_table(settings: Settings, engine: str, spec: ObjectSpec) -> Any:
    """The datalake table of an object. One that only the other engine loaded is read there, as a run does."""
    places = (engine, "local" if engine == "spark" else "spark")
    return next((t for e in places if (t := _table(settings, e, "datalake", spec.table_name)) is not None), None)


def _inputs(settings: Settings, spec: ModelSpec, engine: str) -> dict[str, _Input]:
    """Each input from the engine of the model. For a live input that is the saved table of the model it follows (D211)."""
    out = {}
    for inp in spec.inputs:
        if inp.kind == "object":
            whole = catalog.load_table_spec(settings, spec.domain, inp.ref)
            out[inp.alias] = _Input(inp, whole, _object_table(settings, engine, whole), "datalake")
        else:
            own = live_model.followed(settings, spec.domain, inp.ref) if inp.read == "live" else \
                modelling.load_model(settings, spec.domain, inp.ref)[0]
            out[inp.alias] = _Input(inp, own, _table(settings, engine, own.layer, own.table_name), own.layer)
    return out


def _loaded_for(settings: Settings, spec: ModelSpec, seen: tuple[str, ...] = (), published: bool = False) -> str | None:
    """The newest business date of the objects behind a model. Behind a live input, and with `published`, only the published
    models count, as in a run."""
    days: list[str] = []
    for inp in spec.inputs:
        try:
            if inp.kind == "model":
                if inp.ref not in seen:
                    behind = published or inp.read == "live"
                    inner = live_model.followed(settings, spec.domain, inp.ref) if behind else \
                        modelling.load_model(settings, spec.domain, inp.ref)[0]
                    days.append(_loaded_for(settings, inner, (*seen, spec.model), behind) or "")
                continue
            owner = catalog.load_object(settings, spec.domain, catalog.table_owner(settings, spec.domain, inp.ref))
        except catalog.NotFound:
            continue
        if published or inp.read == "live":  # also of a batch that did not load and waits on
            days += [b["etl_business_date"] for b in waiting.batches(settings, owner)]
        done = [pipeline.SKIPPED, pipeline.EMPTY]
        days += [r["etl_business_date"] for r in catalog.runs_for(settings, owner) if r.get("etl_business_date")
                 and (day_check._loaded(r) or r.get("status") in done)]  # noqa: SLF001
    return max(days, default="") or None


def _checked(settings: Settings, spec: ModelSpec, day: date, now: _Now) -> dict[str, Any]:
    if now.loaded_for is None:
        names = ", ".join(i.ref for i in spec.inputs)
        raise CannotCheck(f"The inputs of this model have no load yet ({names}). Load them, run the model, then check.")
    if now.loaded_for > day.isoformat():
        raise CannotCheck(f"The inputs were loaded for {now.loaded_for} after that day, and the table shows only its "
                          f"numbers of now. Check {now.loaded_for}.")
    if now.loaded_for < day.isoformat():
        raise CannotCheck(f"No input was loaded for {day}. The last load was for {now.loaded_for}.")
    lines = spec.day_check.lines if spec.day_check else []
    started, finished = (datetime.fromisoformat(now.run[k]) for k in ("started", "finished"))
    used = {ln.input for ln in lines}
    newer = {a: i for a, i in now.inputs.items() if i.table is not None and (i.inp.on_change == "build" or a in used)
             and i.inp.read != "live" and _changed_after(i.table, started)}
    reasons = list(now.behind)
    if newer:
        reasons.append(_newer_data(i.inp.ref for i in newer.values()))
    behind = bool(newer or now.behind)
    if now.later:
        reasons.append(f"The last run {'failed' if now.later == 'failed' else 'wrote nothing'}, so the table is from an "
                       "earlier run. See the runs of this model.")
    sample = modelling.sample_inputs(now.run.get("inputs") or [])
    if sample:
        reasons.append(f"The last run used sample rows for {', '.join(sample)}, because it had no load yet.")
    if not lines:
        reasons.append("This model names no numbers to compare. Open it and add lines for the end of day check.")
        return _result(BEHIND if behind else NOT_CHECKED, [], reasons)
    facts = _Facts(settings)
    if _keeps_other_rows(facts, spec):
        reasons.append(OTHER_ROWS)
        return _result(BEHIND if behind else NOT_CHECKED, [], reasons)

    found = _compare(settings, facts, spec, now, lines)
    word = _word(found)
    if now.unlike and not now.behind and word == DIFFERENT:
        reasons = [*now.unlike, *reasons]
        behind = True
    elif newer and not now.behind and word == DIFFERENT:
        # The numbers of the last run can show a mistake that a new run does not correct.
        before = {a: _save_before(i.table, started, finished) for a, i in newer.items()}
        if None not in before.values():
            then = _compare(settings, facts, spec, now, lines, before)
            if _word(then) == DIFFERENT:
                reasons.insert(0, "The numbers already differed at the last run. The lines show the numbers of that time.")
                return _result(DIFFERENT, then.lines, [*reasons, *then.notes])
    if behind:
        word = BEHIND
    elif word == DIFFERENT:
        reasons.insert(0, _which(found.lines))
    return _result(word, found.lines, [*reasons, *found.notes])


OTHER_ROWS = ("A parameter decides which rows a run reads, and the table keeps the rows of earlier runs. So the table cannot be "
              "compared with the input of one run.")


def _keeps_other_rows(facts: _Facts, spec: ModelSpec) -> bool:
    """A merge that removes nothing, where a parameter (the business date, for example) chooses the rows of each run."""
    if spec.load is None or spec.load.pattern != "merge" or spec.load.delete_missing:
        return False
    if any(model_steps.params_used(i.filter or "") for i in spec.inputs):
        return True
    relation, _ = facts.relation(spec)
    if relation is not None:
        return bool(relation.params - {CLOCK})
    return any(model_steps.params_used(text) for text in _texts(spec.build.model_dump(exclude_none=True)))


def _texts(part: Any) -> Iterator[str]:
    """Every text of a build, without its descriptions."""
    if isinstance(part, str):
        yield part
    for name, value in part.items() if isinstance(part, dict) else enumerate(part) if isinstance(part, (list, tuple)) else ():
        if name != "description":
            yield from _texts(value)


def _result(word: str, lines: list[dict[str, Any]], reasons: list[str]) -> dict[str, Any]:
    return {"word": word, "lines": lines, "reason": " ".join(dict.fromkeys(reasons))}


def _which(lines: list[dict[str, Any]]) -> str:
    """The first lines that differ, by how much."""
    out = []
    for ln in [ln for ln in lines if ln["word"] == DIFFERENT][:3]:
        by = Decimal(ln["difference"])
        out.append(f"{ln['line']}{' for ' + ln['group'] if ln['group'] else ''} is {abs(by):,f} too {'high' if by > 0 else 'low'}.")
    return " ".join(out)


class _Facts:
    """What the lineage and the labels say about the models of one check. Each model is looked at once, because an input
    model without columns in its spec must be built to know them. `published`: read the published inputs, not their drafts."""

    def __init__(self, settings: Settings, published: bool = False):
        self.settings, self.scheme, self.published = settings, sensitive_data.load_scheme(settings), published
        self.schemas: dict[tuple[str, str], pa.Schema] = {}
        self.known: dict[tuple[str, str], tuple[dict[str, str | None], str | None]] = {}

    def relation(self, spec: ModelSpec, formulas: bool = False) -> tuple[Any, str | None]:
        given = tuple((i.alias, tuple(self.schema(spec.domain, i).names)) for i in spec.inputs)
        return lineage.model_relation(spec.model_dump_json(include=lineage.BUILD), given, formulas)

    def schema(self, domain: str, inp: ModelInput) -> pa.Schema:
        key = (inp.ref, inp.model_dump_json(include={"kind", "read"}))
        if key not in self.schemas:
            own = self.spec_of(domain, inp)
            self.schemas[key] = modelling._input_schema(self.settings, domain, inp,  # noqa: SLF001
                                                        own if isinstance(own, ModelSpec) else None)
        return self.schemas[key]

    def action(self, spec: ObjectSpec | ModelSpec, column: str) -> str:
        """keep, mask or hide: what people may see of a column's values (D154)."""
        label = self._label(spec, column)
        return "keep" if label is None else self.scheme.action(label)

    def _label(self, spec: ObjectSpec | ModelSpec, column: str) -> str | None:
        labels, strictest = self._labels(spec)
        own = self.scheme.label_from_name(column)
        if column in labels:
            return self.scheme.stricter(own, labels[column])
        if isinstance(spec, ObjectSpec) or column in {standard_columns.name(self.settings, c) for c in standard_columns.COLUMNS}:
            return own
        return self.scheme.stricter(own, strictest)

    def _labels(self, spec: ObjectSpec | ModelSpec) -> tuple[dict[str, str | None], str | None]:
        """The label of each column, and the strictest one. A column of a model has the strictest label of all columns that
        it is made from. When PRISM cannot follow it, that is every column of the inputs."""
        stricter = self.scheme.stricter
        if isinstance(spec, ObjectSpec):
            labels = {c.name: stricter(self.scheme.label_from_name(c.name), c.classification) for c in spec.columns}
            return labels, functools.reduce(stricter, labels.values(), None)
        key = (spec.layer, spec.model)
        if key in self.known:
            return self.known[key]
        self.known[key] = ({}, None)  # models that read each other in a circle are refused on save
        inputs = {i.alias: self.spec_of(spec.domain, i) for i in spec.inputs}
        worst = functools.reduce(stricter, (self._labels(i)[1] for i in inputs.values()), None)
        relation, _ = self.relation(spec)
        live = sensitive_data.domain_labels(self.settings, spec.domain)
        labels = {}
        for name, t in relation.columns.items() if relation else ():
            made_from = worst if t.unknown else functools.reduce(
                stricter, (self._label(inputs[alias], column) for alias, column in t.sources), None)
            labels[name] = stricter(stricter(self.scheme.label_from_name(name), live.get(name)), made_from)
        self.known[key] = labels, functools.reduce(stricter, labels.values(), worst)
        return self.known[key]

    def spec_of(self, domain: str, inp: ModelInput) -> ObjectSpec | ModelSpec:
        if inp.kind == "object":
            return catalog.load_table_spec(self.settings, domain, inp.ref)
        if inp.read == "live":
            return live_model.followed(self.settings, domain, inp.ref)
        try:
            return modelling.load_model(self.settings, domain, inp.ref, prefer_draft=not self.published)[0]
        except catalog.NotFound:  # only a draft so far
            return modelling.load_model(self.settings, domain, inp.ref)[0]


# Newer data -----------------------------------------------------------------------------------------------------------

def _saves(table: Any) -> list[tuple[datetime, Any]]:
    """The saves that the table went through, newest first. The save is None when Iceberg has already removed it."""
    return [(datetime.fromtimestamp(e.timestamp_ms / 1000, timezone.utc), table.metadata.snapshot_by_id(e.snapshot_id))
            for e in reversed(table.metadata.snapshot_log)]


def _changed_after(table: Any, moment: datetime) -> bool:
    """Whether a save after this moment has other rows. A load that found nothing new, or a clean-up, does not count."""
    return any(at > moment and _has_changes(save) for at, save in _saves(table))


def _has_changes(save: Any) -> bool:
    if save is None or save.summary is None:
        return True
    if save.summary.operation.value == "replace":
        return False
    return any(int(save.summary.additional_properties.get(name) or 0) for name in CHANGES)


def _save_before(table: Any, started: datetime, finished: datetime) -> int | None:
    """The save that the run read. None when that is not sure: it was removed, or another one came during the run."""
    saves = _saves(table)
    if any(started < at <= finished for at, _ in saves):
        return None
    return next((save.snapshot_id if save is not None else None for at, save in saves if at <= started), None)


# Comparing ----------------------------------------------------------------------------------------------------------

@dataclass
class _Found:
    lines: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    broken: bool = False  # a line could not be compared, so the table is never Same


def _word(found: _Found) -> str:
    if any(ln["word"] == DIFFERENT for ln in found.lines):
        return DIFFERENT
    return NOT_CHECKED if found.broken or not found.lines else SAME


Number = tuple[Decimal, bool]  # the bool: it was added as floating point numbers
Values = dict[str | None, tuple[str | None, Number | None]]  # the group as it is matched -> as it is written, and its number


def _compare(settings: Settings, facts: _Facts, spec: ModelSpec, now: _Now, lines: list[CheckLine],
             saves: Mapping[str, int | None] | None = None) -> _Found:
    """Every line of the model. `saves`: read these inputs as of an earlier save."""
    out = _Found()
    params = _params(spec, now)
    append = spec.load is not None and spec.load.pattern == "append"
    if append:
        out.notes.append("This model adds rows on each run, so only the rows of its last run are compared.")
    since = datetime.fromisoformat(now.run["started"]) if append else None
    mine = _Rows(settings, now.table, spec.layer, spec.table_name, written_since=since)
    for line in lines:
        i = now.inputs[line.input]
        try:
            if i.table is None:
                raise CannotCheck(f"{i.inp.ref} has no load yet." if i.inp.kind == "object" else
                                  f"{i.inp.ref} has no table yet.")
            source = _Rows.of_input(settings, i, params, (saves or {}).get(line.input))
            source.need([*_columns(line.input_value), *_columns(line.input_where), *([line.by.input] if line.by else [])])
            mine.need([*_columns(line.table_value), *([line.by.table] if line.by else [])])
            by, note = _split(facts, line, i, spec)
            a = source.values(line.input_value, line.input_where, by and by.input)
            b = mine.values(line.table_value, None, by and by.table)
            if by and max(len(a), len(b)) > day_check.MAX_GROUPS:
                note = f"{by.table} has more than {day_check.MAX_GROUPS:,} values, so there is one total for all rows."
                a, b = source.values(line.input_value, line.input_where, None), mine.values(line.table_value, None, None)
        except _Hidden as exc:
            out.notes.append(f"Line {line.name}: {exc}")
            continue
        except CannotCheck as exc:
            out.broken = True
            out.notes.append(f"Line {line.name} was not compared. {exc}")
            continue
        if note:
            out.notes.append(note)
        blank = [side for side, values in ((i.inp.ref, a), ("this table", b)) if any(v is None for _, v in values.values())]
        if len(blank) == 1:
            out.notes.append(f"Line {line.name}: {blank[0]} has only blank values, which count as 0.")
        out.lines += _lines(line, i.inp.ref, a, b)
    return out


def _params(spec: ModelSpec, now: _Now) -> dict[str, Any]:
    """The parameters of the last run, so that the input is read with the same filter."""
    known = {p.name for p in spec.params}
    given = {k: v for k, v in (now.run.get("params") or {}).items() if k in known}
    try:
        return model_steps.resolve_params(spec, given, run_id=now.run["run_id"],
                                          business_date=(now.run.get("params") or {}).get("business_date"))
    except model_steps.StepError as exc:
        raise CannotCheck(f"The parameters changed after the last run: {exc}. Run the model, then check.") from exc


class _Hidden(Exception):
    """The line is left out, because people may not see its numbers."""


def _split(facts: _Facts, line: CheckLine, i: _Input, spec: ModelSpec) -> tuple[Any, str | None]:
    """The column pair that splits this line, without it when a value can be read back from a small group (D154)."""
    seen = {facts.action(i.spec, c) for text in (line.input_value, line.input_where) if text for c in _columns(text)}
    seen |= {facts.action(spec, c) for c in _columns(line.table_value)}
    if "hide" in seen:
        raise _Hidden("it uses a column that can have sensitive values, so its numbers are not shown.")
    if "mask" in seen and (line.input_where or not all(_all_rows(v) for v in (line.input_value, line.table_value))):
        raise _Hidden("it uses a column that can have sensitive values, and the number can be the value of one row. Such a "
                      "column can only have a SUM or a COUNT over all rows, with no condition.")
    if line.by is None:
        return None, None
    if "mask" in seen or {facts.action(i.spec, line.by.input), facts.action(spec, line.by.table)} != {"keep"}:
        return None, f"Line {line.name} uses a column that can have sensitive values, so there is one total for all rows."
    return line.by, None


PLAIN = (exp.Sum, exp.Count, exp.Column, exp.Identifier, exp.Literal, exp.Star, exp.Paren, exp.Add, exp.Sub, exp.Mul, exp.Div,
         exp.Neg, exp.Coalesce)


def _all_rows(value: str) -> bool:
    """A SUM or a COUNT with only plain arithmetic in it, so no part of it can choose one row."""
    return all(isinstance(n, PLAIN) for n in _parsed(value).walk())


def _same(a: Number, b: Number, tolerance: float) -> bool:
    """Floating point numbers are added with small errors, which grow with the size of the total."""
    noise = max(Decimal("0.000001"), max(abs(a[0]), abs(b[0])) * Decimal("1e-12")) if a[1] or b[1] else Decimal(0)
    return abs(a[0] - b[0]) <= Decimal(str(tolerance)) + noise


def _lines(line: CheckLine, ref: str, a: Values, b: Values) -> list[dict[str, Any]]:
    out = []
    for group in sorted({*a, *b}, key=lambda g: g or ""):
        name = (a.get(group) or b[group])[0]
        left, right = (side.get(group, (None, None))[1] or (Decimal(0), False) for side in (a, b))
        x, y = left[0], right[0]
        places = max(0, *(-int(v.as_tuple().exponent) for v in (x, y)))
        out.append({"line": line.name, "group": name, "source": f"{x:.{places}f}", "target": f"{y:.{places}f}",
                    "difference": f"{y - x:.{places}f}",
                    "word": SAME if _same(left, right, line.tolerance) else DIFFERENT,
                    "input": ref, "source_sql": line.input_value + (f"\nWHERE {line.input_where}" if line.input_where else ""),
                    "target_sql": line.table_value, "tolerance": line.tolerance})
    return out


# Reading ------------------------------------------------------------------------------------------------------------

def _parsed(text: str) -> exp.Expression:
    return sqlglot.parse_one(model_steps.to_duckdb_params(text), read="duckdb")


def _columns(text: str | None) -> list[str]:
    return list(dict.fromkeys(c.name.lower() for c in _parsed(text).find_all(exp.Column))) if text else []


class _Rows:
    """The rows of one table, a few columns at a time, for the SQL of a line."""

    def __init__(self, settings: Settings, table: Any, layer: str, alias: str, *, spec: ObjectSpec | None = None,
                 history: bool = False, where: str | None = None, params: dict[str, Any] | None = None,
                 save: int | None = None, written_since: datetime | None = None):
        self.settings, self.table, self.alias, self.spec, self.history = settings, table, alias, spec, history
        self.where, self.params, self.save, self.written_since = where, params or {}, save, written_since
        self.stored = {new: old for old, new in
                       standard_columns.arranged(settings, layer, [f.name for f in table.schema().fields])}
        self.blank: dict[str, pa.DataType] = {}  # columns of the spec that no load has brought yet (D158)
        self.versions = model_history.keeps(table.properties)
        if self.versions:  # a model that keeps history (D214)
            new = model_history.renamed(settings, self.stored)
            self.stored = {new.get(n, n): old for n, old in self.stored.items()}
        self.names = list(self.stored)
        if self.versions and not history:
            hidden = model_history.hidden(settings, self.names, table.properties)
            self.names = [n for n in self.names if n not in hidden]
        if spec is not None:
            self.blank = {c.name: arrow_type(c.type) for c in spec.in_datalake().columns if c.name not in self.stored}
            left_out = {c.name for c in spec.columns if c.staging_only}
            if history:
                self.names = [n for n in self.stored if n not in left_out] + list(self.blank)
            else:
                self.names = [*(c.name for c in spec.in_datalake().columns), settings.col("batch_id"),
                              settings.col("load_timestamp")]

    @classmethod
    def of_input(cls, settings: Settings, i: _Input, params: dict[str, Any], save: int | None) -> "_Rows":
        spec = i.spec if isinstance(i.spec, ObjectSpec) else None
        return cls(settings, i.table, i.layer, i.inp.alias, spec=spec, history=i.inp.read == "history",
                   where=(i.inp.filter or "").strip() or None, params=params, save=save)

    def _batches(self, columns: list[str]) -> pa.RecordBatchReader:
        from pyiceberg.expressions import AlwaysTrue, EqualTo, GreaterThanOrEqual, IsNull, Or

        where: Any = AlwaysTrue()
        current = self.settings.scd2("is_current")
        if (self.spec is not None or self.versions) and not self.history and current in self.stored:
            flag = self.stored[current]
            where = Or(EqualTo(flag, self.settings.scd2_flags["current"]), IsNull(flag))
        if self.written_since is not None and "created_ts" in self.stored:
            where = GreaterThanOrEqual("created_ts", modelling._ms(self.written_since).isoformat())  # noqa: SLF001
        real = [c for c in columns if c in self.stored] or [next(iter(self.stored))]
        scan = self.table.scan(row_filter=where, selected_fields=tuple(self.stored[c] for c in real), snapshot_id=self.save)
        reader = scan.to_arrow_batch_reader()
        kept = [reader.schema.get_field_index(self.stored[c]) for c in real]
        blank = [c for c in columns if c not in self.stored]
        schema = pa.schema([*(pa.field(c, reader.schema.field(n).type) for c, n in zip(real, kept)),
                            *(pa.field(c, self.blank[c]) for c in blank)])

        def rows() -> Iterator[pa.RecordBatch]:
            for b in reader:
                yield pa.RecordBatch.from_arrays(
                    [*(b.column(n) for n in kept), *(pa.nulls(b.num_rows, self.blank[c]) for c in blank)], schema=schema)

        return pa.RecordBatchReader.from_batches(schema, rows())

    def _unflagged(self) -> bool:
        """Whether the datalake has rows without the flag of the current row: it keeps, or kept, every landed row."""
        from pyiceberg.expressions import IsNull

        flag = self.stored.get(self.settings.scd2("is_current"))
        if flag is None:
            return True
        found = self.table.scan(row_filter=IsNull(flag), selected_fields=(flag,), snapshot_id=self.save, limit=1)
        return found.to_arrow().num_rows > 0

    def _text_of(self, column: str) -> str:
        """The SQL for a value as text. A whole number is written the same way when its type has decimal places."""
        text, stored = f"CAST({modelling._q(column)} AS VARCHAR)", self.stored.get(column, column)  # noqa: SLF001
        kind = next((f.field_type for f in self.table.schema().fields if f.name == stored), None)
        return f"regexp_replace({text}, '\\.?0+$', '')" if getattr(kind, "scale", 0) else text

    def need(self, columns: list[str]) -> list[str]:
        """The names as the table has them. A wrong name is never taken for a column with sensitive values."""
        lower = {n.lower(): n for n in self.names}
        missing = [c for c in dict.fromkeys(columns) if c.lower() not in lower]
        if missing:
            raise CannotCheck(f"{self.alias} has no column {', '.join(missing)}. Its columns are "
                              f"{', '.join(self.names[:40])}{' and more' if len(self.names) > 40 else ''}.")
        return list(dict.fromkeys(lower[c.lower()] for c in columns))

    def _run(self, select: str, needed: list[str], tail: str = "") -> list[tuple]:
        """A SELECT over the rows. `needed` names the columns its parts read."""
        columns = self.need([*needed, *_columns(self.where)])
        latest = ""
        if self.spec is not None and not self.history and self._unflagged():
            # A row that no flag marks as current or not: a model reads the latest row of each key.
            when, keys = self.settings.col("load_timestamp"), list(self.spec.key)
            latest = (f" QUALIFY row_number() OVER (PARTITION BY {', '.join(map(modelling._q, keys))} "  # noqa: SLF001
                      f"ORDER BY {modelling._q(when)} DESC) = 1")  # noqa: SLF001
            columns = list(dict.fromkeys([*columns, *keys, when]))
        inner = f"SELECT * FROM __rows{latest}"
        if self.where:
            inner = f"SELECT * FROM ({inner}) WHERE ({self.where})"
        sql, bound = model_steps.bind(f"{select} FROM ({inner}) AS {modelling._q(self.alias)}{tail}", self.params)  # noqa: SLF001
        try:
            modelling.check_select(sql)
        except modelling.ModelError as exc:  # a comment at the end of a line, for example
            _log.warning("day check: a line could not be read on %s: %s", self.alias, exc)
            raise CannotCheck(f"Its SQL does not run on {self.alias}. See App logs for the error.") from exc
        con = modelling._connect()  # noqa: SLF001 - one DuckDB set-up for every model query
        try:
            con.register("__rows", self._batches(columns))
            modelling._lock(con)  # noqa: SLF001
            return con.execute(sql, bound or None).fetchall()
        except modelling._duckdb().Error as exc:  # noqa: SLF001 - the message can hold a value of a row
            _log.warning("day check: a line did not run on %s: %s", self.alias, exc)
            raise CannotCheck(f"Its SQL does not run on {self.alias}. See App logs for the error.") from exc
        finally:
            con.close()

    def values(self, value: str, where: str | None, by: str | None) -> Values:
        """The number of a line: one, or one for each value of `by`."""
        split = self._text_of(by) if by else "NULL"
        # Capital letters and accents do not make a new value, as in the check of the datalake.
        select = f"SELECT strip_accents(lower({split})), min({split}), ({value})" if by else f"SELECT NULL, NULL, ({value})"
        tail = (f" WHERE ({where})" if where else "") + (f" GROUP BY 1 LIMIT {day_check.MAX_GROUPS + 1}" if by else "")
        needed = [*_columns(value), *_columns(where), *([by] if by else [])]
        return {(g if g is not None else BLANK) if by else None: ((name if name is not None else BLANK) if by else None,
                                                                 _number(v))
                for g, name, v in self._run(select, needed, tail)}

    def codes(self, subject: str) -> list[str] | None:
        """The values of a code column, in order. None when it has too many to be one."""
        text = f"CAST({subject} AS VARCHAR)"
        rows = self._run(f"SELECT DISTINCT {text}", _columns(subject),
                         f" WHERE {text} IS NOT NULL ORDER BY 1 LIMIT {MAX_CODES + 1}")
        return [r[0] for r in rows] if len(rows) <= MAX_CODES else None


def _number(value: Any) -> Number | None:
    if value is None:
        return None
    if isinstance(value, float) and math.isfinite(value):
        return Decimal(str(round(value, 6))), True
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise CannotCheck("Both sides must give a number, such as SUM(amount) or COUNT(*).")
    return Decimal(value), False


# The proposal ---------------------------------------------------------------------------------------------------------

def propose(settings: Settings, data: dict[str, Any]) -> dict[str, Any]:
    """Lines for a model, saved or not: its rows when it has one for each input row, and each amount that comes from one
    input. `codes` names each value in the SQL that the data does not have, because copying it would hide a mistake."""
    from pydantic import ValidationError

    try:
        spec = ModelSpec.model_validate({**data, "day_check": None})
    except ValidationError as exc:
        raise modelling.ModelError("; ".join(e["message"] for e in modelling.validation_errors(exc))) from exc
    bare = spec.model_copy(update={"inputs": [i.model_copy(update={"filter": None}) for i in spec.inputs]})
    facts = _Facts(settings)
    relation, problem = facts.relation(bare, True)
    if relation is None:
        raise modelling.ModelError(f"PRISM cannot propose lines. {problem}")
    engine = _engine(settings, spec)
    ctx = _Proposal(settings, spec, relation, _inputs(settings, spec, engine), facts, _keeps_other_rows(facts, spec))
    lines, left_out = ctx.rows_line(), []
    for column in modelling.target_columns(settings, spec):
        if not column.type.startswith(("decimal", "double")) or column.name not in relation.columns:
            continue
        found = ctx.amount(column.name)
        if isinstance(found, str):
            left_out.append({"column": column.name, "reason": found})
        elif found:
            lines.append(found)
    return {"lines": lines, "left_out": left_out}


def _engine(settings: Settings, spec: ModelSpec) -> str:
    runs = modelling._runs(settings, spec.domain, spec.model)  # noqa: SLF001
    return next((r["engine"] for r in runs if r.get("engine")), None) or catalog.resolve_engine(settings)


@dataclass
class _Proposal:
    settings: Settings
    spec: ModelSpec
    relation: Any
    inputs: dict[str, _Input]
    facts: _Facts
    other_rows: bool  # the table has rows of earlier runs

    def rows_line(self) -> list[dict[str, Any]]:
        """One row of the model for each row of an input: its key is the key of that input, copied."""
        copied = [self.relation.columns[k] for k in self.spec.key if k in self.relation.columns]
        leaves = [next(iter(t.sources.items())) for t in copied if len(t.sources) == 1]
        if len(leaves) != len(self.spec.key) or any(kind != "copy" for _, kind in leaves):
            return []
        aliases = {leaf[0] for leaf, _ in leaves}
        alias = aliases.pop()
        if aliases or {leaf[1] for leaf, _ in leaves} != set(self.inputs[alias].spec.key) \
                or self.inputs[alias].inp.read == "history":
            return []
        return [self._line("rows", alias, "COUNT(*)", "COUNT(*)", [])]

    def amount(self, name: str) -> dict[str, Any] | str | None:
        """A line for one amount column, or why there is none. None for a column that no input gives."""
        t = self.relation.columns[name]
        aliases = {alias for alias, _ in t.sources}
        if t.unknown or not aliases:
            return t.unknown
        if len(aliases) > 1:
            return "It comes from more than one input."
        if t.formula is None:
            return "PRISM cannot write it as one amount of an input."
        node = _parsed(t.formula)
        if node.find(exp.AggFunc):
            whole = node
            while isinstance(whole, (exp.Paren, exp.Cast)):
                whole = whole.this
            total = whole.this if isinstance(whole, exp.Filter) else whole
            if not isinstance(total, exp.Sum) or isinstance(total.this, exp.Distinct):
                return "It is not a plain total, so its values cannot be added up."
            if whole is not node and self._places(node) < self._places(whole):
                return "Each of its values is rounded, so their total is not the total of the input."
            node = whole
        else:
            node = exp.Sum(this=node)
        alias = aliases.pop()
        codes, notes = self._codes(node, self.inputs[alias])
        if t.joined:
            notes.insert(0, "This amount comes in through a join. A row that joins to many rows is counted more than once.")
        found = self._line(name, alias, sql_text(node), f"SUM({exp.column(name).sql('duckdb')})", notes, codes)
        if node.find(exp.Div):
            found["line"]["tolerance"] = 0.01
            found["notes"].append("A division rounds each row, so the totals can be a little apart. The line allows 0.01.")
        return found

    def _places(self, node: exp.Expression) -> float:
        """The decimal places of a value, from the types of the input columns. A floating point number has no limit."""
        con = modelling._connect()  # noqa: SLF001
        try:
            for i in self.spec.inputs:
                con.register(i.alias, modelling._input_schema(self.settings, self.spec.domain, i).empty_table())  # noqa: SLF001
            sql, bound = model_steps.bind(f"SELECT {sql_text(node)} FROM {', '.join(i.alias for i in self.spec.inputs)}",
                                          model_steps.resolve_params(self.spec))
            modelling._lock(con)  # noqa: SLF001
            kind = con.execute(sql, bound or None).description[0][1]
        finally:
            con.close()
        found = re.fullmatch(r"DECIMAL\(\d+,\s*(\d+)\)", str(kind))
        return int(found[1]) if found else 0 if "INT" in str(kind) else math.inf

    def _line(self, name: str, alias: str, source: str, table: str, notes: list[str],
              codes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {"line": {"name": name, "input": alias, "input_value": source, "table_value": table},
                "codes": codes or [], "notes": [*self._left_out_rows(alias), *notes]}

    def _left_out_rows(self, alias: str) -> list[str]:
        """What in the SQL can leave rows of this input out: the person says whether that is on purpose."""
        texts = [text for (kind, text), leaves in self.relation.conditions.items()
                 if kind == "filter" or kind == "order" and not self._keeps_each_key(text, leaves)]
        notes = [OTHER_ROWS] if self.other_rows else []
        if len(texts) == 1:
            notes.append(f"The model does not use all rows as they are: {texts[0]}. If that is on purpose, name the rows that "
                         "stay.")
        elif texts:
            notes.append(f"The model does not use all rows as they are: {'; '.join(texts)}. Check which of these are for this "
                         "line, and name the rows that stay.")
        if _inner_join(self.spec):
            notes.append("The model has an inner join, and that can leave rows out. If that is on purpose, name the rows "
                         "that stay.")
        return notes

    def _keeps_each_key(self, text: str, leaves: tuple[tuple[str, str], ...]) -> bool:
        """The first row of each key of the input: a table with one row for each key loses nothing."""
        window = _parsed(text).find(exp.Window)
        if window is None or not isinstance(window.this, (exp.RowNumber, exp.Rank, exp.DenseRank)):
            return False
        by = {e.name for e in window.args.get("partition_by") or [] if isinstance(e, exp.Column)}
        return all(self.inputs[a].inp.read != "history" and set(self.inputs[a].spec.key) <= by for a, _ in leaves)

    def _codes(self, node: exp.Expression, i: _Input) -> tuple[list[dict[str, Any]], list[str]]:
        """Each text value that the SQL looks for and the data does not have. When only one value can be meant, the line
        gets that one. Changes `node`."""
        wanted = list(_looked_for(node))
        if not wanted:
            return [], []
        if i.table is None:
            return [], [f"{i.inp.ref} has no load yet, so PRISM did not compare the values in this line with the data."]
        rows = _Rows.of_input(self.settings, i, model_steps.resolve_params(self.spec), None)
        out, notes, known = [], [], {}
        for subject, literal in wanted:
            text = sql_text(subject)
            columns = _columns(text)
            if any(self.facts.action(i.spec, c) != "keep" for c in columns):
                notes.append(f"{', '.join(columns)} holds sensitive values, so PRISM did not look at them. Check the "
                             "values in this line.")
                continue
            if text not in known:
                try:
                    known[text] = rows.codes(text)
                except CannotCheck as exc:
                    known[text] = None
                    notes.append(f"PRISM could not read the values of {', '.join(columns)}. {exc}")
            found, value = known[text], literal.name
            if not found or value in found:
                continue
            used = _meant(value, found, {n.name for s, n in wanted if sql_text(s) == text})
            if used:
                literal.replace(exp.Literal.string(used))
            entry = {"column": subject.name if isinstance(subject, exp.Column) else text, "value": value, "found": found,
                     "used": used}
            if entry not in out:
                out.append(entry)
        return out, list(dict.fromkeys(notes))


def _looked_for(node: exp.Expression) -> Iterator[tuple[exp.Expression, exp.Literal]]:
    """(what is compared, the text value) of each comparison: a = 'x', a IN ('x', 'y'), CASE a WHEN 'x'."""
    def text(n: Any) -> bool:
        return isinstance(n, exp.Literal) and n.is_string

    for n in list(node.find_all(exp.EQ, exp.NEQ, exp.In, exp.Case)):
        if isinstance(n, (exp.EQ, exp.NEQ)):
            pairs = [(n.this, n.expression), (n.expression, n.this)]
        elif isinstance(n, exp.In):
            pairs = [(n.this, e) for e in n.expressions]
        else:
            pairs = [(n.this, i.this) for i in n.args.get("ifs") or []] if n.this else []
        yield from ((subject, value) for subject, value in pairs
                    if text(value) and subject.find(exp.Column) and not subject.find(exp.AggFunc))


def _meant(value: str, found: list[str], in_sql: set[str]) -> str | None:
    """The one value of the data that this one can stand for: R for refund. None when it is not clear."""
    v = value.casefold()
    close = [f for f in found if f not in in_sql and v and f.casefold().startswith(v)]
    return close[0] if len(close) == 1 and close[0] else None


def _inner_join(spec: ModelSpec) -> bool:
    if spec.build.mode == "mapping" and spec.build.mapping is not None:
        return any(j.how == "inner" for j in spec.build.mapping.joins)
    texts = []
    if spec.build.mode == "steps":
        used = model_steps.used_steps(spec)
        for st in spec.build.steps:
            if st.name in used and st.type == "join" and any(j.how == "inner" for j in st.joins):
                return True
            if st.name in used and st.type == "sql":
                texts.append(st.sql)
    else:
        texts.append(model_sql(spec))
    return any((j.side or "").upper() not in ("LEFT", "FULL") or (j.kind or "").upper() in ("SEMI", "ANTI")
               for text in texts for j in _parsed(text).find_all(exp.Join))


# The page ----------------------------------------------------------------------------------------------------------

def models(settings: Settings, domain: str) -> list[ModelSpec]:
    """The models on the page, base first: published ones, and drafts that ran. A run builds the saved draft, so the
    check reads the same spec as a run."""
    out = []
    for name in modelling.model_names(settings, domain):
        try:
            p = modelling._paths(settings, domain, name)  # noqa: SLF001
            if modelling._published(p) or modelling._runs(settings, domain, name):  # noqa: SLF001
                out.append(modelling.load_model(settings, domain, name)[0])
        except Exception as exc:  # noqa: BLE001 - one unreadable model must not stop the check (D72)
            _log.warning("model %s.%s is not in the end of day check: %s", domain, name, exc)
    return sorted(out, key=lambda m: (lineage.LAYERS.index(m.layer), m.model))


def is_live(settings: Settings, spec: ModelSpec) -> bool:
    """False when the model was deleted or moved to another layer while its check ran."""
    try:
        return modelling.load_model(settings, spec.domain, spec.model)[0].layer == spec.layer
    except catalog.NotFound:
        return False
