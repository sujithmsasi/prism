"""Domain onboarding and the all-domains page (D46).

A domain created from the UI is validated by DomainSpec and written to the local store (domain_store).
Repo domains stay read-only here: they change through a pull request on specs/.
"""

from __future__ import annotations

from typing import Any

import yaml
from pydantic import ValidationError

from prism.core import activity, catalog, domain_store, lifecycle, navigation
from prism.core.config import Settings
from prism.core.spec import METHOD_FIELDS, DomainSpec, default_method, method_only_name
from prism.core.system_methods import CONNECTORS


class DomainError(ValueError):
    """A domain that cannot be created or deleted; the message is safe to show."""


def _clean(data: dict[str, Any]) -> dict[str, Any]:
    """Trim strings, drop empty optional values and fill connector defaults the form leaves blank."""
    out: dict[str, Any] = {k: (v.strip() if isinstance(v, str) else v) for k, v in data.items()}
    for k in ("description", "steward", "classification"):
        if out.get(k) in ("", None):
            out.pop(k, None)
    out["tags"] = sorted({t.strip().lower() for t in out.get("tags") or [] if isinstance(t, str) and t.strip()})
    out.setdefault("spec_version", 1)
    systems = []
    for raw in out.get("source_systems") or []:
        s = {k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items() if v not in ("", None)}
        name = s.get("name", "")
        # One method in the flat form (connector, landing_location, ...), or a list of methods (D104)
        flat = {k: s.pop(k) for k in METHOD_FIELDS if k in s}
        methods = ([flat] if flat else []) + [
            {k: (v.strip() if isinstance(v, str) else v) for k, v in m.items() if v not in ("", None)}
            for m in s.pop("methods", None) or [] if isinstance(m, dict)]
        for i, m in enumerate(methods):
            connector = m.get("connector")
            if connector not in CONNECTORS:
                continue  # validation names the bad value
            defaults = default_method(out.get("domain", "") or "domain", name or "system", connector,
                                      m.get("cdc_tool"), others=methods[:i]).model_dump(exclude_none=True)
            if connector != "cdc":
                m.pop("cdc_tool", None)
            methods[i] = {**defaults, **m}
        s["methods"] = methods
        systems.append(s)
    out["source_systems"] = systems
    repos = []
    for raw in out.get("repositories") or []:
        if not isinstance(raw, dict):
            continue
        r = {k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items()}
        r = {k: v for k, v in r.items() if v not in ("", None) or k == "root"}
        if r.get("repo"):  # a blank row in the form is ignored
            repos.append(r)
    if repos or "repositories" in out:
        out["repositories"] = repos
    return out


def _errors(exc: ValidationError) -> list[dict[str, Any]]:
    return [{"loc": [str(p) for p in e["loc"]], "msg": e["msg"].removeprefix("Value error, ")} for e in exc.errors()]


def preview(settings: Settings, data: dict[str, Any]) -> dict[str, Any]:
    """Validate a new domain: field errors, or the YAML that would be saved."""
    cleaned = _clean(data)
    try:
        spec = DomainSpec.model_validate(cleaned)
    except ValidationError as exc:
        return {"valid": False, "errors": _errors(exc), "yaml": None}
    errors = [{"loc": ["source_systems", str(i), "name"], "msg": msg} for i, s in enumerate(spec.source_systems)
              if (msg := method_only_name(s.name))]
    if domain_store.origin(settings, spec.domain):
        errors.append({"loc": ["domain"], "msg": f"a domain named {spec.domain} already exists"})
    return {"valid": not errors, "errors": errors, "yaml": dump(spec)}


def dump(spec: DomainSpec) -> str:
    return yaml.safe_dump(spec.model_dump(mode="json", exclude_none=True, exclude_defaults=False),
                          sort_keys=False, allow_unicode=True)


def create(settings: Settings, data: dict[str, Any], actor: str | None = None) -> dict[str, Any]:
    result = preview(settings, data)
    if not result["valid"]:
        raise DomainError("; ".join(f"{'.'.join(e['loc'])}: {e['msg']}" for e in result["errors"]))
    spec = DomainSpec.model_validate(_clean(data))
    folder = domain_store.local_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    header = f"# Created from the PRISM UI by {actor or 'local user'} on {activity.now()}. Local store (D46).\n"
    (folder / f"{spec.domain}.yaml").write_text(header + result["yaml"], encoding="utf-8", newline="\n")
    activity.record(settings, "domain_created", actor, f"Created domain {spec.domain}", domain=spec.domain)
    return {**spec.model_dump(mode="json"), "origin": "local"}


EDITABLE = ("owner", "description", "steward", "classification", "tags", "repositories")


def update(settings: Settings, domain: str, data: dict[str, Any], actor: str | None = None) -> dict[str, Any]:
    """Edit a domain's details (D77). A domain created in the UI is rewritten in the local store; a repo domain keeps
    its _domain.yaml and the edit is kept in this workspace (local overrides, like D76) until Reset local data.
    Source systems are added, renamed and deleted with their own actions."""
    origin = domain_store.origin(settings, domain)
    if origin is None:
        raise catalog.NotFound(f"domain {domain!r} not found")
    current = catalog.load_domain(settings, domain)
    details = {k: v for k, v in _clean({**data, "domain": domain}).items() if k in EDITABLE}
    for k in ("description", "steward", "classification"):
        details.setdefault(k, None)
    details.setdefault("tags", [])
    if data.get("repositories") is None:  # left out: keep the links the domain has (D84)
        details["repositories"] = [r.model_dump(mode="json") for r in current.repositories]
    if not (details.get("owner") or "").strip():
        raise DomainError("owner: the domain needs an owner")
    try:
        checked = DomainSpec.model_validate({**current.model_dump(mode="json"), **details})
    except ValidationError as exc:
        raise DomainError("; ".join(f"{'.'.join(e['loc'])}: {e['msg']}" for e in _errors(exc))) from exc
    details["repositories"] = [r.model_dump(mode="json") for r in checked.repositories]  # default filled in
    if origin == "repo":
        from prism.core import local_overrides

        local_overrides.set_details(settings, domain, details)
    else:
        path = domain_store.local_domain_files(settings)[domain]
        text = path.read_text(encoding="utf-8")
        header = "".join(line + "\n" for line in text.splitlines() if line.startswith("#"))
        raw = yaml.safe_load(text) or {}
        raw.update({k: v for k, v in details.items() if v not in (None, [])})
        for k, v in details.items():
            if v in (None, []):
                raw.pop(k, None)
        spec = DomainSpec.model_validate(raw)
        path.write_text(header + dump(spec), encoding="utf-8", newline="\n")
    activity.record(settings, "domain_updated", actor, f"Edited domain {domain}", domain=domain)
    return {**catalog.load_domain(settings, domain).model_dump(mode="json"), "origin": origin}


def delete(settings: Settings, domain: str, actor: str | None = None) -> dict[str, Any]:
    origin = domain_store.origin(settings, domain)
    if origin is None:
        raise catalog.NotFound(f"domain {domain!r} not found")
    if origin == "repo":
        raise DomainError(f"{domain} is defined in the repo (specs/{domain}/); change it with a pull request")
    has_objects = any(d["domain"] == domain and d["object_count"] for d in catalog.list_domains(settings))
    if has_objects or lifecycle.list_drafts(settings, domain, open_only=True):
        raise DomainError(f"{domain} still has objects or open drafts; reset local data to remove everything")
    domain_store.local_domain_files(settings)[domain].unlink()
    activity.record(settings, "domain_deleted", actor, f"Deleted domain {domain}", domain=domain)
    return {"deleted": domain}


def portfolio(settings: Settings) -> list[dict[str, Any]]:
    """One card per domain for the all-domains page."""
    cards = []
    for d in catalog.list_domains(settings):
        page = navigation.domain_page(settings, d["domain"])
        cards.append({
            "domain": d["domain"], "owner": d["owner"], "description": d.get("description"),
            "steward": d.get("steward"), "classification": d.get("classification"), "tags": d.get("tags") or [],
            "origin": d["origin"], "kpis": page["kpis"],
            "health": navigation.system_health([{"health": s["health"]} for s in page["systems"]
                                                if s["object_count"]]),
            "systems": [{"name": s["name"], "methods": s["methods"], "object_count": s["object_count"]}
                        for s in page["systems"]],
            "needs_attention": len(page["needs_attention"]),
        })
    return cards
