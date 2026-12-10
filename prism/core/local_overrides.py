"""Local changes to the repo's seeded domain content, kept in this workspace only (D76).

Objects and source systems defined in specs/ can be deleted and source systems renamed from the UI. The repo files
are never touched: the change is recorded beside the other local UI state,

    _prism/overrides/<domain>.json   {"hidden_objects": [...], "hidden_systems": [...], "hidden_models": [...],
                                      "system_names": {old: new},
                                      "details": {owner, description, steward, classification, tags},
                                      "added_methods": {repo system name: [method, ...]}}  (D104)

and applied when the domain and its specs are loaded. "Reset local data" removes it, which brings the seeded
content back; making a change permanent is a pull request on specs/.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from prism.core.config import Settings


def _path(settings: Settings, domain: str) -> Path:
    return settings.warehouse / "_prism" / "overrides" / f"{domain}.json"


def load(settings: Settings, domain: str) -> dict[str, Any]:
    path = _path(settings, domain)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {"hidden_objects": list(data.get("hidden_objects") or []),
            "hidden_systems": list(data.get("hidden_systems") or []),
            "hidden_models": list(data.get("hidden_models") or []),
            "system_names": dict(data.get("system_names") or {}),
            "details": dict(data.get("details") or {}),
            "added_methods": {k: list(v or []) for k, v in (data.get("added_methods") or {}).items()}}


def save(settings: Settings, domain: str, data: dict[str, Any]) -> None:
    path = _path(settings, domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def hide_object(settings: Settings, domain: str, obj: str) -> None:
    data = load(settings, domain)
    if obj not in data["hidden_objects"]:
        data["hidden_objects"].append(obj)
    save(settings, domain, data)


def hide_system(settings: Settings, domain: str, system: str) -> None:
    data = load(settings, domain)
    if system not in data["hidden_systems"]:
        data["hidden_systems"].append(system)
    save(settings, domain, data)


def hide_model(settings: Settings, domain: str, model: str) -> None:
    """Hide a model that lives in the repo (specs/<domain>/models/) in this workspace only (D128)."""
    data = load(settings, domain)
    if model not in data["hidden_models"]:
        data["hidden_models"].append(model)
    save(settings, domain, data)


def rename_system(settings: Settings, domain: str, old: str, new: str) -> None:
    """Record a rename of a repo system; a second rename of the same system replaces the first."""
    data = load(settings, domain)
    original = next((k for k, v in data["system_names"].items() if v == old), old)
    data["system_names"][original] = new
    save(settings, domain, data)


def set_details(settings: Settings, domain: str, details: dict[str, Any]) -> None:
    """Record edited domain details (owner, description, steward, classification, tags) of a repo domain (D77)."""
    data = load(settings, domain)
    data["details"] = details
    save(settings, domain, data)


def add_method(settings: Settings, domain: str, system: str, method: dict[str, Any]) -> None:
    """Record a method added to a repo system (D104), keyed by the system's repo name so a rename keeps it."""
    data = load(settings, domain)
    original = next((k for k, v in data["system_names"].items() if v == system), system)
    methods = [m for m in data["added_methods"].get(original, []) if m.get("connector") != method["connector"]]
    data["added_methods"][original] = [*methods, method]
    save(settings, domain, data)


def apply_to_systems(settings: Settings, domain: str, systems: list) -> list:
    """Repo source systems with this workspace's deletions and renames applied."""
    from prism.core.spec import SystemMethod

    data = load(settings, domain)
    if not (data["hidden_systems"] or data["system_names"] or data["added_methods"]):
        return systems
    names = data["system_names"]
    out = []
    for s in systems:
        name = names.get(s.name, s.name)
        if name in data["hidden_systems"] or s.name in data["hidden_systems"]:
            continue
        recorded = {m.get("connector"): SystemMethod.model_validate(m) for m in data["added_methods"].get(s.name, [])}
        added = [m for c, m in recorded.items() if not s.method(c)]
        changed = [c for c in recorded if s.method(c) and recorded[c] != s.method(c)]  # e.g. named connections (D124)
        methods = [recorded[m.connector] if m.connector in changed else m for m in s.methods] + added
        if name != s.name:
            methods = [m.model_copy(update={"landing_location": m.landing_location.replace(
                f"landing/{domain}/{s.name}/", f"landing/{domain}/{name}/")}) if m.landing_location else m
                for m in methods]
        if name != s.name or added or changed:
            s = s.model_copy(update={"name": name, "methods": methods})
        out.append(s)
    return out
