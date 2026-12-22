"""Onboard a JSON file from a sample: find the records, the attributes and the lists inside them (D178).

The sample may be the first few megabytes of a very large file, so a record cut off at its end is left out. The
result has the same shape as the profile of a CSV sample, plus the lists that can become child tables. A person
reviews the suggested spec before anything loads.
"""

from __future__ import annotations

import io
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Any, BinaryIO

from prism.connectors.file_json import JsonFileError, RecordReader, no_garbage_checks, open_members
from prism.connectors.file_json.flatten import (FlattenError, Values, as_text, attribute_paths, is_value_list, item_paths,
                                                  read_moment, read_value)
from prism.core.json_path import (IN_ITEM, ITEM_NUMBER, OUTER, OUTER_NUMBER, format_path, outer_path, parse_path,
                                  to_text)

ROWS = 2000
READ_BYTES = 32 * 1024 * 1024  # of JSON text, whatever the size of the file
SCAN_CHARS = 2_000_000  # read to find where the list of records starts
MAX_COLUMNS = 2000  # in one table; a field for each date or id, not an attribute, is what goes over this
KINDS = ("type", "entitytype", "recordtype", "objecttype", "kind")
UPDATED = re.compile(r"(updated|modified|changed)", re.I)
TIME_NAME = re.compile(r"(time|date|_at|_on|timestamp)$")
STATE_NAME = re.compile(r"(status|state)$", re.I)
GONE = {"deleted", "removed"}
ID_NAME = re.compile(r"(^|_)(uri|id|key|code|no|number|reference|ref)$")
BEST_ID = re.compile(r"(^|_)(uri|id)$")
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[{}\[\]:,]')


class JsonSampleError(ValueError):
    """The sample cannot be read as JSON records; the message is safe to show."""


def _head(stream: BinaryIO, size: int) -> bytes:
    """The first bytes of a stream. A compressed sample cut off at its end gives what can be read."""
    out = bytearray()
    try:
        while len(out) < size and (chunk := stream.read(65536)):
            out += chunk
    except (EOFError, OSError):
        pass
    return bytes(out)


def _first_bytes(path: Path) -> str:
    members = open_members(path)
    try:
        _, stream = next(members)
        return _head(stream, SCAN_CHARS).decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n")
    finally:
        members.close()


def lists_of_records(path: str | Path) -> list[str]:
    """Paths of the lists of objects near the top of one big object, in file order: where the records may be."""
    text = _first_bytes(Path(path))
    if not text.startswith("{"):
        return []
    found: list[str] = []
    stack: list[str | None] = []  # the field each open object was found under; None inside a list
    name, key, previous = "", "", ""
    for match in _TOKEN.finditer(text):
        token = match.group()
        if token[0] == '"':
            key = token[1:-1]
        elif token == ":":
            name = key
        elif token == "{":
            if previous == "[" and stack and stack[-1] and None not in stack:
                path_here = format_path(tuple(s for s in stack[1:] if s))
                if path_here not in found:
                    found.append(path_here)
            stack.append("$" if not stack else None if previous in ("[", ",") else name)
        elif token == "[":
            stack.append(name)
        elif token in "}]":
            if stack:
                stack.pop()
            if not stack:
                break  # the first object is complete: anything after it is another record
        previous = token
    return found


def _records(path: Path, records_path: str, limit: int) -> tuple[list[dict[str, Any]], str, bool]:
    """The first records, the file's layout, and whether the sample stops in the middle of a record."""
    out: list[dict[str, Any]] = []
    layout, cut = "", False
    members = open_members(path)
    try:
        for name, stream in members:
            reader = RecordReader(io.BytesIO(_head(stream, READ_BYTES)), records_path, name=name)
            try:
                for raw, value in reader:
                    out.append(reader.parse(raw) if value is None else value)
                    if len(out) >= limit:
                        break
            except JsonFileError as exc:
                if not out or not _at_the_end(exc):
                    raise
                cut = True
            layout = layout or reader.layout or ""
            if cut or len(out) >= limit:
                break
    finally:
        members.close()
    return out, layout, cut


def _at_the_end(exc: JsonFileError) -> bool:
    return "cut off" in str(exc)


def _value_marks(records: list[dict[str, Any]]) -> Values | None:
    """The winner flag and value field of a customer master (MDM) export: lists of objects that all have the same
    true or false field and the same value field, on at least two attributes."""
    flags: Counter[tuple[str, str]] = Counter()
    seen: set[tuple[str, str, str]] = set()

    def look(value: Any, path: str) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                look(v, f"{path}.{k}")
        elif isinstance(value, list) and value and all(isinstance(i, dict) for i in value):
            shared = set(value[0]).intersection(*value)
            marks = [k for k in shared if all(isinstance(i[k], bool) for i in value)]
            field = "value" if "value" in shared else None
            for mark in marks if field else ():
                if (path, mark, field) not in seen:
                    seen.add((path, mark, field))
                    flags[(mark, field)] += 1
            for i in value:
                look(i, path)

    for record in records[:200]:
        look(record, "$")
    best = flags.most_common(1)
    return Values(*best[0][0]) if best and best[0][1] >= 2 else None


def _type_of(texts: list[str], name: str) -> str:
    from prism.core.onboard import infer_type

    present = [t for t in texts if t]
    if present and (TIME_NAME.search(name) or UPDATED.search(name)) and all(re.fullmatch(r"\d{13}|\d{10}", t) for t in present):
        return "timestamp"  # seconds or milliseconds since 1970
    return infer_type(texts)


def _id_rank(name: str) -> int:
    return 0 if BEST_ID.search(name) else 1 if ID_NAME.search(name) else 2


def _column(path: str, texts: list[str], taken: set[str], name: str | None = None,
            table: str | None = None, pick: str | None = None, lists: "_Lists | None" = None,
            within: str = "") -> dict[str, Any]:
    """`within` is the path of the list whose items hold the column."""
    from prism.core.onboard import snake_case

    steps = parse_path(outer_path(path) or path) if path not in (ITEM_NUMBER, OUTER_NUMBER) else ()
    name = name or snake_case(steps[-1] if steps else "item")
    if table and (name in taken or ID_NAME.fullmatch(name)):
        name = f"{table}_{name}"  # phone_uri, not a second uri beside the key of the record
    if name in taken and len(steps) > 1:
        name = snake_case("_".join(steps[-2:]))
    while name in taken:
        name += "_2"
    taken.add(name)
    if lists and lists.zone:
        texts, naive = zoned_texts(texts, bool(TIME_NAME.search(name) or UPDATED.search(name)), lists.zone)
        if naive:
            lists.naive.append(f"{within}{IN_ITEM}{path[1:]}" if within else path)
    kind = _type_of(texts, name)
    if kind in ("timestamp", "date"):
        texts = [as_text(t, kind) for t in texts]
    present = [t for t in texts if t]
    return {"header": path, "name": name, "type": kind, "nulls": len(texts) - len(present),
            "null_rate": round((len(texts) - len(present)) / max(1, len(texts)), 4), "distinct": len(set(present)),
            "examples": [e[:80] for e in dict.fromkeys(present)][:3], "pattern": None,
            "max_length": max((len(t) for t in present), default=0), **({"pick": pick} if pick else {})}


def zoned_texts(texts: list[str], time_name: bool, zone: str) -> tuple[list[str], bool]:
    """The texts of one column of an API with its times as UTC, or its midnights as dates. Also says whether they
    are times without a zone. A plain number is a time only when the column is named like one."""
    filled = [t for t in texts if t.strip()]
    numbers = bool(filled) and all(re.fullmatch(r"\d{10}|\d{13}", t) for t in filled)
    if filled and all(re.fullmatch(r"\d{4}-\d\d-\d\d[T ]00:00(:00(\.0+)?)?(Z|[+-]\d\d:?\d\d)?", t) for t in filled):
        return [t[:10] for t in texts], False  # dates sent as midnight
    moments = [read_moment(t.strip(), zone) for t in filled] if not numbers or time_name else [None]
    if not filled or any(m is None for m in moments):
        return texts, False
    it = iter(moments)
    out = [next(it).strftime("%Y-%m-%dT%H:%M:%S.%f%z") if t.strip() else "" for t in texts]
    return ([re.sub(r"\.000000", "", re.sub(r"\+0000$", "Z", t)) for t in out],
            not numbers and not any(re.search(r"(Z|[+-]\d\d:?\d\d)$", t.strip(), re.I) for t in filled))


class _Attribute:
    def __init__(self) -> None:
        self.texts: dict[int, str] = {}  # row number -> text of the one value
        self.items: list[tuple[int, int, Any]] = []  # row, position, item: a list that can become a table
        self.most = 0
        self.lists: dict[int, Any] = {}  # row number -> the list as the file has it
        self.single: list[str] = []  # paths inside it in records that have one item and no list
        self.pick: str | None = None  # how the one column reads it, when that is not the plain way

    def is_table(self) -> bool:
        return bool(self.items)

    def of_objects(self) -> bool:
        """Every item has named fields. Anything else (plain values, lists, a mix) has one value for each item."""
        return all(isinstance(item, dict) for _, _, item in self.items)


# A person's choice for a list
TABLE, TEXT, LEAVE_OUT = "table", "text", "leave_out"
CHOICES = (TABLE, TEXT, LEAVE_OUT)
ANY_LIST = "*"  # the choice for every list that has none of its own


@dataclass
class _Lists:
    """What becomes of each list: a table of its own, one column with its JSON text, or nothing."""

    choices: dict[str, str]
    found: list[dict[str, Any]] = field(default_factory=list)
    zone: str | None = None  # REST APIs: the zone of a time sent without one
    naive: list[str] = field(default_factory=list)  # and the columns inside lists that have such times

    def settle(self, attributes: dict[str, _Attribute], values: Values | None, inside: str = "") -> None:
        """`inside` is the path of the list whose items these attributes are in."""
        for path, a in list(attributes.items()):
            if not a.items:
                continue
            full = f"{inside}{IN_ITEM}{path[1:]}" if inside else path
            suggested = TABLE if a.of_objects() else TEXT
            choice = self.choices.get(full) or self.choices.get(ANY_LIST) or suggested
            self.found.append({"path": full, "choice": choice, "suggested": suggested, "objects": a.of_objects(),
                               "items": len(a.items), "records": len(a.lists), "most_items": a.most})
            if choice == TABLE:
                a.texts = {}
                continue
            a.items = []
            if choice == LEAVE_OUT:
                del attributes[path]
                continue
            a.texts = {n: to_text(value) for n, value in a.lists.items()}
            if any(is_value_list(v, values) for v in a.lists.values()):
                a.pick = "json"  # else the column would hold only the winner


def _attributes(records: list[Any], values: Values | None) -> dict[str, _Attribute]:
    out: dict[str, _Attribute] = {}
    for n, record in enumerate(records):
        for path, value in attribute_paths(record, values):
            a = out.setdefault(path, _Attribute())
            steps = parse_path(path)
            if isinstance(value, list) and value and all(isinstance(i, dict) for i in value):
                winner = read_value(record, steps, None, values, path)
                if winner is value or isinstance(winner, dict):  # a list of things, not one value with a winner
                    a.lists[n] = value
                    continue
                value = winner
            elif isinstance(value, list) and value:
                a.lists[n] = value
                continue
            if value == []:
                continue  # says only that the list is empty
            a.texts[n] = to_text(value)
    _add_single_items(records, out, values)
    for a in out.values():
        for n in sorted(a.lists):
            items = a.lists[n] if isinstance(a.lists[n], list) else [a.lists[n]]
            a.items += [(n, i, item) for i, item in enumerate(items, start=1)]
            a.most = max(a.most, len(items))
    return out


def _add_single_items(records: list[Any], found: dict[str, _Attribute], values: Values | None) -> None:
    """Some systems send a list with one item as the item itself. Where other records have a list, that is a list of
    one, so it does not give columns of its own."""
    for path in sorted((p for p, a in found.items() if a.lists), key=lambda p: len(parse_path(p))):
        a, steps = found.get(path), parse_path(path)
        inside = [p for p in found if p != path and parse_path(p)[: len(steps)] == steps]
        if a is None or not (inside or any(a.texts.values())):
            continue
        for n, record in enumerate(records):
            if n in a.lists:
                continue
            try:
                value = read_value(record, steps, None, values, path)
            except FlattenError:
                continue
            if to_text(value) not in ("", "[]", "{}"):
                a.lists[n] = value
        a.single = inside
        for p in inside:
            del found[p]


def _inside(lists: Iterable[Any]) -> dict[str, list[str]]:
    """Some values of each field in lists kept as JSON text, for the sensitivity label of the column (D154)."""
    out: dict[str, dict[str, None]] = {}

    def look(value: Any, name: str) -> None:
        if isinstance(value, list):
            for item in value:
                look(item, name)
        elif isinstance(value, dict):
            for field_name, inner in value.items():
                look(inner, str(field_name))
        elif (text := to_text(value)) and len(seen := out.setdefault(name, {})) < 20:
            seen[text[:200]] = None

    for value in islice(lists, 500):
        look(value, "")
    return {name: list(texts) for name, texts in out.items()}


def _open_groups(items: list[Any], found: dict[str, _Attribute], values: Values | None) -> dict[str, _Attribute]:
    """Inside a list item, a group with one winner (the geo location of an address) gives its values as columns of
    the item. A list with several winners stays a list."""
    out: dict[str, _Attribute] = {}
    for path, a in found.items():
        winners = Counter(i for i, _, item in a.items if values and a.of_objects() and as_text(item.get(values.winner_flag), "") == "true")
        if not winners or max(winners.values()) > 1:
            out[path] = a
            continue
        steps = parse_path(path)
        try:
            inner = [read_value(item, steps, None, values, path) for item in items]
        except FlattenError:  # another item has a plain list there
            out[path] = a
            continue
        for sub, b in _attributes(inner, values).items():
            out[format_path((*steps, *parse_path(sub)))] = b
    return out


def _one_type(column: dict[str, Any]) -> bool:
    """The same text on every item says nothing about it (an attribute's type name in an MDM export)."""
    return column["distinct"] <= 1 and column["name"].endswith("type") and column["nulls"] == 0


@dataclass
class _Around:
    """The list around a list: its table, its own items, and for each inner item the number of the item it is in."""

    table: dict[str, Any]
    items: list[Any]
    inside: list[int]  # by position of the inner item


def _child_tables(path: str, attribute: _Attribute, values: Values | None, name: str, names: set[str],
                  taken: set[str], lists: _Lists, around: _Around | None = None) -> list[dict[str, Any]]:
    """The table of a list, followed by the tables of the lists inside its items."""
    from prism.core.onboard import snake_case

    while name in names:
        name += "_2"
    names.add(name)
    items = [item for _, _, item in attribute.items]
    found: dict[str, _Attribute] = {}
    if attribute.of_objects():
        found = _open_groups(items, _attributes(items, values), values)
        lists.settle(found, values, path)
    else:
        found["$"] = _Attribute()
        found["$"].texts = {i: to_text(item) for i, item in enumerate(items)}
    used = set(taken)
    link = _link(around, values, used) if around else []
    columns, nested = [], []
    for item_path, a in found.items():
        if a.is_table():
            nested.append((item_path, a))
            continue
        if not a.texts:
            continue
        flag = values.winner_flag if values else None
        named = "is_winner" if flag and item_path == format_path((flag,)) else "value" if item_path == "$" else None
        c = _column(item_path, [a.texts.get(i, "") for i in range(len(items))], used, named, name, a.pick,
                    lists, path)
        if a.lists:
            c["inside"] = _inside(a.lists.values())
        if len(items) > 20 and _one_type(c):
            used.discard(c["name"])
            continue
        columns.append({**c, "values": a.texts})
    records = [row for row, _, _ in attribute.items]
    plain = {"$", *(p for p, a in found.items() if a.lists)}  # the text of a list names no item
    key = None
    for c in sorted(columns, key=lambda c: _id_rank(c["name"])):
        texts = c["values"]
        if _id_rank(c["name"]) < 2 and c["header"] not in plain and c["nulls"] == 0 and len(
                {(r, texts[i]) for i, r in enumerate(records)}) == len(items):
            key = c["name"]
            break
    for c in columns:
        c.pop("values")
    columns = [*link, *columns]
    if key is None:  # nothing names an item: its place in the list does
        key = "item_number"
        while key in used:
            key += "_2"
        columns.insert(0, _column(ITEM_NUMBER, [str(i) for _, i, _ in attribute.items], set(), key))
    table = {"name": name, "path": path, "key": [key], "columns": columns[:MAX_COLUMNS],
             "more_columns": max(0, len(columns) - MAX_COLUMNS), "items": len(items), "records": len(set(records)),
             "most_items": attribute.most}
    out = [table]
    for item_path, a in nested:
        inner = _Attribute()  # the same items, with the record they are in instead of the item
        inner.items = [(records[n], i, item) for n, i, item in a.items]
        inner.most, inner.lists = a.most, a.lists
        out += _child_tables(f"{path}{IN_ITEM}{item_path[1:]}", inner, values,
                             f"{name}_{_singular(snake_case(parse_path(item_path)[-1]))}", names, taken,
                             lists, _Around(table, items, [n for n, _, _ in a.items]))
    return out


def _link(around: _Around, values: Values | None, used: set[str]) -> list[dict[str, Any]]:
    """The column of an inner table that says which item it is in: the key of that item."""
    (key,) = around.table["key"]
    column = next(c for c in around.table["columns"] if c["name"] == key)
    if column["header"] == ITEM_NUMBER:
        texts = [str(n + 1) for n in around.inside]
        return [_column(OUTER_NUMBER, texts, used, f"{around.table['name']}_{key}")]
    steps = parse_path(column["header"])
    texts = [to_text(read_value(around.items[n], steps, None, values, column["header"])) for n in around.inside]
    return [_column(OUTER + column["header"][1:], texts, used, key)]


def _kind(records: list[dict[str, Any]], values: Values | None) -> dict[str, Any] | None:
    """The field that says what kind of record it is, when the file mixes several kinds."""
    for name in records[0]:
        if name.replace("_", "").lower() not in KINDS:
            continue
        counts = Counter(to_text(r.get(name)) for r in records)
        if len(counts) <= 20:
            return {"path": format_path((name,)),
                    "kinds": [{"value": v, "records": n} for v, n in counts.most_common()]}
    return None


@no_garbage_checks()
def profile(path: str | Path, *, records_path: str | None = None, kind: str | None = None,
            lists: dict[str, str] | None = None, limit: int = ROWS) -> dict[str, Any]:
    """Records, attributes and lists of a sample. `records_path`, `kind` and `lists` are a person's choices; left out,
    the first list of objects, the most common kind of record, and a table for each list of objects are used."""
    path = Path(path)
    places = lists_of_records(path)
    try:
        try:
            records, layout, cut = _records(path, "$", limit)
        except JsonFileError:
            if not places:
                raise
            records, layout, cut = [], "", False
        if len(records) > 1:  # the file itself is the list, so a list inside a record is not a place for records
            places = []
        if records_path in (None, "") and places:  # one big object: its first list of objects holds the records
            records_path = places[0]
        if places:
            places = ["$", *places]  # or the object is one record, with lists of its own
        if records_path and records_path != "$":
            records, layout, cut = _records(path, records_path, limit)
    except JsonFileError as exc:
        raise JsonSampleError(str(exc)) from exc
    if not records:
        raise JsonSampleError("the file has no records")
    where = records_path or "$"
    values = _value_marks(records)
    kinds = _kind(records, values)
    keep = None
    if kinds and len(kinds["kinds"]) > 1:
        names = [k["value"] for k in kinds["kinds"]]
        chosen = kind if kind in names else names[0]
        keep = {"path": kinds["path"], "equals": chosen}
        steps = parse_path(kinds["path"])
        records = [r for r in records if to_text(read_value(r, steps, None, values, kinds["path"])) == chosen]
    taken: set[str] = set()
    columns: list[dict[str, Any]] = []
    found = _attributes(records, values)
    seen, all_lists = _seen(found)
    settled = _Lists(lists or {})
    settled.settle(found, values)
    for attribute_path, a in found.items():
        if a.texts and not a.is_table():
            columns.append(_column(attribute_path, [a.texts.get(i, "") for i in range(len(records))], taken, pick=a.pick))
            if a.lists:
                columns[-1]["inside"] = _inside(a.lists.values())
    key = _key([c for c in columns if not found[c["header"]].lists] or columns, len(records))
    tables = _tables(found, values, [key], settled)
    by_name = {c["name"]: c for c in columns}
    updated = next((c["name"] for c in columns if c["type"] == "timestamp" and UPDATED.search(c["name"])
                    and len(parse_path(c["header"])) == 1), None)
    gone = next(({"path": c["header"], "equals": e} for c in columns if STATE_NAME.search(c["name"])
                 and len(parse_path(c["header"])) == 1 for e in _texts(found[c["header"]]) if e.lower() in GONE), None)
    return {
        "format": "json", "rows": len(records), "layout": layout, "cut_off": cut, "records_path": where,
        "places": places,
        "values": {"winner_flag": values.winner_flag, "value_field": values.value_field} if values else None,
        "kinds": kinds, "keep": keep, "deleted_when": gone, "updated_column": updated,
        "columns": columns[:MAX_COLUMNS], "more_columns": max(0, len(columns) - MAX_COLUMNS),
        "max_columns": MAX_COLUMNS, "candidate_key": [by_name[key]["header"]], "child_tables": tables,
        "lists": settled.found,
        "attributes": _all_paths(seen, all_lists, values, tables),
    }


def record_lists(records: list[dict[str, Any]], key: list[str], lists: dict[str, str] | None = None,
                 zone: str = "UTC") -> dict[str, Any]:
    """The lists in records already read, as from a REST API (D179): what becomes of each, and the tables they
    give. `key` is the columns that name a record, which every item row repeats."""
    found = _attributes(records, None)
    seen, all_lists = _seen(found)
    settled = _Lists(lists or {}, zone=zone)
    settled.settle(found, None)
    tables = _tables(found, None, key, settled)
    return {"lists": settled.found, "child_tables": tables, "naive_times": settled.naive,
            "attributes": _all_paths(seen, all_lists, None, tables)}


def _seen(found: dict[str, _Attribute]) -> tuple[set[str], dict[str, list[Any]]]:
    """The attributes the records have, and the items of each list. One that is always empty is not known yet."""
    return ({p for path, a in found.items() if a.texts or a.lists for p in (path, *a.single)},
            {path: [item for _, _, item in a.items] for path, a in found.items() if a.items})


def _all_paths(seen: set[str], lists: dict[str, list[Any]], values: Values | None,
               tables: list[dict[str, Any]]) -> list[str]:
    opened = {t["path"] for t in tables}
    return sorted({*seen, *(p for path, items in lists.items() for p in item_paths(path, items, values, opened))})


def _tables(found: dict[str, _Attribute], values: Values | None, key: list[str], lists: _Lists
            ) -> list[dict[str, Any]]:
    from prism.core.onboard import snake_case

    names: set[str] = set()
    return [t for path, a in found.items() if a.is_table()
            for t in _child_tables(path, a, values, _singular(snake_case(parse_path(path)[-1])), names,
                                   {*key, "parent_key_hash"}, lists)]


def _texts(attribute: _Attribute) -> list[str]:
    return sorted(set(attribute.texts.values()))


def _singular(name: str) -> str:
    if name.endswith("ies"):
        return name[:-3] + "y"
    if name.endswith(("sses", "xes", "ches")):
        return name[:-2]
    return name[:-1] if name.endswith("s") and not name.endswith(("ss", "us", "is")) else name


def _key(columns: list[dict[str, Any]], rows: int) -> str:
    """The column that names a record: filled and different on every record, near the top, and named like an id."""
    if not columns:
        raise JsonSampleError("the records have only lists inside them, so PRISM finds no column for the key")
    full = [c for c in columns if c["nulls"] == 0] or columns
    unique = [c for c in full if c["distinct"] == rows] or full
    ranked = sorted(unique, key=lambda c: (_id_rank(c["name"]), len(parse_path(c["header"])),
                                           columns.index(c)))
    return ranked[0]["name"]


def draft(profiled: dict[str, Any], *, domain: str, system: str, obj: str, owner: str,
          landing: str | None = None) -> dict[str, Any]:
    """The suggested spec: every attribute as a column, every list of objects as a child table."""
    from prism.core.onboard import suggest_file_pattern

    filename = profiled["sample"]["name"]
    key = [c["name"] for c in profiled["columns"] if c["header"] in profiled["candidate_key"]]
    source: dict[str, Any] = {
        "system": system, "connector": "file_json",
        "location": f"{(landing or f'landing/{domain}/{system}/').rstrip('/')}/{obj.removeprefix(system + '_')}/",
        "file_pattern": suggest_file_pattern(filename), "records_path": profiled["records_path"],
        "values": profiled["values"], "keep": profiled["keep"], "deleted_when": profiled["deleted_when"],
        "updated_column": profiled["updated_column"], "description": None}
    return {
        "spec_version": 1, "domain": domain, "object": obj,
        "description": f"Onboarded from the sample {filename} ({profiled['rows']} records read).",
        "owner": owner, "source": source, "freshness_tier": "end_of_day", "load_mode": "incremental_file",
        "columns": [_spec_column(c, key) for c in profiled["columns"]],
        "key": key, "key_description": "Suggested from the sample: filled and different on every record.",
        "child_tables": child_table_specs(profiled),
        "base": {"enabled": False, "history": "scd1", "dedupe": "exact_duplicates", "description": None},
        "schema_change": "stop_and_flag",
        "tests": {"generated": ["key_unique", "key_not_null", "required_not_null", "types_parse"], "business": []},
    }


def child_table_specs(profiled: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"name": t["name"], "path": t["path"], "key": t["key"],
             "description": f"One row for each item of {t['path']}",
             "columns": [_spec_column(c, t["key"]) for c in t["columns"]]}
            for t in profiled["child_tables"] if t["columns"]]


def _spec_column(c: dict[str, Any], key: list[str]) -> dict[str, Any]:
    return {"name": c["name"], "source": c["header"], "type": c["type"], "required": c["name"] in key,
            "pattern": None, "time_zone_from": None, "description": None,
            **({"pick": c["pick"]} if c.get("pick") else {})}


def label_columns(columns: list[dict[str, Any]], found: list[dict[str, Any]], guard) -> None:
    """Sensitivity labels for the columns of one table (D154). The guard looks at plain names and values, so it reads
    a column by its name, not by its path. `found` is the same columns as the profile has them."""
    from prism.core import ai_draft

    named = {"columns": [{"source": c["name"], "classification": None} for c in columns]}
    labels = ai_draft.label_columns(named, guard, example_rows(found))["columns"]
    for column, profiled, label in zip(columns, found, labels):
        label = label.get("classification")
        for name, texts in (profiled.get("inside") or {}).items():  # a list takes the strictest label found in it
            label = guard.scheme.stricter(label, guard.scheme.label_from_name(name) if name else None)
            label = guard.scheme.stricter(label, guard.scheme.label_from_values(texts))
        if label:
            column["classification"] = label


def example_rows(columns: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The examples of each column as rows, for the sensitive-data labels, which look at names and values (D154)."""
    return [{c["name"]: c["examples"][i] if i < len(c["examples"]) else "" for c in columns} for i in range(3)]
