"""file_csv connector: land files as delivered, read them with the spec, add landing columns, detect schema change.

It reads every landed file PRISM runs: CSV (also gzip), Parquet, CDC change files with or without a header row, and
the JSON pages of a REST API pull (D177)."""

from __future__ import annotations

import csv
import fnmatch
import gzip
import hashlib
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from prism.core.config import Settings
from prism.core.spec import ObjectSpec

OP_INSERT = "I"
OP_DELETE = "D"
OP_BEFORE_IMAGE = "B"  # op_type of a CDC before-image row; staging checks and the apply leave it out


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
    and header columns, a Salesforce object's SystemModstamp and LastModifiedDate (D107, D112), and a REST API
    object's last-changed column (D176): an update that changes no business value then has the same hash. A column
    that stays in staging (D182) is not covered either, so a change in it alone adds no version."""
    names = {col.name for col in spec.columns if not col.staging_only}
    src = spec.source
    if src.connector == "salesforce":
        from prism.core.appflow import hash_skipped_columns

        return names - hash_skipped_columns(spec)
    if src.connector == "file_json":  # a record touched without a real change adds no version (D178)
        return names - {src.updated_column}
    if src.connector == "rest_api":
        return names - {src.watermark_column}
    if src.connector != "cdc":
        return names
    skip = {src.op_column, src.sequence_column, src.timestamp_column}
    prefix = (src.header_prefix or "").lower()
    if prefix:  # by name or by source header: a renamed header column is still a header column
        skip |= {c.name for c in spec.columns if c.name.startswith(prefix) or c.source.lower().startswith(prefix)}
    return names - skip


def op_codes(spec: ObjectSpec) -> dict[str, str]:
    """A cdc source's operation values (upper case) -> op_type I, U, D or B; empty for other connectors."""
    if spec.source.connector != "cdc":
        return {}
    v = spec.source.op_values
    out = {v.insert.upper(): "I", v.update.upper(): "U", v.delete.upper(): "D"}
    if v.before_image:
        out[v.before_image.upper()] = OP_BEFORE_IMAGE
    return out


def matches_pattern(spec: ObjectSpec, path: Path) -> bool:
    return fnmatch.fnmatch(path.name, spec.source.file_pattern)


def run_order(spec: ObjectSpec, files: list[Path]) -> list[Path]:
    """Landed files in the order they load: by folder (load date), then a cdc source's full-load files before
    its change files (AWS DMS names them LOAD00000001.csv and 20261130-080000000.csv, which sort the other way),
    then by name, which for CDC tools is the time the file was written (D98)."""
    src = spec.source
    full = src.is_full_load if src.connector == "cdc" else (lambda _name: False)
    return sorted(files, key=lambda p: (str(p.parent), not full(p.name), p.name))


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


def _text(value: Any) -> str:
    """A Parquet value as the raw string the CSV path would give: typing happens at staging either way."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.strftime("%Y-%m-%d %H:%M:%S.%f")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _read_parquet(path: Path) -> tuple[list[str], list[list[str]]]:
    import pyarrow.parquet as pq

    table = pq.read_table(path)
    header = [str(n).strip() for n in table.column_names]
    columns = [table.column(i).to_pylist() for i in range(table.num_columns)]
    rows = [[_text(col[r]) for col in columns] for r in range(table.num_rows)]
    return header, rows


def read_header(path: Path) -> list[str]:
    """The column names of a file, without reading its rows."""
    if path.suffix.lower() == ".parquet":
        import pyarrow.parquet as pq

        return [str(n).strip() for n in pq.read_schema(path).names]
    opener = gzip.open if path.suffix.lower() == ".gz" else open
    with opener(path, "rt", newline="", encoding="utf-8-sig") as fh:
        return [h.strip() for h in next(csv.reader(fh), [])]


def _read_csv(path: Path) -> list[list[str]]:
    opener = gzip.open if path.suffix.lower() == ".gz" else open
    with opener(path, "rt", newline="", encoding="utf-8-sig") as fh:
        return [r for r in csv.reader(fh)]


def _positional_header(spec: ObjectSpec, rows: list[list[str]], full_load: bool) -> list[str]:
    """Header of a CSV file without one (AWS DMS by default): the spec's column order. A full-load row lacks
    the operation column when DMS's IncludeOpForFullLoad is off, so one column fewer means the operation
    column is not there. Any other width shows as added or missing columns."""
    expected = [c.source for c in spec.columns]
    width = max((len(r) for r in rows), default=len(expected))
    if full_load and width == len(expected) - 1:
        op = next((c.source for c in spec.columns if c.name == spec.source.op_column), None)
        if op is not None:
            return [h for h in expected if h != op]
    if width >= len(expected):
        return expected + [f"column_{i}" for i in range(len(expected) + 1, width + 1)]
    return expected[:width]


def read_table(spec: ObjectSpec, path: Path) -> tuple[list[str], list[list[str]], bool]:
    """A landed file's header and data rows as raw strings, and whether it is a full-load file. CSV (also
    gzip) or Parquet; a cdc source can say its CSV files have no header row (D98)."""
    src = spec.source
    cdc = src.connector == "cdc"
    full_load = cdc and src.is_full_load(path.name)
    if path.suffix.lower() == ".parquet" or (cdc and src.reads_parquet):
        header, rows = _read_parquet(path)
    else:
        rows = _read_csv(path)
        if cdc and not src.has_header:
            rows = [r for r in rows if any(cell.strip() for cell in r)]
            return _positional_header(spec, rows, full_load), rows, full_load
        if not rows:
            return [], [], full_load
        header, rows = [h.strip() for h in rows[0]], rows[1:]
    return header, [r for r in rows if any(cell.strip() for cell in r)], full_load


def read_file(
    settings: Settings,
    spec: ObjectSpec,
    path: str | Path,
    batch_id: str,
    load_timestamp: datetime,
    business_date: date | None = None,
) -> FileRead:
    """Read a landed CSV or Parquet file. Values stay raw strings here; typing happens at staging.

    A cdc source maps its operation column onto op_type (I, U, D, B for a before-image), and the CDC tool's
    header columns are left out of the record hash so the hash describes the business values only. A full-load
    file (cdc full_load_pattern, D98) may lack the operation column: its rows load as inserts, with the insert
    code written into the operation column."""
    path = Path(path)
    removed: list[bool] = []
    if spec.source.connector == "rest_api":
        from prism.connectors.rest_api.reader import read_part

        header, raw_rows, removed = read_part(spec, path)
        full_load = False
    else:
        header, raw_rows, full_load = read_table(spec, path)
    change = compare_header(spec, header)
    op_col = spec.source.op_column if spec.source.connector == "cdc" else None
    op_source = next((col.source for col in spec.columns if col.name == op_col), None)
    fill_op = full_load and op_source is not None and op_source in change.missing
    if fill_op:
        change.missing.remove(op_source)
    index = {h: i for i, h in enumerate(header)}
    c = settings.col
    business_date = business_date or load_timestamp.date()
    hashed = hashed_columns(spec)
    ops = op_codes(spec)
    from prism.core.appflow import deleted_column

    deleted = deleted_column(spec)  # a Salesforce row with IsDeleted true is a delete (D112)
    rows: list[dict[str, str]] = []
    for n, raw in enumerate(raw_rows):
        # A REST API part is already in the order of the columns, and two columns may read one list in two ways (D179)
        values = raw if spec.source.connector == "rest_api" else [
            raw[index[col.source]] if col.source in index and index[col.source] < len(raw) else ""
            for col in spec.columns]
        row = {col.name: value for col, value in zip(spec.columns, values)}
        if fill_op:
            row[op_col] = spec.source.op_values.insert
        row[c("batch_id")] = batch_id
        row[c("load_timestamp")] = load_timestamp
        row[c("record_hash")] = record_hash([v for col, v in zip(spec.columns, values) if col.name in hashed])
        if ops:
            raw_op = (row.get(op_col) or "").strip()
            row[c("op_type")] = ops.get(raw_op.upper(), raw_op.upper() or OP_INSERT)
        elif (removed and removed[n]) or (deleted and (row.get(deleted) or "").strip().lower() == "true"):
            row[c("op_type")] = OP_DELETE
        else:
            row[c("op_type")] = OP_INSERT
        row[c("etl_business_date")] = business_date
        row[c("schema_version")] = spec.spec_version
        row[c("source_file")] = path.name
        rows.append(row)
    return FileRead(path=path, file_hash=file_sha256(path), header=header, rows=rows, schema_change=change)
