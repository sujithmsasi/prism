"""A live mart in the job configs (D213): what LUMEN needs to run it in AWS (docs/live-mart.md, "In AWS").

A live mart is a normal model job over objects. Only when the rows of an object can wait in staging does the job need more:
the SQL that puts the waiting rows over the datalake. LUMEN makes both views and runs the SQL, and PRISM writes it.
"""

from __future__ import annotations

from typing import Any

from prism.core import catalog, job_start, standard_columns, waiting
from prism.core.config import Settings
from prism.core.model_spec import ModelInput, ModelSpec, reads_live
from prism.core.spec import ObjectSpec

SINCE = "0.13.0"  # the first LUMEN release that reads waiting rows, proposed
CAPABILITY = "input_read:live"


def waits(settings: Settings, domain: str, ref: str) -> bool:
    """The rows of this object can wait in staging in AWS, because its datalake step has its own clock."""
    spec = catalog.load_object(settings, domain, catalog.table_owner(settings, domain, ref))
    return job_start.datalake_every(settings, spec) is not None


def read_in_aws(settings: Settings, domain: str, inp: ModelInput) -> str:
    """How the job reads an input. Without waiting rows, the live rows of an object are its current ones."""
    return "current" if inp.read == "live" and inp.kind == "object" and not waits(settings, domain, inp.ref) else inp.read


def blocks(settings: Settings, spec: ModelSpec) -> list[dict[str, Any]]:
    """One block for each object input whose rows can wait. `spec`: the mart as it runs, down to the objects."""
    return [input_block(settings, i.alias, catalog.load_table_spec(settings, spec.domain, i.ref)) for i in spec.inputs
            if i.kind == "object" and read_in_aws(settings, spec.domain, i) == "live"]


def input_block(settings: Settings, alias: str, spec: ObjectSpec) -> dict[str, Any]:
    """The SQL over the views `__lake` and `__waiting`, and the columns that each one has. The tables of older loads can have
    fewer columns, and LUMEN gives the others as blanks."""
    from prism.core import modelling  # it imports this module

    def standard(layer: str) -> dict[str, str]:
        found = [c for c in standard_columns.in_layer(layer) if c.only in (None, "history")]
        return {standard_columns.name(settings, c): c.type for c in found}

    source = {c.name: c.type for c in spec.in_datalake().columns}
    lake = {**source, **standard("datalake")}
    rows = {**source, **standard("staging"), "key_hash": "string", waiting.BATCH_NO: "bigint", waiting.ROW_NO: "bigint"}

    def sql(blanks: bool) -> str:
        return modelling.spark_sql(waiting.current_rows_sql(settings, spec, list(lake), list(rows), blanks))

    return {"alias": alias, "datalake": f"datalake.{spec.table_name}", "staging": f"staging.{spec.table_name}",
            "sequence_column": spec.source.sequence_column if spec.source.connector == "cdc" else None,
            "datalake_columns": lake, "waiting_columns": rows, "sql": sql(False), "sql_without_flags": sql(True)}


# Publish --------------------------------------------------------------------------------------------------------------

def reason(settings: Settings, spec: ModelSpec, since: str, late: bool, lumen_version: str) -> str | None:
    """Why this mart cannot be published on its LUMEN release yet."""
    from prism.core import live_model

    if not late or not reads_live(spec):
        return None
    found = [ref for ref in live_model.sources(settings, spec, own=False) if waits(settings, spec.domain, ref)]
    if not found:
        return None
    return (f"This mart also reads rows that wait in staging, because the datalake step of {', '.join(found)} has its own clock. "
            f"LUMEN can read these rows from release {since}, and this job uses {lumen_version}. So it cannot be published yet. "
            "It still runs in PRISM. To publish now, choose Change start on the page of that object, and let the datalake step "
            "run right after staging.")


def object_reason(name: str, every: int, since: str, lumen_version: str) -> str:
    return (f"The datalake step of {name} runs every {every} minutes, with its own clock. LUMEN can do this from release "
            f"{since}, and this job uses {lumen_version}. So it cannot be published yet. To publish now, choose "
            "Change start on the page of the object, and let the datalake step run right after staging.")


def no_clock_note(name: str, every: int) -> str:
    return (f"The datalake step of {name} is set to every {every} minutes. This engine loads staging and the datalake in one "
            "run, so the setting does nothing. Live marts still ask for a newer LUMEN because of it. Set it to Right after staging.")


def notes(spec: ModelSpec, late: bool) -> list[str]:
    """What the publish preview says about a live mart. `late`: its LUMEN release is older than the first one that reads waiting
    rows, so it can also be one that does not know the new fields."""
    if not reads_live(spec):
        return []
    after = spec.load is not None and spec.load.run_after_load
    out = [f"The spec of this mart has `read: live`{' and `run_after_load`' if after else ''}. Older LUMEN releases do not know "
           f"{'these' if after else 'this'} and can refuse the spec. Check your LUMEN release before you merge."] if late else []
    if after:
        out.append("LUMEN does not start this mart after a load yet. Until then, let the scheduler start its job, for example "
                   "every 5 minutes.")
    return out
