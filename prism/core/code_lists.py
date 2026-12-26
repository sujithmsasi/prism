"""Lists of codes for a domain (D218): the standard value, its meaning, and the source codes of each source system.

A model names a list and one of its columns. PRISM then puts a join to the values of the list around the SQL of the model, so
every engine, a live mart and a job in AWS run the same text. It is never a CASE: 300 codes over 1 crore rows took 73 to 80
seconds as a CASE and 2 seconds as a join.

A list is a spec: `specs/<domain>/codes/<name>.yaml` in the repo, or a draft and a published copy in this workspace. A model runs
with the published list only.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from prism.core import asset_locks, catalog
from prism.core.config import Settings
from prism.core.model_spec import CodeColumn, ModelSpec
from prism.core.spec_io import safe_load
from prism.core.surrogate_keys import LinkError, _q, _result, _rows, fits
from prism.core.xlsx import Sheet, SheetError, read_first_sheet, workbook

MOST = 2000  # codes, or values, in one list
SHOWN = 10  # unknown codes named in a warning
LONGEST = {"code": 200, "value": 200, "meaning": 1000}
FOLDER = "codes"
_pinned: ContextVar[dict[Any, CodeList] | None] = ContextVar("code_lists_pinned", default=None)
_NAME = re.compile(r"[a-z][a-z0-9_]*\Z")
HARD_SPACE = "\u00a0"  # a web page or Excel puts it into a copied text, and nobody sees it
_BAD = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")


class CodeListError(LinkError):
    """A list of codes that cannot be saved or used. The message is safe to show."""


class Unreadable(CodeListError):
    """A file of a list that somebody wrote by hand, with a mistake."""


# The spec -----------------------------------------------------------------------------------------------------------

def _clean(text: Any, what: str) -> str:
    if text is not None and (isinstance(text, bool) or not isinstance(text, (str, int))):  # NO or 1.0 in a file without quotes
        raise ValueError(f"The {what} {text} is not written as text. Put it in quotes")
    out = "" if text is None else str(text).replace(HARD_SPACE, " ").strip(" ")
    if not out:
        raise ValueError(f"A {what} is blank. Write it, or remove the row")
    if len(out) > LONGEST[what]:
        raise ValueError(f"The {what} {out[:40]}… is too long. It can have up to {LONGEST[what]} characters")
    if _BAD.search(out):
        raise ValueError(f"The {what} {_BAD.sub(' ', out)[:40]} has a line break or another sign that cannot be seen. Remove it")
    if "${" in out:  # Spark would look for a variable of that name
        raise ValueError(f"The {what} {out[:40]} has the signs ${{, and Spark reads them as a variable. PRISM cannot use it")
    return out


class CodeValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(description="The standard value, for example refund")
    meaning: str = Field(description="What it means, in plain words")
    codes: dict[str, list[str]] = Field({}, description="Source system: the codes it uses for this value")

    @field_validator("value", mode="before")
    @classmethod
    def _value(cls, v: Any) -> str:
        return _clean(v, "value")

    @field_validator("meaning", mode="before")
    @classmethod
    def _meaning(cls, v: Any) -> str:
        return _clean(v, "meaning") if v not in (None, "") else ""

    @field_validator("codes", mode="before")
    @classmethod
    def _codes(cls, v: Any) -> dict[str, list[str]]:
        out = {}
        if not isinstance(v or {}, dict):
            raise ValueError("Write the codes for each source system, for example aps: [R, RF]")
        for system, codes in (v or {}).items():
            if not _NAME.match(str(system)):
                raise ValueError(f"The source system {system} must have only small letters, numbers and _, and start with a letter")
            if not isinstance(codes or [], list):
                raise ValueError(f"The codes of {system} must be a list, for example {system}: [R, RF]")
            out[system] = [_clean(c, "code") for c in codes or []]
        return {s: c for s, c in out.items() if c}

    @model_validator(mode="after")
    def _has_a_meaning(self) -> CodeValue:
        if not self.meaning:
            raise ValueError(f"The standard value {self.value} has no meaning. Write what it means")
        return self


class CodeList(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    spec_version: int = 1
    domain: str
    name: str = Field(alias="list")
    description: str | None = None
    values: list[CodeValue] = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not _NAME.match(v):
            raise ValueError("The name of a code list must have only small letters, numbers and _, and start with a letter")
        return v

    @model_validator(mode="after")
    def _once(self) -> CodeList:
        values = [v.value for v in self.values]
        if twice := _twice(values):
            raise ValueError(f"The standard value {twice} is in the list two times. Put its codes in one row")
        for system in self.systems:
            if twice := _twice(c for v in self.values for c in v.codes.get(system, [])):
                raise ValueError(f"The code {twice} of {system} is in the list two times. One code can have only one meaning")
        n = max(len(values), sum(len(c) for v in self.values for c in v.codes.values()))
        if n > MOST:
            raise ValueError(f"This list has {n:,} codes. A list can have up to {MOST:,}. Load a larger one as a table, and join "
                             "to it in the model")
        return self

    @property
    def systems(self) -> list[str]:
        return sorted({s for v in self.values for s in v.codes})

    def pairs(self, system: str, gives: str = "value") -> list[tuple[str, str]]:
        """(source code, what a row gets), sorted, so that another order in the file is no change."""
        return sorted((c, getattr(v, gives)) for v in self.values for c in v.codes.get(system, []))


def _twice(items: Iterable[str]) -> str | None:
    seen: set[str] = set()
    for i in items:
        if i in seen:
            return i
        seen.add(i)
    return None


def validation_errors(exc: ValidationError) -> list[dict[str, str]]:
    """Each message says by itself what it is about, so none names a field."""
    return [{"path": "spec", "message": e["msg"].removeprefix("Value error, ")}
            for e in exc.errors()]


def dump(spec: CodeList) -> str:
    data = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
    for v in data["values"]:
        if not v["codes"]:
            del v["codes"]
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


# The files ----------------------------------------------------------------------------------------------------------

def _local_dir(settings: Settings, domain: str) -> Path:
    return settings.warehouse / "_prism" / "code_lists" / domain


def _paths(settings: Settings, domain: str, name: str) -> dict[str, Path]:
    if not _NAME.match(name):
        raise catalog.NotFound(f"code list {name} not found")
    local = _local_dir(settings, domain) / name
    return {"draft": local / "draft.yaml", "published": local / "published.yaml", "versions": local / "versions.jsonl",
            "baseline": settings.specs / domain / FOLDER / f"{name}.yaml"}


@lru_cache(maxsize=64)
def _parsed(path: Path, stamp: tuple[int, int]) -> CodeList:
    return CodeList.model_validate(safe_load(path.read_text(encoding="utf-8")))


def _read(path: Path) -> CodeList:
    at = path.stat()
    return _parsed(path, (at.st_mtime_ns, at.st_size))


def names(settings: Settings, domain: str) -> list[str]:
    found = {p.stem for p in (settings.specs / domain / FOLDER).glob("*.yaml")}
    local = _local_dir(settings, domain)
    if local.exists():
        found |= {p.name for p in local.iterdir() if (p / "draft.yaml").exists() or (p / "published.yaml").exists()}
    return sorted(n for n in found if _NAME.match(n))


def load(settings: Settings, domain: str, name: str, *, draft: bool) -> tuple[CodeList, str]:
    """The list and what it is: draft, published or baseline (the copy in the repo)."""
    p = _paths(settings, domain, name)
    for status in (["draft"] if draft else []) + ["published", "baseline"]:
        if p[status].exists():
            try:
                return _read(p[status]), status
            except (ValidationError, yaml.YAMLError) as exc:
                raise Unreadable(f"PRISM cannot read the code list {name}. {_first(exc)}") from exc
    raise catalog.NotFound(f"{domain} has no code list {name}")


def published(settings: Settings, domain: str, name: str) -> CodeList:
    """The list that a model runs with. Inside `as_now` it is the one that the first read found."""
    pinned = _pinned.get()
    if pinned is None:
        return _published(settings, domain, name)
    key = (settings.warehouse, domain, name)
    if key not in pinned:
        pinned[key] = _published(settings, domain, name)
    return pinned[key]


@contextmanager
def as_now() -> Iterator[None]:
    """One run reads each list one time. Else a publish in the middle of it could give rows of the old list with the print of the
    new one, and the next run would take the difference for a change at the source."""
    if _pinned.get() is not None:
        yield
        return
    token = _pinned.set({})
    try:
        yield
    finally:
        _pinned.reset(token)


def _published(settings: Settings, domain: str, name: str) -> CodeList:
    try:
        return load(settings, domain, name, draft=False)[0]
    except catalog.NotFound:
        pass
    if name in names(settings, domain):
        raise CodeListError(f"The code list {name} is not published yet. Publish it on the Code lists page first")
    raise CodeListError(f"{domain} has no code list {name}. Make it on the Code lists page, or remove it from this model")


def stamps(settings: Settings, spec: ModelSpec, only: str | None = None) -> list[dict[str, Any]]:
    """Which copy of each list a job of this model has: the version, None for one that came with the repository, and a digest of the
    values that the model takes from it."""
    out = []
    for name in dict.fromkeys(use.list for use in spec.codes if only in (None, use.list)):
        made = _versions(_paths(settings, spec.domain, name)["versions"])
        taken = [[use.system, _values(settings, spec, use)] for use in spec.codes if use.list == name]
        out.append({"list": name, "version": made[-1]["version"] if made else None,
                    "digest": "sha256:" + hashlib.sha256(json.dumps(taken).encode()).hexdigest()})
    return out


# The page -----------------------------------------------------------------------------------------------------------

def users(settings: Settings, domain: str, name: str) -> list[dict[str, Any]]:
    """The models that use a list, in their draft or in their published version."""
    from prism.core import modelling  # it imports this module

    out = []
    for model in modelling.model_names(settings, domain):
        found: dict[str, dict[str, Any]] = {}
        for draft in (True, False):
            try:
                spec, _ = modelling.load_model(settings, domain, model, prefer_draft=draft)
            except (catalog.NotFound, ValueError):  # one that cannot be read must not stop the page
                continue
            for use in spec.codes:
                if use.list == name:
                    found[use.column] = {"column": use.column, "system": use.system}
                    last = spec
        if found:
            out.append({"model": model, "layer": last.layer, "columns": list(found.values()),
                        "checks_changed_rows": bool(last.load and last.load.rebuild == "changed")})
    return out


def difference(old: CodeList | None, new: CodeList) -> dict[str, list[dict[str, str]]]:
    """What a publish changes for the rows of a model: codes that are new, gone, or get another value or meaning."""
    def flat(spec: CodeList | None) -> dict[tuple[str, str], tuple[str, str]]:
        return {(s, c): (v.value, v.meaning) for v in (spec.values if spec else []) for s, codes in v.codes.items() for c in codes}

    before, after = flat(old), flat(new)

    def row(k: tuple[str, str], **more: str) -> dict[str, str]:
        return {"system": k[0], "code": k[1], **more}

    return {"new": [row(k, value=after[k][0]) for k in sorted(after.keys() - before.keys())],
            "gone": [row(k, value=before[k][0]) for k in sorted(before.keys() - after.keys())],
            "changed": [row(k, value=after[k][0], before=before[k][0]) for k in sorted(before.keys() & after.keys())
                        if before[k] != after[k]]}


def _versions(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.exists() else []


def _brief(spec: CodeList, status: str) -> dict[str, Any]:
    return {"list": spec.name, "description": spec.description, "status": "draft" if status == "draft" else "published",
            "values": len(spec.values), "systems": spec.systems,
            "codes": sum(len(c) for v in spec.values for c in v.codes.values())}


def overview(settings: Settings, domain: str) -> list[dict[str, Any]]:
    """Every list of a domain. `published` has the systems of the published copy, None when there is none yet."""
    catalog.load_domain(settings, domain)
    out = []
    for name in names(settings, domain):
        try:
            brief = _brief(*load(settings, domain, name, draft=True))
            try:
                brief["published"] = load(settings, domain, name, draft=False)[0].systems
            except catalog.NotFound:
                brief["published"] = None
        except Unreadable as exc:
            brief = {"list": name, "description": None, "status": "unreadable", "values": 0, "systems": [], "codes": 0,
                     "published": None, "problem": str(exc)}
        out.append(brief)
    return out


def _first(exc: Exception) -> str:
    return validation_errors(exc)[0]["message"] if isinstance(exc, ValidationError) else str(exc)


def detail(settings: Settings, domain: str, name: str) -> dict[str, Any]:
    spec, status = load(settings, domain, name, draft=True)
    p = _paths(settings, domain, name)
    out = {**_brief(spec, status), "spec": spec.model_dump(mode="json", by_alias=True), "versions": _versions(p["versions"]),
           "used_by": users(settings, domain, name), "in_repo": p["baseline"].exists(), "difference": None, "missing": [],
           "has_published": p["published"].exists() or p["baseline"].exists()}
    if status == "draft":
        old = load(settings, domain, name, draft=False)[0] if out["has_published"] else None
        out |= {"difference": difference(old, spec), "missing": _without_codes(spec, out["used_by"])}
    return out


def _without_codes(spec: CodeList, used_by: list[dict[str, Any]]) -> list[str]:
    """Models that read a source system for which this list has no codes."""
    return [f"{u['model']} uses the codes of {c['system']}" for u in used_by for c in u["columns"] if c["system"] not in spec.systems]


def _guard(settings: Settings, domain: str, name: str, action: str) -> dict[str, Path]:
    p = _paths(settings, domain, name)
    asset_locks.guard(settings, "code_list", domain, name, published=p["published"].exists() or p["baseline"].exists(),
                      action=action)
    return p


def save(settings: Settings, domain: str, name: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Save a draft. The published list, and so every model, stays as it is."""
    catalog.load_domain(settings, domain)
    spec = CodeList.model_validate({**data, "domain": domain, "list": name})
    path = _guard(settings, domain, name, "save")["draft"]
    _write(path, dump(spec))
    return detail(settings, domain, name)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".tmp")
    fresh.write_text(text, encoding="utf-8")
    fresh.replace(path)


def publish(settings: Settings, domain: str, name: str) -> dict[str, Any]:
    from prism.core import lifecycle  # it imports modelling, which imports this module

    p = _paths(settings, domain, name)
    if not p["draft"].exists():
        raise CodeListError(f"The code list {name} has no draft to publish")
    spec = _read(p["draft"])
    if missing := _without_codes(spec, users(settings, domain, name)):
        raise CodeListError(f"This list has no codes for a source system that a model reads: {'; '.join(missing)}. Add the codes, or "
                            "change the model first")
    _guard(settings, domain, name, "publish")
    entry = {"version": len(_versions(p["versions"])) + 1, "published_by": lifecycle.approver_name(),
             "published_at": datetime.now(UTC).isoformat(timespec="seconds")}
    _write(p["published"], dump(spec))
    with p["versions"].open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(entry) + "\n")
    p["draft"].unlink()
    asset_locks.done(settings, "code_list", domain, name, "published")
    return detail(settings, domain, name)


def discard(settings: Settings, domain: str, name: str) -> dict[str, Any] | None:
    """Drop the draft. None when the list was never published, so nothing is left."""
    p = _paths(settings, domain, name)
    if p["draft"].exists():
        _guard(settings, domain, name, "discard")
        p["draft"].unlink()
        asset_locks.done(settings, "code_list", domain, name, "draft discarded")
    try:
        return detail(settings, domain, name)
    except catalog.NotFound:
        return None


def delete(settings: Settings, domain: str, name: str) -> dict[str, Any]:
    load(settings, domain, name, draft=True)  # NotFound for an unknown list
    if used := [u["model"] for u in users(settings, domain, name)]:
        raise CodeListError(f"{', '.join(used)} still {'uses' if len(used) == 1 else 'use'} the code list {name}. Remove it there first")
    p = _guard(settings, domain, name, "delete")
    if p["baseline"].exists():
        raise CodeListError(f"The code list {name} is a file in the repository. Remove it there with a pull request")
    for part in ("draft", "published", "versions"):
        p[part].unlink(missing_ok=True)
    asset_locks.done(settings, "code_list", domain, name, "deleted")
    return {"list": name, "deleted": True}


# The Excel file: one row for each source code. A value without codes has one row, with the last two cells blank.

HEADINGS = ("Standard value", "Meaning", "Source system", "Source code")


def to_excel(settings: Settings, domain: str, name: str) -> bytes:
    spec = load(settings, domain, name, draft=True)[0]
    rows = [(v.value, v.meaning, system, code) for v in spec.values
            for system, code in ([(s, c) for s, codes in v.codes.items() for c in codes] or [("", "")])]
    return workbook([Sheet(name, HEADINGS, rows, (28, 60, 22, 22))])


def from_excel(data: bytes) -> dict[str, Any]:
    """The values in a file, for the page. Nothing is saved, and the page shows what is wrong with them."""
    try:
        rows = read_first_sheet(data)
    except SheetError as exc:
        raise CodeListError(str(exc)) from exc
    found = [h.lower() for h in rows[0][1]] if rows else []
    if missing := [h for h in HEADINGS if h.lower() not in found]:
        raise CodeListError(f"The first row of the first sheet must have the headings {', '.join(HEADINGS)}. It has no {', '.join(missing)}")
    at = [found.index(h.lower()) for h in HEADINGS]
    values: dict[str, dict[str, Any]] = {}
    for n, row in rows[1:]:
        value, meaning, system, code = (row[i] if i < len(row) else "" for i in at)
        if not any((value, meaning, system, code)):
            continue
        if not value:
            raise CodeListError(f"Row {n} has no standard value. Write it in each row")
        if bool(system) != bool(code):
            raise CodeListError(f"Row {n} has a source {'system without a code' if system else 'code without a source system'}")
        entry = values.setdefault(value, {"value": value, "meaning": meaning, "codes": {}})
        if meaning and entry["meaning"] and meaning != entry["meaning"]:
            raise CodeListError(f"Row {n} gives {value} another meaning than a row before it. Write one meaning for each value")
        entry["meaning"] = entry["meaning"] or meaning
        if code and code not in (codes := entry["codes"].setdefault(system.lower(), [])):
            codes.append(code)
    if not values:
        raise CodeListError("The first sheet has no rows below the headings")
    return {"values": list(values.values())}


# In a model ---------------------------------------------------------------------------------------------------------

def _values(settings: Settings, spec: ModelSpec, use: CodeColumn) -> list[tuple[str, str]]:
    found = published(settings, spec.domain, use.list)
    pairs = found.pairs(use.system, use.gives)
    if not pairs:
        has = f"It has codes for {', '.join(found.systems)}" if found.systems else "It has no source codes at all"
        raise CodeListError(f"The code list {use.list} has no codes for {use.system}. {has}")
    return pairs


def _text(alias: str, column: str) -> str:
    """The text of a code, cleaned as in `_clean`. The sign is named in TRIM, because without it DuckDB takes away more than Spark."""
    return f"TRIM(REPLACE(CAST({alias}.{_q(column)} AS VARCHAR), CHR(160), ' '), ' ')"


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def joined(settings: Settings, spec: ModelSpec, given: str) -> str:
    """The SQL of the model with the columns of its code lists. `given`: the SQL without them."""
    columns, joins = [], []
    for n, use in enumerate(spec.codes, 1):
        rows = ",\n  ".join(f"({_literal(c)}, {_literal(v)})" for c, v in _values(settings, spec, use))
        columns.append(f"c{n}.standard AS {use.column}")
        joins.append(f"LEFT JOIN (VALUES\n  {rows}\n) AS c{n}(code, standard) ON c{n}.code = {_text('q', use.from_column)}")
    return "SELECT q.*,\n  " + ",\n  ".join(columns) + f"\nFROM (\n{given}\n) AS q\n" + "\n".join(joins)


def traced(spec: ModelSpec, given: str) -> str:
    """The same columns for the lineage: each one comes from the column with the source code, by way of its list."""
    columns = [f"code_list({_literal(u.list)}, q.{_q(u.from_column)}) AS {u.column}" for u in spec.codes]
    return "SELECT q.*,\n  " + ",\n  ".join(columns) + f"\nFROM (\n{given}\n) AS q"


def check_columns(settings: Settings, spec: ModelSpec, types: Mapping[str, str]) -> None:
    """`types`: the columns that the SQL of the model gives. Raises CodeListError with what to correct."""
    for use in spec.codes:
        _values(settings, spec, use)
        if use.column in types:
            raise CodeListError(f"The SQL of this model already gives the column {use.column}, and PRISM adds it from the code list "
                                f"{use.list}. Leave it out of the SQL, or give the new column another name")
        if use.from_column not in types:
            raise CodeListError(f"The column {use.column} looks for the codes in {use.from_column}, and the SQL of this model gives no "
                                "such column")
        size = re.match(r"decimal\(\d+,\s*(\d+)\)", types[use.from_column])
        if not fits(types[use.from_column], "string") or (size and int(size[1]) > 6):
            raise CodeListError(f"The column {use.column} looks for the codes in {use.from_column}, which is {types[use.from_column]}. "
                                "Codes must be texts, dates or numbers with up to 6 places. Change the type of this column in the SQL")


def _unknown(use: CodeColumn) -> str:
    """The codes in the rows of a run that are not in their list, with their counts."""
    code = _text("o", use.from_column)
    return f"SELECT {code} AS code, COUNT(*) AS n FROM __out AS o WHERE o.{use.column} IS NULL AND {code} <> '' GROUP BY 1"


def sql_checks(spec: ModelSpec) -> list[dict[str, Any]]:
    """The same check for a job in AWS (D219). `examples` gives the codes that a person has to add."""
    return [{"name": f"{use.column}_codes", "on_failure": "warn",
             "sql": f"SELECT COALESCE(SUM(n), 0) AS failed_rows FROM ({_unknown(use)}) AS u",
             "examples": f"SELECT code, n FROM ({_unknown(use)}) AS u ORDER BY n DESC, code LIMIT {SHOWN}"} for use in spec.codes]


def tests(spec: ModelSpec, ask: Callable[[str], list[tuple]]) -> list[dict[str, Any]]:
    """The codes in the rows of this run that are not in their list, with their counts. `ask` runs SQL over `__out`."""
    out = []
    for use in spec.codes:
        unknown = _unknown(use)
        kinds, rows = ask(f"SELECT COUNT(*) AS kinds, COALESCE(SUM(n), 0) AS n FROM ({unknown}) AS u")[0]
        name, said = f"{use.column}_codes", f"every code is in the list {use.list}"
        if kinds:
            top = ask(f"SELECT code, n FROM ({unknown}) AS u ORDER BY n DESC, code LIMIT {SHOWN}")
            more = f" and {kinds - len(top)} more" if kinds > len(top) else ""
            said = (f"{_rows(int(rows), 'has', 'have')} a code that is not in the list {use.list} for {use.system}, so {use.column} is blank "
                    f"there: {', '.join(f'{c} ({int(n):,})' for c, n in top)}{more}. Add {'it' if kinds == 1 else 'them'} on the Code lists page")
        out.append(_result(name, "warned" if kinds else "passed", int(rows), said))
    return out
