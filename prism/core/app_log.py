"""The app log (D89): every module's log records, with request ids, full tracebacks and secrets masked.

`setup()` sends the `prism` loggers (and the web server's error logger) to three places:
- a rotating file, `logs/prism.log` by default, one JSON object per line, so it can be read back and filtered;
- the console, one readable line per record (only for `prism serve`; CLI commands keep their own output);
- a ring buffer of the last records in memory, which the Logs page polls for a live tail.

The level comes from `PRISM_LOG_LEVEL` (wins, and locks the Settings page), else the Settings page
(`settings.local.yaml`), else `logging.level` in config.yaml, else INFO, and can change while the server runs.

Every record passes `redact()` before it is written anywhere: known secret values (the GitHub token, API keys,
passwords from env vars) and token-shaped strings are replaced with `***`. The log folder sits outside the
warehouse, so resetting local data on Windows never meets a log file that is held open.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import re
import sys
import threading
import time
import traceback
import uuid
from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from prism.core.config import Settings

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
LEVEL_ENV = "PRISM_LOG_LEVEL"
DIR_ENV = "PRISM_LOG_DIR"
DEFAULTS = {"level": "INFO", "dir": "./logs", "max_mb": 10, "backups": 5, "buffer": 5000}
LOGGERS = ("prism", "uvicorn.error")  # what the app log captures; uvicorn.error carries server start-up and crashes
RING_MAX = 20000

request_id: ContextVar[str | None] = ContextVar("prism_request_id", default=None)
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

log = logging.getLogger("prism.app")


# Secrets ---------------------------------------------------------------------------------------------------

_SECRET_ENV = re.compile(r"(TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL)", re.I)
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})"), "***"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}"), "***"),
    (re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"), "***"),
    (re.compile(r"(?i)\b(bearer|token|basic)\s+[A-Za-z0-9._~+/=\-]{12,}"), r"\1 ***"),
    (re.compile(r"(?i)\b(authorization|x-api-key|api-key)(['\"]?\s*[:=]\s*['\"]?)[^'\"\s,}]+"), r"\1\2***"),
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api_key|apikey|access_key|secret_access_key|"
                r"aws_secret_access_key|aws_session_token)(['\"]?\s*[:=]\s*['\"]?)[^&'\"\s;,}]+"), r"\1\2***"),
    (re.compile(r"(?i)(\b[a-z][a-z0-9+.\-]*://[^/\s:@]+:)[^@\s/]+@"), r"\1***@"),  # scheme://user:password@host
]
_secrets: set[str] = set()
_secrets_lock = threading.Lock()


def register_secret(value: str | None) -> None:
    """Mask this exact value in every log record from now on (a token, a key, a password)."""
    if value and len(value) >= 6:
        with _secrets_lock:
            _secrets.add(value)


def _env_secrets() -> list[str]:
    return [v for k, v in os.environ.items() if v and len(v) >= 8 and _SECRET_ENV.search(k)]


def redact(text: str) -> str:
    if not text:
        return text
    # Shapes first: an exact value that is also a common word (an env var X_PASSWORD=password) would otherwise
    # mask the key in `password=...` and leave the value behind.
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    with _secrets_lock:
        known = set(_secrets)
    for value in sorted(known.union(_env_secrets()), key=len, reverse=True):
        if value in text:
            text = text.replace(value, "***")
    return text


# Records ---------------------------------------------------------------------------------------------------

def _entry(record: logging.LogRecord) -> dict[str, Any]:
    """A record as the log keeps it: time (UTC), level, logger, request id, message and traceback, all masked."""
    cached = getattr(record, "_prism_entry", None)
    if cached is not None:
        return cached
    try:
        message = record.getMessage()
    except Exception:  # noqa: BLE001 - a bad format string must not lose the record
        message = f"{record.msg!r} {record.args!r}"
    exc = None
    if record.exc_info and record.exc_info[0] is not None:
        exc = "".join(traceback.format_exception(*record.exc_info)).rstrip()
    elif record.exc_text:
        exc = record.exc_text
    if record.stack_info:
        exc = f"{exc}\n{record.stack_info}" if exc else record.stack_info
    entry = {
        "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
        "level": record.levelname if record.levelname in LEVELS else ("ERROR" if record.levelno >= 40 else "INFO"),
        "logger": record.name,
        "request_id": getattr(record, "request_id", None) or request_id.get(),
        "message": redact(message),
        "exc": redact(exc) if exc else None,
    }
    record._prism_entry = entry  # type: ignore[attr-defined]  # each handler formats the same masked entry
    return entry


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(_entry(record), ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        e = _entry(record)
        rid = f" [{e['request_id']}]" if e["request_id"] else ""
        line = f"{e['time'][11:23]} {e['level']:<7} {e['logger']}{rid} {e['message']}"
        return f"{line}\n{e['exc']}" if e["exc"] else line


class RingHandler(logging.Handler):
    """Keeps the last records in memory, numbered, for the Logs page's live tail."""

    def __init__(self, size: int):
        super().__init__()
        self.lines: deque[dict[str, Any]] = deque(maxlen=max(100, min(size, RING_MAX)))
        self.seq = 0

    def add(self, entry: dict[str, Any]) -> None:
        with self.lock:  # type: ignore[union-attr]
            self.seq += 1
            self.lines.append({"seq": self.seq, **entry})

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.add(_entry(record))
        except Exception:  # noqa: BLE001
            self.handleError(record)

    def resize(self, size: int) -> None:
        with self.lock:  # type: ignore[union-attr]
            self.lines = deque(self.lines, maxlen=max(100, min(size, RING_MAX)))


class SafeRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """A rotating file that keeps writing when Windows refuses the rename (another process holds the file open,
    such as a second PRISM or an editor): it tries again after a minute instead of printing an error per line."""

    _retry_after = 0.0

    def shouldRollover(self, record: logging.LogRecord) -> int:  # noqa: N802 (logging's name)
        if time.monotonic() < self._retry_after:
            return 0
        return super().shouldRollover(record)

    def doRollover(self) -> None:  # noqa: N802
        try:
            super().doRollover()
        except OSError:
            self._retry_after = time.monotonic() + 60
            if self.stream is None:
                self.stream = self._open()


# Set-up ----------------------------------------------------------------------------------------------------

_state: dict[str, Any] = {"ring": None, "file": None, "console": None, "settings": None, "cfg": None}
_setup_lock = threading.Lock()


def _yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _config_file(settings: Settings) -> dict[str, Any]:
    for name in ("config.yaml", "config.example.yaml"):
        path = settings.root / name
        if path.exists():
            return dict(_yaml(path).get("logging") or {})
    return {}


def _local_file(settings: Settings) -> Path:
    from prism.core import llm

    return settings.root / llm.LOCAL_SETTINGS_FILE


def config(settings: Settings) -> dict[str, Any]:
    """The logging settings in force, each with where it came from."""
    cfg = {**DEFAULTS, **{k: v for k, v in _config_file(settings).items() if v is not None}}
    level, source = str(cfg["level"]).upper(), "config.yaml"
    local = (_yaml(_local_file(settings)).get("logging") or {}).get("level")
    if local:
        level, source = str(local).upper(), "settings.local.yaml"
    env = (os.environ.get(LEVEL_ENV) or "").strip().upper()
    if env:
        level, source = env, f"env:{LEVEL_ENV}"
    if level == "WARN":
        level = "WARNING"
    if level not in LEVELS:
        level, source = "INFO", f"default (ignored {level!r})"
    folder = Path(os.path.expandvars(os.environ.get(DIR_ENV) or str(cfg["dir"])))
    folder = folder if folder.is_absolute() else (settings.root / folder).resolve()
    return {"level": level, "source": source, "locked": bool(env), "dir": folder,
            "max_mb": max(1, int(cfg["max_mb"])), "backups": max(1, int(cfg["backups"])),
            "buffer": int(cfg["buffer"])}


def setup(settings: Settings, *, console: bool = True, file_name: str = "prism.log") -> dict[str, Any]:
    """Attach the app log's handlers (once per process; again replaces them). Safe to call from tests."""
    cfg = config(settings)
    with _setup_lock:
        _detach()
        ring = RingHandler(cfg["buffer"])
        handlers: list[logging.Handler] = [ring]
        file_handler = None
        try:
            cfg["dir"].mkdir(parents=True, exist_ok=True)
            file_handler = SafeRotatingFileHandler(cfg["dir"] / file_name, maxBytes=cfg["max_mb"] * 1024 * 1024,
                                                   backupCount=cfg["backups"], encoding="utf-8", delay=True)
            file_handler.setFormatter(JsonFormatter())
            handlers.append(file_handler)
        except OSError as exc:
            print(f"PRISM: cannot write the app log in {cfg['dir']}: {exc}", file=sys.stderr)
        console_handler = None
        if console:
            console_handler = logging.StreamHandler(sys.stderr)
            console_handler.setFormatter(ConsoleFormatter())
            handlers.append(console_handler)
        _state.update(ring=ring, file=file_handler, console=console_handler, settings=settings, cfg=cfg)
        _prime(ring, file_handler)
        for name in LOGGERS:
            logger = logging.getLogger(name)
            for h in handlers:
                logger.addHandler(h)
        prism_logger = logging.getLogger("prism")
        prism_logger.propagate = False  # the root logger's own handlers would print every line twice
        _apply_level(cfg["level"])
        _hook_uncaught()
    return cfg


def attach_server_loggers() -> None:
    """The web server configures its loggers after the app is built; attach to them again once it has."""
    handlers = [h for h in (_state["ring"], _state["file"], _state["console"]) if h is not None]
    for name in LOGGERS[1:]:
        logger = logging.getLogger(name)
        for h in handlers:
            if h not in logger.handlers and not (h is _state["console"] and logger.handlers):
                logger.addHandler(h)


def teardown() -> None:
    """Remove the app log's handlers and give the loggers back their defaults (tests)."""
    with _setup_lock:
        _detach()
        _state.update(ring=None, file=None, console=None, settings=None, cfg=None)
        logging.getLogger("prism").propagate = True
        logging.getLogger("prism").setLevel(logging.NOTSET)


def _detach() -> None:
    for name in LOGGERS:
        logger = logging.getLogger(name)
        for h in list(logger.handlers):
            if h in (_state["ring"], _state["file"], _state["console"]):
                logger.removeHandler(h)
    if _state["file"] is not None:
        _state["file"].close()


def _apply_level(level: str) -> None:
    value = getattr(logging, level, logging.INFO)
    logging.getLogger("prism").setLevel(value)
    for h in (_state["ring"], _state["file"]):
        if h is not None:
            h.setLevel(value)
    if _state["console"] is not None:
        _state["console"].setLevel(value)


def _prime(ring: RingHandler, file_handler: logging.Handler | None) -> None:
    """Load the end of the current file into the ring, so the Logs page shows what happened before a restart."""
    path = Path(getattr(file_handler, "baseFilename", "")) if file_handler else None
    if not path or not path.exists():
        return
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            fh.seek(max(0, size - 1024 * 1024))
            tail = fh.read().decode("utf-8", errors="replace").splitlines()[1 if size > 1024 * 1024 else 0:]
    except OSError:
        return
    for raw in tail[-(ring.lines.maxlen or 1000):]:
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if isinstance(item, dict) and "message" in item:
            ring.add({k: item.get(k) for k in ("time", "level", "logger", "request_id", "message", "exc")})


_hooked = False


def _hook_uncaught() -> None:
    """Errors that escape a background thread or the main program go to the log too."""
    global _hooked
    if _hooked:
        return
    _hooked = True
    previous_thread_hook = threading.excepthook

    def thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is not SystemExit and args.exc_value is not None:
            logging.getLogger("prism.app").error("Uncaught error in thread %s",
                                                 getattr(args.thread, "name", "?"),
                                                 exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        previous_thread_hook(args)

    threading.excepthook = thread_hook
    previous_hook = sys.excepthook

    def hook(exc_type, exc, tb) -> None:
        if not issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            logging.getLogger("prism.app").error("Uncaught error", exc_info=(exc_type, exc, tb))
        previous_hook(exc_type, exc, tb)

    sys.excepthook = hook


# Level from the Settings page ------------------------------------------------------------------------------

class LoggingSettingsError(ValueError):
    """A logging setting that cannot be saved; the message is safe to show."""


def view(settings: Settings) -> dict[str, Any]:
    cfg = config(settings)
    file_handler = _state["file"]
    path = Path(file_handler.baseFilename) if file_handler is not None else cfg["dir"] / "prism.log"
    try:
        shown = str(path.relative_to(settings.root))
    except ValueError:
        shown = str(path)
    files = sorted(p.name for p in path.parent.glob(f"{path.name}*")) if path.parent.exists() else []
    return {"level": cfg["level"], "source": cfg["source"], "locked": cfg["locked"], "env_var": LEVEL_ENV,
            "levels": list(LEVELS), "file": shown.replace("\\", "/"), "files": files, "max_mb": cfg["max_mb"],
            "backups": cfg["backups"], "active": _state["ring"] is not None}


def set_level(settings: Settings, level: str | None) -> dict[str, Any]:
    """Save the level in settings.local.yaml (empty goes back to config.yaml) and apply it now."""
    cfg = config(settings)
    if cfg["locked"]:
        raise LoggingSettingsError(f"{LEVEL_ENV} sets the level to {cfg['level']}; unset it to change it here")
    value = (level or "").strip().upper()
    if value and value not in LEVELS:
        raise LoggingSettingsError(f"Level must be one of {', '.join(LEVELS)}")
    from prism.core import settings_store

    data = settings_store._read_local(settings)
    block = dict(data.get("logging") or {})
    if value:
        block["level"] = value
    else:
        block.pop("level", None)
    if block:
        data["logging"] = block
    else:
        data.pop("logging", None)
    settings_store._write_local(settings, data)
    new = config(settings)
    previous = logging.getLevelName(logging.getLogger("prism").level)
    _apply_level(new["level"])
    log.warning("Log level changed from %s to %s on the Settings page", previous, new["level"])
    return view(settings)


# Reading the log -------------------------------------------------------------------------------------------

def tail(after: int = 0, level: str = "DEBUG", text: str | None = None, request: str | None = None,
         logger: str | None = None, limit: int = 500) -> dict[str, Any]:
    """Records after sequence number `after` at `level` or above, optionally containing `text`, from one request
    or one logger family. `next` is the cursor for the next call; `reset` says the server restarted."""
    ring: RingHandler | None = _state["ring"]
    if ring is None:
        return {"lines": [], "next": 0, "reset": False, "active": False}
    floor = LEVELS.index(level.upper()) if level.upper() in LEVELS else 0
    needle = (text or "").lower()
    limit = max(1, min(int(limit), 2000))
    with ring.lock:  # type: ignore[union-attr]
        latest = ring.seq
        items = list(ring.lines)
    reset = after > latest
    if reset:
        after = 0
    out = []
    for item in items:
        if item["seq"] <= after:
            continue
        if item["level"] in LEVELS and LEVELS.index(item["level"]) < floor:
            continue
        if request and item.get("request_id") != request:
            continue
        if logger and not (item["logger"] == logger or item["logger"].startswith(logger + ".")):
            continue
        if needle and needle not in f"{item['message']}\n{item.get('exc') or ''}\n{item['logger']}".lower():
            continue
        out.append(item)
    trimmed = len(out) > limit
    out = out[-limit:]
    return {"lines": out, "next": latest, "reset": reset, "trimmed": trimmed, "active": True,
            "oldest": items[0]["seq"] if items else 0}


def log_file(settings: Settings) -> Path | None:
    file_handler = _state["file"]
    if file_handler is not None:
        file_handler.flush()
        path = Path(file_handler.baseFilename)
        return path if path.exists() else None
    return None


# Request ids and browser errors ----------------------------------------------------------------------------

def new_request_id(incoming: str | None = None) -> str:
    """The caller's X-Request-ID when it is a plain id, else a new short one."""
    if incoming and _REQUEST_ID.match(incoming):
        return incoming
    return uuid.uuid4().hex[:12]


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_client_times: deque[float] = deque(maxlen=30)


def client_event(level: str, message: str, detail: str | None = None, url: str | None = None) -> bool:
    """An error the browser saw (a script error, a failed call), logged as prism.web. At most 30 a minute."""
    now = time.monotonic()
    if len(_client_times) == _client_times.maxlen and now - _client_times[0] < 60:
        return False
    _client_times.append(now)
    value = getattr(logging, (level or "").upper(), logging.ERROR) if (level or "").upper() in LEVELS else logging.ERROR
    clean = _CONTROL.sub(" ", (message or "")[:2000])
    where = f" at {_CONTROL.sub(' ', url[:300])}" if url else ""
    extra_text = _CONTROL.sub("", (detail or "")[:8000]).replace("\r", "")
    logging.getLogger("prism.web").log(value, "Browser: %s%s%s", clean, where,
                                       f"\n{extra_text}" if extra_text else "")
    return True
