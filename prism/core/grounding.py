"""Grounding checks (D145): every table and column name in an agent's answer must exist before PRISM keeps it.

The agent writes SQL, worked examples and check queries from what it was shown. When it names a column that is
not there, or leaves out a column the model reads, the mistake can look fine until much later. These checks
compare the names with the real schema and say plainly what is wrong, so the agent can be asked again with
the reason, or the answer is dropped with that reason. They make no AI call and touch no data.

- `sql_problems(sql, tables)`: tables and columns a query names that the given tables do not have.
- `table_problems(sql, allowed)`: tables a query reads that it may not (checks written before the model exists).
- `columns_read(sql, inputs)`: per input alias, the input columns a query names (what the model reads).
- `example_problems(example, inputs, output, sql)`: a worked example against the inputs, the output and the
  model's SQL. Every row must give each column the model uses in its logic (filters, joins, order, windows,
  expressions) and each passed-through column the expected rows check; a blank on purpose is written as null.
  A left-out column is read as blank and quietly changes the result.
- `model_problems(proposal, output)`: a model draft's key and rules against its output columns.

Names are compared without case, as DuckDB and Spark SQL do. A query that cannot be read is not judged here:
running it gives the real error.
"""

from __future__ import annotations

from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import build_scope

from prism.core import model_steps

MAX_NAMES = 12  # names listed in one message


def _parse(sql: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(model_steps.to_duckdb_params(sql or ""), read="duckdb")
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError, ValueError):
        return None


def _names(items: Any) -> str:
    items = list(items)
    shown = ", ".join(items[:MAX_NAMES])
    return shown + (f" and {len(items) - MAX_NAMES} more" if len(items) > MAX_NAMES else "")


def _lower_map(tables: dict[str, list[str]]) -> dict[str, set[str]]:
    return {t.lower(): {c.lower() for c in cols} for t, cols in tables.items()}


def _shape(tree: exp.Expression) -> tuple[dict[str, str], set[str], set[str]]:
    """Table aliases -> table names, the query's own names (CTEs, subquery aliases) and its column aliases."""
    own = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    own |= {s.alias.lower() for s in tree.find_all(exp.Subquery) if s.alias}
    aliases: dict[str, str] = {}
    for t in tree.find_all(exp.Table):
        aliases[t.alias_or_name.lower()] = t.name.lower()
        aliases.setdefault(t.name.lower(), t.name.lower())
    made = {a.alias.lower() for a in tree.find_all(exp.Alias) if a.alias}
    for node in tree.find_all(exp.TableAlias):  # column lists such as AS t(a, b) and UNNEST(...) AS u(x)
        made |= {c.name.lower() for c in node.columns}
        if node.name:
            own.add(node.name.lower())
    for lam in tree.find_all(exp.Lambda):
        made |= {e.name.lower() for e in lam.expressions}
    return aliases, own, made


def sql_problems(sql: str, tables: dict[str, list[str]], what: str = "The query") -> list[str]:
    """Names in `sql` that `tables` (name -> columns) do not have. Empty when every name exists or the SQL
    cannot be read (running it then gives the real error)."""
    tree = _parse(sql)
    if tree is None:
        return []
    known = _lower_map(tables)
    aliases, own, made = _shape(tree)
    problems = []
    unknown_tables = sorted({t.name for t in tree.find_all(exp.Table)
                             if t.name and t.name.lower() not in known and t.name.lower() not in own})
    if unknown_tables:
        problems.append(f"{what} reads tables that do not exist here: {_names(unknown_tables)}. "
                        f"It may read only: {_names(sorted(tables))}.")
    every = set().union(*known.values()) if known else set()
    unknown: dict[str, list[str]] = {}
    for col in tree.find_all(exp.Column):
        name = col.name
        if not name or name == "*" or isinstance(col.this, exp.Star):
            continue
        low, qual = name.lower(), (col.table or "").lower()
        if qual:
            table = aliases.get(qual, qual)
            if table in known:
                if low not in known[table]:
                    unknown.setdefault(table, []).append(name)
                continue
            continue  # a CTE or subquery column (checked where it is made), or an unknown table (said above)
        if low in every or low in made:
            continue
        unknown.setdefault(next(iter(known)) if len(known) == 1 else "", []).append(name)
    for table, cols in sorted(unknown.items()):
        cols = sorted(set(cols), key=str.lower)
        real = next((t for t in tables if t.lower() == table), table)
        if table:
            label = "the output" if real == "output" else real
            problems.append(f"{what} names columns that {label} does not have: {_names(cols)}. "
                            f"{label[0].upper() + label[1:]} has: {_names(tables.get(real, []))}.")
        else:
            problems.append(f"{what} names columns that no table here has: {_names(cols)}.")
    return problems


def _resolve(scope: Any, qual: str, name: str, inputs: dict[str, dict[str, str]],
             depth: int = 0) -> list[tuple[str, str]]:
    """The input columns behind `qual.name` in `scope`: (input alias, column). A name read from a CTE or subquery
    is followed to the input columns that make it. A name without a table goes to the one source that has it;
    when several inputs have it (a USING join, or a name the engine will call ambiguous), it counts for each."""
    if depth > 8:
        return []
    sources = scope.selected_sources
    items = [(qual, sources[qual])] if qual in sources else ([] if qual else list(sources.items()))
    hits: list[tuple[str, str]] = []
    for _, (_, src) in items:
        if isinstance(src, exp.Table):
            cols = inputs.get(src.name.lower())
            if cols and name in cols:
                hits.append((src.name.lower(), cols[name]))
            continue
        for part in getattr(src, "union_scopes", None) or [src]:
            select = part.expression
            if not isinstance(select, exp.Select):
                continue
            for item in select.expressions:
                star = isinstance(item, exp.Star) or (isinstance(item, exp.Column) and isinstance(item.this, exp.Star))
                if star:
                    hits += _resolve(part, (item.table or "").lower() if isinstance(item, exp.Column) else "",
                                     name, inputs, depth + 1)
                elif item.alias_or_name.lower() == name:
                    for col in item.find_all(exp.Column):
                        hits += _resolve(part, (col.table or "").lower(), col.name.lower(), inputs, depth + 1)
    return hits


def _shown(col: exp.Column) -> str | None:
    """The output name when `col` is only passed through (a plain select item, maybe renamed), else None."""
    parent = col.parent
    if isinstance(parent, exp.Select) and col in parent.expressions:
        return col.name
    if isinstance(parent, exp.Alias) and isinstance(parent.parent, exp.Select) and parent in parent.parent.expressions:
        return parent.alias or col.name
    return None


def _reads(sql: str, inputs: dict[str, list[str]]) -> list[tuple[str, str, str | None]]:
    """(alias, column, output name) for every input column the SQL names. The output name is set when the column
    is only passed through to the output (a plain select item, maybe renamed), and None when the SQL uses it in
    its logic (a filter, join, grouping, order, window or expression). Each name is traced to the input it comes
    from, through CTEs and subqueries. Columns reached only through * do not count."""
    tree = _parse(sql)
    if tree is None:
        return []
    try:
        root = build_scope(tree)
    except (sqlglot.errors.OptimizeError, ValueError):
        root = None
    if root is None:
        return []
    by_alias = {a.lower(): {c.lower(): c for c in cols} for a, cols in inputs.items()}
    real = {a.lower(): a for a in inputs}
    out = []
    for scope in root.traverse():
        for col in scope.columns:
            if not col.name or col.name == "*" or isinstance(col.this, exp.Star):
                continue
            shown = _shown(col)
            for alias, name in _resolve(scope, (col.table or "").lower(), col.name.lower(), by_alias):
                out.append((real[alias], name, shown))
        for join in scope.expression.args.get("joins") or []:  # JOIN ... USING (k): k is a join key on both sides
            for ident in join.args.get("using") or []:
                for alias, name in _resolve(scope, "", ident.name.lower(), by_alias):
                    out.append((real[alias], name, None))
    return out


def table_problems(sql: str, allowed: list[str], what: str = "The query") -> list[str]:
    """Tables a query reads that are not in `allowed` (its own CTEs and subqueries are fine). For checks written
    before the model exists, when its columns are not known yet."""
    tree = _parse(sql)
    if tree is None:
        return []
    _, own, _ = _shape(tree)
    ok = {a.lower() for a in allowed}
    bad = sorted({t.name for t in tree.find_all(exp.Table) if t.name and t.name.lower() not in ok | own})
    return [f"{what} reads tables that do not exist here: {_names(bad)}. It may read only: {_names(allowed)}."] \
        if bad else []


def columns_read(sql: str, inputs: dict[str, list[str]]) -> dict[str, list[str]]:
    """Per input alias, the input columns the SQL names, in the input's own order and spelling."""
    picked: dict[str, set[str]] = {}
    for alias, col, _ in _reads(sql, inputs):
        picked.setdefault(alias, set()).add(col)
    return {a: [c for c in inputs[a] if c in picked[a]] for a in inputs if a in picked}


def columns_needed(sql: str, inputs: dict[str, list[str]], expected: list[str] | None = None) -> dict[str, list[str]]:
    """Per input alias, the columns an example row must give: every column the SQL uses in its logic, and each
    passed-through column whose output name the expected rows check. A left-out column is read as blank."""
    want = {c.lower() for c in expected or []}
    picked: dict[str, set[str]] = {}
    for alias, col, shown in _reads(sql, inputs):
        if shown is None or shown.lower() in want:
            picked.setdefault(alias, set()).add(col)
    return {a: [c for c in inputs[a] if c in picked[a]] for a in inputs if a in picked}


def example_problems(example: dict[str, Any], inputs: dict[str, list[str]], output: list[str] | None,
                     sql: str) -> list[str]:
    """What is wrong with one worked example, in plain words. `inputs` is alias -> columns, `output` the model's
    output columns (None when unknown), `sql` the model's SQL (for the columns each row must give)."""
    name = example.get("name") or "example"
    expected = sorted({str(c) for r in example.get("expect") or [] if isinstance(r, dict) for c in r}, key=str.lower)
    read = columns_needed(sql, inputs, expected)
    problems = []
    rows_by_alias = example.get("inputs") or {}
    lower_inputs = {a.lower(): a for a in inputs}
    for alias, rows in rows_by_alias.items():
        real = lower_inputs.get(str(alias).lower())
        if real is None:
            problems.append(f"{name}: the model has no input called {alias}. Its inputs are: {_names(sorted(inputs))}.")
            continue
        have = {c.lower() for c in inputs[real]}
        given = sorted({str(c) for r in rows or [] if isinstance(r, dict) for c in r}, key=str.lower)
        bad = [c for c in given if c.lower() not in have]
        if bad:
            problems.append(f"{name}: input {real} has no column {_names(bad)}.")
        needed = (read or {}).get(real) or []
        for i, row in enumerate(rows or [], 1):
            if not isinstance(row, dict):
                continue
            keys = {str(k).lower() for k in row}
            missing = [c for c in needed if c.lower() not in keys]
            if missing:
                problems.append(f"{name}: row {i} of {real} leaves out {_names(missing)}, which the model reads. "
                                "Give every column the model reads in every row; write null for a blank on purpose.")
                break
    if output is not None:
        out = {c.lower() for c in output}
        bad = [c for c in expected if c.lower() not in out]
        if bad:
            problems.append(f"{name}: the model's output has no column {_names(bad)}. "
                            f"Its output columns are: {_names(output)}.")
    return problems


def model_problems(key: list[str], rules: list[dict[str, Any]], output: list[str]) -> list[str]:
    """A model draft's key and rule expressions against the columns its SQL gives."""
    out = {c.lower() for c in output}
    problems = []
    bad_key = [k for k in key if str(k).lower() not in out]
    if bad_key:
        problems.append(f"The key names columns the SQL does not give: {_names(bad_key)}. "
                        f"The SQL gives: {_names(output)}.")
    for rule in rules:
        expr = str(rule.get("rule") or "")
        if not expr:
            continue
        found = sql_problems(f"SELECT * FROM output WHERE {expr}", {"output": output},
                             what=f"Rule {rule.get('name') or ''}".strip())
        problems += found
    return problems


NOT_COLUMNS = {"rowid", "user"}  # the engine gives these; a table does not list them


def missing_columns(rule: str, output: list[str]) -> list[str]:
    """The columns a rule uses that the output does not have, in the order the rule names them. Empty when that is
    not sure: a query inside can bring its own columns, and a name in double quotes is often meant as a text value."""
    tree = _parse(f"SELECT * FROM output WHERE {rule}")
    if tree is None or len(list(tree.find_all(exp.Select))) > 1:
        return []
    have = {c.lower() for c in output} | _shape(tree)[2] | NOT_COLUMNS
    have |= {c.expression.name.lower() for c in tree.find_all(exp.Comprehension)}
    found = [c for c in tree.find_all(exp.Column, bfs=False) if c.name and not c.table and c.name.lower() not in have]
    if any(isinstance(c.this, exp.Identifier) and c.this.quoted for c in found):
        return []
    return list(dict.fromkeys(c.name for c in found))
