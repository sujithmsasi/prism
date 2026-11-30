"""Where domain specs live (D44).

Domains in the repo are files at specs/<domain>/_domain.yaml and are read-only from the UI. Domains created
from the UI are files in the local store, warehouse/_prism/domains/<domain>.yaml, next to the spec drafts and
published versions (D27). "Reset local data" removes them, like every other local change.

This module only knows paths, so catalog and domains can both import it.
"""

from __future__ import annotations

from pathlib import Path

from prism.core.config import Settings

DOMAIN_FILE = "_domain.yaml"


def local_dir(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "domains"


def repo_domain_files(settings: Settings) -> dict[str, Path]:
    if not settings.specs.exists():
        return {}
    return {p.parent.name: p for p in sorted(settings.specs.glob(f"*/{DOMAIN_FILE}"))}


def local_domain_files(settings: Settings) -> dict[str, Path]:
    folder = local_dir(settings)
    if not folder.exists():
        return {}
    return {p.stem: p for p in sorted(folder.glob("*.yaml"))}


def domain_files(settings: Settings) -> dict[str, Path]:
    """Every domain's spec file; a repo domain wins over a local one with the same name."""
    return dict(sorted({**local_domain_files(settings), **repo_domain_files(settings)}.items()))


def origin(settings: Settings, domain: str) -> str | None:
    if domain in repo_domain_files(settings):
        return "repo"
    if domain in local_domain_files(settings):
        return "local"
    return None
