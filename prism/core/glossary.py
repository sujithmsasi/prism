"""The business glossary of a domain (D195): what each column means, how sensitive it is, whether it is a critical data
element (CDE), and the business terms.

A rule of a column is a description, a classification, a CDE mark, its criticality level, a business term or a
calculation. Its value is the first of these that is there:

1. what a person wrote here;
2. the spec: the description, and the sensitivity label;
3. the column it is a copy of, found by the lineage (D193);
4. what the agent drafted;
5. what PRISM can work out: a label from the name, a CDE sign, the calculation from the SQL.

A column that is worked out from others gets their highest classification, and nothing else. Nothing inherited is stored,
so a new model has the rules of its inputs at once. A person's value is never replaced. When the way the column is made
changes later, the value is marked `stale` so that somebody looks again.

What people and the agent write is one JSON file for each domain, in `<warehouse>/_prism/glossary` or the folder named in
config. It is not in the specs: a definition must not make a new spec version or reach LUMEN. The data catalogue holds
the approved terms. A term here is a draft for it, so a term marked `in_catalogue` cannot be changed here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from typing import Any

from prism.core import catalog, lineage, sensitive_data, standard_columns, term_names
from prism.core.config import Settings
from prism.core.lineage import Edge, Node
from prism.core.model_spec import ModelSpec
from prism.core.register import real_owner

TO_CONFIRM = "To Be Confirmed"
LEVELS = ("Tier 1", "Tier 2", "Tier 3")
RULES = ("description", "classification", "cde", "level", "term", "calculation")
SAME = ("copy", "rename", "cast")  # the value is not changed
LAYERS = ("datalake", "base_copy", "base", "master", "mart")
OBJECT_LAYERS = ("datalake", "base_copy")  # the other layers hold models
SHEET_LAYERS = ("master", "mart")
STATUSES = ("draft", "checked", "in_catalogue", "retired")  # an approval state can be added here later
OWNERS = ("data_owner", "technical_stewards", "business_stewards", "data_science_lead")
TABLE_FIELDS = ("master_layer", *OWNERS)
TERM_FIELDS = ("name", "definition", "example", "synonyms", "owner", "steward", "classification", "taxonomy", "links")
MAX_TEXT = 2000
CHECKED = ("person", "spec")

_lock = threading.Lock()


class GlossaryError(ValueError):
    """A change that PRISM does not accept. The message says what to do."""


# The file ---------------------------------------------------------------------------------------------------------

def _path(settings: Settings, domain: str) -> Path:
    folder = settings.glossary.get("folder")
    if not folder:
        return settings.warehouse / "_prism" / "glossary" / f"{domain}.json"
    path = Path(os.path.expandvars(str(folder)))
    return (path if path.is_absolute() else settings.root / path) / f"{domain}.json"


def _load(settings: Settings, domain: str) -> dict[str, Any]:
    path = _path(settings, domain)
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {"version": 1, "columns": {}, "tables": {}, "terms": {}, "was": {}, **data}


def _save(settings: Settings, domain: str, data: dict[str, Any]) -> None:
    path = _path(settings, domain)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".tmp")
    fresh.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    fresh.replace(path)


def _entry(value: Any, by: str, who: str | None, made_from: str | None = None, reason: str | None = None) -> dict[str, Any]:
    return {"value": value, "by": by, "who": who, "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "made_from": made_from, "reason": reason}


def _split(key: str) -> tuple[str, str]:
    """The table name and the layer of a key: domain.name@layer, or domain.name@layer.column."""
    table, _, rest = key.partition("@")
    return table.split(".", 1)[1], rest.split(".")[0]


def rename_object(settings: Settings, domain: str, old: str, new: str, children: list[str]) -> None:
    """The rules follow an object, and its child tables, to a new name. They win over rules left under that name."""
    if not _path(settings, domain).exists():
        return
    names = {old: new, **{f"{old}_{c}": f"{new}_{c}" for c in children}}
    with _lock:
        data = _load(settings, domain)
        for part in ("columns", "tables"):
            kept, moved = {}, {}
            for key, value in data[part].items():
                name, layer = _split(key)
                if layer in OBJECT_LAYERS and name in names:
                    moved[key.replace(f"{domain}.{name}@", f"{domain}.{names[name]}@", 1)] = value
                else:
                    kept[key] = value
            data[part] = {**kept, **moved}
        for was, now in names.items():  # so `made_from` stays the same for the models that read it
            data["was"][now] = data["was"].pop(was, was)
        _save(settings, domain, data)


def forget(settings: Settings, domain: str, names: list[str], *, model: bool = False) -> None:
    """Take away the rules of a deleted object or model, so a new one with its name starts clean. Terms stay."""
    if not _path(settings, domain).exists():
        return
    with _lock:
        data = _load(settings, domain)
        for part in ("columns", "tables"):
            data[part] = {k: v for k, v in data[part].items()
                          if _split(k)[0] not in names or (_split(k)[1] in OBJECT_LAYERS) == model}
        if not model:
            for name in names:
                data["was"].pop(name, None)
        _save(settings, domain, data)


# The rules of every column -----------------------------------------------------------------------------------------

def _rule(value: Any, by: str | None, *, checked: bool = False, reason: str | None = None, source: Node | None = None,
          stale: bool = False, who: str | None = None) -> dict[str, Any]:
    """`by`: person, spec, inherited, agent or prism. `checked`: a person or the spec stands behind the value."""
    return {"value": value, "by": by, "checked": checked, "reason": reason, "stale": stale, "who": who,
            "source": {"table": source[0], "column": source[1]} if source else None}


EMPTY = _rule(None, None)


class Glossary:
    """The rules of one domain, worked out from the live specs, the lineage and the file. Made for each request."""

    def __init__(self, settings: Settings, domain: str):
        self.settings, self.domain = settings, domain
        self.graph = lineage.graph(settings, domain)
        self.data = _load(settings, domain)
        self.scheme = sensitive_data.load_scheme(settings)
        self.columns = {(t["id"], c["name"]): c for t in self.graph.tables.values() for c in t["columns"]}
        self._done: dict[Node, dict[str, Any]] = {}

    @cached_property
    def models(self) -> dict[str, ModelSpec]:
        return {name: spec for name, (spec, _) in lineage.published_or_draft(self.settings, self.domain).items()}

    @cached_property
    def specs(self) -> dict[str, Any]:
        """The spec behind each table: a model, or an object with its child tables."""
        out: dict[str, Any] = {s.object: s for s in catalog.live_tables(self.settings, self.domain)}
        return {t["id"]: self.models[t["name"]] if t["kind"] == "model" else out.get(t["id"].split("@")[0].split(".", 1)[1])
                for t in self.graph.tables.values()}

    @cached_property
    def standard(self) -> dict[str, str]:
        """What the standard columns mean, such as the business date. A model often writes them itself."""
        return {standard_columns.name(self.settings, c): c.meaning for c in standard_columns.COLUMNS}

    @cached_property
    def domain_owner(self) -> str | None:
        owner = catalog.load_domain(self.settings, self.domain).owner
        return owner if real_owner(owner) else None

    def table(self, table: str) -> dict[str, Any]:
        t = self.graph.tables.get(table)
        if t is None or t["layer"] not in LAYERS:
            raise catalog.NotFound(f"The glossary has no table {table}")
        return t

    def _inputs(self, node: Node) -> list[Edge]:
        """The columns a value is made from. A datalake column has none: the glossary starts there, at ingestion."""
        if self.graph.tables[node[0]]["layer"] == "datalake":
            return []
        return [e for e in self.graph.into.get(node, []) if e.kind != "system"]

    def made_from(self, node: Node) -> str:
        """A short print of how a column is made. It changes when its inputs or its SQL change."""
        made = [sorted((self._first_name(e.source[0]), e.source[1], e.kind) for e in self._inputs(node)),
                self.columns[node]["made_by"]]
        return hashlib.sha256(json.dumps(made).encode()).hexdigest()[:12]

    def _first_name(self, table: str) -> str:
        """The table as it was called before it was renamed: a new name alone does not change a value."""
        name, layer = _split(table)
        return table.replace(f".{name}@", f".{self.data['was'].get(name, name)}@") if layer in OBJECT_LAYERS else table

    def _spec_text(self, node: Node) -> str | None:
        """The description in the spec. In a model, only what its mapping says: PRISM copies the others from an input
        column with the same name when the model is saved, so they are nobody's words about this column."""
        text = self.columns[node]["description"]
        spec = self.specs.get(node[0])
        if not text or not isinstance(spec, ModelSpec):
            return text
        if spec.build.mapping and any(c.name == node[1] and c.description for c in spec.build.mapping.columns):
            return text
        read = {s[0] for s in [*(e.source for c in self.graph.tables[node[0]]["columns"]
                                 for e in self.graph.into.get((node[0], c["name"]), [])),
                               *(x.source for x in self.graph.decided_by.get(node[0], []))]}
        return None if any((t, node[1]) in self.columns for t in read) else text

    def kind(self, node: Node) -> str:
        """same, worked_out or unknown; own for a column that starts here."""
        if self.columns[node]["system"]:
            return "system"
        if self.columns[node]["unknown"]:
            return "unknown"
        inputs = self._inputs(node)
        if not inputs:
            return "worked_out" if self.graph.tables[node[0]]["kind"] == "model" else "own"
        # SQL beside a copy, or beside one CAST, is another value that comes in, such as a fixed one through a UNION
        parts = len(self.columns[node]["made_by"]) - (inputs[0].kind == "cast")
        return "same" if len(inputs) == 1 and inputs[0].kind in SAME and parts <= 0 else "worked_out"

    def rules(self, node: Node) -> dict[str, Any]:
        """Every rule of one column. The lineage has no loops, and each column is worked out once."""
        if node not in self._done:
            self._done[node] = EMPTY_RULES  # a loop in broken specs ends here
            self._done[node] = self._rules(node)
        return self._done[node]

    def _rules(self, node: Node) -> dict[str, Any]:
        col, kind = self.columns[node], self.kind(node)
        if kind == "system":
            return {**EMPTY_RULES, "description": _rule(col["description"], "spec", checked=True),
                    "classification": _rule(self.scheme.unlabelled, "spec", checked=True), "cde": _rule(False, "spec", checked=True)}
        own = self.data["columns"].get(f"{node[0]}.{node[1]}", {})
        before = self._inputs(node)[0].source if kind == "same" else None
        given = self.rules(before) if before else EMPTY_RULES
        now = self.made_from(node)

        def stored(rule: str, by: str) -> dict[str, Any] | None:
            e = own.get(rule)
            if not e or e["by"] != by:
                return None
            return _rule(e["value"], by, checked=by == "person", reason=e.get("reason"), who=e.get("who"),
                         stale=bool(e.get("made_from")) and e["made_from"] != now)

        def inherited(rule: str) -> dict[str, Any] | None:
            r = given[rule]
            if r["value"] in (None, False) and not (r["checked"] and r["value"] is False):
                return None
            return {**r, "by": "inherited", "stale": False, "who": None, "source": r["source"] or {"table": before[0], "column": before[1]}}

        def first(*found: dict[str, Any] | None) -> dict[str, Any]:
            return next((r for r in found if r), EMPTY)

        known = self._spec_text(node) or (self.standard.get(node[1]) if kind == "worked_out" else None)
        spec_text = _rule(known, "spec", checked=True) if known else None
        out = {"description": first(stored("description", "person"), spec_text, inherited("description"),
                                    stored("description", "agent")),
               "term": first(stored("term", "person"), inherited("term"), stored("term", "agent"))}
        if out["term"]["value"] not in self.data["terms"]:
            out["term"] = EMPTY
        out["classification"] = first(stored("classification", "person"), self._classification(node, kind))
        out["cde"] = first(stored("cde", "person"), inherited("cde"), stored("cde", "agent"), self._cde(node, out["classification"]))
        if not out["cde"]["value"]:
            out["level"] = _rule(None, out["cde"]["by"], checked=True)
        else:
            top = self.scheme.action(out["classification"]["value"]) == "hide"
            out["level"] = first(stored("level", "person"), inherited("level"), _rule(
                LEVELS[0], "prism", reason="Tier 1 has the most sensitive data.") if top else None)
        out["calculation"] = first(stored("calculation", "person"), stored("calculation", "agent"), self._calculation(node, kind))
        return {r: out[r] for r in RULES}

    def _classification(self, node: Node, kind: str) -> dict[str, Any]:
        col = self.columns[node]
        if col["classification"]:
            return _rule(col["classification"], "spec", checked=True)
        best: dict[str, Any] | None = None
        for e in self._inputs(node):
            r = self.rules(e.source)["classification"]
            if r["value"] and (best is None or self.scheme.rank(r["value"]) > self.scheme.rank(best["value"])):
                best = {**r, "by": "inherited", "who": None, "stale": False,
                        "source": r["source"] or {"table": e.source[0], "column": e.source[1]},
                        "reason": None if kind == "same" else "The highest classification of the columns it is made from."}
        if kind == "same" and best and best["checked"]:
            return best  # somebody looked at this value, so the name does not count
        named = self.scheme.label_from_name(node[1])
        if named and (best is None or self.scheme.rank(named) > self.scheme.rank(best["value"])):
            return _rule(named, "prism", reason="The column name looks sensitive.")
        if best:
            return best
        if kind == "unknown":
            return _rule(None, None, reason="PRISM cannot see which columns it is made from.")
        return _rule(self.scheme.unlabelled, "prism", reason="Nothing in the name looks sensitive.")

    def _cde(self, node: Node, label: dict[str, Any]) -> dict[str, Any]:
        if label["value"] and self.scheme.action(label["value"]) != "keep":
            return _rule(True, "prism", reason=f"It has sensitive data ({label['value']}).")
        signs = self.signs(node)
        if len(signs) >= 2:
            return _rule(True, "prism", reason=" ".join(signs))
        return _rule(False, "prism", reason=" ".join(signs) or "PRISM found no sign of a critical data element.")

    def signs(self, node: Node) -> list[str]:
        """What PRISM can see that makes a column important. The rest of the CDE test needs a person."""
        table, name = node
        out = [e for e in self.graph.out.get(node, []) if e.kind != "system" and e.target[0] != table]
        spec, signs = self.specs.get(table), []
        if spec is not None and name in spec.key:
            signs.append("It is a key of the table.")
        users = {e.target[0] for e in out if self.graph.tables[e.target[0]]["kind"] == "model"}
        if len(users) > 1:
            signs.append(f"{len(users)} models use it.")
        money = (self.columns[node]["type"] or "").startswith("decimal")
        if money and any(e.kind == "aggregate" for e in [*out, *self.graph.into.get(node, [])]):
            signs.append("It is an amount that is part of a total.")
        if spec is not None and any(re.search(rf"\b{re.escape(name)}\b", t.rule) for t in spec.tests.business):
            signs.append("A business test checks it.")
        return signs

    def _calculation(self, node: Node, kind: str) -> dict[str, Any] | None:
        if self.graph.tables[node[0]]["kind"] != "model":
            return None
        if kind == "same":
            e = self._inputs(node)[0]
            how = "as a new type" if e.kind == "cast" else "with no change"
            return _rule(f"Copied from {self.short(e.source)}, {how}.", "prism", checked=True)
        made = self.columns[node]["made_by"]
        if kind == "unknown" or not made:
            return None
        return _rule("; ".join(m["sql"] for m in made), "prism", reason="This is the SQL. Write it in plain words.")

    def short(self, node: Node) -> str:
        return f"{self.graph.tables[node[0]]['name']}.{node[1]}"

    def calculation_needed(self, node: Node, cde: bool) -> bool:
        """By the guide: a CDE, a mart, and an enterprise master."""
        t = self.graph.tables[node[0]]
        kind = str(self.data["tables"].get(t["id"], {}).get("master_layer") or "").lower()
        return t["kind"] == "model" and (cde or t["layer"] == "mart" or (t["layer"] == "master" and "enterprise" in kind))

    def to_check(self, node: Node, rules: dict[str, Any]) -> list[dict[str, str]]:
        """What a person still has to write or confirm for a column."""
        if self.columns[node]["system"]:
            return []
        out = []

        def add(rule: str, message: str) -> None:
            out.append({"rule": rule, "message": message})

        words = {"description": "description", "classification": "classification", "cde": "CDE mark", "level": "criticality level",
                 "term": "business term", "calculation": "calculation"}
        cde = bool(rules["cde"]["value"])
        for rule, r in rules.items():
            if r["stale"]:
                add(rule, f"The column is made in a new way now. Look at the {words[rule]} again.")
        def where(r: dict[str, Any]) -> str:
            """An inherited value is checked once, on the column it comes from."""
            return f" on {self.short((r['source']['table'], r['source']['column']))}" if r["by"] == "inherited" else ""

        if not rules["description"]["value"]:
            add("description", "It has no description.")
        elif not rules["description"]["checked"]:
            add("description", f"Check the drafted description{where(rules['description'])}.")
        label = rules["classification"]
        if not label["value"]:
            add("classification", "Choose a classification.")
        elif not label["checked"] and label["value"] != self.scheme.unlabelled:
            if self.graph.tables[node[0]]["kind"] == "model":
                add("classification", f"Check the classification {label['value']}{where(label)}.")
            else:
                add("classification", f"Set the label {label['value']} in the spec of the object, if it is right.")
        if cde and not rules["cde"]["checked"]:
            add("cde", f"A CDE is suggested. Confirm it{where(rules['cde'])}, or say no.")
        in_sheet = self.graph.tables[node[0]]["layer"] in SHEET_LAYERS
        level = rules["level"]
        if cde and not level["value"]:
            add("level", "Choose the criticality level.")
        elif cde and not level["checked"]:
            add("level", f"Check the level {level['value']}{where(level)}.")
        term = self.data["terms"].get(rules["term"]["value"] or "")
        if term is None:
            if cde and in_sheet:
                add("term", "A CDE needs a business term.")
        elif term["status"] == "retired":
            add("term", f"The term {term['name']} is retired. Choose another one.")
        elif term["status"] == "draft":
            add("term", f"Check the drafted term {term['name']}.")
        calc = rules["calculation"]
        if in_sheet and self.calculation_needed(node, cde) and not calc["checked"]:
            add("calculation", "Check the drafted calculation." if calc["by"] == "agent" else
                "Write the calculation in plain words.")
        return out


EMPTY_RULES: dict[str, Any] = {r: EMPTY for r in RULES}


# What the page shows ----------------------------------------------------------------------------------------------

def overview(settings: Settings, domain: str) -> dict[str, Any]:
    """Every table with what is still to check, and every term with the columns that use it."""
    g = Glossary(settings, domain)
    uses: dict[str, list[dict[str, str]]] = {}
    tables = []
    for t in sorted((t for t in g.graph.tables.values() if t["layer"] in LAYERS), key=lineage.table_order):
        nodes = [(t["id"], c["name"]) for c in t["columns"] if not c["system"]]
        rules = {n: g.rules(n) for n in nodes}
        for n, r in rules.items():
            if r["term"]["value"]:
                uses.setdefault(r["term"]["value"], []).append({"table": n[0], "name": t["name"], "layer": t["layer"], "column": n[1]})
        tables.append({**{k: t[k] for k in ("id", "name", "layer", "kind", "object", "system", "status", "description", "problem")},
                       "columns": len(nodes), "described": sum(bool(r["description"]["value"]) for r in rules.values()),
                       "cdes": sum(bool(r["cde"]["value"]) for r in rules.values()),
                       "drafts": sum(any(x["by"] == "agent" for x in r.values()) for r in rules.values()),
                       "to_check": sum(bool(g.to_check(n, r)) for n, r in rules.items())})
    names = _names_in_use(g.data)
    terms = [{**term, "id": tid, "used_by": uses.get(tid, []),
              "problems": term_names.problems(term["name"], {k: v for k, v in names.items() if v != term["name"]}),
              "highest": _highest(g, uses.get(tid, []))}
             for tid, term in sorted(g.data["terms"].items(), key=lambda kv: kv[1]["name"].lower())]
    return {"domain": domain, "tables": tables, "terms": terms, "labels": list(g.scheme.labels), "sensitive_labels": sensitive_labels(g), "levels": list(LEVELS)}


def sensitive_labels(g: Glossary) -> list[str]:
    """The labels whose values the AI does not see as they are (D154)."""
    return [label for label, action in g.scheme.labels.items() if action != "keep"]


def _highest(g: Glossary, uses: list[dict[str, str]]) -> str | None:
    """The highest classification of the columns of a term, for a term with none of its own."""
    best = None
    for u in uses:
        best = g.scheme.stricter(best, g.rules((u["table"], u["column"]))["classification"]["value"])
    return best


def table_view(settings: Settings, domain: str, table: str) -> dict[str, Any]:
    return _table_view(Glossary(settings, domain), table)


def _table_view(g: Glossary, table: str) -> dict[str, Any]:
    t = g.table(table)
    spec = g.specs.get(table)
    columns = []
    for c in t["columns"]:
        node = (table, c["name"])
        rules = g.rules(node)
        columns.append({"name": c["name"], "type": c["type"], "system": c["system"], "kind": g.kind(node), "unknown": c["unknown"],
                        "made_by": c["made_by"], "key": spec is not None and c["name"] in spec.key,
                        "inputs": [{"table": e.source[0], "name": g.graph.tables[e.source[0]]["name"], "column": e.source[1],
                                    "kind": e.kind} for e in g._inputs(node)],
                        "rules": rules, "to_check": g.to_check(node, rules),
                        "calculation_needed": g.calculation_needed(node, bool(rules["cde"]["value"]))})
    return {"table": {k: v for k, v in t.items() if k != "columns"}, "columns": columns, "details": details(g, table),
            "in_sheet": t["layer"] in SHEET_LAYERS, "labels": list(g.scheme.labels), "sensitive_labels": sensitive_labels(g), "levels": list(LEVELS),
            "terms": [{"id": i, "name": x["name"], "status": x["status"]} for i, x in sorted(g.data["terms"].items())
                      if x["status"] != "retired" or any(c["rules"]["term"]["value"] == i for c in columns)]}


def details(g: Glossary, table: str) -> dict[str, Any]:
    """The kind of master and the owners of a table. The data owner starts as the owner in the spec or the domain."""
    saved = g.data["tables"].get(table, {})
    spec = g.specs.get(table)
    owner = spec.owner if spec is not None and real_owner(spec.owner) else g.domain_owner
    return {**{f: saved.get(f) for f in TABLE_FIELDS}, "data_owner": saved.get("data_owner") or owner}


# Changes ----------------------------------------------------------------------------------------------------------

def _text(value: Any, what: str) -> str | None:
    text = str(value or "").strip()
    if len(text) > MAX_TEXT:
        raise GlossaryError(f"The {what} is too long. Use at most {MAX_TEXT} letters")
    return text or None


def _checked_value(g: Glossary, node: Node, rule: str, value: Any) -> Any:
    if rule == "classification":
        if g.graph.tables[node[0]]["kind"] != "model":
            raise GlossaryError("Change the sensitivity label in the spec of this object. It also decides what the AI sees")
        if value not in g.scheme.labels:
            raise GlossaryError(f"{value!r} is not a classification here. Use one of {', '.join(g.scheme.labels)}")
    elif rule == "cde":
        if not isinstance(value, bool):
            raise GlossaryError("The CDE mark is yes or no")
    elif rule == "level":
        if value not in LEVELS:
            raise GlossaryError(f"The criticality level is one of {', '.join(LEVELS)}")
    elif rule == "term":
        if value not in g.data["terms"]:
            raise catalog.NotFound(f"The glossary has no term {value}")
        if g.data["terms"][value]["status"] == "retired":
            raise GlossaryError(f"The term {g.data['terms'][value]['name']} is retired. Choose another one")
    else:
        value = _text(value, rule)
    return value


def _node(g: Glossary, table: str, column: str) -> Node:
    g.table(table)
    if (table, column) not in g.columns:
        raise catalog.NotFound(f"The table {table} has no column {column}")
    if g.columns[(table, column)]["system"]:
        raise GlossaryError(f"PRISM adds the column {column} itself, so its rules cannot be changed")
    return table, column


def save_column(settings: Settings, domain: str, table: str, column: str, changes: dict[str, Any], who: str | None = None
                ) -> dict[str, Any]:
    """Keep what a person wrote for a column. A blank value takes it away, so the inherited or drafted one is back."""
    unknown = sorted(set(changes) - set(RULES))
    if unknown:
        raise GlossaryError(f"A column has no rule {', '.join(unknown)}. Use {', '.join(RULES)}")
    with _lock:
        g = Glossary(settings, domain)
        node = _node(g, table, column)
        entries = g.data["columns"].setdefault(f"{table}.{column}", {})
        for rule, value in changes.items():
            value = None if value is None else _checked_value(g, node, rule, value)
            if value is None:
                entries.pop(rule, None)
            else:
                entries[rule] = _entry(value, "person", who, g.made_from(node))
        _drop_empty(g.data)
        _save(settings, domain, g.data)
    return table_view(settings, domain, table)


def _drop_empty(data: dict[str, Any]) -> None:
    for part in ("columns", "tables"):
        data[part] = {k: v for k, v in data[part].items() if v}


def save_table(settings: Settings, domain: str, table: str, values: dict[str, Any]) -> dict[str, Any]:
    """The kind of master and the owners of a table. A blank value goes back to what PRISM knows."""
    unknown = sorted(set(values) - set(TABLE_FIELDS))
    if unknown:
        raise GlossaryError(f"A table has no field {', '.join(unknown)}")
    with _lock:
        g = Glossary(settings, domain)
        g.table(table)
        saved = {**g.data["tables"].get(table, {}), **{k: _text(v, k.replace("_", " ")) for k, v in values.items()}}
        g.data["tables"][table] = {k: v for k, v in saved.items() if v}
        _drop_empty(g.data)
        _save(settings, domain, g.data)
    return table_view(settings, domain, table)


def accept(settings: Settings, domain: str, table: str, columns: list[str] | None = None, who: str | None = None, *,
           still_right: bool = False) -> dict[str, Any]:
    """The person agrees with what the agent or PRISM suggests for these columns (all of the table when none is named).

    With `still_right` the person has looked again at the values of a column that is made in a new way, and keeps them."""
    with _lock:
        g = Glossary(settings, domain)
        g.table(table)
        names = columns if columns is not None else [c["name"] for c in g.graph.tables[table]["columns"] if not c["system"]]
        for name in names:
            node = _node(g, table, name)
            rules = g.rules(node)
            entries = g.data["columns"].setdefault(f"{table}.{name}", {})
            for rule, r in rules.items():
                suggested = r["by"] == "agent" or (r["by"] == "prism" and rule in ("cde", "level") and r["value"])
                if r["stale"] if still_right else suggested and not r["stale"]:
                    entries[rule] = _entry(r["value"], "person", who, g.made_from(node), r["reason"])
            accepted = entries.get("term") if rules["term"]["by"] == "agent" else None
            term = g.data["terms"].get(rules["term"]["value"]) if accepted and accepted["by"] == "person" else None
            if term and term["status"] == "draft" and term.get("definition"):
                term.update(status="checked", who=who)
        _drop_empty(g.data)
        _save(settings, domain, g.data)
    return table_view(settings, domain, table)


# Terms ------------------------------------------------------------------------------------------------------------

def _names_in_use(data: dict[str, Any], but: str | None = None) -> dict[str, str]:
    """Each name and synonym in use, as names are compared, with the term it belongs to."""
    out: dict[str, str] = {}
    for tid, term in data["terms"].items():
        if tid != but and term["status"] != "retired":
            for name in (term["name"], *term.get("synonyms", [])):
                out.setdefault(term_names.key(name), term["name"])
    return out


def check_name(settings: Settings, domain: str, name: str, term: str | None = None) -> dict[str, Any]:
    catalog.load_domain(settings, domain)
    return term_names.check(name, _names_in_use(_load(settings, domain), but=term))


def term_id(domain: str, name: str) -> str:
    return f"{domain}/{re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')}"


def _term_values(g_labels: list[str], values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field, value in values.items():
        if field in ("synonyms", "links"):
            out[field] = list(dict.fromkeys(t for v in value or [] if (t := _text(v, field))))
        else:
            out[field] = _text(value, field)
    if out.get("classification") and out["classification"] not in g_labels:
        raise GlossaryError(f"{out['classification']!r} is not a classification here. Use one of {', '.join(g_labels)}")
    return out


def _put_term(data: dict[str, Any], domain: str, values: dict[str, Any], term: str | None, by: str, who: str | None,
              reason: str | None = None) -> str:
    """Add or change one term in the data. The id is made from the first name and never changes."""
    old = data["terms"].get(term) if term else None
    if term and old is None:
        raise catalog.NotFound(f"The glossary has no term {term}")
    name = values.get("name", old["name"] if old else None)
    if not name:
        raise GlossaryError("Write a name for the term")
    used = _names_in_use(data, but=term).get(term_names.key(name))
    if used:
        raise GlossaryError(f"The term {used} has this name already. Use that term again")
    tid = term or term_id(domain, name)
    if term is None and tid in data["terms"]:
        other = data["terms"][tid]
        raise GlossaryError(f"The term {other['name']} is retired. Bring it back, or choose another name"
                            if other["status"] == "retired" else f"The id {tid} belongs to another term. Choose another name")
    base = old or {**dict.fromkeys(TERM_FIELDS), "synonyms": [], "links": [], "status": "draft"}
    data["terms"][tid] = {**base, **values, "name": name, "by": by, "who": who, "reason": reason,
                          "at": datetime.now(UTC).isoformat(timespec="seconds")}
    return tid


def save_term(settings: Settings, domain: str, values: dict[str, Any], term: str | None = None, who: str | None = None
              ) -> dict[str, Any]:
    """Add a term, or change it. A term in the data catalogue is locked: only its state can change here."""
    values = dict(values)
    status = values.pop("status", None)
    unknown = sorted(set(values) - set(TERM_FIELDS))
    if unknown:
        raise GlossaryError(f"A term has no field {', '.join(unknown)}")
    if status is not None and status not in STATUSES:
        raise GlossaryError(f"The state of a term is one of {', '.join(STATUSES)}")
    labels = list(sensitive_data.load_scheme(settings).labels)
    catalog.load_domain(settings, domain)
    with _lock:
        data = _load(settings, domain)
        old = data["terms"].get(term or "")
        given = _term_values(labels, values)
        if old and old["status"] == "in_catalogue" and any(given[k] != old.get(k) for k in given):
            raise GlossaryError(f"{old['name']} is in the data catalogue, so it is changed there first. Set it back to "
                                "draft here to prepare a change")
        tid = _put_term(data, domain, given, term, "person", who)
        saved = data["terms"][tid]
        saved["status"] = status or (old["status"] if old and old["status"] != "draft" else "checked" if saved["definition"] else "draft")
        if saved["status"] in ("checked", "in_catalogue") and not saved["definition"]:
            raise GlossaryError("Write a definition first")
        if saved["status"] == "in_catalogue":
            saved["was_in_catalogue"] = True
        _save(settings, domain, data)
    return {"id": tid, **data["terms"][tid]}


def delete_term(settings: Settings, domain: str, term: str) -> dict[str, Any]:
    """Take away a draft term. A term that was checked or is in the catalogue is retired, so that its id stays known."""
    catalog.load_domain(settings, domain)
    with _lock:
        data = _load(settings, domain)
        old = data["terms"].get(term)
        if old is None:
            raise catalog.NotFound(f"The glossary has no term {term}")
        if old["status"] != "draft":
            raise GlossaryError(f"{old['name']} is not a draft. Set its state to retired")
        if old.get("was_in_catalogue"):
            raise GlossaryError(f"{old['name']} was in the data catalogue, so its id must stay known. Set its state to retired")
        del data["terms"][term]
        for entries in data["columns"].values():
            if entries.get("term", {}).get("value") == term:
                del entries["term"]
        _drop_empty(data)
        _save(settings, domain, data)
    return {"id": term, "deleted": True}


# What the agent wrote -----------------------------------------------------------------------------------------------

def save_drafts(settings: Settings, domain: str, table: str, drafts: list[dict[str, Any]]) -> list[str]:
    """Keep the agent's drafts where nobody has written anything yet. Returns the columns that got one.

    A draft: {column, description, calculation, cde, term, reason}. A term is {"use": id} or {name, definition, example,
    synonyms}. Only these fields are read, so an owner or a level the agent made up never gets in."""
    changed = []
    with _lock:
        g = Glossary(settings, domain)
        for d in drafts:
            node = _node(g, table, d["column"])
            rules, now = g.rules(node), g.made_from(node)
            entries = g.data["columns"].setdefault(f"{table}.{d['column']}", {})
            reason = _text(d.get("reason"), "reason")
            new = {}
            for rule in ("description", "calculation"):
                if d.get(rule) and _open(rules[rule]):
                    new[rule] = _text(d[rule], rule)
            if d.get("cde") is True and not rules["cde"]["value"] and not rules["cde"]["checked"]:
                new["cde"] = True
            if d.get("term") and _open(rules["term"]):
                new["term"] = _draft_term(g.data, domain, d["term"], reason)
            for rule, value in new.items():
                if value is not None:
                    entries[rule] = _entry(value, "agent", None, now, reason)
                    changed.append(d["column"])
        _drop_empty(g.data)
        _save(settings, domain, g.data)
    return list(dict.fromkeys(changed))


def _open(rule: dict[str, Any]) -> bool:
    """Whether the agent may write here: nothing is there, or only a draft or PRISM's own text."""
    return rule["value"] is None or rule["by"] in ("agent", "prism") and not rule["checked"]


def _draft_term(data: dict[str, Any], domain: str, term: dict[str, Any], reason: str | None) -> str | None:
    if term.get("use"):
        return term["use"] if data["terms"].get(term["use"], {}).get("status") not in (None, "retired") else None
    name = _text(term.get("name"), "name")
    if not name:
        return None
    same = next((tid for tid, t in data["terms"].items() if t["status"] != "retired"
                 and term_names.key(name) in {term_names.key(n) for n in (t["name"], *t.get("synonyms", []))}), None)
    if same:  # one idea has one term
        return same
    if term_id(domain, name) in data["terms"]:  # a retired term had this name
        return None
    values = {"name": name, **{f: _text(term.get(f), f) for f in ("definition", "example")},
              "synonyms": [t for s in term.get("synonyms") or [] if (t := _text(s, "synonym"))]}
    return _put_term(data, domain, values, None, "agent", None, reason)
