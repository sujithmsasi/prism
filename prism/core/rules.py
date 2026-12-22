"""Row-level business rules: a small, safe SQL-style condition language evaluated on typed rows (D30).

A rule is a boolean expression every row must meet, for example
    net_amount = gross_amount - fee_amount
    currency_code IN ('EUR', 'GBP', 'USD') AND gross_amount >= 0
    payout_status IS NOT NULL OR batch_number BETWEEN 1 AND 999

Supported: column names, numbers, 'strings', TRUE, FALSE, NULL; + - * / % ||; = == != <> < <= > >=;
AND, OR, NOT; IS [NOT] NULL; [NOT] IN (...); [NOT] BETWEEN a AND b; [NOT] LIKE 'pat%'; parentheses; and the
functions ABS, ROUND, COALESCE, UPPER, LOWER, LENGTH, TRIM. Nothing is passed to eval or a database.
As in a SQL CHECK constraint, a row fails only when the rule is FALSE; an unknown (NULL) result passes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Callable


# Business tests implemented in code instead of as a row condition (see prism.core.checks.BUSINESS_TESTS).
# Tests written in code, and the base columns each one reads
NAMED_TESTS = {"batch_balances_to_payout": ("merchant_account", "batch_number", "net_credit", "net_debit",
                                            "journal_type")}


class RuleError(ValueError):
    """The rule cannot be parsed or names an unknown column."""


_TOKEN = re.compile(r"""
    \s*(?:
      (?P<num>\d+\.\d*|\.\d+|\d+)
    | (?P<str>'(?:[^']|'')*')
    | (?P<op><=|>=|<>|!=|==|\|\||[=<>+\-*/%(),])
    | (?P<name>[A-Za-z_][A-Za-z0-9_]*|"[^"]+")
    )""", re.X)

KEYWORDS = {"AND", "OR", "NOT", "IS", "NULL", "IN", "BETWEEN", "LIKE", "TRUE", "FALSE"}


@dataclass
class _Tok:
    kind: str  # num, str, op, name, kw, end
    value: Any


def _tokens(text: str) -> list[_Tok]:
    out, pos = [], 0
    text = text.strip().rstrip(";")
    while text[pos:].strip():
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise RuleError(f"unexpected text at {text[pos:pos + 12]!r}")
        pos = m.end()
        if m.group("num"):
            out.append(_Tok("num", Decimal(m.group("num"))))
        elif m.group("str"):
            out.append(_Tok("str", m.group("str")[1:-1].replace("''", "'")))
        elif m.group("op"):
            out.append(_Tok("op", m.group("op")))
        else:
            word = m.group("name")
            if word.startswith('"'):
                out.append(_Tok("name", word[1:-1]))
            elif word.upper() in KEYWORDS:
                out.append(_Tok("kw", word.upper()))
            else:
                out.append(_Tok("name", word))
    out.append(_Tok("end", None))
    return out


Node = Callable[[dict[str, Any]], Any]


def _num(v: Any) -> Any:
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    return v


def _cmp_pair(a: Any, b: Any) -> tuple[Any, Any]:
    a, b = _num(a), _num(b)
    if isinstance(a, (date, datetime)) and isinstance(b, str):
        a = a.isoformat()
    if isinstance(b, (date, datetime)) and isinstance(a, str):
        b = b.isoformat()
    if isinstance(a, str) and isinstance(b, Decimal):
        try:
            a = Decimal(a)
        except InvalidOperation:
            b = str(b)
    if isinstance(b, str) and isinstance(a, Decimal):
        try:
            b = Decimal(b)
        except InvalidOperation:
            a = str(a)
    return a, b


def _and(a: Any, b: Any) -> Any:
    if a is False or b is False:
        return False
    if a is None or b is None:
        return None
    return True


def _or(a: Any, b: Any) -> Any:
    if a is True or b is True:
        return True
    if a is None or b is None:
        return None
    return False


def _like(value: Any, pattern: Any) -> Any:
    if value is None or pattern is None:
        return None
    rx = "".join(".*" if ch == "%" else "." if ch == "_" else re.escape(ch) for ch in str(pattern))
    return re.fullmatch(rx, str(value), re.S) is not None


def _arith(op: str, a: Any, b: Any) -> Any:
    if a is None or b is None:
        return None
    if op == "||":
        return f"{a}{b}"
    a, b = _num(a), _num(b)
    try:
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return None if b == 0 else a / b
        if op == "%":
            return None if b == 0 else a % b
    except TypeError as exc:
        raise RuleError(f"cannot apply {op} to {type(a).__name__} and {type(b).__name__}") from exc
    raise RuleError(f"unknown operator {op}")


def _compare(op: str, a: Any, b: Any) -> Any:
    if a is None or b is None:
        return None
    a, b = _cmp_pair(a, b)
    try:
        return {"=": a == b, "==": a == b, "!=": a != b, "<>": a != b}[op] if op in ("=", "==", "!=", "<>") else \
            {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    except TypeError:
        return False


FUNCTIONS: dict[str, Callable[..., Any]] = {
    "ABS": lambda v: None if v is None else abs(_num(v)),
    "ROUND": lambda v, n=Decimal(0): None if v is None else round(_num(v), int(n)),
    "COALESCE": lambda *vs: next((v for v in vs if v is not None), None),
    "UPPER": lambda v: None if v is None else str(v).upper(),
    "LOWER": lambda v: None if v is None else str(v).lower(),
    "LENGTH": lambda v: None if v is None else Decimal(len(str(v))),
    "TRIM": lambda v: None if v is None else str(v).strip(),
}


class _Parser:
    def __init__(self, text: str, columns: set[str] | None):
        self.toks = _tokens(text)
        self.i = 0
        self.columns = columns
        self.used: set[str] = set()

    def peek(self) -> _Tok:
        return self.toks[self.i]

    def take(self) -> _Tok:
        tok = self.toks[self.i]
        self.i += 1
        return tok

    def accept(self, kind: str, value: Any = None) -> bool:
        tok = self.peek()
        if tok.kind == kind and (value is None or tok.value == value):
            self.i += 1
            return True
        return False

    def expect(self, kind: str, value: Any = None) -> _Tok:
        tok = self.take()
        if tok.kind != kind or (value is not None and tok.value != value):
            raise RuleError(f"expected {value or kind}, found {tok.value!r}" if tok.kind != "end"
                            else f"expected {value or kind} at the end of the rule")
        return tok

    def parse(self) -> Node:
        node = self.or_()
        if self.peek().kind != "end":
            raise RuleError(f"unexpected {self.peek().value!r}")
        return node

    def or_(self) -> Node:
        node = self.and_()
        while self.accept("kw", "OR"):
            left, right = node, self.and_()
            node = lambda r, left=left, right=right: _or(left(r), right(r))
        return node

    def and_(self) -> Node:
        node = self.not_()
        while self.accept("kw", "AND"):
            left, right = node, self.not_()
            node = lambda r, left=left, right=right: _and(left(r), right(r))
        return node

    def not_(self) -> Node:
        if self.accept("kw", "NOT"):
            inner = self.not_()
            return lambda r: None if (v := inner(r)) is None else not v
        return self.predicate()

    def predicate(self) -> Node:
        left = self.additive()
        tok = self.peek()
        if tok.kind == "op" and tok.value in ("=", "==", "!=", "<>", "<", "<=", ">", ">="):
            op = self.take().value
            right = self.additive()
            return lambda r: _compare(op, left(r), right(r))
        if self.accept("kw", "IS"):
            negate = self.accept("kw", "NOT")
            self.expect("kw", "NULL")
            return (lambda r: left(r) is not None) if negate else (lambda r: left(r) is None)
        negate = self.accept("kw", "NOT")
        if self.accept("kw", "IN"):
            self.expect("op", "(")
            items = [self.additive()]
            while self.accept("op", ","):
                items.append(self.additive())
            self.expect("op", ")")

            def in_(r: dict[str, Any]) -> Any:
                v = left(r)
                if v is None:
                    return None
                hit = any(_compare("=", v, item(r)) for item in items)
                return not hit if negate else hit
            return in_
        if self.accept("kw", "BETWEEN"):
            low = self.additive()
            self.expect("kw", "AND")
            high = self.additive()

            def between(r: dict[str, Any]) -> Any:
                v = _and(_compare(">=", left(r), low(r)), _compare("<=", left(r), high(r)))
                return None if v is None else (not v if negate else v)
            return between
        if self.accept("kw", "LIKE"):
            pattern = self.additive()

            def like(r: dict[str, Any]) -> Any:
                v = _like(left(r), pattern(r))
                return None if v is None else (not v if negate else v)
            return like
        if negate:
            raise RuleError("NOT must be followed by IN, BETWEEN or LIKE here")
        return left

    def additive(self) -> Node:
        node = self.term()
        while self.peek().kind == "op" and self.peek().value in ("+", "-", "||"):
            op = self.take().value
            left, right = node, self.term()
            node = lambda r, op=op, left=left, right=right: _arith(op, left(r), right(r))
        return node

    def term(self) -> Node:
        node = self.unary()
        while self.peek().kind == "op" and self.peek().value in ("*", "/", "%"):
            op = self.take().value
            left, right = node, self.unary()
            node = lambda r, op=op, left=left, right=right: _arith(op, left(r), right(r))
        return node

    def unary(self) -> Node:
        if self.accept("op", "-"):
            inner = self.unary()
            return lambda r: None if (v := inner(r)) is None else -_num(v)
        if self.accept("op", "+"):
            return self.unary()
        return self.atom()

    def atom(self) -> Node:
        tok = self.take()
        if tok.kind in ("num", "str"):
            value = tok.value
            return lambda r: value
        if tok.kind == "kw" and tok.value in ("TRUE", "FALSE", "NULL"):
            value = {"TRUE": True, "FALSE": False, "NULL": None}[tok.value]
            return lambda r: value
        if tok.kind == "op" and tok.value == "(":
            node = self.or_()
            self.expect("op", ")")
            return node
        if tok.kind == "name":
            if self.accept("op", "("):
                fn = FUNCTIONS.get(tok.value.upper())
                if fn is None:
                    raise RuleError(f"unknown function {tok.value}; use one of {', '.join(FUNCTIONS)}")
                args: list[Node] = []
                if not self.accept("op", ")"):
                    args.append(self.or_())
                    while self.accept("op", ","):
                        args.append(self.or_())
                    self.expect("op", ")")
                return lambda r: fn(*(a(r) for a in args))
            name = tok.value
            if self.columns is not None and name not in self.columns:
                raise RuleError(f"unknown column {name!r}")
            self.used.add(name)
            return lambda r: r.get(name)
        raise RuleError(f"unexpected {tok.value!r}" if tok.kind != "end" else "the rule ends too early")


@dataclass
class CompiledRule:
    text: str
    columns: set[str]
    _node: Node

    def holds(self, row: dict[str, Any]) -> bool:
        """False only when the rule is definitely false for this row (NULL counts as passing)."""
        try:
            return self._node(row) is not False
        except (RuleError, InvalidOperation, ArithmeticError):
            return False


def compile_rule(text: str, columns: set[str] | None = None) -> CompiledRule:
    if not text or not text.strip():
        raise RuleError("the rule is empty")
    parser = _Parser(text, columns)
    node = parser.parse()
    if not parser.used:
        raise RuleError("the rule does not use any column")
    return CompiledRule(text, parser.used, node)


def failing_rows(rule: CompiledRule, rows: list[dict[str, Any]]) -> list[int]:
    """1-based numbers of the rows where the rule is false."""
    return [i for i, r in enumerate(rows, 1) if not rule.holds(r)]
