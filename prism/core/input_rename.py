"""Another short name for an input, carried into a model written in SQL or in steps (D228).

Only the name changes. The SQL keeps its layout, comments and texts in quotes, because the name is replaced at its
places in the text and the SQL is not written out again. A visual mapping is not changed here: the page does that
itself while the person types (D221).
"""

from __future__ import annotations

from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.tokens import TokenType

from prism.core.model_spec import Build
from prism.core.model_steps import to_duckdb_params

CANNOT_READ = "PRISM could not read the SQL, so it was not changed. Put the new short name in the SQL."

# Fields of a step that hold the name of a step or an input, and fields that are not SQL at all.
_NAMES = ("primary", "input")
_NOT_SQL = ("name", "description", "type", "compute", "keep", "storage", "values", "hints", "how")


def _before_a_dot(text: str, old: str) -> list[tuple[int, int]]:
    """Where `old` stands as the name of a table before a column: `old.column`, and not `schema.old.column`."""
    try:
        tokens = sqlglot.tokenize(text, read="duckdb")
    except Exception:  # noqa: BLE001 - a text the tokenizer cannot read holds no name to change
        return []
    cuts = []
    for i, tok in enumerate(tokens[:-1]):
        named = tok.token_type in (TokenType.VAR, TokenType.IDENTIFIER) and tok.text.lower() == old
        if named and tokens[i + 1].token_type == TokenType.DOT and (i == 0 or tokens[i - 1].token_type != TokenType.DOT):
            cuts.append((tok.start, tok.end + 1))
    return cuts


def _cut(text: str, cuts: list[tuple[int, int]], new: str) -> str:
    for start, end in sorted(set(cuts), reverse=True):
        text = text[:start] + new + text[end:]
    return text


def in_expression(text: str, old: str, new: str) -> str:
    """A condition or an expression with `old.column` read as `new.column`."""
    return _cut(text, _before_a_dot(text, old), new)


def in_sql(sql: str, old: str, new: str) -> tuple[str, str | None]:
    """A whole query that reads the input `old`, now reading `new`. With the reason when it was left as it is."""
    if not sql.strip():
        return sql, None
    try:
        tree = sqlglot.parse_one(to_duckdb_params(sql), read="duckdb")  # `:name` and `$name` have the same length
    except Exception:  # noqa: BLE001 - any SQL a person can type
        return sql, CANNOT_READ
    own = {a.name.lower() for a in tree.find_all(exp.TableAlias)}  # the parts of a WITH, and other names for tables
    if old in own:
        return sql, f"The SQL gives the name {old} to a part of its own, so it was not changed. Check the SQL."
    if new in own:
        return sql, (f"The SQL uses the name {new} for a part of its own, so it was not changed. "
                     "Choose another short name, or check the SQL.")
    cuts, not_ours = [], set()
    for table in tree.find_all(exp.Table):
        for part in ("db", "catalog"):  # schema.table: the schema is no input
            if isinstance(table.args.get(part), exp.Identifier):
                not_ours.add(table.args[part].meta.get("start"))
        name = table.this
        if isinstance(name, exp.Identifier) and name.name.lower() == old and not table.args.get("db") and "start" in name.meta:
            cuts.append((name.meta["start"], name.meta["end"] + 1))
    cuts += [c for c in _before_a_dot(sql, old) if c[0] not in not_ours]
    return _cut(sql, cuts, new), None


def _in_step(node: Any, old: str, new: str, notes: list[str], step: str, top: bool = True) -> Any:
    if isinstance(node, list):
        return [_in_step(v, old, new, notes, step, False) for v in node]
    if isinstance(node, str):
        return in_expression(node, old, new)
    if not isinstance(node, dict):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in _NOT_SQL:
            out[key] = value
        elif key in _NAMES or (key == "from" and top):  # deeper, `from` is the start of a range: an expression
            out[key] = new if value == old else value
        elif key == "inputs" and isinstance(value, list):
            out[key] = [new if v == old else v for v in value]
        elif key == "sql" and isinstance(value, str):
            out[key], note = in_sql(value, old, new)
            if note:
                notes.append(f"Step {step}: {note}")
        else:
            out[key] = _in_step(value, old, new, notes, step, False)
    return out


def rename_input(build: Build, old: str, new: str) -> tuple[Build, list[str]]:
    """The build with the input `old` read as `new`, and what could not be changed, in plain words."""
    notes: list[str] = []
    if not old or old == new or build.mode == "mapping":
        return build, notes
    if build.mode == "sql":
        sql, note = in_sql(build.sql or "", old, new)
        return build.model_copy(update={"sql": sql}), [note] if note else []
    steps = [_in_step(st.model_dump(mode="json", by_alias=True, exclude_none=True), old, new, notes, st.name) for st in build.steps]
    return Build.model_validate({**build.model_dump(mode="json", by_alias=True, exclude_none=True), "steps": steps}), notes
