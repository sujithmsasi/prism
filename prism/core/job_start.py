"""How a Lambda job starts (D113): an orchestrator invokes it (the default), or a new landing file does.

Control-M (through `lumen-launch`, D95) invokes the Lambda on its schedule by default; the Lambda loads the files
waiting in landing, or exits when there are none, and Control-M sees the outcome and raises its incident on failure
as it does for every other job. An object can instead start when a file lands: PRISM then adds an EventBridge rule
on the landing bucket, a catch-up schedule, and failure alerts to the domain's SNS topic, because no Control-M job
is watching (D113).

It is a runtime setting of the job, like its LUMEN pin (D96), so it lives here and in the job config, never in the
spec, which stays engine-free (D90). Kept per domain in warehouse/_prism/job_start/<domain>.json:

    {"objects": {"<object>": {"start": "file_arrival", "datalake_every": 30, "by": "...", "at": "..."}}}

`datalake_every` (D213) gives the datalake step of the job its own clock, in minutes. Rows then wait in staging, and a live
mart can already read them. Without it, the datalake step runs right after staging.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from prism.core import catalog, lifecycle, waiting
from prism.core.config import Settings
from prism.core.spec import ObjectSpec

ORCHESTRATOR = "orchestrator"
FILE_ARRIVAL = "file_arrival"
MODES = (ORCHESTRATOR, FILE_ARRIVAL)
LABELS = {ORCHESTRATOR: "Orchestrator (Control-M) invokes it", FILE_ARRIVAL: "A new landing file starts it"}
APPLIES_TO = ("cdc", "file_csv")  # sources whose Lambda job reads files from landing (D97)
EVERY_LEAST, EVERY_MOST = 5, 1440  # minutes between two runs of the datalake step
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


def datalake_every(settings: Settings, spec: ObjectSpec) -> int | None:
    """Minutes between two runs of the datalake step in AWS. None: it runs right after staging."""
    every = (_read(settings, spec.domain)["objects"].get(spec.object) or {}).get("datalake_every")
    return every if every and _why_no_clock(spec) is None else None


def _why_no_clock(spec: ObjectSpec) -> str | None:
    if spec.source.connector not in APPLIES_TO:
        return "In AWS, only jobs that read files from landing have a datalake step of their own."
    return waiting.why_not(spec)


def describe(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    spec = catalog.load_object(settings, domain, obj)  # NotFound for an unknown object
    entry = _read(settings, domain)["objects"].get(obj) or {}
    why = _why_no_clock(spec)
    return {
        "start": mode(settings, domain, obj),
        "default": ORCHESTRATOR,
        "applies": spec.source.connector in APPLIES_TO,
        "datalake_every": datalake_every(settings, spec),
        "datalake_waits": why,  # why its rows cannot wait in staging; None when they can
        "live_marts": _live_marts(settings, spec) if why is None else [],
        "set_by": entry.get("by"),
        "set_at": entry.get("at"),
        "options": [{"value": m, "label": LABELS[m]} for m in MODES],
    }


def _live_marts(settings: Settings, spec: ObjectSpec) -> list[str]:
    """The published live marts that read this object. Their job configs follow its clock, so they are published again."""
    from prism.core import live_model

    return live_model.readers(settings, spec.domain, obj=spec.object)


def set_mode(settings: Settings, domain: str, obj: str, start: str | None) -> dict[str, Any]:
    return save(settings, domain, obj, {"start": start})


def save(settings: Settings, domain: str, obj: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Set how the object's Lambda job starts (`start`: empty or "orchestrator" is the default) and the clock of its datalake
    step (`datalake_every`: None is right after staging). What `changes` does not have stays. The change reaches the domain
    repository with the object's next publish."""
    spec = catalog.load_object(settings, domain, obj)
    given: dict[str, Any] = {}
    if "start" in changes:
        start = (changes["start"] or "").strip() or ORCHESTRATOR
        if start not in MODES:
            raise StartError(f"start is one of {', '.join(MODES)}")
        if start == FILE_ARRIVAL and spec.source.connector not in APPLIES_TO:
            raise StartError(f"only file and CDC objects can start when a file lands, not {spec.source.connector}")
        given["start"] = None if start == ORCHESTRATOR else start
    if "datalake_every" in changes:
        every = changes["datalake_every"]
        if every is not None:
            if type(every) is not int or not EVERY_LEAST <= every <= EVERY_MOST:
                raise StartError(f"The datalake step can run every {EVERY_LEAST} to {EVERY_MOST} minutes. Give a whole number.")
            if why := _why_no_clock(spec):
                raise StartError(f"The datalake step of {obj} runs right after staging. {why}")
        given["datalake_every"] = every
    with _lock:
        data = _read(settings, domain)
        entry = {**(data["objects"].pop(obj, None) or {}), **given}
        kept = {k: entry[k] for k in ("start", "datalake_every") if entry.get(k)}
        if kept:
            data["objects"][obj] = {**kept, "by": lifecycle.approver_name(),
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
