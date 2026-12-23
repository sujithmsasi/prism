"""One SQL text, seen as parts a person can read and change (D197).

`read` cuts a model's SELECT into blocks: each WITH query, each query inside FROM, and the result. A block says what it
reads, how it joins, which rows it keeps and how each column is worked out. The blocks and what they read are also the
flow diagram. `change` puts one edit into the same text (`sql_text`) and leaves every other character as it was, so the SQL
stays the only copy of the model's logic. The parser checks each edit: the new text must mean the old query with only
that edit in it. What the blocks do not show as fields (HAVING, LIMIT, PIVOT) is listed as text.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

import duckdb
import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokens import TokenType

from prism.core.model_steps import to_duckdb_params
from prism.core.sql_text import MARK, Cut, NoPlace, Place, Span, SqlText

RESULT = "result"
CHANGED = "The SQL has changed since this was shown. Look at it again, then make your change"
NOT_SAFE = "PRISM cannot make this change without touching other SQL. Make it in the SQL tab"
CANNOT_READ = "PRISM cannot read this SQL, so it cannot draw it. You can still change it in the SQL tab"
_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
_REST = (("group", "group_by"), ("having", "having"), ("qualify", "qualify"), ("order", "order"), ("limit", "limit"),
         ("offset", "offset"))


# What a block shows in its own way, or what says nothing a person needs; any other argument is listed as text.
_SHOWN = {"expressions", "from_", "joins", "laterals", "where", "with_", "distinct", "this", "expression", "alias", "by_name",
          *(arg for arg, _ in _REST)}


class ViewError(ValueError):
    """SQL that cannot be shown, or an edit that cannot be made; the message is safe to show."""


def read(sql: str, inputs: Iterable[str]) -> list[dict[str, Any]]:
    """The blocks of the SQL, each after the blocks it reads; the last one is the result."""
    return _Walk(sql, inputs).blocks


def change(sql: str, inputs: Iterable[str], edit: dict[str, Any]) -> str:
    """The SQL with one edit made. `edit` names a part (from `read`), an op of _EDITS and, in `was`, what the page
    showed there, so an edit made on an older view is refused and never lands on another line."""
    inputs = list(inputs)
    walk = _Walk(sql, inputs)
    part, make = walk.parts.get(str(edit.get("part"))), _EDITS.get(str(edit.get("op")))
    if part is None or make is None:
        raise ViewError(CHANGED)
    if part.place is None:
        raise ViewError(NOT_SAFE)
    new = walk.text.edited(make(part, edit))  # this also makes the edit in the tree
    try:
        same = _plain(_Walk(new, inputs).tree) == _plain(walk.tree)
    except ViewError as exc:
        raise ViewError(NOT_SAFE) from exc
    if not same:
        raise ViewError(NOT_SAFE)
    return new


def _parse(sql: str, marked: str | None = None) -> exp.Expression:
    """DuckDB reads it first: sqlglot forgives a missing bracket in some functions, and the SQL would change quietly."""
    text = to_duckdb_params(sql)
    try:
        duckdb.extract_statements(text)
        found = sqlglot.parse(to_duckdb_params(marked or sql), read="duckdb")
        found = [t for t in found if t is not None and not isinstance(t, exp.Semicolon)]
    except (duckdb.Error, SqlglotError, RecursionError) as exc:
        raise ViewError(CANNOT_READ) from exc
    if len(found) != 1 or not isinstance(found[0], exp.Query):
        raise ViewError(CANNOT_READ)
    return found[0]


def _plain(tree: exp.Expression) -> exp.Expression:
    """The tree with each list of conditions written one way, to compare two queries by their meaning."""
    tree = tree.copy()
    for node in list(tree.find_all(exp.Where, exp.Join)):
        arg = "this" if isinstance(node, exp.Where) else "on"
        if node.args.get(arg) is not None:
            node.set(arg, _together([c.unnest() for c in _conditions(node.args[arg])]))
    return tree


def _together(conditions: list[exp.Expression]) -> exp.Expression:
    """The conditions joined with AND. One that has OR in it gets brackets, so it still means the same."""
    out: exp.Expression | None = None
    for c in conditions:
        if len(conditions) > 1 and isinstance(c, (exp.Or, exp.Xor)):
            c = exp.Paren(this=c)
        out = c if out is None else exp.And(this=out, expression=c)
    assert out is not None
    return out


def _write(node: exp.Expression) -> str:
    """SQL on one line, as people write it in PRISM: a parameter is `:name`, not DuckDB's `$name`."""
    node = node.copy()
    for p in list(node.find_all(exp.Placeholder, exp.Parameter)):
        new = exp.Var(this=f":{p.name}")
        if p is node:
            node = new
        else:
            p.replace(new)
    return node.sql(dialect="duckdb", comments=False)


def _line(node: exp.Expression) -> str:
    """One line for a field. `NOT a IS NULL`, as sqlglot writes it, is shown the way people write it."""
    def not_null(n: exp.Expression) -> exp.Expression:
        inner = n.this if isinstance(n, exp.Not) else None
        if isinstance(inner, exp.Is) and isinstance(inner.expression, exp.Null):
            return exp.Is(this=inner.this, expression=exp.Not(this=exp.Null()))
        return n

    return _write(node.copy().transform(not_null))


def _conditions(node: exp.Expression | None) -> list[exp.Expression]:
    """A condition cut at each AND."""
    if node is None:
        return []
    if isinstance(node, exp.Paren) and isinstance(node.unnest(), exp.And):
        node = node.unnest()
    return [c for side in (node.left, node.right) for c in _conditions(side)] if isinstance(node, exp.And) else [node]


def _queries(node: exp.Expression) -> Iterator[exp.Expression]:
    """The queries written inside an expression, such as `x IN (SELECT ...)`."""
    if isinstance(node, exp.Query):
        yield node
        return
    for child in node.iter_expressions():
        yield from _queries(child)


def _kind(node: exp.Expression) -> str:
    """copy, cast, aggregate or transform. A window (OVER) gives a value for each row, so it is a transform."""
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Column):
        return "copy"
    if isinstance(node, exp.Cast) and _kind(node.this) in ("copy", "cast"):
        return "cast"
    return "aggregate" if _groups(node) else "transform"


def _groups(node: exp.Expression) -> bool:
    if isinstance(node, (exp.Window, exp.Query)):
        return False
    return isinstance(node, exp.AggFunc) or any(_groups(c) for c in node.iter_expressions())


@dataclass
class _Part:
    """One SELECT: its tree, where it is in the text (None when that is not sure), and what the page shows."""

    node: exp.Select
    text: SqlText | None
    place: Place | None
    shown: dict[str, Any]

    def column(self, index: int) -> tuple[Span, int | None] | None:
        """The place of a column's expression, and of its name when it has one of its own."""
        if self.text is None or self.place is None:
            return None
        span, node = self.place.columns[index], self.node.expressions[index]
        if not isinstance(node, exp.Alias):
            return span, None
        expr, name = self.text.alias(span)
        return (expr, name) if self.text.tokens[name].text == node.alias and expr[0] < expr[1] else None

    def conditions(self, join: int | None = None) -> tuple[list[exp.Expression], list[Span]]:
        """The conditions of the filter, or of one join, with their places; no places when they are not sure."""
        owner = self.node.args.get("where") if join is None else self.node.args["joins"][join]
        found = _conditions(owner.args.get("this" if join is None else "on")) if owner else []
        if self.text is None or self.place is None or not found:
            return found, []
        span = self.place.clauses.get(TokenType.WHERE) if join is None else (
            self.place.joins[join].on if len(self.place.joins) == len(self.node.args["joins"]) else None)
        spans = self.text.conditions(span) if span else []
        return found, spans if len(spans) == len(found) else []


class _Walk:
    """Goes through the SQL once, always in the same order, so a part has the same id when it is read and changed."""

    def __init__(self, sql: str, inputs: Iterable[str]):
        self.blocks: list[dict[str, Any]] = []
        self.parts: dict[str, _Part] = {}
        self._ids: set[str] = set()
        self._numbers: dict[int, int] = {}
        try:
            self.text: SqlText | None = SqlText(sql)
            self.tree = tree = _parse(sql, self.text.marked())
        except NoPlace:
            self.text, self.tree = None, _parse(sql)
            tree = self.tree
        for select in list(tree.find_all(exp.Select)):
            first = select.expressions[0] if select.expressions else None
            if isinstance(first, exp.Column) and first.name.startswith(MARK):
                self._numbers[id(select)] = int(first.name[len(MARK):])
                select.set("expressions", select.expressions[1:])
        self._query(tree, {a.lower(): f"input:{a}" for a in inputs}, RESULT, RESULT)

    def _id(self, wanted: str) -> str:
        name, n = wanted, 2
        while name in self._ids:
            name, n = f"{wanted}#{n}", n + 1
        self._ids.add(name)
        return name

    def _query(self, node: exp.Expression, scope: dict[str, str], wanted: str, name: str, own: str | None = None) -> str:
        block_id = self._id(wanted)
        if own:  # WITH RECURSIVE: the query may read its own rows
            scope = {**scope, own.lower(): block_id}
        block: dict[str, Any] = {"id": block_id, "name": name, "reads": [], "stacked_by": [], "parts": [], "rest": []}
        self._branch(node, scope, block)
        if block["stacked_by"]:
            block["reads"] = [{**r, "role": "stack"} if r["role"] == "from" else r for r in block["reads"]]
        self.blocks.append(block)
        return block_id

    def _with(self, node: exp.Expression, scope: dict[str, str], block: dict[str, Any]) -> dict[str, str]:
        with_ = node.args.get("with_")
        if with_ is None:
            return scope
        scope = dict(scope)
        for cte in with_.expressions:
            wanted = cte.alias if block["id"] == RESULT else f"{block['id']}/{cte.alias}"
            own = cte.alias if with_.args.get("recursive") else None
            scope[cte.alias.lower()] = self._query(cte.this, scope, wanted, cte.alias, own)
            self._names(cte)
        return scope

    def _names(self, node: exp.Expression) -> None:
        """`t(a, b)` gives the columns of the query just read other names."""
        alias = node.args.get("alias")
        if isinstance(alias, exp.TableAlias) and alias.columns:
            self.blocks[-1]["rest"].append({"what": "names", "text": ", ".join(c.name for c in alias.columns)})

    def _branch(self, node: exp.Expression, scope: dict[str, str], block: dict[str, Any]) -> None:
        scope = self._with(node, scope, block)
        if isinstance(node, exp.Subquery):
            self._branch(node.this, scope, block)
        elif isinstance(node, exp.SetOperation):
            self._branch(node.left, scope, block)
            word = node.key.upper() + (" ALL" if node.args.get("distinct") is False else "")
            word += " BY NAME" if node.args.get("by_name") else ""
            block["stacked_by"].append(word)
            self._branch(node.right, scope, block)
        elif isinstance(node, exp.Select):
            self._part(node, scope, block)
            return
        else:
            raise ViewError(CANNOT_READ)
        block["rest"] += self._rest(node)

    @staticmethod
    def _rest(node: exp.Expression) -> list[dict[str, str]]:
        found = []
        distinct = node.args.get("distinct")
        if isinstance(distinct, exp.Distinct):
            on = distinct.args.get("on")
            found.append({"what": "distinct", "text": _line(on) if on else ""})
        for arg, what in _REST:
            part = node.args.get(arg)
            if part is not None:
                found.append({"what": what, "text": re.sub(r"^(GROUP BY|HAVING|QUALIFY|ORDER BY|LIMIT|OFFSET) ", "", _line(part).strip())})
        for arg, part in node.args.items():
            if part and arg not in _SHOWN:
                nodes = [n for n in (part if isinstance(part, list) else [part]) if isinstance(n, exp.Expression)]
                found.append({"what": "other", "text": ", ".join(_line(n).strip() for n in nodes) or arg})
        return found

    def _read(self, block: dict[str, Any], source: str, role: str) -> None:
        if source != block["id"] and not any(r["id"] == source for r in block["reads"]):
            block["reads"].append({"id": source, "role": role})

    def _source(self, node: exp.Expression, scope: dict[str, str], block: dict[str, Any], role: str,
                other: list[dict[str, str]]) -> dict[str, Any]:
        """One table of FROM or JOIN. What it has beside its name (PIVOT, a sample, a join inside it) goes to `other`."""
        alias = node.alias_or_name
        is_query = isinstance(node, exp.Subquery) and isinstance(node.this, exp.Query)
        for arg in ("joins", "pivots", "sample", "laterals", "when", "version"):
            extra = node.args.get(arg) or []
            for e in extra if isinstance(extra, list) else [extra]:
                other.append({"what": "other", "text": _line(e).strip()})
                if isinstance(e, exp.Join):
                    self._source(e.this, scope, block, "join", other)
        if isinstance(node, exp.Table) and isinstance(node.this, exp.Identifier):
            found = None if node.db else scope.get(node.name.lower())
            if found:
                self._read(block, found, role)
            return {"id": found, "name": node.name, "alias": alias}
        if is_query:
            wanted = f"{block['id']}/{alias or 'query'}"
            name = alias if alias and not alias.startswith("__") else "inner query"  # __latest: a name PRISM gives
            found = self._query(node.this, scope, wanted, name)
            self._names(node)
            self._read(block, found, role)
            return {"id": found, "name": name, "alias": name if alias.startswith("__") else alias}
        if isinstance(node, exp.Subquery):  # a join in brackets
            self._looks_up(node, scope, block, "join")
        for q in _queries(node):  # a table function or LATERAL
            self._looks_up(q, scope, block)
        return {"id": None, "name": _line(node), "alias": alias}

    def _looks_up(self, query: exp.Expression, scope: dict[str, str], block: dict[str, Any], role: str = "check") -> None:
        own = {c.alias.lower() for c in query.find_all(exp.CTE)}
        for t in query.find_all(exp.Table):
            found = None if t.db or t.name.lower() in own else scope.get(t.name.lower())
            if found:
                self._read(block, found, role)

    def _part(self, node: exp.Select, scope: dict[str, str], block: dict[str, Any]) -> None:
        part_id = f"{block['id']}@{len(block['parts'])}"
        part = _Part(node, self.text, self._place(node), {"id": part_id})
        self.parts[part_id] = part
        shown, other = part.shown, []
        block["parts"].append(shown)
        first, joins = node.args.get("from_"), node.args.get("joins") or []
        shown["from"] = self._source(first.this, scope, block, "from", other) if first else None
        shown["joins"] = [{**self._source(j.this, scope, block, "join", other), **self._join(j),
                           "on": self._texts(part, i)} for i, j in enumerate(joins)]
        for lateral in node.args.get("laterals") or []:
            shown["joins"].append({**self._source(lateral, scope, block, "join", other), "how": "lateral", "on": [], "using": []})
        shown["filters"] = self._texts(part)
        shown["columns"] = [self._column(part, i) for i in range(len(node.expressions))]
        shown["rest"] = self._rest(node) + other
        for q in self._inside(node):
            self._looks_up(q, scope, block)

    def _place(self, node: exp.Select) -> Place | None:
        number = self._numbers.get(id(node))
        if self.text is None or number is None:
            return None
        place = self.text.place(number)
        return place if len(place.columns) == len(node.expressions) else None

    @staticmethod
    def _texts(part: _Part, join: int | None = None) -> list[dict[str, str]]:
        """The conditions as the person wrote them; `a = b` also as two sides."""
        nodes, spans = part.conditions(join)
        out = []
        for i, node in enumerate(nodes):
            if not spans or part.text is None:
                text, sides = _line(node), (_line(node.left), _line(node.right)) if isinstance(node, exp.EQ) else None
            else:
                text, cut = part.text.words(spans[i]), part.text.sides(spans[i]) if isinstance(node, exp.EQ) else None
                sides = (part.text.words(cut[0]), part.text.words(cut[1])) if cut else None
            out.append({"text": text, **({"left": sides[0], "right": sides[1]} if sides else {})})
        return out

    @staticmethod
    def _inside(node: exp.Select) -> Iterator[exp.Expression]:
        places = [*node.expressions, *(j.args.get("on") for j in node.args.get("joins") or []),
                  *(node.args.get(a) for a in ("where", "group", "having", "qualify", "order"))]
        for place in places:
            if place is not None:
                yield from _queries(place)

    @staticmethod
    def _join(join: exp.Join) -> dict[str, Any]:
        side, kind = (join.args.get("side") or "").lower(), (join.args.get("kind") or "").lower()
        on = join.args.get("on")
        using = [u.name for u in join.args.get("using") or []]
        how = kind if kind in ("cross", "semi", "anti") else side or ("inner" if on or using or kind == "inner" else "cross")
        if join.args.get("method"):  # NATURAL, ASOF, POSITIONAL
            how = str(join.args["method"]).lower()
        return {"how": how, "using": using}

    @staticmethod
    def _column(part: _Part, index: int) -> dict[str, Any]:
        node, at = part.node.expressions[index], part.column(index)
        value = node.unalias()
        expr = part.text.words(at[0]) if at and part.text else _line(value)
        if node.is_star:
            return {"name": None, "expr": expr, "kind": "all"}
        return {"name": node.alias_or_name if isinstance(node, (exp.Alias, exp.Column)) else None, "expr": expr, "kind": _kind(value)}


# Edits ------------------------------------------------------------------------------------------------------------
#
# Each one gives the changes to the text and makes the same change in the tree. `change` then compares the two.

def _was(edit: dict[str, Any], *shown: Any) -> None:
    if edit.get("was") != list(shown):
        raise ViewError(CHANGED)


def _at(items: list[Any], index: Any) -> int:
    if not isinstance(index, int) or not 0 <= index < len(items):
        raise ViewError(CHANGED)
    return index


def _read_one(text: Any, sql: str, arg: str, what: str) -> exp.Expression:
    """The text read as the one thing it should be: a second column, a FROM or an ORDER BY in it is refused."""
    refused = ViewError(f"PRISM cannot read this {what}: {text}")
    try:
        tree = _parse(sql)
        if SqlText(str(text)).has_comments:
            raise ViewError("Write comments in the SQL tab. This box takes only the SQL of one value")
    except NoPlace as exc:
        raise refused from exc
    except ViewError as exc:
        raise (refused if str(exc) == CANNOT_READ else exc) from exc
    extra = {k for k, v in tree.args.items() if v and k not in ("expressions", arg)}
    if not isinstance(tree, exp.Select) or extra or len(tree.expressions) != 1:
        raise refused
    return tree


def _expression(text: Any) -> tuple[str, exp.Expression]:
    text = str(text or "").strip()
    if not text:
        raise ViewError("Write how the value is worked out")
    found = _read_one(text, f"SELECT {text}\n", "expressions", "expression").expressions[0]
    if isinstance(found, exp.Alias) or found.is_star:
        raise ViewError(f"Write one expression only, and put the column name in the Name box: {text}")
    return text, found


def _condition(text: Any, others: int) -> tuple[str, list[exp.Expression]]:
    """A typed condition. One that has OR in it gets brackets when it stands beside others."""
    text = str(text or "").strip()
    if not text:
        raise ViewError("Write the condition, or remove it")
    found = _read_one(text, f"SELECT 1 WHERE {text}\n", "where", "condition").args["where"].this
    return (f"({text})" if others and isinstance(found, (exp.Or, exp.Xor)) else text), _conditions(found)


def _new_name(part: _Part, name: Any, index: int | None = None) -> str:
    name = str(name or "").strip()
    if not _NAME.match(name):
        raise ViewError("A column name can have small letters, digits and _ only, and cannot start with a digit")
    if any((c["name"] or "").lower() == name for i, c in enumerate(part.shown["columns"]) if i != index):
        raise ViewError(f"There is already a column with the name {name}")
    return name


def _set_column(part: _Part, edit: dict[str, Any]) -> list[Cut]:
    index = _at(part.shown["columns"], edit.get("index"))
    shown, node, at = part.shown["columns"][index], part.node.expressions[index], part.column(index)
    if at is None or shown["kind"] == "all":
        raise ViewError(NOT_SAFE)
    (span, name_at), text = at, part.text
    if edit.get("expr") is None:
        _was(edit, shown["name"])
        name = _new_name(part, edit.get("name"), index)
        if name_at is not None:
            cuts = text.replace((name_at, name_at + 1), name)
        else:
            end = text.chars(span)[1]
            cuts = [(end, end, f" AS {name}")]
        node.replace(exp.Alias(this=node.unalias().copy(), alias=exp.to_identifier(name)))
        return cuts
    _was(edit, shown["expr"])
    typed, value = _expression(edit["expr"])
    if shown["name"] is None:
        raise ViewError("Give this column a name first")
    if isinstance(node, exp.Alias):
        node.set("this", value)
        return text.replace(span, typed)
    if not (isinstance(value, exp.Column) and value.name == node.name):  # the column keeps its name
        typed += f" AS {node.this.sql(dialect='duckdb')}"
        value = exp.Alias(this=value, alias=node.this.copy())
    node.replace(value)
    return text.replace(span, typed)


def _add_column(part: _Part, edit: dict[str, Any]) -> list[Cut]:
    typed, value = _expression(edit.get("expr"))
    name = _new_name(part, edit.get("name"))
    cuts = part.text.add_column(part.place, f"{typed} AS {name}")
    part.node.append("expressions", exp.Alias(this=value, alias=exp.to_identifier(name)))
    return cuts


def _remove_column(part: _Part, edit: dict[str, Any]) -> list[Cut]:
    index = _at(part.shown["columns"], edit.get("index"))
    _was(edit, part.shown["columns"][index]["name"], part.shown["columns"][index]["expr"])
    if len(part.node.expressions) == 1:
        raise ViewError("This is the only column here. Add another one before you remove it")
    if _by_place(part.node):
        raise ViewError("This part groups or sorts by the place of a column (such as GROUP BY 1). Remove the column in the SQL tab")
    part.node.set("expressions", [p for i, p in enumerate(part.node.expressions) if i != index])
    return part.text.remove_column(part.place, index)


def _by_place(node: exp.Expression | None) -> bool:
    """Is a column of this SELECT named by its number, here or in an ORDER BY around it?"""
    while isinstance(node, exp.Query):
        distinct = node.args.get("distinct")
        lists = [node.args.get("group"), node.args.get("order"), distinct.args.get("on") if isinstance(distinct, exp.Distinct) else None]
        for found in lists:
            for number in found.find_all(exp.Literal) if found else ():
                up = number.parent
                while isinstance(up, (exp.Ordered, exp.Tuple, exp.Paren, exp.Rollup, exp.Cube, exp.GroupingSets)):
                    up = up.parent
                if not number.is_string and isinstance(up, (exp.Group, exp.Order, exp.Distinct)):
                    return True
        node = node.parent
    return False


def _pick(part: _Part, edit: dict[str, Any]) -> tuple[int | None, list[dict[str, str]], list[exp.Expression], list[Span]]:
    """The list of conditions an edit is about: those of join number `join`, or the filters."""
    join = edit.get("join")
    if join is not None:
        _at(part.node.args.get("joins") or [], join)
    nodes, spans = part.conditions(join)
    if len(spans) != len(nodes) or (join is not None and not nodes):
        raise ViewError(NOT_SAFE)
    return join, part.shown["filters"] if join is None else part.shown["joins"][join]["on"], nodes, spans


def _put(part: _Part, join: int | None, nodes: list[exp.Expression]) -> None:
    if join is not None:
        part.node.args["joins"][join].set("on", _together(nodes))
    else:
        part.node.set("where", exp.Where(this=_together(nodes)) if nodes else None)


def _set_condition(part: _Part, edit: dict[str, Any]) -> list[Cut]:
    join, shown, nodes, spans = _pick(part, edit)
    index, side = _at(nodes, edit.get("index")), edit.get("side")
    if side is not None:
        cut = part.text.sides(spans[index]) if side in ("left", "right") and side in shown[index] else None
        if cut is None:
            raise ViewError(CHANGED)
        _was(edit, shown[index][side])
        typed, value = _expression(edit.get("text"))
        nodes[index].set("this" if side == "left" else "expression", value)
        return part.text.replace(cut[side == "right"], typed)
    _was(edit, shown[index]["text"])
    typed, found = _condition(edit.get("text"), len(nodes) - 1)
    _put(part, join, [*nodes[:index], *found, *nodes[index + 1:]])
    return part.text.replace(spans[index], typed)


def _add_condition(part: _Part, edit: dict[str, Any]) -> list[Cut]:
    join, _, nodes, spans = _pick(part, edit)
    typed, found = _condition(edit.get("text"), len(nodes))
    if not nodes:
        cuts = part.text.add_where(part.place, typed)
    else:
        clause = part.place.joins[join].on if join is not None else part.place.clauses[TokenType.WHERE]
        alone = len(nodes) == 1 and isinstance(nodes[0], (exp.Or, exp.Xor))
        cuts = [*(part.text.wrap(spans[0]) if alone else []), *part.text.add_condition(clause, typed)]
    _put(part, join, [*nodes, *found])
    return cuts


def _remove_condition(part: _Part, edit: dict[str, Any]) -> list[Cut]:
    join, shown, nodes, spans = _pick(part, edit)
    index = _at(nodes, edit.get("index"))
    _was(edit, shown[index]["text"])
    if len(nodes) == 1 and join is not None:
        raise ViewError("A join needs at least one condition")
    _put(part, join, [n for i, n in enumerate(nodes) if i != index])
    return part.text.remove_condition(spans[index]) if len(nodes) > 1 else part.text.remove_where(part.place)


def _set_join(part: _Part, edit: dict[str, Any]) -> list[Cut]:
    joins = part.node.args.get("joins") or []
    index = _at(joins, edit.get("index"))
    shown, how = part.shown["joins"][index], edit.get("how")
    _was(edit, shown["alias"], shown["how"])
    if how not in ("left", "inner") or shown["how"] not in ("left", "inner", "right", "full"):
        raise ViewError("Change this kind of join in the SQL tab")
    if len(part.place.joins) != len(joins):
        raise ViewError(NOT_SAFE)
    joins[index].set("side", "LEFT" if how == "left" else None)
    joins[index].set("kind", None if how == "left" else "INNER")
    at = part.place.joins[index]
    return part.text.replace((at.start, at.word + 1), f"{how.upper()} JOIN")


_EDITS = {"set_column": _set_column, "add_column": _add_column, "remove_column": _remove_column,
          "set_condition": _set_condition, "add_condition": _add_condition, "remove_condition": _remove_condition,
          "set_join": _set_join}
