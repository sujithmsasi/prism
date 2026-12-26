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
    from prism.core import catalog, jdbc_source, json_source
    from prism.core.ledger import Ledger

    renamed_to = {new: old for old, new in names.items()}
    moves = []
    children: list[tuple[str, str]] = []  # child tables of JSON objects (D178)
    for obj in catalog._object_paths(settings, domain):
        try:
            spec = catalog.load_object(settings, domain, obj)
        except Exception:  # noqa: BLE001 - an invalid stored spec is reported elsewhere
            continue
        old_system = renamed_to.get(spec.source.system)
        if old_system:
            before = spec.model_copy(update={"source": spec.source.model_copy(update={"system": old_system})})
            moves.append((obj, before.table_name, spec.table_name))
            children += [(a.table_name, b.table_name) for a, b in zip(before.child_specs(), spec.child_specs())]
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
            json_source.rename(settings, old_table, new_table)
            if old_table in state and new_table not in state:
                state[new_table] = state.pop(old_table)
            if layers:
                done.append(f"tables {old_table} -> {new_table}")
        for old_table, new_table in children:
            engine.rename_tables(old_table, new_table)
            ledger.rename_table(old_table, new_table)
    if state:
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return done


# Renaming a source system from the UI (D75) ------------------------------------------------------------

def rename_check(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    """Whether the UI can rename this source system. Every system can be renamed (D75); a seeded one from specs/ is
    renamed in this workspace only, and Reset local data brings the repo name back (D76)."""
    from prism.core import catalog

    dom = catalog.load_domain(settings, domain)
    if system not in {s.name for s in dom.source_systems}:
        raise catalog.NotFound(f"source system {domain}.{system} not found")
    for spec in catalog.live_specs(settings, domain):
        if spec.source.system == system and (why := catalog.waiting_problem(settings, spec)):
            return {"allowed": False, "reason": why, "seeded": _seeded(settings, domain, system)}
    return {"allowed": True, "reason": None, "seeded": _seeded(settings, domain, system)}


def _seeded(settings: Settings, domain: str, system: str) -> bool:
    """The system is defined in the repo's _domain.yaml, not added from the UI."""
    from prism.core import domain_store, local_systems

    return (domain_store.origin(settings, domain) == "repo"
            and system not in {s.name for s in local_systems.load(settings, domain)})


def _objects_of(settings: Settings, domain: str, system: str) -> list[str]:
    from prism.core import catalog

    return [s.object for s in catalog.live_specs(settings, domain) if s.source.system == system]


def rename_system(settings: Settings, domain: str, old: str, new: str) -> dict[str, Any]:
    """Rename a source system, and move what carries its name: the system entry, its objects'
    published specs and drafts (source.system, landing locations), landing folders, local tables (the table name
    holds the system), loaded-file records, runs, run-control keys and jdbc watermarks. The connection setting
    in .env keeps its name. Spark tables cannot be renamed in the local Hadoop catalog: they are dropped and the
    next Spark run rebuilds them (Reprocess); their load state is cleared."""
    from prism.core import catalog, domain_store, jdbc_source, json_source, lifecycle, local_systems, watermarks
    from prism.core.ledger import Ledger
    from prism.core.run_control import RunControl, object_key
    from prism.core.spec import method_only_name
    from prism.engine.spark_iceberg import drop_spark_tables

    new = (new or "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9_]*", new):
        raise lifecycle.LifecycleError("system name must be snake_case (lowercase letters, digits, underscores)")
    if new == old:
        raise lifecycle.LifecycleError("the new name is the same as the current one")
    dom = catalog.load_domain(settings, domain)
    if new in {s.name for s in dom.source_systems}:
        raise lifecycle.LifecycleError(f"{domain} already has a source system named {new}")
    if method_only_name(new):
        raise lifecycle.LifecycleError(method_only_name(new))
    check = rename_check(settings, domain, old)
    if not check["allowed"]:
        raise lifecycle.LifecycleError(check["reason"])

    names = {old: new}
    before = [s for s in catalog.live_specs(settings, domain) if s.source.system == old]
    with catalog._run_lock:
        # The system entry: in the UI-added systems file, or in a domain created from the UI
        if old in {s.name for s in local_systems.load(settings, domain)}:
            systems = local_systems.load(settings, domain)
            path = local_systems._path(settings, domain)
            data = [_swap((s.model_copy(update={"name": new}) if s.name == old else s).model_dump(
                mode="json", exclude_none=True), domain, names) for s in systems]
            import yaml

            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")
        elif _seeded(settings, domain, old):  # the repo file stays; this workspace records the new name (D76)
            from prism.core import local_overrides

            local_overrides.rename_system(settings, domain, old, new)
        else:
            path = domain_store.local_domain_files(settings)[domain]
            text = path.read_text(encoding="utf-8").replace(f"landing/{domain}/{old}/", f"landing/{domain}/{new}/")
            path.write_text(re.sub(rf"(^\s*-?\s*name:\s*){re.escape(old)}\s*$", rf"\g<1>{new}", text, flags=re.M),
                            encoding="utf-8", newline="\n")
        moved = _stored_specs(settings, domain, names) + _landing(settings, domain, names)
        moved += _publish_seeded(settings, domain, names, before)
        ledger, rc = Ledger(settings.warehouse), RunControl(settings.warehouse)
        state_path = jdbc_source._state_path(settings)
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        tables: dict[str, list[str]] = {}
        with catalog.engine_session(settings, "local") as engine:
            for spec in before:
                after = spec.model_copy(update={"source": spec.source.model_copy(update={"system": new})})
                old_t, new_t = spec.table_name, after.table_name
                tables[spec.object] = engine.rename_tables(old_t, new_t) if old_t != new_t else []
                drop_spark_tables(settings, old_t)
                ledger.rename_object(spec.object, spec.object, old_t, new_t)
                ledger.forget_spark_files(old_t)
                rc.rename_key(object_key(spec), object_key(after))
                json_source.rename(settings, old_t, new_t)
                for a, b in zip(spec.child_specs(), after.child_specs()):
                    engine.rename_tables(a.table_name, b.table_name)
                    drop_spark_tables(settings, a.table_name)
                    ledger.rename_table(a.table_name, b.table_name)
                    rc.rename_key(object_key(a), object_key(b))
                watermarks.rename_table(settings, old_t, new_t)
                if old_t in state:
                    state[new_t] = state.pop(old_t)
        if state_path.exists():
            state_path.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    return {"domain": domain, "old": old, "system": new, "objects": [s.object for s in before],
            "tables_renamed": tables, "moved": moved}


def _publish_seeded(settings: Settings, domain: str, names: dict[str, str], specs: list) -> list[str]:
    """Seeded objects that are still the repo baseline get a published version naming the new system, which then
    wins over the file in specs/ (D76). Objects already published from the UI were moved by _stored_specs."""
    import yaml

    from prism.core import lifecycle
    from prism.core.spec_io import dump_object_spec

    done = []
    for spec in specs:
        if lifecycle.latest_published_path(settings, domain, spec.object):
            continue
        data = _swap(yaml.safe_load(dump_object_spec(spec)), domain, names)
        renamed = ", ".join(f"{old} to {new}" for old, new in names.items())
        note = {"change": {"kind": "compatible", "breaking": [], "compatible": [f"source system renamed: {renamed}"]},
                "renamed_system": names}
        version = lifecycle.publish_local(settings, data, spec, note)
        done.append(f"published spec {spec.object}/v{version}.yaml")
    return done


# Deleting a source system from the UI (D76) ------------------------------------------------------------

def delete_system_check(settings: Settings, domain: str, system: str, *,
                        objects: list[str] | None = None) -> dict[str, Any]:
    """Whether the UI can delete this source system: not while a model reads one of its objects. objects: the
    system's objects when the caller has read them already (the system page), so the specs are not read again."""
    from prism.core import modelling

    rename_check(settings, domain, system)  # raises NotFound
    objects = _objects_of(settings, domain, system) if objects is None else objects
    readers = modelling.models_by_input(settings, domain)  # every model read once, not once per object
    used = {o: readers[o] for o in objects if readers.get(o)}
    if used:
        detail = "; ".join(f"{o} (used by {', '.join(m)})" for o, m in used.items())
        return {"allowed": False, "reason": f"Models read objects of this system: {detail}. Change or delete "
                                            "those models first.", "seeded": _seeded(settings, domain, system)}
    return {"allowed": True, "reason": None, "seeded": _seeded(settings, domain, system), "objects": objects}


def delete_system(settings: Settings, domain: str, system: str) -> dict[str, Any]:
    """Delete a source system and every object in it (each as Delete object does: specs, drafts, tables on both
    engines, loaded-file records, load state, watermarks). Landing files stay. A system added from the UI is removed
    from the local store; a seeded one is hidden in this workspace only, until Reset local data (D76)."""
    import yaml

    from prism.core import (
        catalog,
        domain_store,
        lifecycle,
        local_overrides,
        local_systems,
    )

    check = delete_system_check(settings, domain, system)
    if not check["allowed"]:
        raise lifecycle.LifecycleError(check["reason"])
    with catalog._run_lock:
        objects = [catalog.delete_object(settings, domain, o) for o in _objects_of(settings, domain, system)]
        for draft in lifecycle.list_drafts(settings, domain, open_only=True):
            if (draft.get("spec") or {}).get("source", {}).get("system") == system:
                lifecycle.delete_store(settings, domain, draft["object"])
        if system in {s.name for s in local_systems.load(settings, domain)}:
            path = local_systems._path(settings, domain)
            data = [s.model_dump(mode="json", exclude_none=True) for s in local_systems.load(settings, domain)
                    if s.name != system]
            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")
        elif check["seeded"]:
            local_overrides.hide_system(settings, domain, system)
        else:
            path = domain_store.local_domain_files(settings)[domain]
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            data["source_systems"] = [s for s in data.get("source_systems") or [] if s.get("name") != system]
            path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8", newline="\n")
    return {"domain": domain, "system": system, "seeded": check["seeded"],
            "objects": [o["object"] for o in objects]}
