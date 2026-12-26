"""Records of a REST API pull as the raw text staging types (D176).

A pull lands the API's pages unchanged, and one or more part files that name the pages to load:

    window=<start>_<end>/attempt=<n>/page-000001.json.gz ...        the API's answers
    window=<start>_<end>/attempt=<n>/<object>_<time>_part00001.json  {"format", "pages": [{"file", "skip": [...]}]}

`skip` lists records of a page that came again later in the same pull, so each key loads once.

Values: a missing or null field is blank, a list is JSON text, a number keeps the digits the API sent. A time without
a zone is in the spec's time_zone; a time given in seconds or milliseconds is turned into a date and time.
"""

from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from prism.connectors.file_json.flatten import as_text, column_reader
from prism.core import json_path
from prism.core.spec import ObjectSpec, parse_type

PART_FORMAT = "prism-rest-part/v1"


def read_page(path: Path, records_path: str) -> list[dict[str, Any]]:
    from prism.connectors.rest_api.pages import find_records

    return find_records(json_path.loads(gzip.decompress(path.read_bytes())), records_path)


def write_part(path: Path, pages: list[dict[str, Any]], pulled_at: datetime) -> Path:
    path.write_text(json.dumps({"format": PART_FORMAT, "pulled_at": pulled_at.isoformat(), "pages": pages}, indent=2),
                    encoding="utf-8")
    return path


def part_records(spec: ObjectSpec, path: Path) -> list[dict[str, Any]]:
    """The records one part file loads, in the order the API gave them."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != PART_FORMAT:
        raise ValueError(f"{path.name} is not a REST API part file")
    out: list[dict[str, Any]] = []
    for page in data["pages"]:
        skip = set(page.get("skip") or [])
        name = Path(page["file"]).name  # a page always sits beside its part file
        records = read_page(path.parent / name, spec.source.response.records_path)
        out += [r for i, r in enumerate(records) if i not in skip]
    return out


def is_deleted(spec: ObjectSpec, record: dict[str, Any]) -> bool:
    when = getattr(spec.source, "deleted_when", None)
    if when is None:
        return False
    return json_path.to_text(json_path.get(record, when.path)).strip().lower() == when.equals.strip().lower()


def value_text(value: Any, type_name: str, zone: str = "UTC") -> str:
    """One field as raw text for its column. Text that is not a time comes back as it is, and the type test says so."""
    return as_text(value, parse_type(type_name)[0], zone)


def row_values(spec: ObjectSpec, record: dict[str, Any]) -> list[str]:
    zone = getattr(spec.source, "time_zone", "UTC")
    return [column_reader(c, zone).text(record, None) if c.pick
            else value_text(json_path.get(record, c.source), c.type, zone) for c in spec.columns]


def read_part(spec: ObjectSpec, path: Path) -> tuple[list[str], list[list[str]], list[bool]]:
    """(header, rows, which rows are deletes). The header is the spec's own: a field the API left out is a blank,
    not a missing column, and a new field is reported by the pull."""
    records = part_records(spec, path)
    return ([c.source for c in spec.columns], [row_values(spec, r) for r in records],
            [is_deleted(spec, r) for r in records])


def new_fields(spec: ObjectSpec, records: list[dict[str, Any]], counts: dict[str, int]) -> None:
    """Count the records that have a field the spec does not name, also inside the items of a list with a table.
    A field inside a path the spec keeps whole is not new."""
    known = {json_path.parse_path(c.source) for c in spec.columns}
    when = getattr(spec.source, "deleted_when", None)
    if when is not None:
        known.add(json_path.parse_path(when.path))
    inside = {t.path: {json_path.parse_path(c.source) for c in t.columns if c.source.startswith("$")}
              for t in spec.child_tables}
    for path in inside:
        outer, own = json_path.split_item_path(path)
        around = inside.get(outer) if outer else known
        if around is not None:
            around.add(json_path.parse_path(own))
    for record in records:
        found: set[str] = set()
        _find_new(record, "", known, inside, found)
        for name in found:
            counts[name] = counts.get(name, 0) + 1


def _find_new(value: Any, around: str, known: set[tuple[str, ...]], inside: dict[str, set[tuple[str, ...]]],
              found: set[str]) -> None:
    """`around` is the list the value is an item of, such as $.lines, or blank for the record itself."""
    for path in inside:  # the lists of this record or item that have a table
        outer, own = json_path.split_item_path(path)
        if outer == around:
            items = json_path.get(value, own)
            for item in items if isinstance(items, list) else [items]:
                _find_new(item, path, inside[path], inside, found)
    for parts, one in json_path.leaf_paths(value):
        if one is None or one == [] or any(parts[:n] in known for n in range(1, len(parts) + 1)):
            continue
        if any(k[:len(parts)] == parts for k in known):  # an empty object where the spec reads inside it
            continue
        name = json_path.format_path(parts)
        found.add(f"{around}{json_path.IN_ITEM}{name[1:]}" if around else name)
