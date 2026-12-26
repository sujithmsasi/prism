"""Shared test cases (D223): input files with the rows that must be in each table after each file.

The pack is a folder of plain files (`shared_cases/`), so any runtime can load the same files and compare. PRISM's
local engine writes the expected rows (`write_pack`), a person reviews the diff, and both engines are checked against
them (`check_case`). Nothing here knows about another runtime."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from prism.connectors.file_csv import land_file
from prism.core import case_rules, catalog
from prism.core.config import Settings
from prism.core.pipeline import run_file
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec, parse_object_spec

CONTRACT = "prism-shared-cases/v1"
INDEX = "index.json"
PACK = Path(__file__).resolve().parents[2] / "shared_cases"
START = datetime(2026, 11, 30, 6, tzinfo=timezone.utc)  # the first file of a case is loaded then, each next one a day later
SHOWN = 3  # rows named for each table that differs


class PackError(ValueError):
    """The pack cannot be read. The message names the file and what is wrong."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Step(_Model):
    """One file of a case, and what its load must give."""

    file: str
    now: datetime
    business_date: date
    status: str
    counts: dict[str, int]
    tables: dict[str, str]


class Case(_Model):
    contract: str
    name: str
    title: str
    rules: list[str]
    spec: str
    compare: dict[str, list[str]]
    steps: list[Step]


class IndexEntry(_Model):
    name: str
    title: str
    rules: list[str]
    digest: str


class Index(_Model):
    contract: str
    settings: dict[str, Any]
    cases: list[IndexEntry]


@dataclass
class Pack:
    folder: Path
    settings: dict[str, Any]
    cases: list[Case]
    digests: dict[str, str]


@dataclass
class CaseInput:
    """What a case is made of. `steps` names the files in the order they are loaded."""

    name: str
    title: str
    spec: ObjectSpec
    files: dict[str, bytes]
    steps: list[str]


@dataclass
class StepResult:
    status: str
    counts: dict[str, int]
    tables: dict[str, list[dict[str, Any]]]


# Reading -------------------------------------------------------------------------------------------------------------

def _read(path: Path, model):
    """A JSON file of the pack as its model."""
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PackError(f"{path} is not there. Write the shared test cases with: python -m prism cases write") from None
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "the file"
        raise PackError(f"{path}: {where}: {first['msg']}") from None


def read_index(folder: Path | None = None) -> Index:
    """Only the index of a pack: the rules and the digest of each case. A contract that is not this one stops with a
    message."""
    folder = folder or PACK
    index = _read(folder / INDEX, Index)
    if index.contract != CONTRACT:
        raise PackError(f"{folder / INDEX}: contract is {index.contract!r}, and this PRISM reads {CONTRACT!r}")
    return index


def read_pack(folder: Path | None = None) -> Pack:
    """The index and every case of a pack."""
    folder = folder or PACK
    index = read_index(folder)
    cases = [_read(folder / "cases" / entry.name / "case.json", Case) for entry in index.cases]
    return Pack(folder, index.settings, cases, {entry.name: entry.digest for entry in index.cases})


def expected_rows(folder: Path, case: Case, step: int, table: str) -> list[dict[str, Any]]:
    """The rows that must be in a table after a step. Steps count from 1."""
    path = folder / "cases" / case.name / case.steps[step - 1].tables[table]
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]


def digest_of(case_folder: Path) -> str:
    """One checksum for a case: the name and the bytes of each of its files. A release that passed a case names it."""
    names = sorted(p.relative_to(case_folder).as_posix() for p in case_folder.rglob("*") if p.is_file())
    total = hashlib.sha256()
    for name in names:  # sorted as text, so the order is the same on every system
        total.update(f"{name}\n{hashlib.sha256((case_folder / name).read_bytes()).hexdigest()}\n".encode())
    return total.hexdigest()


# Values as text ------------------------------------------------------------------------------------------------------

def as_text(value: Any) -> Any:
    """A table value in the one form the pack uses: a time in UTC with six decimals, a decimal without end zeros."""
    if isinstance(value, datetime):
        value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def row_line(row: dict[str, Any]) -> str:
    """One row as one line of JSON, the same bytes on every machine."""
    return json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _table_rows(engine, spec: ObjectSpec, table: str, columns: list[str]) -> list[dict[str, Any]]:
    """The compared columns of every row of a table, sorted. A table that no load has made yet has no rows."""
    if not engine.count(spec, table):
        return []
    rows = [{name: as_text(row.get(name)) for name in columns} for row in engine.read_table(spec, table)]
    return sorted(rows, key=row_line)


# Running -------------------------------------------------------------------------------------------------------------

def column_settings() -> dict[str, Any]:
    """The standard column names a pack is written with, in the shape of a job config's `settings`."""
    settings = Settings(root=Path("."), landing=Path("."), warehouse=Path("."), specs=Path("."))
    return {"landing_columns": dict(settings.landing_columns),
            "scd2": {"columns": dict(settings.scd2_columns), "flags": dict(settings.scd2_flags),
                     "open_end": settings.scd2_open_end.isoformat()}}


def _settings(block: dict[str, Any], work: Path, spark: dict[str, Any] | None) -> Settings:
    """Settings for one run of a case: its own folders, and the column names of the pack, not of this machine."""
    scd2 = block["scd2"]
    return Settings(root=work, landing=work / "landing", warehouse=work / "warehouse", specs=work / "specs",
                    landing_columns=dict(block["landing_columns"]), scd2_columns=dict(scd2["columns"]),
                    scd2_flags=dict(scd2["flags"]), scd2_open_end=datetime.fromisoformat(scd2["open_end"]),
                    spark=dict(spark or {}))


def compare_columns(spec: ObjectSpec, block: dict[str, Any]) -> dict[str, list[str]]:
    """The columns that are compared in each table of a spec: its own columns, the record hash, and the history
    columns where the table keeps history. Batch ids and load times are left out: each runtime makes its own."""
    landing, scd2 = block["landing_columns"], block["scd2"]["columns"]
    own = [c.name for c in spec.columns if not c.staging_only] + [landing["record_hash"]]
    history = [scd2["effective_from"], scd2["effective_to"], scd2["is_current"]]
    out = {"datalake": own + (history if spec.datalake.history == "scd2" else [])}
    if spec.base.enabled:
        out["base"] = own + (history if spec.base.history == "scd2" else [])
    return out


def run_case(pack: Pack, case: Case, engine_name: str, work: Path, spark: dict[str, Any] | None = None) -> list[StepResult]:
    """Load the files of a case, in order, on one engine in a folder of its own. Gives what came out of each step."""
    folder = pack.folder / "cases" / case.name
    spec = parse_object_spec((folder / case.spec).read_text(encoding="utf-8"))
    settings = _settings(pack.settings, work, spark)
    engine = catalog.make_engine(settings, engine_name)
    out = []
    try:
        for step in case.steps:
            landed = land_file(settings, spec, folder / step.file, step.business_date)
            got = run_file(settings, spec, landed, engine, now=step.now, business_date=step.business_date)
            tables = {table: _table_rows(engine, spec, table, columns) for table, columns in case.compare.items()}
            out.append(StepResult(got.status, dict(got.rows), tables))
    finally:
        engine.close()
    return out


def _table_difference(where: str, expected: list[dict[str, Any]], found: list[dict[str, Any]]) -> str | None:
    """One sentence on a table that is not as expected, with the first rows of each kind. A row that must be there
    twice must be there twice."""
    want, have = Counter(row_line(r) for r in expected), Counter(row_line(r) for r in found)
    if want == have:
        return None
    missing, extra = sorted((want - have).elements()), sorted((have - want).elements())
    text = f"{where}: {len(missing)} expected rows are missing, and {len(extra)} rows are not expected."
    if missing:
        text += " Missing: " + " ".join(missing[:SHOWN])
    if extra:
        text += " Not expected: " + " ".join(extra[:SHOWN])
    return text


def differences(pack: Pack, case: Case, results: list[StepResult]) -> list[str]:
    """What is not as the case expects, in plain words. An empty list means that the case passed. Counts that the
    case does not name are not compared, so a runtime may report more of them."""
    out = []
    for number, (step, got) in enumerate(zip(case.steps, results), start=1):
        where = f"Step {number} ({Path(step.file).name})"
        if got.status != step.status:
            out.append(f"{where}: the load ended as {got.status}, and {step.status} was expected.")
        wrong = {k: (got.counts.get(k), v) for k, v in step.counts.items() if got.counts.get(k) != v}
        if wrong:
            out.append(f"{where}: the row counts differ. " +
                       ", ".join(f"{k} is {have} and {want} was expected" for k, (have, want) in sorted(wrong.items())) + ".")
        for table in step.tables:
            text = _table_difference(f"{where}, table {table}", expected_rows(pack.folder, case, number, table),
                                     got.tables.get(table, []))
            if text:
                out.append(text)
    return out


def check_case(pack: Pack, case: Case, engine_name: str, work: Path, spark: dict[str, Any] | None = None) -> list[str]:
    """Run a case on an engine and say what differs from its expected rows."""
    return differences(pack, case, run_case(pack, case, engine_name, work / case.name, spark))


def check_pack(pack: Pack, engine_name: str, work: Path, names: list[str] | None = None,
               spark: dict[str, Any] | None = None) -> dict[str, list[str]]:
    """Run the cases of a pack, or only the named ones, and give what differs for each. A name that is not a case of
    the pack is refused, so a mistyped name never looks like a pass."""
    known = [case.name for case in pack.cases]
    unknown = [name for name in names or [] if name not in known]
    if unknown:
        raise PackError(f"There is no shared test case named {', '.join(unknown)}. The cases are: {', '.join(known)}")
    return {case.name: check_case(pack, case, engine_name, work, spark)
            for case in pack.cases if not names or case.name in names}


# Writing -------------------------------------------------------------------------------------------------------------

def _write(path: Path, text: str) -> None:
    """Write text with the same bytes on every machine."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _write_json(path: Path, model: BaseModel) -> None:
    _write(path, json.dumps(model.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n")


def _write_case(pack: Pack, item: CaseInput, work: Path) -> Case:
    """Write one case: its inputs, then the answers that the local engine gives for them."""
    folder = pack.folder / "cases" / item.name
    _write(folder / "spec.yaml", dump_object_spec(item.spec))
    for name, content in item.files.items():
        (folder / "files").mkdir(parents=True, exist_ok=True)
        (folder / "files" / name).write_bytes(content)
    steps = []
    for n, name in enumerate(item.steps):
        at = START + timedelta(days=n)
        steps.append(Step(file=f"files/{name}", now=at, business_date=at.date(), status="", counts={}, tables={}))
    case = Case(contract=CONTRACT, name=item.name, title=item.title, rules=case_rules.rules_of(item.spec), spec="spec.yaml",
                compare=compare_columns(item.spec, pack.settings), steps=steps)
    for number, (step, got) in enumerate(zip(case.steps, run_case(pack, case, "local", work / item.name)), start=1):
        step.status, step.counts = got.status, got.counts
        for table, rows in got.tables.items():
            step.tables[table] = f"expected/{number:02d}_{table}.jsonl"
            _write(folder / step.tables[table], "".join(row_line(row) + "\n" for row in rows))
    _write_json(folder / "case.json", case)
    return case


def write_pack(folder: Path, inputs: list[CaseInput], work: Path) -> Pack:
    """Write the whole pack again from its inputs. The README of the folder is kept; every other file is made new."""
    if (folder / "cases").exists():
        shutil.rmtree(folder / "cases")
    pack = Pack(folder, column_settings(), [], {})
    for item in inputs:
        pack.cases.append(_write_case(pack, item, work))
        pack.digests[item.name] = digest_of(folder / "cases" / item.name)
    entries = [IndexEntry(name=c.name, title=c.title, rules=c.rules, digest=pack.digests[c.name]) for c in pack.cases]
    _write_json(folder / INDEX, Index(contract=CONTRACT, settings=pack.settings, cases=entries))
    return pack
