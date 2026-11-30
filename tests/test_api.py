import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app

BASE = "/api/objects/finance_accounting/adyen_settlement_detail"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def test_read_routes(client):
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/domains").json()[0]["domain"] == "finance_accounting"
    home = client.get("/api/domains/finance_accounting").json()
    assert home["source_systems"][0]["name"] == "adyen"
    detail = client.get(BASE).json()
    assert detail["spec"]["object"] == "adyen_settlement_detail"
    assert detail["yaml"].startswith("spec_version: 1")
    assert client.get(BASE + "/runs").json() == []
    assert len(client.get("/api/samples").json()) == 4
    assert "object_spec" in client.get("/api/spec-schema").json()


def test_not_found(client):
    assert client.get("/api/domains/nope").status_code == 404
    assert client.get("/api/objects/finance_accounting/nope").status_code == 404
    assert client.get(BASE + "/data?layer=mart").status_code == 404
    assert client.post(BASE + "/runs", json={"sample": "nope"}).status_code == 404


def test_run_now_then_tests_alerts_and_data(client):
    r = client.post(BASE + "/runs", json={"sample": "clean"}).json()
    assert r["results"][0]["status"] == "succeeded"
    assert r["summary"]["base_rows"] == 40
    bad = client.post(BASE + "/runs", json={"sample": "bad_data"}).json()["results"][0]
    assert bad["status"] == "stopped_tests_failed"
    assert any(c["status"] == "FAIL" for c in bad["checks"])

    client.post(BASE + "/runs", json={"sample": "extra_column"})
    events = client.get(BASE + "/schema-events").json()
    draft = client.get(f"{BASE}/schema-events/{events[0]['batch_id']}/draft").json()
    assert draft["spec"]["columns"][-1]["source"] == "Acquirer Reference"
    assert client.get(BASE + "/schema-events/none/draft").status_code == 404

    data = client.get(BASE + "/data?layer=base&limit=3").json()
    assert data["table"] == "base.fin_adyen_settlement_detail" and len(data["rows"]) == 3
    assert len(client.get(BASE + "/runs").json()) == 3


def test_spec_preview(client):
    spec = client.get(BASE).json()["spec"]
    assert client.post("/api/spec/preview", json={"spec": spec}).json()["valid"]
    spec["key"] = []
    errors = client.post("/api/spec/preview", json={"spec": spec}).json()["errors"]
    assert errors[0]["loc"] == ["key"]


def test_reset(client, settings):
    client.post(BASE + "/runs", json={"sample": "clean"})
    assert client.post("/api/local/reset").json() == {"status": "reset", "left": []}
    assert not settings.warehouse.exists()


def test_serves_built_ui(settings, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>prism</html>")
    client = TestClient(create_app(settings, web_dist=dist))
    assert "prism" in client.get("/domains/finance_accounting").text
    assert client.get("/api/nothing").status_code == 404


def test_spec_preview_labels_change_against_published(client):
    spec = client.get(BASE).json()["spec"]
    spec["description"] = "edited"
    body = {"spec": spec, "compare_to": "finance_accounting/adyen_settlement_detail"}
    assert client.post("/api/spec/preview", json=body).json()["change"]["kind"] == "compatible"
    body["compare_to"] = "finance_accounting/nope"
    assert client.post("/api/spec/preview", json=body).status_code == 404
