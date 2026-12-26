"""Compile a multi-step model (build.mode: steps, D94/D115) into SQL.

Every step compiles to one SELECT over the model's inputs (by alias) and earlier steps (by name). The model's SQL
is the chain of steps as common table expressions, ending with the output step, so the same text runs in
DuckDB locally and, through sqlglot, in Spark SQL (D66). Typed steps need the columns of what they read (a
derive replaces columns in place, a union lines columns up); the caller passes a lookup that answers from the
engine, so the compiler itself never runs anything.

Parameters are written `:name` in step SQL and bound by the engine, never pasted into the text: DuckDB binds
`$name`, so `:name` is rewritten outside string literals and quoted names (a `::` cast is left alone).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from prism.core.model_spec import (
    BUILTIN_PARAMS,
    AggregateStep,
    DeriveStep,
    JoinStep,
    LatestPerKeyStep,
    Measure,
    ModelSpec,
    PivotStep,
    SqlStep,
    UnionStep,
)

ColumnsOf = Callable[[str], list[str]]
_PARAM = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class StepError(ValueError):
    """A step that cannot be compiled: an unknown column, a bad parameter value."""


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# Parameters --------------------------------------------------------------------------------------

def _scan_params(sql: str) -> list[tuple[int, int, str]]:
    """(start, end, name) of every `:name` outside quotes; `::type` casts are not parameters."""
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            j = i + 1
            while j < n:
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
            continue
        if ch == "-" and sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
            continue
        if ch == "/" and sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        if ch == ":" and (i == 0 or sql[i - 1] != ":") and not sql.startswith("::", i):
            m = _PARAM.match(sql, i + 1)
            if m:
                out.append((i, m.end(), m.group(0)))
                i = m.end()
                continue
        i += 1
    return out


def params_used(sql: str) -> list[str]:
    return list(dict.fromkeys(name for _, _, name in _scan_params(sql)))


def to_duckdb_params(sql: str) -> str:
    """`:name` -> `$name` (DuckDB's named parameter syntax)."""
    out, last = [], 0
    for start, end, name in _scan_params(sql):
        out.append(sql[last:start] + "$" + name)
        last = end
    return "".join(out) + sql[last:]


# Spark SQL text: parameter places and typed literals (D155) ---------------------------------------------------
#
# Spark with Iceberg's SQL extensions leaves `:name` named arguments unbound, so values are written into the text
# as typed literals instead. The compiler marks where each `:name` is; the runner (PRISM's Spark engine, LUMEN)
# replaces those spans, last first, with spark_literal(type, value). Nothing else in the text is touched.

SPARK_TYPES = {"date": "DATE", "string": "STRING", "integer": "BIGINT", "decimal": "DECIMAL(38, 18)",
               "boolean": "BOOLEAN"}


def spark_markers(sql: str) -> list[dict[str, Any]]:
    """Every `:name` in Spark SQL text, as {name, start, end} (character offsets, end exclusive), skipping string
    literals ('...' or "..." with backslash escapes), back-quoted names and comments."""
    out: list[dict[str, Any]] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            j = i + 1
            while j < n and sql[j] != ch:
                j += 2 if sql[j] == "\\" else 1
            i = j + 1
            continue
        if ch == "`":
            j = i + 1
            while j < n:
                if sql[j] == "`":
                    if j + 1 < n and sql[j + 1] == "`":
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
            continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        if ch == ":" and (i == 0 or sql[i - 1] != ":") and not sql.startswith("::", i):
            m = _PARAM.match(sql, i + 1)
            if m:
                out.append({"name": m.group(0), "start": i, "end": m.end()})
                i = m.end()
                continue
        i += 1
    return out


def spark_literal(kind: str, value: Any) -> str:
    """A parameter value as a Spark SQL literal of its type. Strings escape backslash and quote (Spark reads
    backslash escapes in string literals); decimals are exact (BD suffix); NULL is cast to the type."""
    if kind not in SPARK_TYPES:
        raise StepError(f"unknown parameter type {kind!r}")
    value = _coerce("value", kind, value)
    if value is None:
        return f"CAST(NULL AS {SPARK_TYPES[kind]})"
    if kind == "date":
        return f"DATE '{value.isoformat()}'"
    if kind == "boolean":
        return "TRUE" if value else "FALSE"
    if kind == "integer":
        return str(int(value))
    if kind == "decimal":
        return f"{format(value, 'f')}BD"
    text = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{text}'"


def bind_spark(sql: str, markers: list[dict[str, Any]], values: dict[str, Any], types: dict[str, str]) -> str:
    """Write each marked parameter into the text as a typed literal, last place first so offsets stay right."""
    out = sql
    for m in sorted(markers, key=lambda m: m["start"], reverse=True):
        name, start, end = m["name"], m["start"], m["end"]
        if out[start:end] != f":{name}":
            raise StepError(f"parameter place {start}-{end} does not hold :{name}")
        if name not in values or name not in types:
            raise StepError(f"no value for parameter :{name}")
        out = out[:start] + spark_literal(types[name], values[name]) + out[end:]
    return out


def with_values(sql: str, values: dict[str, tuple[str, Any]]) -> str:
    """DuckDB SQL with the named parameters written in as literals. `values`: name -> (type, value). Others stay."""
    for start, end, name in reversed(_scan_params(sql)):
        if name in values:
            sql = sql[:start] + _duckdb_literal(*values[name]) + sql[end:]
    return sql


def _duckdb_literal(kind: str, value: Any) -> str:
    value = _coerce("value", kind, value)
    if value is None:
        return "NULL"
    if kind == "date":
        return f"DATE '{value.isoformat()}'"
    if kind == "boolean":
        return "TRUE" if value else "FALSE"
    if kind in ("integer", "decimal"):
        text = format(value, "f") if kind == "decimal" else str(value)
        if kind == "decimal" and "." not in text:  # else DuckDB and Spark take it for a whole number
            return f"CAST({text} AS DECIMAL({len(text.lstrip('-'))}, 0))"
        return f"({text})" if value < 0 else text  # "- -1" and not a comment
    return _sql_literal(value)


def param_types(spec: ModelSpec) -> dict[str, str]:
    """The type of every parameter a model can use: the built-ins and the declared ones."""
    return {**BUILTIN_PARAMS, **{p.name: p.type for p in spec.params}}


def _coerce(name: str, kind: str, value: Any) -> Any:
    if value is None:
        return None
    try:
        if kind == "date":
            return value if isinstance(value, date) else date.fromisoformat(str(value))
        if kind == "integer":
            if isinstance(value, bool):
                raise ValueError
            return int(str(value))
        if kind == "decimal":
            return Decimal(str(value))
        if kind == "boolean":
            if isinstance(value, bool):
                return value
            text = str(value).strip().lower()
            if text in ("true", "1", "yes", "y"):
                return True
            if text in ("false", "0", "no", "n"):
                return False
            raise ValueError
        return str(value)
    except (ValueError, InvalidOperation) as exc:
        raise StepError(f"parameter {name!r} must be a {kind}, got {value!r}") from exc


def resolve_params(spec: ModelSpec, values: dict[str, Any] | None = None, *, run_id: str = "preview",
                   business_date: Any = None) -> dict[str, Any]:
    """Built-in and declared parameters with their values: given values win over defaults."""
    values = dict(values or {})
    bd = _coerce("business_date", "date", business_date or values.pop("business_date", None)
                 or datetime.now(timezone.utc).date())
    out: dict[str, Any] = {"business_date": bd, "run_id": run_id,
                           "is_month_end": (bd + timedelta(days=1)).month != bd.month}
    for p in spec.params:
        out[p.name] = _coerce(p.name, p.type, values.get(p.name, p.default))
    unknown = [k for k in values if k not in out]
    if unknown:
        raise StepError(f"unknown parameters: {', '.join(sorted(unknown))}")
    return out


def check_params(spec: ModelSpec, sql: str) -> None:
    declared = set(BUILTIN_PARAMS) | {p.name for p in spec.params}
    missing = [p for p in params_used(sql) if p not in declared]
    if missing:
        raise StepError(f"the SQL uses parameters that are not declared: {', '.join(':' + m for m in missing)}")


def bind(sql: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """DuckDB SQL and only the parameters it uses (DuckDB refuses extra ones)."""
    used = params_used(sql)
    return to_duckdb_params(sql), {k: params[k] for k in used if k in params}


# Steps -------------------------------------------------------------------------------------------

def _measure(m: Measure, extra_where: str | None = None) -> str:
    conds = [c for c in (m.where, extra_where) if c]
    if m.list_distinct:
        col = m.list_distinct
        agg = f"string_agg(DISTINCT CAST({col} AS VARCHAR), ',' ORDER BY CAST({col} AS VARCHAR))"
    else:
        agg = (m.expr or "").strip()
    if conds:
        agg += " FILTER (WHERE " + " AND ".join(f"({c})" for c in conds) + ")"
    return agg


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _where(conds: list[str]) -> str:
    conds = [c for c in conds if c and c.strip()]
    return ("\nWHERE " + "\n  AND ".join(f"({c})" for c in conds)) if conds else ""


def compile_step(step: Any, columns_of: ColumnsOf) -> str:
    """One step's SELECT. columns_of(name) gives the columns of an input alias or an earlier step."""
    if isinstance(step, SqlStep):
        sql = step.sql.strip().rstrip(";").strip()
    elif isinstance(step, LatestPerKeyStep):
        cols = ", ".join(q(c) for c in columns_of(step.source))
        part = ", ".join(step.partition_by)
        order = ", ".join(step.order_by)
        sql = (f"SELECT {cols}\nFROM (\n  SELECT *, ROW_NUMBER() OVER (PARTITION BY {part} ORDER BY {order}) AS __rn"
               f"\n  FROM {step.source}{_where([step.filter or ''])}\n) AS __latest\nWHERE __rn = 1")
    elif isinstance(step, DeriveStep):
        new = {c.name: c for c in step.columns}
        out = []
        for c in columns_of(step.source):
            if c in step.drop:
                continue
            out.append(f"{new.pop(c).expr} AS {q(c)}" if c in new else q(c))
        out += [f"{c.expr} AS {q(c.name)}" for c in new.values()]
        if not out:
            raise StepError(f"step {step.name!r} drops every column")
        sql = "SELECT " + ",\n  ".join(out) + f"\nFROM {step.source}{_where(step.filters)}"
    elif isinstance(step, JoinStep):
        if step.columns:
            cols = [f"{c.expr} AS {q(c.name)}" for c in step.columns]
        else:
            seen = set(columns_of(step.primary))
            cols = [f"{step.primary}.{q(c)}" for c in columns_of(step.primary)]
            for j in step.joins:
                for c in columns_of(j.input):
                    if c not in seen:
                        cols.append(f"{j.input}.{q(c)}")
                        seen.add(c)
        sql = "SELECT " + ",\n  ".join(cols) + f"\nFROM {step.primary}"
        for j in step.joins:
            sql += f"\n{'LEFT JOIN' if j.how == 'left' else 'JOIN'} {j.input} ON {join_condition(j)}"
        sql += _where(step.filters)
    elif isinstance(step, PivotStep):
        cols = list(step.group_by)
        for value, prefix in step.values.items():
            cond = f"{step.pivot_column} = {_sql_literal(value)}"
            cols += [f"{_measure(m, cond)} AS {q(prefix + '_' + m.name)}" for m in step.measures]
        sql = "SELECT " + ",\n  ".join(cols) + f"\nFROM {step.source}\nGROUP BY " + ", ".join(step.group_by)
    elif isinstance(step, AggregateStep):
        cols = list(step.group_by) + [f"{_measure(m)} AS {q(m.name)}" for m in step.measures]
        sql = "SELECT " + ",\n  ".join(cols) + f"\nFROM {step.source}{_where([step.filter or ''])}"
        if step.group_by:
            sql += "\nGROUP BY " + ", ".join(step.group_by)
    elif isinstance(step, UnionStep):
        first = columns_of(step.inputs[0])
        for other in step.inputs[1:]:
            if sorted(columns_of(other)) != sorted(first):
                raise StepError(f"step {step.name!r}: {other} does not have the same columns as {step.inputs[0]}")
        cols = ", ".join(q(c) for c in first)
        glue = "\nUNION\n" if step.distinct else "\nUNION ALL\n"
        sql = glue.join(f"SELECT {cols} FROM {name}" for name in step.inputs)
    else:  # pragma: no cover - the discriminated union allows nothing else
        raise StepError(f"unknown step type {getattr(step, 'type', '?')}")
    if step.when:
        sql = f"SELECT * FROM (\n{sql}\n) AS __when\nWHERE ({step.when})"
    return sql


def join_condition(j: Any) -> str:
    conds = []
    for k in j.on:
        right = k.right if not re.fullmatch(r"[a-z][a-z0-9_]*", k.right) else f"{j.input}.{k.right}"
        conds.append(f"{k.left} = {right}")
    if j.within:
        conds.append(f"{j.within.column} BETWEEN {j.within.start} AND {j.within.end}")
    return " AND ".join(conds)


def step_reads(spec: ModelSpec) -> dict[str, list[str]]:
    """The other steps each step reads. A sql step's reads are found by name in its text."""
    steps = {st.name: st for st in spec.build.steps}

    def reads(st: Any) -> list[str]:
        if isinstance(st, SqlStep):
            return [n for n in steps if n != st.name and re.search(rf"\b{re.escape(n)}\b", st.sql)]
        return [r for r in st.reads() if r in steps]

    return {name: reads(st) for name, st in steps.items()}


def used_steps(spec: ModelSpec) -> list[str]:
    """Steps the output depends on, in spec order."""
    reads = step_reads(spec)
    need: set[str] = set()
    todo = [spec.build.output]
    while todo:
        name = todo.pop()
        if name in need or name not in reads:
            continue
        need.add(name)
        todo += reads[name]
    return [st.name for st in spec.build.steps if st.name in need]


def stage_groups(spec: ModelSpec, steps: list[str]) -> list[list[str]]:
    """The steps (in order) cut into stages (D156). A stage ends at a step that keeps its rows (keep or the older
    checkpoint), at the last step, and at any step a later stage reads, so every step a later stage needs is the
    last step of its own stage and can be read by name. Each stage's other steps stay inside its one query."""
    if not steps:
        return []
    by = {st.name: st for st in spec.build.steps}
    reads = step_reads(spec)
    ends = {n for n in steps if by[n].kept() != "none"} | {steps[-1]}
    while True:
        groups: list[list[str]] = []
        current: list[str] = []
        for name in steps:
            current.append(name)
            if name in ends:
                groups.append(current)
                current = []
        stage_of = {n: i for i, grp in enumerate(groups) for n in grp}
        more = {r for n in steps for r in reads[n]
                if r in stage_of and stage_of[r] != stage_of[n] and r not in ends}
        if not more:
            return groups
        ends |= more


def chain_sql(compiled: dict[str, str], upto: str, only: list[str] | None = None) -> str:
    """WITH step AS (...), ... SELECT * FROM <upto>, with the steps compiled so far (in order)."""
    names = [n for n in compiled if only is None or n in only]
    if upto in names:
        names = names[: names.index(upto) + 1]
    if not names:
        return f"SELECT * FROM {upto}"
    ctes = ",\n".join(f"{n} AS (\n{_indent(compiled[n])}\n)" for n in names)
    return f"WITH {ctes}\nSELECT * FROM {upto}"


def _indent(sql: str) -> str:
    return "\n".join("  " + line if line else line for line in sql.splitlines())


def keep_suggestions(spec: ModelSpec) -> dict[str, list[dict[str, str]]]:
    """Where keeping a step's rows would help Spark (D156), from the shape of the steps alone: a step that two or
    more later steps read (cache it, so Spark works it out once), and a step that joins three or more tables and
    is read later (persist it, so the big join is its own stage and is saved once)."""
    used = used_steps(spec)
    reads = step_reads(spec)
    by = {st.name: st for st in spec.build.steps}
    readers = {n: [m for m in used if n in reads[m]] for n in used}
    out: dict[str, list[dict[str, str]]] = {}
    for n in used:
        st = by[n]
        if st.kept() != "none" or st.compute == "athena":
            continue
        if len(readers[n]) >= 2:
            out.setdefault(n, []).append({
                "keep": "cache",
                "message": f"{len(readers[n])} later steps read this step ({', '.join(readers[n])}). "
                           "Keep it with cache, so Spark works it out only once."})
        elif isinstance(st, JoinStep) and len(st.joins) >= 2 and readers[n]:
            out.setdefault(n, []).append({
                "keep": "persist",
                "message": f"This step joins {len(st.joins) + 1} tables. Keep it with persist (memory, then disk), "
                           "so a big join is saved once and the next stage starts from it."})
    return out
