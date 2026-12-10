"""The two-file pipeline demo: onboard from data/demo/payouts_v1.csv, then a delivery with a new column."""

from pathlib import Path

from data.synthetic.payouts import DEMO_NEW_COLUMN, write_demo_pair
from prism.core import catalog, onboard
from tests.conftest import REPO

D = "finance_accounting"


def test_committed_demo_files_match_the_generator(tmp_path):
    for generated in write_demo_pair(tmp_path):
        committed = REPO / "data" / "demo" / generated.name
        assert committed.read_bytes() == generated.read_bytes(), f"regenerate with: python -m data.synthetic.payouts"


def test_two_file_flow_on_a_new_object(settings):
    v1_path, v2_path = (REPO / "data" / "demo" / n for n in ("payouts_v1.csv", "payouts_v2_new_column.csv"))

    # 1. Onboard from the first file and publish version 1
    v1 = onboard.save_sample(settings, v1_path.name, v1_path.read_bytes())
    names = catalog.onboard_suggestions(settings, D, v1["id"], "adyen")
    assert names == {"object": "adyen_payouts", "file_pattern": "payouts_v*.csv", "loaded_before": []}
    draft = catalog.onboard_draft(settings, D, "adyen", names["object"], v1["id"])
    catalog.approve_draft(settings, draft["id"])
    catalog.publish_draft(settings, draft["id"])
    spec = catalog.load_object(settings, D, "adyen_payouts")
    assert catalog.run_object(settings, spec, sample=f"upload:{v1['id']}")[0]["status"] == "succeeded"

    # 2. The second delivery has an extra column: flagged before the lake
    v2 = onboard.save_sample(settings, v2_path.name, v2_path.read_bytes())
    assert f"upload:{v2['id']}" in [o["value"] for o in catalog.run_options(settings, spec)]
    flagged = catalog.run_object(settings, spec, sample=f"upload:{v2['id']}")[0]
    assert flagged["status"] == "stopped_schema_change"
    assert flagged["schema_change"]["added"] == [DEMO_NEW_COLUMN]

    # 3. Accept it in the editor: draft from the event, approve, publish version 2
    event = catalog.schema_events_for(settings, spec)[0]
    draft2 = catalog.start_draft(settings, D, "adyen_payouts", source_event=event["batch_id"])
    assert draft2["spec"]["columns"][-1]["name"] == "bank_country"
    catalog.approve_draft(settings, draft2["id"])
    assert catalog.publish_draft(settings, draft2["id"])["published_version"] == 2

    # 4. Rerun the second file: it loads and the new column has data
    spec2 = catalog.load_object(settings, D, "adyen_payouts")
    rerun = catalog.run_object(settings, spec2, sample=f"upload:{v2['id']}")[0]
    assert rerun["status"] == "succeeded", rerun["message"]
    lake = catalog.preview(settings, spec2, "datalake")  # onboarding ends at the datalake (D71)
    current = [r for r in lake["rows"] if r["latest_row_indicator"] == "Y"]
    assert len(current) == 40 and "bank_country" in lake["columns"]
    assert sum(1 for r in current if r["bank_country"]) == 20
    assert [v["version"] for v in catalog.object_versions(settings, D, "adyen_payouts")] == [2, 1]


def test_wrong_file_for_the_object_is_refused(settings):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    path = Path(REPO / "data" / "demo" / "payouts_v1.csv")
    sample = onboard.save_sample(settings, path.name, path.read_bytes())
    try:
        catalog.run_object(settings, spec, sample=f"upload:{sample['id']}")
    except ValueError as exc:
        assert "does not match" in str(exc)
    else:
        raise AssertionError("a file that does not match the pattern must be refused")
