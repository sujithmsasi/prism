"""Requests: building or changing a model from a requirement, stage by stage (D134).

A request follows the delivery loop: the originator describes the need in their own words, the request agent
brainstorms and drafts intent.md, the originator corrects it and submits it, a product owner accepts it, the
agent drafts spec.md with acceptance lines, and a reviewer clears the flags and accepts it. Later stages (plan,
build, verify, review and evidence, live) are named here so the page can show the whole path; this slice
builds capture, intent review and spec.

Every file version is kept with who wrote it (the agent or a person) and when. Accepting records the acceptor,
and an originator accepting their own intent is recorded as a self-accept. Stored under
warehouse/_prism/requests/<domain>/<id>/ (request.json plus intent.vN.md and spec.vN.md); the files go to the
domain repo's design/changes/ folder when the request is published, in a later slice.
"""

from __future__ import annotations

import functools
import inspect
import json
import re
import shutil
import threading
from datetime import UTC, date, datetime, time as clock, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from prism.core import (access, activity, ai_log, ai_review, asked_changes, asset_locks, catalog, domain_publish,
                        llm as llm_mod, modelling, people, request_agent, request_delivery, request_fixes, work_items)
from prism.core.config import Settings

STAGES = ("capture", "intent_review", "spec", "plan", "build", "verify", "review", "live")
STAGE_TITLES = {"capture": "Capture", "intent_review": "Intent review", "spec": "Spec", "plan": "Plan",
                "build": "Build", "verify": "Verify", "review": "Review and evidence", "live": "Live"}
BUILT = STAGES
FILES = ("intent", "spec", "plan", "build", "test-record", "review")
# People correct the files that say what to build; build, test-record and review are evidence the agent writes
# from the model and its runs, so they change only by changing the model or confirming a check.
EDITABLE = {"intent": ("capture", "intent_review"), "spec": ("spec",), "plan": ("plan",)}
STAGE_FILE = {"intent_review": "intent", "spec": "spec", "plan": "plan", "build": "build", "verify": "test-record",
              "review": "review"}
ID = re.compile(r"^REQ-\d{1,6}$")
MAX_SOURCE_CHARS = 200_000
MAX_MESSAGE_CHARS = 20_000
UPLOAD_SUFFIXES = (".md", ".txt", ".markdown")
_lock = threading.RLock()
# Stages whose file the agent redrafts (quick, text only); queued flag changes go to the agent in one redraft.
REDRAFT_STAGES = ("spec", "plan")


class RequestError(ValueError):
    """A step that cannot be taken in the request's current state; the message is safe to show."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _root(settings: Settings, domain: str) -> Path:
    return settings.warehouse / "_prism" / "requests" / domain


def _dir(settings: Settings, domain: str, req_id: str) -> Path:
    if not ID.match(req_id):
        raise catalog.NotFound(f"request {req_id!r} not found")
    return _root(settings, domain) / req_id


def _load(settings: Settings, domain: str, req_id: str) -> dict[str, Any]:
    path = _dir(settings, domain, req_id) / "request.json"
    if not path.exists():
        raise catalog.NotFound(f"request {req_id} not found")
    req = json.loads(path.read_text(encoding="utf-8"))
    # Each known person's roles in this domain when steps are locked to roles (D169); not saved with the request.
    req["people"] = access.roles_by_name(settings, domain)
    return req


def _json_default(value: Any) -> Any:
    """Last guard for values a build or check result may carry: dates and times as ISO text, decimals as text."""
    if isinstance(value, (datetime, date, clock)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    raise TypeError(f"a value of type {type(value).__name__} cannot be saved in a request")


def _save(settings: Settings, req: dict[str, Any]) -> None:
    req["updated"] = _now()
    folder = _dir(settings, req["domain"], req["id"])
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "request.json.tmp"
    tmp.write_text(json.dumps({k: v for k, v in req.items() if k not in ("current", "people")}, indent=1,
                              default=_json_default),
                   encoding="utf-8", newline="\n")
    tmp.replace(folder / "request.json")


def _next_id(settings: Settings, domain: str) -> str:
    root = _root(settings, domain)
    nums = [int(p.name.split("-")[1]) for p in root.glob("REQ-*") if ID.match(p.name)] if root.exists() else []
    return f"REQ-{max(nums, default=0) + 1}"


def _event(req: dict[str, Any], actor: str, kind: str, event: str, detail: str = "") -> None:
    req["timeline"].append({"time": _now(), "actor": actor, "actor_kind": kind, "event": event, "detail": detail})


def _actor(actor: str | None) -> str:
    return actor or "anonymous"


def _llm(settings: Settings, llm: llm_mod.LLMSettings | None) -> llm_mod.LLMSettings:
    return llm or llm_mod.load_llm_settings(settings)


def _ai_key(req: dict[str, Any]) -> str:
    return f"{req['domain']}/{req['id']}"


def _ai_scope(req: dict[str, Any], stage: str | None = None):
    """Tag the AI calls made for a request with the request and the file of its stage (D145), so the AI action
    log can total a request and record whether a person accepted or sent back what the agent wrote."""
    return ai_log.scope(request=_ai_key(req), stage=stage or STAGE_FILE.get(req["stage"], "intent"))


def _ai_outcome(settings: Settings, req: dict[str, Any], stage: str, what: str, who: str) -> None:
    ai_log.outcome(ai_log.log_dir(settings), _ai_key(req), STAGE_FILE.get(stage, "intent"), what, who)


def _read_file(settings: Settings, req: dict[str, Any], name: str, version: int | None = None) -> str | None:
    versions = req["files"].get(name) or []
    if not versions:
        return None
    meta = versions[-1] if version is None else next((v for v in versions if v["version"] == version), None)
    if meta is None:
        raise catalog.NotFound(f"{name}.md version {version} not found")
    text = (_dir(settings, req["domain"], req["id"]) / f"{name}.v{meta['version']}.md").read_text(encoding="utf-8")
    return asked_changes.old_file(text) if name == "build" else text


def _write_file(settings: Settings, req: dict[str, Any], name: str, content: str, actor: str, kind: str,
                note: str = "", drafter: str | None = None) -> dict[str, Any]:
    versions = req["files"].setdefault(name, [])
    version = (versions[-1]["version"] + 1) if versions else 1
    folder = _dir(settings, req["domain"], req["id"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.v{version}.md").write_text(content, encoding="utf-8", newline="\n")
    meta = {"version": version, "author": actor, "actor_kind": kind, "time": _now(), "note": note,
            "drafter": drafter}
    versions.append(meta)
    _event(req, actor, kind, f"{name}_v{version}", note or f"wrote {name}.md version {version}")
    return meta


def _with_current(settings: Settings, req: dict[str, Any]) -> dict[str, Any]:
    req["current"] = {name: _read_file(settings, req, name) for name in FILES}
    return req


def _stage(req: dict[str, Any], stage: str, actor: str, kind: str) -> None:
    req["stage"] = stage
    req["stage_entered"][stage] = _now()
    _event(req, actor, kind, "stage", f"moved to {STAGE_TITLES[stage]}")


def _need_stage(req: dict[str, Any], *stages: str) -> None:
    if req["stage"] not in stages:
        names = " or ".join(STAGE_TITLES[s] for s in stages)
        raise RequestError(f"{req['id']} is at {STAGE_TITLES[req['stage']]}; this step needs {names}")


def _clean_text(text: str, limit: int, what: str) -> str:
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        raise RequestError(f"{what} is empty")
    if len(text) > limit:
        raise RequestError(f"{what} is {len(text):,} characters; the limit is {limit:,}")
    return text


# Agent turns --------------------------------------------------------------------------------------

def _agent_turn(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None) -> None:
    """The analyst reads everything and updates the intent, questions and assumptions."""
    _with_current(settings, req)
    latest = (req["files"].get("intent") or [None])[-1]
    person_edited = req["current"]["intent"] if latest and latest["actor_kind"] == "person" else None
    with _ai_scope(req, "intent"):
        turn = request_agent.brainstorm(settings, _llm(settings, llm), req, req["created_by"], person_edited)
    answered = [q for q in req["questions"] if q.get("answer")]
    fresh = []
    for q in turn["questions"]:
        n = len(answered) + len(fresh) + 1
        while any(x["id"] == f"Q{n}" for x in answered):
            n += 1
        fresh.append({**q, "id": f"Q{n}", "answer": None, "answered_by": None, "time": None})
    req["questions"] = answered + fresh
    req["assumptions"] = [{"id": f"S{i}", "text": a} for i, a in enumerate(turn["assumptions"], 1)]
    req["layer"] = req.get("layer_set") or turn["layer"]
    if not req.get("model") and req.get("model_from") != "person":  # a name a person wrote in the intent stays
        req["model_name"] = turn["model_name"]
    else:
        _check_target(settings, req, turn["layer"])
    # A new model never reads itself (a draft or preview of the same name can show in the catalog).
    own = None if req.get("model") else req.get("model_name")
    req["inputs"] = [i for i in turn["inputs"] if i != own]
    if turn.get("title") and req.get("title_from") == "agent":
        req["title"] = turn["title"]
    req["drafter"] = turn["drafter"]
    if turn["intent"] is not None:
        turn["intent"] = request_agent.set_meta(turn["intent"], "Model", req.get("model") or req["model_name"])
        _write_file(settings, req, "intent", turn["intent"], "agent", "agent",
                    "drafted by the request agent", turn["drafter"])
    req["messages"].append({"id": len(req["messages"]) + 1, "role": "agent", "author": "agent", "time": _now(),
                            "text": turn["reply"], "notice": turn["notice"], "drafter": turn["drafter"]})


def _check_target(settings: Settings, req: dict[str, Any], said_layer: str) -> None:
    """A change request is about the model it names, so its layer is that model's layer. When what people describe
    reads like another layer (daily totals per merchant against a payment-grain base model), keep a hint: the spec
    raises it as a flag with a one-click way to build a new model instead."""
    try:
        model_layer = modelling.load_model(settings, req["domain"], req["model"])[0].layer
    except catalog.NotFound:
        return
    req["layer"] = model_layer
    described = said_layer if said_layer != model_layer else request_agent.guess_layer(request_agent.corpus(req))
    if described != model_layer and not req.get("target_kept"):
        req["target_hint"] = {"layer": described, "model_name": request_agent._slug(req["title"])}
    else:
        req.pop("target_hint", None)


def _target_flags(req: dict[str, Any]) -> list[dict[str, Any]]:
    hint = req.get("target_hint")
    if not hint or not req.get("model"):
        return []
    return [{"kind": "target_mismatch", "severity": "high",
             "text": f"This request changes the {req['layer']} model {req['model']}. But your words read like a new "
                     f"{hint['layer']} model. Build a new {hint['layer']} model, or keep changing {req['model']} and "
                     "write why."}]


def _take_intent_edit(settings: Settings, req: dict[str, Any], before: str, after: str, who: str) -> list[str]:
    """A person's edit of intent.md is the request's truth (D160): its title becomes the request title, and a model
    name they changed becomes the name of the new model. Returns what changed, in plain words."""
    said = []
    title = request_agent.intent_title(after)
    if title and title != req["title"]:
        req["title"], req["title_from"] = title, "person"
        said.append(f"the title is now \"{title}\"")
    if not req.get("model"):
        known = {i["ref"] for i in request_agent.domain_catalog(settings, req["domain"])}
        name = request_agent.intent_model(before, after, req.get("model_name"), known)
        if name and name != req.get("model_name"):
            req["model_name"], req["model_from"] = name, "person"
            said.append(f"the model name is now {name}")
    if said:
        _event(req, who, "person", "intent_details", "; ".join(said))
    return said


def _accepted_intent_edit(settings: Settings, req: dict[str, Any]) -> list[str]:
    """Apply the corrections in the accepted intent if a person wrote it, compared with the agent's last draft
    before it. Requests saved before D160 kept the agent's title and model name after such an edit."""
    versions = req["files"].get("intent") or []
    accepted = (req.get("accepted") or {}).get("intent") or {}
    meta = next((v for v in versions if v["version"] == accepted.get("version")), versions[-1] if versions else None)
    if not meta or meta["actor_kind"] != "person":
        return []
    draft = next((v for v in reversed(versions) if v["version"] < meta["version"] and v["actor_kind"] == "agent"), None)
    before = _read_file(settings, req, "intent", draft["version"]) if draft else ""
    return _take_intent_edit(settings, req, before or "", _read_file(settings, req, "intent", meta["version"]) or "",
                             meta["author"])


def _catalog_turn(settings: Settings, req: dict[str, Any]) -> list[str]:
    """Before the spec: look at the catalog again (D160). An object onboarded after the intent was written becomes
    an input, and an open question that asked where it is gets PRISM's answer."""
    check = request_agent.catalog_check(settings, req)
    req["inputs"] = check["inputs"]
    said = []
    for found in check["found"]:
        q = next(q for q in req["questions"] if q["id"] == found["question"])
        names = " and ".join(found["names"])
        q.update(answer=f"PRISM checked the catalog again: {names} {'is' if len(found['names']) == 1 else 'are'} "
                        "there now.", answered_by="PRISM", time=_now())
        _event(req, "agent", "agent", "answer", f"{q['text']} {q['answer']}")
        said.append(f"{names} {'is' if len(found['names']) == 1 else 'are'} in the catalog now, so I closed {q['id']}")
    if check["added"]:
        said.append(f"I added {', '.join(check['added'])} to the inputs")
    if check["gone"]:
        said.append(f"{', '.join(check['gone'])} {'is' if len(check['gone']) == 1 else 'are'} not in the catalog "
                    "any more, so I left it out")
    return said


def _spec_turn(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None, note: str | None = None
               ) -> None:
    _with_current(settings, req)
    said = _accepted_intent_edit(settings, req) + _catalog_turn(settings, req)
    with _ai_scope(req):
        out = request_agent.draft_spec(settings, _llm(settings, llm), req, note)
    _write_file(settings, req, "spec", out["spec"], "agent", "agent",
                "redrafted with the reviewer's note" if note else "drafted from the accepted intent", out["drafter"])
    _set_flags(req, "spec", _target_flags(req) + request_agent.flags(settings, req) + out["concerns"])
    n = len(_stage_flags(req, "spec"))
    lead = "I drafted spec.md from the accepted intent."
    if said:
        lead += " " + "; ".join(said)[:1].upper() + "; ".join(said)[1:] + "."
    _agent_says(req, (f"{lead} {n} flag{'' if n == 1 else 's'} need a reviewer's decision before it can be "
                      "accepted.") if n else f"{lead} Nothing needs a decision.", out["drafter"], out["notice"])


def _agent_says(req: dict[str, Any], text: str, drafter: str | None = None, notice: str | None = None) -> None:
    req["messages"].append({"id": len(req["messages"]) + 1, "role": "agent", "author": "agent", "time": _now(),
                            "text": text, "drafter": drafter, "notice": notice})


def _stage_flags(req: dict[str, Any], stage: str) -> list[dict[str, Any]]:
    return [f for f in req.get("flags", []) if f.get("stage", "spec") == stage]


def _flag_key(f: dict[str, Any]) -> str:
    """What a flag is about. A finding about a named check or set of columns keeps its key when its wording
    changes, so a decision on it carries to the next review."""
    if f.get("key"):
        return f"{f['kind']}:{f['key']}"
    return f["kind"] if f["kind"] not in ("agent_concern", "review_finding") else f"{f['kind']}:{f['text']}"


def _set_flags(req: dict[str, Any], stage: str, flags: list[dict[str, Any]], carry_from: tuple[str, ...] = ()
               ) -> None:
    """Replace one stage's flags. A flag about the same point that a person already cleared stays cleared
    (marked carried); numbers continue after every flag the request has had, earlier review rounds included.
    carry_from: stages whose decisions also carry, so Review shows what the engineer decided in Build (D168)."""
    # A decision carries to the same flag on a redraft. After a rebuild, a change a person asked for does not: the
    # new build must show it was made, so the finding is open again if it comes back. A spec or plan flag raised by
    # a rule on the inputs comes back after any redraft, so there the change sent is carried as sent.
    sent = stage in REDRAFT_STAGES
    rounds = req.get("review_rounds") or []
    # A point someone asked to change, at any stage or in the last review round, opens again here: an older
    # decision on it (say, "Kept as it is" in Build) must not hide that the change is still to be shown (D168).
    asked = set() if sent else {_flag_key(f) for f in req.get("flags", []) + (rounds[-1].get("flags") or [] if rounds
                                                                              else []) if f.get("change")}
    old = {_flag_key(f): f for f in _stage_flags(req, stage)
           if f.get("resolved_by") and not f.get("closed") and (sent or (not f.get("change") and _flag_key(f) not in asked))}
    for other in carry_from:
        for f in _stage_flags(req, other):
            if f.get("resolved_by") and not f.get("change") and not f.get("closed") and _flag_key(f) not in old \
                    and _flag_key(f) not in asked:
                old[_flag_key(f)] = {**f, "decided_in": other}
    others = [f for f in req.get("flags", []) if f.get("stage", "spec") != stage]
    used = others + [f for r in req.get("review_rounds") or [] for f in r.get("flags") or []]
    start = max((int(f["id"][1:]) for f in used), default=0)
    fresh = []
    for i, f in enumerate(flags, start + 1):
        kept = old.get(_flag_key(f)) if f["kind"] != "agent_concern" else None
        resolution = kept and kept["resolution"]
        if kept and kept.get("change"):
            resolution = f"Change sent to the agent: {kept['change']}"
        fresh.append({**f, "stage": stage, "id": f"F{i}", "resolved_by": kept and kept["resolved_by"],
                      "resolution": resolution, "resolved_time": kept and kept["resolved_time"],
                      "carried": bool(kept), **({"sent": True} if kept and (kept.get("change") or kept.get("sent"))
                                                else {}),
                      **({"decided_in": kept["decided_in"]} if kept and kept.get("decided_in") else {})})
    req["flags"] = others + fresh


def _plan_turn(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None, note: str | None = None
               ) -> None:
    _with_current(settings, req)
    _accepted_intent_edit(settings, req)
    _catalog_turn(settings, req)
    with _ai_scope(req):
        out = request_delivery.draft_plan(settings, _llm(settings, llm), req, note)
    _write_file(settings, req, "plan", out["plan"], "agent", "agent",
                "redrafted with the reviewer's note" if note else "drafted from the accepted spec", out["drafter"])
    checks = request_delivery.parse_checks(out["plan"])
    people = sum(1 for c in checks if c["how"] == "person")
    _agent_says(req, f"I drafted plan.md: {len(checks)} acceptance line{'' if len(checks) == 1 else 's'} to check, "
                     f"{len(checks) - people} by machine and {people} by a person. Accepting it starts the build.",
                out["drafter"], out["notice"])


FINDING_KEYS = ("rule", "rules", "model", "suggestion", "key", "asked_before", "asked_result", "fix")


def _finding_flags(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"kind": "review_finding", "severity": f["severity"], "text": f["text"],
             **{k: f[k] for k in FINDING_KEYS if f.get(k)}} for f in found]


def _decided_points(req: dict[str, Any]) -> list[str]:
    """What people already decided on the agent's findings, so a later look does not raise it again (D168)."""
    flags = req.get("flags", []) + [f for r in req.get("review_rounds") or [] for f in r.get("flags") or []]
    return list(dict.fromkeys(f"{f['text']} (decided: {f.get('resolution') or ''})" for f in flags
                              if f.get("kind") == "review_finding" and f.get("resolved_by") and not f.get("change")
                              and not f.get("closed")))


def _agent_review(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None) -> dict[str, Any]:
    """The agent's review of the model draft (D168). The first one reads the whole model; every later one reads only
    what changed since the last one, and never raises a point people already decided."""
    with _ai_scope(req, "review"):
        review = request_delivery.review_findings(settings, _llm(settings, llm), req, req.get("review_base"),
                                                  _decided_points(req))
    if review.get("yaml"):
        req["review_base"] = review["yaml"]
    return review


def _build_review(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None) -> int:
    """Review the build in Build, so the engineer sees every point once, before Verify and Review (D168). Returns
    how many points wait for a decision."""
    review = _agent_review(settings, req, llm)
    req["build_review"] = {k: review.get(k) for k in ("drafter", "summary", "findings", "model", "notice",
                                                      "changed_only", "yaml")}
    _set_flags(req, "build", _finding_flags([f for f in review["findings"] if f["severity"] in ("high", "medium")]))
    return sum(1 for f in _stage_flags(req, "build") if not f.get("resolved_by"))


def _close_point(f: dict[str, Any], why: str) -> None:
    """PRISM closes a point the saved model does not have any more (D207). No person decided it, so it is not carried
    as a decision, and the reviewer sees the list. Undo opens it again."""
    f.pop("change", None)
    f.update(closed=True, resolved_by="PRISM", resolution=f"Fixed in the saved model. {why}".strip(),
             resolved_time=_now())


def _recheck_points(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None) -> str:
    """Build: a person changed the model on the Models page, so the open review points are looked at again (D207).
    Points from PRISM's rules are worked out again. The agent looks once at what changed, and says which of its open
    points are fixed. Points a person decided stay as they are. Returns what to say on the request."""
    built = req.get("build_review") or {}
    same = built.get("yaml") == _draft_yaml(settings, req)
    if not built or (same and not built.get("waits")):
        return ""  # nothing changed since the last look
    points = [f for f in _stage_flags(req, "build") if f.get("kind") == "review_finding"]
    waiting = [f for f in points if not f.get("resolved_by") or f.get("change")]
    ask = [f for f in waiting if not f.get("key")]
    with _ai_scope(req, "review"):
        look = request_delivery.review_findings(settings, _llm(settings, llm), req,
                                                req.get("review_base") or built.get("yaml") or "",
                                                _decided_points(req), ask)
    found = _finding_flags([f for f in look["findings"] if f["severity"] in ("high", "medium")])
    now = {_flag_key(f) for f in found}
    closed = []
    for f in points:
        if _flag_key(f) in now:
            if f.pop("closed", None):  # it was gone, and it is back
                f.update(resolved_by=None, resolution=None, resolved_time=None)
        elif f in waiting and (f.get("key") or f["id"] in look["fixed"]):
            _close_point(f, look["fixed"].get(f["id"], ""))
            closed.append(f)
    known = {_flag_key(f) for f in points}
    used = req["flags"] + [f for r in req.get("review_rounds") or [] for f in r.get("flags") or []]
    start = max((int(f["id"][1:]) for f in used), default=0)
    fresh = [f for f in found if _flag_key(f) not in known]
    req["flags"] += [{**f, "stage": "build", "id": f"F{i}", "resolved_by": None, "resolution": None,
                      "resolved_time": None, "carried": False} for i, f in enumerate(fresh, start + 1)]
    looked = same or look["drafter"] == "ai"
    if not looked:  # the next Refresh, or Review, asks the agent again
        built["waits"] = True
    else:
        gone = {f["text"] for f in closed}
        agent = [f for f in built.get("findings") or [] if f.get("by") == "agent" and f["text"] not in gone]
        req["review_base"] = look["yaml"]
        req["build_review"] = {**{k: look.get(k) for k in ("drafter", "summary", "model", "notice", "changed_only",
                                                           "yaml")}, "findings": agent + look["findings"]}
    said = []
    if closed:
        said.append(f"{len(closed)} point{' is' if len(closed) == 1 else 's are'} fixed in it, so PRISM closed "
                    f"{'it' if len(closed) == 1 else 'them'}: {', '.join(f['id'] for f in closed)}.")
    if fresh:
        said.append(f"There {'is 1 new point' if len(fresh) == 1 else f'are {len(fresh)} new points'} about your change.")
    if ask and not looked:
        said.append("The AI could not look at the open points again, so they stay open. Decide them here.")
    return " ".join(said)


def _changed_since(settings: Settings, req: dict[str, Any]) -> bool:
    """Whether the saved model is not the one this request last took in: what Verify ran on, or the build before that.
    A build that saved no model has yaml None, so a model a person writes after it counts; a build from before PRISM
    kept the yaml says nothing."""
    build = req.get("build") or {}
    taken = (req.get("verify") or {}).get("yaml") if req.get("stage") in ("verify", "review") else None
    if not taken and "yaml" not in build:
        return False
    now = _draft_yaml(settings, req)
    return now is not None and now != (taken or build["yaml"])


def _mark_edited(settings: Settings, req: dict[str, Any]) -> bool:
    """Whether a person changed the model since the request last took it in. The build remembers it until the next
    agent build, so the page can ask before that build changes a person's work (D207)."""
    if not _changed_since(settings, req):
        return False
    # What the page says about the last agent build's AI answer and kept copy is about a model that is not there now.
    old = {k: v for k, v in (req.get("build") or {}).items() if k not in ("ai_down", "sql_kept", "kept_earlier", "kept_person")}
    req["build"] = {**old, "edited": True}
    return True


def _take_in(settings: Settings, req: dict[str, Any], who: str) -> bool:
    """Before an action changes the model or runs the checks at Build, Verify or Review: a person's edit that the
    request has not seen goes into build.md first, under the engineer's name. So a later agent build still asks, and
    the edit is not mixed up with what PRISM changes (D207)."""
    if not req.get("build") or not _changed_since(settings, req):
        return False
    if req["stage"] in ENGINEER_STAGES:
        _owner_only(req, who)
    elif _assignee(req, "build"):
        who = _assignee(req, "build")
    else:
        return _mark_edited(settings, req)  # Review with no engineer named: the reviewer did not make the edit
    try:
        _refresh_build(settings, req, who)
    except RequestError:
        _mark_edited(settings, req)  # the model does not build: the checks say so
    return True


def _saved_model(settings: Settings, req: dict[str, Any]) -> dict[str, bool] | None:
    """changed: the saved model has edits this request has not taken in yet. edited: a person changed the model
    after the last agent build, or that build left the person's SQL as it was (D207)."""
    if req.get("stage") not in ("plan", "build", "verify", "review"):
        return None
    build = req.get("build")
    if not build:  # the first build: a draft that waits on the model page is a person's until this request builds
        waits = req["stage"] == "plan" and bool(req.get("model")) \
            and request_delivery._earlier_draft(settings, req["domain"], req["model"]) is not None
        return {"changed": False, "edited": True} if waits else None
    changed = _changed_since(settings, req)
    return {"changed": changed, "edited": changed or bool(build.get("edited") or build.get("own_sql"))}


def _queued(req: dict[str, Any], stage: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The changes waiting on this stage's flags: (all, those that are settings PRISM changes itself)."""
    queued = [f for f in _stage_flags(req, stage) if f.get("change")]
    return queued, [f for f in queued if f.get("fix") and f["change"] == f.get("suggestion")]


def _keep_replaced(settings: Settings, req: dict[str, Any], before: Any, model: str, persons: bool,
                   last: dict[str, Any]) -> dict[str, Any]:
    """The agent's build changed how the model is built: keep the saved model it replaced, as the Models page does
    (D197), so a person can bring it back (D207). There is one copy. A person's model stays in it until they bring it
    back or edit the model again: a second agent build does not put the first one's model over it."""
    try:
        after, _ = modelling.load_model(settings, req["domain"], model)
    except (catalog.NotFound, ValueError):
        return {}
    held = {"kept_earlier": True, "kept_person": True} if last.get("kept_person") and not persons else {}
    if before is None or before.model != model:
        return held
    if (before.build, before.key) == (after.build, after.key):
        return {"own_sql": True} if persons else held  # still the person's own: the next agent build asks first, too
    if held:
        return held
    modelling.keep_earlier(settings, req["domain"], before)
    return {"kept_earlier": True, **({"kept_person": True} if persons else {})}


def _apply_fixes(settings: Settings, req: dict[str, Any], model: str, flags: list[dict[str, Any]], who: str
                 ) -> list[tuple[bool, str]]:
    """Setting changes PRISM makes itself, with no agent (D168): a check that stops the run, the key checks.
    Returns (made, what was said) for each flag; a change PRISM could not make is said as such."""
    done = []
    for f in flags:
        try:
            done.append((True, request_delivery.apply_fix(settings, req["domain"], model, f["fix"])))
            _event(req, who, "person", "fix_applied", f"{f['id']}: {done[-1][1]}")
        except (ValueError, catalog.NotFound) as exc:
            done.append((False, f"PRISM could not make this change: {exc}"))
            _event(req, who, "person", "fix_failed", f"{f['id']}: {exc}")
    return done


def _build_turn(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None, note: str | None = None,
                fixes: list[dict[str, Any]] | None = None, who: str = "agent",
                asked: list[dict[str, Any]] | None = None) -> None:
    _with_current(settings, req)
    said = _accepted_intent_edit(settings, req) + _catalog_turn(settings, req)
    if not req.get("model") and req.get("built_model") and req["built_model"] != req.get("model_name") \
            and req["built_model"] not in modelling.model_names(settings, req["domain"]):
        # A build that saved nothing keeps no name: the next build uses the name in the accepted intent (D160).
        req.pop("built_model")
    checks = _plan_checks(settings, req)
    before = request_delivery._earlier_draft(settings, req["domain"], _model_of(req) or "")
    last = req.get("build") or {}
    persons = bool((_saved_model(settings, req) or {}).get("edited")) or (not last and before is not None)
    with _ai_scope(req):
        build = request_delivery.build_model(settings, _llm(settings, llm), req, note, checks, asked=asked)
        undone = [c for c in build.get("changes") or [] if c.get("done") == "no"]
        missed = [c["change"] for c in undone]
        if build["ok"] and note and missed and build.get("drafter") == "ai":
            # The agent checks its own work once: a change it did not make gets one more try, then it says so (D168).
            still = asked_changes.note([{"id": None, **c, "problem": None} for c in undone])
            again = request_delivery.build_model(settings, _llm(settings, llm), req,
                                                 f"{note}\n{asked_changes.STILL_MISSING}\n{still}", checks,
                                                 asked=asked)
            if again["ok"] and again.get("drafter") == "ai":
                build = {**again, "retried": missed}
            else:  # the second try did not build, or the AI gave no answer: keep the first one, with its own results
                modelling.save_model(settings, req["domain"], yaml.safe_load(build["yaml"]))
    build.update(_keep_replaced(settings, req, before, build["model"], persons, last))
    if not req.get("model"):
        req["built_model"] = build["model"]
    made = _apply_fixes(settings, req, build["model"], fixes or [], who) if build["ok"] and fixes else []
    if made:
        build["yaml"] = modelling.dump_model(modelling.load_model(settings, req["domain"], build["model"])[0])
    if build["ok"]:
        _examples_into_build(settings, req, build, checks, None, llm)
    _attach_report(settings, req, build, checks)
    req["build"] = build
    build.setdefault("yaml", _draft_yaml(settings, req))  # a build that failed: what a person saves after it shows
    _write_file(settings, req, "build", request_delivery.build_markdown(settings, req, build), "agent", "agent",
                "rebuilt with the note" if note else "built from the accepted plan", build.get("drafter"))
    if build["ok"]:
        report = build.get("report") or {}
        results = report.get("checks") or []
        counts = {k: sum(1 for r in results if r["status"] == k) for k in ("passed", "failed", "not_observed")}
        done = (f"I did not change the SQL of {build['model']}, because the AI gave no answer that PRISM could use. "
                if build.get("sql_kept") else
                f"I {'changed' if req.get('model') else 'drafted'} model {build['model']} and saved it as a draft. ")
        text = (f"{done}build.md shows what changed, who reads the model and {len(report.get('tests') or [])} tests: "
                f"{counts['passed']} pass, {counts['failed']} fail, {counts['not_observed']} wait for a person. "
                "Mark the build ready to verify it.")
        if report.get("sample_inputs"):
            text += " " + request_delivery.sample_note(report["sample_inputs"])
        if build.get("kept_earlier"):
            text += (f" {'Your saved model' if build.get('kept_person') else 'The model before this build'} is kept. "
                     "To use it again, open the model page, go to its Build step and press Bring it back.")
        if any(ok for ok, _ in made):
            text += " PRISM made these changes itself: " + " ".join(said for ok, said in made if ok)
        if not all(ok for ok, _ in made):
            text += " " + " ".join(said for ok, said in made if not ok)
        points = _build_review(settings, req, llm)
        text += (f" I also checked it against the team's rules: {points} point{'' if points == 1 else 's'} for you "
                 "to decide here, before Verify." if points else " I also checked it against the team's rules: "
                 "nothing to decide.")
    else:
        text = f"The build needs attention: {build['error']}"
    if said:
        text = "; ".join(said)[:1].upper() + "; ".join(said)[1:] + ". " + text
    _agent_says(req, text, build.get("drafter"), build.get("notice"))


def _plan_checks(settings: Settings, req: dict[str, Any]) -> list[dict[str, Any]]:
    """The Checks table of the accepted plan.md (a person's correction counts)."""
    accepted = (req.get("accepted") or {}).get("plan")
    plan = _read_file(settings, req, "plan", accepted["version"] if accepted else None) or ""
    checks = request_delivery.parse_checks(plan)
    automated = req.get("automated") or {}
    not_card = (req.get("card_check") or {}).get("not_card_columns") or []
    # A line a person turned into a check query (or gave its own check) in Verify is checked that way from then on.
    out = [{**c, "how": automated[c["id"]].get("how", "sql"), "check": automated[c["id"]]["check"],
            "automated_by": automated[c["id"]]["by"]} if c["id"] in automated else c for c in checks]
    return [{**c, "not_card_columns": not_card} if not_card and c["check"] == "no_card_numbers" else c for c in out]


def _attach_report(settings: Settings, req: dict[str, Any], build: dict[str, Any],
                   checks: list[dict[str, Any]]) -> None:
    try:
        build["report"] = request_delivery.change_report(settings, req, build["model"], checks)
    except Exception as exc:  # noqa: BLE001 - a missing draft is already the build's error
        build["report"] = {"model": build["model"], "error": f"No change report: {exc}", "tests": []}


def _examples_into_build(settings: Settings, req: dict[str, Any], build: dict[str, Any],
                         checks: list[dict[str, Any]], results: list[dict[str, Any]] | None,
                         llm: llm_mod.LLMSettings | None) -> dict[str, Any]:
    """Have the agent write worked examples for plan lines no test checks yet, and save them into the model
    draft so every run checks them. Returns the agent's answer (examples, skipped, notice)."""
    try:
        spec, _ = modelling.load_model(settings, req["domain"], build["model"])
    except catalog.NotFound:
        return {"examples": [], "skipped": [], "notice": None}
    published = request_delivery._published_spec(settings, req["domain"], build["model"])
    earlier = request_delivery.earlier_examples(spec, req["id"], published)
    lines = request_delivery.lines_needing_examples(request_delivery.scoped_examples(spec, req["id"], published),
                                                    checks, results)
    with _ai_scope(req):
        out = request_delivery.draft_examples(settings, _llm(settings, llm), spec, lines, req["id"], set(earlier))
    request_delivery.add_examples(settings, req["domain"], build["model"], out["examples"])
    spec, _ = modelling.load_model(settings, req["domain"], build["model"])
    build["yaml"] = modelling.dump_model(spec)
    build["examples"] = {"written": [e["name"] for e in out["examples"]], "skipped": out["skipped"],
                         "notice": out["notice"], "asked": [c["id"] for c in lines]}
    return out


def _verify_turn(settings: Settings, req: dict[str, Any], actor: str = "agent", kind: str = "agent") -> None:
    _with_current(settings, req)
    checks = _plan_checks(settings, req)
    result = request_delivery.verify(settings, req, checks, req.get("confirmed") or {})
    result["yaml"] = _draft_yaml(settings, req)  # what Verify ran on, so an Emergency goes live only as verified
    req["verify"] = result
    req.pop("fixes", None)  # a fix plan describes the results it was made from
    _write_file(settings, req, "test-record", request_delivery.test_record(req, result), actor, kind,
                "verified the model draft")
    counts = {k: sum(1 for r in result["results"] if r["status"] == k) for k in ("passed", "failed", "not_observed")}
    said = (f"Verify ran on {result['row_count']} output rows: {counts['passed']} pass, {counts['failed']} "
            f"fail, {counts['not_observed']} wait for a person.") if result["ok"] else result["error"]
    if result["ok"] and result.get("sample_inputs"):
        said += " " + request_delivery.sample_note(result["sample_inputs"])
    _agent_says(req, said)


def _names(text: str) -> set[str]:
    return set(request_delivery._NAME.findall(text or ""))


def _later_round(findings: list[dict[str, Any]], last_flags: list[dict[str, Any]],
                 changes: list[dict[str, Any]], in_build: set[str] | None = None) -> list[dict[str, Any]]:
    """A later review round looks at what the last round asked for. A finding about a change asked last time says
    so, with what the build did with it (Made, Not made and why). Checks the agent added in this build are one
    point, not one flag each: they only warn, and the reviewer decides them together. A check the engineer already
    decided in Build (in_build keys) stays its own flag, so that decision carries (D168)."""
    asked = [(f["id"], _names(f["change"])) for f in last_flags if f.get("change")]
    seen = {f.get("key") for f in last_flags if f.get("key")}
    out, added = [], []
    for f in findings:
        if f.get("agent_rule") and f.get("key") not in seen and f.get("key") not in (in_build or set()):
            added.append(f)
            continue
        names = _names(f"{f.get('text', '')} {f.get('suggestion') or ''}")
        hit = next((fid for fid, wanted in asked if wanted & names), None)
        if hit:
            wanted = dict(asked)[hit]
            done = next((c for c in changes if c.get("id") == hit), None) \
                or next((c for c in changes if not c.get("id") and _names(c.get("change") or "") & wanted), None)
            f = {**f, "asked_before": hit}
            if done:
                f["asked_result"] = (f"{request_delivery.CHANGE_RESULT.get(done['done'], done['done'])}: "
                                     f"{done.get('how') or ''}").strip().rstrip(":")
        out.append(f)
    if added:
        names = [f["rule"] for f in added]
        said = "; ".join(f"{f['rule']}" + (f" ({f['description']})" if f.get("description") else "") for f in added)
        n = len(added)
        out.append({"severity": "medium", "key": "rule:added:" + ",".join(sorted(names)), "rules": names,
                    "model": added[0].get("model"),
                    "text": f"In this build the agent added {n} new check{'' if n == 1 else 's'} that only "
                            f"warn{'s' if n == 1 else ''}: {said}. {'It is' if n == 1 else 'They are'} not in your "
                            "request. Keep them as warnings, or ask to make them stop the run.",
                    "suggestion": f"Make these checks stop the run: {', '.join(names)}.",
                    "fix": {"kind": "rule_stops_run", "rules": names}})
    return out


def _review_turn(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None) -> None:
    _with_current(settings, req)
    try:
        model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
        yaml_now = modelling.dump_model(modelling.load_model(settings, req["domain"], model)[0])
    except (catalog.NotFound, ValueError):
        yaml_now = None
    built = req.get("build_review") or {}
    if built and yaml_now and yaml_now == built.get("yaml"):
        # Build already reviewed this model: no new AI look (D168). The rule findings are made again, so a setting
        # PRISM changed since (a check that now stops the run) is not shown as still open.
        with _ai_scope(req, "review"):
            rules = request_delivery.review_findings(settings, _llm(settings, llm), req, yaml_now)
        review = {**built, "notice": None,
                  "findings": rules["findings"] + [f for f in built.get("findings") or [] if f.get("by") == "agent"]}
    else:
        review = _agent_review(settings, req, llm)
    closed = [f for f in _stage_flags(req, "build") if f.get("closed")]
    if closed:  # no person decided these, so the reviewer is told (D207)
        review = {**review, "findings": review["findings"] + [{
            "severity": "low", "text": "PRISM closed these points in Build, because a person fixed them in the model: "
            + " ".join(f"{f['id']}: {f['text']}" for f in closed)}]}
    req["review"] = {k: review[k] for k in ("drafter", "summary", "findings", "model")}
    rounds = req.get("review_rounds") or []
    before = {_flag_key(f) for f in (rounds[-1].get("flags") or [])} if rounds else set()
    found = [f for f in review["findings"] if f["severity"] in ("high", "medium")]
    if rounds:
        in_build = {f.get("key") for f in _stage_flags(req, "build") if f.get("resolved_by") and f.get("key")}
        found = _later_round(found, rounds[-1].get("flags") or [], (req.get("build") or {}).get("changes") or [],
                             in_build)
    _set_flags(req, "review", _finding_flags(found), carry_from=("build",))
    if rounds:  # a later round: mark what was not raised last time
        for f in _stage_flags(req, "review"):
            f["new"] = _flag_key(f) not in before
    _write_file(settings, req, "review", request_delivery.review_markdown(req, review), "agent", "agent",
                "reviewed against the standards", review["drafter"])
    n = len(_stage_flags(req, "review"))
    _agent_says(req, (f"I reviewed the model against the standards: {len(review['findings'])} finding"
                      f"{'' if len(review['findings']) == 1 else 's'}, {n} to clear before approval. A person who "
                      "did not write this request approves it."), review["drafter"], review["notice"])


# Public functions ----------------------------------------------------------------------------------

def create_request(settings: Settings, domain: str, text: str, actor: str | None = None, *,
                   model: str | None = None, story: str | None = None, layer: str | None = None,
                   llm: llm_mod.LLMSettings | None = None, kind: str | None = None) -> dict[str, Any]:
    catalog.load_domain(settings, domain)
    kind = kind or ("change" if model else "new_asset")  # the request type sets its steps (D170)
    try:
        chosen = access.request_type(settings, kind)
    except access.AccessError as exc:
        raise RequestError(str(exc)) from exc
    if not chosen["enabled"]:
        raise RequestError(f"The request type {chosen['label']} is switched off on the Access page.")
    if kind in ("change", "minor_fix", "emergency") and not model:
        raise RequestError(f"A {chosen['label']} changes a model that is already there. Pick the model, or raise a "
                           "New asset.")
    if model:
        from prism.core import modelling

        modelling.load_model(settings, domain, model)  # NotFound for an unknown model
    if layer is not None and layer not in request_agent.LAYERS:
        raise RequestError(f"layer must be one of {', '.join(request_agent.LAYERS)}")
    who = _actor(actor)
    _may_raise(settings, domain, layer, who)
    story_item = work_items.fetch_story(settings, story) if story else None
    text = (text or "").strip()
    if not text and story_item:
        text = story_item["description"]
    text = _clean_text(text, MAX_MESSAGE_CHARS, "The description")
    with _lock:
        req_id = _next_id(settings, domain)
        req: dict[str, Any] = {
            "id": req_id, "domain": domain, "title": request_agent._title(story_item["summary"] if story_item else text),
            "title_from": "story" if story_item else "agent", "stage": "capture", "created": _now(),
            "created_by": who, "model": model, "model_name": model, "layer": layer, "layer_set": layer,
            "type": kind, "inputs": [], "messages": [], "sources": [], "questions": [], "assumptions": [], "files": {},
            "accepted": {}, "flags": [], "timeline": [], "stage_entered": {"capture": _now()},
        }
        _event(req, who, "person", "created", f"for model {model}" if model else "new model")
        req["messages"].append({"id": 1, "role": "person", "author": who, "time": _now(), "text": text})
        if story_item:
            _attach_story(settings, req, story_item, who)
        _agent_turn(settings, req, llm)
        _save(settings, req)
    activity.record(settings, "request_created", who, f"Request {req_id}: {req['title']}", domain=domain,
                    request=req_id)
    return get_request(settings, domain, req_id)


def _attach_story(settings: Settings, req: dict[str, Any], story: dict[str, Any], actor: str) -> None:
    req["sources"].append({"id": len(req["sources"]) + 1, "kind": "jira", "ref": story["key"],
                           "name": f"{story['key']} {story['summary']}", "summary": story["summary"],
                           "acceptance_criteria": story.get("acceptance_criteria") or [],
                           "text": work_items.story_text(story), "added_by": actor, "time": _now(),
                           "provenance": story["source"]})
    _event(req, actor, "person", "source", f"linked Jira {story['key']}")
    for page_id in story.get("pages") or []:
        try:
            page = work_items.fetch_page(settings, page_id)
        except (work_items.WorkItemsError, work_items.WorkItemsUnavailable):
            continue
        if any(s["kind"] == "confluence" and s["ref"] == page["id"] for s in req["sources"]):
            continue
        req["sources"].append({"id": len(req["sources"]) + 1, "kind": "confluence", "ref": page["id"],
                               "name": page["title"], "text": page["body"], "added_by": "agent", "time": _now(),
                               "provenance": page["source"]})
        _event(req, "agent", "agent", "source", f"read the linked Confluence page {page['title']}")


def list_requests(settings: Settings, domain: str, model: str | None = None) -> list[dict[str, Any]]:
    root = _root(settings, domain)
    out = []
    for path in sorted(root.glob("REQ-*/request.json")) if root.exists() else []:
        req = json.loads(path.read_text(encoding="utf-8"))
        if model and model not in (req.get("model"), req.get("built_model")):
            continue
        out.append({
            "id": req["id"], "title": req["title"], "stage": req["stage"], "stage_title": STAGE_TITLES[req["stage"]],
            "type": req.get("type"), "late_review": req.get("late_review"),
            "created": req["created"], "created_by": req["created_by"], "updated": req.get("updated"),
            "model": req.get("model"), "model_name": req.get("model_name"), "layer": req.get("layer"),
            "built_model": req.get("built_model"),
            "open_questions": sum(1 for q in req["questions"] if not q.get("answer")),
            "open_flags": sum(1 for f in req["flags"] if not f.get("resolved_by")),
            "jira": next((s["ref"] for s in req["sources"] if s["kind"] == "jira"), None),
            "live": {k: req["live"].get(k) for k in ("model", "version", "by", "time")} if req.get("live") else None,
            "archived": bool(req.get("archived")),
            "waiting_for": _assignee(req),
        })
    out.sort(key=lambda r: int(r["id"].split("-")[1]), reverse=True)
    return out


def open_request_for(settings: Settings, domain: str, model: str) -> dict[str, Any] | None:
    """The request still changing or building this model (past Spec, not yet Live), if any. While it is open, the
    model publishes only through that request's approval (D136)."""
    for r in list_requests(settings, domain, model=model):
        if r["stage"] in ("plan", "build", "verify", "review"):
            return r
    return None


def publish_refusal(settings: Settings, domain: str, model: str) -> str | None:
    r = open_request_for(settings, domain, model)
    if r is None:
        return None
    return (f"{r['id']} is changing {model} (stage {r['stage_title']}). It publishes when a person who did not "
            f"write the request approves it in Review; publishing here would skip its checks. Finish or delete "
            f"{r['id']} first.")


def get_request(settings: Settings, domain: str, req_id: str) -> dict[str, Any]:
    req = _with_current(settings, _load(settings, domain, req_id))
    steps = _steps(req)
    req["stages"] = [{"id": s, "title": STAGE_TITLES[s], "built": s in BUILT, "entered": req["stage_entered"].get(s),
                      **({"skipped": True} if s not in steps else {})} for s in STAGES]
    req["type_label"] = access.REQUEST_TYPES.get(req.get("type") or "", {}).get("label")
    if "review" not in steps:  # an Emergency: Verify makes it live and a lead reviews it later (D170)
        req["review_within_days"] = access.request_type(settings, req["type"])["review_within_days"]
    req["accept_block"] = _accept_block(req, settings)
    req["can_accept"] = req["accept_block"] is None
    req["needs_engineer"] = needs_engineer(req)
    req["releasing"] = _releasing(req)
    req["durations"] = durations(req)
    req["authors"] = sorted(authors(req))
    req["overrides"] = overrides(req)
    req["ai_use"] = ai_log.totals(ai_log.calls(ai_log.log_dir(settings), request=_ai_key(req)))  # D145
    req["waiting_for"] = _assignee(req)
    req["assign"] = assign_view(settings, req)
    req["working"] = working_on(domain, req_id)
    req["saved_model"] = _saved_model(settings, req)
    queued, direct = _queued(req, req["stage"])
    req["queued_build"] = len(queued) > len(direct) or bool(req["stage"] == "verify" and req.get("queued_fixes"))
    _read_old_build(req)
    return req


def _read_old_build(req: dict[str, Any]) -> None:
    """Show a build made before D208 like a new one: one row per asked change, and the true reason when the AI gave
    no answer PRISM could use. Only what is shown changes, not the saved request."""
    build = req.get("build") or {}
    if build.get("ai_down"):
        build.setdefault("sql_kept", asked_changes.kept_sql(build.get("notice") or ""))
        build.setdefault("ai_answered", llm_mod.answered(build["ai_down"]))
    if build.get("changes") and not build.get("by_point"):
        build["changes"] = asked_changes.old_rows(build["changes"], bool(build.get("sql_kept")))
    for m in req["messages"]:
        if m.get("kind") == "review_note" and not m.get("by_point"):
            m["text"] = asked_changes.old_note(m["text"])


AUTHOR_WAITS = ("You wrote this request or built it, so another person reviews and approves it. Review is "
                "pending. Ask someone else, for example the data steward, to sign in and review it.")

# Who accepts each stage. The person who started a request says what they need and corrects the drafts; someone
# else accepts the intent and the spec (a product owner, or the data steward), so nobody signs off their own ask.
# Plan, Build and Verify are the data engineer's work: the person who accepts the spec names the engineer, who owns
# all three (D165). Review is approved by someone who wrote nothing in the request (authors()).
OTHERS_ACCEPT = ("intent_review", "spec")


def _starter(req: dict[str, Any], who: str | None) -> bool:
    """Whether this person started the request. Without sign-in everyone is "anonymous", so nobody is told apart
    and the stage stays open to them."""
    return bool(who) and who != "anonymous" and who == req.get("created_by")


def _waits(req: dict[str, Any], who: str | None) -> str | None:
    """Why this person cannot decide the flags of the current stage or accept it, or None if they can."""
    stage = req.get("stage")
    if not who:
        return None
    if _releasing(req):
        return _not_assignee(req, who)
    if stage in OTHERS_ACCEPT and _starter(req, who):
        name = STAGE_FILE[stage]
        return (f"You started this request, so someone else accepts {name}.md. Ask a product owner or the data "
                "steward to sign in and accept it. You can still read it, correct it and answer questions.")
    if stage == "review" and who in set(req.get("authors") or authors(req)):
        return AUTHOR_WAITS
    return _not_assignee(req, who)


def for_viewer(req: dict[str, Any], viewer: str | None) -> dict[str, Any]:
    """What the signed-in person may do on this request. Where someone else accepts the stage (OTHERS_ACCEPT, and
    Review for every author), the page shows the stage as waiting and locks its flags and Accept for them."""
    req["viewer_is_author"] = bool(viewer) and viewer in set(req.get("authors") or authors(req))
    why = _waits(req, viewer)
    req["viewer_waits"] = why is not None
    if why:
        req["can_accept"] = False
        req["accept_block"] = why
    req["can_reassign"] = _reassign_refusal(req, viewer, (req.get("assign") or {}).get("roles") or {}) is None
    req.pop("people", None)  # used by the checks in core; the page gets the people list from assign
    return req


def _reviewer_only(req: dict[str, Any], who: str) -> None:
    if _releasing(req):
        raise RequestError("This request is approved, so its Review flags are closed. It waits to be made live.")
    if req["stage"] in OTHERS_ACCEPT and _starter(req, who):
        raise RequestError(f"{who} started this request, so someone else decides these flags. Ask a product owner "
                           "or the data steward to sign in.")
    if req["stage"] == "review" and who in authors(req):
        raise RequestError(f"{_wrote_or_built(req, who)}, so a reviewer decides the Review flags. Ask someone else, "
                           "for example the data steward, to sign in and review it.")
    why = _not_assignee(req, who)
    if why:
        raise RequestError(why)


# A named person at each hand-off (D152). Submitting the intent, accepting the intent and sending to Review hand
# the request to someone else; the person handing it over names who takes it. While a stage has a name, only that
# person decides its flags, sends it back or accepts it, so two people never work the same stage at once. With no
# name, anyone allowed may act, as before. The people come from a pluggable source (prism.core.people).
# Accepting the spec hands Plan, Build and Verify to one engineer (D165): one name for the three stages, kept
# through rebuilds and a second review round, so the steward who accepted the spec does not drive the build.
ENGINEER_STAGES = ("plan", "build", "verify")
ASSIGNED_STAGES = ("intent_review", "spec", *ENGINEER_STAGES, "review")
NEXT_ASSIGNED = {"capture": "intent_review", "intent_review": "spec", "spec": "plan", "verify": "review"}


# After Review is approved, the request goes back to the engineer, who makes it live and can hand that to another
# engineer (D169). The request stays at Review with "approved" set; its named person sits in the "release" slot.
RELEASE = "release"
STEP_TITLES = {**STAGE_TITLES, RELEASE: "Make it live"}


def _releasing(req: dict[str, Any]) -> bool:
    return req.get("stage") == "review" and bool(req.get("approved"))


def _draft_yaml(settings: Settings, req: dict[str, Any]) -> str | None:
    """The model draft as it is now, to tell whether it changed after approval."""
    try:
        return modelling.dump_model(modelling.load_model(settings, req["domain"], _model_of(req))[0])
    except (catalog.NotFound, ValueError):
        return None


def _current_step(req: dict[str, Any]) -> str:
    """The current stage, or "release" once Review is approved and the request waits to be made live."""
    return RELEASE if _releasing(req) else req.get("stage", "")


def _steps(req: dict[str, Any]) -> tuple[str, ...]:
    """The steps this request's type goes through (D170); requests made before types have every step."""
    return access.steps_of(req.get("type"))


def _next_stage(req: dict[str, Any], stage: str) -> str:
    steps = _steps(req)
    return next(s for s in STAGES[STAGES.index(stage) + 1:] if s in steps)


def _move_up(req: dict[str, Any], who: str, why: str) -> None:
    """A Minor fix or Emergency that turns out to change what was agreed becomes a Change and goes back for the
    intent and the spec, so a light path cannot skip review (D170)."""
    before = access.REQUEST_TYPES[req["type"]]["label"]
    req["type"] = "change"
    req.pop("queued_fixes", None)  # fixes were for the light path
    req.pop("fixes", None)
    _event(req, who, "agent" if who == "agent" else "person", "type_changed", f"{before} moved up to Change: {why}")
    _stage(req, "intent_review", who, "agent" if who == "agent" else "person")
    _agent_says(req, f"This is more than a {before.lower()}: {why} It is now a Change, so the intent and the spec are "
                     "agreed first. The intent waits for a lead or the product owner to accept it.")


def _beyond_minor(settings: Settings, req: dict[str, Any]) -> str | None:
    """Why the built draft is more than a minor fix (logic, keys, inputs or output columns changed), or None."""
    model = _model_of(req)
    try:
        draft, _ = modelling.load_model(settings, req["domain"], model)
        live, _ = modelling.load_model(settings, req["domain"], model, prefer_draft=False)
    except catalog.NotFound:
        return "it makes a new model."
    new, old = draft.model_dump(exclude_none=True), live.model_dump(exclude_none=True)
    if new.get("build") != old.get("build"):
        return "it changes the model's logic."
    if list(draft.key or []) != list(live.key or []):
        return "it changes the model's key."
    if [i.ref for i in draft.inputs] != [i.ref for i in live.inputs]:
        return "it changes what the model reads."
    # A published model with no column list gets one filled in by the build; only a list that was there counts.
    if live.columns and [(c.name, c.type) for c in draft.columns] != [(c.name, c.type) for c in live.columns]:
        return "it changes the output columns."
    tests_new, tests_old = new.get("tests") or {}, old.get("tests") or {}
    if set(tests_old.get("generated") or []) - set(tests_new.get("generated") or []):
        return "it switches off a basic check."
    if {r["name"] for r in tests_old.get("business") or []} - {r["name"] for r in tests_new.get("business") or []}:
        return "it removes a check."
    checked = [{ln["name"]: ln for ln in (x.get("day_check") or {}).get("lines") or []} for x in (old, new)]
    if any(checked[1].get(name) != ln for name, ln in checked[0].items()):
        return "it changes or removes a line of the end of day check."
    # Only wording, owner, speed (it starts no run, D183) and more checks may change in a Minor fix; anything else (how it
    # loads, its table, its parameters, its layer) is a real change.
    light = {"build", "key", "inputs", "columns", "tests", "description", "owner", "agent", "spec_version",
             "freshness_tier", "refresh", "day_check"}
    if {k: v for k, v in new.items() if k not in light} != {k: v for k, v in old.items() if k not in light}:
        return "it changes how the model loads or where it is kept."
    return None


def _slot(stage: str) -> str:
    """Where a stage's named person is kept: the engineer's three stages share one name."""
    return "engineer" if stage in ENGINEER_STAGES else stage


def _assignee(req: dict[str, Any], stage: str | None = None) -> str | None:
    stage = stage or _current_step(req)
    if stage not in ASSIGNED_STAGES and stage != RELEASE:
        return None
    return ((req.get("assignees") or {}).get(_slot(stage)) or {}).get("user")


def _wrote_or_built(req: dict[str, Any], name: str) -> str:
    return f"{name} {'wrote' if name == req.get('created_by') else 'built'} this request"


def _spec_owners(req: dict[str, Any]) -> set[str]:
    """Who accepted the spec and who is named to accept it now (after a spec change they can differ)."""
    return {n for n in (((req.get("accepted") or {}).get("spec") or {}).get("by"), _assignee(req, "spec")) if n}


def _role_refusal(req: dict[str, Any], step: str, who: str | None) -> str | None:
    """In role mode, why this person's roles in the domain do not allow this step (D169). A person PRISM does not
    know (sign-in off, or the people list cannot answer) is not checked."""
    known = req.get("people")
    if known is None:
        return None
    roles = known.get(who or "")
    if roles is None:  # in role mode PRISM must know who acts, so signing out does not skip the checks
        return (f"{who or 'Someone not signed in'} is not in the people list, so cannot act on requests. Sign in "
                "with your own id.") if who and who != "anonymous" else "Sign in first: each step here is open only to its role."
    return access.refusal(step, req.get("layer"), who or "", roles)


def _may_raise(settings: Settings, domain: str, layer: str | None, who: str) -> None:
    """In role mode only the roles that own a need raise a request or a roll-back (D169)."""
    known = access.roles_by_name(settings, domain)
    if known is None:
        return
    roles = known.get(who)
    why = (access.refusal("raise", layer, who, roles) if roles is not None
           else "Sign in with your own id first: each step here is open only to its role.")
    if why:
        raise RequestError(why if roles is None else f"{why} Ask a product owner, a lead or an engineer to raise it.")


def _cannot_take(req: dict[str, Any], stage: str, person: dict[str, Any]) -> str | None:
    """Why this person cannot be named on this stage, or None."""
    name = person["name"]
    if stage == RELEASE and name == (req.get("approved") or {}).get("by"):
        return f"{name} approved it, so someone else makes it live."
    if person.get("role") == "viewer" and "roles" not in person:
        return f"{name} can only read in PRISM, so {name} cannot accept a stage."
    if "roles" in person:  # steps are locked to roles (D169)
        why = access.refusal(stage, req.get("layer"), name, person["roles"])
        if why:
            return why
    elif stage == RELEASE and person.get("role") not in ("engineer", "admin"):
        return f"{name} is not an engineer, so {name} cannot make it live."
    if stage in OTHERS_ACCEPT and name == req.get("created_by"):
        return f"{name} started this request, so someone else accepts {STAGE_FILE[stage]}.md."
    if stage in ENGINEER_STAGES and name in _spec_owners(req):
        # The person who agrees what to build does not build it too, so a steward never drives the build (D167).
        return f"{name} accepts the spec, so someone else builds it."
    if stage == "review" and name in authors(req):
        return f"{_wrote_or_built(req, name)}, so someone else reviews it."
    return None


def _everyone(settings: Settings, domain: str | None = None) -> tuple[list[dict[str, Any]], str | None]:
    try:
        return people.list_people(settings, domain), None
    except people.PeopleUnavailable as exc:
        return [], str(exc)


def _choices(req: dict[str, Any], stage: str, everyone: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [p for p in everyone if _cannot_take(req, stage, p) is None]


def _default_assignee(req: dict[str, Any], stage: str, choices: list[dict[str, Any]], suggest: bool = False
                      ) -> str | None:
    """Who takes the stage when the person handing over names no one: the person named last time (a second Review
    goes back to the same reviewer), or for Spec the person who accepted the intent. suggest=True also offers the
    first data steward, for the picker only."""
    names = [p["name"] for p in choices]
    builder = req.get("created_by") if stage in ENGINEER_STAGES else None  # the engineer who wrote the request
    for name in (_assignee(req, stage), _assignee(req, "intent_review") if stage == "spec" else None, builder):
        if name in names:
            return name
    if suggest:
        role = "engineer" if stage in ENGINEER_STAGES else "steward"
        return next((p["name"] for p in choices if p.get("role") == role), None)
    return None


def _next_assignee(settings: Settings, req: dict[str, Any], stage: str, assignee: str | None) -> str | None:
    """Check the person named for a stage before anything moves. None keeps the default; "" names no one."""
    everyone, error = _everyone(settings, req["domain"])
    if assignee is None:
        return _default_assignee(req, stage, _choices(req, stage, everyone))
    name = assignee.strip()
    if not name:
        return None
    if error:
        raise RequestError(error)
    person = next((p for p in everyone if p["name"] == name), None)
    if person is None:
        raise RequestError(f"{name} is not in the people list.")
    why = _cannot_take(req, stage, person)
    if why:
        raise RequestError(why)
    return name


def _does(stage: str) -> str:
    if stage == RELEASE:
        return "make it live"
    if stage == "review":
        return "review it"
    if stage in ENGINEER_STAGES:
        return "build, verify and fix it"
    return f"accept {STAGE_FILE[stage]}.md"


def _hand_over(req: dict[str, Any], stage: str, name: str | None, who: str) -> None:
    before = _assignee(req, stage)
    what = _does(stage)
    if name and name == before:
        _event(req, who, "person", "assigned", f"back with {name}, who will {what}")
        return
    if name:
        req.setdefault("assignees", {})[_slot(stage)] = {"user": name, "by": who, "time": _now()}
        _event(req, who, "person", "reassigned" if before else "assigned",
               f"named {name} to {what}" + (f" in place of {before}" if before else ""))
    elif before:
        (req.get("assignees") or {}).pop(_slot(stage), None)
        _event(req, who, "person", "reassigned", f"{before} is no longer named; anyone allowed can {what}")


NO_ENGINEER = ("No engineer is named to build this request. Press Name a person and pick the engineer first. Only "
               "the engineer builds, verifies and fixes it.")


def needs_engineer(req: dict[str, Any]) -> bool:
    """A request in Plan, Build or Verify with nobody named for the build: one made before D165, or sent back from
    Review with no engineer to take it. It waits until someone names the engineer (D167). A request that names
    nobody at any hand-off (people are not in the people list) stays open to anyone allowed, as before D152."""
    return req.get("stage") in ENGINEER_STAGES and not _assignee(req) and bool(req.get("assignees"))


def _not_assignee(req: dict[str, Any], who: str | None) -> str | None:
    name = _assignee(req)
    why = _role_refusal(req, _current_step(req), who) if who else None
    if why:
        return why
    if not who or who == "anonymous":
        return None
    if not name and needs_engineer(req):
        return NO_ENGINEER
    if not name or who == name:
        return None
    if _releasing(req):
        return (f"This request is approved. It is with {name}, who makes it live. Ask {name} to sign in, or {name} "
                "can hand it to another engineer.")
    if req.get("stage") in ENGINEER_STAGES:
        return (f"The build is with {name}, the engineer. Only {name} builds, verifies, fixes and answers its flags. "
                f"You come back at Review, or earlier if {name} asks to change the spec. Ask {name} to sign in, or "
                "change who it is with.")
    verb = "approve" if req.get("stage") == "review" else "accept"
    return (f"This stage is with {name}. Only {name} can decide its flags, send it back or {verb} it. Ask {name} "
            "to sign in, or change who it is with.")


def _owner_only(req: dict[str, Any], who: str | None) -> None:
    """Only the person named on the current stage changes its checks and fixes (D165); with no one named, anyone
    allowed may, as before."""
    why = _not_assignee(req, who)
    if why:
        raise RequestError(why)


def _reassign_refusal(req: dict[str, Any], who: str | None, roles: dict[str, str]) -> str | None:
    """Why this person cannot change who the current stage is with, or None. The person named, the person who named
    them and a platform admin can; with no one named, anyone who is not read-only can."""
    stage = _current_step(req)
    if stage not in ASSIGNED_STAGES and stage != RELEASE:
        return ("A person is not named here: only Intent review, Spec, the build stages and Review are handed to "
                "someone.")
    if not who or who == "anonymous" or roles.get(who) == "admin":
        return None
    current = (req.get("assignees") or {}).get(_slot(stage))
    if stage == RELEASE:  # the engineer who owns the delivery hands it on, or an admin; not the approver (D169)
        return None if current and who == current["user"] else (
            f"Only {current['user'] if current else 'the engineer'} or a platform admin can hand Make it live to "
            "someone else.")
    if current:
        if who in (current["user"], current["by"]):
            return None
        return (f"Only {current['user']}, {current['by']} who named them, or a platform admin can change who this "
                "stage is with.")
    if roles.get(who) == "viewer":
        return "You can only read in PRISM, so you cannot name who takes this stage."
    return None


def assign_view(settings: Settings, req: dict[str, Any]) -> dict[str, Any]:
    """Who can be named on the current stage and on the stage the next step hands over to, for the page."""
    everyone, error = _everyone(settings, req["domain"])
    stage = _current_step(req)
    current = None
    if stage in ASSIGNED_STAGES or stage == RELEASE:
        current = {"stage": stage, "title": STEP_TITLES[stage], "choices": _choices(req, stage, everyone),
                   **((req.get("assignees") or {}).get(_slot(stage)) or {})}
    nxt = None
    target = NEXT_ASSIGNED.get(stage) if not _releasing(req) else None
    if target and target not in _steps(req):  # a Minor fix or Emergency hands Capture straight to the engineer
        target = _next_stage(req, stage)
    if target in ASSIGNED_STAGES:
        choices = _choices(req, target, everyone)
        nxt = {"stage": target, "title": STAGE_TITLES[target], "choices": choices,
               "default": _default_assignee(req, target, choices, suggest=True)}
    return {"source": people.source(settings), "current": current, "next": nxt, "error": error,
            "roles": {p["name"]: p["role"] for p in everyone}}


def durations(req: dict[str, Any]) -> dict[str, float]:
    """Seconds spent in each stage so far (the current one up to now), for the turnaround measures."""
    entered = sorted(((t, s) for s, t in req.get("stage_entered", {}).items()), key=lambda x: x[0])
    out: dict[str, float] = {}
    now = datetime.now(UTC)
    for i, (t, stage) in enumerate(entered):
        if stage == "live":
            continue
        end = datetime.fromisoformat(entered[i + 1][0]) if i + 1 < len(entered) else now
        out[stage] = max(0.0, (end - datetime.fromisoformat(t)).total_seconds())
    return out


def file_version(settings: Settings, domain: str, req_id: str, name: str, version: int) -> dict[str, Any]:
    if name not in FILES:
        raise catalog.NotFound(f"file {name!r} not found")
    req = _load(settings, domain, req_id)
    return {"file": name, "version": version, "content": _read_file(settings, req, name, version)}


def send_message(settings: Settings, domain: str, req_id: str, text: str, actor: str | None = None, *,
                 llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    who = _actor(actor)
    text = _clean_text(text, MAX_MESSAGE_CHARS, "The message")
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "capture")
        req["messages"].append({"id": len(req["messages"]) + 1, "role": "person", "author": who, "time": _now(),
                                "text": text})
        _agent_turn(settings, req, llm)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def answer_question(settings: Settings, domain: str, req_id: str, question_id: str, answer: str,
                    actor: str | None = None, *, llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    who = _actor(actor)
    answer = _clean_text(answer, 2000, "The answer")
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "capture")
        q = next((q for q in req["questions"] if q["id"] == question_id), None)
        if q is None:
            raise catalog.NotFound(f"question {question_id} not found")
        q.update(answer=answer, answered_by=who, time=_now())
        _event(req, who, "person", "answer", f"{q['text']} {answer}")
        _agent_turn(settings, req, llm)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def add_source(settings: Settings, domain: str, req_id: str, kind: str, actor: str | None = None, *,
               name: str | None = None, text: str | None = None, ref: str | None = None,
               llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "capture")
        if kind == "jira":
            story = work_items.fetch_story(settings, ref or "")
            if any(s["kind"] == "jira" and s["ref"] == story["key"] for s in req["sources"]):
                raise RequestError(f"{story['key']} is already linked")
            _attach_story(settings, req, story, who)
        elif kind == "confluence":
            page = work_items.fetch_page(settings, ref or "")
            req["sources"].append({"id": len(req["sources"]) + 1, "kind": "confluence", "ref": page["id"],
                                   "name": page["title"], "text": page["body"], "added_by": who, "time": _now(),
                                   "provenance": page["source"]})
            _event(req, who, "person", "source", f"linked Confluence {page['title']}")
        elif kind in ("upload", "text"):
            label = (name or "").strip() or "Pasted notes"
            if kind == "upload" and not label.lower().endswith(UPLOAD_SUFFIXES):
                raise RequestError(f"{label}: upload a .md or .txt file; Word and PDF need a reader that is "
                                   "not installed")
            body = _clean_text(text or "", MAX_SOURCE_CHARS, label)
            req["sources"].append({"id": len(req["sources"]) + 1, "kind": kind, "ref": None, "name": label,
                                   "text": body, "added_by": who, "time": _now()})
            _event(req, who, "person", "source", f"added {label}")
        else:
            raise RequestError(f"unknown source kind {kind!r}")
        _agent_turn(settings, req, llm)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def edit_file(settings: Settings, domain: str, req_id: str, name: str, content: str, actor: str | None = None,
              note: str = "") -> dict[str, Any]:
    who = _actor(actor)
    if name not in FILES:
        raise catalog.NotFound(f"file {name!r} not found")
    content = _clean_text(content, MAX_SOURCE_CHARS, f"{name}.md")
    with _lock:
        req = _load(settings, domain, req_id)
        if name not in EDITABLE:
            raise RequestError(f"{name}.md is evidence the agent writes; change the model or confirm a check instead")
        _need_stage(req, *EDITABLE[name])
        before = _read_file(settings, req, name) or ""
        if before.strip() == content.strip():
            raise RequestError(f"{name}.md has no changes")
        _write_file(settings, req, name, content.rstrip() + "\n", who, "person", note.strip() or "edited by a person")
        if name == "intent":
            _take_intent_edit(settings, req, before, content, who)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def submit_intent(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
                  assignee: str | None = None, llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Send intent.md for review. assignee names who accepts it (D152); None keeps who was named before, if
    anyone, and "" names no one."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "capture")
        if not req["files"].get("intent"):
            raise RequestError("there is no intent.md to submit yet")
        nxt = _next_stage(req, "capture")
        if nxt == "build":
            # A Minor fix or an Emergency goes straight to the engineer (D170); the raiser names who builds it.
            name = _next_assignee(settings, req, "build", assignee)
            if not name:
                raise RequestError("Name the engineer who builds this fix.")
            _lock_model(settings, req, name, who)
            _stage(req, "build", who, "person")
            _hand_over(req, "build", name, who)
            _build_turn(settings, req, llm)
            _save(settings, req)
            return get_request(settings, domain, req_id)
        name = _next_assignee(settings, req, "intent_review", assignee)
        _stage(req, "intent_review", who, "person")
        _hand_over(req, "intent_review", name, who)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def builders(req: dict[str, Any]) -> set[str]:
    """People who built what Review looks at (D167): the engineer named for the build, anyone who wrote a version of
    plan.md or build.md (a model edit on the Models page counts), and anyone who accepted Plan, Build or Verify."""
    people = {v["author"] for name in ("plan", "build") for v in req["files"].get(name) or []
              if v["actor_kind"] == "person"}
    people |= {a["by"] for name in ("plan", "build", "test-record") if (a := (req.get("accepted") or {}).get(name))}
    engineer = _assignee(req, "plan")
    return people | ({engineer} if engineer else set())


def authors(req: dict[str, Any]) -> set[str]:
    """People who may not approve the request at Review: the person who started it and everyone who built it
    (builders). Correcting intent.md or spec.md shapes the need, not the build, so it does not count (D167); nor
    does confirming a check in Verify, which is reviewing."""
    return {req["created_by"]} | builders(req)


def _accept_block(req: dict[str, Any], settings: Settings | None = None) -> str | None:
    stage = req["stage"]
    if stage == "capture":
        return "Submit the intent for review first."
    if stage == "live":
        return "The request is live; nothing is left to accept."
    if STAGE_FILE.get(stage) and not req["files"].get(STAGE_FILE[stage]):
        return f"The agent has not written {STAGE_FILE[stage]}.md for this stage yet."
    queued = [f["id"] for f in _stage_flags(req, stage) if f.get("change")]
    if queued:
        where = "to the agent" if stage in REDRAFT_STAGES else "to Build"
        what = "one redraft" if stage in REDRAFT_STAGES else "one build"
        return (f"Changes are queued on {', '.join(queued)}. Press Send queued changes {where} to make them in "
                f"{what}, or undo them.")
    open_flags = [f["id"] for f in _stage_flags(req, stage) if not f.get("resolved_by")]
    if open_flags:
        return f"Clear the open flags first: {', '.join(open_flags)}."
    build = req.get("build") or {}
    if stage == "build" and not build.get("model"):
        return "The build has no model yet; rebuild with a note."
    if stage == "build" and not build.get("ok") and build["model"] not in (modelling.model_names(settings, req["domain"]) if settings else []):
        why = str(build.get("error") or "it does not build").rstrip(".")
        return f"The build made no model ({why}). Press Rebuild with a note and say what to change."
    if stage == "review":
        failed = [r["id"] for r in (req.get("verify") or {}).get("results") or [] if r["status"] == "failed"]
        if failed:
            return (f"After the last change, lines fail: {', '.join(failed)}. Send it back to Build with what to "
                    "fix.")
    if stage == "verify":
        results = (req.get("verify") or {}).get("results") or []
        if not (req.get("verify") or {}).get("ok"):
            return "The model did not build in Verify; send it back to Build."
        failed = [r["id"] for r in results if r["status"] == "failed"]
        if failed:
            return f"Lines fail: {', '.join(failed)}. Send it back to Build with what to fix."
        waiting = [r["id"] for r in results if r["status"] == "not_observed"]
        if waiting:
            return f"A person confirms {', '.join(waiting)} first."
    return None


def accept(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
           llm: llm_mod.LLMSettings | None = None, assignee: str | None = None) -> dict[str, Any]:
    """Accept the current stage's file and move on; the agent starts the next stage's work at once. When the next
    stage is a hand-off (ASSIGNED_STAGES), assignee names who takes it (D152); None keeps the default."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        why = _not_assignee(req, who)
        if why:
            raise RequestError(why)
        block = _accept_block(req, settings)
        if block:
            raise RequestError(block)
        stage = req["stage"]
        if _releasing(req):  # the engineer makes it live after the approval (D169)
            if _draft_yaml(settings, req) != req["approved"].get("yaml"):
                raise RequestError("The model draft changed after it was approved, so it cannot go live as it is. "
                                   "Press Take back the approval and send it back to Build, so the change is reviewed.")
            _stage(req, "live", who, "person")
            _go_live(settings, req, who)
            _event(req, who, "person", "made_live", f"made it live after {req['approved']['by']} approved it")
            _save(settings, req)
            activity.record(settings, "request_live", who, f"Made {req_id} live", domain=domain, request=req_id)
            return get_request(settings, domain, req_id)
        if stage == "build":
            _refresh_build(settings, req, who)
            why = _beyond_minor(settings, req) if req.get("type") == "minor_fix" else None
            if why:
                _move_up(req, who, why)
                _save(settings, req)
                return get_request(settings, domain, req_id)
        if stage in OTHERS_ACCEPT and _starter(req, who):
            raise RequestError(f"{who} started this request, so someone else accepts {STAGE_FILE[stage]}.md. Sign in "
                               "as someone else (a product owner or the data steward) to accept it.")
        if stage == "review" and who in authors(req):
            raise RequestError(f"{_wrote_or_built(req, who)}, so another person approves it. Sign in as someone "
                               "else (for example the data steward) to approve.")
        if req.get("type") == "minor_fix" and stage in ("verify", "review"):
            why = _beyond_minor(settings, req)  # the draft can change after Build; check again before it moves on
            if why:
                _move_up(req, who, why)
                _save(settings, req)
                return get_request(settings, domain, req_id)
        nxt = _next_stage(req, stage)
        if stage == "verify" and nxt == "live" and _draft_yaml(settings, req) != (req.get("verify") or {}).get("yaml"):
            raise RequestError("The model draft changed after Verify ran, so it cannot go live as it is. Press Run "
                               "again in Verify first.")
        # Plan to Build to Verify stays with the same engineer unless a new name is given (D165).
        hand_over = nxt in ASSIGNED_STAGES and (_slot(nxt) != _slot(stage) or assignee is not None)
        named = _next_assignee(settings, req, nxt, assignee) if hand_over else None
        if hand_over and nxt in ENGINEER_STAGES and named and named == who:
            raise RequestError(f"{who} accepts the spec, so someone else builds it.")
        if nxt in ENGINEER_STAGES:
            _lock_model(settings, req, (named if hand_over else None) or _assignee(req, nxt), who)
        if stage == "review":
            _record_overrides(settings, req)
        engineer = _assignee(req, "plan") if stage == "review" else None
        if engineer:
            # Approval hands the request back to the engineer who owns the delivery; they make it live (D169).
            if assignee:
                engineer = _next_assignee(settings, req, RELEASE, assignee) or engineer
            name = STAGE_FILE[stage]
            version = req["files"][name][-1]["version"]
            _ai_outcome(settings, req, stage, "accepted", who)
            req["accepted"][name] = {"by": who, "time": _now(), "version": version, "self_accepted": False}
            req["approved"] = {"by": who, "time": _now(), "version": version, "yaml": _draft_yaml(settings, req)}
            _event(req, who, "person", "accepted", f"approved review.md version {version}")
            req.setdefault("assignees", {})[RELEASE] = {"user": engineer, "by": who, "time": _now()}
            _event(req, who, "person", "assigned", f"named {engineer} to make it live")
            _agent_says(req, f"{who} approved it. It is back with {engineer}, who makes it live.")
            _save(settings, req)
            activity.record(settings, "request_accepted", who, f"Approved review.md of {req_id}", domain=domain,
                            request=req_id)
            return get_request(settings, domain, req_id)
        name = STAGE_FILE[stage]
        version = req["files"][name][-1]["version"]
        _ai_outcome(settings, req, stage, "accepted", who)
        self_accepted = who == req["created_by"]
        req["accepted"][name] = {"by": who, "time": _now(), "version": version, "self_accepted": self_accepted}
        _event(req, who, "person", "accepted", f"{'approved' if stage == 'review' else 'accepted'} {name}.md "
               f"version {version}" + (" (self-accept: the originator accepted their own request)"
                                       if self_accepted else ""))
        _stage(req, nxt, who, "person")
        if hand_over:
            _hand_over(req, nxt, named, who)
        if nxt == "spec":
            _spec_turn(settings, req, llm)
        elif nxt == "plan":
            _plan_turn(settings, req, llm)
        elif nxt == "build":
            _build_turn(settings, req, llm)
        elif nxt == "verify":
            _verify_turn(settings, req)
        elif nxt == "review":
            _review_turn(settings, req, llm)
        elif nxt == "live":
            _go_live(settings, req, who)
            if "review" not in _steps(req):  # an Emergency is reviewed after it is live (D170)
                days = access.request_type(settings, req["type"])["review_within_days"]
                due = (datetime.now(UTC) + timedelta(days=days)).isoformat(timespec="seconds")
                req["late_review"] = {"due": due, "done": None}
                _agent_says(req, f"It is live. A lead must review this emergency fix by {due[:10]}.")
        _save(settings, req)
    activity.record(settings, "request_live" if req["stage"] == "live" else "request_accepted", who,
                    f"{'Approved' if stage == 'review' else 'Accepted'} {name}.md of {req_id}", domain=domain,
                    request=req_id)
    return get_request(settings, domain, req_id)


def _refresh_build(settings: Settings, req: dict[str, Any], who: str) -> None:
    """Before Verify: the model draft must exist and build; record a person's edits made on the Models page."""
    model = req["build"]["model"]
    try:
        spec, status = modelling.load_model(settings, req["domain"], model)
    except catalog.NotFound as exc:
        raise RequestError(f"model {model} is gone; rebuild with a note") from exc
    if status != "draft":
        raise RequestError(f"model {model} has no draft to verify; change it on the Models page or rebuild")
    result = modelling.preview(settings, req["domain"], spec.model_dump(exclude_none=True), limit=1)
    if not result.get("ok"):
        raise RequestError(f"model {model} does not build: {result.get('error') or result.get('errors')}")
    yaml_now = modelling.dump_model(spec)
    if yaml_now != req["build"].get("yaml"):
        _mark_edited(settings, req)
        req["build"] = {**req["build"], "ok": True, "error": None, "yaml": yaml_now, "time": _now(), "drafter": None,
                        "notice": None}
        _attach_report(settings, req, req["build"], _plan_checks(settings, req))
        _write_file(settings, req, "build", request_delivery.build_markdown(settings, req, req["build"]), who,
                    "person", "the model draft changed on the Models page")


def _record_overrides(settings: Settings, req: dict[str, Any]) -> None:
    """Before approval: review.md names every override, so the version the approver accepts (and the domain repo
    receives) carries them."""
    over = overrides(req)
    if not over or not req.get("review"):
        return
    text = request_delivery.review_markdown(req, req["review"], over)
    now = _read_file(settings, req, "review") or ""
    if "## Overrides" in now and all(f"| {o['id']} |" in now for o in over):
        return
    _write_file(settings, req, "review", text, "agent", "agent",
                f"recorded {len(over)} override{'' if len(over) == 1 else 's'} before approval", req["review"].get("drafter"))


def _go_live(settings: Settings, req: dict[str, Any], who: str) -> None:
    model = req["build"]["model"]
    over = overrides(req)
    try:
        previous = modelling.load_model(settings, req["domain"], model, prefer_draft=False)[0].spec_version
    except catalog.NotFound:
        previous = None  # a new model: nothing to go back to
    try:
        modelling.publish_model(settings, req["domain"], model, via_request=req["id"])
    except modelling.ModelError as exc:
        raise RequestError(str(exc)) from exc
    versions = modelling.model_versions(settings, req["domain"], model)
    req["live"] = {"model": model, "by": who, "time": _now(), "version": versions[-1]["version"] if versions else None,
                   "pull_request": None, "overrides": [o["id"] for o in over], "previous_version": previous}
    if req.get("rollback"):
        original = _load(settings, req["domain"], req["rollback"]["of"])
        original["rolled_back"] = {"by": req["id"], "time": _now(), "version": req["live"]["version"]}
        _event(original, who, "person", "rolled_back", f"{req['id']} published version "
               f"{req['rollback']['to_version']} again as version {req['live']['version']}")
        _save(settings, original)
    _agent_says(req, f"Model {model} is published in PRISM. Open the domain repo pull request to send it, with this "
                     "request's files, towards production through IRIS.")


def request_files(settings: Settings, req: dict[str, Any]) -> dict[str, str]:
    """The accepted version of each file, at design/changes/<date>-<slug>/ in the domain repo."""
    slug = (req.get("build") or {}).get("model", req.get("model_name") or req["id"]).replace("_", "-")
    folder = f"design/changes/{req['created'][:10]}-{slug}"
    out = {}
    for name in FILES:
        acc = (req.get("accepted") or {}).get(name)
        if req["files"].get(name):
            out[f"{folder}/{name}.md"] = _read_file(settings, req, name, acc["version"] if acc else None) or ""
    return out


def open_pull_request(settings: Settings, domain: str, req_id: str, actor: str | None = None,
                      adapter: str | None = None, repo: str | None = None) -> dict[str, Any]:
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "live")
        try:
            out = domain_publish.open_model_pull_request(settings, domain, req["live"]["model"], adapter, repo,
                                                         extra_files=request_files(settings, req))
        except (domain_publish.PublishError, catalog.NotFound) as exc:
            raise RequestError(f"The pull request was not opened: {exc}") from exc
        pull = out["publish"]
        req["live"]["pull_request"] = {"number": pull["number"], "url": pull.get("url"), "repo": pull["repo"],
                                       "by": who, "time": _now()}
        _event(req, who, "person", "pull_request", f"opened {pull['repo']}#{pull['number']}")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def draft_stage(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
                llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Let the agent write the current stage's file when it is missing (a request that reached the stage before
    the stage was built)."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        stage = req["stage"]
        name = STAGE_FILE.get(stage)
        if not name or req["files"].get(name):
            raise RequestError(f"{STAGE_TITLES[stage]} already has its file")
        if stage == "build" and not req["files"].get("plan"):
            raise RequestError("there is no plan.md to build from")
        _owner_only(req, who)  # only the person the stage is with asks the agent for its file
        _event(req, who, "person", "draft", f"asked the agent for {name}.md")
        turn = {"spec": lambda: _spec_turn(settings, req, llm), "plan": lambda: _plan_turn(settings, req, llm),
                "build": lambda: _build_turn(settings, req, llm), "verify": lambda: _verify_turn(settings, req),
                "review": lambda: _review_turn(settings, req, llm)}.get(stage)
        if turn is None:
            raise RequestError(f"{STAGE_TITLES[stage]} has no agent draft")
        turn()
        _save(settings, req)
    return get_request(settings, domain, req_id)


def write_examples(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
                   llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Build or Verify: the agent writes worked examples for the lines still waiting, core runs them, and the
    checks run again, so a line is observed by a machine where rows can show it."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _owner_only(req, who)
        if req["stage"] not in ("build", "verify") or not req.get("build"):
            raise RequestError("example tests are written in Build or Verify")
        _with_current(settings, req)
        _take_in(settings, req, who)
        checks = _plan_checks(settings, req)
        results = (req.get("verify") or {}).get("results") if req["stage"] == "verify" else None
        _event(req, who, "person", "examples", "asked the agent for example tests")
        build = dict(req["build"])
        out = _examples_into_build(settings, req, build, checks, results, llm)
        if req["stage"] == "verify":
            req["build"] = build
            _verify_turn(settings, req, "agent", "agent")
        else:
            _attach_report(settings, req, build, checks)
            req["build"] = build
            _write_file(settings, req, "build", request_delivery.build_markdown(settings, req, build), "agent",
                        "agent", "example tests added", build.get("drafter"))
        written = out["examples"]
        skipped = ", ".join(f"{x.get('line')} ({x.get('why')})" for x in out["skipped"] if x.get("line"))
        if written:
            text = (f"I wrote {len(written)} example test{'s' if len(written) != 1 else ''} into the model "
                    f"({', '.join(e['name'] for e in written)}) and ran the checks again.")
        else:
            text = "I wrote no example tests."
        if skipped:
            text += f" Rows cannot show {skipped}: a person confirms those."
        _agent_says(req, text, out.get("drafter"), out.get("notice"))
        _save(settings, req)
    return get_request(settings, domain, req_id)


def refresh_report(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
                   llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Build: compare the model draft as it stands with the published model and run every test again, without
    redrafting it (a person may have changed it on the Models page). When it changed, its open review points are
    looked at again too (D207). Nothing here changes the model."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        if req["stage"] != "build" or not req.get("build"):
            raise RequestError("the change report belongs to the Build stage")
        _owner_only(req, who)
        _with_current(settings, req)
        model = req["build"]["model"]
        try:
            spec, _ = modelling.load_model(settings, domain, model)
        except catalog.NotFound as exc:
            raise RequestError(f"model {model} is gone; rebuild with a note") from exc
        edited = _mark_edited(settings, req)
        works = modelling.preview(settings, domain, spec.model_dump(exclude_none=True), limit=1)
        why = None if works.get("ok") else str(works.get("error") or works.get("errors") or "it does not build")
        build = {**req["build"], "yaml": modelling.dump_model(spec), "ok": why is None, "error": why}
        _attach_report(settings, req, build, _plan_checks(settings, req))
        req["build"] = build
        _event(req, who, "person", "report", "compared the draft with the published model and ran the tests")
        _write_file(settings, req, "build", request_delivery.build_markdown(settings, req, build),
                    who if edited else "agent", "person" if edited else "agent",
                    "the model draft changed on the Models page" if edited else "change report and tests",
                    None if edited else build.get("drafter"))
        said = _recheck_points(settings, req, llm)
        if edited or said:
            left = sum(1 for f in _stage_flags(req, "build") if not f.get("resolved_by"))
            _agent_says(req, " ".join(x for x in (
                f"I took in the saved model {model}. No agent build ran, and the SQL is as it was saved.", said,
                "The saved model does not build yet. Fix it on the model page and save it." if why else "",
                f"{left} point{' waits' if left == 1 else 's wait'} for you to decide." if left else
                "Press Mark build ready to go on to Verify." if not why and _accept_block(req, settings) is None else "") if x))
        _save(settings, req)
    return get_request(settings, domain, req_id)


def use_saved_model(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
                    llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Take the model a person saved on the Models page into its request, with no agent build (D207). At Build the
    change report, tests and review points are worked out again; at Verify the checks run again."""
    stage = _load(settings, domain, req_id)["stage"]
    if stage == "build":
        return refresh_report(settings, domain, req_id, actor, llm=llm)
    if stage == "verify":
        return rerun_verify(settings, domain, req_id, actor)
    raise RequestError(f"{req_id} takes in a saved model at Build or Verify. It is at {STAGE_TITLES[stage]} now.")


def confirm_check(settings: Settings, domain: str, req_id: str, check_id: str, result: str, note: str,
                  actor: str | None = None) -> dict[str, Any]:
    """A person looked at a line a machine could not check (or overrides one) and says pass or fail."""
    who = _actor(actor)
    if result not in ("passed", "failed"):
        raise RequestError("result must be passed or failed")
    note = _clean_text(note, 2000, "The note")
    with _lock:
        req = _load(settings, domain, req_id)
        _owner_only(req, who)
        _need_stage(req, "verify")
        line = next((r for r in (req.get("verify") or {}).get("results", []) if r["id"] == check_id), None)
        if line is None:
            raise catalog.NotFound(f"check {check_id} not found")
        if result == "passed" and line["how"] != "person" and line["status"] == "failed":
            raise RequestError(f"{check_id} fails on the built model ({line['message']}); a person cannot mark a "
                               "failing check as holding. Send it back to Build with what to fix.")
        _take_in(settings, req, who)
        req.setdefault("confirmed", {})[check_id] = {"result": result, "note": note, "by": who, "time": _now()}
        _event(req, who, "person", "confirmed", f"{check_id} {'passes' if result == 'passed' else 'fails'}: {note}")
        _verify_turn(settings, req, who, "person")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def read_example(settings: Settings, domain: str, req_id: str, example: str, actor: str | None = None
                 ) -> dict[str, Any]:
    """A person read a worked example the agent wrote and agrees its expected rows are right (D162). The example
    keeps the reader's name on the model, so the line it checks no longer rests on the agent alone."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "verify")
        _owner_only(req, who)  # marking an example as read by a person is the engineer's act (D169)
        _take_in(settings, req, who)
        model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
        spec, _ = modelling.load_model(settings, domain, model)
        data = spec.model_dump(exclude_none=True)
        found = next((ex for ex in (data.get("tests") or {}).get("examples") or [] if ex.get("name") == example), None)
        if found is None:
            raise catalog.NotFound(f"The worked example {example} is not on {model}")
        if found.get("written_by") == "person" or found.get("read_by"):
            raise RequestError(f"{example} already counts as checked by a person"
                               + (f" ({found['read_by']} read it)" if found.get("read_by") else ""))
        found["read_by"] = who
        modelling.save_model(settings, domain, data)
        _event(req, who, "person", "read_example", f"read the agent's example {example} and agrees with its rows")
        _verify_turn(settings, req, who, "person")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def _verify_line(req: dict[str, Any], line_id: str) -> dict[str, Any]:
    line = next((r for r in (req.get("verify") or {}).get("results", []) if r["id"] == line_id), None)
    if line is None:
        raise catalog.NotFound(f"check {line_id} not found")
    return line


def suggest_check(settings: Settings, domain: str, req_id: str, line_id: str, actor: str | None = None, *,
                  llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Help for a line a person checks: what to look at, a check query with its result on the built model, and a
    note to accept. Kept on the request so it survives a reload; nothing counts until a person acts."""
    _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "verify")
        line = _verify_line(req, line_id)
        try:
            with _ai_scope(req):
                out = request_delivery.suggest_check(settings, _llm(settings, llm), req, line)
        except Exception as exc:  # noqa: BLE001 - a model that does not build is said, not raised
            raise RequestError(f"No suggestion for {line_id}: {exc}") from exc
        req.setdefault("suggestions", {})[line_id] = out
        _save(settings, req)
    return get_request(settings, domain, req_id)


def try_check(settings: Settings, domain: str, req_id: str, sql: str) -> dict[str, Any]:
    """Run a check query on the built model and return its result; nothing is recorded."""
    sql = _clean_text(sql, 8000, "The query")
    req = _load(settings, domain, req_id)
    _need_stage(req, "verify")
    return request_delivery.try_check(settings, req, sql)


def automate_check(settings: Settings, domain: str, req_id: str, line_id: str, sql: str,
                   actor: str | None = None) -> dict[str, Any]:
    """Turn a line a person would check into a check query that Verify runs every time (rows back = it breaks).
    The query must run on the built model; any confirmation of the line is dropped, since the query decides."""
    who = _actor(actor)
    sql = _clean_text(sql, 8000, "The query").rstrip(";")
    with _lock:
        req = _load(settings, domain, req_id)
        _owner_only(req, who)
        _need_stage(req, "verify")
        _verify_line(req, line_id)
        result = request_delivery.try_check(settings, req, sql)
        if result["status"] == "error":
            raise RequestError(f"The query for {line_id} does not run: {result['message']}")
        _take_in(settings, req, who)
        req.setdefault("automated", {})[line_id] = {"check": sql, "by": who, "time": _now()}
        (req.get("confirmed") or {}).pop(line_id, None)
        (req.get("suggestions") or {}).pop(line_id, None)
        _event(req, who, "person", "check_automated", f"{line_id} is checked by a query: {sql}")
        _verify_turn(settings, req, who, "person")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def manual_check(settings: Settings, domain: str, req_id: str, line_id: str, actor: str | None = None
                 ) -> dict[str, Any]:
    """Undo automate_check: the line goes back to a person."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _owner_only(req, who)
        _need_stage(req, "verify")
        if line_id not in (req.get("automated") or {}):
            raise RequestError(f"{line_id} has no check query to remove")
        _take_in(settings, req, who)
        was = req["automated"].pop(line_id)
        _event(req, who, "person", "check_manual", f"{line_id} goes back to a person (query was: {was['check']})")
        _verify_turn(settings, req, who, "person")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def _ai_down(settings: Settings) -> str | None:
    """Why the AI agent cannot change a model now, or None when it can."""
    llm = _llm(settings, None)
    state = llm_mod.status(llm)
    if not state["available"]:
        return state["reason"]
    # A refusal is remembered from the last call; the build record is not used, as it may be older than a fix.
    return llm_mod.last_rejection(llm)


DETAIL_KEYS = ("card_hits", "personal_open", "missing_columns")


def fix_plan(settings: Settings, domain: str, req_id: str, line_id: str, actor: str | None = None
             ) -> dict[str, Any]:
    """Fix with agent, step one: what is wrong with a failed line and what the agent would do, kept on the request
    until a person picks an option or the line changes. Nothing changes yet. A result saved before PRISM kept the
    details a plan needs is checked again first."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "verify")
        line = _verify_line(req, line_id)
        if line["status"] != "failed":
            raise RequestError(f"{line_id} has not failed, so there is nothing to fix")
        if not any(line.get(k) for k in DETAIL_KEYS) and (line.get("check") in request_delivery.REQUEST_TESTS
                                                         or "example" in str(line.get("message"))):
            _take_in(settings, req, who)
            _event(req, who, "person", "verify", "ran Verify again to see what failed")
            _verify_turn(settings, req, who, "person")
            line = _verify_line(req, line_id)
            if line["status"] != "failed":
                _save(settings, req)
                return get_request(settings, domain, req_id)
        req.setdefault("fixes", {})[line_id] = request_fixes.plan(settings, req, line, _ai_down(settings))
        _save(settings, req)
    return get_request(settings, domain, req_id)


def _drop_example_columns(settings: Settings, req: dict[str, Any], example: str, columns: list[str]) -> None:
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    spec, _ = modelling.load_model(settings, req["domain"], model)
    data = spec.model_dump(exclude_none=True)
    found = False
    for ex in (data.get("tests") or {}).get("examples") or []:
        if ex.get("name") == example:
            ex["expect"] = [{k: v for k, v in row.items() if k not in columns} for row in ex.get("expect") or []]
            ex["expect"] = [row for row in ex["expect"] if row]
            found = True
    if not found:
        raise RequestError(f"The worked example {example} is no longer on the model")
    modelling.save_model(settings, req["domain"], data)


def _remove_example(settings: Settings, req: dict[str, Any], example: str) -> None:
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    spec, _ = modelling.load_model(settings, req["domain"], model)
    data = spec.model_dump(exclude_none=True)
    examples = (data.get("tests") or {}).get("examples") or []
    kept = [ex for ex in examples if ex.get("name") != example]
    if len(kept) == len(examples):
        raise RequestError(f"The worked example {example} is no longer on the model")
    data["tests"]["examples"] = kept
    modelling.save_model(settings, req["domain"], data)


def apply_fix(settings: Settings, domain: str, req_id: str, line_id: str, option_id: str, actor: str | None = None,
              *, text: str | None = None, checked: list[str] | None = None) -> dict[str, Any]:
    """Fix with agent, step two: do the option a person picked from the plan they saw. A check change runs Verify
    again at once. A model change waits in the queue: one rebuild later takes every queued change, so the other
    failed lines stay on the page until then. Every item of the option's check list must be ticked (`checked`,
    the item ids) (D153)."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _owner_only(req, who)
        _need_stage(req, "verify")
        fix = (req.get("fixes") or {}).get(line_id)
        option = next((o for o in (fix or {}).get("options", []) if o["id"] == option_id), None)
        if option is None:
            raise RequestError(f"No fix {option_id!r} for {line_id}. Press Fix with agent again.")
        if option.get("blocked"):
            raise RequestError(option["blocked"])
        try:
            ai_review.require_ticks(option.get("checks") or [], checked)
        except ai_review.ReviewNotDone as exc:
            raise RequestError(str(exc)) from exc
        action = option["action"]
        if action["type"] == "rebuild":
            note = action["note"]
            if option_id == "own":
                note = _clean_text(text or "", 4000, "Your words")
            req.setdefault("queued_fixes", {})[line_id] = {"title": option["title"], "note": note, "by": who,
                                                           "time": _now()}
            req["fixes"].pop(line_id, None)
            _event(req, who, "person", "fix_queued", f"{line_id}: {option['title']}. {note}")
            _save(settings, req)
            return get_request(settings, domain, req_id)
        _take_in(settings, req, who)
        if action["type"] == "not_card_columns":
            cc = req.setdefault("card_check", {})
            cc["not_card_columns"] = sorted(set(cc.get("not_card_columns") or []) | set(action["columns"]))
            cc.update(by=who, time=_now())
            detail = (f"the card number check leaves out {', '.join(action['columns'])} "
                      "(reference numbers, not card numbers)")
        elif action["type"] == "own_check":
            req.setdefault("automated", {})[action["line"]] = {"how": "test", "check": action["check"],
                                                               "by": who, "time": _now()}
            detail = f"{action['line']} is checked by {action['check']}"
        elif action["type"] == "remove_example":
            _remove_example(settings, req, action["example"])
            detail = f"the worked example {action['example']} was taken off the model"
        elif action["type"] == "drop_example_columns":
            _drop_example_columns(settings, req, action["example"], action["columns"])
            detail = f"the worked example {action['example']} no longer expects {', '.join(action['columns'])}"
        else:
            raise RequestError(f"Unknown fix {action['type']}")
        req["fixes"].pop(line_id, None)
        (req.get("confirmed") or {}).pop(line_id, None)
        _event(req, who, "person", "fixed_check", f"{line_id}: {option['title']}. {detail}")
        _verify_turn(settings, req, who, "person")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def unqueue_fix(settings: Settings, domain: str, req_id: str, line_id: str, actor: str | None = None
                ) -> dict[str, Any]:
    """Take a queued model change off the queue before it is sent to Build."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        was = (req.get("queued_fixes") or {}).pop(line_id, None)
        if was is None:
            raise RequestError(f"{line_id} has no queued change")
        _event(req, who, "person", "fix_unqueued", f"{line_id}: took {was['title']} off the queue")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def rerun_verify(settings: Settings, domain: str, req_id: str, actor: str | None = None) -> dict[str, Any]:
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "verify")
        _take_in(settings, req, who)
        _event(req, who, "person", "verify", "ran Verify again")
        _verify_turn(settings, req)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def send_back(settings: Settings, domain: str, req_id: str, note: str, actor: str | None = None, *,
              llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Intent review: back to the originator. Spec and plan: the agent redrafts with the note. Build: the agent
    rebuilds. Verify and review: back to Build, and the agent rebuilds with the note."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "intent_review", "spec", "plan", "build", "verify", "review")
        if _releasing(req):
            raise RequestError("This request is approved and waits to be made live, so it cannot be sent back now.")
        why = _not_assignee(req, who)
        if why:
            raise RequestError(why)
        stage = req["stage"]
        queued, direct = _queued(req, stage)
        asked = [asked_changes.point(f["id"], f["text"], f["change"]) for f in queued if f not in direct]
        if direct and not asked and not (note or "").strip() and stage in FIX_STAGES:
            _use(settings, req, direct, who)  # only setting changes: PRISM makes them, nothing is rebuilt (D168)
            _save(settings, req)
            return get_request(settings, domain, req_id)
        if stage == "review":  # this review round ends; the next Review starts round n+1 and says why
            own = (note or "").strip()
            req.setdefault("review_rounds", []).append({
                "round": len(req.get("review_rounds") or []) + 1, "time": _now(), "by": who,
                "changes": [f"{f['id']}: {f['change']}" for f in queued] + ([own[:500]] if own else []),
                "flags": [dict(f) for f in _stage_flags(req, "review")]})
        fixes = (req.pop("queued_fixes", None) or {}) if stage == "verify" else {}
        asked += [asked_changes.point(line, None, q["note"]) for line, q in sorted(fixes.items())]
        if not asked and not (note or "").strip():
            raise RequestError("There is nothing to send. No change waits in the queue and the note is empty. If you "
                               "just sent the queued changes, they are already done: the page now shows the latest "
                               "state. To ask for something else, write a note.")
        if (note or "").strip():
            asked.insert(0, asked_changes.own_words(_clean_text(note, 4000, "The note")))
        note = asked_changes.note(asked)
        req["messages"].append({"id": len(req["messages"]) + 1, "role": "person", "author": who, "time": _now(),
                                "text": note, "kind": "review_note", "by_point": True})
        _ai_outcome(settings, req, stage, "sent back", who)
        if stage == "intent_review":
            _event(req, who, "person", "sent_back", note)
            _stage(req, "capture", who, "person")
        elif stage == "spec":
            _event(req, who, "person", "redraft", note)
            _spec_turn(settings, req, llm, note)
        elif stage == "plan":
            _event(req, who, "person", "redraft", note)
            _plan_turn(settings, req, llm, note)
        else:
            _mark_edited(settings, req)  # before the stage changes: Build reads it, to keep the person's model (D207)
            if stage == "verify":
                failed = [f"{r['id']} ({r['message']})" for r in (req.get("verify") or {}).get("results", [])
                          if r["status"] == "failed"]
                if failed:
                    note = f"{note}\n{asked_changes.FAILING}{'; '.join(failed)}."
            _event(req, who, "person", "sent_back" if stage != "build" else "redraft", note)
            if stage != "build":
                _stage(req, "build", who, "person")
            if stage == "review" and not _assignee(req, "build"):
                _engineer_back(settings, req, who)
            _carry_confirmations(settings, req)
            _build_turn(settings, req, llm, note, fixes=direct, who=who, asked=asked)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def _engineer_back(settings: Settings, req: dict[str, Any], reviewer: str) -> None:
    """Review sent a request with no engineer named back to Build (D167): it goes to who built it before (who
    accepted Verify or Build, else the starter), never to the reviewer. With nobody fit, it waits to be named."""
    everyone, _error = _everyone(settings, req["domain"])
    names = {p["name"] for p in _choices(req, "build", everyone)} - {reviewer, "anonymous"}
    accepted = req.get("accepted") or {}
    for name in (*((accepted.get(f) or {}).get("by") for f in ("test-record", "build")), req.get("created_by")):
        if name in names:
            _hand_over(req, "build", name, reviewer)
            return


# Stages where "Use this suggestion" on a setting change is made by PRISM at once (D168).
FIX_STAGES = ("build", "verify", "review")


def _model_of(req: dict[str, Any]) -> str:
    return (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")


def _use(settings: Settings, req: dict[str, Any], flags: list[dict[str, Any]], who: str) -> None:
    """Use the agent's suggestion on each flag (D168). A setting change PRISM can make itself is made now, with no
    agent and no rebuild; every other suggestion is queued as a change, to go to Build in one rebuild."""
    direct = [f for f in flags if f.get("fix") and req["stage"] in FIX_STAGES]
    for f in flags:
        if f in direct:
            continue
        f.update(resolved_by=who, resolution=f"Change: {f['suggestion']}", resolved_time=_now(), change=f["suggestion"])
        _event(req, who, "person", "change_queued", f"{f['id']}: {f['suggestion']}")
    if not direct:
        return
    model = _model_of(req)
    unseen = _take_in(settings, req, who)  # a person's edit that no review has looked at yet
    done = _apply_fixes(settings, req, model, direct, who)
    for f, (ok, said) in zip(direct, done, strict=True):
        f.pop("change", None)
        if ok:
            f.pop("fix_error", None)
            f.update(resolved_by=who, resolution=f"Done by PRISM: {said}", resolved_time=_now())
        else:  # stays open; using the suggestion again queues it for Build like any other change
            f.pop("fix", None)
            f.update(resolved_by=None, resolution=None, resolved_time=None, fix_error=said)
    if not any(ok for ok, _ in done):
        return
    _with_current(settings, req)
    if req.get("build"):
        spec = modelling.load_model(settings, req["domain"], model)[0]
        req["build"] = {**req["build"], "yaml": modelling.dump_model(spec)}
        _attach_report(settings, req, req["build"], _plan_checks(settings, req))
        _write_file(settings, req, "build", request_delivery.build_markdown(settings, req, req["build"]), "agent",
                    "agent", f"PRISM made the setting changes {who} picked")
    if req.get("review_base") and req.get("build") and not unseen:
        old = req["review_base"]
        req["review_base"] = req["build"]["yaml"]  # a setting change is not a new point to review
        if (req.get("build_review") or {}).get("yaml") == old:
            req["build_review"]["yaml"] = req["review_base"]
    if req["stage"] in ("verify", "review"):
        _verify_turn(settings, req)  # the checks run again on the changed model


def use_suggestion(settings: Settings, domain: str, req_id: str, flag_id: str | None = None,
                   actor: str | None = None) -> dict[str, Any]:
    """Use the agent's suggestion on one flag, or on every open flag of the stage when flag_id is None (Use all
    suggestions, D168)."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _reviewer_only(req, who)
        if flag_id is None:
            flags = [f for f in _stage_flags(req, req["stage"]) if f.get("suggestion") and not f.get("resolved_by")]
            if not flags:
                raise RequestError("No open flag here has a suggestion to use.")
        else:
            flag = next((f for f in req["flags"] if f["id"] == flag_id), None)
            if flag is None:
                raise catalog.NotFound(f"flag {flag_id} not found")
            _need_stage(req, flag.get("stage", "spec"))
            if not flag.get("suggestion"):
                raise RequestError(f"{flag_id} has no suggestion to use. Write what to change instead.")
            if flag.get("resolved_by"):
                raise RequestError(f"{flag_id} is already decided. Press Undo first to change the decision.")
            flags = [flag]
        if req["stage"] not in REDRAFT_STAGES + ("build", "verify", "review"):
            raise RequestError("Suggestions are used from Spec to Review; at this stage send it back with a note.")
        _use(settings, req, flags, who)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def reopen_spec(settings: Settings, domain: str, req_id: str, note: str, actor: str | None = None, *,
                llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Plan, Build or Verify: a fix would change what was agreed (a business rule, an expected number), so the
    engineer asks for a spec change (D165). The request goes back to Spec with the note, named to the person who
    accepted the spec; the agent redrafts spec.md with the note. The engineer stays named for the build, so
    accepting the new spec hands it straight back."""
    who = _actor(actor)
    note = _clean_text(note, 4000, "The note")
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, *ENGINEER_STAGES)
        _owner_only(req, who)
        if "spec" not in _steps(req):  # a Minor fix or Emergency has no spec: changing what was agreed makes it a Change
            _event(req, who, "person", "spec_change_asked", note)
            req["messages"].append({"id": len(req["messages"]) + 1, "role": "person", "author": who, "time": _now(),
                                    "text": note, "kind": "review_note"})
            _move_up(req, who, f"the engineer asked to change what was agreed ({note[:200]}).")
            _save(settings, req)
            return get_request(settings, domain, req_id)
        accepted_by = (req.get("accepted", {}).get("spec") or {}).get("by")
        steward = _assignee(req, "spec") or accepted_by
        req["messages"].append({"id": len(req["messages"]) + 1, "role": "person", "author": who, "time": _now(),
                                "text": note, "kind": "review_note"})
        _ai_outcome(settings, req, req["stage"], "sent back", who)
        _event(req, who, "person", "spec_change_asked", note)
        _mark_edited(settings, req)  # accepting the new plan starts an agent build, which asks first (D207)
        req.pop("queued_fixes", None)  # fixes were for the old spec
        _stage(req, "spec", who, "person")
        everyone, _error = _everyone(settings, req["domain"])
        person = next((p for p in everyone if p["name"] == steward), None)
        if person and _cannot_take(req, "spec", person) is None:
            _hand_over(req, "spec", steward, who)
        _spec_turn(settings, req, llm, note)
        _save(settings, req)
    activity.record(settings, "request_spec_change", who, f"{req_id} back to Spec: {note[:120]}", domain=domain,
                    request=req_id)
    return get_request(settings, domain, req_id)


def _carry_confirmations(settings: Settings, req: dict[str, Any]) -> None:
    """Before a rebuild: a person's confirmation of a line only a person can check (a schedule, another system)
    still stands, since the plan line has not changed; a confirmation of a machine line is dropped because the
    machine checks the new build."""
    people = {c["id"] for c in _plan_checks(settings, req) if c["how"] == "person"}
    kept = {k: {**v, "carried": True} for k, v in (req.get("confirmed") or {}).items() if k in people}
    if kept:
        req["confirmed"] = kept
    else:
        req.pop("confirmed", None)


def reopen_flag(settings: Settings, domain: str, req_id: str, flag_id: str, actor: str | None = None
                ) -> dict[str, Any]:
    """Undo a decision on a flag of the current stage (a decision of an earlier stage went with its accepted file)."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        flag = next((f for f in req["flags"] if f["id"] == flag_id), None)
        if flag is None:
            raise catalog.NotFound(f"flag {flag_id} not found")
        _reviewer_only(req, who)
        if flag.get("stage", "spec") != req["stage"]:
            raise RequestError(f"{flag_id} was decided at an earlier stage, and that file is accepted. To change "
                               "it, send the request back with a note")
        if not flag.get("resolved_by"):
            raise RequestError(f"{flag_id} is not decided")
        was = flag.get("resolution")
        q = next((q for q in req["questions"] if q["id"] == flag.get("key")), None) \
            if flag["kind"] == "open_question" else None
        if q and q.get("answer") == was and q.get("answered_by") == flag.get("resolved_by"):
            q.update(answer=None, answered_by=None, time=None)  # the answer came from this flag
        flag.update(resolved_by=None, resolution=None, resolved_time=None)
        flag.pop("change", None)
        if flag.pop("closed", None) and not flag.get("key") and req.get("build_review"):  # the finding stands again
            req["build_review"]["findings"] = [*(req["build_review"].get("findings") or []), {
                "severity": flag["severity"], "text": flag["text"], "by": "agent",
                **({"suggestion": flag["suggestion"]} if flag.get("suggestion") else {})}]
        _event(req, who, "person", "flag_reopened", f"{flag_id}: undid \"{was}\"")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def resolve_flag(settings: Settings, domain: str, req_id: str, flag_id: str, resolution: str,
                 actor: str | None = None, change: bool = False) -> dict[str, Any]:
    """Decide a flag. change=True queues the words as a change instead of acting at once: send_back sends every
    queued change together, to the agent for one redraft (Spec, Plan) or to Build for one rebuild."""
    who = _actor(actor)
    resolution = _clean_text(resolution, 2000, "The resolution")
    with _lock:
        req = _load(settings, domain, req_id)
        flag = next((f for f in req["flags"] if f["id"] == flag_id), None)
        if flag is None:
            raise catalog.NotFound(f"flag {flag_id} not found")
        _need_stage(req, flag.get("stage", "spec"))
        _reviewer_only(req, who)
        if change:
            if req["stage"] not in REDRAFT_STAGES + ("build", "verify", "review"):
                raise RequestError("changes are queued from Spec to Review; at this stage send it back with a note")
            flag.update(resolved_by=who, resolution=f"Change: {resolution}", resolved_time=_now(), change=resolution)
            _event(req, who, "person", "change_queued", f"{flag_id}: {resolution}")
        else:
            if flag["severity"] == "high" and flag["kind"] in OVERRIDE_KINDS:
                resolution = _override_reason(flag, resolution)
            if flag["kind"] == "target_mismatch":
                req["target_kept"] = True
            flag.pop("change", None)
            flag.update(resolved_by=who, resolution=resolution, resolved_time=_now())
            _event(req, who, "person", "flag_resolved", f"{flag_id}: {resolution}")
            q = next((q for q in req["questions"] if q["id"] == flag.get("key")), None) \
                if flag["kind"] == "open_question" else None
            if q and not q.get("answer") and resolution not in request_agent.KEPT:  # the answer goes to the question
                q.update(answer=resolution, answered_by=who, time=_now())
        _save(settings, req)
    return get_request(settings, domain, req_id)


# A high finding about the built model, or a request aimed at the wrong model, is not cleared with one click: the
# person writes why it is safe to go on, and the approver sees every override beside the approve button.
OVERRIDE_KINDS = {"review_finding", "target_mismatch"}
MIN_OVERRIDE_CHARS = 12
_NOT_A_REASON = re.compile(r"^(ok(ay)?|yes|fine|agreed?|approved?|kept the draft's choice|kept as it is|keep( it)?( as it is)?|accept(ed)?|"
                           r"lgtm|done|n/?a)[.! ]*$", re.I)


def _override_reason(flag: dict[str, Any], text: str) -> str:
    reason = re.sub(r"^override:\s*", "", text.strip(), flags=re.I)
    if len(reason) < MIN_OVERRIDE_CHARS or _NOT_A_REASON.match(reason):
        what = "queue a change for the rebuild" if flag["kind"] == "review_finding" else "build a new model instead"
        raise RequestError(f"{flag['id']} is a high finding: write why it is safe to go on anyway (at least "
                           f"{MIN_OVERRIDE_CHARS} characters), or {what}.")
    return f"Override: {reason}"


def overrides(req: dict[str, Any]) -> list[dict[str, Any]]:
    """High findings a person chose to go past, with their reason, for the approver and the evidence."""
    flags = [f for f in req.get("flags", []) if (f.get("resolution") or "").startswith("Override: ")]
    review = {_flag_key(f) for f in flags if f.get("stage") == "review"}
    # A Build decision carried to Review is one override, named once by its Review flag (D168).
    flags = [f for f in flags if f.get("stage") == "review" or _flag_key(f) not in review]
    return [{"id": f["id"], "text": f["text"], "by": f["resolved_by"], "reason": f["resolution"][len("Override: "):]}
            for f in flags]


def build_new_model(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
                    llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Turn a change request into a request for a new model (the target_mismatch flag's way out). Before Build only:
    the spec is redrafted for the new model, so the plan is drawn for it."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "capture", "intent_review", "spec")
        if not req.get("model"):
            raise RequestError(f"{req_id} already builds a new model")
        hint = req.get("target_hint") or {}
        was = req["model"]
        req["model"] = None
        req["layer"] = hint.get("layer") or req.get("layer") or "base"
        req["model_name"] = request_delivery.unique_name(settings, domain, hint.get("model_name")
                                                         or request_agent._slug(req["title"]))
        req.pop("target_hint", None)
        req["flags"] = [f for f in req["flags"] if f["kind"] != "target_mismatch"]
        _event(req, who, "person", "target_changed",
               f"builds a new {req['layer']} model {req['model_name']} instead of changing {was}")
        if req["stage"] == "spec":
            _spec_turn(settings, req, llm, f"Build a new {req['layer']} model {req['model_name']} instead of "
                                           f"changing {was}.")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def _model_draft(settings: Settings, req: dict[str, Any]) -> dict[str, Any] | None:
    """The model draft this request built, if it is still an unpublished draft."""
    model = req.get("built_model") or ((req.get("build") or {}).get("model") if req.get("build") else None)
    if not model:
        return None
    try:
        _, status = modelling.load_model(settings, req["domain"], model)
    except Exception:  # noqa: BLE001 - nothing left to keep or remove
        return None
    return {"model": model, "new": not req.get("model")} if status == "draft" else None


def delete_plan(settings: Settings, domain: str, req_id: str) -> dict[str, Any]:
    """What deleting a request removes and keeps, said plainly, for the confirm box. A Live request is the record
    of what was published, so it is archived instead of deleted."""
    req = _load(settings, domain, req_id)
    if req["stage"] == "live":
        return {"id": req_id, "stage": "live", "allowed": False, "model_draft": None, "removes": [], "keeps": [],
                "reason": f"{req_id} is live. Its files are the record of what was published, so it cannot be "
                          "deleted. Archive it to hide it from the list. The files stay."}
    files = [f"{name}.md" for name in FILES if req["files"].get(name)]
    removes = [f"The request {req_id}, its conversation and its timeline.",
               f"Its files: {', '.join(files)}." if files else "It has no files yet."]
    draft = _model_draft(settings, req)
    keeps = ["Published models and anything already in a domain repo.",
             "A line in the Activity log that says who deleted it."]
    if draft:
        keeps.insert(0, f"The model draft {draft['model']}, unless you choose to remove it.")
    return {"id": req_id, "stage": req["stage"], "allowed": True, "reason": None, "model_draft": draft,
            "removes": removes, "keeps": keeps}


def delete_request(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
                   model_draft: str = "keep") -> dict[str, Any]:
    """Delete a request that is not Live. model_draft="remove" also drops the unpublished model draft it built (a
    new model goes; a changed model goes back to its published version)."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        if req["stage"] == "live":
            raise RequestError(f"{req_id} is live, so it cannot be deleted. Archive it instead; its files stay as "
                               "the record of what was published.")
        draft = _model_draft(settings, req) if model_draft == "remove" else None
        if draft:
            modelling.discard_draft(settings, domain, draft["model"])
        shutil.rmtree(_dir(settings, domain, req_id))
        of = (req.get("rollback") or {}).get("of")
        if of and _dir(settings, domain, of).exists():
            original = _load(settings, domain, of)
            if original.get("rolled_back_by") == req_id:
                original.pop("rolled_back_by")
                _event(original, who, "person", "rollback_deleted", f"{req_id} was deleted, so this request can be "
                                                                    "rolled back again")
                _save(settings, original)
    activity.record(settings, "request_deleted", who,
                    f"deleted {req_id} at {STAGE_TITLES[req['stage']]}"
                    + (f" and removed the model draft {draft['model']}" if draft else ""),
                    domain=domain, request=req_id)
    return {"id": req_id, "deleted": True, "model_draft_removed": bool(draft)}


ROLLBACK_PLAN = """# Plan: roll back {model} to version {to}

## Approach
Restore the spec of version {to} exactly, as it was published. Nothing is redrafted by the agent.

## Checks
| Line | What we check | How | Check |
|---|---|---|---|
| A1 | No two rows share the key | test | key_unique |
| A2 | Every row has a key | test | key_not_null |
| A3 | The build report shows the logic going back to version {to} | person | Read What this build changed |
"""


def rollback_plan(settings: Settings, domain: str, req_id: str) -> dict[str, Any]:
    """Whether a Live request can be rolled back, and to which version: the one before it was published."""
    req = _load(settings, domain, req_id)
    live = req.get("live") or {}
    model, to = live.get("model"), live.get("previous_version")
    out = {"id": req_id, "model": model, "from_version": live.get("version"), "to_version": to, "allowed": False,
           "reason": None}
    if req["stage"] != "live":
        out["reason"] = "Only a Live request can be rolled back."
    elif req.get("rolled_back_by"):
        out["reason"] = f"{req['rolled_back_by']} already rolls this request back."
    elif to is None:
        out["reason"] = ("This request made a new model, so there is no earlier version. To take the model away, "
                         "delete it on the Models page.")
    elif modelling.model_version_spec(settings, domain, model, to) is None:
        out["reason"] = (f"PRISM did not keep version {to} of {model}; it was published before versions were kept. "
                         "Start a change request instead and describe the old logic.")
    else:
        try:
            now = modelling.load_model(settings, domain, model, prefer_draft=False)[0].spec_version
        except catalog.NotFound:
            now = None
        busy = open_request_for(settings, domain, model)
        if now != live.get("version"):
            out["reason"] = (f"{model} is now at version {now}, later than this request's version "
                             f"{live.get('version')}. Roll back from the latest request instead.")
        elif busy is not None:
            out["reason"] = f"{busy['id']} is changing {model} now. Finish or delete it first."
        else:
            out["allowed"] = True
    return out


def rollback_request(settings: Settings, domain: str, req_id: str, reason: str, actor: str | None = None
                     ) -> dict[str, Any]:
    """Start a new request that puts back the spec this Live request replaced. It goes through Build, Verify and
    Review like any request, and someone who did not start it approves it; the original request stays as it is."""
    who = _actor(actor)
    reason = (reason or "").strip()
    if len(reason) < 8:
        raise RequestError("Write why it is rolled back, in a few words.")
    reason = _clean_text(reason, MAX_MESSAGE_CHARS, "The reason")
    with _lock:
        plan = rollback_plan(settings, domain, req_id)
        if not plan["allowed"]:
            raise RequestError(plan["reason"])
        model, to, frm = plan["model"], plan["to_version"], plan["from_version"]
        old = modelling.model_version_spec(settings, domain, model, to)
        _may_raise(settings, domain, old.layer, who)
        original = _load(settings, domain, req_id)
        new_id = _next_id(settings, domain)
        now = _now()
        req: dict[str, Any] = {
            "id": new_id, "domain": domain, "title": f"Roll back {model} to version {to}", "title_from": "agent",
            "stage": "build", "created": now, "created_by": who, "model": model, "model_name": model,
            "layer": old.layer, "layer_set": old.layer, "inputs": [i.ref for i in old.inputs], "messages": [],
            "sources": [], "questions": [], "assumptions": [], "files": {}, "accepted": {}, "flags": [],
            "timeline": [], "stage_entered": {s: now for s in ("capture", "intent_review", "spec", "plan", "build")},
            "rollback": {"of": req_id, "model": model, "from_version": frm, "to_version": to, "reason": reason},
        }
        _event(req, who, "person", "created", f"roll back of {req_id}: {model} version {frm} back to {to}")
        req["messages"].append({"id": 1, "role": "person", "author": who, "time": now, "text": reason})
        files = {
            "intent": (f"# Intent: roll back {model}\n\n## What and why\n{reason}\n\n## Outcome\n{model} works as "
                       f"it did at version {to}, before {req_id} changed it.\n"),
            "spec": (f"# Spec: roll back {model} to version {to}\n\nPut back the spec of version {to} exactly. "
                     f"{req_id} published version {frm}; this request publishes the old logic as a new version.\n\n"
                     "## Acceptance\n| Line | Given | When | Then |\n|---|---|---|---|\n"
                     f"| A1 | {model} at version {to} | it runs | no two rows share the key |\n"
                     f"| A2 | {model} at version {to} | it runs | every row has a key |\n"
                     f"| A3 | the build report | a person reads it | the logic goes back to version {to} |\n"),
            "plan": ROLLBACK_PLAN.format(model=model, to=to),
        }
        for name, text in files.items():
            _write_file(settings, req, name, text, "agent", "agent", f"roll back of {req_id}")
            req["accepted"][name] = {"by": who, "time": now, "version": 1, "self_accepted": True}
        data = old.model_dump(exclude_none=True)
        try:
            with asset_locks.for_request(req):  # the roll back is its own request, with its own lock (D171)
                modelling.save_model(settings, domain, data)
        except (modelling.ModelError, ValueError) as exc:
            raise RequestError(f"Version {to} could not be restored: {exc}") from exc
        except asset_locks.LockError as exc:
            raise RequestError(str(exc)) from exc
        result = modelling.preview(settings, domain, data, limit=1)
        build = {"ok": bool(result.get("ok")), "model": model, "drafter": None, "time": now, "ai_down": None,
                 "changes": [], "error": None if result.get("ok") else (result.get("error") or "it does not build"),
                 "notice": f"Version {to} of {model} is restored exactly. Nothing was redrafted.",
                 "yaml": modelling.dump_model(modelling.load_model(settings, domain, model)[0])}
        _attach_report(settings, req, build, _plan_checks(settings, req))
        req["build"] = build
        _write_file(settings, req, "build", request_delivery.build_markdown(settings, req, build), "agent", "agent",
                    f"restored version {to}")
        _agent_says(req, f"I put back version {to} of {model} as a draft. build.md shows what goes back. Mark the "
                         "build ready to verify it. Someone who did not start this roll back approves it.", None, None)
        _save(settings, req)
        original["rolled_back_by"] = new_id
        _event(original, who, "person", "rollback_started", f"{new_id} rolls {model} back to version {to}: {reason}")
        _save(settings, original)
    activity.record(settings, "request_created", who, f"Request {new_id}: roll back of {req_id}", domain=domain,
                    request=new_id)
    return get_request(settings, domain, new_id)


def assign(settings: Settings, domain: str, req_id: str, user: str, actor: str | None = None, *,
           stage: str | None = None) -> dict[str, Any]:
    """Change who the current hand-off stage is with (D152). An empty user names no one."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        stage = stage or _current_step(req)
        if stage not in ASSIGNED_STAGES and stage != RELEASE:
            raise RequestError("A person is not named here: only Intent review, Spec, the build stages and Review "
                               "are handed to someone.")
        if stage != _current_step(req):
            raise RequestError(f"The request is at {STEP_TITLES[_current_step(req)]}. Change who a stage is with "
                               "while the request is at that stage.")
        if stage == RELEASE and not (user or "").strip():
            raise RequestError("Name an engineer: someone must make it live.")
        everyone, _error = _everyone(settings, req["domain"])
        why = _reassign_refusal(req, who, {p["name"]: p["role"] for p in everyone})
        if why:
            raise RequestError(why)
        if stage in ENGINEER_STAGES and not (user or "").strip() and req.get("assignees"):
            raise RequestError("Name an engineer: the build cannot be left with no one (D167).")
        name = _next_assignee(settings, req, stage, user or "")
        _hand_over(req, stage, name, who)
        _save(settings, req)
    activity.record(settings, "request_assigned", who,
                    f"{req_id} {STEP_TITLES[stage]} is now with {name or 'anyone allowed'}", domain=domain,
                    request=req_id)
    return get_request(settings, domain, req_id)


def late_review(settings: Settings, domain: str, req_id: str, note: str, actor: str | None = None
                ) -> dict[str, Any]:
    """An Emergency went live without Review; a lead reviews it afterwards, by the due date (D170). Someone who
    built it cannot."""
    who = _actor(actor)
    note = _clean_text(note, 4000, "The note")
    with _lock:
        req = _load(settings, domain, req_id)
        late = req.get("late_review")
        if req["stage"] != "live" or not late:
            raise RequestError("Only an emergency fix that went live waits for a late review.")
        if late.get("done"):
            raise RequestError(f"{late['done']['by']} already reviewed it.")
        if who in authors(req):
            raise RequestError(f"{_wrote_or_built(req, who)}, so someone else reviews it.")
        why = _role_refusal(req, "late_review", who)
        if why:
            raise RequestError(why)
        late["done"] = {"by": who, "time": _now(), "note": note, "late": _now() > late["due"]}
        _event(req, who, "person", "late_review", f"reviewed the emergency fix after it went live: {note}")
        _save(settings, req)
    activity.record(settings, "request_accepted", who, f"Reviewed emergency fix {req_id}", domain=domain,
                    request=req_id)
    return get_request(settings, domain, req_id)


def withdraw_approval(settings: Settings, domain: str, req_id: str, note: str, actor: str | None = None
                      ) -> dict[str, Any]:
    """Take back a Review approval before the request goes live (D169): the engineer found something wrong, the
    draft changed, or Make it live failed. The request is back at Review with the approver, who can approve again
    or send it back to Build."""
    who = _actor(actor)
    note = _clean_text(note, 4000, "The note")
    with _lock:
        req = _load(settings, domain, req_id)
        if not _releasing(req):
            raise RequestError("This request is not waiting to be made live, so there is no approval to take back.")
        approver = req["approved"]["by"]
        release = _assignee(req)
        roles = (req.get("people") or {}).get(who) or []
        admin = "admin" in roles or (req.get("people") is None and (people.find(settings, who) or {}).get("role")
                                     == "admin")
        if who not in (approver, release) and not admin:
            raise RequestError(f"Only {release}, {approver} who approved it, or a platform admin can take back the "
                               "approval.")
        req.pop("approved")
        (req.get("assignees") or {}).pop(RELEASE, None)
        req["accepted"].pop("review", None)
        req.setdefault("assignees", {})["review"] = {"user": approver, "by": who, "time": _now()}
        _event(req, who, "person", "approval_withdrawn", f"took back {approver}'s approval: {note}")
        req["messages"].append({"id": len(req["messages"]) + 1, "role": "person", "author": who, "time": _now(),
                                "text": note, "kind": "review_note"})
        _save(settings, req)
    activity.record(settings, "request_assigned", who, f"Took back the approval of {req_id}", domain=domain,
                    request=req_id)
    return get_request(settings, domain, req_id)


def archive_request(settings: Settings, domain: str, req_id: str, actor: str | None = None) -> dict[str, Any]:
    """Hide a request from the list and keep every file: the way to tidy up a Live request."""
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        req["archived"] = {"by": who, "time": _now()}
        _event(req, who, "person", "archived", "archived; the files stay")
        _save(settings, req)
    activity.record(settings, "request_archived", who, f"archived {req_id}", domain=domain, request=req_id)
    return get_request(settings, domain, req_id)


def open_count(settings: Settings, domain: str) -> int:
    """Requests not yet live, for the side menu."""
    root = _root(settings, domain)
    if not root.exists():
        return 0
    count = 0
    for path in root.glob("REQ-*/request.json"):
        try:
            count += json.loads(path.read_text(encoding="utf-8")).get("stage") != "live"
        except (OSError, ValueError):
            continue
    return count


# Asset locks (D171) ----------------------------------------------------------------------------------------------

def _lock_model(settings: Settings, req: dict[str, Any], engineer: str | None, who: str) -> None:
    """The request reaches the engineer's steps: its model is locked to the engineer until it is live or dropped."""
    model = req.get("model")
    if not model or not engineer:
        return
    try:
        asset_locks.take_for_request(settings, req["domain"], model, req["id"], engineer, who)
    except asset_locks.LockError as exc:
        raise RequestError(str(exc)) from exc


def _sync_locks(settings: Settings, domain: str, req_id: str) -> None:
    """After a request action, even one that failed: a request holds its model's lock only from Plan (Build for a
    light type) until it is live, archived or deleted, only on the models it still works on, and the lock follows
    its engineer (none named: no owner)."""
    path = _dir(settings, domain, req_id) / "request.json"
    with _lock:
        req = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if req is None:
        asset_locks.sync_request(settings, req_id, models=set(), engineer=None, holds=False,
                                 why="the request was deleted")
        return
    stage = req.get("stage")
    holds = stage in (*ENGINEER_STAGES, "review") and not req.get("archived")
    why = "the request is live" if stage == "live" else "the request was archived" if req.get("archived") else \
        "the request went back before Plan"
    engineer = ((req.get("assignees") or {}).get("engineer") or {}).get("user")
    asset_locks.sync_request(settings, req_id, models=asset_locks.request_models(req), engineer=engineer,
                             holds=holds, why=why)


# What PRISM is doing on each request right now (D172): one action at a time per request. Kept in memory only, so a
# server restart (which stops the work) also clears it.
_working: dict[tuple[str, str], dict[str, Any]] = {}
_working_guard = threading.Lock()
WORKING_LABELS = {
    "send_message": "Reading your message and updating the request",
    "answer_question": "Reading your answer and updating the request",
    "submit_intent": "Sending the intent for review",
    "accept": "Accepting this stage and starting the next one",
    "draft_stage": "Writing the next file",
    "write_examples": "Writing example rows",
    "refresh_report": "Comparing the saved model and running its tests",
    "use_saved_model": "Taking in the saved model and running its tests",
    "suggest_check": "Suggesting a check",
    "automate_check": "Running the check",
    "fix_plan": "Working out a fix",
    "apply_fix": "Applying the fix",
    "rerun_verify": "Running Verify again",
    "send_back": "Sending the changes back and building again",
    "use_suggestion": "Using the suggestion",
    "reopen_spec": "Sending the request back to Spec",
    "build_new_model": "Building the new model",
    "delete_request": "Deleting the request",
    "open_pull_request": "Opening the pull request",
}


def working_on(domain: str, req_id: str) -> dict[str, Any] | None:
    """The action running on this request now (what, who started it and when), or None. An action reading its own
    request back at the end sees None: its answer is the state after the work."""
    with _working_guard:
        w = _working.get((domain, req_id))
        if not w or w["thread"] == threading.get_ident():
            return None
        return {k: w[k] for k in ("action", "label", "by", "since")}


def _busy_text(w: dict[str, Any]) -> str:
    return (f"PRISM is still working on this request: {w['label'].lower()} (started by {w['by']} at {w['since']} "
            "UTC). Please wait for it to finish. The page shows the new state when it is done.")


def _start_work(domain: str, req_id: str, action: str, who: str) -> None:
    """Mark the request as busy, or refuse at once if another action runs on it. Before this, a second click on a
    page that still showed the old state waited for the first action and then ran on a state nobody had seen."""
    me = threading.get_ident()
    with _working_guard:
        w = _working.get((domain, req_id))
        if w and w["thread"] != me:
            raise RequestError(_busy_text(w))
        if w:
            w["depth"] += 1  # an action that calls another request action on the same request
            return
        _working[(domain, req_id)] = {"action": action, "label": WORKING_LABELS.get(action, "Working on this request"),
                                      "by": who, "since": _now(), "thread": me, "depth": 1}


def _end_work(domain: str, req_id: str) -> None:
    with _working_guard:
        w = _working.get((domain, req_id))
        if w and w["thread"] == threading.get_ident():
            w["depth"] -= 1
            if w["depth"] <= 0:
                del _working[(domain, req_id)]


def _in_request_scope(fn):
    """Run a request action as the request: model changes it makes are the request's own, under its lock (D171).
    Only one action runs on a request at a time; the request shows it as `working` while it runs (D172)."""
    signature = inspect.signature(fn)

    @functools.wraps(fn)
    def wrapper(settings: Settings, domain: str, req_id: str, *args: Any, **kwargs: Any) -> Any:
        try:
            req = json.loads((_dir(settings, domain, req_id) / "request.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, catalog.NotFound):
            return fn(settings, domain, req_id, *args, **kwargs)  # it raises the usual "not found"
        try:
            actor = signature.bind_partial(settings, domain, req_id, *args, **kwargs).arguments.get("actor")
        except TypeError:
            actor = None  # the call itself is wrong and fails below with Python's own message
        _start_work(domain, req_id, fn.__name__, _actor(actor if isinstance(actor, str) else None))
        try:
            with asset_locks.for_request({**req, "id": req_id}):
                return fn(settings, domain, req_id, *args, **kwargs)
        finally:
            try:
                _sync_locks(settings, domain, req_id)
            finally:
                _end_work(domain, req_id)
    return wrapper


for _name in ("send_message", "answer_question", "add_source", "edit_file", "submit_intent", "accept",
              "open_pull_request", "draft_stage", "write_examples", "refresh_report", "use_saved_model",
              "confirm_check", "read_example",
              "suggest_check", "automate_check", "manual_check", "fix_plan", "apply_fix", "unqueue_fix",
              "rerun_verify", "send_back", "use_suggestion", "reopen_spec", "reopen_flag", "resolve_flag",
              "build_new_model", "delete_request", "assign", "late_review", "withdraw_approval",
              "archive_request"):
    globals()[_name] = _in_request_scope(globals()[_name])
