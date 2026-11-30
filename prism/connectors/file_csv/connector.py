"""file_csv connector: land files as delivered, read them with the spec, add landing columns, detect schema change."""

from __future__ import annotations

import csv
import fnmatch
import hashlib
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from prism.core.config import Settings
from prism.core.spec import ObjectSpec

OP_INSERT = "I"


@dataclass
class SchemaChange:
    added: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    reordered: bool = False

    @property
    def breaking(self) -> bool:
        return bool(self.added or self.missing)

    def summary(self) -> str:
        parts = []
        if self.added:
            parts.append(f"new columns {self.added}")
        if self.missing:
            parts.append(f"missing columns {self.missing}")
        if self.reordered and not parts:
            parts.append("columns reordered")
        return "; ".join(parts) or "no change"


@dataclass
class FileRead:
    path: Path
    file_hash: str
    header: list[str]
    rows: list[dict[str, str]]  # keyed by spec column name, raw strings, plus landing columns
    schema_change: SchemaChange


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compare_header(spec: ObjectSpec, header: list[str]) -> SchemaChange:
    expected = [c.source for c in spec.columns]
    added = [h for h in header if h not in expected]
    missing = [h for h in expected if h not in header]
    present = [h for h in header if h in expected]
    reordered = present != [h for h in expected if h in header]
    return SchemaChange(added=added, missing=missing, reordered=reordered)


def record_hash(values: list[str]) -> str:
    """Hash of a row's source values in spec order; blanks and missing values hash as empty strings."""
    joined = "\x1f".join((v or "").strip() for v in values)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def hashed_columns(spec: ObjectSpec) -> set[str]:
    """Columns the record hash covers: every column, except a cdc source's operation, sequence, change time
    and header columns (an update that changes no business value then has the same hash)."""
    names = {col.name for col in spec.columns}
    src = spec.source
    if src.connector != "cdc":
        return names
    skip = {src.op_column, src.sequence_column, src.timestamp_column}
    prefix = (src.header_prefix or "").lower()
    return {n for n in names if n not in skip and not (prefix and n.startswith(prefix))}


def op_codes(spec: ObjectSpec) -> dict[str, str]:
    """A cdc source's operation values (upper case) -> op_type I, U, D or B; empty for other connectors."""
    if spec.source.connector != "cdc":
        return {}
    v = spec.source.op_values
    out = {v.insert.upper(): "I", v.update.upper(): "U", v.delete.upper(): "D"}
    if v.before_image:
        out[v.before_image.upper()] = "B"
    return out


def matches_pattern(spec: ObjectSpec, path: Path) -> bool:
    return fnmatch.fnmatch(path.name, spec.source.file_pattern)


def land_file(settings: Settings, spec: ObjectSpec, src: str | Path, load_date: date | None = None) -> Path:
    """Copy a delivered file, unchanged, into landing/<location>/load_date=YYYY-MM-DD/."""
    src = Path(src)
    if not matches_pattern(spec, src):
        raise ValueError(f"{src.name} does not match the spec's file pattern {spec.source.file_pattern!r}")
    load_date = load_date or datetime.now(timezone.utc).date()
    location = Path(spec.source.location)
    if location.parts and location.parts[0] == "landing":
        location = Path(*location.parts[1:])
    target_dir = settings.landing / location / f"load_date={load_date.isoformat()}"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / src.name
    shutil.copy2(src, target)
    return target


def read_file(
    settings: Settings,
    spec: ObjectSpec,
    path: str | Path,
    batch_id: str,
    load_timestamp: datetime,
    business_date: date | None = None,
) -> FileRead:
    """Read a landed CSV. Values stay raw strings here; typing happens at staging.

    A cdc source maps its operation column onto op_type (I, U, D, B for a before-image), and the CDC tool's
    header columns are left out of the record hash so the hash describes the business values only."""
    path = Path(path)
    with path.open("r", newline="", encoding="utf-8-sig") as fh:
        reader = csv.reader(fh)
        try:
            header = [h.strip() for h in next(reader)]
        except StopIteration:
            header, raw_rows = [], []
        else:
            raw_rows = [r for r in reader if any(cell.strip() for cell in r)]
    change = compare_header(spec, header)
    index = {h: i for i, h in enumerate(header)}
    c = settings.col
    business_date = business_date or load_timestamp.date()
    hashed = hashed_columns(spec)
    ops = op_codes(spec)
    rows: list[dict[str, str]] = []
    for raw in raw_rows:
        values = [raw[index[col.source]] if col.source in index and index[col.source] < len(raw) else ""
                  for col in spec.columns]
        row = {col.name: value for col, value in zip(spec.columns, values)}
        row[c("batch_id")] = batch_id
        row[c("load_timestamp")] = load_timestamp
        row[c("record_hash")] = record_hash([v for col, v in zip(spec.columns, values) if col.name in hashed])
        if ops:
            raw_op = (row.get(spec.source.op_column) or "").strip()
            row[c("op_type")] = ops.get(raw_op.upper(), raw_op.upper() or OP_INSERT)
        else:
            row[c("op_type")] = OP_INSERT
        row[c("etl_business_date")] = business_date
        row[c("schema_version")] = spec.spec_version
        row[c("source_file")] = path.name
        rows.append(row)
    return FileRead(path=path, file_hash=file_sha256(path), header=header, rows=rows, schema_change=change)
