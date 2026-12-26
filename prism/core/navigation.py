"""Navigation over domain > source system > object (D42), for the sidebar, list pages and search.

Front ends call these instead of listing every object: a domain can hold hundreds of objects across
source systems that each deliver data by one or more methods (file_csv, jdbc, cdc; D104).
"""

from __future__ import annotations

from typing import Any

from prism.core import catalog, change_requests, lifecycle, modelling, system_methods, system_renames
from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.spec import SourceSystem

HEALTH_ORDER = ("failed", "schema_change", "draft", "healthy", "never_run")
SEARCH_LIMIT = 25


def system_health(objects: list[dict[str, Any]]) -> str:
    """Worst object health in a system; a system where nothing ran yet is never_run."""
    seen = {o["health"] for o in objects}
    for health in HEALTH_ORDER:
        if health in seen:
            return health
    return "never_run"


def _last_run(objects: list[dict[str, Any]]) -> dict[str, Any] | None:
    runs = [o["last_run"] for o in objects if o["last_run"]]
    return max(runs, key=lambda r: r.get("started") or "") if runs else None


def _system_card(system: SourceSystem, objects: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        **system.model_dump(mode="json"),
        "methods": system_methods.methods_view(system, objects),  # each method's settings and object count (D104)
        "object_count": len(objects),
        "health": system_health(objects),
        "last_run": _last_run(objects),
        "failed": sum(1 for o in objects if o["health"] == "failed"),
        "schema_changes": sum(o["open_alerts"] for o in objects),
        "open_drafts": sum(1 for o in objects if o["open_draft"]),
        "groups": sorted({o["group"] for o in objects if o["group"]}),
        "freshness_tiers": sorted({o["freshness_tier"] for o in objects}),
    }


def needs_attention(settings: Settings, domain: str, objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Failed runs, failed tests, waiting schema changes and drafts to review, worst first."""
    items: list[dict[str, Any]] = []
    for o in objects:
        base = {"object": o["object"], "system": o["system"]}
        status = (o["last_run"] or {}).get("status")
        if status in catalog.FAILED_STATUSES:
            items.append({**base, "kind": "run_failed", "severity": "bad",
                          "message": (o["last_run"] or {}).get("message") or "The last run failed",
                          "time": (o["last_run"] or {}).get("finished")})
        elif o["tests"]["failed"]:
            items.append({**base, "kind": "tests_failed", "severity": "bad",
                          "message": f"{o['tests']['failed']} test(s) failed in the latest tested run",
                          "time": (o["last_run"] or {}).get("finished")})
        if o["open_alerts"]:
            items.append({**base, "kind": "schema_change", "severity": "warn",
                          "message": f"{o['open_alerts']} schema change(s) waiting for a spec decision",
                          "time": (o["last_run"] or {}).get("finished")})
    known = {o["object"] for o in objects}
    systems = {o["object"]: o["system"] for o in objects}
    for d in lifecycle.list_drafts(settings, domain, open_only=True):
        new = d["object"] not in known
        items.append({
            "object": d["object"], "system": systems.get(d["object"]) or (d.get("spec") or {}).get(
                "source", {}).get("system"),
            "kind": "draft", "severity": "warn" if d["status"] == "draft" else "info", "draft_id": d["id"],
            "new_object": new,
            "message": ("New object waiting for review" if new else "Spec draft waiting for review")
            if d["status"] == "draft" else "Approved draft waiting to be published",
            "time": d.get("updated"),
        })
    rank = {"bad": 0, "warn": 1, "info": 2}
    return sorted(items, key=lambda i: (rank[i["severity"]], -_ts(i.get("time"))))


def _ts(value: str | None) -> float:
    from datetime import datetime

    try:
        return datetime.fromisoformat(value).timestamp() if value else 0.0
    except ValueError:
        return 0.0


def domain_page(settings: Settings, domain: str) -> dict[str, Any]:
    """Everything the domain page and sidebar need: KPIs, source system cards, needs attention."""
    spec = catalog.load_domain(settings, domain)
    objects = catalog.object_summaries(settings, domain)
    by_system: dict[str, list[dict[str, Any]]] = {}
    for o in objects:
        by_system.setdefault(o["system"], []).append(o)
    systems = [_system_card(s, by_system.get(s.name, [])) for s in spec.source_systems]
    attention = needs_attention(settings, domain, objects)
    kpis = {
        "objects": len(objects),
        "healthy": sum(1 for o in objects if o["health"] == "healthy"),
        "failed": sum(1 for o in objects if o["health"] == "failed"),
        "never_run": sum(1 for o in objects if o["health"] == "never_run"),
        "schema_changes": sum(o["open_alerts"] for o in objects),
        "open_drafts": sum(1 for i in attention if i["kind"] == "draft"),
        "base_rows": sum(o["base_rows"] for o in objects),
        "datalake_rows": sum(o.get("datalake_rows", 0) for o in objects),
    }
    return {**spec.model_dump(mode="json"), "kpis": kpis, "systems": systems, "needs_attention": attention}


def sidebar(settings: Settings, domain: str) -> dict[str, Any]:
    """The sidebar's source systems with health dots, each with its objects by name so the menu can open a system
    (D157). Every page loads it, so it opens no tables (row counts are not shown there) and builds no
    needs-attention list (D108)."""
    spec = catalog.load_domain(settings, domain)
    by_system: dict[str, list[dict[str, Any]]] = {}
    for o in catalog.object_summaries(settings, domain, counts=False):
        by_system.setdefault(o["system"], []).append(o)
    keep = ("name", "methods", "object_count", "health")
    systems = [
        {**{k: card[k] for k in keep},
         "objects": [{"name": o["object"], "health": o["health"]}
                     for o in sorted(by_system.get(s.name, []), key=lambda o: o["object"])]}
        for s in spec.source_systems
        for card in [_system_card(s, by_system.get(s.name, []))]
    ]
    return {"domain": domain, "systems": systems,
            "models": modelling.layer_counts(settings, domain),
            "requests_open": change_requests.open_count(settings, domain)}


def source_system_page(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    spec = catalog.load_domain(settings, domain)
    match = next((s for s in spec.source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    objects = catalog.object_summaries(settings, domain, system=system)
    drafts = [d for d in needs_attention(settings, domain, objects) if d["kind"] == "draft"]
    tables = {o["table_name"]: o["object"] for o in objects}
    runs = sorted(
        ({**catalog._run_brief(r), "object": tables[r["table"]]} for r in Ledger(settings.warehouse).runs()
         if r.get("table") in tables),
        key=lambda r: r.get("started") or "", reverse=True,
    )[:50]
    return {
        "domain": domain,
        "domain_owner": spec.owner,
        "system": _system_card(match, objects),
        "objects": objects,
        "drafts": drafts,
        "runs": runs,
        "rename": system_renames.rename_check(settings, domain, system),
        "delete": system_renames.delete_system_check(settings, domain, system,
                                                     objects=[o["object"] for o in objects]),
    }


def search(settings: Settings, q: str, limit: int = SEARCH_LIMIT) -> list[dict[str, Any]]:
    """Find domains, source systems, objects and columns by name or description (Ctrl+K, and later MCP).

    Ranked: exact name, then name prefix, then name contains, then description contains.
    """
    needle = q.strip().lower()
    if not needle:
        return []
    hits: list[tuple[int, int, dict[str, Any]]] = []

    def score(name: str, text: str | None = None) -> int | None:
        n = name.lower()
        if n == needle:
            return 0
        if n.startswith(needle):
            return 1
        if needle in n:
            return 2
        if text and needle in text.lower():
            return 3
        return None

    kind_rank = {"domain": 0, "system": 1, "object": 2, "column": 3}
    for d in catalog.list_domains(settings):
        domain = d["domain"]
        s = score(domain, d.get("description"))
        if s is not None:
            hits.append((s, kind_rank["domain"], {"kind": "domain", "domain": domain, "label": domain,
                                                   "detail": d.get("description")}))
        for sys in d["source_systems"]:
            s = score(sys["name"], sys.get("description"))
            if s is not None:
                hits.append((s, kind_rank["system"], {"kind": "system", "domain": domain, "system": sys["name"],
                                                       "label": sys["name"],
                                                       "detail": ", ".join(system_methods.method_key(
                                                           m["connector"], m.get("cdc_tool")) for m in sys["methods"])}))
        for spec in catalog.live_specs(settings, domain):
            name = spec.object
            s = score(name, spec.description)
            if s is not None:
                hits.append((s, kind_rank["object"], {"kind": "object", "domain": domain, "system": spec.source.system,
                                                       "object": name, "label": name,
                                                       "detail": f"{spec.source.system} · {spec.source.connector}"}))
            for c in [*spec.columns, *(c for t in spec.child_tables for c in t.columns)]:
                s = score(c.name, c.source)
                if s is not None and (s < 3 or len(needle) >= 3):
                    hits.append((s, kind_rank["column"], {"kind": "column", "domain": domain,
                                                           "system": spec.source.system, "object": name,
                                                           "column": c.name, "label": c.name,
                                                           "detail": f"{name} · {c.type}"}))
    hits.sort(key=lambda h: (h[0], h[1], h[2]["label"]))
    return [h[2] for h in hits[:limit]]
