"""How a Lambda job starts (D113): an orchestrator invokes it (the default), or a new landing file does.

Control-M (through `lumen-launch`, D95) invokes the Lambda on its schedule by default; the Lambda loads the files
waiting in landing, or exits when there are none, and Control-M sees the outcome and raises its incident on failure
as it does for every other job. An object can instead start when a file lands: PRISM then adds an EventBridge rule
on the landing bucket, a catch-up schedule, and failure alerts to the domain's SNS topic, because no Control-M job
is watching (D113).

It is a runtime setting of the job, like its LUMEN pin (D96), so it lives here and in the job config, never in the
spec, which stays engine-free (D90). Kept per domain in warehouse/_prism/job_start/<domain>.json:

    {"objects": {"<object>": {"start": "file_arrival", "by": "...", "at": "..."}}}
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from prism.core import catalog, lifecycle
from prism.core.config import Settings

ORCHESTRATOR = "orchestrator"
FILE_ARRIVAL = "file_arrival"
MODES = (ORCHESTRATOR, FILE_ARRIVAL)
LABELS = {ORCHESTRATOR: "Orchestrator (Control-M) invokes it", FILE_ARRIVAL: "A new landing file starts it"}
APPLIES_TO = ("cdc", "file_csv")  # sources whose Lambda job reads files from landing (D97)
_lock = threading.Lock()


class StartError(ValueError):
    """The start mode cannot be set as asked; the message is safe to show."""


def _path(settings: Settings, domain: str) -> Path:
    return settings.warehouse / "_prism" / "job_start" / f"{domain}.json"


def _read(settings: Settings, domain: str) -> dict[str, dict[str, Any]]:
    path = _path(settings, domain)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {"objects": dict(data.get("objects") or {})}


def _write(settings: Settings, domain: str, data: dict[str, Any]) -> None:
    path = _path(settings, domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def mode(settings: Settings, domain: str, obj: str) -> str:
    """How this object's Lambda job starts: "orchestrator" unless the object chose "file_arrival"."""
    entry = _read(settings, domain)["objects"].get(obj) or {}
    return entry.get("start") if entry.get("start") in MODES else ORCHESTRATOR


def describe(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    spec = catalog.load_object(settings, domain, obj)  # NotFound for an unknown object
    entry = _read(settings, domain)["objects"].get(obj) or {}
    current = mode(settings, domain, obj)
    return {
        "start": current,
        "default": ORCHESTRATOR,
        "applies": spec.source.connector in APPLIES_TO,
        "set_by": entry.get("by"),
        "set_at": entry.get("at"),
        "options": [{"value": m, "label": LABELS[m]} for m in MODES],
    }


def set_mode(settings: Settings, domain: str, obj: str, start: str | None) -> dict[str, Any]:
    """Set how the object's Lambda job starts. Empty or "orchestrator" returns it to the default. The change
    reaches the domain repository with the object's next publish."""
    spec = catalog.load_object(settings, domain, obj)
    start = (start or "").strip() or ORCHESTRATOR
    if start not in MODES:
        raise StartError(f"start is one of {', '.join(MODES)}")
    if start == FILE_ARRIVAL and spec.source.connector not in APPLIES_TO:
        raise StartError(f"only file and CDC objects can start when a file lands, not {spec.source.connector}")
    with _lock:
        data = _read(settings, domain)
        if start == ORCHESTRATOR:
            data["objects"].pop(obj, None)
        else:
            data["objects"][obj] = {"start": start, "by": lifecycle.approver_name(),
                                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(settings, domain, data)
    return describe(settings, domain, obj)


def rename(settings: Settings, domain: str, old: str, new: str) -> None:
    with _lock:
        data = _read(settings, domain)
        if old in data["objects"]:
            data["objects"][new] = data["objects"].pop(old)
            _write(settings, domain, data)


def forget(settings: Settings, domain: str, obj: str) -> None:
    with _lock:
        data = _read(settings, domain)
        if data["objects"].pop(obj, None) is not None:
            _write(settings, domain, data)
