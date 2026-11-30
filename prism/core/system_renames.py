"""One-time move of local data after the seeded source systems were renamed to business names (D57).

A source system is the business system (erp_core); JDBC, files or CDC is only how it is ingested. The seeded
systems were named after their method, so they were renamed. Table names contain the system name, so a local
warehouse built before the rename still holds the old tables. This moves, once, everything that carries the old
name: tables, run history and loaded-file ledger, JDBC watermarks, specs published or drafted from the UI,
landing folders and the connection setting in .env. A marker file stops it running twice.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from prism.core.config import Settings

log = logging.getLogger(__name__)

RENAMED: dict[str, dict[str, str]] = {
    "finance_accounting": {"jdbc_extract_system": "erp_core", "eft_files": "bank_gateway",
                           "cdc_feed": "finance_ledger"},
}
ENV_RENAMED = {"PRISM_JDBC_EXTRACT_URL": "PRISM_ERP_CORE_URL"}


def _marker(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "system_renames.json"


def migrate(settings: Settings) -> list[str]:
    """Run the move if it has not run yet; returns what was moved. Never raises: a failure is logged."""
    if _marker(settings).exists():
        return []
    try:
        done = _migrate(settings)
    except Exception:  # noqa: BLE001 - startup must not fail; the old data stays where it was
        log.exception("moving local data to the renamed source systems failed")
        return []
    if settings.warehouse.exists():
        _marker(settings).parent.mkdir(parents=True, exist_ok=True)
        _marker(settings).write_text(json.dumps({"renamed": RENAMED, "moved": done}, indent=2), encoding="utf-8")
    return done


def _migrate(settings: Settings) -> list[str]:
    from prism.core import local_systems

    done: list[str] = []
    for old, new in ENV_RENAMED.items():
        value = local_systems.env_file_value(settings, old)
        if value and not local_systems.env_file_value(settings, new):
            local_systems.write_env(settings, new, value)
            done.append(f".env {old} -> {new}")
    if not settings.warehouse.exists():
        return done
    for domain, names in RENAMED.items():
        done += _stored_specs(settings, domain, names)
        done += _landing(settings, domain, names)
        done += _tables(settings, domain, names)
    return done


def _swap(value: Any, domain: str, names: dict[str, str]) -> Any:
    """The spec data with old system names replaced: source.system and landing locations."""
    if isinstance(value, dict):
        return {k: (names.get(v, v) if k == "system" and isinstance(v, str) else _swap(v, domain, names))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_swap(v, domain, names) for v in value]
    if isinstance(value, str):
        for old, new in names.items():
            value = value.replace(f"landing/{domain}/{old}/", f"landing/{domain}/{new}/")
    return value


def _stored_specs(settings: Settings, domain: str, names: dict[str, str]) -> list[str]:
    done = []
    pattern = re.compile(r"^(\s*system:\s*)(" + "|".join(map(re.escape, names)) + r")\s*$", re.M)
    published = settings.warehouse / "_prism" / "published" / domain
    for path in sorted(published.glob("*/v*.yaml")) if published.exists() else []:
        text = path.read_text(encoding="utf-8")
        new = pattern.sub(lambda m: m.group(1) + names[m.group(2)], text)
        for old, renamed in names.items():
            new = new.replace(f"landing/{domain}/{old}/", f"landing/{domain}/{renamed}/")
        if new != text:
            path.write_text(new, encoding="utf-8")
            done.append(f"published spec {path.parent.name}/{path.name}")
    drafts = settings.warehouse / "_prism" / "drafts"
    for path in sorted(drafts.glob("*.json")) if drafts.exists() else []:
        draft = json.loads(path.read_text(encoding="utf-8"))
        if draft.get("domain") not in (None, domain):
            continue
        moved = _swap(draft, domain, names)
        if moved != draft:
            path.write_text(json.dumps(moved, indent=2, default=str), encoding="utf-8")
            done.append(f"draft {path.stem}")
    return done


def _landing(settings: Settings, domain: str, names: dict[str, str]) -> list[str]:
    done = []
    for old, new in names.items():
        src, dst = settings.landing / domain / old, settings.landing / domain / new
        if src.is_dir() and not dst.exists():
            src.rename(dst)
            done.append(f"landing {old} -> {new}")
    return done


def _tables(settings: Settings, domain: str, names: dict[str, str]) -> list[str]:
    from prism.core import catalog, jdbc_source
    from prism.core.ledger import Ledger

    renamed_to = {new: old for old, new in names.items()}
    moves = []
    for obj in catalog._object_paths(settings, domain):
        try:
            spec = catalog.load_object(settings, domain, obj)
        except Exception:  # noqa: BLE001 - an invalid stored spec is reported elsewhere
            continue
        old_system = renamed_to.get(spec.source.system)
        if old_system:
            before = spec.model_copy(update={"source": spec.source.model_copy(update={"system": old_system})})
            moves.append((obj, before.table_name, spec.table_name))
    if not moves:
        return []
    done = []
    ledger = Ledger(settings.warehouse)
    state_path = jdbc_source._state_path(settings)
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    with catalog.engine_session(settings) as engine:
        for obj, old_table, new_table in moves:
            layers = engine.rename_tables(old_table, new_table)
            ledger.rename_object(obj, obj, old_table, new_table)
            if old_table in state and new_table not in state:
                state[new_table] = state.pop(old_table)
            if layers:
                done.append(f"tables {old_table} -> {new_table}")
    if state:
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return done
