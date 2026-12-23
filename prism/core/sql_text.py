"""Where each piece of a SELECT sits in the text a person wrote, and small changes made right there (D197).

A parser gives the meaning of a query but not its layout, so writing the tree back would lose line breaks, comments and
short forms such as `x::date`. This module works on the text itself: `SqlText.places` finds the columns, joins and
conditions of each SELECT, and `SqlText.edited` cuts and adds only the characters asked for. It finds places by the words
of the query alone, so the caller checks what comes out against the parser (`sql_view.change`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlglot.dialects import DuckDB
from sqlglot.errors import SqlglotError
from sqlglot.tokens import Token, TokenType as T

Span = tuple[int, int]  # token places, the end not included
Cut = tuple[int, int, str]  # character places, and the new text

MARK = "__prism_select_"
_GAP = re.compile(r"(?:\s|--[^\n]*|/\*.*?\*/)*", re.S)
_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
_REST_OF_LINE = re.compile(r"[ \t]*(--[^\n]*|/\*[^\n]*?\*/[ \t]*)?(?=\n|$)")
_OPEN = {T.L_PAREN, T.L_BRACKET, T.L_BRACE, T.CASE}
_CLOSE = {T.R_PAREN, T.R_BRACKET, T.R_BRACE, T.END}
_CLAUSES = {T.FROM, T.WHERE, T.GROUP_BY, T.HAVING, T.QUALIFY, T.WINDOW, T.ORDER_BY, T.LIMIT, T.OFFSET, T.FETCH}
_ENDS = {T.UNION, T.EXCEPT, T.INTERSECT, T.SEMICOLON}
_SIDES = {T.LEFT, T.RIGHT, T.FULL, T.INNER, T.OUTER}
_BEFORE_JOIN = _SIDES | {T.CROSS, T.NATURAL, T.ASOF, T.SEMI, T.ANTI}


class NoPlace(ValueError):
    """The text could not be cut into places."""


@dataclass
class JoinPlace:
    start: int  # the first word, such as LEFT
    word: int  # the JOIN word
    on: Span | None


@dataclass
class Place:
    """One SELECT. `clauses` holds the words after each clause word; `end` is where the SELECT ends."""

    columns: list[Span] = field(default_factory=list)
    joins: list[JoinPlace] = field(default_factory=list)
    clauses: dict[T, Span] = field(default_factory=dict)
    end: int = 0


class SqlText:
    def __init__(self, text: str):
        self.text = text
        try:
            self.tokens: list[Token] = DuckDB().tokenize(text)
        except SqlglotError as exc:
            raise NoPlace("cannot be cut into words") from exc
        edges = [0, *(e for t in self.tokens for e in (t.start, t.end + 1)), len(text)]
        self._gaps = [text[a:b] for a, b in zip(edges[::2], edges[1::2])]
        if not all(_GAP.fullmatch(g) for g in self._gaps):
            raise NoPlace("has text that was not read")
        self.has_comments = any(g.strip() for g in self._gaps)

    # Finding -------------------------------------------------------------------------------------

    def marked(self) -> str:
        """The text with an extra first column in each SELECT that names the SELECT, so that a parsed one can be found
        here again."""
        cuts = []
        for n, i in enumerate(self._selects()):
            at = self.tokens[self._first_column(i) - 1].end + 1
            cuts.append((at, at, f" {MARK}{n},"))
        return self.edited(cuts)

    def place(self, n: int) -> Place:
        """The places of the SELECT that `marked` gave the number n."""
        first = self._first_column(self._selects()[n])
        place, clause, start = Place(), None, first
        for i, tok in self._level(first, len(self.tokens)):
            if tok.token_type in _ENDS:
                place.end = i
                break
            if tok.token_type in _CLAUSES and not self._is_name(i) and not (
                    tok.token_type == T.FROM and self._type(i - 1) == T.DISTINCT):  # IS DISTINCT FROM
                self._close(place, clause, (start, i))
                clause, start = tok.token_type, i + 1
        else:
            place.end = self._stop(first)
        self._close(place, clause, (start, place.end))
        if T.FROM in place.clauses:
            place.joins = self._joins(place.clauses[T.FROM])
        return place

    def conditions(self, span: Span) -> list[Span]:
        """A condition cut at each AND, also inside brackets around a list of ANDs."""
        lo, hi = span
        found, start, between = [], lo, 0
        for i, tok in self._level(lo, hi):
            if tok.token_type in (T.OR, T.XOR):
                return [span]
            if tok.token_type == T.BETWEEN:
                between += 1
            elif tok.token_type == T.AND and between:
                between -= 1
            elif tok.token_type == T.AND:
                found.append((start, i))
                start = i + 1
        found.append((start, hi))
        if len(found) > 1:
            return [c for piece in found for c in self.conditions(piece)]
        if hi - lo > 2 and self._type(lo) == T.L_PAREN and self._stop(lo + 1) == hi - 1:
            inner = self.conditions((lo + 1, hi - 1))
            if len(inner) > 1:
                return inner
        return found

    def sides(self, span: Span) -> tuple[Span, Span] | None:
        """The two sides of `a = b`."""
        at = [i for i, tok in self._level(*span) if tok.token_type == T.EQ]
        return ((span[0], at[0]), (at[0] + 1, span[1])) if len(at) == 1 else None

    def alias(self, span: Span) -> tuple[Span, int | None]:
        """A column cut into its expression and the place of its name, for a column that is known to have one."""
        lo, hi = span
        has_as = hi - lo > 2 and self._type(hi - 2) == T.ALIAS
        return (lo, hi - 2 if has_as else hi - 1), hi - 1

    def words(self, span: Span) -> str:
        """The text on one line and without comments."""
        out = ""
        for i in range(*span):
            in_bracket = "\n" in self._gaps[i] and (self._type(i - 1) == T.L_PAREN or self._type(i) == T.R_PAREN)
            out += (" " if i > span[0] and self._gaps[i] and not in_bracket else "") + self.text[self.tokens[i].start:self.tokens[i].end + 1]
        return out

    def _type(self, i: int) -> T | None:
        return self.tokens[i].token_type if 0 <= i < len(self.tokens) else None

    def _is_name(self, i: int) -> bool:
        return self._type(i - 1) == T.DOT

    def _selects(self) -> list[int]:
        return [i for i, t in enumerate(self.tokens) if t.token_type == T.SELECT and not self._is_name(i)]

    def _level(self, lo: int, hi: int):
        """The tokens of one level: what is inside brackets or CASE ... END is passed over."""
        depth = 0
        for i in range(lo, hi):
            step = self._step(i)
            depth += step
            if depth < 0:
                return
            if not step and depth == 0:
                yield i, self.tokens[i]

    def _stop(self, lo: int) -> int:
        """The place of the bracket that closes the level of `lo`, or the end."""
        depth = 0
        for i in range(lo, len(self.tokens)):
            depth += self._step(i)
            if depth < 0:
                return i
        return len(self.tokens)

    def _step(self, i: int) -> int:
        kind = self.tokens[i].token_type
        return 0 if self._is_name(i) else (kind in _OPEN) - (kind in _CLOSE)

    def _first_column(self, select: int) -> int:
        i = select + 1
        if self._type(i) == T.ALL:
            return i + 1
        if self._type(i) == T.DISTINCT:
            i += 1
            if self._type(i) == T.ON:
                i = self._stop(i + 2) + 1
        return i

    def _close(self, place: Place, clause: T | None, span: Span) -> None:
        if clause is not None:
            place.clauses[clause] = span
            return
        start = span[0]
        for i, tok in self._level(*span):
            if tok.token_type == T.COMMA:
                place.columns.append((start, i))
                start = i + 1
        if start < span[1]:  # DuckDB allows a comma after the last column
            place.columns.append((start, span[1]))

    def _joins(self, span: Span) -> list[JoinPlace]:
        level = [i for i, _ in self._level(*span)]
        starts = []
        for i in level:
            if self._type(i) == T.JOIN and not self._is_name(i):
                first = i
                while first - 1 > span[0] and self._type(first - 1) in _BEFORE_JOIN:
                    first -= 1
                starts.append((first, i))
            elif self._type(i) == T.COMMA:
                starts.append((i, i))
        found = []
        for (first, word), after in zip(starts, [*(s for s, _ in starts[1:]), span[1]]):
            on = next((i for i in level if word < i < after and self._type(i) == T.ON), None)
            found.append(JoinPlace(first, word, (on + 1, after) if on else None))
        return found

    # Changing ------------------------------------------------------------------------------------

    def edited(self, cuts: list[Cut]) -> str:
        out, last = [], 0
        for start, end, new in sorted(cuts, key=lambda c: (c[0], c[1])):
            out += [self.text[last:max(start, last)], new]
            last = max(last, end)
        return "".join(out) + self.text[last:]

    def chars(self, span: Span) -> tuple[int, int]:
        return self.tokens[span[0]].start, self.tokens[span[1] - 1].end + 1

    def replace(self, span: Span, new: str) -> list[Cut]:
        """Comments inside the replaced words are kept behind the new ones."""
        start, end = self.chars(span)
        kept = [c for i in range(span[0] + 1, span[1]) for c in _COMMENT.findall(self._gaps[i])]
        for c in kept:
            new += f" {c}" if c.startswith("/*") else f" /* {c[2:].strip().replace('*/', '')} */"
        return [(start, end, new)]

    def wrap(self, span: Span) -> list[Cut]:
        start, end = self.chars(span)
        return [(start, start, "("), (end, end, ")")]

    def add_column(self, place: Place, new: str) -> list[Cut]:
        last = place.columns[-1]
        start, end = self.chars(last)
        comma = self._type(last[1]) == T.COMMA
        if comma:
            end = self.tokens[last[1]].end + 1
        before, tail = self._before(start), self._after_comment(end)
        if before.strip() == ",":  # each line starts with its comma
            return [(tail, tail, f"\n{before}{new}")]
        if before.strip() and tail == end:
            return [(end, end, f"{'' if comma else ','} {new}")]
        put = f"\n{before if not before.strip() else self._indent(start) + '  '}{new}"
        return [(tail, tail, put)] if comma else [(end, end, ","), (tail, tail, put)]

    def remove_column(self, place: Place, n: int) -> list[Cut]:
        after = place.columns[n][1]
        return self._remove(place.columns[n], after if self._type(after) == T.COMMA else None,
                            place.columns[n][0] - 1 if n else None)

    def add_condition(self, span: Span, new: str) -> list[Cut]:
        """Put `AND new` behind a list of conditions, on its own line when the last one has its own line."""
        end = self.chars(span)[1]
        ands = [i for i in range(*span) if self._type(i) == T.AND]
        before = self._before(self.tokens[ands[-1]].start) if ands else "x"
        tail = self._after_comment(end)
        if before.strip() and tail == end:
            return [(end, end, f" AND {new}")]
        return [(tail, tail, f"\n{before if not before.strip() else self._indent(end) + '  '}AND {new}")]

    def add_where(self, place: Place, new: str) -> list[Cut]:
        """A WHERE behind the FROM clause, on its own line when FROM has one."""
        start, stop = place.clauses.get(T.FROM, (place.columns[0][0], place.columns[-1][1]))
        end = self.tokens[stop - 1].end + 1
        tail = self._after_comment(end)
        before = self._before(self.tokens[start - 1].start)
        if before.strip() and tail == end:
            return [(end, end, f" WHERE {new}")]
        return [(tail, tail, f"\n{before if not before.strip() else self._indent(end)}WHERE {new}")]

    def remove_condition(self, span: Span) -> list[Cut]:
        lo, hi = span
        return self._remove(span, hi if self._type(hi) == T.AND else None, lo - 1 if self._type(lo - 1) == T.AND else None)

    def remove_where(self, place: Place) -> list[Cut]:
        lo, hi = place.clauses[T.WHERE]
        return self._cut(*self.chars((lo - 1, hi)))

    def _remove(self, span: Span, after: int | None, before: int | None) -> list[Cut]:
        """Cut a piece and the comma or AND that joins it to the others. A comment on the line of the piece goes too."""
        start, end = self.chars(span)
        joined = before is not None and not _COMMENT.search(self._gaps[span[0]])
        if after is not None and (not joined or not self._before(start).strip()):
            return self._cut(start, self.tokens[after].end + 1)
        if joined:
            return self._cut(self.tokens[before].start, end)
        cuts = self._cut(start, end)
        if before is not None:
            cuts.append((self.tokens[before].start, self.tokens[before].end + 1, ""))
        return cuts

    def _cut(self, start: int, end: int) -> list[Cut]:
        rest = _REST_OF_LINE.match(self.text, end)
        if rest and not self._before(start).strip():  # it has its own line
            return [(self.text.rfind("\n", 0, start) + 1, min(rest.end() + 1, len(self.text)), "")]
        if rest and "\n" in self.text[start:end] and rest.group(1):  # the comment beside the last line of the piece
            return [(start, rest.end(), "")]
        if self.text[end:end + 1] == " " and self.text[start - 1:start].isspace():
            end += 1
        return [(start, end, "")]

    def _before(self, at: int) -> str:
        return self.text[self.text.rfind("\n", 0, at) + 1:at]

    def _indent(self, at: int) -> str:
        return re.match(r"[ \t]*", self._before(at)).group()

    def _after_comment(self, end: int) -> int:
        """Behind a comment that ends the line, or `end` when there is none."""
        rest = _REST_OF_LINE.match(self.text, end)
        return rest.end() if rest and rest.group(1) else end
