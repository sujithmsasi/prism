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
    assert txn["read"] == "changes"  # it marked rows as processed: it reads changes instead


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
