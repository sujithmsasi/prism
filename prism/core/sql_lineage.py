"""Which input columns does each output column of a query come from? (D101, D193)

`trace` reads one SELECT (DuckDB SQL, with WITH queries, joins, unions and queries inside expressions) and answers
two things:

- **Values**: for each output column, the input columns its value is made from, and how (copy, cast, transform or
  aggregate). The SQL that works the value out is kept.
- **Rows**: the input columns that decide which rows come out, or how rows are put together (filter, join_key,
  group_by, order). Dropping one of those changes the output, though no output column copies it.

A query reads named relations, and a traced query is itself a relation. So the steps of a model are traced one by one,
and every answer still names the columns of the model's own inputs. What cannot be followed is marked with a reason. It
is never guessed.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify

VALUE_KINDS = ("copy", "cast", "transform", "aggregate")  # weakest first: a chain is as strong as its strongest part
MAX_FORMULA = 2000  # characters
ROW_KINDS = ("filter", "join_key", "group_by", "order")

Leaf = tuple[str, str]  # input alias, column


class CannotFollow(ValueError):
    """SQL this module does not follow; the message is safe to show."""


@dataclass(frozen=True)
class Traced:
    """Where one column comes from."""

    sources: Mapping[Leaf, str] = field(default_factory=dict)  # input column -> value kind
    made_by: tuple[tuple[str, str], ...] = ()  # (step or WITH name, SQL), first to last
    unknown: str | None = None  # why it could not be followed all the way
    ranked: bool = False  # a rank such as ROW_NUMBER: a filter on it keeps, for example, the latest row
    formula: str | None = None  # the whole value as one expression over input columns; None when it cannot be one (D209)
    joined: bool = False  # beside a formula: it came in through a join, so one value can be on many rows
    params: frozenset[str] = frozenset()  # the parameters that are part of the value


@dataclass
class Relation:
    """A table, a step or a query: its columns in order, and the input columns that decide its rows."""

    columns: dict[str, Traced]
    rows: dict[tuple[Leaf, str], str] = field(default_factory=dict)  # (input column, row kind) -> the condition
    other: Traced | None = None  # what any other column is, when the columns are not all known
    # Every condition that decides the rows, as (row kind, text), with the input columns in it. `rows` keeps one for each column.
    conditions: dict[tuple[str, str], tuple[Leaf, ...]] = field(default_factory=dict)
    params: frozenset[str] = frozenset()  # the parameters that decide the rows


def table(alias: str, columns: Iterable[str], formulas: bool = False) -> Relation:
    """An input of the model, with the columns the catalog knows. With `formulas`, each traced column also gets its
    formula, which takes longer."""
    return Relation({c: Traced({(alias, c): "copy"}, formula=exp.column(c, alias).sql("duckdb") if formulas else None)
                     for c in columns})


def not_known(reason: str) -> Relation:
    return Relation({}, other=Traced(unknown=reason))


def trace(sql: str, relations: Mapping[str, Relation], name: str = "") -> Relation:
    """Follow a query over `relations`. `name` is the step it belongs to, kept beside the SQL of each column."""
    low = {n.lower(): r for n, r in relations.items()}
    try:
        schema = {n: {c.lower(): "TEXT" for c in r.columns} for n, r in low.items() if r.columns}
        tree = qualify(_whole_windows(sqlglot.parse_one(sql, read="duckdb")), schema=schema, dialect="duckdb", quote_identifiers=False,
                       validate_qualify_columns=False, allow_partial_qualification=True)
        return _query(tree, low, {}, name)
    except CannotFollow:
        raise
    except (SqlglotError, RecursionError) as exc:
        raise CannotFollow("PRISM cannot read this SQL, so it cannot show where its columns come from") from exc


def _whole_windows(tree: exp.Expression) -> exp.Expression:
    """Write each window that has a name (`OVER w ... WINDOW w AS (...)`) in full where it is used."""
    for select in list(tree.find_all(exp.Select)):
        named = {w.name.lower(): w for w in select.args.get("windows") or []}
        used = [w for w in select.find_all(exp.Window) if w.parent_select is select and w not in named.values()]
        for w in [*named.values(), *used]:  # a window can start from one that is written before it
            if not w.alias:
                continue
            base = named.get(w.alias.lower())
            if base is None or base is w:
                raise CannotFollow(f"The SQL uses the window {w.alias}, but does not say what it is")
            for part in ("partition_by", "order", "spec"):
                if not w.args.get(part) and base.args.get(part):
                    value = base.args[part]
                    w.set(part, [v.copy() for v in value] if isinstance(value, list) else value.copy())
            w.set("alias", None)
        select.set("windows", None)
    return tree


def _query(node: exp.Expression, known: dict[str, Relation], outer: dict[str, Relation], name: str) -> Relation:
    with_ = node.args.get("with_")
    if with_ is not None:
        if with_.args.get("recursive"):
            raise CannotFollow("PRISM cannot follow a query that reads its own rows (WITH RECURSIVE)")
        known = dict(known)
        for cte in with_.expressions:
            known[cte.alias] = _named(_query(cte.this, known, outer, cte.alias), cte)
    if isinstance(node, exp.Subquery):
        return _query(node.this, known, outer, name)
    if isinstance(node, exp.SetOperation):
        return _both(node, known, outer, name)
    if isinstance(node, exp.Select):
        return _Select(node, known, outer, name).relation()
    raise CannotFollow(f"PRISM cannot follow {node.key.upper()} in this SQL")


def _named(rel: Relation, node: exp.Expression) -> Relation:
    """The relation with the column names of its alias, as in `AS t(a, b)`."""
    names = node.alias_column_names
    if not names:
        return rel
    old = list(rel.columns)
    return Relation(dict(zip([*names, *old[len(names):]], rel.columns.values())), rel.rows, rel.other, rel.conditions,
                    rel.params)


def _both(node: exp.SetOperation, known: dict[str, Relation], outer: dict[str, Relation], name: str) -> Relation:
    """UNION lines columns up by place. EXCEPT and INTERSECT only use the second query to choose rows."""
    left, right = _query(node.left, known, outer, name), _query(node.right, known, outer, name)
    if node.args.get("by_name") or len(left.columns) != len(right.columns):
        raise CannotFollow("PRISM cannot follow a UNION of queries with different columns")
    rows, conditions = {**right.rows, **left.rows}, {**right.conditions, **left.conditions}
    params = left.params | right.params
    if not isinstance(node, exp.Union):
        text = f"{node.key.upper()} with the second query"
        for t in right.columns.values():
            rows.update({(leaf, "filter"): text for leaf in t.sources})
        params = params.union(*(t.params for t in right.columns.values()))
        return Relation(left.columns, rows, conditions={**conditions, ("filter", text): ()}, params=params)
    if node.args.get("distinct"):
        conditions["filter", "UNION"] = ()  # without ALL, rows that repeat are left out
    return Relation({c: _together([a, b]) for (c, a), b in zip(left.columns.items(), right.columns.values())}, rows,
                    conditions=conditions, params=params)


def _together(parts: Iterable[Traced], kind: str = "copy") -> Traced:
    """One column made from several, each at least as strong as `kind`."""
    sources: dict[Leaf, str] = {}
    made: dict[tuple[str, str], None] = {}
    unknown = None
    for t in parts:
        for leaf, k in t.sources.items():
            sources[leaf] = max(k, kind, sources.get(leaf, "copy"), key=VALUE_KINDS.index)
        made.update(dict.fromkeys(t.made_by))
        unknown = unknown or t.unknown
    return Traced(sources, tuple(made), unknown, params=frozenset[str]().union(*(t.params for t in parts)))


def _parts(node: exp.Expression) -> Iterator[exp.Expression]:
    """The columns and inner queries of an expression, without going into the inner queries."""
    if isinstance(node, exp.Columns):
        raise CannotFollow("PRISM cannot see which columns COLUMNS(...) gives here. Name the columns")
    if isinstance(node, (exp.Column, exp.TableColumn)) or (isinstance(node, exp.Query) and not isinstance(node, exp.Subquery)):
        yield node
        return
    for child in node.iter_expressions():
        yield from _parts(child)


def _has(node: exp.Expression, *kinds: type[exp.Expression]) -> bool:
    if isinstance(node, kinds):
        return True
    return not isinstance(node, exp.Query) and any(_has(c, *kinds) for c in node.iter_expressions())


def _value_kind(node: exp.Expression) -> str:
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.Column):
        return "copy"
    if isinstance(node, exp.Cast) and _value_kind(node.this) in ("copy", "cast"):
        return "cast"
    return "aggregate" if _has(node, exp.AggFunc, exp.Window) else "transform"


CLOCK = "now()"  # stands beside the parameters for a value that comes from the clock
_CLOCK_NAMES = {"now", "get_current_timestamp", "transaction_timestamp", "get_current_time", "current_localtime"}


def _is_clock(call: exp.Expression) -> bool:
    if not isinstance(call, exp.Anonymous):
        return True
    return call.name.lower() in _CLOCK_NAMES or (call.name.lower() == "age" and len(call.expressions) == 1)  # up to today


def _params(node: exp.Expression) -> frozenset[str]:
    names = {p.name for p in node.find_all(exp.Placeholder, exp.Parameter)}
    clocks = node.find_all(exp.CurrentDate, exp.CurrentTimestamp, exp.CurrentTime, exp.Localtimestamp, exp.Localtime, exp.Anonymous)
    if any(_is_clock(f) for f in clocks):
        names.add(CLOCK)
    return frozenset(names)


def _text(node: exp.Expression) -> str:
    """The SQL as people write it in PRISM: a parameter is `:name`, not DuckDB's `$name`."""
    node = node.copy()
    for p in list(node.find_all(exp.Placeholder, exp.Parameter)):
        new = exp.Var(this=f":{p.name}")
        if p is node:
            return new.sql(dialect="duckdb")
        p.replace(new)
    return node.sql(dialect="duckdb")


def _ranks(node: exp.Expression) -> bool:
    """Whether an expression puts rows in order with a window, such as ROW_NUMBER() OVER (... ORDER BY ...)."""
    return isinstance(node, exp.Window) and node.args.get("order") is not None or any(
        _ranks(c) for c in node.iter_expressions() if not isinstance(c, exp.Query))


class _Select:
    """One SELECT: what it reads, its output columns and what decides its rows."""

    def __init__(self, node: exp.Select, known: dict[str, Relation], outer: dict[str, Relation], name: str):
        if node.args.get("connect") or node.args.get("match"):
            raise CannotFollow("PRISM cannot follow this kind of SELECT")
        self.node, self.known, self.outer, self.name = node, known, outer, name
        self.sources: dict[str, Relation] = {}
        self.rows: dict[tuple[Leaf, str], str] = {}
        self.conditions: dict[tuple[str, str], tuple[Leaf, ...]] = {}
        self.params: frozenset[str] = frozenset()
        first = node.args.get("from_")
        self.joins = node.args.get("joins") or []
        for part in [*([first.this] if first else []), *(j.this for j in self.joins), *(node.args.get("laterals") or [])]:
            self._read(part)

    def _read(self, part: exp.Expression) -> None:
        if part.args.get("pivots"):
            raise CannotFollow("PRISM cannot follow PIVOT in this SQL. A pivot step in Steps can be followed")
        if isinstance(part, exp.Table) and isinstance(part.this, exp.Identifier):
            rel = self.known.get(part.name)
            if rel is None or part.db:
                rel = not_known(f"The SQL reads {_text(part.this)}, which is not an input of this model")
        elif isinstance(part, exp.Subquery):
            rel = _query(part.this, self.known, {**self.outer, **self.sources}, self.name)
        else:  # UNNEST or another function that gives rows: each column is worked out from what goes in
            inside = part.this if isinstance(part, (exp.Lateral, exp.Table)) and part.this else part
            if isinstance(inside, exp.Subquery):
                rel = _query(inside.this, self.known, {**self.outer, **self.sources}, self.name)
            else:
                value = self._value(inside, "transform")
                rel = Relation({}, other=value, params=value.params)  # as in range(:n)
        if self.sources and rel.columns:
            rel = self._through_join(rel)
        self.sources[part.alias_or_name] = _named(rel, part) if rel.columns else rel
        self._take_rows(rel)

    def _take_rows(self, rel: Relation) -> None:
        for key, text in rel.rows.items():
            self.rows.setdefault(key, text)
        self.conditions.update(rel.conditions)
        self.params |= rel.params

    def _through_join(self, rel: Relation) -> Relation:
        """The columns of a joined table. Rows of an input that this SELECT reads already are other rows of it, so a formula
        could not tell the two apart. A total does not have that problem."""
        here = {alias for r in self.sources.values() for t in r.columns.values() for alias, _ in t.sources}

        def one(t: Traced) -> Traced:
            if t.formula is None:
                return t
            again = "aggregate" not in t.sources.values() and any(alias in here for alias, _ in t.sources)
            return replace(t, formula=None if again else t.formula, joined=True)

        return replace(rel, columns={c: one(t) for c, t in rel.columns.items()})

    # Values -------------------------------------------------------------------------------------------------------
    def _column(self, col: exp.Column) -> Traced:
        name = col.name
        for places in (self.sources, self.outer):
            if col.table:
                if col.table not in places:
                    continue
                rel = places[col.table]
                return rel.columns.get(name) or rel.other or Traced(
                    unknown=f"{col.table} has no column {name}")
            hits = [r.columns[name] for r in places.values() if name in r.columns]
            if len(hits) == 1:
                return hits[0]
            open_ = [r.other for r in places.values() if r.other]
            if not hits and len(open_) == 1:
                return open_[0]
        return Traced(unknown=f"PRISM cannot see which table the column {name} comes from")

    def _inner(self, query: exp.Expression) -> Relation:
        return _query(query, self.known, {**self.outer, **self.sources}, self.name)

    def _used(self, node: exp.Expression, value: bool = False) -> list[Traced]:
        """Everything an expression reads. The conditions of a query inside it decide the rows of this SELECT when the
        expression is a condition too. When it makes a value, they only decide that value."""
        found = []
        for part in _parts(node):
            if isinstance(part, exp.TableColumn) or isinstance(part.this, exp.Star):
                found += self._whole_row(part)
            elif isinstance(part, exp.Column):
                found.append(self._column(part))
            else:
                rel = self._inner(part)
                found += rel.columns.values()
                if value:
                    found.append(Traced({leaf: "transform" for leaf, _ in rel.rows}, params=rel.params))
                else:
                    self._take_rows(rel)
        return found

    def _whole_row(self, part: exp.Expression) -> list[Traced]:
        """Every column of a table that is used as one value, as in `to_json(t)`."""
        name = part.name if isinstance(part, exp.TableColumn) else part.table
        rel = self.sources.get(name) or self.outer.get(name)
        if rel is None:
            return [Traced(unknown=f"PRISM cannot see what {name} is")]
        return [*rel.columns.values(), *([rel.other] if rel.other else [])]

    def _value(self, node: exp.Expression, at_least: str | None = None) -> Traced:
        kind = at_least or _value_kind(node)
        used = self._used(node, value=True)
        if kind == "copy":
            return used[0]
        got = _together(used, kind)
        return Traced(got.sources, tuple(dict.fromkeys([*got.made_by, (self.name, _text(node))])), got.unknown,
                      _ranks(node), self._formula(node), any(t.joined for t in used), got.params | _params(node))

    def _formula(self, node: exp.Expression) -> str | None:
        """The expression with each column written as its own formula. None when a query, a window or a second total
        is inside, or when it gets too long to read."""
        if _has(node, exp.Query, exp.Window, exp.TableColumn):
            return None
        holder = exp.Paren(this=node.copy())
        columns = list(holder.find_all(exp.Column))
        formulas = [None if isinstance(c.this, exp.Star) else self._column(c).formula for c in columns]
        if None in formulas:
            return None
        for col, formula in zip(columns, formulas):
            value = sqlglot.parse_one(formula, read="duckdb")
            total = col.find_ancestor(exp.AggFunc)
            if total is not None and value.find(exp.AggFunc):
                # A total of a total is one total. Any other mix, such as an average of totals, is not.
                if not isinstance(total, exp.Sum) or total.this is not col or not isinstance(value, exp.Sum) \
                        or isinstance(total.parent, exp.Filter):
                    return None
                total.replace(value)
            else:
                whole = isinstance(value, (exp.Column, exp.Func)) and not isinstance(value, exp.Binary)  # AND is a Func too
                col.replace(value if whole else exp.Paren(this=value))
        text = _text(holder.this)
        return text if len(text) <= MAX_FORMULA else None

    # Rows ---------------------------------------------------------------------------------------------------------
    def _decides(self, node: exp.Expression | None, kind: str, text: str | None = None) -> None:
        if node is None:
            return
        ranks = _ranks(node)
        used = self._used(node)
        first = (ranks or any(t.ranked for t in used)) and isinstance(node, exp.EQ) and "1" in (  # one row of each group stays
            node.this.sql(), node.expression.sql())
        self.params |= _params(node).union(*(t.params for t in used))
        if kind == "filter" and not first:
            self.conditions.setdefault((kind, _text(node)), ())
        for t in used:
            for leaf in t.sources:
                by_rank = kind == "filter" and (ranks or t.ranked)
                rank = t.made_by[-1][1] if t.ranked and by_rank else None  # the rank says more than "rn = 1"
                key, said = "order" if by_rank else kind, text or rank or _text(node)
                self.rows.setdefault((leaf, key), said)
                self.conditions[key, said] = tuple(dict.fromkeys([*self.conditions.get((key, said), ()), leaf]))

    def relation(self) -> Relation:
        node = self.node
        for j in self.joins:
            self._decides(j.args.get("on"), "join_key")
        for clause in ("where", "having", "qualify"):
            part = node.args.get(clause)
            self._decides(part.this if part else None, "filter")
        plain: dict[str, exp.Expression] = {}
        for p in node.expressions:
            plain.setdefault(p.alias_or_name, p.unalias())
        group = node.args.get("group")
        if group is not None:
            by = [p for p in plain.values() if not _has(p, exp.AggFunc)] if group.args.get("all") else [
                *group.expressions, *(x for a in ("cube", "rollup", "grouping_sets") for x in group.args.get(a) or [])]
            for g in by:
                alias = isinstance(g, exp.Column) and not g.table and g.name in plain
                self._decides(plain[g.name] if alias else g, "group_by")
        on = (node.args.get("distinct") or exp.Distinct()).args.get("on")
        self._decides(on, "group_by")
        if node.args.get("order") and (node.args.get("limit") or node.args.get("offset") or on):
            for o in node.args["order"].expressions:
                alias = isinstance(o.this, exp.Column) and not o.this.table and o.this.name in plain
                self._decides(plain[o.this.name] if alias else o.this, "order", _text(o))
        for text in self._other_conditions():
            self.conditions.setdefault(("filter", text), ())
        columns: dict[str, Traced] = {}
        for i, p in enumerate(node.expressions):
            if p.is_star:
                raise CannotFollow("PRISM cannot see which columns SELECT * gives here. Name the columns")
            name, n = p.alias_or_name or f"column_{i + 1}", 1
            if name not in columns:
                columns[name] = self._value(p.unalias())
                continue
            while f"{name}_{n}" in columns:
                n += 1
            columns[f"{name}_{n}"] = Traced(
                unknown=f"The SQL gives two columns the name {name}. Give one of them another name")
        return Relation(columns, self.rows, conditions=self.conditions, params=self.params)

    def _other_conditions(self) -> Iterator[str]:
        """What changes the number of rows and names no column."""
        node, group = self.node, self.node.args.get("group") or exp.Group()
        if node.args.get("distinct"):
            yield "SELECT DISTINCT"
        for name in ("limit", "offset"):
            if node.args.get(name):
                self.params |= _params(node.args[name])
                yield _text(node.args[name]).strip()
        for kind, name in ((exp.Rollup, "ROLLUP"), (exp.Cube, "CUBE"), (exp.GroupingSets, "GROUPING SETS")):
            if any(isinstance(e, kind) for e in group.expressions):
                yield f"GROUP BY {name}"
