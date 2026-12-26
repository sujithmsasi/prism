"""Turn one JSON record into rows: one row for the object's own table and one per list item for each child table (D178).

Two kinds of JSON are read the same way:

- plain JSON, where `$.site.code` is one value;
- customer master (MDM) exports, where every attribute is a list of values and one of them is marked as the winner:
  `"first_name": [{"value": "Asha", "ov": true}, {"value": "Aasha", "ov": false}]`. The spec's `source.values` names
  the winner mark and the value field, and `$.attributes.first_name` then reads the winner's value.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Container, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from prism.core.json_path import (IN_ITEM, ITEM_NUMBER, MISSING, OUTER_NUMBER, format_path, list_steps, outer_path,
                                  parse_path, to_text)
from prism.core.spec import PARENT_KEY, ObjectSpec, parse_type

_EPOCH_MILLIS = re.compile(r"\d{13}")
_EPOCH_SECONDS = re.compile(r"\d{10}")


class FlattenError(ValueError):
    """A record does not fit the spec's paths; the message is safe to show."""


@dataclass(frozen=True)
class Values:
    """How a list of values marks its winner; None for plain JSON."""

    winner_flag: str
    value_field: str


def _winner(items: list[Any], values: Values) -> Any:
    """The marked item's value. No marked item means that the attribute has no winning value, so it is blank."""
    return next((i[values.value_field] for i in items if str(i.get(values.winner_flag)).lower() == "true"), MISSING)


def is_value_list(value: Any, values: Values | None) -> bool:
    """Every item has the value field, and at least one says whether it is the winner. Without the flag it is a list
    of things that happen to have a field of that name, such as the source records of a customer."""
    return (values is not None and isinstance(value, list) and bool(value)
            and all(isinstance(i, dict) and values.value_field in i for i in value)
            and any(values.winner_flag in i for i in value))


def _open(value: Any, values: Values | None, path: str) -> Any:
    """Step inside a list of values: the winner's value. A list of anything else has no single value."""
    if not isinstance(value, list):
        return value
    if not value:
        return MISSING
    if is_value_list(value, values):
        return _winner(value, values)
    raise FlattenError(f"{path} goes through a list, which has no single value. Make that list a child table")


def read_value(record: Any, steps: tuple[str, ...], pick: str | None, values: Values | None, path: str) -> Any:
    value = record
    for step in steps:
        value = _open(value, values, path)
        if not isinstance(value, dict) or step not in value:
            return "0" if pick == "count" else MISSING
        value = value[step]
    if not isinstance(value, list):
        return "1" if pick == "count" else value
    if pick == "json":
        return value
    if pick == "count":
        return str(len(value))
    if pick == "all":
        return [i[values.value_field] for i in value] if is_value_list(value, values) else value
    if pick == "first":
        value = value[0] if value else MISSING
        return value[values.value_field] if values and isinstance(value, dict) and values.value_field in value else value
    if is_value_list(value, values):  # winner, also when pick is left out
        return _winner(value, values)
    return value  # a plain list stays as JSON text


def as_text(value: Any, kind: str, zone: str | None = None) -> str:
    """The raw text staging types. A time sent as a number of seconds or milliseconds since 1970 becomes a UTC time.
    With a zone, every time becomes UTC, and one sent without a zone is in that zone."""
    text = to_text(value)
    if zone:
        return zoned_text(text, kind, zone)
    if kind in ("timestamp", "date") and text:
        seconds = int(text) / 1000 if _EPOCH_MILLIS.fullmatch(text) else \
            int(text) if _EPOCH_SECONDS.fullmatch(text) else None
        if seconds is not None:
            at = datetime.fromtimestamp(seconds, timezone.utc)
            return at.date().isoformat() if kind == "date" else at.strftime("%Y-%m-%dT%H:%M:%S.%f%z")
    return text


def read_moment(text: str, zone: str) -> datetime | None:
    """Text as a time, or None when it is not one. A time without a zone is in `zone`."""
    if _EPOCH_MILLIS.fullmatch(text) or _EPOCH_SECONDS.fullmatch(text):
        return datetime.fromtimestamp(int(text) / (1000 if len(text) == 13 else 1), tz=timezone.utc)
    if not re.match(r"\d{4}-\d\d-\d\d[T ]\d\d", text):
        return None
    try:
        found = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=ZoneInfo(zone))


def zoned_text(text: str, kind: str, zone: str) -> str:
    """Text that is not a time comes back as it is, and the type test says so."""
    if not text or kind not in ("timestamp", "date"):
        return text
    if kind == "date":  # many APIs send a date as midnight
        m = re.fullmatch(r"(\d{4}-\d\d-\d\d)[T ]00:00(?::00(?:\.0+)?)?(?:Z|[+-]\d\d:?\d\d)?", text)
        return m.group(1) if m else text
    moment = read_moment(text.strip(), zone)
    if moment is None:
        return text
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass
class _Reader:
    name: str
    path: str
    steps: tuple[str, ...]
    pick: str | None
    kind: str
    outer: bool = False  # the value is in the item around the list, not in the list's own item
    zone: str | None = None  # REST APIs: the zone of a time sent without one

    def text(self, record: Any, values: Values | None) -> str:
        try:
            value = read_value(record, self.steps, self.pick, values, self.path)
        except FlattenError:
            if self.zone is None:
                raise
            value = MISSING  # one odd record of an API must not stop every later pull: the raw page keeps it
        return as_text(value, self.kind, self.zone)


@dataclass
class TablePlan:
    """One table of the object: its spec, and how its rows are read from a record."""

    spec: ObjectSpec
    columns: list[_Reader]
    values: Values | None
    list_steps: list[tuple[str, ...]] | None = None  # child tables: the way to the list, through any list around it
    list_path: str = "$"
    carried: list[_Reader] = field(default_factory=list)  # child tables: columns copied from the record itself

    def rows(self, record: dict[str, Any], parent_key_hash: str) -> Iterator[list[str]]:
        """The rows of one record, values in the order of the table spec's columns."""
        if self.list_steps is None:
            yield [c.text(record, self.values) for c in self.columns]
            return
        head = [c.text(record, self.values) for c in self.carried] + [parent_key_hash]
        for i, (item, outer_number, outer) in enumerate(self._items(record), start=1):
            yield head + [str(i) if c.path == ITEM_NUMBER else str(outer_number) if c.path == OUTER_NUMBER
                          else c.text(outer if c.outer else item, self.values) for c in self.columns]

    def _items(self, record: dict[str, Any]) -> list[tuple[Any, int, Any]]:
        """Each item with the number of the item around it and that item: 0 and the record for a list on its own."""
        found: list[tuple[Any, int, Any]] = [(record, 0, None)]
        for steps in self.list_steps or []:
            found = [(item, n, around) for n, (around, _, _) in enumerate(found, start=1)
                     for item in self._list(around, steps)]
        return found

    def _list(self, value: Any, steps: tuple[str, ...]) -> list[Any]:
        for step in steps:
            value = _open(value, self.values, self.list_path)
            if not isinstance(value, dict) or step not in value:
                return []
            value = value[step]
        if value is None:
            return []
        return value if isinstance(value, list) else [value]


def column_reader(column, zone: str | None) -> _Reader:
    outer = outer_path(column.source)
    steps = () if column.source in (ITEM_NUMBER, OUTER_NUMBER) else parse_path(outer or column.source)
    return _Reader(column.name, column.source, steps, column.pick, parse_type(column.type)[0], outer is not None,
                   zone)


def table_plans(spec: ObjectSpec) -> list[TablePlan]:
    """The object's own table first, then its child tables."""
    declared = getattr(spec.source, "values", None)  # only JSON files mark a winner
    zone = getattr(spec.source, "time_zone", None)
    values = Values(declared.winner_flag, declared.value_field) if declared else None
    plans = [TablePlan(spec, [column_reader(c, zone) for c in spec.columns], values)]
    for child in spec.child_tables:
        table = spec.child_spec(child.name)
        own = {c.name for c in child.columns}
        carried = [column_reader(c, zone) for c in table.columns if c.name not in own and c.name != PARENT_KEY]
        plans.append(TablePlan(table, [column_reader(c, zone) for c in child.columns], values, list_steps(child.path), child.path,
                               carried))
    return plans


def spec_digest(spec: ObjectSpec) -> str:
    """Changes when a record would give other rows, so every record is then read again."""
    src = spec.source.model_dump(mode="json", exclude={"description", "location", "file_pattern"})
    data = {"source": src, "key": spec.key, "columns": [_digest_column(c) for c in spec.columns],
            "children": [{"name": t.name, "path": t.path, "key": t.key,
                          "columns": [_digest_column(c) for c in t.columns]} for t in spec.child_tables]}
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def _digest_column(c) -> list[Any]:
    # The flag only when it is on, so the digest of a spec without it stays what it was
    return [c.name, c.source, c.type, c.pick, c.time_zone_from, *(["staging_only"] if c.staging_only else [])]


def matches(record: dict[str, Any], steps: tuple[str, ...], wanted: set[str], values: Values | None, path: str) -> bool:
    return to_text(read_value(record, steps, None, values, path)) in wanted


# Attributes nobody declared ------------------------------------------------------------------------------------

def attribute_paths(record: Any, values: Values | None, prefix: tuple[str, ...] = ()) -> Iterator[tuple[str, Any]]:
    """Every attribute of a record as (path, value), the way a column would name it. Objects are opened;
    a list is one attribute, whatever it holds."""
    if isinstance(record, dict):
        for name, value in record.items():
            yield from attribute_paths(value, values, (*prefix, str(name)))
        return
    if prefix:
        yield format_path(prefix), record


def item_paths(path: str, items: list[Any], values: Values | None, lists: Container[str]) -> Iterator[str]:
    """Every attribute of the items of a list, as `$.lines[].amount`. A list among them that is in `lists` is opened
    too: `$.lines[].taxes[].rate`."""
    for item in items:
        for inside, value in attribute_paths(item, values):
            here = f"{path}{IN_ITEM}{inside[1:]}"
            yield here
            if here in lists and isinstance(value, list):
                yield from item_paths(here, value, values, lists)
