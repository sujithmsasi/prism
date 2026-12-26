"""Split a very large JSON file into small part files that load one by one (D178).

One pass over the file: each record is compared with the index of the last load, and only new and changed records are
written, one per line, to `part-00001.jsonl.gz`, `part-00002.jsonl.gz` and so on. A part closes at a number of records
or at a size, whichever comes first. Memory stays at one buffer plus one record, whatever the file size.

A run with a time limit (an AWS Lambda) passes `stop_after` seconds. The result then has a `checkpoint`, and the next
call carries on from it."""

from __future__ import annotations

import gc
import gzip
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from prism.connectors.file_json.index import RecordIndex, text_hash
from prism.connectors.file_json.reader import JsonFileError, RecordReader, open_members

BATCH = 1000  # records compared with the index together, or fewer when they are large:
BATCH_BYTES = 8 * 1024 * 1024
PART_RECORDS = 20_000
PART_BYTES = 128 * 1024 * 1024  # of JSON text, before compression
_ONE_LINE = bytes.maketrans(b"\r\n", b"  ")  # a line break in JSON is always between values, never inside one


@contextmanager
def no_garbage_checks() -> Iterator[None]:
    """Turn Python's cycle collector off while records are parsed. Parsed JSON has no cycles, so nothing is kept
    longer, and the collector would otherwise walk every new object: about a third of the parsing time."""
    was_on = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_on:
            gc.enable()


@dataclass
class Part:
    number: int
    path: Path
    records: int = 0
    bytes: int = 0


@dataclass
class Checkpoint:
    """Where a stopped split carries on: the member of the file, the byte after its last record and its layout."""

    member: str
    offset: int
    layout: str
    count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SplitResult:
    records: int = 0
    changed: int = 0
    unchanged: int = 0
    left_out: int = 0  # records of a kind the spec does not keep
    left_out_why: str = ""  # which kinds, in words; kept here so a run that carries on after a stop can say it too
    bytes_read: int = 0
    seconds: float = 0.0
    layout: str = ""
    parts: list[Part] = field(default_factory=list)
    checkpoint: Checkpoint | None = None  # set when the time ran out before the end of the file

    @property
    def mb_per_second(self) -> float:
        return self.bytes_read / 1e6 / self.seconds if self.seconds else 0.0


class _Writer:
    def __init__(self, folder: Path, result: SplitResult, part_records: int, part_bytes: int):
        self.folder, self.result = folder, result
        self.part_records, self.part_bytes = max(1, part_records), max(1, part_bytes)
        self._fh: gzip.GzipFile | None = None

    def write(self, raw: bytes) -> int:
        """Write one record and return the number of its part."""
        part = self.result.parts[-1] if self._fh else None
        if part and (part.records >= self.part_records or part.bytes + len(raw) > self.part_bytes):
            self.close()
            part = None
        if part is None:
            number = len(self.result.parts) + 1
            part = Part(number, self.folder / f"part-{number:05d}.jsonl.gz")
            self._fh = gzip.open(part.path, "wb", compresslevel=1)
            self.result.parts.append(part)
        self._fh.write(raw.translate(_ONE_LINE) + b"\n")
        part.records += 1
        part.bytes += len(raw)
        return part.number

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None


@no_garbage_checks()
def split_file(path: str | Path, folder: str | Path, *, key_of: Callable[[dict[str, Any]], bytes],
               records_path: str = "$", keep: Callable[[dict[str, Any]], bool] | None = None,
               index: RecordIndex | None = None, track_seen: bool = False, reload_all: bool = False,
               part_records: int = PART_RECORDS, part_bytes: int = PART_BYTES,
               start: Checkpoint | None = None, parts: list[Part] | None = None, stop_after: float | None = None,
               progress: Callable[[SplitResult], None] | None = None) -> SplitResult:
    """Split one delivered file (plain, gzip or zip) into part files in `folder`.

    `key_of` gives a record's key as bytes and raises ValueError when the record has none. `keep` says whether the
    record is of a kind the spec loads. With an `index`, records whose text is unchanged are not written;
    `reload_all` writes them anyway. `track_seen` notes every key, for a full export where a missing record means a
    deleted one."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    result = SplitResult(parts=list(parts or []))
    out = _Writer(folder, result, part_records, part_bytes)
    began = time.monotonic()
    if index and start is None:
        index.begin()

    def handle(reader: RecordReader, batch: list[tuple[bytes, dict[str, Any] | None, int]]) -> None:
        hashes = [text_hash(raw) for raw, _, _ in batch]
        known = index.unchanged(hashes) if index and not reload_all else {}
        changed: dict[bytes, tuple[bytes, bytes, int]] = {}
        seen: list[bytes] = []
        for (raw, value, number), digest in zip(batch, hashes):
            result.records += 1
            key = known.get(digest)
            if key is not None and key not in changed:
                result.unchanged += 1
                seen.append(key)
                continue
            if value is None:
                at, reader.count = reader.count, number  # so an error names this record
                value = reader.parse(raw)
                reader.count = at
            if keep and not keep(value):
                result.left_out += 1
                continue
            try:
                key = key_of(value)
            except ValueError as exc:
                raise JsonFileError(f"{reader.name}: record {number:,}: {exc}") from exc
            part = out.write(raw)
            result.changed += 1
            changed[key] = (key, digest, part)
            seen.append(key)
        if index:
            index.add_pending(changed.values())
            if track_seen:
                index.add_seen(seen)
        batch.clear()

    members = open_members(path)
    try:
        for name, stream in members:
            if start and name < start.member:
                continue
            here = start if start and name == start.member else None
            reader = RecordReader(stream, records_path, name=name, start=here.offset if here else 0,
                                  layout=here.layout if here else None, count=here.count if here else 0)
            before = result.bytes_read
            first = reader._base
            batch: list[tuple[bytes, dict[str, Any] | None, int]] = []
            waiting = 0
            for raw, value in reader:
                batch.append((raw, value, reader.count))
                waiting += len(raw)
                if len(batch) >= BATCH or waiting >= BATCH_BYTES:
                    handle(reader, batch)
                    waiting = 0
                    result.bytes_read = before + reader.offset - first
                    result.seconds = time.monotonic() - began
                    if progress:
                        progress(result)
                    if stop_after is not None and result.seconds >= stop_after:
                        result.checkpoint = Checkpoint(name, reader.offset, reader.layout or "", reader.count)
                        break
            if batch:
                handle(reader, batch)
            result.bytes_read = before + reader.offset - first
            result.layout = reader.layout or ""
            if result.checkpoint:
                break
    finally:
        members.close()
        out.close()
        if index:
            index.flush()
    result.seconds = time.monotonic() - began
    return result
