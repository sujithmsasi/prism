"""What was loaded last time, one short row per record, so an unchanged record is skipped before it is parsed (D178).

A small SQLite file: the record's key and a hash of its JSON text. It is only a memory aid. When it is lost, or the
spec changes, every record is read again and the datalake's own row hashes still keep unchanged rows out."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterable
from pathlib import Path

SHORT = 16  # bytes kept of each SHA-256: far more than enough to tell records apart


def text_hash(raw: bytes) -> bytes:
    return hashlib.sha256(raw).digest()[:SHORT]


class RecordIndex:
    def __init__(self, path: str | Path, digest: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._open(digest)
        except sqlite3.DatabaseError:  # a file left half written by a killed run: start again
            self.db.close()
            self.path.unlink(missing_ok=True)
            self._open(digest)

    def _open(self, digest: str) -> None:
        self.db = sqlite3.connect(self.path)
        self.db.executescript("""
            PRAGMA journal_mode = MEMORY; PRAGMA synchronous = OFF; PRAGMA cache_size = -65536;
            CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS loaded (key BLOB PRIMARY KEY, hash BLOB) WITHOUT ROWID;
            CREATE INDEX IF NOT EXISTS loaded_hash ON loaded (hash);
            CREATE TABLE IF NOT EXISTS pending (key BLOB PRIMARY KEY, hash BLOB, part INTEGER) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS seen (key BLOB PRIMARY KEY) WITHOUT ROWID;
        """)
        known = self.db.execute("SELECT value FROM meta WHERE name = 'digest'").fetchone()
        if known is None or known[0] != digest:  # other columns or tables: every record must be read again
            self.db.execute("DELETE FROM loaded")
            self.db.execute("INSERT OR REPLACE INTO meta VALUES ('digest', ?)", (digest,))
        self.db.commit()

    @classmethod
    def read_only(cls, path: str | Path) -> "RecordIndex":
        """For a second process, which only asks where the records of this run are."""
        self = cls.__new__(cls)
        self.path = Path(path)
        self.db = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True, timeout=60)
        return self

    def part_of(self, key: bytes) -> int | None:
        """The part that has the last version of this record."""
        found = self.db.execute("SELECT part FROM pending WHERE key = ?", (key,)).fetchone()
        return found[0] if found else None

    def close(self) -> None:
        self.db.close()

    def begin(self) -> None:
        """Forget what an earlier run read but did not load."""
        self.db.execute("DELETE FROM pending")
        self.db.execute("DELETE FROM seen")
        self.db.commit()

    def unchanged(self, hashes: list[bytes]) -> dict[bytes, bytes]:
        """hash -> key for the records whose JSON text is exactly what was loaded last. A key that this run already
        found changed is left out, so when a file holds a record twice the later one still wins."""
        marks = ",".join("?" * len(hashes))
        return dict(self.db.execute(
            f"SELECT l.hash, l.key FROM loaded l LEFT JOIN pending p ON p.key = l.key "
            f"WHERE l.hash IN ({marks}) AND p.key IS NULL", hashes))

    def add_pending(self, rows: Iterable[tuple[bytes, bytes, int]]) -> None:
        self.db.executemany("INSERT OR REPLACE INTO pending VALUES (?, ?, ?)", rows)

    def add_seen(self, keys: Iterable[bytes]) -> None:
        self.db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", ((k,) for k in keys))

    def waiting(self) -> int:
        """How many records this run read and did not load yet."""
        return self.db.execute("SELECT count(*) FROM pending").fetchone()[0]

    def flush(self) -> None:
        self.db.commit()

    def start_loading(self) -> None:
        """Before the first part loads: forget the old text of every record about to change. A run that stops halfway
        can then never leave a record whose old text still counts as loaded."""
        self.db.execute("DELETE FROM loaded WHERE key IN (SELECT key FROM pending)")
        self.db.commit()

    def forget_all(self) -> None:
        self.db.execute("DELETE FROM loaded")
        self.db.commit()

    def part_loaded(self, part: int) -> None:
        """The records of this part are in the datalake: a run that stops later does not load them again."""
        self.db.execute("INSERT OR REPLACE INTO loaded SELECT key, hash FROM pending WHERE part <= ?", (part,))
        self.db.execute("DELETE FROM pending WHERE part <= ?", (part,))
        self.db.commit()

    def not_seen(self, keys: Iterable[bytes]) -> set[bytes]:
        """Of these keys, the ones the file did not have."""
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS asked (key BLOB PRIMARY KEY) WITHOUT ROWID")
        self.db.execute("DELETE FROM asked")
        self.db.executemany("INSERT OR IGNORE INTO asked VALUES (?)", ((k,) for k in keys))
        gone = {k for (k,) in self.db.execute("SELECT key FROM asked EXCEPT SELECT key FROM seen")}
        self.db.commit()
        return gone

    def forget(self, keys: Iterable[bytes]) -> None:
        self.db.executemany("DELETE FROM loaded WHERE key = ?", ((k,) for k in keys))
        self.db.commit()
