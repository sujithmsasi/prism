"""The small condition language of workflows (D94, D117): `when` on nodes, branch cases and parameter values.

Parsed and checked by core, never `eval`'d, so every condition can be shown in the UI, run locally and rendered
for an orchestrator later.

- Values: `params.<name>` or `:name`, `business_date`, `calendar.is_month_end`, `calendar.is_business_day`,
  and node results `nodes.<name>.status`, `.rows_written`, `.rows_read`, `.controls.max_severity`,
  `.duration_minutes`.
- Operators: `==`, `!=`, `<`, `<=`, `>`, `>=`, `in [..]`, `and`, `or`, `not`, parentheses.
- Literals: 'strings', numbers, true, false, null.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

NODE_FIELDS = {"status", "rows_written", "rows_read", "controls.max_severity", "duration_minutes"}
CALENDAR = {"is_month_end", "is_business_day"}
TOKEN = re.compile(r"""\s*(?:
    (?P<num>-?\d+(?:\.\d+)?)
  | (?P<str>'(?:[^']|'')*')
  | (?P<op>==|!=|<=|>=|<|>|\(|\)|\[|\]|,)
  | (?P<param>:[A-Za-z_][A-Za-z0-9_]*)
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)
)""", re.X)


class ConditionError(ValueError):
    """A condition that does not parse or names something unknown."""


@dataclass
class Ref:
    path: str


def _tokens(text: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    text = text.strip()
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise ConditionError(f"cannot read the condition at: {text[pos:pos + 20]!r}")
        kind = m.lastgroup or ""
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, text: str) -> None:
        self.toks = _tokens(text)
        self.i = 0

    def peek(self) -> tuple[str, str] | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self, value: str | None = None) -> tuple[str, str]:
        tok = self.peek()
        if tok is None or (value is not None and tok[1].lower() != value):
            raise ConditionError(f"expected {value or 'a value'}" + (f", found {tok[1]!r}" if tok else " at the end"))
        self.i += 1
        return tok

    def is_word(self, word: str) -> bool:
        tok = self.peek()
        return tok is not None and tok[0] == "name" and tok[1].lower() == word

    def parse(self) -> Any:
        tree = self.or_()
        if self.peek() is not None:
            raise ConditionError(f"unexpected {self.peek()[1]!r}")  # type: ignore[index]
        return tree

    def or_(self) -> Any:
        left = self.and_()
        while self.is_word("or"):
            self.take()
            left = ("or", left, self.and_())
        return left

    def and_(self) -> Any:
        left = self.not_()
        while self.is_word("and"):
            self.take()
            left = ("and", left, self.not_())
        return left

    def not_(self) -> Any:
        if self.is_word("not"):
            self.take()
            return ("not", self.not_())
        return self.compare()

    def compare(self) -> Any:
        left = self.value()
        tok = self.peek()
        if tok and tok[0] == "op" and tok[1] in ("==", "!=", "<", "<=", ">", ">="):
            self.take()
            return (tok[1], left, self.value())
        if self.is_word("in"):
            self.take()
            self.take("[")
            items = [self.value()]
            while self.peek() and self.peek()[1] == ",":  # type: ignore[index]
                self.take(",")
                items.append(self.value())
            self.take("]")
            return ("in", left, items)
        return left

    def value(self) -> Any:
        tok = self.take()
        kind, text = tok
        if kind == "op" and text == "(":
            inner = self.or_()
            self.take(")")
            return inner
        if kind == "num":
            return float(text) if "." in text else int(text)
        if kind == "str":
            return text[1:-1].replace("''", "'")
        if kind == "param":
            return Ref("params." + text[1:])
        if kind == "name":
            low = text.lower()
            if low in ("true", "false"):
                return low == "true"
            if low == "null":
                return None
            if low in ("and", "or", "not", "in"):
                raise ConditionError(f"unexpected {text!r}")
            return Ref(text)
        raise ConditionError(f"unexpected {text!r}")


def parse(text: str) -> Any:
    if not (text or "").strip():
        raise ConditionError("the condition is empty")
    return _Parser(text).parse()


def refs(tree: Any) -> list[str]:
    if isinstance(tree, Ref):
        return [tree.path]
    if isinstance(tree, tuple):
        return [r for part in tree[1:] for r in refs(part)]
    if isinstance(tree, list):
        return [r for part in tree for r in refs(part)]
    return []


def rename_node(text: str, old: str, new: str) -> str:
    """The condition with references to node `old` renamed to `new`; quoted text is left alone.

    A condition that does not tokenise is returned unchanged (the save then reports it)."""
    out, pos = [], 0
    stripped = text
    while pos < len(stripped):
        m = TOKEN.match(stripped, pos)
        if not m or m.end() == pos:
            if stripped[pos:].strip() == "":
                out.append(stripped[pos:])
                break
            return text
        kind = m.lastgroup or ""
        piece = m.group(0)
        if kind == "name":
            value = m.group("name")
            if value == f"nodes.{old}" or value.startswith(f"nodes.{old}."):
                piece = piece.replace(value, f"nodes.{new}" + value[len(f"nodes.{old}"):], 1)
        out.append(piece)
        pos = m.end()
    return "".join(out)


def check(text: str, *, params: set[str], nodes: set[str]) -> list[str]:
    """Problems with a condition: syntax, unknown parameters, nodes or fields. Empty when it is fine."""
    try:
        tree = parse(text)
    except ConditionError as exc:
        return [str(exc)]
    out = []
    for path in refs(tree):
        head, _, rest = path.partition(".")
        if head == "params":
            if rest not in params and rest not in ("business_date", "run_id"):
                out.append(f"unknown parameter {rest!r}")
        elif head == "calendar":
            if rest not in CALENDAR:
                out.append(f"unknown calendar fact {rest!r} (use {', '.join(sorted(CALENDAR))})")
        elif head == "nodes":
            node, _, field = rest.partition(".")
            if node not in nodes:
                out.append(f"unknown node {node!r}")
            elif field not in NODE_FIELDS:
                out.append(f"unknown node field {field!r} (use {', '.join(sorted(NODE_FIELDS))})")
        elif path not in ("business_date", "run_id"):
            out.append(f"unknown name {path!r}")
    return out


def calendar_facts(business_date: date) -> dict[str, bool]:
    from datetime import timedelta

    return {"is_month_end": (business_date + timedelta(days=1)).month != business_date.month,
            "is_business_day": business_date.weekday() < 5}


def _lookup(path: str, ctx: dict[str, Any]) -> Any:
    head, _, rest = path.partition(".")
    if head == "params":
        return ctx["params"].get(rest)
    if head == "calendar":
        return ctx["calendar"].get(rest)
    if head == "nodes":
        node, _, field = rest.partition(".")
        result = ctx["nodes"].get(node) or {}
        if field == "controls.max_severity":
            return result.get("max_severity", "none")
        return result.get(field)
    if path == "business_date":
        return ctx["params"].get("business_date")
    if path == "run_id":
        return ctx["params"].get("run_id")
    raise ConditionError(f"unknown name {path!r}")


def _norm(v: Any) -> Any:
    return v.isoformat() if isinstance(v, date) else v


def evaluate(text: str, ctx: dict[str, Any]) -> bool:
    """ctx: params (name -> value), calendar (fact -> bool), nodes (name -> result dict)."""
    def ev(t: Any) -> Any:
        if isinstance(t, Ref):
            return _norm(_lookup(t.path, ctx))
        if isinstance(t, tuple):
            op = t[0]
            if op == "or":
                return bool(ev(t[1])) or bool(ev(t[2]))
            if op == "and":
                return bool(ev(t[1])) and bool(ev(t[2]))
            if op == "not":
                return not bool(ev(t[1]))
            if op == "in":
                return ev(t[1]) in [ev(x) for x in t[2]]
            a, b = ev(t[1]), ev(t[2])
            if op == "==":
                return a == b
            if op == "!=":
                return a != b
            if a is None or b is None:
                return False
            try:
                return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
            except TypeError as exc:
                raise ConditionError(f"cannot compare {a!r} and {b!r}") from exc
        if isinstance(t, list):
            return [ev(x) for x in t]
        return t
    return bool(ev(parse(text)))
