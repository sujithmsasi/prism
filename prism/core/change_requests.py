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

import json
import re
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prism.core import activity, catalog, llm as llm_mod, request_agent, work_items
from prism.core.config import Settings

STAGES = ("capture", "intent_review", "spec", "plan", "build", "verify", "review", "live")
STAGE_TITLES = {"capture": "Capture", "intent_review": "Intent review", "spec": "Spec", "plan": "Plan",
                "build": "Build", "verify": "Verify", "review": "Review and evidence", "live": "Live"}
BUILT = ("capture", "intent_review", "spec")
FILES = ("intent", "spec")
ID = re.compile(r"^REQ-\d{1,6}$")
MAX_SOURCE_CHARS = 200_000
MAX_MESSAGE_CHARS = 20_000
UPLOAD_SUFFIXES = (".md", ".txt", ".markdown")
_lock = threading.RLock()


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
    return json.loads(path.read_text(encoding="utf-8"))


def _save(settings: Settings, req: dict[str, Any]) -> None:
    req["updated"] = _now()
    folder = _dir(settings, req["domain"], req["id"])
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "request.json.tmp"
    tmp.write_text(json.dumps({k: v for k, v in req.items() if k != "current"}, indent=1), encoding="utf-8",
                   newline="\n")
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


def _read_file(settings: Settings, req: dict[str, Any], name: str, version: int | None = None) -> str | None:
    versions = req["files"].get(name) or []
    if not versions:
        return None
    meta = versions[-1] if version is None else next((v for v in versions if v["version"] == version), None)
    if meta is None:
        raise catalog.NotFound(f"{name}.md version {version} not found")
    return (_dir(settings, req["domain"], req["id"]) / f"{name}.v{meta['version']}.md").read_text(encoding="utf-8")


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
    if not req.get("model"):
        req["model_name"] = turn["model_name"]
    req["inputs"] = turn["inputs"]
    if turn.get("title") and req.get("title_from") == "agent":
        req["title"] = turn["title"]
    req["drafter"] = turn["drafter"]
    if turn["intent"] is not None:
        _write_file(settings, req, "intent", turn["intent"], "agent", "agent",
                    "drafted by the request agent", turn["drafter"])
    req["messages"].append({"id": len(req["messages"]) + 1, "role": "agent", "author": "agent", "time": _now(),
                            "text": turn["reply"], "notice": turn["notice"], "drafter": turn["drafter"]})


def _spec_turn(settings: Settings, req: dict[str, Any], llm: llm_mod.LLMSettings | None, note: str | None = None
               ) -> None:
    _with_current(settings, req)
    out = request_agent.draft_spec(settings, _llm(settings, llm), req, note)
    _write_file(settings, req, "spec", out["spec"], "agent", "agent",
                "redrafted with the reviewer's note" if note else "drafted from the accepted intent", out["drafter"])
    old = {f["kind"]: f for f in req.get("flags", []) if f.get("resolved_by")}
    flags = request_agent.flags(settings, req) + out["concerns"]
    req["flags"] = []
    for i, f in enumerate(flags, 1):
        kept = old.get(f["kind"]) if f["kind"] != "agent_concern" else None
        req["flags"].append({**f, "id": f"F{i}", "resolved_by": kept and kept["resolved_by"],
                             "resolution": kept and kept["resolution"], "resolved_time": kept and kept["resolved_time"]})
    req["messages"].append({"id": len(req["messages"]) + 1, "role": "agent", "author": "agent", "time": _now(),
                            "drafter": out["drafter"], "notice": out["notice"],
                            "text": f"I drafted spec.md from the accepted intent. {len(req['flags'])} flag"
                                    f"{'' if len(req['flags']) == 1 else 's'} need a reviewer's decision before "
                                    "it can be accepted." if req["flags"] else
                                    "I drafted spec.md from the accepted intent. Nothing needs a decision."})


# Public functions ----------------------------------------------------------------------------------

def create_request(settings: Settings, domain: str, text: str, actor: str | None = None, *,
                   model: str | None = None, story: str | None = None, layer: str | None = None,
                   llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    catalog.load_domain(settings, domain)
    if model:
        from prism.core import modelling

        modelling.load_model(settings, domain, model)  # NotFound for an unknown model
    if layer is not None and layer not in request_agent.LAYERS:
        raise RequestError(f"layer must be one of {', '.join(request_agent.LAYERS)}")
    who = _actor(actor)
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
            "inputs": [], "messages": [], "sources": [], "questions": [], "assumptions": [], "files": {},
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
        if model and req.get("model") != model:
            continue
        out.append({
            "id": req["id"], "title": req["title"], "stage": req["stage"], "stage_title": STAGE_TITLES[req["stage"]],
            "created": req["created"], "created_by": req["created_by"], "updated": req.get("updated"),
            "model": req.get("model"), "model_name": req.get("model_name"), "layer": req.get("layer"),
            "open_questions": sum(1 for q in req["questions"] if not q.get("answer")),
            "open_flags": sum(1 for f in req["flags"] if not f.get("resolved_by")),
            "jira": next((s["ref"] for s in req["sources"] if s["kind"] == "jira"), None),
        })
    out.sort(key=lambda r: int(r["id"].split("-")[1]), reverse=True)
    return out


def get_request(settings: Settings, domain: str, req_id: str) -> dict[str, Any]:
    req = _with_current(settings, _load(settings, domain, req_id))
    req["stages"] = [{"id": s, "title": STAGE_TITLES[s], "built": s in BUILT, "entered": req["stage_entered"].get(s)}
                     for s in STAGES]
    req["can_accept"] = _accept_block(req) is None
    req["accept_block"] = _accept_block(req)
    return req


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
        _need_stage(req, *(("capture", "intent_review") if name == "intent" else ("spec",)))
        if (_read_file(settings, req, name) or "").strip() == content.strip():
            raise RequestError(f"{name}.md has no changes")
        _write_file(settings, req, name, content.rstrip() + "\n", who, "person", note.strip() or "edited by a person")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def submit_intent(settings: Settings, domain: str, req_id: str, actor: str | None = None) -> dict[str, Any]:
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "capture")
        if not req["files"].get("intent"):
            raise RequestError("there is no intent.md to submit yet")
        _stage(req, "intent_review", who, "person")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def _accept_block(req: dict[str, Any]) -> str | None:
    if req["stage"] == "intent_review":
        return None
    if req["stage"] == "spec":
        open_flags = [f["id"] for f in req["flags"] if not f.get("resolved_by")]
        if open_flags:
            return f"Clear the open flags first: {', '.join(open_flags)}."
        return None
    if req["stage"] == "capture":
        return "Submit the intent for review first."
    return f"{STAGE_TITLES[req['stage']]} is built in a later slice."


def accept(settings: Settings, domain: str, req_id: str, actor: str | None = None, *,
           llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    who = _actor(actor)
    with _lock:
        req = _load(settings, domain, req_id)
        block = _accept_block(req)
        if block:
            raise RequestError(block)
        name = "intent" if req["stage"] == "intent_review" else "spec"
        version = req["files"][name][-1]["version"]
        self_accepted = who == req["created_by"]
        req["accepted"][name] = {"by": who, "time": _now(), "version": version, "self_accepted": self_accepted}
        _event(req, who, "person", "accepted", f"accepted {name}.md version {version}"
               + (" (self-accept: the originator accepted their own request)" if self_accepted else ""))
        if name == "intent":
            _stage(req, "spec", who, "person")
            _spec_turn(settings, req, llm)
        else:
            _stage(req, "plan", who, "person")
        _save(settings, req)
    activity.record(settings, "request_accepted", who, f"Accepted {name}.md of {req_id}", domain=domain,
                    request=req_id)
    return get_request(settings, domain, req_id)


def send_back(settings: Settings, domain: str, req_id: str, note: str, actor: str | None = None, *,
              llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Intent review: back to the originator with a note. Spec: the agent redrafts with the note."""
    who = _actor(actor)
    note = _clean_text(note, 4000, "The note")
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "intent_review", "spec")
        req["messages"].append({"id": len(req["messages"]) + 1, "role": "person", "author": who, "time": _now(),
                                "text": note, "kind": "review_note"})
        if req["stage"] == "intent_review":
            _event(req, who, "person", "sent_back", note)
            _stage(req, "capture", who, "person")
        else:
            _event(req, who, "person", "redraft", note)
            _spec_turn(settings, req, llm, note)
        _save(settings, req)
    return get_request(settings, domain, req_id)


def resolve_flag(settings: Settings, domain: str, req_id: str, flag_id: str, resolution: str,
                 actor: str | None = None) -> dict[str, Any]:
    who = _actor(actor)
    resolution = _clean_text(resolution, 2000, "The resolution")
    with _lock:
        req = _load(settings, domain, req_id)
        _need_stage(req, "spec")
        flag = next((f for f in req["flags"] if f["id"] == flag_id), None)
        if flag is None:
            raise catalog.NotFound(f"flag {flag_id} not found")
        flag.update(resolved_by=who, resolution=resolution, resolved_time=_now())
        _event(req, who, "person", "flag_resolved", f"{flag_id}: {resolution}")
        _save(settings, req)
    return get_request(settings, domain, req_id)


def delete_request(settings: Settings, domain: str, req_id: str) -> dict[str, Any]:
    with _lock:
        _load(settings, domain, req_id)
        shutil.rmtree(_dir(settings, domain, req_id))
    return {"id": req_id, "deleted": True}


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
