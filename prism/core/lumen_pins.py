"""Per-job LUMEN release (D96).

A domain repository link names the domain's default LUMEN release. One job (an object's own job or a run group's
job) may stay on, or move ahead to, another release: a domain mixes technologies, and one job may need an older
release while the rest move on. That choice is a runtime setting of the job, so it lives here and in the job config
PRISM writes, never in the spec, which stays engine-free (D90).

Kept per domain in warehouse/_prism/lumen_pins/<domain>.json:

    {"objects": {"<object>": {"version": "0.1.0", "by": "...", "at": "..."}},
     "run_groups": {"<group>": {...}},
     "models": {"<model>": {...}}}            # D129; only written once a model has a pin

A run group's members run on the group's release inside the group's job; a member's own job keeps its own.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from prism.core import catalog, lifecycle, lumen_releases
from prism.core.config import Settings
from prism.core.repo_link import VERSION, DomainRepo

Kind = Literal["objects", "run_groups", "models"]
_lock = threading.Lock()


class PinError(ValueError):
    """The release cannot be set as asked; the message is safe to show."""


def _path(settings: Settings, domain: str) -> Path:
    return settings.warehouse / "_prism" / "lumen_pins" / f"{domain}.json"


def _read(settings: Settings, domain: str) -> dict[str, dict[str, Any]]:
    path = _path(settings, domain)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    out = {"objects": dict(data.get("objects") or {}), "run_groups": dict(data.get("run_groups") or {})}
    if data.get("models"):  # D129; left out while empty so files written before models keep their bytes
        out["models"] = dict(data["models"])
    return out


def _write(settings: Settings, domain: str, data: dict[str, Any]) -> None:
    path = _path(settings, domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def override(settings: Settings, domain: str, kind: Kind, name: str) -> str | None:
    """The release this one job is pinned to, or None when it follows the domain's default."""
    entry = _read(settings, domain).get(kind, {}).get(name)
    return entry.get("version") if entry else None


def effective(settings: Settings, domain: str, kind: Kind, name: str, repo: DomainRepo) -> tuple[str, str]:
    """The release the job runs on and where it comes from: "job" (its own pin) or "domain" (the link's default)."""
    pinned = override(settings, domain, kind, name)
    return (pinned, "job") if pinned else (repo.lumen_version, "domain")


def set_pin(settings: Settings, domain: str, kind: Kind, name: str, version: str | None) -> dict[str, Any]:
    """Pin one job to a release, or clear the pin (None or empty) so it follows the domain's default again. The
    change reaches the domain repository with the job's next publish."""
    version = (version or "").strip() or None
    if version is not None and not VERSION.match(version):
        raise PinError("the LUMEN release is a release number such as 0.1.0")
    with _lock:
        data = _read(settings, domain)
        data.setdefault(kind, {})
        if version is None:
            data[kind].pop(name, None)
            if kind == "models" and not data[kind]:
                data.pop(kind)
        else:
            data[kind][name] = {"version": version, "by": lifecycle.approver_name(),
                                "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(settings, domain, data)
    return data.get(kind, {}).get(name) or {}


def rename(settings: Settings, domain: str, kind: Kind, old: str, new: str) -> None:
    with _lock:
        data = _read(settings, domain)
        if old in data.get(kind, {}):
            data[kind][new] = data[kind].pop(old)
            _write(settings, domain, data)


def forget(settings: Settings, domain: str, kind: Kind, name: str) -> None:
    with _lock:
        data = _read(settings, domain)
        if data.get(kind, {}).pop(name, None) is not None:
            _write(settings, domain, data)


def describe(settings: Settings, domain: str, kind: Kind, name: str, system: str | None = None,
             repo: DomainRepo | None = None) -> dict[str, Any]:
    """What the object page and the run group page show: the default, the job's own pin, the release it runs on, the
    newest release, and the releases to pick from (LUMEN's own, and any already in use in this domain; D186)."""
    domain_spec = catalog.load_domain(settings, domain)
    if repo is None:
        repo = domain_spec.repository_for(system or "")
    data = _read(settings, domain)
    entry = data.get(kind, {}).get(name) or {}
    default = repo.lumen_version if repo else None
    known = {r.lumen_version for r in domain_spec.repositories}
    known |= {r["version"] for r in lumen_releases.releases(settings)}
    known |= {e.get("version") for group in data.values() for e in group.values() if e.get("version")}
    return {
        "default": default,
        "override": entry.get("version"),
        "effective": entry.get("version") or default,
        "source": "job" if entry.get("version") else "domain",
        "set_by": entry.get("by"),
        "set_at": entry.get("at"),
        "repo": repo.repo if repo else None,
        "known": sorted(known, key=_release_key),
        "latest": lumen_releases.latest(settings),
    }


def _release_key(version: str) -> tuple:
    from prism.core.repo_link import lumen_release

    return (*lumen_release(version), version)


# For the API: one call per job, each checking that the job exists -------------------------------------------------

def object_pin(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    spec = catalog.load_object(settings, domain, obj)  # NotFound for an unknown object
    return describe(settings, domain, "objects", obj, spec.source.system)


def set_object_pin(settings: Settings, domain: str, obj: str, version: str | None) -> dict[str, Any]:
    catalog.load_object(settings, domain, obj)
    set_pin(settings, domain, "objects", obj, version)
    return object_pin(settings, domain, obj)


def group_pin(settings: Settings, domain: str, group: str) -> dict[str, Any]:
    """A run group runs in the repository its members go to; its default is that link's release."""
    from prism.core import run_groups

    spec, _ = run_groups.load_group(settings, domain, group)  # NotFound for an unknown group
    system = ""
    for m in spec.members:
        try:
            system = catalog.load_object(settings, domain, m.object).source.system
            break
        except catalog.NotFound:
            continue
    return describe(settings, domain, "run_groups", group, system)


def set_group_pin(settings: Settings, domain: str, group: str, version: str | None) -> dict[str, Any]:
    from prism.core import run_groups

    run_groups.load_group(settings, domain, group)
    set_pin(settings, domain, "run_groups", group, version)
    return group_pin(settings, domain, group)


def model_pin(settings: Settings, domain: str, model: str) -> dict[str, Any]:
    """A model's job (D129) runs in the repository its publish goes to: the domain's default link."""
    from prism.core import modelling

    modelling.load_model(settings, domain, model)  # NotFound for an unknown model
    return describe(settings, domain, "models", model, "")


def set_model_pin(settings: Settings, domain: str, model: str, version: str | None) -> dict[str, Any]:
    from prism.core import modelling

    modelling.load_model(settings, domain, model)
    set_pin(settings, domain, "models", model, version)
    return model_pin(settings, domain, model)
