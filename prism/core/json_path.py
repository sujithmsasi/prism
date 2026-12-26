"""Read a value out of a JSON record by its path, and write it as the raw text staging types (D177).

A path is a small part of JSONPath: `$` is the whole record, `$.site.code` a field inside an object, and
`$['a name']` a field whose name is not a plain word. There are no wildcards, list positions or filters: a list
stays one value, written as JSON text.

Numbers are never turned into Python floats. `loads` keeps every number as the text the source sent (`Number`), so an
amount such as 10.50 reaches its decimal column digit for digit.

Shared by every connector that reads JSON.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_STEP = re.compile(r"\.([A-Za-z_][A-Za-z0-9_-]*)|\['((?:[^'\\]|\\.)+)'\]")


class PathError(ValueError):
    """A path PRISM cannot read; the message is safe to show."""


class Number(str):
    """A JSON number, kept as the text the source sent."""

    __slots__ = ()


class _Missing:
    """No such field, which is not the same as a field sent as null."""

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return "MISSING"


MISSING = _Missing()


@lru_cache(maxsize=4096)
def parse_path(text: str) -> tuple[str, ...]:
    """The field names of a path, outermost first; `$` is the empty tuple. Raises PathError."""
    path = (text or "").strip()
    if not path.startswith("$"):
        raise PathError(f"{text!r} is not a JSON path. Start it with $, for example $.site.code")
    parts: list[str] = []
    at = 1
    while at < len(path):
        m = _STEP.match(path, at)
        if m is None:
            raise PathError(f"{text!r} is not a JSON path PRISM can read. Use $.name for a field and $['a name'] "
                            "for a name with spaces")
        parts.append(m.group(1) if m.group(1) is not None else re.sub(r"\\(.)", r"\1", m.group(2)))
        at = m.end()
    return tuple(parts)


def format_path(parts: tuple[str, ...] | list[str]) -> str:
    """The path for these field names, the form parse_path reads back."""
    out = "$"
    for p in parts:
        if _WORD.fullmatch(p):
            out += f".{p}"
        else:
            out += "['" + p.replace("\\", "\\\\").replace("'", "\\'") + "']"
    return out


def get(value: Any, path: str | tuple[str, ...]) -> Any:
    """The value at the path, or MISSING when a step is not there (or its parent is not an object)."""
    for part in parse_path(path) if isinstance(path, str) else path:
        if not isinstance(value, dict) or part not in value:
            return MISSING
        value = value[part]
    return value


def _refuse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON value")


def loads(raw: bytes | str) -> Any:
    """Parse JSON with every number kept as its own text. Raises ValueError on anything that is not JSON."""
    text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw.removeprefix("\ufeff")
    return json.loads(text, parse_float=Number, parse_int=Number, parse_constant=_refuse_constant)


def dumps(value: Any, *, in_order: bool = False) -> str:
    """Compact JSON text with sorted field names, so the same value always gives the same text and record hash.
    `in_order` keeps the fields as they came."""
    if isinstance(value, Number):
        return str(value)
    if isinstance(value, dict):
        return "{" + ",".join(f"{json.dumps(str(k), ensure_ascii=False)}:{dumps(value[k], in_order=in_order)}"
                              for k in (value if in_order else sorted(value))) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(dumps(v, in_order=in_order) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)


def to_text(value: Any) -> str:
    """A value as the raw string a CSV cell would hold: missing and null are blank, true and false in lower case, an
    object or a list as JSON text."""
    if value is MISSING or value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):  # Number too
        return str(value)
    if isinstance(value, (dict, list)):
        return dumps(value)
    return str(value)


def leaf_paths(record: Any, prefix: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], Any]]:
    """Every field of a record with its value: objects are opened, a list (and an empty object) is one value."""
    if not isinstance(record, dict) or (prefix and not record):
        return [(prefix, record)] if prefix else []
    out: list[tuple[tuple[str, ...], Any]] = []
    for name, value in record.items():
        out += leaf_paths(value, (*prefix, str(name)))
    return out


# Lists inside a record (D178) ------------------------------------------------------------------------------------

ITEM_NUMBER = "@index"  # the position of an item among the items of its record, from 1
OUTER_NUMBER = "@parent_index"  # for a list inside a list: the position of the item around it
OUTER = "@parent"  # and a value of the item around it: @parent.uri
IN_ITEM = "[]"  # between the path of a list and a path inside its items: $.lines[].taxes


# The mark, but not inside a quoted name such as $['tags[]']
_IN_ITEM = re.compile(r"\['(?:[^'\\]|\\.)+'\]|(\[\])")


def _marks(path: str) -> list[re.Match[str]]:
    return [m for m in _IN_ITEM.finditer(path) if m.group(1)]


def split_item_path(path: str) -> tuple[str, str]:
    """The list a path goes through and the path inside its items: $.lines[].item is $.lines and $.item. The list is
    blank for a path that goes through none."""
    marks = _marks(path)
    return (path[: marks[-1].start()], f"${path[marks[-1].end():]}") if marks else ("", path)


def list_steps(path: str) -> list[tuple[str, ...]]:
    """The steps to a list, one tuple for each list on the way: $.lines[].taxes is ("lines",) and ("taxes",)."""
    marks = _marks(path)
    ends = [*(m.start() for m in marks), len(path)]
    steps = [parse_path(path[: ends[0]]), *(parse_path(f"${path[m.end():end]}") for m, end in zip(marks, ends[1:]))]
    if not all(steps):
        raise PathError(f"{path!r} must name a list, such as $.lines or $.lines[].taxes")
    return steps


def outer_path(source: str) -> str | None:
    """`@parent.uri` as a path inside the item around the list, $.uri; None for any other source."""
    return f"${source.removeprefix(OUTER)}" if source.startswith(OUTER) and source != OUTER_NUMBER else None
