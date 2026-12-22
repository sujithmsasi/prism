"""What a reviewer needs to check a table or column named in a request flag or file (D160).

A flag or spec.md names objects and columns the agent read from the catalog (`adyen_received_payments`,
`payment_amount`). The card answers "is that right?" in one place: the columns with their types, which engine and
layer have loaded rows and when, a few sample rows with sensitive values masked the same way as for the AI
(D154), and, for a name that is not there, the closest names that are.
"""

from __future__ import annotations

import difflib
from typing import Any

from prism.core import catalog, modelling, sensitive_data
from prism.core.config import Settings
from prism.core.ledger import Ledger

SAMPLE_ROWS = 5
ENGINE_KEYS = {v: k for k, v in catalog.ENGINE_NAMES.items()}  # spark_iceberg -> spark


def _close(name: str, choices: list[str], n: int = 3) -> list[str]:
    """Names that share a word with this one first (net_amount -> net_credit, net_debit), then names spelt alike."""
    parts = set(name.split("_"))
    shared = sorted((c for c in choices if parts & set(c.split("_"))),
                    key=lambda c: (-len(parts & set(c.split("_"))), -difflib.SequenceMatcher(None, name, c).ratio()))
    alike = difflib.get_close_matches(name, choices, n=n, cutoff=0.5)
    return list(dict.fromkeys(shared + alike))[:n]


def _loads(settings: Settings, table: str) -> list[dict[str, Any]]:
    """The latest run on each engine that loaded rows, newest first."""
    latest: dict[str, dict[str, Any]] = {}
    for r in Ledger(settings.warehouse).runs():
        if r.get("table") != table or r.get("status") in (None, "failed"):
            continue
        engine = ENGINE_KEYS.get(r.get("engine") or "", r.get("engine") or "local")
        if engine not in latest or (r.get("finished") or r.get("started") or "") > (
                latest[engine].get("finished") or latest[engine].get("started") or ""):
            latest[engine] = r
    out = [{"engine": e, "status": r.get("status"), "time": r.get("finished") or r.get("started"),
            "file": r.get("file"), "rows": r.get("rows") or {}} for e, r in latest.items()]
    return sorted(out, key=lambda x: x["time"] or "", reverse=True)


def _sample(settings: Settings, domain: str, spec: Any, engines: list[str]) -> dict[str, Any] | None:
    """A few datalake rows from the engine that loaded last, sensitive values masked. None if nothing reads."""
    for engine in engines:
        try:
            found = catalog.preview(settings, spec, "datalake", SAMPLE_ROWS, engine=engine)
        except Exception:  # noqa: BLE001 - a table that cannot be read shows no sample, the card still opens
            continue
        if not found["rows"]:
            continue
        # The spec's own columns, in spec order: load columns (hashes, batch ids) say nothing about the data.
        columns = [c.name for c in spec.in_datalake().columns if c.name in found["columns"]] or found["columns"]
        guard = sensitive_data.Guard.for_settings(settings, sensitive_data.domain_labels(settings, domain))
        rows = guard.rows([{c: r.get(c) for c in columns} for r in found["rows"]])
        report = guard.report()
        return {"engine": engine, "layer": "datalake", "columns": columns, "rows": rows,
                "total": found["total"], "masked": sorted(report["masked"] + report["hidden"])}
    return None


def card(settings: Settings, domain: str, ref: str, column: str | None = None) -> dict[str, Any]:
    """The card for one catalog name, and optionally one of its columns."""
    picks = modelling.input_catalog(settings, domain)
    items = picks["objects"] + picks["models"]
    item = next((i for i in items if i["ref"] == ref), None)
    if item is None:
        return {"ref": ref, "found": False, "closest": _close(ref, [i["ref"] for i in items])}
    names = [c["name"] for c in item["columns"]]
    out: dict[str, Any] = {
        "ref": ref, "found": True, "kind": item["kind"], "system": item["system"], "connector": item["connector"],
        "description": item.get("description") or "", "key": item.get("key") or [], "data": item["data"],
        "columns": item["columns"], "loads": [], "sample": None,
    }
    if column is not None:
        out["column"] = {"name": column, "found": column in names,
                         "closest": [] if column in names else _close(column, names)}
    if item["kind"] == "object":
        spec = catalog.load_table_spec(settings, domain, ref)
        out["table"] = spec.table_name
        out["loads"] = _loads(settings, spec.table_name)
        out["sample"] = _sample(settings, domain, spec, [x["engine"] for x in out["loads"]])
    return out


def find_column(settings: Settings, domain: str, column: str, refs: list[str]) -> list[str]:
    """Which of these catalog names have this column (for a column named alone in a flag)."""
    picks = modelling.input_catalog(settings, domain)
    return [i["ref"] for i in picks["objects"] + picks["models"]
            if i["ref"] in refs and any(c["name"] == column for c in i["columns"])]
