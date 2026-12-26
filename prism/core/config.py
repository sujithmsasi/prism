"""Settings from config.yaml, falling back to config.example.yaml defaults so a fresh clone runs."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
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
    "etl_business_date": "etl_business_date",
}

# SCD2 columns (datalake by standard, base when history is scd2). Logical name -> physical name (D58).
DEFAULT_SCD2_COLUMNS = {
    "effective_from": "record_effective_date",
    "effective_to": "record_expiration_date",
    "is_current": "latest_row_indicator",
}
DEFAULT_SCD2_FLAGS = {"current": "Y", "expired": "N"}
DEFAULT_SCD2_OPEN_END = "9999-12-31T00:00:00+00:00"  # record_expiration_date of a version that is still current


@dataclass
class Settings:
    root: Path
    landing: Path
    warehouse: Path
    specs: Path
    landing_columns: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_LANDING_COLUMNS))
    scd2_columns: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SCD2_COLUMNS))
    scd2_flags: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SCD2_FLAGS))
    scd2_open_end: datetime | None = field(default_factory=lambda: datetime.fromisoformat(DEFAULT_SCD2_OPEN_END))
    engine: str = "local"  # default engine for runs: local (PyIceberg) or spark (D64)
    spark: dict[str, Any] = field(default_factory=dict)  # the spark: block of config.yaml (D64)
    jdbc: dict[str, Any] = field(default_factory=dict)  # the jdbc: block of config.yaml: chunk_rows, profile_rows (D69)
    json_files: dict[str, Any] = field(default_factory=dict)  # the json_files: block: part_records, part_mb, workers (D178)
    salesforce: dict[str, Any] = field(default_factory=dict)  # the salesforce: block of config.yaml: api_version (D110)
    sensitive_data: dict[str, Any] = field(default_factory=dict)  # the sensitive_data: block: labels for the AI guard (D154)
    earlier_columns: dict[str, list[str]] = field(default_factory=dict)  # names a standard column had before (D182)
    freshness: dict[str, Any] = field(default_factory=dict)  # the freshness: block: the standard of each speed (D183)
    day_check: dict[str, Any] = field(default_factory=dict)  # the day_check: block: skip_sources (D204)
    models: dict[str, Any] = field(default_factory=dict)  # the models: block: changed_rows_limit (D192)
    glossary: dict[str, Any] = field(default_factory=dict)  # the glossary: block: folder, source and headings (D195)
    knowledge: dict[str, Any] = field(default_factory=dict)  # the knowledge: block: folder, check_again_months (D221)

    def col(self, logical: str) -> str:
        """Physical name of a landing column, for example col('batch_id')."""
        return self.landing_columns[logical]

    def scd2(self, logical: str) -> str:
        """Physical name of an SCD2 column: effective_from, effective_to or is_current."""
        return self.scd2_columns[logical]


def _resolve(root: Path, value: str) -> Path:
    path = Path(os.path.expandvars(value))
    return path if path.is_absolute() else (root / path).resolve()


LOCAL_SETTINGS_FILE = "settings.local.yaml"  # what the Settings pages save; gitignored


def _saved_columns(root: Path) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Names of the standard columns saved on the Standards page, and the names they had before (D182)."""
    path = root / LOCAL_SETTINGS_FILE
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    block = (data.get("standard_columns") or {}) if isinstance(data, dict) else {}
    names = {str(k): str(v) for k, v in (block.get("names") or {}).items()}
    return names, {str(k): [str(n) for n in v] for k, v in (block.get("earlier") or {}).items()}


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
    scd2 = raw.get("scd2", {}) or {}
    scd2_cols = dict(DEFAULT_SCD2_COLUMNS)
    scd2_cols.update(scd2.get("columns", {}) or {})
    saved, earlier = _saved_columns(root)
    landing_cols.update({k: v for k, v in saved.items() if k in landing_cols})
    scd2_cols.update({k: v for k, v in saved.items() if k in scd2_cols})
    flags = dict(DEFAULT_SCD2_FLAGS)
    flags.update(scd2.get("flags", {}) or {})
    open_end = scd2.get("open_end", DEFAULT_SCD2_OPEN_END)
    if open_end is not None:
        open_end = datetime.fromisoformat(str(open_end))
        if open_end.tzinfo is None:
            open_end = open_end.replace(tzinfo=timezone.utc)
    return Settings(
        root=root,
        landing=_resolve(root, paths.get("landing", "./landing")),
        warehouse=_resolve(root, paths.get("warehouse", "./warehouse")),
        specs=_resolve(root, paths.get("specs", "./specs")),
        landing_columns=landing_cols,
        scd2_columns=scd2_cols,
        scd2_flags=flags,
        scd2_open_end=open_end,
        engine=str(raw.get("engine") or "local"),
        spark=dict(raw.get("spark") or {}),
        jdbc=dict(raw.get("jdbc") or {}),
        json_files=dict(raw.get("json_files") or {}),
        salesforce=dict(raw.get("salesforce") or {}),
        sensitive_data=dict(raw.get("sensitive_data") or {}),
        earlier_columns=earlier,
        freshness=dict(raw.get("freshness") or {}),
        day_check=dict(raw.get("day_check") or {}),
        models=dict(raw.get("models") or {}),
        glossary=dict(raw.get("glossary") or {}),
        knowledge=dict(raw.get("knowledge") or {}),
    )
