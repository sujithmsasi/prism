"""The ingestion methods of a source system (D104).

A source system is the business system (D57). It can deliver data in several ways at once, for example CSV files
and Qlik CDC change files, so it lists its methods, each with the settings that depend on the method (landing
folder, connection secret, CDC tool). Each object names its own method as source.connector.

A method is added to a system from the UI where the system is kept:

- a system added from the UI: its entry in _prism/systems/<domain>.yaml (local_systems)
- a seeded system from specs/: recorded in this workspace's overrides (local_overrides, D76); Reset local data
  removes it, and a pull request on specs/ makes it permanent
- a system of a domain created from the UI: the domain's file in the local store
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

import yaml

from prism.core.config import Settings
from prism.core.spec import Connector, SourceSystem, SystemMethod, default_method

CONNECTORS: tuple[str, ...] = Connector.__args__  # type: ignore[attr-defined]


class MethodError(ValueError):
    """A method that cannot be added; the message is safe to show."""


def _where(settings: Settings, domain: str, system: str) -> str:
    from prism.core import domain_store, local_systems

    if system in {s.name for s in local_systems.load(settings, domain)}:
        return "local_system"
    if domain_store.origin(settings, domain) == "repo":
        return "seeded"
    return "local_domain"


def add_method(settings: Settings, domain: str, system: str, connector: str,
               cdc_tool: str | None = None) -> dict[str, Any]:
    """Add a method to a source system with its default settings (spec.default_method). Returns the system."""
    from prism.core import catalog, domain_store, local_overrides, local_systems

    dom = catalog.load_domain(settings, domain)
    match = next((s for s in dom.source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    if connector not in CONNECTORS:
        raise MethodError(f"unknown ingestion method {connector!r}")
    if match.method(connector):
        found = match.method(connector)
        if connector == "cdc" and cdc_tool and found.cdc_tool != cdc_tool:
            raise MethodError(f"{system} already has CDC by {found.cdc_tool}; a system has one CDC tool")
        return match.model_dump(mode="json", exclude_none=True)
    try:
        method = default_method(domain, match, connector, cdc_tool)
    except ValueError as exc:
        raise MethodError(str(exc)) from exc
    data = method.model_dump(mode="json", exclude_none=True)
    where = _where(settings, domain, system)
    if where == "local_system":
        updated = match.model_copy(update={"methods": [*match.methods, method]})
        local_systems.add(settings, domain, updated)
    elif where == "seeded":
        local_overrides.add_method(settings, domain, system, data)
    else:
        path = domain_store.local_domain_files(settings)[domain]
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        systems = []
        for s in raw.get("source_systems") or []:
            if s.get("name") == system:
                current = SourceSystem.model_validate(s)
                s = current.model_copy(update={"methods": [*current.methods, method]}).model_dump(
                    mode="json", exclude_none=True)
            systems.append(s)
        raw["source_systems"] = systems
        path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8", newline="\n")
    after = next(s for s in catalog.load_domain(settings, domain).source_systems if s.name == system)
    return after.model_dump(mode="json", exclude_none=True)


def _replace_method(settings: Settings, domain: str, system: str, method: SystemMethod) -> None:
    """Write a changed method back wherever the system lives: a local system, a local domain's file, or this
    workspace's overrides of a repo system."""
    from prism.core import catalog, domain_store, local_overrides, local_systems

    match = next((s for s in catalog.load_domain(settings, domain).source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    methods = [method if m.connector == method.connector else m for m in match.methods]
    where = _where(settings, domain, system)
    if where == "local_system":
        local_systems.add(settings, domain, match.model_copy(update={"methods": methods}))
    elif where == "seeded":
        local_overrides.add_method(settings, domain, system, method.model_dump(mode="json", exclude_none=True))
    else:
        path = domain_store.local_domain_files(settings)[domain]
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        systems = []
        for s in raw.get("source_systems") or []:
            if s.get("name") == system:
                current = SourceSystem.model_validate(s)
                s = current.model_copy(update={"methods": [method if m.connector == method.connector else m
                                                           for m in current.methods]}).model_dump(
                    mode="json", exclude_none=True)
            systems.append(s)
        raw["source_systems"] = systems
        path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8", newline="\n")


def add_connection(settings: Settings, domain: str, system: str, name: str, description: str | None = None
                   ) -> dict[str, Any]:
    """Add a named Salesforce connection to the system (D124), with its own secret name
    PRISM_<SYSTEM>_<NAME>_URL. Returns the system."""
    from prism.core import catalog
    from prism.core.spec import NamedConnection

    match = next((s for s in catalog.load_domain(settings, domain).source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    method = match.method("salesforce")
    if method is None:
        raise MethodError(f"{system} has no Salesforce method")
    stem = "PRISM_" + re.sub(r"[^A-Z0-9]+", "_", f"{system}_{name}".upper()).strip("_")
    taken = {method.connection_ref, *(c.connection_ref for c in method.connections or [])}
    ref, n = f"{stem}_URL", 2
    while ref in taken:
        ref, n = f"{stem}_{n}_URL", n + 1
    try:
        named = NamedConnection(name=name, connection_ref=ref, description=description or None)
        updated = SystemMethod.model_validate({**method.model_dump(), "connections": [
            *(c.model_dump() for c in method.connections or []), named.model_dump()]})
    except ValueError as exc:
        errors = getattr(exc, "errors", None)
        message = errors()[0]["msg"].removeprefix("Value error, ") if callable(errors) else str(exc)
        raise MethodError(message) from exc
    _replace_method(settings, domain, system, updated)
    after = next(s for s in catalog.load_domain(settings, domain).source_systems if s.name == system)
    return after.model_dump(mode="json", exclude_none=True)


def remove_connection(settings: Settings, domain: str, system: str, name: str) -> dict[str, Any]:
    """Remove a named Salesforce connection that no object or draft uses, and forget its saved secret."""
    from prism.core import catalog, lifecycle, secret_store
    from prism.core.spec_io import load_object_spec

    match = next((s for s in catalog.load_domain(settings, domain).source_systems if s.name == system), None)
    if match is None:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    method = match.method("salesforce")
    named = next((c for c in ((method.connections or []) if method else []) if c.name == name), None)
    if named is None:
        raise MethodError(f"{system} has no Salesforce connection named {name}")
    users = [o for o, path in catalog._object_paths(settings, domain).items()
             if (src := load_object_spec(path).source).connector == "salesforce" and src.system == system
             and getattr(src, "connection", None) == name]
    users += [d["object"] for d in lifecycle.list_drafts(settings, domain, open_only=True)
              if ((d.get("spec") or {}).get("source") or {}).get("connection") == name
              and ((d.get("spec") or {}).get("source") or {}).get("system") == system]
    if users:
        raise MethodError(f"{', '.join(sorted(set(users)))} read through {name}; move them to another connection "
                          "first")
    updated = method.model_copy(update={"connections": [c for c in method.connections or [] if c.name != name]})
    _replace_method(settings, domain, system, updated)
    secret_store.put(settings, named.connection_ref, None)
    after = next(s for s in catalog.load_domain(settings, domain).source_systems if s.name == system)
    return after.model_dump(mode="json", exclude_none=True)


def method_key(connector: str, cdc_tool: str | None = None) -> str:
    """The method as one word, the way the UI filters on it: file_csv, jdbc, cdc_qlik, cdc_aws_dms, kafka..."""
    return f"cdc_{cdc_tool or 'qlik'}" if connector == "cdc" else connector


def object_method(system: SourceSystem | None, connector: str) -> str:
    method: SystemMethod | None = system.method(connector) if system else None
    return method_key(connector, method.cdc_tool if method else None)


def methods_view(system: SourceSystem, objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The system's methods for its page: each method's settings and how many objects use it. A method that
    objects use but the system does not list (a spec written by hand) is shown too, marked not configured."""
    counts = Counter(o.get("connector") for o in objects)
    out = [{**m.model_dump(mode="json", exclude={"connections"} if m.connections is None else None),
            "method": method_key(m.connector, m.cdc_tool),
            "object_count": counts.pop(m.connector, 0), "configured": True} for m in system.methods]
    for connector, n in sorted(counts.items(), key=lambda kv: str(kv[0])):
        if connector:
            out.append({"connector": connector, "cdc_tool": None, "landing_location": None, "connection_ref": None,
                        "method": method_key(connector), "object_count": n, "configured": False})
    return out
