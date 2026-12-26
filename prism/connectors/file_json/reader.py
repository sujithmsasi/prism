"""Read the records of a JSON file one at a time, however big the file is (D178).

Memory holds one read buffer and one record, never the file. The records can be laid out in four ways, worked out
from the first characters:

- `lines`: one record per line (JSON Lines)
- `array`: one big list, `[{...}, {...}]`
- `wrapped`: a list inside an object, `{"entities": [{...}]}`, found by `records_path`
- `concatenated`: records one after another, each over several lines

The file can be plain, gzip or zip. Standard library only, so the same file runs on a laptop and in an AWS Lambda.
"""

from __future__ import annotations

import codecs
import gzip
import io
import json
import re
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, BinaryIO

from prism.core.json_path import Number, format_path, parse_path

CHUNK = 4 * 1024 * 1024
MAX_RECORD_BYTES = 256 * 1024 * 1024
JSON_SUFFIXES = (".json", ".jsonl", ".ndjson")
_SPACE = re.compile(r"[ \t\r\n]*")
_SEPARATOR = re.compile(r"[ \t\r\n,]*")
_NEAR_END = 16  # an error this close to the end of the buffer means the record goes on in the next chunk


class JsonFileError(ValueError):
    """The file cannot be read as JSON records; the message is safe to show."""


def _refuse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON value")


_DECODER = json.JSONDecoder(parse_float=Number, parse_int=Number, parse_constant=_refuse_constant)


@contextmanager
def _closing(stream: BinaryIO) -> Iterator[BinaryIO]:
    try:
        yield stream
    finally:
        stream.close()


def is_json_name(name: str) -> bool:
    low = name.lower()
    return low.removesuffix(".gz").endswith(JSON_SUFFIXES) or low.endswith(".zip")


def open_members(path: str | Path) -> Iterator[tuple[str, BinaryIO]]:
    """The JSON files inside a delivered file, each as a stream of plain bytes: the file itself, the gzip content,
    or every JSON file of a zip in name order."""
    path = Path(path)
    low = path.name.lower()
    if low.endswith(".zip"):
        try:
            archive = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            raise JsonFileError(f"{path.name} is not a complete zip file") from exc
        with archive:
            names = sorted(n for n in archive.namelist() if n.lower().endswith(JSON_SUFFIXES))
            if not names:
                raise JsonFileError(f"{path.name} has no .json, .jsonl or .ndjson file inside")
            for name in names:
                with _closing(archive.open(name)) as fh:
                    yield name, fh
        return
    with _closing(gzip.open(path, "rb") if low.endswith(".gz") else path.open("rb")) as fh:
        yield path.name, fh


class RecordReader:
    """Iterate (raw bytes, value) for every record of one JSON stream.

    `value` is None for the `lines` layout: the caller parses a line only when it needs to, because a line that did
    not change since the last load never needs parsing. Use `parse` for that.

    `offset` is the byte position after the last record given out. A new reader over the same file with
    `start=offset`, `layout` and `count` carries on from there, which is how a run with a time limit continues."""

    def __init__(self, stream: BinaryIO, records_path: str = "$", *, name: str = "file", start: int = 0,
                 layout: str | None = None, count: int = 0, chunk: int = CHUNK,
                 max_record_bytes: int = MAX_RECORD_BYTES):
        self.stream = stream
        self.steps = parse_path(records_path)
        self.name = name
        self.layout = layout
        self.count = count
        self.chunk = chunk
        self.max_record_bytes = max_record_bytes
        self._base = start  # byte position of the first character of _buf
        self._resumed = start > 0
        self._buf = ""
        self._pos = 0
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._eof = False
        self._line_offset = start
        if start:
            stream.seek(start)

    # Buffer ----------------------------------------------------------------------------------------------

    def _read(self, size: int) -> bytes:
        try:
            data = self.stream.read(size)
        except (EOFError, zipfile.BadZipFile, gzip.BadGzipFile, OSError) as exc:
            raise JsonFileError(f"{self.name} is damaged or cut off after record {self.count:,}: {exc}") from exc
        except Exception as exc:  # zlib.error has no common base with the others
            if type(exc).__name__ == "error":
                raise JsonFileError(f"{self.name} is damaged after record {self.count:,}: {exc}") from exc
            raise
        return data

    def _fill(self) -> bool:
        """Drop what was read and add the next chunk. Doubles the chunk for a record bigger than one, so a big
        record is scanned a few times at most. False at the end of the file."""
        if self._eof:
            return False
        if self._pos:
            self._base += len(self._buf[: self._pos].encode("utf-8"))
            self._buf = self._buf[self._pos:]
            self._pos = 0
        data = self._read(max(self.chunk, len(self._buf)))
        try:
            text = self._decoder.decode(data, final=not data)
        except UnicodeDecodeError as exc:
            raise JsonFileError(f"{self.name} is not UTF-8 text (near record {self.count + 1:,})") from exc
        if not data:
            self._eof = True
        self._buf += text
        return bool(data)

    def _skip(self, pattern: re.Pattern[str] = _SPACE) -> str:
        """Move past blanks and return the next character, or "" at the end of the file."""
        while True:
            self._pos = pattern.match(self._buf, self._pos).end()
            if self._pos < len(self._buf):
                return self._buf[self._pos]
            if not self._fill():
                return ""

    @property
    def offset(self) -> int:
        if self.layout == "lines":
            return self._line_offset
        return self._base + len(self._buf[: self._pos].encode("utf-8"))

    # Values ----------------------------------------------------------------------------------------------

    def _decode(self) -> Any:
        """The JSON value at the current position, reading more of the file until it is complete."""
        while True:
            try:
                value, end = _DECODER.raw_decode(self._buf, self._pos)
            except json.JSONDecodeError as exc:
                unfinished = exc.pos >= len(self._buf) - _NEAR_END or exc.msg.startswith("Unterminated string")
                if not unfinished:
                    raise self._broken(exc.msg) from exc
                if len(self._buf) - self._pos > self.max_record_bytes:
                    raise self._too_big() from exc
                if not self._fill():
                    raise JsonFileError(
                        f"{self.name} is cut off: record {self.count + 1:,} is not complete. Ask for the file "
                        "again") from exc
                continue
            except RecursionError as exc:
                raise self._broken("too many levels inside each other") from exc
            except ValueError as exc:
                raise self._broken(str(exc)) from exc
            if end == len(self._buf) and not isinstance(value, (dict, list)) and self._buf[end - 1] != '"' and self._fill():
                continue  # a number at the end of the buffer may have more digits in the next block
            self._pos, start = end, self._pos
            self._raw = (start, end)
            return value

    def _broken(self, why: str) -> JsonFileError:
        return JsonFileError(f"{self.name}: record {self.count + 1:,} is not correct JSON (near byte "
                             f"{self.offset:,}): {why}")

    def _too_big(self) -> JsonFileError:
        mb = self.max_record_bytes // (1024 * 1024)
        hint = ("" if self.steps else " If the records are in a list inside one big object, set the records path to "
                                      "that list, for example $.entities.")
        return JsonFileError(f"{self.name}: record {self.count + 1:,} is bigger than {mb} MB, or its text never "
                             f"closes.{hint}")

    def parse(self, raw: bytes) -> dict[str, Any]:
        """Parse one line of the `lines` layout."""
        try:
            value = _DECODER.decode(raw.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise JsonFileError(f"{self.name} is not UTF-8 text (record {self.count:,})") from exc
        except RecursionError as exc:
            raise JsonFileError(f"{self.name}: record {self.count:,} has too many levels inside each other") from exc
        except ValueError as exc:
            why = "is cut off or not correct JSON" if self._eof else "is not correct JSON"
            raise JsonFileError(f"{self.name}: record {self.count:,} {why}: {exc}") from exc
        return self._record(value, self.count)

    def _record(self, value: Any, number: int) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise JsonFileError(f"{self.name}: record {number:,} is not an object with named fields")
        return value

    # Layouts ---------------------------------------------------------------------------------------------

    def __iter__(self) -> Iterator[tuple[bytes, dict[str, Any] | None]]:
        if not self._resumed:
            self._start()
        if self.layout == "lines":
            return self._lines()
        return self._values()

    def _start(self) -> None:
        self._fill()
        if self._buf.startswith("\ufeff"):  # a byte order mark some tools write
            self._buf = self._buf[1:]
            self._base = self._line_offset = 3
        first = self._skip()
        if first == "":
            raise JsonFileError(f"{self.name} is empty")
        if self.steps:
            self._enter_path()
            self.layout = "wrapped"
        elif first == "[":
            self._pos += 1
            self.layout = "array"
        elif first == "{":
            self.layout = "lines" if self._first_line_is_a_record() else "concatenated"
        else:
            raise JsonFileError(f"{self.name} does not start with a JSON object or list")

    def _first_line_is_a_record(self) -> bool:
        while "\n" not in self._buf[self._pos:] and len(self._buf) < self.max_record_bytes and self._fill():
            pass
        end = self._buf.find("\n", self._pos)
        line = self._buf[self._pos:] if end < 0 else self._buf[self._pos:end]
        try:
            return isinstance(_DECODER.decode(line.strip()), dict)
        except (ValueError, RecursionError):
            return False

    def _enter_path(self) -> None:
        """Move to the first item of the list at records_path, reading past the fields before it."""
        where = format_path(self.steps)
        for depth, wanted in enumerate(self.steps):
            if self._skip() != "{":
                raise JsonFileError(f"{self.name} has no object at {format_path(self.steps[:depth])}, so there are "
                                    f"no records at {where}")
            self._pos += 1
            while True:
                if self._skip(_SEPARATOR) in ("}", ""):
                    raise JsonFileError(f"{self.name} has no field {wanted!r}, so there are no records at {where}")
                name = self._decode()
                if self._skip() != ":":
                    raise self._broken("a field name without a value")
                self._pos += 1
                self._skip()
                if name == wanted:
                    break
                self._decode()
        if self._skip() != "[":
            raise JsonFileError(f"{self.name}: {where} is not a list of records")
        self._pos += 1

    def _values(self) -> Iterator[tuple[bytes, dict[str, Any]]]:
        listed = self.layout in ("array", "wrapped")
        while True:
            c = self._skip(_SEPARATOR if listed else _SPACE)
            if c == "":
                if listed:
                    raise JsonFileError(f"{self.name} is cut off after record {self.count:,}: the list never closes. "
                                        "Ask for the file again")
                return
            if listed and c == "]":
                self._pos += 1
                if self.layout == "array" and self._skip() != "":
                    raise JsonFileError(f"{self.name} has more text after its list of {self.count:,} records")
                return
            value = self._record(self._decode(), self.count + 1)
            start, end = self._raw
            self.count += 1
            yield self._buf[start:end].encode("utf-8"), value

    def _lines(self) -> Iterator[tuple[bytes, None]]:
        held = [self._buf[self._pos:].encode("utf-8") + self._decoder.getstate()[0]]
        self._line_offset = self._base + len(self._buf[: self._pos].encode("utf-8"))
        self._buf, self._pos = "", 0
        size = len(held[0])
        while True:
            data = b"" if self._eof else self._read(self.chunk)
            if not data:
                self._eof = True
            if data and b"\n" not in data and b"\n" not in held[0]:
                held.append(data)
                size += len(data)
                if size > self.max_record_bytes:
                    raise self._too_big()
                continue
            lines = b"".join([*held, data]).split(b"\n")
            tail = lines.pop()
            if not data and tail:
                lines.append(tail)
                tail = b""
            for line in lines:
                self._line_offset += len(line) + 1
                raw = line.strip()
                if raw:
                    self.count += 1
                    yield raw, None
            held, size = [tail], len(tail)
            if not data:
                return


def reader_for_bytes(data: bytes, records_path: str = "$", name: str = "sample") -> RecordReader:
    return RecordReader(io.BytesIO(data), records_path, name=name)
