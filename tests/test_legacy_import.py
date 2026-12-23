"""Import an existing job as a draft multi-step model (D116)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import legacy_import, modelling

D = "finance_accounting"
JOB = (Path(__file__).parent / "fixtures" / "legacy" / "merchant_master_job.py").read_text()


def test_python_job_becomes_typed_and_sql_steps(settings):
    r = legacy_import.analyse(settings, D, JOB)
    assert r["script_kind"] == "python"
    steps = {s["name"]: s for s in r["steps"]}
    assert list(steps) == ["latest_txn", "txn_card", "merchant_totals", "new_rows"]
    assert steps["latest_txn"] == {**steps["latest_txn"], "type": "latest_per_key", "from": "onetimetransaction",
                                   "partition_by": ["transaction_id"], "order_by": ["updated_at DESC"],
                                   "filter": "status <> 'void'"}
    assert steps["merchant_totals"]["type"] == "aggregate"
    assert steps["txn_card"]["type"] == "sql" and "FROM latest_txn AS t" in steps["txn_card"]["sql"]
    assert "prod_db" not in steps["txn_card"]["sql"]  # physical names become input aliases
    assert r["output"] == "new_rows" and r["key"] == ["merchant_account"]
    assert r["load"]["pattern"] == "merge" and r["load"]["when_no_rows"] == "skip"


def test_boilerplate_becomes_declarations(settings):
    r = legacy_import.analyse(settings, D, JOB)
    kinds = [x["kind"] for x in r["replaced"]]
    for kind in ("session_setup", "anti_join", "audit_column", "row_count_gate", "table_exists", "merge",
                 "create_table", "processed_flag_write", "audit_table"):
        assert kind in kinds, kind
    new_rows = next(s for s in r["steps"] if s["name"] == "new_rows")
    assert "md5" not in new_rows["sql"].lower() and "processed_flag" not in new_rows["sql"]
    assert "merchant_master" not in new_rows["sql"]  # the anti-join to its own target is gone
    txn = next(i for i in r["spec"]["inputs"] if i["ref"] == "onetimetransaction")
    assert txn.get("read") != "changes"  # part totals would replace the right ones (D192)
    assert any(q["kind"] == "changed_rows" for q in r["questions"]) or txn["touches"]


def test_questions_are_listed_never_decided(settings):
    r = legacy_import.analyse(settings, D, JOB)
    kinds = [q["kind"] for q in r["questions"]]
    assert kinds.count("environment_value") == 3  # account id, storage location, region
    for kind in ("local_time", "duplicates", "commented_out", "cast_join_key", "trimmed_key"):
        assert kind in kinds, kind
    assert all(q["line"] for q in r["questions"] if q["kind"] != "key")
    assert r["spec"]["agent"]["skill"] == "import_existing_job"
    assert len(r["spec"]["agent"]["requirements"]) == len(r["questions"])


def test_draft_builds_and_previews(settings):
    r = legacy_import.analyse(settings, D, JOB, model="merchant_master")
    assert r["ready"] and not r["unmapped"]
    p = modelling.preview(settings, D, r["spec"])
    assert p["ok"], p.get("error")
    assert [s["rows"] for s in p["steps"]] == [20, 20, 20, 20]


def test_unknown_tables_must_be_mapped(settings):
    script = JOB.replace("prod_db.paninfo", "card_db.card_master")
    r = legacy_import.analyse(settings, D, script)
    assert r["unmapped"] == ["card_db.card_master"] and not r["ready"]
    with pytest.raises(legacy_import.ImportError_, match="map every table"):
        legacy_import.create_draft(settings, D, script, model="mm")
    mapped = legacy_import.analyse(settings, D, script, mapping={"card_db.card_master": "paninfo"})
    assert mapped["ready"]
    assert any(i["ref"] == "paninfo" and i["alias"] == "card_master" for i in mapped["spec"]["inputs"])


def test_create_draft_saves_the_model(settings):
    detail = legacy_import.create_draft(settings, D, JOB, model="merchant_master")
    assert detail["status"] == "draft" and detail["spec"]["build"]["mode"] == "steps"
    assert detail["build_error"] is None and detail["target_columns"]
    with pytest.raises(legacy_import.ImportError_, match="already exists"):
        legacy_import.create_draft(settings, D, JOB, model="merchant_master")


def test_plain_sql_script(settings):
    script = """
    CREATE OR REPLACE TEMPORARY VIEW pan_latest AS
    SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY pan_id ORDER BY updated_at DESC) AS rn FROM raw.paninfo) x
    WHERE rn = 1;
    INSERT OVERWRITE TABLE base.card AS SELECT pan_id, card_scheme FROM pan_latest;
    """
    r = legacy_import.analyse(settings, D, script, model="card")
    assert r["script_kind"] == "sql"
    assert [s["type"] for s in r["steps"]][0] == "latest_per_key"
    assert r["load"]["pattern"] == "full"
    assert any(q["kind"] == "key" for q in r["questions"])
    detail = legacy_import.create_draft(settings, D, script, model="card", key=["pan_id"])
    assert detail["spec"]["key"] == ["pan_id"]


def test_nothing_to_import(settings):
    with pytest.raises(legacy_import.ImportError_, match="no SELECT"):
        legacy_import.analyse(settings, D, "import os\nprint('hello')\n")
    with pytest.raises(legacy_import.ImportError_, match="paste or upload"):
        legacy_import.analyse(settings, D, "  ")


def test_api(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/models/import"
    r = client.post(f"{base}/analyse", json={"script": JOB}).json()
    assert r["ready"] and r["spec"]["model"] == "merchant_master"  # named after the merge target
    assert client.post(f"{base}/analyse", json={"script": ""}).status_code == 422
    d = client.post(f"{base}/draft", json={"script": JOB, "model": "mm"}).json()
    assert d["status"] == "draft"
    assert client.get(f"/api/domains/{D}/models/mm").status_code == 200


# A Glue job written the way long master jobs often are (D118) -------------------------------------------

GLUE_JOB = (Path(__file__).parent / "fixtures" / "legacy" / "customer_profile_master_job.py").read_text()
SOURCES = {f"glue_catalog.{t}" for t in (
    "customer_master.customer_party_master", "customer_master.customer_history_master",
    "service_master.service_usage_master", "orders_master.order_master",
    "support_master.support_interaction_master", "policy_master.policy_term_master",
    "policy_master.life_policy_master")}


def test_fstring_constants_resolve_to_tables(settings):
    out = legacy_import.analyse(settings, D, GLUE_JOB)
    assert {t["table"] for t in out["tables"]} == SOURCES  # not the target, not a DataFrame view
    assert not [q for q in out["questions"] if q["kind"] == "placeholder"]


def test_dataframe_views_and_target_reads_are_not_steps(settings):
    out = legacy_import.analyse(settings, D, GLUE_JOB)
    assert [s["name"] for s in out["steps"]] == ["customer_term_activity", "account_aggregates", "df_final"]
    assert out["output"] == "df_final"
    assert out["key"] == ["account_region_code", "account_number"]
    kinds = {r["kind"] for r in out["replaced"]}
    assert {"anti_join", "merge", "create_table", "processed_flag_write", "audit_table"} <= kinds


def test_header_comments_and_audit_ddl_raise_no_questions(settings):
    out = legacy_import.analyse(settings, D, GLUE_JOB)
    commented = [q for q in out["questions"] if q["kind"] == "commented_out"]
    assert len(commented) == 1 and "daily_processed_ind" in commented[0]["found"]
    assert not [q for q in out["questions"] if q["kind"] in ("unhandled", "unparsed")]
    assert [r for r in out["replaced"] if r["kind"] == "audit_table" and "CREATE" in r["found"]]


def merge_job(where: str, more: str = "") -> str:
    return f"""MERGE INTO base.card_transaction x USING (SELECT t.transaction_id, t.amount FROM lake.onetimetransaction t
        WHERE {where}) s ON x.transaction_id = s.transaction_id WHEN MATCHED THEN UPDATE SET amount = s.amount
        WHEN NOT MATCHED THEN INSERT *;
        {more}"""


@pytest.mark.parametrize("where", ["t.refund_flag = 'Y'", "t.amount > 1 AND t.card_present_ind = 'Y'"])
def test_a_flag_of_the_business_stays_in_the_sql(settings, where):
    """Only a column that says "processed", or that the job itself writes, marks the rows it has read."""
    r = legacy_import.analyse(settings, D, merge_job(where))
    assert where in " ".join(s["sql"] for s in r["steps"])
    assert not r["read_changes"] and "processed_flag_read" not in {x["kind"] for x in r["replaced"]}
    asked = next(q for q in r["questions"] if q["kind"] == "flag_condition")
    assert "marks the rows" in asked["question"] and asked["line"]


@pytest.mark.parametrize("where", ["t.is_processed = 'N'", "(t.is_processed = 'N')", "t.is_processed <> 'Y'",
                                   "(t.is_processed = 'N' OR t.is_processed IS NULL)", "NOT t.is_processed = 'Y'",
                                   "COALESCE(t.is_processed, 'N') = 'N'", "t.is_processed IS NULL"])
def test_the_whole_processed_condition_goes(settings, where):
    r = legacy_import.analyse(settings, D, merge_job(f"{where} AND t.amount > 1"))
    sql = " ".join(s["sql"] for s in r["steps"])
    assert "is_processed" not in sql and "t.amount > 1" in sql and r["read_changes"]


def test_a_processed_flag_mixed_with_another_condition_is_asked_about(settings):
    r = legacy_import.analyse(settings, D, merge_job("(t.is_processed = 'N' OR t.amount > 100)"))
    assert "is_processed" in " ".join(s["sql"] for s in r["steps"])
    assert any(q["kind"] == "flag_condition" for q in r["questions"])


def test_a_flag_that_the_job_writes_is_a_processed_flag(settings):
    r = legacy_import.analyse(settings, D, merge_job("t.sent_flag = 'N'", "UPDATE lake.onetimetransaction SET sent_flag = 'Y'"))
    assert "sent_flag" not in " ".join(s["sql"] for s in r["steps"]) and r["read_changes"]
