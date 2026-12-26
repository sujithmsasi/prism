"""A run's progress log: what the pipeline and the engine are doing, line by line (D65).

While a run is going, lines collect in memory under the log id the caller chose, so the UI can poll them and show
a live log. When a file's run finishes, its lines are also written to `warehouse/_prism/logs/<batch_id>.log`, so
"View log" works afterwards. Runs take turns (one at a time), so one active log at a time is enough. Only a fill of the past
goes on beside other runs, and its thread has a log of its own (D217).
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

MAX_LOGS = 20  # live logs kept in memory for polling after they finish
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")

_lock = threading.Lock()
_logs: dict[str, dict[str, Any]] = {}
_active: str | None = None
_own = threading.local()  # the log of a thread that works beside the runs
_app_log = logging.getLogger("prism.run")
_LEVELS = {"info": logging.INFO, "warn": logging.WARNING, "error": logging.ERROR, "spark": logging.DEBUG}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


def _current() -> str | None:
    return getattr(_own, "id", None) or _active


def log(text: str, level: str = "info") -> None:
    """Add a line to the active run's log (no-op when nothing is running). Every line also goes to the app log
    (D89), with Spark's own lines at DEBUG."""
    _app_log.log(_LEVELS.get(level, logging.INFO), "%s", text)
    with _lock:
        if (active := _current()) not in _logs:
            return
        _logs[active]["lines"].append({"time": _now(), "level": level, "text": text})


def mark() -> int:
    """The number of lines so far, to save one file's part of the log later."""
    with _lock:
        return len(_logs[active]["lines"]) if (active := _current()) in _logs else 0


def lines_since(start: int) -> list[dict[str, str]]:
    with _lock:
        return list(_logs[active]["lines"][start:]) if (active := _current()) in _logs else []


@contextmanager
def capture(log_id: str | None, own: bool = False) -> Iterator[None]:
    """Collect the lines of one Run now under log_id; mark the log done at the end, failed on an exception. `own`: only the lines
    of this thread, which works beside the runs."""
    global _active
    if not log_id or not _SAFE_ID.match(log_id):
        yield
        return
    with _lock:
        _logs[log_id] = {"lines": [], "done": False, "failed": False, "started": time.time()}
        while len(_logs) > MAX_LOGS:
            _logs.pop(next((k for k, v in _logs.items() if v["done"]), next(iter(_logs))))
        if own:
            _own.id = log_id
        else:
            _active = log_id
    try:
        yield
    except Exception as exc:
        _app_log.error("Run %s failed", log_id, exc_info=True)
        with _lock:
            _logs[log_id]["lines"].append({"time": _now(), "level": "error",
                                           "text": f"Run failed: {type(exc).__name__}: {exc}"})
        with _lock:
            _logs[log_id]["failed"] = True
        raise
    finally:
        with _lock:
            _logs[log_id]["done"] = True
            if own:
                _own.id = None
            elif _active == log_id:
                _active = None


def live(log_id: str, after: int = 0) -> dict[str, Any]:
    """Lines after the first `after` ones, and whether the run has finished."""
    with _lock:
        entry = _logs.get(log_id)
        if entry is None:
            return {"lines": [], "next": after, "done": False, "known": False}
        lines = entry["lines"][after:]
        return {"lines": lines, "next": after + len(lines), "done": entry["done"], "failed": entry["failed"],
                "known": True}


def log_dir(warehouse: Path) -> Path:
    return warehouse / "_prism" / "logs"


def save(warehouse: Path, batch_id: str, lines: list[dict[str, str]]) -> None:
    if not lines or not _SAFE_ID.match(batch_id):
        return
    path = log_dir(warehouse) / f"{batch_id}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def saved(warehouse: Path, batch_id: str) -> list[dict[str, str]] | None:
    if not _SAFE_ID.match(batch_id):
        return None
    path = log_dir(warehouse) / f"{batch_id}.log"
    if not path.exists():
        return None
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
