"""Model inputs read the same way on the local and the Spark engine (D128).

A model that orders by the load time must verify before its input object has data (the synthetic sample carries
the batch id and load time like datalake rows do), and on Spark before Spark has loaded the object (it reads the
local datalake then, not the sample). `read: history` and an input's `filter` apply on Spark as they do locally.
"""

from __future__ import annotations

import pytest

from prism.core import catalog, modelling

D = "finance_accounting"
LATEST_SQL = """
WITH latest AS (
  SELECT sd.*, ROW_NUMBER() OVER (PARTITION BY psp_reference ORDER BY load_timestamp DESC) AS rn
  FROM sd
)
SELECT psp_reference, merchant_account, load_timestamp AS record_loaded_at, batch_id
FROM latest
WHERE rn = 1
"""


def _model(sql: str = LATEST_SQL, **inp) -> dict:
    return {"domain": D, "model": "latest_settlement", "layer": "base",
            "inputs": [{"ref": "adyen_settlement_detail", "alias": "sd", "kind": "object", **inp}],
            "build": {"mode": "sql", "sql": sql}, "key": ["psp_reference"]}


def test_synthetic_input_carries_batch_id_and_load_time(settings):
    out = modelling.preview(settings, D, _model())
    assert out["ok"], out.get("error")
    sd = out["inputs"][0]
    assert sd["source"] == "synthetic"
    assert {"batch_id", "load_timestamp"} <= set(sd["columns"])
    assert out["row_count"] > 0
    assert {r["batch_id"] for r in out["rows"]} == {"synthetic"}


def test_sample_input_keeps_columns_a_spec_already_names(settings):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    table = modelling.sample_input(settings, spec)
    names = table.schema.names
    assert names[: len(spec.columns)] == [c.name for c in spec.columns]
    assert names.count("load_timestamp") == 1 and names.count("batch_id") == 1
    assert str(table.schema.field("load_timestamp").type) == "timestamp[us, tz=UTC]"


# Spark ---------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def spark_ok():
    from prism.engine.spark_iceberg import spark_status

    status = spark_status()
    if not status["available"]:
        pytest.skip(f"Spark engine not available: {status['reason']}")
    try:
        from prism.core.config import load_settings
        from prism.engine.spark_iceberg import get_session

        get_session(load_settings())
    except Exception as exc:  # noqa: BLE001 - no Iceberg runtime jar reachable, for example
        pytest.skip(f"Spark session could not start: {exc}")
    return True


@pytest.mark.spark
def test_spark_synthetic_input_has_the_load_time(spark_ok, settings):
    """The reported failure: an input Spark had not loaded came from the sample without load_timestamp."""
    out = modelling.preview(settings, D, _model(), engine="spark")
    assert out["ok"], out.get("error")
    assert out["inputs"][0]["source"] == "synthetic"
    local = modelling.preview(settings, D, _model())
    assert out["row_count"] == local["row_count"]


@pytest.mark.spark
def test_spark_reads_the_local_datalake_before_spark_loads_the_object(spark_ok, settings):
    adyen = catalog.load_object(settings, D, "adyen_settlement_detail")
    assert catalog.run_object(settings, adyen, sample="clean", engine="local")[0]["status"] == "succeeded"
    local = modelling.preview(settings, D, _model())
    spark = modelling.preview(settings, D, _model(), engine="spark")
    assert spark["ok"], spark.get("error")
    assert spark["inputs"][0]["source"] == "local datalake (not loaded on Spark yet)"
    assert local["inputs"][0]["source"] == "datalake"
    assert spark["row_count"] == local["row_count"]
    key = lambda r: r["psp_reference"]  # noqa: E731
    assert sorted((r["psp_reference"], r["batch_id"]) for r in spark["rows"]) == \
        sorted((r["psp_reference"], r["batch_id"]) for r in local["rows"])
    assert sorted(spark["rows"], key=key)[0]["record_loaded_at"] == sorted(local["rows"], key=key)[0]["record_loaded_at"]

    assert catalog.run_object(settings, adyen, sample="clean", engine="spark")[0]["status"] == "succeeded"
    again = modelling.preview(settings, D, _model(), engine="spark")
    assert again["inputs"][0]["source"] == "spark datalake"


@pytest.mark.spark
def test_spark_applies_input_filter_and_history_like_local(spark_ok, settings):
    adyen = catalog.load_object(settings, D, "adyen_settlement_detail")
    for name in ("local", "spark"):
        assert catalog.run_object(settings, adyen, sample="clean", engine=name)[0]["status"] == "succeeded"
    sql = "SELECT psp_reference, journal_type, batch_id FROM sd"
    flt = _model(sql, filter="journal_type = 'Settled'")
    local, spark = modelling.preview(settings, D, flt), modelling.preview(settings, D, flt, engine="spark")
    assert spark["ok"], spark.get("error")
    assert spark["row_count"] == local["row_count"] > 0
    assert {r["journal_type"] for r in spark["rows"]} == {"Settled"}

    hist = _model(sql, read="history")
    local, spark = modelling.preview(settings, D, hist), modelling.preview(settings, D, hist, engine="spark")
    assert spark["ok"], spark.get("error")
    assert spark["inputs"][0]["source"] == "spark datalake history"
    assert spark["row_count"] == local["row_count"]
