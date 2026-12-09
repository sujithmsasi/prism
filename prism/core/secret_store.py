"""PRISM's own store for connection secrets, encrypted at rest (D111).

A connection secret (today the Salesforce connection JSON) is kept in a small SQLite database in the warehouse's
`_prism/` folder, each value encrypted with Fernet (AES-128-CBC with an HMAC-SHA256 check, from `cryptography`).
The database alone reveals nothing: copying it, attaching it to a ticket or committing it by mistake leaks no
secret.

The key never sits next to the database:

- PRISM_SECRET_KEY, when set (a Fernet key: 32 url-safe base64 bytes), is the key. A shared or headless machine
  sets it from its own secret store.
- Otherwise the key is a file in the user's own settings folder, outside every repository and warehouse:
  %APPDATA%/prism/secret.key on Windows, $XDG_CONFIG_HOME/prism/secret.key (default ~/.config) elsewhere, made
  on first use and readable by the owner only. PRISM_SECRET_KEY_FILE names another file.

Losing the key makes the stored values unreadable; PRISM then says so and the connection is entered (or signed in)
again. PRISM never writes these secrets to AWS: the deployment puts each environment's secret in Secrets Manager.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from prism.core.config import Settings

KEY_ENV = "PRISM_SECRET_KEY"
KEY_FILE_ENV = "PRISM_SECRET_KEY_FILE"


class SecretStoreError(RuntimeError):
    """The store cannot read or write a secret; the message is safe to show."""


def db_path(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "secrets.db"


def key_file() -> Path:
    if os.environ.get(KEY_FILE_ENV):
        return Path(os.environ[KEY_FILE_ENV])
    if os.name == "nt" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"])
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "prism" / "secret.key"


def key_location() -> str:
    """Where the key comes from, for the form and the docs (an env var name or a file path, never the key)."""
    return f"env {KEY_ENV}" if os.environ.get(KEY_ENV) else str(key_file())


def _fernet(create: bool):
    from cryptography.fernet import Fernet

    if os.environ.get(KEY_ENV):
        try:
            return Fernet(os.environ[KEY_ENV].strip().encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise SecretStoreError(f"{KEY_ENV} is not a valid key (32 url-safe base64-encoded bytes)") from exc
    path = key_file()
    if not path.exists():
        if not create:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(Fernet.generate_key())
    try:
        return Fernet(path.read_bytes().strip())
    except ValueError as exc:
        raise SecretStoreError(f"the key file {path} is not a valid key") from exc


def _connect(settings: Settings) -> sqlite3.Connection:
    path = db_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute("CREATE TABLE IF NOT EXISTS secrets (name TEXT PRIMARY KEY, value BLOB NOT NULL, "
               "updated_at TEXT NOT NULL)")
    return db


def put(settings: Settings, name: str, value: str | None) -> None:
    """Store (encrypted) or, with no value, delete the secret called name."""
    with closing(_connect(settings)) as db, db:
        if not value:
            db.execute("DELETE FROM secrets WHERE name = ?", (name,))
            return
        token = _fernet(create=True).encrypt(value.encode("utf-8"))
        db.execute("INSERT INTO secrets (name, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                   "value = excluded.value, updated_at = excluded.updated_at",
                   (name, token, datetime.now(timezone.utc).isoformat(timespec="seconds")))


def get(settings: Settings, name: str) -> str | None:
    """The secret called name, or None when the store does not hold it."""
    if not db_path(settings).exists():
        return None
    with closing(_connect(settings)) as db:
        row = db.execute("SELECT value FROM secrets WHERE name = ?", (name,)).fetchone()
    if row is None:
        return None
    from cryptography.fernet import InvalidToken

    fernet = _fernet(create=False)
    if fernet is None:
        raise SecretStoreError(f"{name} is stored encrypted but the key ({key_location()}) is missing: enter or "
                               "sign in to the connection again")
    try:
        return fernet.decrypt(bytes(row[0])).decode("utf-8")
    except InvalidToken as exc:
        raise SecretStoreError(f"{name} was encrypted with another key than {key_location()}: enter or sign in to "
                               "the connection again") from exc


def names(settings: Settings) -> list[str]:
    if not db_path(settings).exists():
        return []
    with closing(_connect(settings)) as db:
        return [r[0] for r in db.execute("SELECT name FROM secrets ORDER BY name")]
