"""Settings from config.yaml, falling back to config.example.yaml defaults so a fresh clone runs."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_LANDING_COLUMNS = {
    "batch_id": "batch_id",
    "load_timestamp": "load_timestamp",
    "record_hash": "record_hash",
    "op_type": "op_type",
    "schema_version": "schema_version",
    "source_file": "source_file",
}


@dataclass
class Settings:
    root: Path
    landing: Path
    warehouse: Path
    specs: Path
    landing_columns: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LANDING_COLUMNS))

    def col(self, logical: str) -> str:
        """Physical name of a landing column, for example col('batch_id')."""
        return self.landing_columns[logical]


def _resolve(root: Path, value: str) -> Path:
    path = Path(os.path.expandvars(value))
    return path if path.is_absolute() else (root / path).resolve()


def load_settings(root: str | Path | None = None, config_file: str | Path | None = None) -> Settings:
    root = Path(root or os.environ.get("PRISM_ROOT") or REPO_ROOT).resolve()
    candidates = [Path(config_file)] if config_file else [root / "config.yaml", root / "config.example.yaml"]
    raw: dict[str, Any] = {}
    for candidate in candidates:
        if candidate.exists():
            raw = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
            break
    paths = raw.get("paths", {}) or {}
    landing_cols = dict(DEFAULT_LANDING_COLUMNS)
    landing_cols.update(raw.get("landing_columns", {}) or {})
    return Settings(
        root=root,
        landing=_resolve(root, paths.get("landing", "./landing")),
        warehouse=_resolve(root, paths.get("warehouse", "./warehouse")),
        specs=_resolve(root, paths.get("specs", "./specs")),
        landing_columns=landing_cols,
    )
