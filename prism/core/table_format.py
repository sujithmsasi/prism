"""The Iceberg format of a table: 2, or 3 where a spec asks for it (D198).

Format 3 keeps a table that merges many times a day quick to read between clean-ups. A table never goes back to 2, and
the normal Athena engine cannot read format 3. So 2 is the default, and only tables that a load merges into can have 3.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from prism.core.config import Settings
from prism.core.model_spec import SqlStep

DEFAULT = 2
NEWER = 3
WARNING = (
    "A table cannot go back from format 3 to format 2.",
    "People who use the normal Athena engine cannot read this table any more. A load that runs on Lambda cannot write it.",
    "The next run on Spark moves the table, also a run of a draft.",
    "Ask the people who read this table first. Format 3 is worth it only for a table that merges many times a day.",
)


def moved(table: str, to: int) -> str:
    return f"{table} is now in Iceberg format {to}. No data file was written again. The table cannot go back"


def stays(table: str, now: int, wanted: int) -> str:
    return (f"{table} stays in Iceberg format {now}, though its spec asks for {wanted}: a table cannot go back. To have it "
            f"in format {wanted}, delete the table and load it again")


def local_only(table: str) -> str:
    return (f"{table} is written in Iceberg format {DEFAULT}: the local engine cannot write format {NEWER}. The rows are the "
            "same. Spark uses the format in the spec")


def wants(spec: Any) -> bool:
    """Whether an object or a model asks for format 3."""
    part = spec.datalake if hasattr(spec, "datalake") else spec.load
    return part is not None and part.table_format == NEWER


def why(settings: Settings, spec: Any) -> str | None:
    """Why the tables of an object or a model are, or may be, in format 3 in AWS; None when they are not. A version that was
    published with format 3 counts for good, because its tables may have moved since."""
    from prism.core import lifecycle, modelling

    is_object = hasattr(spec, "datalake")
    name = spec.object if is_object else spec.model
    if wants(spec):
        return f"{name} asks for Iceberg table format {NEWER}"
    texts = ([v["path"] for v in lifecycle.published_versions(settings, spec.domain, name)] if is_object else
             modelling.version_paths(settings, spec.domain, name))
    if any(_written_with(p) for p in texts):
        return f"An earlier version of {name} had Iceberg table format {NEWER}, and a table cannot go back"
    return None


def _written_with(path: Path) -> bool:
    return re.search(rf"^\s+table_format: {NEWER}$", path.read_text(encoding="utf-8"), re.MULTILINE) is not None


def why_input(settings: Settings, domain: str, kind: str, name: str) -> str | None:
    """The same for an input by its name, also a child table of an object."""
    from prism.core import catalog, modelling

    try:
        return why(settings, catalog.load_object(settings, domain, catalog.table_owner(settings, domain, name))
                   if kind == "object" else modelling.load_model(settings, domain, name, prefer_draft=False)[0])
    except LookupError:  # not published: it has no table yet
        return None


def athena_reads(model: Any) -> dict[tuple[str, str], list[str]]:
    """(kind, name) of each input that a model reads in Athena steps, with those steps (D103)."""
    if model.build.mode != "steps":
        return {}
    inputs = {i.alias: (i.kind, i.ref) for i in model.inputs}
    out: dict[tuple[str, str], list[str]] = {}
    for step in model.build.steps:
        if step.compute != "athena":
            continue
        read = [a for a in inputs if re.search(rf"\b{re.escape(a)}\b", step.sql)] if isinstance(step, SqlStep) else step.reads()
        for name in read:
            if name in inputs and step.name not in out.setdefault(inputs[name], []):
                out[inputs[name]].append(step.name)
    return out


def about(settings: Settings, domain: str, kind: str, name: str) -> dict[str, Any]:
    """What a person needs before choosing: the format each table of an object or a model has on Spark now, and the
    models here that read it in an Athena step, which would stop. One that is not saved yet has no table."""
    from prism.core import catalog, modelling
    from prism.engine.spark_iceberg import static_table

    tables, names, formats = [], set(), {}
    try:
        if kind == "object":
            spec = catalog.load_object(settings, domain, name)
            tables = [("datalake", s.table_name) for s in (spec, *spec.child_specs())]
            tables += [("base", spec.table_name)] if spec.base.enabled else []
            names = {s.object for s in (spec, *spec.child_specs())}
        else:
            model, _ = modelling.load_model(settings, domain, name)
            tables, names = [(model.layer, model.model)], {name}
    except catalog.NotFound:
        pass
    for layer, table in tables:
        found = static_table(settings, layer, table)
        if found is not None:
            formats[f"{layer}.{table}"] = found.format_version
    return {"warning": list(WARNING), "tables": formats, "now": max(formats.values(), default=None),
            "athena_models": athena_models(settings, domain, kind, names)}


def athena_models(settings: Settings, domain: str, kind: str, names: set[str]) -> list[str]:
    """The published models of the domain that read one of these tables in an Athena step."""
    from prism.core import modelling

    out = []
    for model in modelling.model_names(settings, domain):
        try:
            spec, _ = modelling.load_model(settings, domain, model, prefer_draft=False)
        except (modelling.ModelError, LookupError, ValueError):  # a draft only, or one that cannot be read
            continue
        if any((kind, n) in athena_reads(spec) for n in names):
            out.append(spec.model)
    return out
