"""The card a reviewer opens on a table or column named in a request (D160)."""

from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, object_card
from prism.core.ledger import Ledger

D = "finance_accounting"


def test_card_for_an_object_column_and_a_wrong_name(settings):
    out = object_card.card(settings, D, "adyen_settlement_detail", column="psp_ref")
    assert out["found"] and out["kind"] == "object" and out["system"] == "adyen"
    assert {"name": "psp_reference", "type": "string"}.items() <= next(
        c for c in out["columns"] if c["name"] == "psp_reference").items()
    assert out["column"] == {"name": "psp_ref", "found": False, "closest": ["psp_reference"]}
    assert out["loads"] == [] and out["sample"] is None and out["data"] == "synthetic"
    assert object_card.card(settings, D, "adyen_settlement_detail", "psp_reference")["column"]["found"] is True
    near = object_card.card(settings, D, "adyen_settlement_detail", "net_amount")["column"]["closest"]
    assert set(near) <= {"net_credit", "net_debit", "net_currency"} and len(near) == 3  # names sharing a word first
    missing = object_card.card(settings, D, "adyen_setlement_detail")
    assert missing["found"] is False and missing["closest"][0] == "adyen_settlement_detail"


def test_card_shows_loads_by_engine_and_a_masked_sample(settings, monkeypatch):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    ledger = Ledger(settings.warehouse)
    for engine, when in (("spark_iceberg", "2026-12-18T03:05:33"), ("local_iceberg", "2026-12-17T10:00:00")):
        ledger.record_run({"table": spec.table_name, "status": "succeeded", "engine": engine, "started": when,
                           "finished": when, "file": "f.csv", "rows": {"datalake": 3}})
    asked = []

    def preview(_s, _spec, layer, limit, engine=None):
        asked.append((layer, limit, engine))
        return {"columns": ["key_hash", "psp_reference", "merchant_reference"], "total": 3,
                "rows": [{"key_hash": "ab12", "psp_reference": "PSP1", "merchant_reference": "a.person@example.com"}]}

    monkeypatch.setattr(catalog, "preview", preview)
    out = object_card.card(settings, D, "adyen_settlement_detail")
    assert [x["engine"] for x in out["loads"]] == ["spark", "local"]  # newest first
    assert asked == [("datalake", 5, "spark")]  # sample from the engine that loaded last
    row = out["sample"]["rows"][0]
    assert row["psp_reference"] == "PSP1" and row["merchant_reference"] != "a.person@example.com"
    assert out["sample"]["columns"] == ["psp_reference", "merchant_reference"]  # spec columns only, spec order
    assert out["sample"]["engine"] == "spark" and out["sample"]["total"] == 3
    assert out["sample"]["masked"] == ["merchant_reference"]  # an email in the values is masked


def test_card_api(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    body = client.get(f"/api/domains/{D}/catalog-card/adyen_settlement_detail?column=amount").json()
    assert body["found"] and body["column"]["found"] is False
    assert client.get(f"/api/domains/{D}/catalog-card/nope").json()["found"] is False
