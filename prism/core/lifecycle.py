"""Spec lifecycle: draft, approve, publish, discard (D11), with a local store (D27).

Drafts and published spec versions are files under the warehouse's `_prism/` folder:

    _prism/drafts/<draft_id>.json
    _prism/published/<domain>/<object>/v<N>.yaml

The repo's `specs/` folder is the baseline (version 1 as committed). A version published from the UI
takes precedence over it. Resetting local data removes UI drafts and published versions, which brings
the demo back to the committed baseline.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from prism.core import asset_locks
from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec, load_object_spec

DRAFT = "draft"
APPROVED = "approved"
PUBLISHED = "published"
DISCARDED = "discarded"
OPEN_STATES = (DRAFT, APPROVED)

_lock = threading.RLock()


class LifecycleError(ValueError):
    """A lifecycle step that is not allowed in the draft's current state."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def approver_name() -> str:
    """The signed-in user's display name (D47), else an env var, else "local user"."""
    from prism.core.auth import actor_name

    return actor_name() or os.environ.get("PRISM_APPROVER", "").strip() or "local user"


def change_record(raw: Any) -> dict[str, Any] | None:
    """A version's change in one shape: {kind, breaking, compatible}, both lists of text (D131).

    Older workspaces wrote other shapes into v<N>.json: a plain note ("source system renamed"), or a dict
    without the lists. Readers get the same shape either way, so a page never has to guess."""
    if raw is None:
        return None
    if isinstance(raw, str):
        note = raw.strip()
        return {"kind": "compatible" if note else "none", "breaking": [], "compatible": [note] if note else []}
    if not isinstance(raw, dict):
        return {"kind": "compatible", "breaking": [], "compatible": [str(raw)]}

    def _lines(value: Any) -> list[str]:
        if value is None or value is False:
            return []
        if isinstance(value, (list, tuple)):
            return [str(v) for v in value if v is not None]
        return [str(value)]

    breaking, compatible = _lines(raw.get("breaking")), _lines(raw.get("compatible"))
    kind = raw.get("kind")
    if kind not in ("none", "compatible", "breaking", "new"):
        kind = "breaking" if breaking else "compatible" if compatible else "none"
    return {**raw, "kind": kind, "breaking": breaking, "compatible": compatible}


# Published store ---------------------------------------------------------------------------------

def _published_dir(settings: Settings, domain: str, obj: str) -> Path:
    return settings.warehouse / "_prism" / "published" / domain / obj


def published_versions(settings: Settings, domain: str, obj: str) -> list[dict[str, Any]]:
    """Versions published from the UI, oldest first."""
    folder = _published_dir(settings, domain, obj)
    out = []
    for path in folder.glob("v*.yaml"):
        m = re.fullmatch(r"v(\d+)\.yaml", path.name)
        if m:
            meta_path = path.with_suffix(".json")
            meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
            if "change" in meta:
                meta["change"] = change_record(meta["change"])
            out.append({"version": int(m.group(1)), "path": path, **meta})
    return sorted(out, key=lambda v: v["version"])


def latest_published_path(settings: Settings, domain: str, obj: str) -> Path | None:
    """The newest v<N>.yaml, found from the file names alone (pages call this for every object)."""
    folder = _published_dir(settings, domain, obj)
    best: tuple[int, Path] | None = None
    try:
        entries = list(os.scandir(folder))
    except (FileNotFoundError, NotADirectoryError):
        return None
    for entry in entries:
        m = re.fullmatch(r"v(\d+)\.yaml", entry.name)
        if m and (best is None or int(m.group(1)) > best[0]):
            best = (int(m.group(1)), Path(entry.path))
    return best[1] if best else None


def published_objects(settings: Settings, domain: str) -> dict[str, Path]:
    """Objects that exist only in the published store (onboarded from the UI), by name."""
    root = settings.warehouse / "_prism" / "published" / domain
    out = {}
    if root.exists():
        for folder in sorted(p for p in root.iterdir() if p.is_dir()):
            path = latest_published_path(settings, domain, folder.name)
            if path:
                out[folder.name] = path
    return out


# Drafts ------------------------------------------------------------------------------------------

# Parsed drafts by file version (D125): pages list every draft, often twice per request, and draft files change only
# when a draft is saved. A file is read again when its modification time or size changes.
_DRAFTS: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
_drafts_cache_lock = threading.Lock()


def _drafts_dir(settings: Settings) -> Path:
    path = settings.warehouse / "_prism" / "drafts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write(settings: Settings, draft: dict[str, Any]) -> dict[str, Any]:
    draft["updated"] = _now()
    path = _drafts_dir(settings) / f"{draft['id']}.json"
    path.write_text(json.dumps(draft, indent=2, default=str), encoding="utf-8")
    with _drafts_cache_lock:  # two saves inside one clock tick can leave the same time and size
        _DRAFTS.pop(str(path), None)
    return draft


def get_draft(settings: Settings, draft_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{12}", draft_id or ""):
        raise LookupError(f"draft {draft_id!r} not found")
    path = _drafts_dir(settings) / f"{draft_id}.json"
    if not path.exists():
        raise LookupError(f"draft {draft_id!r} not found")
    return json.loads(path.read_text(encoding="utf-8"))


def _read_drafts(settings: Settings) -> list[dict[str, Any]]:
    """Every draft as cached: callers copy what they hand on."""
    folder = _drafts_dir(settings)
    out = []
    seen = set()
    for entry in os.scandir(folder):
        if not entry.name.endswith(".json") or not entry.is_file():
            continue
        try:
            st = entry.stat()  # free on Windows: the directory listing carries it
        except FileNotFoundError:
            continue  # deleted meanwhile
        version = (st.st_mtime_ns, st.st_size)
        seen.add(entry.path)
        with _drafts_cache_lock:
            hit = _DRAFTS.get(entry.path)
        if hit is None or hit[0] != version:
            try:
                hit = (version, json.loads(Path(entry.path).read_text(encoding="utf-8")))
            except FileNotFoundError:
                continue
            with _drafts_cache_lock:
                _DRAFTS[entry.path] = hit
        out.append(hit[1])
    with _drafts_cache_lock:
        for gone in [k for k in _DRAFTS if k not in seen and os.path.dirname(k) == str(folder)]:
            _DRAFTS.pop(gone, None)
    return out


def list_drafts(settings: Settings, domain: str | None = None, obj: str | None = None,
                open_only: bool = False) -> list[dict[str, Any]]:
    drafts = _read_drafts(settings)
    drafts = [d for d in drafts if (domain is None or d["domain"] == domain) and (obj is None or d["object"] == obj)]
    if open_only:
        drafts = [d for d in drafts if d["status"] in OPEN_STATES]
    drafts = copy.deepcopy(drafts)  # callers may change what they get; the cache keeps the file's content
    return sorted(drafts, key=lambda d: d["created"], reverse=True)


def open_draft(settings: Settings, domain: str, obj: str) -> dict[str, Any] | None:
    drafts = list_drafts(settings, domain, obj, open_only=True)
    return drafts[0] if drafts else None


def _validate(settings: Settings, spec_data: dict[str, Any], published: ObjectSpec | None) -> dict[str, Any]:
    from prism.core.catalog import (
        preview_spec,  # catalog imports this module; avoid a cycle at load time
    )

    return preview_spec(spec_data, published, settings)


def create_draft(settings: Settings, domain: str, obj: str, spec_data: dict[str, Any],
                 published: ObjectSpec | None, *, source: str = "edit",
                 source_event: str | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Start a draft, or return the object's open draft: one open draft per object (D11)."""
    asset_locks.guard(settings, "object", domain, obj, published=published is not None, action="save")  # D171
    with _lock:
        existing = open_draft(settings, domain, obj)
        if existing:
            return existing
        check = _validate(settings, spec_data, published)
        draft = {
            "id": uuid.uuid4().hex[:12],
            "kind": "object",
            "domain": domain,
            "object": obj,
            "base_version": published.spec_version if published else None,
            "spec": spec_data,
            "status": DRAFT,
            "source": source,
            "source_event": source_event,
            "valid": check["valid"],
            "errors": check["errors"],
            "change": check["change"],
            "author": approver_name(),
            "created": _now(),
            "approved_by": None,
            "approved_at": None,
            "published_version": None,
            "published_at": None,
            **(extra or {}),
        }
        return _write(settings, draft)


def save_draft(settings: Settings, draft_id: str, spec_data: dict[str, Any],
               published: ObjectSpec | None) -> dict[str, Any]:
    """Save edits. Saving an approved draft sends it back to draft: approval covers what was approved."""
    with _lock:
        draft = get_draft(settings, draft_id)
        _guard(settings, draft, published is not None, "save")
        if draft["status"] not in OPEN_STATES:
            raise LifecycleError(f"draft is {draft['status']}; start a new draft to edit again")
        check = _validate(settings, spec_data, published)
        draft.update(spec=spec_data, valid=check["valid"], errors=check["errors"], change=check["change"],
                     status=DRAFT, approved_by=None, approved_at=None)
        return _write(settings, draft)


def approve_draft(settings: Settings, draft_id: str, published: ObjectSpec | None, *,
                  confirm_breaking: bool = False, before: Any = None) -> dict[str, Any]:
    """`before(draft)` runs under the lock once the draft is known to be open; it may refuse (raise) or return
    fields to keep on the approved draft."""
    with _lock:
        draft = get_draft(settings, draft_id)
        _guard(settings, draft, published is not None, "approve")
        if draft["status"] != DRAFT:
            raise LifecycleError(f"only a draft can be approved; this one is {draft['status']}")
        extra = before(draft) if before else None
        check = _validate(settings, draft["spec"], published)
        if not check["valid"]:
            raise LifecycleError("fix the validation errors before approving")
        change = check["change"] or {"kind": "new"}
        if change["kind"] == "none":
            raise LifecycleError("nothing changed compared with the published spec")
        if change["kind"] == "breaking" and not confirm_breaking:
            raise LifecycleError("this is a breaking change: confirm it to approve")
        draft.update(status=APPROVED, approved_by=approver_name(), approved_at=_now(), change=check["change"],
                     **(extra or {}))
        return _write(settings, draft)


def publish_draft(settings: Settings, draft_id: str, published: ObjectSpec | None) -> dict[str, Any]:
    """Write the approved spec as the next version and make it the live spec."""
    with _lock:
        draft = get_draft(settings, draft_id)
        _guard(settings, draft, published is not None, "publish")
        if draft["status"] != APPROVED:
            raise LifecycleError("approve the draft before publishing")
        if published is not None and draft["base_version"] != published.spec_version:
            raise LifecycleError(
                f"version {published.spec_version} was published after this draft started; start a new draft"
            )
        version = (published.spec_version + 1) if published else 1
        try:
            spec = ObjectSpec.model_validate({**draft["spec"], "spec_version": version})
        except ValidationError as exc:  # validated at approval; guard anyway
            raise LifecycleError(str(exc)) from exc
        folder = _published_dir(settings, spec.domain, spec.object)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"v{version}.yaml").write_text(dump_object_spec(spec), encoding="utf-8", newline="\n")
        meta = {"approved_by": draft["approved_by"], "published_at": _now(), "draft_id": draft["id"],
                "change": draft["change"]}
        (folder / f"v{version}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        if draft.get("source_event"):
            Ledger(settings.warehouse).update_schema_event(
                draft["source_event"], decision="accepted", resolved_in_version=version)
        draft.update(status=PUBLISHED, published_version=version, published_at=meta["published_at"],
                     spec=spec.model_dump(mode="json"))
        out = _write(settings, draft)
    asset_locks.done(settings, "object", spec.domain, spec.object, "published")
    return out


def discard_draft(settings: Settings, draft_id: str, *, release: bool = True) -> dict[str, Any]:
    """Discard an open draft. release=False when a new draft replaces it at once, so the lock stays (D171)."""
    with _lock:
        draft = get_draft(settings, draft_id)
        _guard(settings, draft, draft.get("base_version") is not None, "discard")
        if draft["status"] not in OPEN_STATES:
            raise LifecycleError(f"draft is already {draft['status']}")
        draft["status"] = DISCARDED
        out = _write(settings, draft)
    if release:
        asset_locks.done(settings, "object", draft["domain"], draft["object"], "draft discarded")
    return out


def _guard(settings: Settings, draft: dict[str, Any], published: bool, action: str) -> None:
    """Only the person who holds the object's lock changes its draft (D171)."""
    asset_locks.guard(settings, "object", draft["domain"], draft["object"], published=published, action=action)


def delete_store(settings: Settings, domain: str, obj: str) -> int:
    """Remove an object's published versions and discard its open drafts (D72). Returns the drafts discarded."""
    import shutil

    with _lock:
        folder = _published_dir(settings, domain, obj)
        if folder.exists():
            shutil.rmtree(folder)
        n = 0
        for draft in list_drafts(settings, domain, obj, open_only=True):
            draft["status"] = DISCARDED
            _write(settings, draft)
            n += 1
        return n


def publish_local(settings: Settings, spec_data: dict[str, Any], current: ObjectSpec, note: dict[str, Any]) -> int:
    """Write spec_data as the next published version of an object without a draft: a change the workspace makes
    itself, such as renaming a seeded source system (D76). Returns the version written."""
    with _lock:
        version = current.spec_version + 1
        spec = ObjectSpec.model_validate({**spec_data, "spec_version": version})
        folder = _published_dir(settings, spec.domain, spec.object)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"v{version}.yaml").write_text(dump_object_spec(spec), encoding="utf-8", newline="\n")
        meta = {"approved_by": approver_name(), "published_at": _now(), "draft_id": None, **note}
        (folder / f"v{version}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return version


# Rename (D45) ------------------------------------------------------------------------------------

def rename_store(settings: Settings, domain: str, old: str, new: str) -> None:
    """Move an object's published versions and drafts to a new name, rewriting `object` in each."""
    with _lock:
        src, dst = _published_dir(settings, domain, old), _published_dir(settings, domain, new)
        if dst.exists():
            raise LifecycleError(f"{domain}.{new} already has published versions")
        versions = published_versions(settings, domain, old)
        if versions:
            dst.mkdir(parents=True)
            for v in versions:
                spec = load_object_spec(v["path"]).model_copy(update={"object": new})
                (dst / v["path"].name).write_text(dump_object_spec(spec), encoding="utf-8", newline="\n")
                meta_path = v["path"].with_suffix(".json")
                meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
                if v is versions[-1]:
                    meta.setdefault("renamed", []).append({"from": old, "to": new, "by": approver_name(),
                                                           "at": _now()})
                (dst / meta_path.name).write_text(json.dumps(meta, indent=2), encoding="utf-8")
            for path in src.iterdir():
                path.unlink()
            src.rmdir()
        for draft in list_drafts(settings, domain, old):
            draft["object"] = new
            draft["spec"] = {**draft["spec"], "object": new}
            _write(settings, draft)


def load_published(path: Path) -> ObjectSpec:
    return load_object_spec(path)
