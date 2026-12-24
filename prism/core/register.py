"""The table register (D183): every published table of a domain with its owner, speed, expected refresh, the masters
and marts that use it, and flags where the speed looks wrong.

It reads specs only, never tables, so it says what is expected and not whether a table is late now. The page, the
CLI and the export for a freshness dashboard all use `register`.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from datetime import datetime, timezone
from typing import Any

from prism.core import catalog, day_check, freshness, live_model, modelling
from prism.core.config import Settings
from prism.core.model_spec import ModelSpec, reads_live
from prism.core.spec import ObjectSpec

CONTRACT = "prism-register/v1"
END_LAYERS = ("master", "mart")  # the tables people read; a fast speed must serve one of them
SPEED_FLAGS = ("fast_unused", "faster_than_users", "slow_input", "slower_than_speed", "many_live_values")
PLACEHOLDER_OWNERS = {"", "owner", "domain owner", "data owner", "tbd", "to be decided", "unknown", "none", "n/a"}
EXPORT_COLUMNS = ("domain", "layer", "table", "name", "kind", "system", "owner", "speed", "refresh_every",
                  "refresh_every_iso", "allowed_delay", "allowed_delay_iso", "used_by", "masters_and_marts", "flags",
                  "flag_text")


def real_owner(value: str | None) -> bool:
    """False for a blank or a stand-in such as "domain owner", which new specs start with."""
    return (value or "").strip().lower() not in PLACEHOLDER_OWNERS


def register(settings: Settings, domain: str) -> dict[str, Any]:
    dom = catalog.load_domain(settings, domain)
    specs = catalog.live_specs(settings, domain)
    models, drafts = _published_models(settings, domain)
    standards = freshness.standards(settings)
    readers = _readers(models)
    words = day_check.last_words(settings, domain)

    def row(kind: str, name: str, table: str, layer: str, spec: ObjectSpec | ModelSpec, **more: Any) -> dict[str, Any]:
        own = real_owner(spec.owner)
        return {"kind": kind, "name": name, "table": table, "layer": layer, "description": spec.description,
                "owner": spec.owner if own else dom.owner if real_owner(dom.owner) else None,
                "owner_from": "spec" if own else "domain" if real_owner(dom.owner) else None,
                **freshness.effective(settings, spec.freshness_tier, spec.refresh, standards),
                "system": None, "used_by": [], "feeds": [], "flags": [], "day_check": words.get((layer, name)), **more}

    rows: list[dict[str, Any]] = []
    for spec in specs:
        main = row("object", spec.object, spec.table_name, "datalake", spec, system=spec.source.system,
                   **_users(models, readers, ("object", spec.object)))
        children = [row("child_table", c.object, c.table_name, "datalake", c, system=spec.source.system,
                        parent=spec.object, **_users(models, readers, ("object", c.object)))
                    for c in spec.child_specs()]
        rows += [main, *children]
        if spec.base.enabled:  # its own table with the same rows; models read the datalake, so no users are known
            rows.append(row("base_copy", spec.object, spec.table_name, "base", spec, system=spec.source.system))
        # One load fills the object and its child tables, so a used child table is reason enough for the speed.
        feeds = _merged([f for r in (main, *children) for f in r["feeds"]])
        main["flags"] = _speed_flags(main, feeds, models, standards)
    for name, spec in models.items():
        r = row("model", name, spec.table_name, spec.layer, spec, **_users(models, readers, ("model", name)))
        r["flags"] = _speed_flags(r, r["feeds"], models, standards)
        if reads_live(spec) and (n := len(live_model.value_columns(settings, spec))) > live_model.MANY_VALUES:
            r["flags"].append(_flag("many_live_values", f"This live mart has {n} values, and works all of them out in each "
                                                        f"run. Keep up to {live_model.MANY_VALUES}, so that a run stays "
                                                        "short."))
        rows.append(r)
    _slow_inputs(settings, rows, models)
    for r in rows:
        if r["kind"] in ("child_table", "base_copy"):
            continue  # speed and owner are set on the object, which carries the flags
        if r["speed"] is None:
            r["flags"].append(_flag("no_speed", "No latency is set. Choose one, so that people know when to expect "
                                                "new data."))
        if r["owner"] is None:
            r["flags"].append(_flag("no_owner", "No owner is named. Name one on the spec, or on the domain to cover "
                                                "all its tables."))
    return {"domain": domain, "domain_owner": dom.owner if real_owner(dom.owner) else None, "standards": standards,
            "tables": rows, "summary": _summary(rows), "draft_models": drafts}


def _published_models(settings: Settings, domain: str) -> tuple[dict[str, ModelSpec], list[str]]:
    """Published models by name, and the names of models that are only a draft. An unreadable one is left out (D72)."""
    models, drafts = {}, []
    for name in modelling.model_names(settings, domain):
        try:
            models[name], _ = modelling.load_model(settings, domain, name, prefer_draft=False)
        except catalog.NotFound:
            drafts.append(name)
        except Exception as exc:  # noqa: BLE001 - one unreadable model must not fail the page
            logging.getLogger("prism").warning("model %s.%s is not in the register: %s", domain, name, exc)
    return models, drafts


def _readers(models: dict[str, ModelSpec]) -> dict[tuple[str, str], list[str]]:
    """(kind, name) of a table -> the models that read it."""
    out: dict[tuple[str, str], list[str]] = {}
    for name, spec in models.items():
        for key in dict.fromkeys((i.kind, i.ref) for i in spec.inputs):
            out.setdefault(key, []).append(name)
    return out


def _users(models: dict[str, ModelSpec], readers: dict[tuple[str, str], list[str]], table: tuple[str, str]
           ) -> dict[str, Any]:
    """Who reads this table: directly (`used_by`), and every master and mart it reaches (`feeds`)."""
    direct = readers.get(table, [])
    seen, todo = set(), list(direct)
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo += readers.get(("model", name), [])
    seen.discard(table[1] if table[0] == "model" else "")  # two models that read each other
    return {"used_by": [_user(models, n) for n in sorted(direct)],
            "feeds": [_user(models, n) for n in sorted(seen) if models[n].layer in END_LAYERS]}


def _user(models: dict[str, ModelSpec], name: str) -> dict[str, Any]:
    return {"model": name, "layer": models[name].layer}


def _merged(users: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return list({u["model"]: u for u in users}.values())


def _flag(code: str, message: str) -> dict[str, str]:
    return {"code": code, "kind": "speed" if code in SPEED_FLAGS else "details", "message": message}


def _speed_flags(row: dict[str, Any], feeds: list[dict[str, Any]], models: dict[str, ModelSpec],
                 standards: dict[str, dict[str, str | None]]) -> list[dict[str, str]]:
    speed = row["speed"]
    if speed is None:
        return []
    label = freshness.TIER_LABELS[speed]
    out = []
    # Masters and marts are the end use themselves, and people read them directly, so only what feeds them is checked.
    if speed != "end_of_day" and row["layer"] not in END_LAYERS:
        speeds = [models[f["model"]].freshness_tier for f in feeds]
        if not feeds:
            out.append(_flag("fast_unused", f"The latency is {label}, but no published master or mart uses this table. "
                                            "Change it to End of day, or publish the model that needs it."))
        elif None not in speeds:
            fastest = max(speeds, key=freshness.rank)
            if freshness.rank(fastest) < freshness.rank(speed):
                out.append(_flag("faster_than_users", f"The latency is {label}, but the masters and marts that use it "
                                                      f"are {freshness.TIER_LABELS[fastest]} at most. A slower refresh "
                                                      "would be enough."))
    slowest = standards[speed]["slowest"]
    if slowest and freshness.minutes(row["every"]) > freshness.minutes(slowest):
        out.append(_flag("slower_than_speed", f"The latency is {label}, but the refresh is every {row['every']}. "
                                              f"The slowest refresh allowed for it is every {slowest}."))
    return out


def _slow_inputs(settings: Settings, rows: list[dict[str, Any]], models: dict[str, ModelSpec]) -> None:
    """Flag each fast model that reads a table refreshed less often than itself. A live input reads the objects behind it,
    so those count, and not the model that it follows (D211)."""
    tables = {("model" if r["kind"] == "model" else "object", r["name"]): r for r in rows if r["kind"] != "base_copy"}
    for r in rows:
        if r["kind"] != "model" or r["speed"] in (None, "end_of_day"):
            continue
        inputs = [tables.get(key) for key in _read_from(settings, models[r["name"]])]
        slow = [i for i in inputs if i and i["every"] and freshness.minutes(i["every"]) > freshness.minutes(r["every"])]
        if slow:
            listed = ", ".join(f"{i['name']} (every {i['every']})" for i in slow)
            r["flags"].append(_flag("slow_input", f"This table is refreshed every {r['every']}, but it reads slower "
                                                  f"tables: {listed}. This is fine only for data that rarely changes."))


def _read_from(settings: Settings, spec: ModelSpec) -> list[tuple[str, str]]:
    out = [(i.kind, i.ref) for i in spec.inputs if i.read != "live"]
    try:
        out += [("object", ref) for ref in live_model.sources(settings, spec)]
    except catalog.NotFound:  # a model behind it was deleted: its page says so
        pass
    return list(dict.fromkeys(out))


def _summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    speeds = {tier: sum(1 for r in rows if r["speed"] == tier) for tier in freshness.TIERS}
    return {"tables": len(rows), "speeds": {**speeds, "not_set": sum(1 for r in rows if r["speed"] is None)},
            **{f"to_check_{kind}": sum(1 for r in rows if any(f["kind"] == kind for f in r["flags"]))
               for kind in ("speed", "details")}}


# Export ------------------------------------------------------------------------------------------

def export_rows(reg: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"domain": reg["domain"], **{k: r[k] for k in ("layer", "table", "name", "kind", "system", "owner", "speed")},
             "refresh_every": r["every"], "refresh_every_iso": r["every_iso"],
             "allowed_delay": r["allowed_delay"], "allowed_delay_iso": r["allowed_delay_iso"],
             "used_by": [u["model"] for u in r["used_by"]], "masters_and_marts": [u["model"] for u in r["feeds"]],
             "flags": [f["code"] for f in r["flags"]], "flag_text": [f["message"] for f in r["flags"]]}
            for r in reg["tables"]]


def export(settings: Settings, domain: str, fmt: str) -> str:
    """The register for another tool, as `csv` or `json` (contract prism-register/v1)."""
    rows = export_rows(register(settings, domain))
    if fmt == "json":
        return json.dumps({"contract": CONTRACT, "domain": domain,
                           "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "tables": rows},
                          indent=2, ensure_ascii=False) + "\n"
    if fmt != "csv":
        raise ValueError(f"{fmt!r} is not an export format. Use csv or json")
    out = io.StringIO()
    writer = csv.DictWriter(out, EXPORT_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: _cell(v) for k, v in r.items()})
    return out.getvalue()


def _cell(value: Any) -> str:
    """One CSV cell. Text that a spreadsheet would run as a formula gets a quote in front."""
    text = "; ".join(value) if isinstance(value, list) else "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
