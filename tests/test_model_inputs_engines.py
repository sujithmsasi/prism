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
    def pairs(out):
        return sorted((str(r["psp_reference"]), r["batch_id"], str(r["record_loaded_at"])[:19]) for r in out["rows"])

    assert pairs(spark) == pairs(local)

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


@pytest.mark.spark
def test_spark_runs_a_model_with_parameters_in_its_sql_and_filter(spark_ok, settings):
    """Spark with Iceberg's SQL extensions leaves `:name` named arguments unbound (UNBOUND_SQL_PARAMETER), so the
    seeded merchant_activity (it uses :open_status) failed on Spark. Values are now written into the SQL as typed
    literals at the places the compiler marks (D155)."""
    spec, _ = modelling.load_model(settings, D, "merchant_activity")
    data = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["params"].append({"name": "min_amount", "type": "decimal", "default": "0.5"})
    data["inputs"][0]["filter"] = "amount >= :min_amount AND status <> 'it''s :not_a_param'"
    local, spark = modelling.preview(settings, D, data), modelling.preview(settings, D, data, engine="spark")
    assert local["ok"], local.get("error")
    assert spark["ok"], spark.get("error")
    assert spark["row_count"] == local["row_count"] > 0


# A column the published spec has but the datalake does not have yet ------------------------------------------

PAYOUT_SQL = """
SELECT payout_reference, merchant_account, bank_country AS payout_bank_country
FROM ap
"""


def _payouts_v1_on_spark_v2_local(settings, spark: bool):
    """The reported case: payouts_v1 loaded on Spark, then payouts_v2 (new column bank_country) accepted,
    published as version 2 and loaded only on the local engine."""
    from prism.core import onboard
    from tests.conftest import REPO

    v1_path, v2_path = (REPO / "data" / "demo" / n for n in ("payouts_v1.csv", "payouts_v2_new_column.csv"))
    v1 = onboard.save_sample(settings, v1_path.name, v1_path.read_bytes())
    draft = catalog.onboard_draft(settings, D, "adyen", "adyen_payouts", v1["id"])
    catalog.approve_draft(settings, draft["id"])
    catalog.publish_draft(settings, draft["id"])
    spec = catalog.load_object(settings, D, "adyen_payouts")
    first = catalog.run_object(settings, spec, sample=f"upload:{v1['id']}", engine="spark" if spark else "local")
    assert first[0]["status"] == "succeeded", first[0]["message"]
    v2 = onboard.save_sample(settings, v2_path.name, v2_path.read_bytes())
    assert catalog.run_object(settings, spec, sample=f"upload:{v2['id']}")[0]["status"] == "stopped_schema_change"
    event = catalog.schema_events_for(settings, spec)[0]
    draft2 = catalog.start_draft(settings, D, "adyen_payouts", source_event=event["batch_id"])
    catalog.approve_draft(settings, draft2["id"])
    catalog.publish_draft(settings, draft2["id"])
    if spark:
        spec2 = catalog.load_object(settings, D, "adyen_payouts")
        assert catalog.run_object(settings, spec2, sample=f"upload:{v2['id']}")[0]["status"] == "succeeded"
    return v2


def _payout_model(read: str | None = None) -> dict:
    inp = {"ref": "adyen_payouts", "alias": "ap", "kind": "object", **({"read": read} if read else {})}
    return {"domain": D, "model": "payout_country", "layer": "base", "inputs": [inp],
            "build": {"mode": "sql", "sql": PAYOUT_SQL}, "key": ["payout_reference"]}


def test_local_input_has_every_spec_column_even_before_a_file_brings_it(settings):
    """Version 2 of the spec adds bank_country, but no file with it has loaded yet: the input still has the
    column, blank, and the run says so."""
    _payouts_v1_on_spark_v2_local(settings, spark=False)
    out = modelling.preview(settings, D, _payout_model())
    assert out["ok"], out.get("error")
    ap = out["inputs"][0]
    assert ap["source"] == "datalake" and ap["missing_columns"] == ["bank_country"]
    assert "bank_country" in ap["columns"]
    assert {r["payout_bank_country"] for r in out["rows"]} == {None}
    warn = [w for w in out["warnings"] if w["kind"] == "missing_columns"]
    assert len(warn) == 1 and warn[0]["input"] == "ap" and "bank_country" in warn[0]["message"]


@pytest.mark.spark
def test_spark_input_has_a_column_spark_has_not_loaded_yet(spark_ok, settings):
    """The reported failure: UNRESOLVED_COLUMN bank_country. The Spark datalake had only payouts_v1; the newer
    file with bank_country was loaded on the local engine only. The Spark input now has the column, blank."""
    v2 = _payouts_v1_on_spark_v2_local(settings, spark=True)
    for read in (None, "history"):
        out = modelling.preview(settings, D, _payout_model(read), engine="spark")
        assert out["ok"], out.get("error")
        ap = out["inputs"][0]
        assert ap["source"].startswith("spark datalake") and ap["missing_columns"] == ["bank_country"]
        assert {r["payout_bank_country"] for r in out["rows"]} == {None}
        assert any(w["kind"] == "missing_columns" and "Spark" in w["message"] for w in out["warnings"])

    spec2 = catalog.load_object(settings, D, "adyen_payouts")
    loaded = catalog.run_object(settings, spec2, sample=f"upload:{v2['id']}", engine="spark")[0]
    assert loaded["status"] == "succeeded", loaded["message"]
    out = modelling.preview(settings, D, _payout_model(), engine="spark")
    assert out["inputs"][0]["missing_columns"] == []
    assert not [w for w in out["warnings"] if w["kind"] == "missing_columns"]
    assert sum(1 for r in out["rows"] if r["payout_bank_country"]) == 20
