"""Who can be named on a request stage (D152).

The people list comes from a source named in config.yaml under `people.source`:

- `prism` (default): the sign-in users in the `auth` section (D47).
- `mock`: the mock directory (D169): made-up users whose roles come from mock groups, per domain.
- `directory`: the organisation's directory (for example Active Directory or Entra ID). Not built yet: picking
  people then fails with a plain message, and requests still work with no one named.

Settings > Access can choose the source (prism.core.access); its choice wins over config.yaml.

Every source returns the same shape, so the requests code never knows where a person came from:
`{"id": stable id, "name": display name, "role": main role}`, and with a directory source also `"roles"`: every
role the person has in the domain asked for. The display name is what the API uses as the actor, so it is what a
request stores. A directory source maps its groups to roles (access.py).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from prism.core import auth
from prism.core.config import Settings

DEFAULT_SOURCE = "prism"


class PeopleUnavailable(RuntimeError):
    """The configured people source cannot list people; the message is safe to show."""


def _prism_users(settings: Settings, _domain: str | None = None) -> list[dict[str, str]]:
    return [{"id": u["username"], "name": u["name"], "role": u["role"]} for u in auth.load_config(settings).users]


def _mock(settings: Settings, domain: str | None = None) -> list[dict[str, Any]]:
    from prism.core import access

    return access.mock_people(settings, domain)


def _directory(_settings: Settings, _domain: str | None = None) -> list[dict[str, str]]:
    raise PeopleUnavailable("Picking people from the company directory is not built yet. Set people.source to "
                            "prism in config.yaml to pick from the PRISM sign-in users.")


SOURCES: dict[str, Callable[..., list[dict[str, Any]]]] = {"prism": _prism_users, "mock": _mock,
                                                          "directory": _directory}


def source(settings: Settings) -> str:
    """The people source in use: the Access page's choice, else config.yaml (D169)."""
    from prism.core import access

    return access.source(settings)


def config_source(settings: Settings) -> str:
    for name in ("config.yaml", "config.example.yaml"):
        path = Path(settings.root) / name
        if path.exists():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            section = raw.get("people") if isinstance(raw, dict) else None
            value = section.get("source") if isinstance(section, dict) else None
            return str(value) if value in SOURCES else DEFAULT_SOURCE
    return DEFAULT_SOURCE


def list_people(settings: Settings, domain: str | None = None) -> list[dict[str, Any]]:
    """Everyone the source knows, sorted by name, with their roles in the domain when the source has roles.
    Raises PeopleUnavailable when the source cannot answer."""
    people = SOURCES[source(settings)](settings, domain)
    return sorted(({"id": str(p["id"]), "name": str(p["name"]), "role": str(p.get("role") or "viewer"),
                    **({"roles": list(p["roles"])} if "roles" in p else {})}
                   for p in people), key=lambda p: p["name"].lower())


def find(settings: Settings, name: str | None) -> dict[str, Any] | None:
    if not name:
        return None
    try:
        return next((p for p in list_people(settings) if p["name"] == name), None)
    except PeopleUnavailable:
        return None
