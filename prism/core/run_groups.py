"""Run groups (D80, built in D91): small objects a person picks to run together in one execution.

Where they live:
- repo baseline: specs/<domain>/run_groups/<name>.yaml (reviewed like any spec);
- from the UI: warehouse/_prism/run_groups/<domain>/<name>/ with draft.yaml, published.yaml, versions/<n>.yaml,
  versions.jsonl (who published which version) and runs.jsonl (one record per group run).

What core checks (beyond the Pydantic model): every member is an object of the domain, runs in batch (streaming
and AppFlow sources run on their own), is not too large by its size class (D81) and is in no other enabled group.

Running locally: Run group now opens one engine session (Local or Spark) and runs the members one at a time in
their run order, each in its own guard, so one member's failure is that member's only. Every member keeps its own
runs in the ledger (batch ids, counts, checks, saved log); the group run record ties them together with a group
run id and a roll-up status. LUMEN runs the same group in AWS from the published job config (job_bundle), with
max_parallel members at once.
"""

from __future__ import annotations

import json
import logging
import secrets
import shutil
import threading
from contextlib import nullcontext
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from prism.core import asset_locks, catalog, lifecycle, live_model
from prism.core.config import Settings
from prism.core.run_group_spec import RunGroupSpec, run_order, waits_on
from prism.core.spec_io import safe_load

_log = logging.getLogger("prism")
_lock = threading.Lock()
GROUPS_DIR = "run_groups"
MAX_RUNS_SHOWN = 50

# Size classes (D81) are measured by LUMEN later. Until then PRISM estimates from the current rows in the
# datalake, with the class limits from config (runtime.size_classes.<class>.max_target_rows) or these defaults.
DEFAULT_LIMITS = {"small": 5_000_000, "medium": 50_000_000}
# Sources that never run inside a group: streams run continuously and AppFlow runs as its own flow (D79).
STREAMING = {"kafka"}
OK = {"succeeded", "skipped"}
BAD = {"failed", "skipped_dependency", "not_started"}


class RunGroupError(ValueError):
    """The run group cannot be saved, published or run as asked; the message is safe to show."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Store -------------------------------------------------------------------------------------------------------

def _baseline_dir(settings: Settings, domain: str) -> Path:
    return settings.specs / domain / GROUPS_DIR


def _local_dir(settings: Settings, domain: str, name: str | None = None) -> Path:
    base = settings.warehouse / "_prism" / GROUPS_DIR / domain
    return base / name if name else base


def _paths(settings: Settings, domain: str, name: str) -> dict[str, Path]:
    local = _local_dir(settings, domain, name)
    return {"draft": local / "draft.yaml", "published": local / "published.yaml",
            "baseline": _baseline_dir(settings, domain) / f"{name}.yaml", "runs": local / "runs.jsonl",
            "versions": local / "versions.jsonl", "history": local / "versions"}


def dump_group(spec: RunGroupSpec) -> str:
    """Canonical YAML: the text whose digest LUMEN checks. A member without `after` is written as its name."""
    data = spec.model_dump(mode="json", exclude_none=True)
    data["members"] = [m["object"] if not m.get("after") else m for m in data["members"]]
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def _read(path: Path) -> RunGroupSpec:
    return RunGroupSpec.model_validate(safe_load(path.read_text(encoding="utf-8")))


def group_names(settings: Settings, domain: str) -> list[str]:
    names = {p.stem for p in _baseline_dir(settings, domain).glob("*.yaml")}
    local = _local_dir(settings, domain)
    if local.exists():
        names |= {p.name for p in local.iterdir() if (p / "draft.yaml").exists() or (p / "published.yaml").exists()}
    return sorted(n for n in names if catalog._safe_name(n))


def load_group(settings: Settings, domain: str, name: str, *, prefer_draft: bool = True
               ) -> tuple[RunGroupSpec, str]:
    """The group spec and its status: draft (unpublished changes), published (from the UI) or baseline (repo)."""
    if not catalog._safe_name(name):
        raise catalog.NotFound(f"run group {domain}.{name} not found")
    p = _paths(settings, domain, name)
    for status in (["draft"] if prefer_draft else []) + ["published", "baseline"]:
        if p[status].exists():
            return _read(p[status]), status
    raise catalog.NotFound(f"run group {domain}.{name} not found" if prefer_draft
                           else f"run group {domain}.{name} has no published version yet: publish it first")


def live_group(settings: Settings, domain: str, name: str) -> RunGroupSpec:
    """The published version (from the UI, else the repo baseline): what Publish to domain repo sends."""
    return load_group(settings, domain, name, prefer_draft=False)[0]


def _current_groups(settings: Settings, domain: str) -> dict[str, RunGroupSpec]:
    out = {}
    for name in group_names(settings, domain):
        try:
            out[name] = load_group(settings, domain, name)[0]
        except Exception as exc:  # noqa: BLE001 - one unreadable group must not fail the page (D72)
            _log.warning("run group %s.%s skipped: %s", domain, name, exc)
    return out


def membership(settings: Settings, domain: str, *, exclude: str | None = None) -> dict[str, str]:
    """object -> the enabled group it is in (each group as currently edited: its draft, else its live version)."""
    out: dict[str, str] = {}
    for name, spec in _current_groups(settings, domain).items():
        if name == exclude or not spec.enabled:
            continue
        for m in spec.members:
            out.setdefault(m.object, name)
    return out


def group_of(settings: Settings, domain: str, obj: str) -> str | None:
    return membership(settings, domain).get(obj)


def _versions(settings: Settings, domain: str, name: str) -> list[dict[str, Any]]:
    path = _paths(settings, domain, name)["versions"]
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def runs(settings: Settings, domain: str, name: str) -> list[dict[str, Any]]:
    path = _paths(settings, domain, name)["runs"]
    if not path.exists():
        return []
    out = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return sorted(out, key=lambda r: r.get("started", ""), reverse=True)


# Candidates, size classes and checks -------------------------------------------------------------------------

def size_limits(settings: Settings) -> dict[str, int]:
    from prism.core.domain_repos import _config

    classes = ((_config(settings).get("runtime") or {}).get("size_classes") or {})
    out = dict(DEFAULT_LIMITS)
    for name in out:
        value = (classes.get(name) or {}).get("max_target_rows")
        if isinstance(value, int) and value > 0:
            out[name] = value
    return out


def size_class(summary: dict[str, Any], limits: dict[str, int]) -> dict[str, Any]:
    """The object's size class, estimated from its current datalake rows until LUMEN measures it (D81)."""
    if not summary.get("last_run"):
        return {"class": "unknown", "basis": "never run: no measurement yet", "rows": None}
    rows = int(summary.get("datalake_rows") or 0)
    cls = "small" if rows <= limits["small"] else "medium" if rows <= limits["medium"] else "large"
    return {"class": cls, "basis": f"estimated from {rows:,} current rows in the datalake", "rows": rows}


def _duration_minutes(run: dict[str, Any] | None) -> float | None:
    if not run or not run.get("started") or not run.get("finished"):
        return None
    try:
        started = datetime.fromisoformat(str(run["started"]))
        finished = datetime.fromisoformat(str(run["finished"]))
    except ValueError:
        return None
    return max((finished - started).total_seconds() / 60, 0.0)


def ineligible_reason(summary: dict[str, Any], size: dict[str, Any]) -> str | None:
    connector = summary.get("connector")
    api = (summary.get("source") or {}).get("api")
    if connector in STREAMING or (connector == "salesforce" and api == "pubsub_api"):
        return "Streaming source: it runs continuously on its own, never in a group"
    if connector == "salesforce" and api == "appflow":
        return "AppFlow source: it runs as its own flow, then its load"
    if connector == "rest_api":
        return "REST API source: it runs as its own job, because its pull waits for the API"
    if size["class"] == "large":
        return f"Too large for a group (size class large: {size['basis']})"
    return None


def candidates(settings: Settings, domain: str, group: str | None = None) -> list[dict[str, Any]]:
    """Every object of the domain with what the member picker needs: system, connector, size class and the
    figures behind it, last run, whether it can join and why not, and the group it is in now."""
    catalog.load_domain(settings, domain)
    taken = membership(settings, domain, exclude=group)
    limits = size_limits(settings)
    out = []
    for s in catalog.object_summaries(settings, domain):
        size = size_class(s, limits)
        reason = ineligible_reason(s, size)
        in_group = taken.get(s["object"])
        last = s.get("last_run")
        out.append({
            "object": s["object"], "system": s["system"], "connector": s["connector"],
            "description": s.get("description"), "freshness_tier": s.get("freshness_tier"),
            "runnable_locally": bool(s.get("runnable")), "datalake_rows": s.get("datalake_rows") or 0,
            "size": size, "last_run": ({"status": last.get("status"), "started": last.get("started"),
                                        "minutes": _duration_minutes(last)} if last else None),
            "eligible": reason is None and in_group is None,
            "reason": reason or (f"Already in run group {in_group}" if in_group else None),
            "run_group": in_group,
        })
    return out


def problems(settings: Settings, spec: RunGroupSpec, rows: list[dict[str, Any]] | None = None) -> list[str]:
    """What stops this group from being saved as it is: missing, ineligible or already grouped members."""
    rows = rows if rows is not None else candidates(settings, spec.domain, spec.name)
    by_name = {r["object"]: r for r in rows}
    out = []
    for m in spec.members:
        row = by_name.get(m.object)
        if row is None:
            out.append(f"{m.object} is not an object in {spec.domain}")
        elif not row["eligible"]:
            out.append(f"{m.object}: {row['reason']}")
    return out


def plan(spec: RunGroupSpec, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Run order and estimated duration against the budget, from each member's last run time. Locally members
    run one at a time; in LUMEN up to max_parallel run at once (estimated by packing the longest first)."""
    by_name = {r["object"]: r for r in rows}
    order = run_order(spec)
    minutes = {n: ((by_name.get(n) or {}).get("last_run") or {}).get("minutes") for n in order}
    known = [v for v in minutes.values() if v is not None]
    unknown = [n for n, v in minutes.items() if v is None]
    lanes = [0.0] * spec.max_parallel
    for value in sorted(known, reverse=True):
        lanes[lanes.index(min(lanes))] += value
    parallel = max(lanes) if known else None
    sequential = sum(known) if known else None
    warnings = []
    for n in order:
        tier = (by_name.get(n) or {}).get("freshness_tier")
        if tier and tier != "end_of_day":
            warnings.append(f"{n} is {tier.replace('_', ' ')}: running it with the group can make it late")
        if (by_name.get(n) or {}) and not by_name[n]["runnable_locally"]:
            warnings.append(f"{n} ({by_name[n]['connector']}) cannot run locally yet; LUMEN runs it in AWS")
    if unknown:
        warnings.append(f"No run history for {', '.join(unknown)}: the estimate leaves them out")
    over = parallel is not None and parallel > spec.budget.max_minutes
    if over:
        warnings.append(f"Estimated {parallel:.1f} minutes with {spec.max_parallel} at once, over the budget of "
                        f"{spec.budget.max_minutes} minutes")
    return {"order": order, "member_minutes": minutes, "sequential_minutes": sequential,
            "parallel_minutes": parallel, "budget_minutes": spec.budget.max_minutes, "over_budget": over,
            "unknown": unknown, "warnings": warnings,
            "runs_saved_per_trigger": max(len(order) - 1, 0)}


def _validation_errors(exc: ValidationError) -> list[dict[str, str]]:
    return [{"path": ".".join(str(p) for p in e["loc"]) or "spec", "message": e["msg"].removeprefix("Value error, ")}
            for e in exc.errors()]


def preview(settings: Settings, domain: str, data: dict[str, Any]) -> dict[str, Any]:
    """Check an unsaved group from the editor: field errors, member problems, the plan and the YAML."""
    catalog.load_domain(settings, domain)
    rows = candidates(settings, domain, str(data.get("name") or "") or None)
    try:
        spec = RunGroupSpec.model_validate({**data, "domain": domain})
    except ValidationError as exc:
        return {"valid": False, "errors": _validation_errors(exc), "problems": [], "plan": None, "yaml": None}
    found = problems(settings, spec, rows)
    return {"valid": not found, "errors": [], "problems": found, "plan": plan(spec, rows), "yaml": dump_group(spec)}


# Lifecycle ---------------------------------------------------------------------------------------------------

def _guard(settings: Settings, domain: str, name: str, action: str) -> None:
    """Only the person who holds the run group's lock changes it (D171)."""
    p = _paths(settings, domain, name)
    asset_locks.guard(settings, "run_group", domain, name, published=p["published"].exists() or p["baseline"].exists(),
                      action=action)


def save_draft(settings: Settings, domain: str, name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Validate and save the draft. Raises ValidationError (field errors) or RunGroupError (member problems)."""
    catalog.load_domain(settings, domain)
    spec = RunGroupSpec.model_validate({**data, "name": name, "domain": domain})
    found = problems(settings, spec)
    if found:
        raise RunGroupError("; ".join(found))
    _guard(settings, domain, name, "save")  # after the checks: a refused save locks nothing
    live = None
    try:
        live = live_group(settings, domain, name)
    except catalog.NotFound:
        pass
    spec = spec.model_copy(update={"spec_version": live.spec_version + 1 if live else 1})
    if live and dump_group(live) == dump_group(spec.model_copy(update={"spec_version": live.spec_version})):
        draft = _paths(settings, domain, name)["draft"]  # back to the published version: nothing to publish
        if draft.exists():
            draft.unlink()
        return group_detail(settings, domain, name)
    path = _paths(settings, domain, name)["draft"]
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_group(spec), encoding="utf-8")
    return group_detail(settings, domain, name)


def publish(settings: Settings, domain: str, name: str) -> dict[str, Any]:
    """Publish the draft as the next version. The checks run again: membership may have changed meanwhile."""
    p = _paths(settings, domain, name)
    if not p["draft"].exists():
        raise RunGroupError(f"run group {name} has no draft to publish")
    _guard(settings, domain, name, "publish")
    spec = _read(p["draft"])
    found = problems(settings, spec)
    if found:
        raise RunGroupError("; ".join(found))
    text = dump_group(spec)
    from prism.core.job_bundle import spec_digest

    with _lock:
        p["history"].mkdir(parents=True, exist_ok=True)
        (p["history"] / f"{spec.spec_version}.yaml").write_text(text, encoding="utf-8")
        p["published"].write_text(text, encoding="utf-8")
        with p["versions"].open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"version": spec.spec_version, "published_by": lifecycle.approver_name(),
                                 "published_at": _now(), "digest": spec_digest(text),
                                 "members": len(spec.members)}) + "\n")
        p["draft"].unlink()
    asset_locks.done(settings, "run_group", domain, name, "published")
    return group_detail(settings, domain, name)


def discard_draft(settings: Settings, domain: str, name: str) -> dict[str, Any] | None:
    p = _paths(settings, domain, name)
    if p["draft"].exists():
        _guard(settings, domain, name, "discard")
        p["draft"].unlink()
        asset_locks.done(settings, "run_group", domain, name, "draft discarded")
    try:
        return group_detail(settings, domain, name)
    except catalog.NotFound:
        if p["draft"].parent.exists() and not p["published"].exists():
            shutil.rmtree(p["draft"].parent, ignore_errors=True)
        return None


def delete_group(settings: Settings, domain: str, name: str) -> dict[str, Any]:
    """Delete a group made in this workspace, with its versions and run records. Its members run alone again.
    A group from the repo (specs/) stays: change it there."""
    p = _paths(settings, domain, name)
    load_group(settings, domain, name)
    if p["baseline"].exists():
        raise RunGroupError(f"run group {name} is defined in the repository ({p['baseline'].name}); "
                            "remove it there")
    _guard(settings, domain, name, "delete")
    with _lock:
        shutil.rmtree(_local_dir(settings, domain, name), ignore_errors=True)
    asset_locks.done(settings, "run_group", domain, name, "deleted")
    from prism.core import lumen_pins

    lumen_pins.forget(settings, domain, "run_groups", name)
    return {"deleted": name}


def _summary(settings: Settings, domain: str, name: str, spec: RunGroupSpec, status: str) -> dict[str, Any]:
    history = runs(settings, domain, name)
    last = history[0] if history else None
    return {"name": name, "description": spec.description, "owner": spec.owner, "status": status,
            "enabled": spec.enabled, "version": spec.spec_version, "trigger": spec.trigger,
            "schedule": spec.schedule, "wait_limit_minutes": spec.wait_limit_minutes,
            "max_parallel": spec.max_parallel, "failure_policy": spec.failure_policy,
            "members": [m.object for m in spec.members],
            "last_run": ({k: last.get(k) for k in ("group_run_id", "status", "started", "finished", "engine",
                                                   "counts", "etl_business_date")} if last else None)}


def list_groups(settings: Settings, domain: str) -> list[dict[str, Any]]:
    catalog.load_domain(settings, domain)
    out = []
    for name in group_names(settings, domain):
        try:
            spec, status = load_group(settings, domain, name)
        except Exception as exc:  # noqa: BLE001
            _log.warning("run group %s.%s skipped: %s", domain, name, exc)
            continue
        out.append(_summary(settings, domain, name, spec, status))
    return out


def group_detail(settings: Settings, domain: str, name: str) -> dict[str, Any]:
    spec, status = load_group(settings, domain, name)
    rows = candidates(settings, domain, name)
    by_name = {r["object"]: r for r in rows}
    p = _paths(settings, domain, name)
    live_version = None
    try:
        live_version = live_group(settings, domain, name).spec_version
    except catalog.NotFound:
        pass
    members = []
    for n in run_order(spec):
        m = next(x for x in spec.members if x.object == n)
        members.append({**(by_name.get(n) or {"object": n, "missing": True}), "after": m.after})
    return {
        **_summary(settings, domain, name, spec, status),
        "spec": spec.model_dump(mode="json"), "yaml": dump_group(spec),
        "has_published": p["published"].exists() or p["baseline"].exists(),
        "baseline": p["baseline"].exists(), "live_version": live_version,
        "versions": list(reversed(_versions(settings, domain, name))),
        "member_details": members, "problems": problems(settings, spec, rows), "plan": plan(spec, rows),
        "runs": runs(settings, domain, name)[:MAX_RUNS_SHOWN],
    }


# Running locally ---------------------------------------------------------------------------------------------

def run_options(settings: Settings, domain: str, name: str) -> list[dict[str, Any]]:
    """For each member, what Run group now can feed it (the object's own Run now options) and the default."""
    spec, _ = load_group(settings, domain, name)
    out = []
    for n in run_order(spec):
        try:
            obj = catalog.load_object(settings, domain, n)
        except catalog.NotFound:
            out.append({"object": n, "system": None, "runnable": False, "options": [], "default": None,
                        "reason": "not an object in this domain any more"})
            continue
        runnable = obj.source.connector in catalog.RUNNABLE_CONNECTORS
        options = catalog.run_options(settings, obj) if runnable else []
        default = "extract" if obj.source.connector == "jdbc" else "landed" if runnable else None
        out.append({"object": n, "system": obj.source.system, "connector": obj.source.connector,
                    "runnable": runnable, "options": options, "default": default,
                    "reason": None if runnable else f"{obj.source.connector} objects cannot run locally yet"})
    return out


def _member_outcome(results: list[dict[str, Any]]) -> tuple[str, str]:
    if not results:
        return "no_input", "Nothing to load: no files in landing"
    bad = [r for r in results if r.get("status") not in catalog.OK_STATUSES]
    if bad:
        return "failed", (bad[0].get("message") or bad[0].get("status", "failed").replace("_", " ")).strip()
    if all(r.get("status") == "skipped_already_loaded" for r in results):
        return "skipped", "Same data as a load already done: nothing new (reprocess to load again)"
    return "succeeded", f"{len(results)} file(s) loaded"


def _rows(results: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in results:
        for k, v in (r.get("rows") or {}).items():
            if isinstance(v, int):
                out[k] = out.get(k, 0) + v
    return out


def roll_up(members: list[dict[str, Any]], job_fails_on: str = "partial") -> dict[str, Any]:
    """The group's status from its members: succeeded (none failed), partial (some failed), failed (every member
    that should have run failed), no_input (nothing to load anywhere). The job result is what the orchestrator
    sees: failed on partial or on failed, by the group's job_fails_on."""
    counts: dict[str, int] = {}
    for m in members:
        counts[m["status"]] = counts.get(m["status"], 0) + 1
    ok = sum(counts.get(s, 0) for s in OK)
    bad = sum(counts.get(s, 0) for s in BAD)
    if bad and not ok:
        status = "failed"
    elif bad:
        status = "partial"
    elif ok:
        status = "succeeded"
    else:
        status = "no_input"
    job_failed = status == "failed" or (status == "partial" and job_fails_on == "partial")
    return {"status": status, "job_result": "failed" if job_failed else "succeeded",
            "counts": {"total": len(members), "ok": ok, "failed": bad, **counts}}


def run_group(settings: Settings, domain: str, name: str, *, engine: str | None = None,
              business_date: date | None = None, force: bool = False, inputs: dict[str, str] | None = None,
              only: list[str] | None = None, log_id: str | None = None) -> dict[str, Any]:
    """Run group now: every member in run order in one engine session, each in its own guard.

    inputs picks a Run now option per member (default: files in landing, or the incremental extract for jdbc).
    only reruns some members (Rerun failed members); the others are left out of this group run. An engine that
    cannot start raises catalog.EngineUnavailable before anything runs."""
    from prism.core import run_log

    spec, spec_status = load_group(settings, domain, name)
    order = run_order(spec)
    if only:
        unknown = [n for n in only if n not in order]
        if unknown:
            raise RunGroupError(f"not members of {name}: {', '.join(unknown)}")
        order = [n for n in order if n in only]
    inputs = inputs or {}
    group_run_id = f"grp_{datetime.now(timezone.utc):%Y%m%dT%H%M%S}_{secrets.token_hex(2)}"
    engine_name = catalog.resolve_engine(settings, engine)
    record: dict[str, Any] = {
        "contract": "prism-group-run/v1", "group_run_id": group_run_id, "domain": domain, "group": name,
        "spec_version": spec.spec_version, "spec_status": spec_status, "engine": engine_name,
        "etl_business_date": (business_date or datetime.now(timezone.utc).date()).isoformat(),
        "run_type": "rerun_failed" if only else ("reprocess" if force else "manual"),
        "failure_policy": spec.failure_policy, "max_parallel": spec.max_parallel, "executed_parallel": 1,
        "started": _now(), "finished": None, "started_by": lifecycle.approver_name(), "members": [],
    }
    by_member: dict[str, dict[str, Any]] = {}

    def add(member: dict[str, Any]) -> None:
        by_member[member["object"]] = member
        record["members"].append(member)

    with run_log.capture(log_id), catalog._run_lock:
        run_log.log(f"Run group {domain}.{name} v{spec.spec_version} ({spec_status}): {len(order)} member(s) on the "
                    f"{engine_name} engine, failure policy {spec.failure_policy}, group run {group_run_id}")
        stopped = False
        aborted: str | None = None
        with catalog.engine_session(settings, engine) as eng:
            monitor = getattr(eng, "monitor", None)
            with (monitor() if monitor else nullcontext()):
                for position, n in enumerate(order, start=1):
                    member = {"object": n, "position": position, "status": "not_started", "message": "",
                              "batch_ids": [], "rows": {}, "files": 0, "started": None, "finished": None,
                              "minutes": None, "input": None}
                    if aborted:
                        member.update(status="not_started", reason="group_aborted",
                                      message=f"Not started: the execution failed ({aborted})")
                        add(member)
                        continue
                    if stopped:
                        member.update(reason="stop_all", message="Not started: an earlier member failed and the "
                                      "failure policy is stop_all")
                        add(member)
                        continue
                    m_spec = next(m for m in spec.members if m.object == n)
                    blocked = [a for a in m_spec.after
                               if by_member.get(a, {}).get("status") in BAD and spec.failure_policy != "continue"]
                    if blocked:
                        member.update(status="skipped_dependency", reason="dependency_failed",
                                      message=f"Skipped: waits on {', '.join(blocked)}, which did not succeed")
                        run_log.log(f"[{position}/{len(order)}] {n}: {member['message']}", "warn")
                        add(member)
                        continue
                    try:
                        obj = catalog.load_object(settings, domain, n)
                    except catalog.NotFound:
                        member.update(status="failed", message=f"{n} is not an object in {domain} any more")
                        add(member)
                        stopped = spec.failure_policy == "stop_all"
                        continue
                    member["system"] = obj.source.system
                    if obj.source.connector not in catalog.RUNNABLE_CONNECTORS:
                        member.update(status="not_runnable_locally",
                                      message=f"{obj.source.connector} objects cannot run locally yet; LUMEN runs "
                                              "them in AWS")
                        add(member)
                        continue
                    default = "extract" if obj.source.connector == "jdbc" else "landed"
                    choice = inputs.get(n) or default
                    member["input"] = choice
                    member["started"] = _now()
                    run_log.log(f"[{position}/{len(order)}] {n}: start ({choice})")
                    t0 = datetime.now(timezone.utc)
                    try:
                        results = catalog._run_with(settings, obj, eng,
                                                    sample=None if choice == "landed" else choice,
                                                    force=force, business_date=business_date)
                        status, message = _member_outcome(results)
                        member.update(status=status, message=message, files=len(results),
                                      batch_ids=[r.get("batch_id") for r in results if r.get("batch_id")],
                                      rows=_rows(results), results=[
                                          {k: r.get(k) for k in ("batch_id", "file", "status", "message")}
                                          for r in results])
                    except catalog.EngineUnavailable:
                        raise
                    except Exception as exc:  # noqa: BLE001 - one member's failure is that member's only
                        member.update(status="failed", message=f"{type(exc).__name__}: {exc}")
                        if _engine_died(exc):
                            aborted = f"{type(exc).__name__}: {exc}"
                    member["finished"] = _now()
                    member["minutes"] = round((datetime.now(timezone.utc) - t0).total_seconds() / 60, 3)
                    level = "info" if member["status"] in OK or member["status"] == "no_input" else "error"
                    run_log.log(f"[{position}/{len(order)}] {n}: {member['status'].replace('_', ' ')}: "
                                f"{member['message']}", level)
                    add(member)
                    if member["status"] in BAD and spec.failure_policy == "stop_all":
                        stopped = True
        record.update(roll_up(record["members"], spec.job_fails_on))
        record["finished"] = _now()
        run_log.log(f"Run group {name}: {record['status']} ({record['counts']['ok']} of {len(order)} succeeded, "
                    f"{record['counts']['failed']} failed)", "info" if record["status"] in ("succeeded", "no_input")
                    else "warn")
    path = _paths(settings, domain, name)["runs"]
    line = json.dumps(record, default=str) + "\n"
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)
    # The group run is finished and on record. Once for the whole group, so a live mart does not run after each member (D211)
    ran = live_model.after_loads(settings, domain, {n: m.get("results") or [] for n, m in by_member.items()}, engine)
    if ran:
        record["live_marts"] = ran
        with _lock:
            if not path.exists():  # the group was deleted in the meantime
                return record
            lines = path.read_text(encoding="utf-8")
            new = path.with_suffix(".new")
            new.write_text(lines.replace(line, json.dumps(record, default=str) + "\n"), encoding="utf-8")
            new.replace(path)
    return record


def _engine_died(exc: BaseException) -> bool:
    """A failure of the session itself (the JVM went away), after which no other member can run."""
    text = f"{type(exc).__name__}: {exc}"
    return any(s in text for s in ("Py4JNetworkError", "SparkContext was shut down", "Answer from Java side is empty"))


def group_run(settings: Settings, domain: str, name: str, group_run_id: str) -> dict[str, Any]:
    for r in runs(settings, domain, name):
        if r.get("group_run_id") == group_run_id:
            return r
    raise catalog.NotFound(f"group run {group_run_id} not found")


def batch_groups(settings: Settings, domain: str) -> dict[str, dict[str, str]]:
    """batch_id -> the group run it belonged to, so an object's runs can show their group."""
    out: dict[str, dict[str, str]] = {}
    for name in group_names(settings, domain):
        for r in runs(settings, domain, name):
            for m in r.get("members", []):
                for b in m.get("batch_ids") or []:
                    out[b] = {"group": name, "group_run_id": r["group_run_id"]}
    return out
