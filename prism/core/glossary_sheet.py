"""The Excel sheet for the data catalogue (D195): one row for each column of a master or mart, 16 headings in a fixed
order, and a second tab with what is still to be confirmed. The layout is in `skills/business-glossary`.

The texts of the headings, the platform and the schema name come from the `glossary:` block of config.yaml.
"""

from __future__ import annotations

from typing import Any

from prism.core import catalog, lineage
from prism.core.config import Settings
from prism.core.glossary import SHEET_LAYERS, TO_CONFIRM, Glossary, GlossaryError, details
from prism.core.xlsx import Sheet, workbook

HEADINGS: dict[str, str] = {
    "number": "S.No", "source": "Source", "master_layer": "Master Layer", "schema": "Schema Name", "table": "Table Name",
    "column": "Column Name", "column_description": "Column Description", "term": "Business Term",
    "term_description": "Business Term Description", "cde": "CDE (Critical Data Element)", "level": "Criticality Level",
    "calculation": "Column Calculation (if applicable)", "data_owner": "Data Owner",
    "technical_stewards": "Technical Stewards (Data Engineering)", "business_stewards": "Business Stewards",
    "data_science_lead": "Assigned Data Science Lead",
}
WIDTHS = (7, 16, 20, 18, 28, 28, 48, 30, 48, 14, 16, 48, 22, 26, 22, 26)
SHEET, TO_CHECK = "Business Glossary", "To Be Confirmed"


def headings(settings: Settings) -> list[str]:
    own = settings.glossary.get("headings") or {}
    unknown = sorted(set(own) - set(HEADINGS))
    if unknown:
        raise GlossaryError(f"glossary.headings in config.yaml has names that PRISM does not know: {', '.join(unknown)}")
    return [str(own.get(k) or text) for k, text in HEADINGS.items()]


def _picked(g: Glossary, tables: list[str] | None) -> list[dict[str, Any]]:
    if tables:
        picked = [g.table(t) for t in dict.fromkeys(tables)]
        wrong = [t["name"] for t in picked if t["layer"] not in SHEET_LAYERS]
        if wrong:
            raise GlossaryError(f"The sheet is for masters and marts. Leave out {', '.join(wrong)}")
    else:
        picked = [t for t in g.graph.tables.values() if t["layer"] in SHEET_LAYERS]
    if not picked:
        raise GlossaryError(f"{g.domain} has no master or mart yet, so there is nothing to export")
    return sorted(picked, key=lineage.table_order)


def _schema(g: Glossary, layer: str) -> str:
    try:
        return str(g.settings.glossary.get("schema") or "{layer}").format(domain=g.domain, layer=layer)
    except (KeyError, IndexError, ValueError) as exc:
        raise GlossaryError("glossary.schema in config.yaml can only have {domain} and {layer} in it") from exc


def rows(g: Glossary, tables: list[str] | None = None) -> tuple[list[dict[str, Any]], list[list[str]]]:
    """The rows of the sheet by heading id, and what is still to be confirmed: table, column, what to do."""
    source = g.settings.glossary.get("source") or TO_CONFIRM
    out: list[dict[str, Any]] = []
    open_: list[list[str]] = []
    for t in _picked(g, tables):
        info = details(g, t["id"])
        open_ += [[t["name"], "", f"Fill {HEADINGS[k]}."] for k, v in info.items() if not v]
        if t["problem"]:
            open_.append([t["name"], "", "PRISM cannot follow the SQL of this model, so check every column by hand."])
        for c in t["columns"]:
            node = (t["id"], c["name"])
            r = g.rules(node)
            term = g.data["terms"].get(r["term"]["value"] or "")
            term = None if term and term["status"] == "retired" else term
            cde = bool(r["cde"]["value"])
            missing = TO_CONFIRM if cde else None
            needed = g.calculation_needed(node, cde) and not c["system"]
            out.append({
                "number": len(out) + 1, "source": source,
                "schema": _schema(g, t["layer"]),
                "table": t["name"], "column": c["name"],
                "column_description": r["description"]["value"] or TO_CONFIRM,
                "term": term["name"] if term else missing,
                "term_description": (term["definition"] or TO_CONFIRM) if term else missing,
                "cde": cde, "level": (r["level"]["value"] or TO_CONFIRM) if cde else "None",
                "calculation": r["calculation"]["value"] or (TO_CONFIRM if needed else None),
                **{k: v or TO_CONFIRM for k, v in info.items()}})
            open_ += [[t["name"], c["name"], x["message"]] for x in g.to_check(node, r)]
    return out, open_


def export(settings: Settings, domain: str, tables: list[str] | None = None) -> bytes:
    catalog.load_domain(settings, domain)
    names = headings(settings)
    found, open_ = rows(Glossary(settings, domain), tables)
    return workbook([Sheet(SHEET, names, [[r[k] for k in HEADINGS] for r in found], WIDTHS),
                     Sheet(TO_CHECK, ("Table Name", "Column Name", "What to do"), open_, (28, 28, 80))])
