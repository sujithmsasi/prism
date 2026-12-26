"""Which output rows does one changed input row touch? (D192)

A model that rebuilds only its changed rows needs two answers from its SQL, for each input:

- **What a change touches**: the key columns of the output rows an input row adds to. PRISM proposes it, and a person
  can change it.
- **What is safe to leave out**: an input column that is equal to a key column in every output row the input adds to.
  Then the input can be filtered to the touched keys before the SQL runs. Without one, the input is read in full.

It follows each use of an input (a role) from the inside of the query to its output. When it cannot follow the SQL it
says so, and the input is read in full. A rank or total that mixes rows of different keys is refused: there one change
can touch every row.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.merge_subqueries import merge_subqueries
from sqlglot.optimizer.pushdown_projections import pushdown_projections
from sqlglot.optimizer.qualify import qualify

CLOCK = (exp.CurrentDate, exp.CurrentDatetime, exp.CurrentTime, exp.CurrentTimestamp, exp.CurrentTimestampLTZ,
         exp.Localtime, exp.Localtimestamp)
RANDOM = (exp.Rand, exp.Randn, exp.Uuid)
CLOCK_NAMES = {"now", "today", "getdate", "get_current_time", "get_current_timestamp", "transaction_timestamp",
               "current_localtime", "current_localtimestamp", "current_date", "current_time", "current_timestamp"}
RANDOM_NAMES = {"random", "uuid", "uuidv4", "uuidv7", "gen_random_uuid", "nextval", "setseed"}
MOST_NODES = 20000  # of the parsed SQL, with each WITH query written out where it is read
MIXED = ("{what} in this SQL runs over rows of different keys ({at}). So one change can touch every row, and only "
         "\"all rows\" is possible")

Column = tuple[str, str]  # source name, column


@dataclass
class Use:
    """What one change in an input reaches."""

    same: dict[str, str] = field(default_factory=dict)  # key column: the input column that always has the same value
    touches: dict[str, str] | str | None = None  # what PRISM proposes
    why_full: str = ""  # why the input is read in full, when `same` is empty


@dataclass
class Reach:
    refused: str | None = None
    uses: dict[str, Use] = field(default_factory=dict)
    joined: list[tuple[Column, Column]] = field(default_factory=list)  # (alias, column) pairs that the SQL compares


@dataclass
class _Role:
    """One place where the SQL reads an input, seen from the query around it. A changed row of the input reaches some
    rows of that query:

    same: input column -> output columns with the same value in each reached row
    known: output columns that `select` can give for the reached rows
    select: a query that gives those columns, with the input's name standing for its changed rows only
    keyed: the rows are the input's own rows, not joined and not grouped, and these are its key columns there
    mixes: each total or rank on the way, in words, with the output columns that say which rows it runs over
    hidden: a column was left out because it is blank when the input has no match
    """

    alias: str
    same: dict[str, set[str]]
    known: set[str]
    select: Callable[[list[str]], exp.Select]
    keyed: set[str] | None = None
    mixes: list[tuple[str, set[str]]] = field(default_factory=list)
    hidden: bool = False


@dataclass
class _Rows:
    """The rows of a query or an input: its column names in order, and its roles."""

    columns: list[str]
    roles: list[_Role]


class _Unclear(Exception):
    """SQL this module does not follow."""


def parse(sql: str) -> exp.Expression:
    return sqlglot.parse_one(sql, read="duckdb")


def columns_named(sql: str) -> list[str]:
    """Every column name in the SQL, each once."""
    try:
        return list(dict.fromkeys(c.name for c in parse(sql).find_all(exp.Column)))
    except SqlglotError:
        return []


def not_repeatable(sql: str) -> str | None:
    """The first call in the SQL that gives another value each time it runs, such as now() or random()."""
    try:
        tree = parse(sql)
    except SqlglotError:
        return None
    for node in tree.walk():
        name = node.name.lower() if isinstance(node, exp.Anonymous) else ""
        if isinstance(node, CLOCK) or name in CLOCK_NAMES or name == "age" and len(node.expressions) == 1:
            return (f"{node.sql(dialect='duckdb')} gives another value each day or each run. Use :business_date in its "
                    "place")
        if isinstance(node, RANDOM) or name in RANDOM_NAMES:
            return f"{node.sql(dialect='duckdb')} gives another value in each run, so only \"all rows\" is possible"
    return None


def read(sql: str, inputs: Mapping[str, Mapping[str, str]], input_keys: Mapping[str, Iterable[str]],
         key: Iterable[str], one_row: Iterable[str] = ()) -> Reach:
    """Follow each input of a model's SQL (DuckDB) to the model's key. `inputs`: alias -> column -> SQL type.
    `one_row`: the inputs read with one row for each of their keys, not with old versions."""
    refused = not_repeatable(sql)
    if refused:
        return Reach(refused=refused)
    key = list(key)
    names = {a.lower(): a for a in inputs}
    unclear = "PRISM cannot follow this SQL"
    try:
        schema = {a.lower(): {c.lower(): t for c, t in cols.items()} for a, cols in inputs.items()}
        tree = qualify(parse(sql), schema=schema, dialect="duckdb", quote_identifiers=False,
                       validate_qualify_columns=False)
        keys = {a.lower(): {c.lower() for c in cols} for a, cols in input_keys.items()}
        reader = _Reader({a: list(cols) for a, cols in schema.items()}, keys, {a.lower() for a in one_row})
        rows = reader.query(_without_with(tree, {}))
        if [c for c in key if c not in rows.columns]:
            raise _Unclear(unclear)
    except (SqlglotError, _Unclear, RecursionError) as exc:
        note = str(exc) if isinstance(exc, _Unclear) else unclear
        return Reach(uses={a: Use(why_full=note) for a in inputs})
    found: dict[str, list[_Role]] = {}
    out = Reach(uses={a: Use(why_full="The SQL does not read it") for a in inputs},
                joined=[((names[a], b), (names[c], d)) for (a, b), (c, d) in dict.fromkeys(reader.joined)])
    for low, alias in names.items():
        roles = [r for r in rows.roles if r.alias == low]
        if not roles:
            continue
        lost = [r for r in roles if not r.hidden and not _reached(r, key) and not r.known & set(key)]
        mixed = [text for r in lost for text, over in r.mixes if not set(key) <= over]
        if mixed:
            return Reach(refused=mixed[0])
        out.uses[alias] = _use(alias, roles, key)
        found[alias] = roles
    _without_circles(out.uses, found, key)
    return out


def circle(touches: Mapping[str, dict[str, str] | str | None]) -> list[str]:
    """The inputs whose `touches` read each other in a circle, in order.

    A `touches` sees every version of its own changed rows, but the other inputs only as they are now. When two inputs
    of a circle change in one run, a key made from both old rows is found by neither. Without a circle, one of the inputs
    that changed reads no other one that changed, so it finds the old key."""
    reads = {a: {t.name for t in parse(sql).find_all(exp.Table)} & set(touches) - {a} if isinstance(sql, str) else set()
             for a, sql in touches.items()}

    def reached(alias: str) -> set[str]:
        seen: set[str] = set()
        todo = [alias]
        while todo:
            new = reads[todo.pop()] - seen
            seen |= new
            todo += new
        return seen

    far = {a: reached(a) for a in touches}
    first = next((a for a in touches if a in far[a]), None)
    return [a for a in touches if first and first in far[a] and a in far[first]]


def _without_circles(uses: dict[str, Use], roles: dict[str, list[_Role]], key: list[str]) -> None:
    """Change the proposals until none of them read each other in a circle. The last input of a circle gives fewer key
    columns, or else a change there builds all rows."""
    while around := circle({a: u.touches for a, u in uses.items() if u.touches}):
        last, others = around[-1], ", ".join(around[:-1])
        alone = [k for k in key if (t := _use(last, roles[last], [k]).touches) and not circle(
            {**{a: uses[a].touches for a in around[:-1]}, last: t})]
        uses[last] = replace(_use(last, roles[last], alone), why_full=uses[last].why_full) if alone else Use(
            why_full=f"A key is made from this input and {others} together. When both change in one run, the old key cannot "
                     "be found from one of them")


def _reached(role: _Role, key: list[str]) -> dict[str, str]:
    """key column -> input column, for the key columns that always equal a column of the input."""
    found: dict[str, str] = {}
    for column in sorted(role.same, key=lambda c: (c not in key, c)):
        for k in key:
            if k in role.same[column] and (k not in found or column == k):
                found[k] = column
    return found


def _use(alias: str, roles: list[_Role], key: list[str]) -> Use:
    maps = [_reached(r, key) for r in roles]
    same = {k: c for k, c in maps[0].items() if all(k in r.same.get(c, ()) for r in roles)}
    if same:
        return Use(same=same, touches=same)
    why = f"The SQL uses it in {len(roles)} places" if len(roles) > 1 and all(maps) else \
        "None of its columns is always equal to a key column"
    each = [(set(m) if m else r.known & set(key)) for m, r in zip(maps, roles)]
    columns = [k for k in key if all(k in found for found in each)]
    if not columns:
        return Use(why_full=why)
    parts, direct = [], []
    for m, r in zip(maps, roles):
        part = exp.select(*[exp.column(m[k], r.alias).as_(k) for k in columns]).from_(r.alias) if m else \
            r.select(columns)
        plain = _plain(part)
        if plain:
            direct.append(plain)
        flat = merge_subqueries(pushdown_projections(part), leave_tables_isolated=False)
        parts.append(_short(flat).distinct().sql(dialect="duckdb", pretty=True))
    if len(direct) == len(parts) and all(d == direct[0] for d in direct):
        return Use(touches=direct[0], why_full=why)
    return Use(touches="\nUNION\n".join(dict.fromkeys(parts)), why_full=why)


def _plain(part: exp.Expression) -> dict[str, str] | None:
    """Output column -> input column, for a query that only passes on columns of one input."""
    if not isinstance(part, exp.Select) or part.args.get("joins") or part.args.get("where"):
        return None
    given = {p.alias_or_name: _column(p) for p in part.expressions}
    source = part.args["from_"].this
    if not all(given.values()):
        return None
    if isinstance(source, exp.Table):
        return {k: c[1] for k, c in given.items()}
    inner = _plain(source.this)
    return inner and {k: inner[c[1]] for k, c in given.items()}


def _short(tree: exp.Select) -> exp.Select:
    """The same query, easier to read: `pan.pan_id AS pan_id` is `pan.pan_id`, and `pan AS pan` is `pan`."""
    for node in list(tree.find_all(exp.Alias)):
        if isinstance(node.this, exp.Column) and node.this.name == node.alias:
            node.replace(node.this.copy())
    for node in tree.find_all(exp.Table):
        if node.alias == node.name:
            node.set("alias", None)
    return tree


class _Reader:
    def __init__(self, inputs: dict[str, list[str]], keys: dict[str, set[str]], one_row: set[str]):
        self.inputs = inputs
        self.keys = keys
        self.one_row = one_row  # inputs with one row for each key
        self.joined: list[tuple[Column, Column]] = []

    def query(self, node: exp.Expression) -> _Rows:
        if isinstance(node, exp.Subquery) and not node.args.get("joins"):
            return self.query(node.this)
        if not isinstance(node, (exp.Select, exp.SetOperation)):
            raise _Unclear(f"PRISM cannot follow {node.key.upper()} in this SQL")
        if isinstance(node, exp.SetOperation):
            out = self._both(node)
        else:
            out = self._select(node)
        if any(node.args.get(a) is not None for a in ("limit", "offset", "sample")):
            for r in out.roles:
                r.same, r.known, r.keyed, r.hidden = {}, set(), None, False
                r.mixes = [(MIXED.format(what="LIMIT", at="it picks some rows of the whole table"), set())]
        return out

    def _both(self, node: exp.SetOperation) -> _Rows:
        left, right = self.query(node.left), self.query(node.right)
        if node.args.get("by_name") or len(left.columns) != len(right.columns):
            raise _Unclear("PRISM cannot follow a UNION BY NAME")
        rename = dict(zip(right.columns, left.columns))

        def renamed(r: _Role) -> _Role:
            back = {new: old for old, new in rename.items()}

            def select(columns: list[str]) -> exp.Select:
                inner = r.select([back[c] for c in columns])
                return exp.select(*[exp.column(back[c], "part").as_(c) for c in columns]).from_(inner.subquery("part"))

            return _Role(r.alias, {c: {rename[o] for o in outs} for c, outs in r.same.items()},
                         {rename[o] for o in r.known}, select,
                         mixes=[(text, {rename[o] for o in over}) for text, over in r.mixes], hidden=r.hidden)

        for r in left.roles:
            r.keyed = None
        return _Rows(left.columns, [*left.roles, *(renamed(r) for r in right.roles)])

    # One SELECT ----------------------------------------------------------------------------------
    def _source(self, node: exp.Expression) -> _Rows:
        if isinstance(node, exp.Table):
            if node.args.get("pivots") or node.args.get("sample"):
                raise _Unclear("PRISM cannot follow PIVOT or a sample in this SQL")
            if node.name in self.inputs and not node.db:
                return self._input(node.name)
        elif isinstance(node, exp.Subquery) and not node.args.get("pivots"):
            return self.query(node.this)
        raise _Unclear("PRISM cannot follow what this SQL reads from")

    def _input(self, alias: str) -> _Rows:
        columns = self.inputs[alias]

        def select(wanted: list[str]) -> exp.Select:
            return exp.select(*[exp.column(c, alias) for c in wanted]).from_(alias)

        return _Rows(columns, [_Role(alias, {c: {c} for c in columns}, set(columns), select,
                                     keyed=set(self.keys.get(alias) or ()) or None)])

    def _select(self, node: exp.Select) -> _Rows:
        scope = _Scope(node, self._source)
        columns = [p.alias_or_name for p in node.expressions]
        if not all(columns) or "*" in columns:
            raise _Unclear("PRISM cannot see which columns this SQL gives")
        out = [self._role(scope, name, role) for name, rows in scope.sources.items() for role in rows.roles]
        behind: dict[Column, list[Column]] = {}
        for name, rows in scope.sources.items():
            for role in rows.roles:
                for column, at in role.same.items():
                    for o in at:
                        behind.setdefault((name, o), []).append((role.alias, column))
        self.joined += [(x, y) for a, b in scope.compared for x in behind.get(a, ()) for y in behind.get(b, ())]
        out += self._inner_queries(node)
        return _Rows(columns, out)

    def _inner_queries(self, node: exp.Select) -> list[_Role]:
        """Inputs read by a query inside an expression. A change there can touch any row, so they are read in full."""
        found = []
        for sub in _expression_queries(node):
            own = {t.alias_or_name for t in sub.find_all(exp.Table)}
            depends = any(c.table and c.table not in own for c in sub.find_all(exp.Column))
            total = not depends and not isinstance(sub.parent, (exp.Exists, exp.In)) and not (
                isinstance(sub.parent, exp.Subquery) and isinstance(sub.parent.parent, (exp.Exists, exp.In)))
            mixes = [(MIXED.format(what="A total", at="one value for the whole table"), set())] if total else []
            found += [_Role(t.name, {}, set(), _nothing, mixes=mixes) for t in sub.find_all(exp.Table)
                      if t.name in self.inputs]
        return found

    def _role(self, scope: "_Scope", source: str, role: _Role) -> _Role:
        node = scope.node
        equal = scope.equal_to(source)
        # What each input column equals here, and what it equals in the output
        # A column that is blank when this source has no match does not say which rows a change reaches: without the
        # row, the same output row is there with a blank
        steady = scope.steady(source)
        here = {c: {x for o in outs for x in equal({(source, o)}) if x[0] in steady} for c, outs in role.same.items()}
        plain = {p.alias_or_name: _column(p) for p in node.expressions}
        group = scope.group
        if group is not None:
            grouped = {_column(g) for g in group}
            here = {c: at if at & grouped else set() for c, at in here.items()}
        single = role.keyed is not None and len(scope.sources) == 1 and group is None
        # Rows ranked by the input's own key: each part is one changed row with its other versions
        own = [p for p in scope.partitions if single and role.keyed <= {c for _, c in p}]
        parts = [p for p in scope.partitions if p not in own]
        for part in scope.partitions if role.alias not in self.one_row else parts:
            here = {c: at if at & part else set() for c, at in here.items()}
        same = {c: {o for o, col in plain.items() if col in at} for c, at in here.items() if at}

        reachable = scope.reachable(source, role)
        known = {p.alias_or_name for p in node.expressions
                 if not _worked_out(p) and all(x[0] in steady and reachable(x) for x in _columns(p))}
        hidden = role.hidden or any(x[0] not in steady for p in node.expressions if not _worked_out(p)
                                    for x in _columns(p))

        def over(columns: set[Column]) -> set[str]:
            inside = equal(columns)
            return {o for o, col in plain.items() if col in inside}

        mixes = [(text, over({(source, o) for o in cols})) for text, cols in role.mixes]
        for part in parts:
            inside = equal(part)
            known &= {p.alias_or_name for p in node.expressions if _columns(p) and set(_columns(p)) <= inside}
            mixes.append((MIXED.format(what="A rank or a running total", at="PARTITION BY has no key column" if part
                                       else "it has no PARTITION BY"), over(part)))
        if group is not None:
            mixes.append((MIXED.format(what="A total", at="GROUP BY has no key column" if group else
                                       "one value for the whole table"), over({g for g in grouped if g})))
        keyed = None
        if single and not scope.partitions:
            at = {c: o for o, col in plain.items() if col is not None for c in [col[1]]}
            keyed = {at[c] for c in role.keyed} if all(c in at for c in role.keyed) else None

        def select(wanted: list[str]) -> exp.Select:
            return scope.changed(source, role, wanted)

        return _Role(role.alias, same, known, select, keyed, mixes, hidden)


def _without_with(node: exp.Expression, known: dict[str, exp.Expression]) -> exp.Expression:
    """The query with each WITH query written where it is read, so a part of it can stand alone."""
    with_ = node.args.get("with_")
    if with_ is not None:
        if with_.args.get("recursive"):
            raise _Unclear("PRISM cannot follow a query that reads its own rows (WITH RECURSIVE)")
        known = dict(known)
        for cte in with_.expressions:
            known[cte.alias] = _without_with(cte.this, known)
            if sum(1 for _ in known[cte.alias].walk()) > MOST_NODES:
                raise _Unclear("This SQL is too long for PRISM to follow")
        node.set("with_", None)

    def swap(part: exp.Expression) -> exp.Expression:
        if isinstance(part, exp.Query) and part.args.get("with_") is not None:
            return _without_with(part, known)
        if isinstance(part, exp.Table) and part.name in known and not part.db:
            return known[part.name].copy().subquery(part.alias_or_name)
        for name, value in list(part.args.items()):
            for child in value if isinstance(value, list) else [value]:
                if isinstance(child, exp.Expression):
                    new = swap(child)
                    if new is not child:
                        child.replace(new)
        return part

    return swap(node)


def _nothing(wanted: list[str]) -> exp.Select:
    raise _Unclear("nothing is known")


def _column(node: exp.Expression) -> Column | None:
    """The column an expression is, or None when it is worked out from something."""
    node = node.unalias()
    while isinstance(node, exp.Paren):
        node = node.this
    return (node.table, node.name) if isinstance(node, exp.Column) else None


def _columns(node: exp.Expression) -> list[Column]:
    return [(c.table, c.name) for c in node.find_all(exp.Column)]


def _worked_out(node: exp.Expression) -> bool:
    """Whether an expression needs more than one row, or another query, or a parameter."""
    return node.find(exp.AggFunc, exp.Window, exp.Query, exp.Placeholder, exp.Parameter, exp.Unnest,
                     exp.Anonymous) is not None


def _expression_queries(node: exp.Select) -> list[exp.Query]:
    """The queries inside this SELECT's expressions, outermost only (not the ones in FROM and WITH)."""
    found: list[exp.Query] = []

    def walk(part: exp.Expression) -> None:
        if isinstance(part, exp.Query) and not isinstance(part, exp.Subquery):
            found.append(part)
            return
        for child in part.iter_expressions():
            walk(child)

    for name, value in node.args.items():
        if name in ("with_", "from_"):
            continue
        for part in value if isinstance(value, list) else [value]:
            if name == "joins":
                part = part.args.get("on")
            if isinstance(part, exp.Expression):
                walk(part)
    return found


class _Scope:
    """One SELECT: what it reads, how it joins, groups and ranks."""

    def __init__(self, node: exp.Select, rows_of: Callable[[exp.Expression], _Rows]):
        if node.args.get("laterals") or node.args.get("connect") or node.args.get("match"):
            raise _Unclear("PRISM cannot follow this kind of SELECT")
        first = node.args.get("from_")
        self.node = node
        self.nodes: dict[str, exp.Expression] = {} if first is None else {first.this.alias_or_name: first.this}
        self.joins: dict[str, exp.Join] = {}
        for j in node.args.get("joins") or []:
            if (j.args.get("method") or "").upper() in ("ASOF", "NATURAL", "POSITIONAL") or j.args.get("using"):
                raise _Unclear("PRISM cannot follow this kind of join")
            self.nodes[j.this.alias_or_name] = j.this
            self.joins[j.this.alias_or_name] = j
        self.sources = {name: rows_of(n) for name, n in self.nodes.items()}
        order = list(self.nodes)
        self.sides = {name: (j.args.get("side") or "").upper() for name, j in self.joins.items()}
        if any(j.args.get("kind") and j.args["kind"].upper() in ("SEMI", "ANTI") for j in self.joins.values()):
            raise _Unclear("PRISM cannot follow a SEMI or ANTI join")
        ons = [j.args.get("on") for j in self.joins.values()]
        self.compared = [p for on in [*ons, (node.args.get("where") or exp.Where()).this] for p in _equalities(on)]
        self.before = {name: set(order[:i]) for i, name in enumerate(order)}
        if node.args.get("windows"):
            raise _Unclear("PRISM cannot follow a WINDOW clause")
        self.group = self._group()
        self.partitions = self._partitions()

    def _group(self) -> list[exp.Expression] | None:
        """The GROUP BY, an empty list for one total over all rows, or None when rows are not grouped."""
        group = self.node.args.get("group")
        if group is not None:
            if any(group.args.get(a) for a in ("cube", "rollup", "grouping_sets")):
                raise _Unclear("PRISM cannot follow GROUPING SETS, CUBE or ROLLUP")
            if group.args.get("all"):
                return [p.unalias() for p in self.node.expressions if not _has_total(p)]
            return group.expressions
        return [] if any(_has_total(p) for p in self.node.expressions) or self.node.args.get("having") else None

    def _partitions(self) -> list[set[Column]]:
        """What each rank, running total and DISTINCT ON splits the rows by."""
        found = []
        for w in _own(self.node, exp.Window):
            found.append({c for c in map(_column, w.args.get("partition_by") or []) if c})
        on = (self.node.args.get("distinct") or exp.Distinct()).args.get("on")
        if on is not None:
            given = {p.alias_or_name: _column(p) for p in self.node.expressions}
            parts = [_column(p) for p in (on.expressions if isinstance(on, exp.Tuple) else [on])]
            found.append({c if c[0] else given.get(c[1]) or c for c in parts if c})
        return found

    def equal_to(self, source: str) -> Callable[[set[Column]], set[Column]]:
        """Columns with the same value, in each row that has a row of `source`."""
        pairs: list[tuple[Column, Column]] = []
        for name, j in self.joins.items():
            side = self.sides[name]
            if side == "" or (side == "LEFT" and name == source) or (side == "RIGHT" and source in self.before[name]):
                pairs += _equalities(j.args.get("on"))
        if not any(side in ("RIGHT", "FULL") for side in self.sides.values()):
            pairs += _equalities((self.node.args.get("where") or exp.Where()).this)

        def close(columns: set[Column]) -> set[Column]:
            out, size = set(columns), -1
            while size != len(out):
                size = len(out)
                for a, b in pairs:
                    if a in out or b in out:
                        out |= {a, b}
            return out

        return close

    def steady(self, source: str) -> set[str]:
        """The sources whose columns have the same value whether or not `source` has a match."""
        later = [n for n, side in self.sides.items() if side in ("RIGHT", "FULL") and source in self.before[n]]
        if any(self.sides[n] == "FULL" for n in [*later, *([source] if source in self.sides else [])]):
            return set()
        if later:
            return set(self.sources) - self.before[later[-1]]
        if self.sides.get(source) != "LEFT":
            return set(self.sources)
        moving = {source}
        for name, j in self.joins.items():  # in order, so a chain is followed to its end
            if name != source and {t for t, _ in _columns(j.args.get("on") or exp.true())} & moving:
                moving.add(name)
        return set(self.sources) - moving

    # The changed rows of one source ----------------------------------------------------------------
    def _needs(self, source: str, role: _Role, columns: Iterable[Column]) -> list[str] | None:
        """The other sources that must be joined to the changed rows to get `columns`; None when it cannot be done."""
        equal = self.equal_to(source)
        todo = {n for n, c in columns if not any(s == source and x in role.known for s, x in equal({(n, c)}))}
        need: set[str] = set()
        while todo:
            name = todo.pop()
            if name == source or name not in self.sources:
                return None
            if name in need:
                continue
            if any(r.alias == role.alias for r in self.sources[name].roles) or \
                    any(s in ("RIGHT", "FULL") for s in self.sides.values()):
                return None
            need.add(name)
            for other in ([name] if name in self.joins else []) + ([source] if source in self.joins else []):
                on = self.joins[other].args.get("on")
                if on is None or _worked_out(on) or any(t == source and c not in role.known for t, c in _columns(on)):
                    return None
                todo |= {t for t, _ in _columns(on)} - {source}
        return [n for n in self.nodes if n in need or n == source]

    def reachable(self, source: str, role: _Role) -> Callable[[Column], bool]:
        seen: dict[Column, bool] = {}

        def ok(column: Column) -> bool:
            if column not in seen:
                seen[column] = self._needs(source, role, [column]) is not None
            return seen[column]

        return ok

    def changed(self, source: str, role: _Role, wanted: list[str]) -> exp.Select:
        """The `wanted` output columns of the rows that a changed row of `source` reaches."""
        given = {p.alias_or_name: p.unalias() for p in self.node.expressions}
        equal = self.equal_to(source)
        order = self._needs(source, role, [x for w in wanted for x in _columns(given[w])])
        assert order is not None
        asked: set[str] = set()

        def own(node: exp.Expression) -> exp.Expression:
            """The expression with columns of the changed rows in place of equal ones, so fewer joins are needed."""
            def swap(n: exp.Expression) -> exp.Expression:
                if not isinstance(n, exp.Column):
                    return n
                here = sorted(c for s, c in equal({(n.table, n.name)}) if s == source and c in role.known)
                if n.table == source or here:
                    name = n.name if n.table == source and n.name in role.known else here[0]
                    asked.add(name)
                    return exp.column(name, source)
                return n
            return node.copy().transform(swap)

        columns = [exp.alias_(own(given[w]), w) for w in wanted]
        ons: list[tuple[str, str, exp.Expression | None]] = []
        for i, name in enumerate(order):
            j = self.joins.get(name)
            on = None if j is None else j.args.get("on")
            usable = on is not None and not _worked_out(on) and all(
                t in order and (t != source or c in role.known) for t, c in _columns(on))
            asked |= {c for t, c in _columns(on) if t == source} if usable else set()
            side = "LEFT" if j is not None and self.sides[name] == "LEFT" and name != source else ""
            ons.append((name, side, on.copy() if usable else None))
        inner = role.select(sorted(asked)) if asked else role.select(sorted(role.known)[:1])

        def table(name: str) -> exp.Expression:
            if name != source:
                return self.nodes[name].copy()
            reads = self.nodes[name]
            if isinstance(reads, exp.Table) and reads.name == role.alias and role.keyed:
                return reads.copy()  # the input itself: its name stands for the changed rows
            return inner.subquery(name)

        out = exp.select(*columns).from_(table(order[0]))
        for name, side, on in ons[1:]:
            out = out.join(table(name), on=on, join_type=side or ("inner" if on is not None else "cross"))
        return out


def _own(node: exp.Select, kind: type[exp.Expression]) -> list[exp.Expression]:
    """The nodes of a kind in this SELECT's own expressions, not in the queries it reads."""
    found: list[exp.Expression] = []

    def walk(part: exp.Expression) -> None:
        if isinstance(part, exp.Query):
            return
        if isinstance(part, kind):
            found.append(part)
        for child in part.iter_expressions():
            walk(child)

    for name, value in node.args.items():
        if name not in ("with_", "from_", "joins"):
            for part in value if isinstance(value, list) else [value]:
                if isinstance(part, exp.Expression):
                    walk(part)
    return found


def _has_total(node: exp.Expression) -> bool:
    """Whether an output column is a total over the group: an aggregate that is not a window."""
    if isinstance(node, exp.Query):
        return False
    if isinstance(node, exp.Window):
        return any(_has_total(c) for c in node.this.iter_expressions())
    return isinstance(node, exp.AggFunc) or any(_has_total(c) for c in node.iter_expressions())


def _equalities(on: exp.Expression | None) -> list[tuple[Column, Column]]:
    """`a.x = b.y` in a condition, for the parts that must all hold."""
    if on is None:
        return []
    out = []
    for part in on.flatten() if isinstance(on, exp.And) else [on]:
        while isinstance(part, exp.Paren):
            part = part.this
        if isinstance(part, exp.And):
            out += _equalities(part)
        elif isinstance(part, exp.EQ):
            a, b = _column(part.left), _column(part.right)
            if a and b:
                out.append((a, b))
    return out
