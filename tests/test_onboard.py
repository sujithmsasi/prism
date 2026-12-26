from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from data.synthetic.payouts import write_payouts
from prism.api.app import create_app
from prism.core import catalog, onboard
from prism.core.lifecycle import LifecycleError
from prism.core.spec import ObjectSpec

D = "finance_accounting"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def test_infer_type_matches_the_staging_parser():
    assert onboard.infer_type(["1", "22", ""]) == "int"
    assert onboard.infer_type(["9999999999"]) == "bigint"
    assert onboard.infer_type(["007", "008"]) == "string"  # leading zeros are codes, not numbers
    assert onboard.infer_type(["1.5", "2.25"]) == "decimal(18,2)"
    assert onboard.infer_type(["0.12345678"]) == "decimal(18,8)"
    assert onboard.infer_type(["2026-11-30"]) == "date"
    assert onboard.infer_type(["2026-11-30 10:00:00"]) == "timestamp"
    assert onboard.infer_type(["yes", "no"]) == "boolean"
    assert onboard.infer_type(["EUR", "GBP"]) == "string"
    assert onboard.infer_type(["", ""]) == "string"


def test_suggestions():
    assert onboard.suggest_file_pattern("payout_summary_batch_501.csv") == "payout_summary_batch_*.csv"
    assert onboard.suggest_file_pattern("daily.csv") == "daily*.csv"
    assert onboard.suggest_object_name("adyen", "payout_summary_batch_501.csv") == "adyen_payout_summary"
    # dated files and Qlik change-table files (table name + __ct + a time stamp): the stamp is not the object (D130)
    assert onboard.suggest_object_name("adyen", "adyen_receive__ct_20261208T090000.csv") == "adyen_receive"
    assert onboard.suggest_file_pattern("adyen_receive__ct_20261208T090000.csv") == "adyen_receive__ct_*.csv"
    assert onboard.suggest_object_name("adyen", "payment_in_transit__ct_20261129T080000.csv") == \
        "adyen_payment_in_transit"
    assert onboard.suggest_object_name("adyen", "settlement_2026-12-08.csv") == "adyen_settlement"
    assert onboard.suggest_file_pattern("settlement_2026-12-08.csv") == "settlement_*.csv"
    assert onboard.suggest_file_pattern("sales_20261208_090000.csv") == "sales_*.csv"
    assert onboard.suggest_file_pattern("payouts_v1.csv") == "payouts_v*.csv"
    assert onboard.snake_case("Gross Amount (EUR)") == "gross_amount_eur"
    assert onboard.snake_case("PayoutDate") == "payout_date"


def test_upload_rejects_bad_files(settings):
    with pytest.raises(onboard.SampleError, match="csv"):
        onboard.save_sample(settings, "notes.txt", b"a,b\n1,2\n")
    with pytest.raises(onboard.SampleError, match="empty"):
        onboard.save_sample(settings, "x.csv", b"")
    with pytest.raises(onboard.SampleError, match="UTF-8"):
        onboard.save_sample(settings, "x.csv", b"\xff\xfe\x00")
    with pytest.raises(onboard.SampleError):
        onboard.save_sample(settings, "../evil.csv/..", b"a\n1\n")


def test_onboard_new_object_end_to_end(settings, tmp_path):
    path = write_payouts(tmp_path)
    sample = onboard.save_sample(settings, path.name, path.read_bytes())
    profile = catalog.profile_sample(settings, sample["id"])
    assert profile["rows"] == 25 and profile["candidate_key"] == ["Payout Reference"]
    types = {c["header"]: c["type"] for c in profile["columns"]}
    assert types["Payout Date"] == "timestamp" and types["Net Amount"] == "decimal(18,2)"
    assert types["Batch Number"] == "int"
    currency = next(c for c in profile["columns"] if c["header"] == "Currency")
    assert currency["pattern"] == "^[A-Z]{3}$"

    with pytest.raises(LifecycleError, match="already exists"):
        catalog.onboard_draft(settings, D, "adyen", "adyen_settlement_detail", sample["id"])
    with pytest.raises(LifecycleError, match="source system"):
        catalog.onboard_draft(settings, D, "nope", "adyen_payout_summary", sample["id"])

    draft = catalog.onboard_draft(settings, D, "adyen", "adyen_payout_summary", sample["id"])
    assert draft["valid"], draft["errors"]
    assert draft["spec"]["key"] == ["payout_reference"]
    assert catalog.start_draft(settings, D, "adyen_payout_summary")["id"] == draft["id"]
    catalog.approve_draft(settings, draft["id"])
    assert catalog.publish_draft(settings, draft["id"])["published_version"] == 1

    names = [d for d in catalog.list_domains(settings)[0]["objects"]]
    assert {"adyen_payout_summary", "adyen_settlement_detail"} <= set(names)
    spec = catalog.load_object(settings, D, "adyen_payout_summary")
    assert spec.table_name == "fin_adyen_payout_summary"
    options = [o["value"] for o in catalog.run_options(settings, spec)]
    assert options == ["landed", f"upload:{sample['id']}"]  # settlement samples do not match this pattern
    result = catalog.run_object(settings, spec, sample=f"upload:{sample['id']}")[0]
    assert result["status"] == "succeeded", result
    assert spec.base.enabled is False  # onboarding ends at the datalake (D71)
    assert catalog.preview(settings, spec, "datalake")["total"] == 25
    assert catalog.preview(settings, spec, "base")["total"] == 0
    # the same file offered again at onboarding names the object that loaded it (D130)
    content = Path(onboard.get_sample(settings, sample["id"])["path"]).read_bytes()
    again = onboard.save_sample(settings, "payout_summary_copy.csv", content)
    hits = catalog.onboard_suggestions(settings, D, again["id"], "adyen")["loaded_before"]
    assert [(h["domain"], h["object"]) for h in hits] == [(D, "adyen_payout_summary")]
    assert hits[0]["batch_id"] == result["batch_id"]
    assert "datalake_to_base" not in {c["name"] for c in result["checks"]}
    settlement = catalog.load_object(settings, D, "adyen_settlement_detail")
    assert [o["value"] for o in catalog.run_options(settings, settlement)][:2] == ["landed", "clean"]


def test_onboard_api(client):
    sample = client.post("/api/samples/synthetic/payout_summary").json()
    assert sample["name"] == "payout_summary_batch_501.csv"
    up = client.post("/api/samples/upload?filename=mine.csv", content=b"Id,Amount\n1,2.50\n2,3.00\n").json()
    assert client.get(f"/api/samples/{up['id']}/profile").json()["candidate_key"] == ["Id"]
    assert client.post("/api/samples/upload?filename=mine.txt", content=b"x").status_code == 422
    suggest = client.get(f"/api/onboard/suggest?domain={D}&system=adyen&sample_id={sample['id']}").json()
    assert suggest["object"] == "adyen_payout_summary"
    body = {"domain": D, "system": "adyen", "object": suggest["object"], "sample_id": sample["id"]}
    draft = client.post("/api/onboard", json=body).json()
    assert draft["status"] == "draft" and draft["live_yaml"] == "" and draft["yaml"]
    assert client.post("/api/onboard", json=dict(body, object="Bad Name")).status_code == 409
    assert client.get("/api/samples/000000000000/profile").status_code == 404


def test_a_spec_without_the_base_flag_ends_at_the_datalake(spec):
    """Objects onboarded before base.enabled existed have no flag: they keep no base table (D74)."""
    data = spec.model_dump(mode="json")
    data["base"].pop("enabled")
    assert ObjectSpec.model_validate(data).base.enabled is False
    assert spec.base.enabled is True  # the seeded repo specs say so explicitly
