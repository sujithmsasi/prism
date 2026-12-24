"""Surrogate keys and links between models (D216).

`surrogate_key` adds one number to a model's table, made from its key columns. `links` adds the number of a row in another
model, made from the columns of this one, so the other table is not read and it does not matter which of the two runs first.
A link with `as_of` also names the version of that time, and for this it reads the versions of the other table.

All of it is SQL around the SQL of the model, so every engine, a live mart and a job in AWS run the same text. In the SQL for
DuckDB the number is the function `prism_number`; Spark SQL gets it written out.

The number is the first 16 characters of the SHA-256 hash of the key, without the sign bit. The hash is the `key_hash` of
the row (row_hash.py), so a table that has rows already can get its numbers from there.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pyarrow as pa

from prism.core.config import Settings
from prism.core.model_spec import Build, Link, ModelSpec, SqlStep, model_sql
from prism.core.row_hash import SEPARATOR, key_hash

DECIDE = {"surrogate_key", "surrogate_key_type", "links"}  # the fields of a model that decide these columns
RANGE = 2**63  # how many numbers there are
FUNCTION = "prism_number"
WHOLE = ("tinyint", "smallint", "int", "integer", "bigint", "long")
STEP = "with_keys"  # the last step of a model in steps
FIRST_DAY = "CAST('0001-01-01 00:00:00' AS TIMESTAMPTZ)"
_NAME = re.compile(r"[a-z_][a-z0-9_]*\Z")


class LinkError(ValueError):
    """The key or the link cannot be made. The message is safe to show."""


# The number ---------------------------------------------------------------------------------------------------------

def digest(parts: Iterable[str]) -> str:
    return hashlib.sha256(SEPARATOR.join(parts).encode()).hexdigest()


def of_hash(text: str) -> int:
    return int(text[:16], 16) % RANGE


def number(parts: Iterable[str]) -> int:
    """The number of a key: the text of each column, '' for a blank."""
    return of_hash(digest(parts))


def version_number(key_hash: str, start: datetime) -> int:
    """The number of one version: of the key and the start of the version, which never change."""
    return number([key_hash, str(round(start.timestamp() * 1_000_000))])


def add_function(con: Any) -> None:
    """The number for the SQL that runs in DuckDB."""
    con.execute(f"CREATE OR REPLACE MACRO {FUNCTION}(t) AS CAST(CAST('0x' || left(sha256(t), 16) AS UBIGINT) % {RANGE} AS BIGINT)")


def spark_of_hash(hashed: str) -> str:
    return f"CAST(CAST(CONV(SUBSTRING({hashed}, 1, 16), 16, 10) AS DECIMAL(20, 0)) % {RANGE} AS BIGINT)"


def spark_version_number(key_hash: str, start: str) -> str:
    return spark_of_hash(f"SHA2(CONCAT({key_hash}, CHR({ord(SEPARATOR)}), CAST(UNIX_MICROS({start}) AS STRING)), 256)")


def for_spark(tree: Any) -> Any:
    """A parsed query with the function of PRISM written out for Spark."""
    import sqlglot
    from sqlglot import exp

    for f in list(tree.find_all(exp.Anonymous)):
        if f.name.lower() == FUNCTION and len(f.expressions) == 1:
            out = sqlglot.parse_one(spark_of_hash("SHA2(__text, 256)"), read="spark")
            next(c for c in out.find_all(exp.Column) if c.name == "__text").replace(f.expressions[0].copy())
            f.replace(out)
    return tree


def version_column(name: str) -> str:
    return f"{name}_version"


# A table with every version, before its first run with a surrogate key --------------------------------------------------

def _not_there(spec: ModelSpec, types: Mapping[str, str]) -> list[str]:
    """The columns of the surrogate key that the table does not have yet, or has as the other type."""
    if not spec.surrogate_key:
        return []
    kinds = {spec.surrogate_key: ("string",) if spec.surrogate_key_type == "text" else ("bigint", "int64"),
             version_column(spec.surrogate_key): ("bigint", "int64")}
    return [c for c, kind in kinds.items() if types.get(c) not in kind]


def filled(settings: Settings, spec: ModelSpec, rows: pa.Table) -> pa.Table:
    """Every version of a model's table, with the numbers that its next run gives them."""
    for column in _not_there(spec, {f.name: str(f.type) for f in rows.schema}):
        hashes = rows["key_hash"].to_pylist() if "key_hash" in rows.column_names else \
            [key_hash(r, spec.key) for r in rows.select(spec.key).to_pylist()]
        if column in rows.column_names:
            rows = rows.drop_columns([column])
        if column != spec.surrogate_key:
            values = pa.array(map(version_number, hashes, rows[settings.scd2("effective_from")].to_pylist()), pa.int64())
        elif spec.surrogate_key_type == "text":
            values = pa.array(hashes, pa.string())
        else:
            values = pa.array(map(of_hash, hashes), pa.int64())
        rows = rows.append_column(column, values)
    return rows


def filled_in_spark(settings: Settings, spec: ModelSpec, rows: Any) -> Any:
    """The same for a table of Spark, which always has its key_hash."""
    from pyspark.sql import functions as F

    for column in _not_there(spec, dict(rows.dtypes)):
        rows = rows.withColumn(column, F.expr(
            spark_version_number("key_hash", _q(settings.scd2("effective_from"))) if column != spec.surrogate_key else
            "key_hash" if spec.surrogate_key_type == "text" else spark_of_hash("key_hash")))
    return rows


# The other side of a link -------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Target:
    """The model that a link points to."""

    spec: ModelSpec
    key: list[tuple[str, str]]  # its key columns, in order, with their types
    as_text: bool

    @property
    def table(self) -> str:
        return f"{self.spec.layer}.{self.spec.model}"


def published_first(settings: Settings, domain: str, model: str) -> ModelSpec:
    """The model that others see: the published one, or the draft of a model that was never published."""
    from prism.core import catalog, modelling  # they import this module

    try:
        return modelling.load_model(settings, domain, model, prefer_draft=False)[0]
    except catalog.NotFound:
        return modelling.load_model(settings, domain, model)[0]


def target(settings: Settings, domain: str, link: Link) -> Target:
    """The model of a link. Raises LinkError when nothing can point to it."""
    from prism.core import catalog

    try:
        spec = published_first(settings, domain, link.model)
    except catalog.NotFound:
        raise LinkError(f"The link {link.column} points to {link.model}, and {domain} has no such model") from None
    if not spec.surrogate_key:
        raise LinkError(f"Give {link.model} a surrogate key first. Then {link.column} can point to it")
    if set(link.on) != set(spec.key):
        raise LinkError(f"The link {link.column} must give a column for each key column of {link.model}, which are "
                        f"{', '.join(spec.key)}. It gives {', '.join(link.on)}")
    if link.as_of and not spec.keeps_history:
        raise LinkError(f"{link.model} keeps no history, so it has no version of an earlier time. Leave as_of out, or turn on Keep "
                        f"history in {link.model}")
    types = {c.name: c.type for c in spec.columns}
    if missing := [k for k in spec.key if k not in types]:
        raise LinkError(f"PRISM does not know the type of {', '.join(missing)} in {link.model}. Open {link.model}, correct it and save it")
    key = [(k, types[k]) for k in spec.key]
    if why := _no_text(dict(key), spec.key):
        raise LinkError(f"{link.model}: {why}")
    return Target(spec, key, spec.surrogate_key_type == "text")


def key_problem(spec: ModelSpec, types: Mapping[str, str]) -> str | None:
    """Why the rows that came out cannot have the surrogate key."""
    return _no_text(types, spec.key) if spec.surrogate_key else None


def _no_text(types: Mapping[str, str], key: Iterable[str]) -> str | None:
    """Why a key has no text that is the same everywhere, and so no number."""
    for k in key:
        t = types.get(k, "string")
        if t in (*WHOLE, "string", "varchar", "date"):
            continue
        scale = re.match(r"decimal\(\d+,\s*(\d+)\)", t)
        if scale and int(scale[1]) <= 6:
            continue
        return (f"The key column {k} is {t}. A surrogate key needs whole numbers, decimals with up to 6 places, texts or "
                "dates, because the others can be written in more than one way. Change the type of this column in the SQL")
    return None


# The SQL ------------------------------------------------------------------------------------------------------------

def _q(name: str) -> str:
    return name if _NAME.match(name) else '"' + name.replace('"', '""') + '"'


def _hashed(texts: list[str], as_text: bool) -> str:
    text = f" || chr({ord(SEPARATOR)}) || ".join(texts)
    return f"sha256({text})" if as_text else f"{FUNCTION}({text})"


def _text_there(column: str, wanted: str) -> str:
    """The text that a value of this model has as a key of the other type. Blank when it is no such value: 1001.50 is no whole
    number, and a time in the day is no date. Spark also takes 2026 for a date, so the text must look like one."""
    if wanted in ("string", "varchar"):
        return f"NULLIF(CAST({column} AS VARCHAR), '')"
    if wanted == "date":
        at = f"TRY_CAST({column} AS TIMESTAMP)"
        return f"CASE WHEN CAST({column} AS VARCHAR) LIKE '____-__-__%' AND CAST(CAST({at} AS DATE) AS TIMESTAMP) = {at} THEN CAST(CAST({at} AS DATE) AS VARCHAR) END"
    exact = f"TRY_CAST({column} AS DECIMAL(38, 12))"
    there = f"TRY_CAST({exact} AS {'BIGINT' if wanted in WHOLE else wanted.upper()})"
    return f"CASE WHEN {there} = {exact} THEN CAST({there} AS VARCHAR) END"


def with_keys(settings: Settings, spec: ModelSpec) -> ModelSpec:
    """The model as it runs: its SQL, and around it the surrogate key and the links. The model itself when it has none."""
    if not spec.surrogate_key and not spec.links:
        return spec
    steps = spec.build.mode == "steps"
    given = f"SELECT * FROM {spec.build.output}" if steps else model_sql(spec)
    columns = []
    if spec.surrogate_key:
        texts = [f"COALESCE(CAST(q.{_q(k)} AS VARCHAR), '')" for k in spec.key]
        columns.append(f"{_hashed(texts, spec.surrogate_key_type == 'text')} AS {spec.surrogate_key}")
    joined = []
    for link in spec.links:
        to = target(settings, spec.domain, link)
        texts = [_text_there(f"q.{_q(link.on[k])}", t) for k, t in to.key]
        columns.append(f"{_hashed(texts, to.as_text)} AS {link.column}")
        if link.as_of:
            joined.append((link, to))
    sql = "SELECT q.*,\n  " + ",\n  ".join(columns) + f"\nFROM (\n{given}\n) AS q"
    if joined:
        sql = _with_versions(settings, spec, sql, joined)
    if not steps:
        build = Build(mode="sql", sql=sql)
    else:
        names, name = {s.name for s in spec.build.steps} | {i.alias for i in spec.inputs}, STEP
        while name in names:
            name += "_"
        last = SqlStep(name=name, type="sql", sql=sql)
        build = spec.build.model_copy(update={"steps": [*spec.build.steps, last], "output": name})
    return spec.model_copy(update={"build": build, "surrogate_key": None, "links": []})


def _with_versions(settings: Settings, spec: ModelSpec, sql: str, links: list[tuple[Link, Target]]) -> str:
    """The version of that time. A time before the first version gets the first one. Between two versions, when the key was
    gone, there is none."""
    start, end = settings.scd2("effective_from"), settings.scd2("effective_to")
    columns, joins = [], []
    for n, (link, to) in enumerate(links, 1):
        key, v = to.spec.surrogate_key, f"v{n}"
        columns.append(f"{v}.{version_column(key)} AS {version_column(link.column)}")
        joins.append(f"LEFT JOIN (\n  SELECT {key}, {version_column(key)}, {end} AS until,\n"
                     f"    CASE WHEN ROW_NUMBER() OVER (PARTITION BY {key} ORDER BY {start}) = 1 THEN {FIRST_DAY} ELSE {start} END AS since\n"
                     f"  FROM {history_input(spec, link)}\n) AS {v} ON {v}.{key} = k.{link.column}\n"
                     f"  AND CAST(k.{_q(link.as_of)} AS TIMESTAMPTZ) >= {v}.since AND CAST(k.{_q(link.as_of)} AS TIMESTAMPTZ) < {v}.until")
    return "SELECT k.*,\n  " + ",\n  ".join(columns) + f"\nFROM (\n{sql}\n) AS k\n" + "\n".join(joins)


def history_input(spec: ModelSpec, link: Link) -> str:
    return next(i.alias for i in spec.inputs if i.kind == "model" and i.ref == link.model and i.read == "history")


# Checks -------------------------------------------------------------------------------------------------------------

_FITS = {"date": ("date", "timestamp", "string", "varchar"), "string": (*WHOLE, "decimal", "string", "varchar", "date")}


def fits(here: str, there: str) -> bool:
    """Whether a column of this type can hold a key of that type."""
    wanted = "string" if there == "varchar" else there
    return here.split("(")[0] in _FITS.get(wanted, (*WHOLE, "decimal", "string", "varchar"))


def check_columns(settings: Settings, spec: ModelSpec, types: Mapping[str, str]) -> None:
    """`types`: the columns that the model gives before PRISM adds its own. Raises LinkError with what to correct."""
    ours = [spec.surrogate_key] if spec.surrogate_key else []
    if spec.surrogate_key and spec.keeps_history:
        ours.append(version_column(spec.surrogate_key))
    for link in spec.links:
        ours += [link.column, *([version_column(link.column)] if link.as_of else [])]
    if taken := [c for c in ours if c in types]:
        raise LinkError(f"The SQL of this model already gives the column {taken[0]}, and PRISM adds it. Leave it out of the SQL, or "
                        "give the key or the link another name")
    if why := key_problem(spec, types):
        raise LinkError(why)
    for link in spec.links:
        there = dict(target(settings, spec.domain, link).key)
        for k, c in link.on.items():
            if c not in types:
                raise LinkError(f"The link {link.column} uses the column {c}, and this model has no such column")
            if not fits(types[c], there[k]):
                raise LinkError(f"The link {link.column} looks for {k} of {link.model}, which is {there[k]}, with the column {c}, "
                                f"which is {types[c]}. These do not fit. Change the type of {c} in the SQL")
        if link.as_of and types.get(link.as_of) not in ("date", "timestamp"):
            raise LinkError(f"The link {link.column} looks for the version at {link.as_of}, and that is not a date or a time column "
                            "of this model")


OWN, OTHER = "__keys_own", "__keys_other_"  # the names under which a run gives the tables to the checks


def tests(settings: Settings, spec: ModelSpec, own: Mapping[str, str], others: Mapping[int, Mapping[str, str]],
          ask: Callable[[str], list[tuple]]) -> list[dict[str, Any]]:
    """What a run checks: that no two keys have the same number, and how many rows of each link have no match. `own`: the
    columns and types of the model's table, empty when it has none. `others`: the same for the table of each link, by its place.
    `ask` runs SQL over `__out` and these tables."""
    out = [_clash(spec, own, ask)] if spec.surrogate_key else []
    return out + [_match(settings, spec, link, n, others.get(n) or {}, ask) for n, link in enumerate(spec.links)]


def _result(name: str, status: str, failed: int, message: str) -> dict[str, Any]:
    return {"name": name, "kind": "generated", "status": status, "failed_rows": failed, "samples": [], "message": message}


def _clash(spec: ModelSpec, own: Mapping[str, str], ask: Callable[[str], list[tuple]]) -> dict[str, Any]:
    sk, as_text = spec.surrogate_key, spec.surrogate_key_type == "text"
    texts = [f"COALESCE(CAST({_q(k)} AS VARCHAR), '')" for k in spec.key]
    between = f" || chr({ord(SEPARATOR)}) || "

    def rows(table: str) -> str:
        return f"SELECT {sk} AS n, {between.join(texts)} AS k FROM {table}"

    found = ask(f"SELECT MIN(k) AS a, MAX(k) AS b FROM ({rows('__out')}) AS r GROUP BY n HAVING MIN(k) <> MAX(k) LIMIT 1")
    if not found and own.get(sk) == ("string" if as_text else "bigint") and set(spec.key) <= own.keys() and \
            not _no_text(own, spec.key):
        made = "sha256(t.k)" if as_text else f"{FUNCTION}(t.k)"  # a table that another key built has other numbers
        found = ask(f"SELECT r.k AS a, t.k AS b FROM ({rows('__out')}) AS r JOIN ({rows(OWN)}) AS t ON r.n = t.n "
                    f"WHERE r.k <> t.k AND t.n = {made} LIMIT 1")
    name = f"{sk}_no_clash"
    if found:
        a, b = (", ".join(p or "blank" for p in str(k).split(SEPARATOR)) for k in found[0])
        return _result(name, "failed", 1, f"The keys {a} and {b} have the same number in {sk}. A link to one of them would also find the "
                                          "other. Set the type of the surrogate key to text, in this model and then in the links to it")
    return _result(name, "passed", 0, f"each key has its own {'text' if as_text else 'number'} in {sk}")


def _match(settings: Settings, spec: ModelSpec, link: Link, n: int, there: Mapping[str, str], ask: Callable[[str], list[tuple]]
           ) -> dict[str, Any]:
    to, name, here = target(settings, spec.domain, link), f"{link.column}_match", _q(link.column)
    empty = " OR ".join(f"{_q(c)} IS NULL OR CAST({_q(c)} AS VARCHAR) = ''" for c in link.on.values())
    blank = ask(f"SELECT COUNT(*) AS n FROM __out WHERE {empty}")[0][0]
    said = [f"{_rows(blank, 'has', 'have')} no value to look for"] if blank else []
    key = to.spec.surrogate_key
    if there.get(key) != ("string" if to.as_text else "bigint"):
        why = f"{to.table} has no {key} yet" if there else f"{to.table} has no table yet"
        return _result(name, "passed", 0, ". ".join([f"{why}, so PRISM did not look for rows without a match", *said]))
    start = settings.scd2("effective_from")
    keys = f"SELECT {key} AS n{f', MIN({start}) AS since' if link.as_of else ''} FROM {OTHER}{n} GROUP BY {key}"
    missing = ask(f"SELECT COUNT(*) AS n FROM __out AS o LEFT JOIN ({keys}) AS t ON o.{here} = t.n WHERE t.n IS NULL AND NOT ({empty})")[0][0]
    said.insert(0, f"{_rows(missing, 'has', 'have')} no match in {to.table}" if missing else
                f"every {'other ' if blank else ''}row has a match in {to.table}")
    if link.as_of:
        at = f"CAST(o.{_q(link.as_of)} AS TIMESTAMPTZ)"
        early, none = (ask(f"SELECT COUNT(*) AS n FROM __out AS o JOIN ({keys}) AS t ON o.{here} = t.n WHERE {where}")[0][0]
                       for where in (f"{at} < t.since", f"o.{version_column(link.column)} IS NULL"))
        if early:
            said.append(f"{_rows(early, 'is', 'are')} from before the first version and got that one")
        if none:
            said.append(f"{_rows(none, 'has', 'have')} no version: the time is blank, or {link.model} had no such row then")
    return _result(name, ("failed" if link.no_match == "fail" else "warned") if missing else "passed", missing, ". ".join(said))


def _rows(n: int, one: str, more: str) -> str:
    return f"{n} row {one}" if n == 1 else f"{n} rows {more}"
