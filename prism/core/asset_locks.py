"""Asset locks (D171): only the person who holds an asset's lock changes it.

An asset is an ingestion object, a model, a run group, a workflow or a code list. When roles are on (people come from
directory groups, D169):

- A published asset is read-only for everyone. Only a request changes a model: the request locks the model to its
  named engineer when it reaches Plan (Build for a Minor fix or Emergency), and the lock goes when the request is
  live, archived or deleted. Outside the request the engineer may only edit or discard the draft; the request
  publishes it. Requests do not cover the other assets yet, so the area lead opens one for a named engineer with a
  reason, or for themselves with a second reason when no engineer is available (D188); the lock goes when that
  work is published or discarded. The person whose change was published may open it again to correct it until that
  version is sent to the domain repository (D189).
- A new asset is locked to the person who creates it, until its first publish.
- The lock holder, or the area lead, approves and publishes. The owner can hand the lock to another builder, or
  let it go. A platform admin can release any lock with a written reason. Every lock event is kept on the asset's
  history.

Every core function that saves, approves, publishes, discards, renames or deletes an asset calls `guard` first, so
the editors, the API, the assistant, imports and the request agent all meet the same rule. A lock does not stop
the published version from running or being sent: Run now, Reprocess, schedules and Publish to domain repo use
the published spec and are not checked.

Locks are checked only for changes that come through the API (`web_call`), where a person is signed in; the
command line and tests act as the local operator. With the PRISM sign-in users (no roles) nothing is locked, as
before.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prism.core import access
from prism.core.config import Settings

KINDS = {"object": "ingestion object", "model": "model", "run_group": "run group", "workflow": "workflow",
         "code_list": "code list"}
ACTIONS = ("save", "approve", "publish", "discard", "rename", "delete")
DRAFT_ONLY = ("save", "discard")  # what a request's engineer may do outside the request
HISTORY_KEEP = 50

_lock = threading.Lock()
_web: ContextVar[bool] = ContextVar("asset_locks_web", default=False)
_request: ContextVar[dict[str, Any] | None] = ContextVar("asset_locks_request", default=None)


class LockError(PermissionError):
    """A change refused by a lock; the message says who holds it and what to do."""


@contextmanager
def web_call() -> Iterator[None]:
    """Mark the current call as coming from the API, so locks are checked (the API sets this for every call)."""
    token = _web.set(True)
    try:
        yield
    finally:
        _web.reset(token)


def request_models(req: dict[str, Any]) -> set[str]:
    """The models a request works on: the one it changes, the name it plans, the one its build made."""
    return {m for m in (req.get("model"), req.get("model_name"), req.get("built_model"),
                        (req.get("build") or {}).get("model")) if m}


@contextmanager
def for_request(req: dict[str, Any]) -> Iterator[None]:
    """A request's own step changes its model: the agent's build, a fix, a roll back, Make it live. The lock
    belongs to the request, whoever pressed the button. Only the request's own models count; with no engineer
    named, the lock has no owner, so nobody can use it outside the request."""
    engineer = ((req.get("assignees") or {}).get("engineer") or {}).get("user")
    token = _request.set({"id": req["id"], "owner": engineer, "models": request_models(req)})
    try:
        yield
    finally:
        _request.reset(token)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _path(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "locks.json"


def _read(settings: Settings) -> dict[str, Any]:
    path = _path(settings)
    if not path.exists():
        return {"locks": {}, "history": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("locks", {})
    data.setdefault("history", {})
    return data


def _write(settings: Settings, data: dict[str, Any]) -> None:
    """Write a new file and swap it in, so a reader never sees half a file."""
    path = _path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _key(kind: str, domain: str, name: str) -> str:
    if kind not in KINDS:
        raise LockError("Pick an ingestion object, a model, a run group, a workflow or a code list.")
    return f"{kind}:{domain}:{name}"


def _log(data: dict[str, Any], key: str, event: str, who: str | None, note: str = "", **extra: Any) -> None:
    rows = data["history"].setdefault(key, [])
    rows.append({"event": event, "by": who or "PRISM", "time": _now(), **({"note": note} if note else {}), **extra})
    del rows[:-HISTORY_KEEP]


def enforced(settings: Settings) -> bool:
    return access.role_mode(settings)


def lock_of(settings: Settings, kind: str, domain: str, name: str) -> dict[str, Any] | None:
    return _read(settings)["locks"].get(_key(kind, domain, name))


def locks(settings: Settings, domain: str | None = None) -> list[dict[str, Any]]:
    out = [lk for lk in _read(settings)["locks"].values() if domain is None or lk["domain"] == domain]
    return sorted(out, key=lambda lk: lk["since"], reverse=True)


def area_of(settings: Settings, kind: str, domain: str, name: str, layer: str | None = None) -> str:
    """Whose area an asset is in: a mart model is data science's, everything else data engineering's. A model
    being saved passes its layer; a model already written is read."""
    if kind != "model":
        return "data_engineering"
    if layer is None:
        from prism.core import modelling  # modelling calls this module

        try:
            layer = modelling.load_model(settings, domain, name)[0].layer
        except Exception:  # noqa: BLE001 - a model not written yet: data engineering builds most models
            layer = None
    return access.area(layer)


def is_published(settings: Settings, kind: str, domain: str, name: str) -> bool:
    """Whether the asset has a published version (in this workspace or in the repo)."""
    from prism.core import catalog, code_lists, modelling, run_groups, workflows  # they call this module

    _key(kind, domain, name)
    if kind == "object":
        return name in catalog._object_paths(settings, domain)
    module = {"model": modelling, "run_group": run_groups, "workflow": workflows, "code_list": code_lists}[kind]
    p = module._paths(settings, domain, name)
    return p["published"].exists() or p["baseline"].exists()


def _roles(settings: Settings, domain: str, who: str | None) -> list[str]:
    return (access.roles_by_name(settings, domain) or {}).get(who or "", [])


def _is_admin(settings: Settings, who: str | None) -> bool:
    return "admin" in (access.roles_by_name(settings, None) or {}).get(who or "", [])


def _held(lk: dict[str, Any]) -> str:
    since = lk["since"][:10]
    if lk.get("request"):
        if not lk.get("owner"):
            return f"{lk['request']} is changing it since {since}; no engineer is named yet"
        return f"{lk['owner']} has been changing it in {lk['request']} since {since}"
    if lk["reason"] == "new":
        return f"{lk['owner']} has been making it as a new asset since {since}"
    if lk["reason"] == "correction":
        return f"{lk['owner']} has been correcting it since {since}"
    return f"{lk['owner']} has been changing it since {since}, opened by the lead"


def _until(lk: dict[str, Any]) -> str:
    return "that request is live or dropped" if lk.get("request") else "that work is published or discarded"


def _describe(kind: str, name: str) -> str:
    return f"{KINDS[kind].capitalize()} {name}"


def _ask(kind: str, roles: Iterable[str], lk: dict[str, Any] | None = None) -> str:
    """What this person does next. The lead opens a published asset; while someone holds it, nobody else can."""
    if kind == "model":
        return "To change it, raise a request on it (Ask for a change)."
    if lk is not None:
        return f"If it cannot wait, ask {lk['owner']} to hand it over."
    lead = access.LEADS["data_engineering"]
    if lead in roles:
        return (f"As the {access.label(lead).lower()}, you can open it for an engineer, or for yourself if no "
                "engineer is available.")
    return f"To change it, ask the {access.label(lead).lower()} to open it for you."


def _sent_since(settings: Settings, kind: str, domain: str, name: str, since: str) -> bool:
    """Whether PRISM opened a pull request with this asset in the domain repository since then, by itself or with a
    run group it is in."""
    from prism.core import domain_publish  # it calls this module through catalog

    rows = []
    if kind == "run_group":
        rows = domain_publish.group_records(settings, domain, name)
    elif kind == "object":
        rows = domain_publish.records(settings, domain, name) + [
            r for r in domain_publish.all_group_records(settings, domain) if name in (r.get("members") or [])]
    return any(r.get("opened_at", "") >= since for r in rows)


def _last_change(data: dict[str, Any], key: str) -> tuple[str, str] | None:
    """Who held the asset when it was last published, and when that was. None when the last thing that happened to
    it is something else: it is locked again, or its draft was discarded."""
    rows = data["history"].get(key, [])
    if not rows or rows[-1]["event"] != "released" or rows[-1].get("note") != "published":
        return None
    owner = next((e["owner"] for e in reversed(rows) if e.get("owner")), None)
    return (owner, rows[-1]["time"]) if owner else None


def _why_not_correct(settings: Settings, kind: str, domain: str, name: str, data: dict[str, Any],
                     who: str | None) -> str | None:
    """Why this person may not open the asset again to correct their own change (D189); None when they may."""
    if kind == "model":
        return "A model changes only through a request. Raise a request on it."
    key = _key(kind, domain, name)
    if key in data["locks"]:
        return f"{_describe(kind, name)} is locked: {_held(data['locks'][key])}."
    last = _last_change(data, key)
    where = area_of(settings, kind, domain, name)
    if (last is None or last[0] != who or not is_published(settings, kind, domain, name)
            or not {access.BUILDERS[where], access.LEADS[where]} & set(_roles(settings, domain, who))):
        return f"Only the person who made the last change can correct it. {_ask(kind, _roles(settings, domain, who))}"
    if _sent_since(settings, kind, domain, name, last[1]):
        return ("The last change was already sent to the domain repository. "
                f"{_ask(kind, _roles(settings, domain, who))}")
    return None


_CORRECT = "You made the last change and it is not sent to the domain repository yet, so you can open it again to correct it."


def _take(data: dict[str, Any], key: str, kind: str, domain: str, name: str, owner: str | None, reason: str,
          request: str | None, by: str | None, note: str = "") -> dict[str, Any]:
    lk = {"kind": kind, "domain": domain, "name": name, "owner": owner, "reason": reason, "request": request,
          "since": _now(), "by": by or owner or request, **({"note": note} if note else {})}
    data["locks"][key] = lk
    _log(data, key, "locked", by or owner, note, owner=owner, reason=reason, **({"request": request} if request else {}))
    return lk


def guard(settings: Settings, kind: str, domain: str, name: str, *, published: bool, action: str = "save",
          layer: str | None = None) -> None:
    """Refuse a change to this asset unless the person making it may. A new asset with no lock is locked to the
    person creating it; a request's own step on its own model takes the lock for the request."""
    if not _web.get() or not enforced(settings):
        return
    from prism.core.auth import actor_name

    key = _key(kind, domain, name)
    req = _request.get()
    who = actor_name()
    with _lock:
        data = _read(settings)
        lk = data["locks"].get(key)
        if req is not None and kind == "model" and name in req["models"]:
            if lk is None:
                _take(data, key, kind, domain, name, req["owner"], "request", req["id"], who)
                _write(settings, data)
                return
            if lk.get("request") == req["id"]:
                return
            raise LockError(f"{_describe(kind, name)} is locked: {_held(lk)}. {req['id']} can go on once "
                            f"{_until(lk)}.")
        if not who:
            raise LockError("Sign in first. Only the person who holds an asset's lock can change it.")
        if lk is not None:
            where = area_of(settings, kind, domain, name, layer)
            roles = _roles(settings, domain, who)
            lead = access.LEADS[where] in roles
            if lk.get("owner") == who or (lead and action in ("approve", "publish")):
                if lk.get("request") and action not in DRAFT_ONLY:
                    raise LockError(f"This draft belongs to {lk['request']}. Only the request publishes it, and "
                                    f"it cannot be {_DONE[action]} outside the request.")
                return
            raise LockError(f"{_describe(kind, name)} is locked: {_held(lk)}. Only they can change it until "
                            f"{_until(lk)}. {_ask(kind, roles, lk)}")
        if published:
            if _why_not_correct(settings, kind, domain, name, data, who) is None:
                raise LockError(f"{_describe(kind, name)} is published, so it is read-only. {_CORRECT} "
                                "Press Correct it on its page.")
            roles = _roles(settings, domain, who)
            press = (" Press Open for a change on its page."
                     if kind != "model" and access.LEADS["data_engineering"] in roles else "")
            raise LockError(f"{_describe(kind, name)} is published, so it is read-only. {_ask(kind, roles)}{press}")
        where = area_of(settings, kind, domain, name, layer)
        makers = {access.BUILDERS[where], access.LEADS[where]}
        if not makers & set(_roles(settings, domain, who)):
            raise LockError(f"Only a {access.label(access.BUILDERS[where]).lower()} or the "
                            f"{access.label(access.LEADS[where]).lower()} can create a new {KINDS[kind]}.")
        _take(data, key, kind, domain, name, who, "new", None, who)
        _write(settings, data)


_DONE = {"approve": "approved", "publish": "published", "rename": "renamed", "delete": "deleted"}


def done(settings: Settings, kind: str, domain: str, name: str, event: str) -> None:
    """The work under a lock that no request holds is over (published, discarded or deleted): let it go. A request's
    lock stays until the request is live or dropped."""
    key = _key(kind, domain, name)
    with _lock:
        data = _read(settings)
        lk = data["locks"].get(key)
        if lk is None or lk.get("request"):
            return
        from prism.core.auth import actor_name

        del data["locks"][key]
        _log(data, key, "released", actor_name(), event)
        _write(settings, data)


def renamed(settings: Settings, kind: str, domain: str, old: str, new: str) -> None:
    """Keep a lock and its history with an asset that was renamed."""
    with _lock:
        data = _read(settings)
        a, b = _key(kind, domain, old), _key(kind, domain, new)
        if a not in data["locks"] and a not in data["history"]:
            return
        if a in data["locks"]:
            data["locks"][b] = {**data["locks"].pop(a), "name": new}
        if a in data["history"]:
            data["history"][b] = data["history"].pop(a)
        _write(settings, data)


# A request's lock (D171) ----------------------------------------------------------------------------------------

def take_for_request(settings: Settings, domain: str, model: str, req_id: str, engineer: str, by: str | None) -> None:
    """A request reaches Plan (Build for a light type): lock its model to the named engineer. Refused when someone
    else holds the lock. Nothing is locked when roles are off."""
    if not enforced(settings):
        return
    key = _key("model", domain, model)
    with _lock:
        data = _read(settings)
        lk = data["locks"].get(key)
        if lk is not None and lk.get("request") == req_id:
            if lk.get("owner") != engineer:
                _move(data, key, engineer, by, "the request's engineer changed")
                _write(settings, data)
            return
        if lk is not None:
            raise LockError(f"Model {model} is locked: {_held(lk)}. This request can go on once {_until(lk)}.")
        _take(data, key, "model", domain, model, engineer, "request", req_id, by)
        _write(settings, data)


def sync_request(settings: Settings, req_id: str, *, models: set[str], engineer: str | None, holds: bool,
                 why: str) -> None:
    """Keep a request's locks in step with the request after each action: they go when it no longer holds a lock
    (live, archived, deleted, or back before Plan) or on models it no longer works on, and follow its engineer.
    With no engineer named, the lock has no owner."""
    with _lock:
        data = _read(settings)
        changed = False
        for key, lk in list(data["locks"].items()):
            if lk.get("request") != req_id:
                continue
            if not holds or lk["name"] not in models:
                del data["locks"][key]
                _log(data, key, "released", None, why if holds is False and lk["name"] in models
                     else "the request no longer changes it", request=req_id)
                changed = True
            elif lk.get("owner") != engineer:
                _move(data, key, engineer, None, "the request's engineer changed")
                changed = True
        if changed:
            _write(settings, data)


def _move(data: dict[str, Any], key: str, to: str | None, by: str | None, note: str) -> None:
    lk = data["locks"][key]
    _log(data, key, "handed_over", by, note, owner=to, previous=lk.get("owner"))
    lk.update(owner=to, since=_now())


# Actions on the asset page --------------------------------------------------------------------------------------

def _builders(settings: Settings, domain: str, where: str) -> list[str]:
    roles = access.roles_by_name(settings, domain) or {}
    return sorted(n for n, rs in roles.items() if access.BUILDERS[where] in rs)


def page(settings: Settings, kind: str, domain: str, name: str, viewer: str | None) -> dict[str, Any]:
    """What the asset page shows: who holds the lock, whether the viewer may change the asset, and what they can do."""
    published = is_published(settings, kind, domain, name)
    key = _key(kind, domain, name)
    data = _read(settings)
    lk = data["locks"].get(key)
    history = list(reversed(data["history"].get(key, [])))[:20]
    if not enforced(settings):
        return {"enforced": False, "published": published, "lock": lk, "can_edit": True, "why": None,
                "history": history, "can_open": False, "open_self": None, "can_correct": False, "can_hand_over": False, "can_release": False, "builders": []}
    where = area_of(settings, kind, domain, name)
    roles = set(_roles(settings, domain, viewer))
    admin = _is_admin(settings, viewer)
    mine = lk is not None and lk.get("owner") == viewer
    can_correct = _why_not_correct(settings, kind, domain, name, data, viewer) is None
    if lk is not None:
        why = None if mine else f"{_held(lk)}. Only they can change it until {_until(lk)}. {_ask(kind, roles, lk)}"
    elif published:
        why = f"It is published, so it is read-only. {_CORRECT if can_correct else _ask(kind, roles)}"
    elif not roles & {access.BUILDERS[where], access.LEADS[where]}:
        why = (f"Only a {access.label(access.BUILDERS[where]).lower()} or the "
               f"{access.label(access.LEADS[where]).lower()} can create or change it.")
    else:
        why = None
    builders = _builders(settings, domain, where)
    can_open = kind != "model" and lk is None and published and access.LEADS[where] in roles
    return {
        "enforced": True, "published": published, "lock": lk, "can_edit": why is None, "why": why, "history": history,
        "can_open": can_open,
        "open_self": viewer if can_open and viewer not in builders else None,  # needs a second reason (D188)
        "can_correct": can_correct,
        "can_hand_over": lk is not None and not lk.get("request") and (mine or admin),
        "can_release": lk is not None and (admin or (mine and not lk.get("request"))),
        "builders": builders,
        "lead": access.label(access.LEADS[where]),
    }


def _note(text: str | None, what: str) -> str:
    text = " ".join(str(text or "").split())
    if len(text) < 5:
        raise LockError(f"Say {what} in a few words.")
    return text[:500]


def open_for_change(settings: Settings, kind: str, domain: str, name: str, engineer: str, reason: str,
                    actor: str | None, no_engineer: str = "") -> dict[str, Any]:
    """The area lead opens a published ingestion object, run group or workflow for a named builder, or for
    themselves when they say why no builder is available (D188). Models change only through a request."""
    if not enforced(settings):
        raise LockError("Locks are on only when roles come from directory groups (Settings > Access).")
    if kind == "model":
        raise LockError("A model changes only through a request. Raise a request on it.")
    if not is_published(settings, kind, domain, name):
        raise LockError(f"{_describe(kind, name)} is not published yet; whoever creates it holds it.")
    where = area_of(settings, kind, domain, name)
    if access.LEADS[where] not in _roles(settings, domain, actor):
        raise LockError(f"Only the {access.label(access.LEADS[where]).lower()} can open it for a change.")
    alone = engineer == actor and engineer not in _builders(settings, domain, where)
    if not alone and engineer not in _builders(settings, domain, where):
        raise LockError(f"{engineer or 'That person'} is not a {access.label(access.BUILDERS[where]).lower()} here.")
    note = _note(reason, "why it must change")
    if alone:
        builder = access.BUILDERS[where].replace("_", " ")
        note = f"{note} No {builder} available: {_note(no_engineer, f'why no {builder} is available')}"
    key = _key(kind, domain, name)
    with _lock:
        data = _read(settings)
        if key in data["locks"]:
            raise LockError(f"{_describe(kind, name)} is already locked: {_held(data['locks'][key])}.")
        _take(data, key, kind, domain, name, engineer, "opened", None, actor, note)
        _write(settings, data)
    return page(settings, kind, domain, name, actor)


def correct(settings: Settings, kind: str, domain: str, name: str, reason: str, actor: str | None) -> dict[str, Any]:
    """The person whose change was published last opens the asset again to correct it, with a reason, until that
    version is sent to the domain repository (D189)."""
    if not enforced(settings):
        raise LockError("Locks are on only when roles come from directory groups (Settings > Access).")
    key = _key(kind, domain, name)
    with _lock:
        data = _read(settings)
        why = _why_not_correct(settings, kind, domain, name, data, actor)
        if why:
            raise LockError(why)
        _take(data, key, kind, domain, name, actor, "correction", None, actor, _note(reason, "what must be corrected"))
        _write(settings, data)
    return page(settings, kind, domain, name, actor)


def hand_over(settings: Settings, kind: str, domain: str, name: str, to: str, actor: str | None) -> dict[str, Any]:
    key = _key(kind, domain, name)
    where = area_of(settings, kind, domain, name)
    with _lock:
        data = _read(settings)
        lk = data["locks"].get(key)
        if lk is None:
            raise LockError(f"{_describe(kind, name)} is not locked.")
        if lk.get("request"):
            raise LockError(f"{lk['request']} holds this lock. Change the engineer on {lk['request']} instead.")
        if lk["owner"] != actor and not _is_admin(settings, actor):
            raise LockError(f"Only {lk['owner']} or a platform admin can hand it over.")
        if to == lk["owner"] or to not in _builders(settings, domain, where):
            raise LockError(f"Pick another {access.label(access.BUILDERS[where]).lower()}.")
        _move(data, key, to, actor, "handed over")
        _write(settings, data)
    return page(settings, kind, domain, name, actor)


def release(settings: Settings, kind: str, domain: str, name: str, reason: str, actor: str | None) -> dict[str, Any]:
    """Let a lock go: the owner of a lock no request holds, or a platform admin with a written reason (the owner is
    away). An admin who releases a request's lock leaves the request without one until its next step."""
    key = _key(kind, domain, name)
    with _lock:
        data = _read(settings)
        lk = data["locks"].get(key)
        if lk is None:
            raise LockError(f"{_describe(kind, name)} is not locked.")
        own = lk.get("owner") == actor and not lk.get("request")
        if not own and not _is_admin(settings, actor):
            raise LockError("Only the person who holds it, or a platform admin, can release it.")
        note = " ".join(str(reason or "").split())[:500] if own else _note(reason, "why the lock goes")
        del data["locks"][key]
        _log(data, key, "released", actor, note, previous=lk.get("owner"))
        _write(settings, data)
    return page(settings, kind, domain, name, actor)
