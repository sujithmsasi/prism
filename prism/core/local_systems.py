"""Source systems added from the UI, and connection URLs kept out of specs (D49).

A source system added from the UI is stored under the warehouse, beside UI drafts and published specs:

    _prism/systems/<domain>.yaml      (same fields as source_systems in _domain.yaml)

The domain's committed _domain.yaml stays the baseline; local systems are appended to it when a domain is
loaded. Resetting local data removes them, like every other UI change.

Connection URLs never go into a spec. A jdbc system names an env var in connection_ref; the URL is read
from the environment or from the gitignored .env file, and the UI writes it to .env, write-only.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

from prism.core.config import Settings
from prism.core.spec import DomainSpec, SourceSystem


def _path(settings: Settings, domain: str) -> Path:
    return settings.warehouse / "_prism" / "systems" / f"{domain}.yaml"


def load(settings: Settings, domain: str) -> list[SourceSystem]:
    path = _path(settings, domain)
    if not path.exists():
        return []
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [SourceSystem.model_validate(item) for item in raw]


def merge(settings: Settings, spec: DomainSpec) -> DomainSpec:
    """The domain with its UI-added systems appended (a name already in _domain.yaml wins)."""
    extra = [s for s in load(settings, spec.domain) if s.name not in {x.name for x in spec.source_systems}]
    if not extra:
        return spec
    return spec.model_copy(update={"source_systems": [*spec.source_systems, *extra]})


def add(settings: Settings, domain: str, system: SourceSystem) -> None:
    systems = [s for s in load(settings, domain) if s.name != system.name] + [system]
    path = _path(settings, domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = [s.model_dump(mode="json", exclude_none=True) for s in systems]
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")


# .env values ----------------------------------------------------------------------------------------

def _env_file(settings: Settings) -> Path:
    return settings.root / ".env"


def env_file_value(settings: Settings, name: str) -> str | None:
    path = _env_file(settings)
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip().removeprefix("export ").strip() == name:
            return value.strip().strip("\"'") or None
    return None


def env_value(settings: Settings, name: str) -> tuple[str | None, str | None]:
    """(value, where it came from: 'env' or '.env'). The process environment wins over .env."""
    if os.environ.get(name):
        in_file = env_file_value(settings, name)
        return os.environ[name], ".env" if in_file == os.environ[name] else "env"
    in_file = env_file_value(settings, name)
    return (in_file, ".env") if in_file else (None, None)


def write_env(settings: Settings, name: str, value: str | None) -> None:
    """Set or clear one line in .env (other lines kept) and in the running process."""
    value = (value or "").strip()
    path = _env_file(settings)
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    kept, replaced = [], False
    for line in lines:
        key = line.strip().partition("=")[0].strip().removeprefix("export ").strip()
        if key == name and "=" in line:
            if value and not replaced:
                kept.append(f"{name}={value}")
            replaced = True
            continue
        kept.append(line)
    if value and not replaced:
        kept.append(f"{name}={value}")
    path.write_text("\n".join(kept) + "\n", encoding="utf-8", newline="\n")
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)
