"""The activity log (D48): who did what, for the Activity page.

Sign-ins and domain changes are appended to warehouse/_prism/activity.jsonl. Pipeline runs and spec drafts
already have their own records (the ledger, D20, and the draft store, D27), so the feed reads those too
instead of copying them.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prism.core import lifecycle
from prism.core.config import Settings
from prism.core.ledger import Ledger

KINDS = ("sign_in", "sign_out", "domain_created", "domain_updated", "domain_deleted", "assistant_draft",
         "model_deleted", "request_created", "request_accepted", "request_live",
         "request_deleted", "request_archived", "request_assigned", "request_spec_change")
_lock = threading.Lock()


def _path(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "activity.jsonl"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def record(settings: Settings, kind: str, actor: str | None, message: str, **target: Any) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"unknown activity kind {kind!r}")
    entry = {"time": now(), "kind": kind, "actor": actor or "anonymous", "message": message, **target}
    path = _path(settings)
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(entry) + "\n")
    return entry


def _recorded(settings: Settings) -> list[dict[str, Any]]:
    path = _path(settings)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a half-written line from a crash; skip it
    return out


def _runs(settings: Settings) -> list[dict[str, Any]]:
    out = []
    for r in Ledger(settings.warehouse).runs():
        status = r.get("status") or "unknown"
        out.append({
            "time": r.get("finished") or r.get("started"), "kind": "run", "actor": "pipeline",
            "message": f"{r.get('file') or 'Run'}: {status.replace('_', ' ')}", "status": status,
            "table": r.get("table"), "batch_id": r.get("batch_id"),
        })
    return out


def _drafts(settings: Settings) -> list[dict[str, Any]]:
    out = []
    for d in lifecycle.list_drafts(settings):
        out.append({
            "time": d.get("updated") or d.get("created"), "kind": f"draft_{d['status']}",
            "actor": d.get("author") or "spec editor",
            "message": f"Spec draft for {d['object']} is {d['status']}", "domain": d["domain"], "object": d["object"],
        })
    return out


def feed(settings: Settings, limit: int = 100, kind: str | None = None) -> list[dict[str, Any]]:
    """Newest first. kind filters by prefix: "run", "draft", "sign", "domain"."""
    items = _recorded(settings) + _runs(settings) + _drafts(settings)
    if kind:
        items = [i for i in items if str(i.get("kind", "")).startswith(kind)]
    items.sort(key=lambda i: i.get("time") or "", reverse=True)
    return items[:limit]
