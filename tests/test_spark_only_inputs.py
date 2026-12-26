"""The local engine reads an object loaded only on Spark (D164).

Request Build and Verify run on the local engine. When an object was loaded only on Spark, the local engine used to
find no rows and read the object's synthetic sample instead, so checks on row counts failed for no real reason. Now
it reads the Spark datalake table through PyIceberg (no Java), as Spark reads local rows when it has none (D128).
"""

from __future__ import annotations

import shutil

import pyarrow as pa
import pytest

from prism.core import catalog, modelling
from prism.core.config import Settings
from prism.engine.spark_iceberg import read_static, spark_warehouse
from tests.conftest import REPO

D = "finance_accounting"
OBJ = "adyen_settlement_detail"
SQL = "SELECT psp_reference, merchant_account FROM sd"


def _model() -> dict:
    return {"domain": D, "model": "settled_psp", "layer": "base",
            "inputs": [{"ref": OBJ, "alias": "sd", "kind": "object"}],
            "build": {"mode": "sql", "sql": SQL}, "key": ["psp_reference"]}


def _datalake_rows(tmp_path, sample: str = "clean") -> pa.Table:
    """Real datalake rows for the object, loaded on the local engine of a scratch workspace."""
    other = Settings(root=tmp_path / "other", landing=tmp_path / "other" / "landing",
                     warehouse=tmp_path / "other" / "warehouse", specs=REPO / "specs")
    spec = catalog.load_object(other, D, OBJ)
    catalog.run_object(other, spec, sample=sample)
    eng = catalog.make_engine(other, "local")
    try:
        table = eng.load_arrow("datalake", spec.table_name)
    finally:
        close = getattr(eng, "close", None)
        if close:
            close()
    assert table is not None and table.num_rows
    return table


def _write_spark_table(settings: Settings, tmp_path, name: str, table: pa.Table) -> None:
    """Write `table` where Spark's Hadoop catalog keeps it: <spark warehouse>/datalake/<name>, with version-hint."""
    from pyiceberg.catalog.sql import SqlCatalog

    scratch = tmp_path / "spark-writer"
    scratch.mkdir()
    cat = SqlCatalog("writer", uri=f"sqlite:///{scratch / 'cat.db'}", warehouse=f"file://{scratch}")
    cat.create_namespace("datalake")
    loc = spark_warehouse(settings) / "datalake" / name
    tbl = cat.create_table(f"datalake.{name}", schema=table.schema, location=f"file://{loc}")
    tbl.append(table)
    meta = loc / "metadata"
    shutil.copy(tbl.metadata_location.removeprefix("file://"), meta / "v1.metadata.json")
    (meta / "version-hint.text").write_text("1", encoding="utf-8")


def test_a_spark_only_object_is_read_by_the_local_engine(settings, tmp_path):
    rows = _datalake_rows(tmp_path)
    spec = catalog.load_object(settings, D, OBJ)
    _write_spark_table(settings, tmp_path, spec.table_name, rows)
    assert read_static(settings, "datalake", spec.table_name).num_rows == rows.num_rows

    out = modelling.preview(settings, D, _model())
    assert out["ok"], out.get("error")
    sd = out["inputs"][0]
    assert sd["source"] == modelling.SPARK_ONLY_SOURCE
    assert out["row_count"] == rows.num_rows  # one load: every row is the current version of its key
    assert modelling.sample_inputs(out["inputs"]) == []


def test_local_rows_come_first_when_both_engines_have_the_object(settings, tmp_path):
    spec = catalog.load_object(settings, D, OBJ)
    _write_spark_table(settings, tmp_path, spec.table_name, _datalake_rows(tmp_path))
    catalog.run_object(settings, spec, sample="clean")
    out = modelling.preview(settings, D, _model())
    assert out["inputs"][0]["source"] == "datalake"


def test_without_data_on_either_engine_the_sample_is_named(settings):
    out = modelling.preview(settings, D, _model())
    assert out["inputs"][0]["source"] == modelling.SAMPLE_SOURCE
    assert modelling.sample_inputs(out["inputs"]) == [OBJ]


def test_an_unreadable_spark_table_falls_back_to_the_sample(settings):
    spec = catalog.load_object(settings, D, OBJ)
    meta = spark_warehouse(settings) / "datalake" / spec.table_name / "metadata"
    meta.mkdir(parents=True)
    (meta / "version-hint.text").write_text("3", encoding="utf-8")  # v3.metadata.json is gone
    assert read_static(settings, "datalake", spec.table_name) is None
    out = modelling.preview(settings, D, _model())
    assert out["ok"] and out["inputs"][0]["source"] == modelling.SAMPLE_SOURCE


@pytest.mark.parametrize("info, expected", [
    ([{"ref": "a", "source": "synthetic"}, {"ref": "m", "source": "computed from sample rows of b, a"}], ["a", "b"]),
    ([{"ref": "a", "source": "datalake"}, {"ref": "m", "source": "computed"}], []),
])
def test_sample_inputs_follow_models_built_on_the_way(info, expected):
    assert modelling.sample_inputs(info) == expected
