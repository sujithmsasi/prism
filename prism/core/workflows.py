"""Workflows: author, check and run locally (D94, D117).

Specs live in the repo under specs/<domain>/workflows/ (examples) and in the local store
warehouse/_prism/workflows/<domain>/<name>/ (draft.yaml, published.yaml, runs.jsonl), like models and run groups.

A local run goes through the nodes in dependency order on the chosen engine, one at a time, evaluating
conditions and branches with the same code a renderer will use, and writes a `prism-workflow-run/v1` record with
one entry per node. In AWS the domain's orchestrator runs the published workflow; PRISM never does.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from prism.core import asset_locks, catalog, conditions, live_model, model_steps, modelling, run_groups
from prism.core.config import Settings
from prism.core.run_log import log
from prism.core.spec_io import safe_load
from prism.core.workflow_spec import WorkflowNode, WorkflowSpec

WORKFLOWS_DIR = "workflows"
RUN_CONTRACT = "prism-workflow-run/v1"
ETL_DATE = "etl_business_date"
OK = {"succeeded", "skipped_condition", "not_chosen"}
_log = logging.getLogger("prism")


class WorkflowError(ValueError):
    """A workflow that cannot be saved or run."""


# Store -------------------------------------------------------------------------------------------

def _baseline_dir(settings: Settings, domain: str) -> Path:
    return settings.specs / domain / WORKFLOWS_DIR


def _local_dir(settings: Settings, domain: str, name: str | None = None) -> Path:
    base = settings.warehouse / "_prism" / "workflows" / domain
    return base / name if name else base


def _paths(settings: Settings, domain: str, name: str) -> dict[str, Path]:
    local = _local_dir(settings, domain, name)
    return {"draft": local / "draft.yaml", "published": local / "published.yaml",
            "baseline": _baseline_dir(settings, domain) / f"{name}.yaml", "runs": local / "runs.jsonl",
            "versions": local / "versions.jsonl"}


def dump_workflow(spec: WorkflowSpec) -> str:
    data = spec.model_dump(mode="json", exclude_none=True, exclude_defaults=False)
    for n in data["nodes"]:
        for k in ("after", "params"):
            if not n.get(k):
                n.pop(k, None)
        if n.get("run_on") == "success":
            n.pop("run_on")
        if n.get("publish") is False:
            n.pop("publish")
    if not data.get("params"):
        data.pop("params", None)
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def _read(path: Path) -> WorkflowSpec:
    return WorkflowSpec.model_validate(safe_load(path.read_text(encoding="utf-8")))


def workflow_names(settings: Settings, domain: str) -> list[str]:
    names = {p.stem for p in _baseline_dir(settings, domain).glob("*.yaml")}
    local = _local_dir(settings, domain)
    if local.exists():
        names |= {p.name for p in local.iterdir() if (p / "draft.yaml").exists() or (p / "published.yaml").exists()}
    return sorted(n for n in names if catalog._safe_name(n))


def load_workflow(settings: Settings, domain: str, name: str, *, prefer_draft: bool = True
                  ) -> tuple[WorkflowSpec, str]:
    if not catalog._safe_name(name):
        raise catalog.NotFound(f"workflow {domain}.{name} not found")
    p = _paths(settings, domain, name)
    for status in (["draft"] if prefer_draft else []) + ["published", "baseline"]:
        if p[status].exists():
            return _read(p[status]), status
    raise catalog.NotFound(f"workflow {domain}.{name} not found")


def _runs(settings: Settings, domain: str, name: str) -> list[dict[str, Any]]:
    path = _paths(settings, domain, name)["runs"]
    if not path.exists():
        return []
    runs = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return sorted(runs, key=lambda r: r["started"], reverse=True)


# Checking ----------------------------------------------------------------------------------------

def _produces(settings: Settings, domain: str, node: WorkflowNode) -> set[tuple[str, str]]:
    """(kind, name) of the tables a node writes: an object, a group's members, a model."""
    if node.object:
        return {("object", node.object)}
    if node.model:
        return {("model", node.model)}
    if node.run_group:
        try:
            spec, _ = run_groups.load_group(settings, domain, node.run_group)
            return {("object", m.object) for m in spec.members}
        except catalog.NotFound:
            return set()
    return set()


def _reads(settings: Settings, domain: str, node: WorkflowNode) -> set[tuple[str, str]]:
    if node.model:
        try:
            spec, _ = modelling.load_model(settings, domain, node.model)
        except catalog.NotFound:
            return set()
        reads = [(i.kind, i.ref) for i in spec.inputs if i.read != "live"]
        try:  # a live mart waits for the loads, and not for the model that it follows (D211)
            reads += [("object", ref) for ref in live_model.sources(settings, spec)]
        except catalog.NotFound:
            pass
        # A child table of a JSON object is loaded by the object's own node (D178).
        return {(kind, catalog.table_owner(settings, domain, ref) if kind == "object" else ref) for kind, ref in reads}
    if node.wait:
        return {("object", catalog.table_owner(settings, domain, node.wait.object))} if node.wait.object else {("model", node.wait.model or "")}
    return set()


def dependencies(spec: WorkflowSpec, derived: dict[str, list[str]]) -> dict[str, list[str]]:
    """Every node's predecessors: its after list, the branch that chooses it, and derived dependencies."""
    deps = {n.name: list(n.after) for n in spec.nodes}
    for n in spec.nodes:
        for t in n.branch_targets():
            deps[t] = list(dict.fromkeys(deps[t] + [n.name]))
        if n.gate and n.gate.node not in deps[n.name]:
            deps[n.name].append(n.gate.node)
    for name, extra in derived.items():
        deps[name] = list(dict.fromkeys(deps[name] + extra))
    return deps


def topo_order(spec: WorkflowSpec, deps: dict[str, list[str]]) -> list[str]:
    """Dependency order, keeping spec order where free. Raises WorkflowError on a cycle."""
    order: list[str] = []
    done: set[str] = set()
    names = [n.name for n in spec.nodes]
    while len(order) < len(names):
        ready = [n for n in names if n not in done and all(d in done for d in deps[n])]
        if not ready:
            left = [n for n in names if n not in done]
            raise WorkflowError(f"the workflow has a cycle through: {', '.join(left)}")
        order.append(ready[0])
        done.add(ready[0])
    return order


def analyse(settings: Settings, spec: WorkflowSpec) -> dict[str, Any]:
    """Problems that stop a save, derived dependencies, external inputs, levels for drawing, and notes."""
    domain = spec.domain
    problems: list[str] = []
    notes: list[str] = []
    objects = set(catalog._object_paths(settings, domain))
    models = set(modelling.model_names(settings, domain))
    groups = set(run_groups.group_names(settings, domain))
    nodes = {n.name: n for n in spec.nodes}
    params = {p.name for p in spec.params}
    for n in spec.nodes:
        if n.object and n.object not in objects:
            problems.append(f"{n.name}: {n.object} is not an object in {domain}")
        if n.model and n.model not in models:
            problems.append(f"{n.name}: {n.model} is not a model in {domain}")
        if n.run_group and n.run_group not in groups:
            problems.append(f"{n.name}: {n.run_group} is not a run group in {domain}")
        if n.wait and n.wait.object and n.wait.object not in objects:
            problems.append(f"{n.name}: waits for {n.wait.object}, which is not an object in {domain}")
        if n.wait and n.wait.model and n.wait.model not in models:
            problems.append(f"{n.name}: waits for {n.wait.model}, which is not a model in {domain}")
        texts = [n.when] if n.when else []
        texts += [c.when for c in n.branch or [] if c.when]
        for text in texts:
            problems += [f"{n.name}: {p}" for p in conditions.check(text, params=params, nodes=set(nodes))]
        if n.model and n.model in models:
            mspec, _ = modelling.load_model(settings, domain, n.model)
            declared = {p.name for p in mspec.params}
            for k, v in n.params.items():
                if k not in declared:
                    problems.append(f"{n.name}: model {n.model} has no parameter {k!r}")
                if isinstance(v, str) and v.startswith(":") and v[1:] not in params:
                    problems.append(f"{n.name}: {v} is not a workflow parameter")
    # derived dependencies: a node that reads what another node writes runs after it
    producers: dict[tuple[str, str], str] = {}
    for n in spec.nodes:
        for t in _produces(settings, domain, n):
            if t in producers:
                problems.append(f"{t[1]} is written by both {producers[t]} and {n.name}")
            producers[t] = n.name
    derived: dict[str, list[str]] = {}
    base_deps = dependencies(spec, {})
    external: list[dict[str, str]] = []
    waited = {(("object", n.wait.object) if n.wait.object else ("model", n.wait.model)) for n in spec.nodes if n.wait}
    for n in spec.nodes:
        for t in sorted(_reads(settings, domain, n)):
            src = producers.get(t)
            if src and src != n.name:
                if src not in _ancestors(n.name, base_deps):
                    derived.setdefault(n.name, []).append(src)
            elif n.model and t not in waited:
                external.append({"node": n.name, "kind": t[0], "ref": t[1]})
    for name, extra in derived.items():
        notes.append(f"{name} reads what {', '.join(extra)} writes, so it runs after it.")
    deps = dependencies(spec, derived)
    order: list[str] = []
    try:
        order = topo_order(spec, deps)
    except WorkflowError as exc:
        problems.append(str(exc))
    levels: dict[str, int] = {}
    for name in order:
        levels[name] = 1 + max((levels[d] for d in deps[name]), default=-1)
    if spec.publish == "at_end" and not any(n.publish for n in spec.nodes):
        notes.append("publish: at_end publishes every model's audited branch together after the last node.")
    if spec.trigger.type == "on_inputs" and external:
        notes.append(f"{len(external)} model input(s) come from outside the workflow; add a wait for each.")
    return {"problems": problems, "notes": notes, "derived": derived, "external_inputs": external,
            "order": order, "levels": levels, "dependencies": deps}


def _ancestors(name: str, deps: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    todo = list(deps.get(name, []))
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo += deps.get(n, [])
    return seen


def validation_errors(exc: ValidationError) -> list[dict[str, str]]:
    return [{"path": ".".join(str(p) for p in e["loc"]) or "spec", "message": e["msg"].removeprefix("Value error, ")}
            for e in exc.errors()]


def preview(settings: Settings, domain: str, data: dict[str, Any]) -> dict[str, Any]:
    """Validate a draft without saving: field errors, graph problems, derived dependencies, the YAML."""
    catalog.load_domain(settings, domain)
    try:
        spec = WorkflowSpec.model_validate({**data, "domain": domain})
    except ValidationError as exc:
        return {"ok": False, "errors": validation_errors(exc), "problems": [], "notes": []}
    found = analyse(settings, spec)
    return {"ok": not found["problems"], "errors": [], **found, "yaml": dump_workflow(spec),
            "spec": spec.model_dump(mode="json")}


def _guard(settings: Settings, domain: str, name: str, action: str) -> None:
    """Only the person who holds the workflow's lock changes it (D171)."""
    p = _paths(settings, domain, name)
    asset_locks.guard(settings, "workflow", domain, name, published=p["published"].exists() or p["baseline"].exists(),
                      action=action)


def save_draft(settings: Settings, domain: str, name: str, data: dict[str, Any]) -> dict[str, Any]:
    catalog.load_domain(settings, domain)
    if not catalog._safe_name(name):
        raise WorkflowError("workflow names are snake_case")
    spec = WorkflowSpec.model_validate({**data, "domain": domain, "workflow": name})
    found = analyse(settings, spec)
    if found["problems"]:
        raise WorkflowError("; ".join(found["problems"]))
    _guard(settings, domain, name, "save")  # after the checks: a refused save locks nothing
    path = _paths(settings, domain, name)["draft"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_workflow(spec), encoding="utf-8")
    return detail(settings, domain, name)


def publish(settings: Settings, domain: str, name: str) -> dict[str, Any]:
    p = _paths(settings, domain, name)
    if not p["draft"].exists():
        raise WorkflowError(f"workflow {domain}.{name} has no draft to publish")
    _guard(settings, domain, name, "publish")
    spec = _read(p["draft"])
    found = analyse(settings, spec)
    if found["problems"]:
        raise WorkflowError("cannot publish: " + "; ".join(found["problems"]))
    text = dump_workflow(spec)
    from prism.core import lifecycle
    from prism.core.job_bundle import spec_digest

    version = len(_versions(p)) + 1
    p["published"].write_text(text, encoding="utf-8")
    with p["versions"].open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"version": version, "published_by": lifecycle.approver_name(), "published_at": _now(),
                             "digest": spec_digest(text), "nodes": len(spec.nodes)}) + "\n")
    p["draft"].unlink()
    asset_locks.done(settings, "workflow", domain, name, "published")
    return detail(settings, domain, name)


def _versions(p: dict[str, Path]) -> list[dict[str, Any]]:
    if not p["versions"].exists():
        return []
    return [json.loads(line) for line in p["versions"].read_text(encoding="utf-8").splitlines() if line.strip()]


def rename_node(data: dict[str, Any], old: str, new: str) -> dict[str, Any]:
    """A draft (possibly incomplete) with node `old` renamed to `new` in names, after lists, gates, branch cases
    and conditions. Works on the raw draft so a half-edited workflow can still be renamed."""
    import copy

    out = copy.deepcopy(data)
    swap = (lambda xs: [new if x == old else x for x in xs]) if old else (lambda xs: xs)
    for n in out.get("nodes") or []:
        if n.get("name") == old:
            n["name"] = new
        if n.get("after"):
            n["after"] = swap(n["after"])
        if isinstance(n.get("gate"), dict) and n["gate"].get("node") == old:
            n["gate"]["node"] = new
        if n.get("when"):
            n["when"] = conditions.rename_node(n["when"], old, new)
        for case in n.get("branch") or []:
            for k in ("then", "otherwise"):
                if case.get(k):
                    case[k] = swap(case[k])
            if case.get("when"):
                case["when"] = conditions.rename_node(case["when"], old, new)
    return out


def discard_draft(settings: Settings, domain: str, name: str) -> dict[str, Any] | None:
    p = _paths(settings, domain, name)
    if p["draft"].exists():
        _guard(settings, domain, name, "discard")
        p["draft"].unlink()
        asset_locks.done(settings, "workflow", domain, name, "draft discarded")
    try:
        return detail(settings, domain, name)
    except catalog.NotFound:
        return None


def list_workflows(settings: Settings, domain: str) -> list[dict[str, Any]]:
    catalog.load_domain(settings, domain)
    out = []
    for name in workflow_names(settings, domain):
        try:
            spec, status = load_workflow(settings, domain, name)
        except Exception as exc:  # noqa: BLE001 - one unreadable workflow must not fail the page (D72)
            _log.warning("workflow %s.%s skipped: %s", domain, name, exc)
            continue
        runs = _runs(settings, domain, name)
        out.append({"workflow": name, "description": spec.description, "status": status, "enabled": spec.enabled,
                    "trigger": spec.trigger.model_dump(), "nodes": len(spec.nodes),
                    "types": sorted({n.type for n in spec.nodes}), "last_run": _brief(runs[0]) if runs else None})
    return out


def _brief(run: dict[str, Any]) -> dict[str, Any]:
    return {k: run.get(k) for k in ("run_id", "status", "business_date", "started", "finished", "message")}


def detail(settings: Settings, domain: str, name: str) -> dict[str, Any]:
    spec, status = load_workflow(settings, domain, name)
    p = _paths(settings, domain, name)
    return {"spec": spec.model_dump(mode="json"), "status": status, "yaml": dump_workflow(spec),
            "analysis": analyse(settings, spec), "runs": _runs(settings, domain, name),
            "has_published": p["published"].exists() or p["baseline"].exists(), "versions": _versions(p)}


def used_in(settings: Settings, domain: str, kind: str, ref: str) -> list[str]:
    """Workflows that have a node for this object, model or run group."""
    out = []
    for name in workflow_names(settings, domain):
        try:
            spec, _ = load_workflow(settings, domain, name)
        except Exception:  # noqa: BLE001
            continue
        if any(getattr(n, kind, None) == ref for n in spec.nodes):
            out.append(name)
    return out


# Running locally ---------------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_params(spec: WorkflowSpec, values: dict[str, Any] | None, business_date: date, run_id: str
                    ) -> dict[str, Any]:
    values = dict(values or {})
    out: dict[str, Any] = {"business_date": business_date, "run_id": run_id}
    for p in spec.params:
        out[p.name] = model_steps._coerce(p.name, p.type, values.pop(p.name, p.default))
    if values:
        raise WorkflowError(f"unknown parameters: {', '.join(sorted(values))}")
    return out


def _model_params(node: WorkflowNode, params: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"business_date": params["business_date"]}
    for k, v in node.params.items():
        out[k] = params.get(v[1:]) if isinstance(v, str) and v.startswith(":") else v
    return out


def _has_data(settings: Settings, engine, domain: str, node: WorkflowNode, business_date: date) -> tuple[bool, str]:
    assert node.wait is not None
    if node.wait.object:
        ospec = catalog.load_table_spec(settings, domain, node.wait.object)
        table = engine.load_arrow("datalake", ospec.table_name)
        what = f"{node.wait.object} in the datalake"
        col = settings.col("etl_business_date")
    else:
        mspec, _ = modelling.load_model(settings, domain, node.wait.model or "")
        table = engine.load_arrow(mspec.layer, mspec.model)
        what = f"{mspec.layer}.{mspec.model}"
        col = ETL_DATE
    if table is None or table.num_rows == 0:
        return False, f"waiting for {what}: no data yet"
    if node.wait.for_ == "business_date" and col in table.schema.names:
        dates = {str(v) for v in table.column(col).to_pylist()}
        if business_date.isoformat() not in dates:
            return False, f"waiting for {what}: nothing for {business_date.isoformat()} yet"
    return True, f"{what} has data"


def _run_node(settings: Settings, domain: str, node: WorkflowNode, params: dict[str, Any], results: dict[str, dict],
              engine: str, ignore_waits: bool) -> dict[str, Any]:
    """Run one node; returns status, message and counts. Never raises for the node's own failure."""
    bd: date = params["business_date"]
    t = node.type
    if t == "object":
        ospec = catalog.load_object(settings, domain, node.object or "")
        if not catalog.runs_locally(ospec):
            return {"status": "skipped", "message": f"{ospec.source.connector} objects do not run locally"}
        res = catalog.run_object(settings, ospec, business_date=bd, engine=engine)
        status, message = run_groups._member_outcome(res)
        rows = run_groups._rows(res)
        return {"status": {"skipped": "succeeded"}.get(status, status), "message": message,
                "rows_read": rows.get("file"), "rows_written": rows.get("datalake")}
    if t == "run_group":
        rec = run_groups.run_group(settings, domain, node.run_group or "", engine=engine, business_date=bd)
        status = {"succeeded": "succeeded", "partial": "partial", "no_input": "no_input"}.get(rec["status"], "failed")
        return {"status": status, "message": f"run group {rec['status']}: {rec['counts']['ok']} of "
                                             f"{rec['counts']['total']} members succeeded",
                "group_run_id": rec.get("group_run_id")}
    if t == "model":
        rec = modelling.run_model(settings, domain, node.model or "", engine=engine, params=_model_params(node, params))
        sev = "fail" if any(x["status"] in ("failed", "error") for x in rec.get("tests", [])) else \
            "warn" if any(x["status"] == "warned" for x in rec.get("tests", [])) else "none"
        status = {"passed": "succeeded", "skipped": "no_input"}.get(rec["status"], "failed")
        return {"status": status, "message": rec["message"], "rows_written": rec.get("rows_out"),
                "max_severity": sev, "model_run_id": rec.get("run_id")}
    if t == "wait":
        if ignore_waits:
            return {"status": "succeeded", "message": "wait ignored for this local run"}
        with catalog.engine_session(settings) as eng:
            ok, message = _has_data(settings, eng, domain, node, bd)
        return {"status": "succeeded" if ok else "failed", "message": message, "waiting": not ok}
    if t == "gate":
        assert node.gate is not None
        checked = results.get(node.gate.node, {})
        sev = checked.get("max_severity", "none")
        stop = sev == "fail" or (node.gate.stop_on == "warn" and sev == "warn")
        return {"status": "failed" if stop else "succeeded",
                "message": f"{node.gate.node} controls: {sev}" + (" (stopped)" if stop else " (passed)")}
    if t == "branch":
        ctx = {"params": params, "calendar": conditions.calendar_facts(bd), "nodes": results}
        chosen: list[str] = []
        label = "otherwise"
        for case in node.branch or []:
            if case.when is not None and conditions.evaluate(case.when, ctx):
                chosen, label = case.then, case.when
                break
        else:
            chosen = next((c.otherwise or [] for c in node.branch or [] if c.otherwise is not None), [])
        return {"status": "succeeded", "message": f"chose {', '.join(chosen) or 'nothing'} ({label})", "chosen": chosen}
    if t == "notify":
        assert node.notify is not None
        text = node.notify.message
        for k, v in params.items():
            text = text.replace(f":{k}", str(v))
        log(f"Notify {node.notify.channel}: {text}")
        return {"status": "succeeded", "message": f"would notify {node.notify.channel}: {text}"}
    if t == "external_job":
        return {"status": "skipped", "message": f"{node.target} is an existing job outside PRISM; it does not run locally"}
    if t == "publish":
        return {"status": "succeeded", "message": "locally each model publishes after its own audit; in AWS this "
                                                  "fast-forwards every audited branch to main"}
    return {"status": "failed", "message": f"unknown node type {t}"}  # pragma: no cover


def run_workflow(settings: Settings, domain: str, name: str, *, engine: str | None = None,
                 business_date: date | None = None, params: dict[str, Any] | None = None,
                 ignore_waits: bool = False, start_at: str | None = None, log_id: str | None = None
                 ) -> dict[str, Any]:
    """Run the saved workflow locally, node by node. start_at reruns a node and everything downstream."""
    from prism.core import run_log

    with run_log.capture(log_id or f"wf-{uuid.uuid4().hex[:12]}"):
        return _run(settings, domain, name, catalog.resolve_engine(settings, engine),
                    business_date or datetime.now(timezone.utc).date(), params, ignore_waits, start_at)


def _run(settings: Settings, domain: str, name: str, engine: str, bd: date, values: dict[str, Any] | None,
         ignore_waits: bool, start_at: str | None) -> dict[str, Any]:
    from prism.core import run_log

    spec, spec_status = load_workflow(settings, domain, name)
    found = analyse(settings, spec)
    if found["problems"]:
        raise WorkflowError("; ".join(found["problems"]))
    run_id = f"wf_{datetime.now(timezone.utc):%Y%m%dT%H%M%S}_{uuid.uuid4().hex[:4]}"
    params = _resolve_params(spec, values, bd, run_id)
    deps = found["dependencies"]
    nodes = {n.name: n for n in spec.nodes}
    chosen_by = {t: n.name for n in spec.nodes for t in n.branch_targets()}
    only: set[str] | None = None
    if start_at:
        if start_at not in nodes:
            raise WorkflowError(f"{start_at} is not a node of {name}")
        downstream = {n for n in nodes if start_at in _ancestors(n, deps)}
        only = {start_at} | downstream
    record: dict[str, Any] = {"contract": RUN_CONTRACT, "run_id": run_id, "workflow": name, "domain": domain,
                              "business_date": bd.isoformat(), "engine": engine, "spec_status": spec_status,
                              "started": _now(), "params": {k: catalog._json_value(v) for k, v in params.items()},
                              "start_at": start_at, "ignore_waits": ignore_waits, "nodes": []}
    log(f"Workflow {domain}.{name} for {bd.isoformat()} on the {engine} engine ({len(found['order'])} nodes)")
    results: dict[str, dict[str, Any]] = {}
    stopped_all = False
    for position, n in enumerate(found["order"], start=1):
        node = nodes[n]
        item: dict[str, Any] = {"name": n, "type": node.type, "target": node.target, "position": position,
                                "after": deps[n]}
        started = datetime.now(timezone.utc)
        dep_states = [results.get(d, {}).get("status") for d in deps[n]]
        branch = chosen_by.get(n)
        if only is not None and n not in only:
            item.update(status="skipped", reason="not_rerun", message="not part of this rerun")
        elif stopped_all:
            item.update(status="skipped", reason="stopped", message="the workflow stopped after a failure")
        elif branch and n not in results.get(branch, {}).get("chosen", []):
            item.update(status="skipped", reason="not_chosen", message=f"not chosen by {branch}")
        elif node.run_on == "success" and any(s == "skipped" and results[d].get("reason") not in ("condition", "not_rerun")
                                              for d, s in zip(deps[n], dep_states)):
            item.update(status="skipped", reason="upstream_skipped", message="an upstream node did not run")
        elif (node.run_on == "success" and spec.failure_policy != "continue"
              and any(s in ("failed", "partial") for s in dep_states)):
            item.update(status="skipped", reason="upstream_failed", message="an upstream node failed")
        else:
            ctx = {"params": params, "calendar": conditions.calendar_facts(bd), "nodes": results}
            if node.when and not conditions.evaluate(node.when, ctx):
                item.update(status="skipped", reason="condition", message=f"condition is false: {node.when}")
            else:
                log(f"[{position}/{len(found['order'])}] {n} ({node.type}{': ' + node.target if node.target else ''})")
                try:
                    item.update(_run_node(settings, domain, node, params, results, engine, ignore_waits))
                except Exception as exc:  # noqa: BLE001 - one node's error is that node's failure
                    item.update(status="failed", message=f"{type(exc).__name__}: {exc}")
        finished = datetime.now(timezone.utc)
        item.update(started=started.isoformat(), finished=finished.isoformat(),
                    duration_minutes=round((finished - started).total_seconds() / 60, 3))
        results[n] = item
        record["nodes"].append(item)
        level = "error" if item["status"] in ("failed", "partial") else "info"
        log(f"{n}: {item['status']}: {item.get('message', '')}", level)
        if item["status"] == "failed" and spec.failure_policy == "stop_all":
            stopped_all = True
    ran = [x for x in record["nodes"] if x.get("reason") not in ("not_rerun",)]
    bad = [x for x in ran if x["status"] in ("failed", "partial")]
    good = [x for x in ran if x["status"] == "succeeded"]
    record["status"] = "failed" if bad and not good else "partial" if bad else "succeeded"
    record["counts"] = {s: sum(1 for x in ran if x["status"] == s) for s in ("succeeded", "partial", "failed",
                                                                             "skipped", "no_input")}
    record["message"] = (f"{record['counts']['succeeded']} succeeded, {record['counts']['failed']} failed, "
                         f"{record['counts']['skipped']} skipped")
    record["finished"] = _now()
    log(f"Workflow {name}: {record['status']} ({record['message']})", "error" if bad else "info")
    record["log"] = run_log.lines_since(0)
    path = _paths(settings, domain, name)["runs"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, default=str) + "\n")
    return record
