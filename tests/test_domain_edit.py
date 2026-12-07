"""Edit an existing domain and add source systems of any type to it; datalake row counts; favicon (D77)."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, domains, local_overrides
from tests.test_auth_domains import NEW_DOMAIN

D = "finance_accounting"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"), raise_server_exceptions=False)


def test_edit_a_repo_domain_in_this_workspace_until_reset(settings, client):
    repo_file = settings.specs / D / "_domain.yaml"
    before = repo_file.read_text(encoding="utf-8")
    r = client.put(f"/api/domains/{D}", json={"owner": "Finance data owner", "description": "Ledger and payments.",
                                              "steward": "Finance steward", "classification": "confidential",
                                              "tags": ["Ledger", " payments "]})
    assert r.status_code == 200, r.text
    dom = catalog.load_domain(settings, D)
    assert dom.owner == "Finance data owner" and dom.steward == "Finance steward"
    assert dom.classification == "confidential" and dom.tags == ["ledger", "payments"]
    assert dom.source_systems  # systems are untouched
    assert repo_file.read_text(encoding="utf-8") == before
    assert local_overrides.load(settings, D)["details"]["owner"] == "Finance data owner"
    catalog.reset_local_data(settings)
    assert catalog.load_domain(settings, D).owner != "Finance data owner"


def test_edit_a_ui_domain_rewrites_its_local_file(settings, client):
    domains.create(settings, NEW_DOMAIN)
    r = client.put("/api/domains/treasury", json={"owner": "New owner", "description": "", "tags": []})
    assert r.status_code == 200, r.text
    dom = catalog.load_domain(settings, "treasury")
    assert dom.owner == "New owner" and dom.description is None and dom.tags == [] and dom.steward is None
    assert [s.name for s in dom.source_systems] == ["bank_statements", "treasury_db"]


def test_edit_domain_needs_an_owner_and_a_real_domain(client):
    assert client.put(f"/api/domains/{D}", json={"owner": "  "}).status_code == 422
    assert client.put(f"/api/domains/{D}", json={"owner": "x", "classification": "secret"}).status_code == 422
    assert client.put("/api/domains/nope", json={"owner": "x"}).status_code == 404


@pytest.mark.parametrize("connector,cdc_tool,where", [
    ("file_csv", None, "landing_location"), ("cdc", "aws_dms", "landing_location"),
    ("kafka", None, "connection_ref"), ("salesforce", None, "connection_ref"),
])
def test_add_a_source_system_of_any_type_to_an_existing_domain(settings, client, connector, cdc_tool, where):
    r = client.post(f"/api/domains/{D}/source-systems",
                    json={"name": "treasury_bank", "connector": connector, "cdc_tool": cdc_tool})
    assert r.status_code == 200, r.text
    system = next(s for s in catalog.load_domain(settings, D).source_systems if s.name == "treasury_bank")
    assert system.connectors == [connector] and getattr(system.method(connector), where)
    assert client.get(f"/api/domains/{D}/systems/treasury_bank").status_code == 200


def test_domain_page_counts_current_datalake_rows(settings, client):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    catalog.run_object(settings, spec, sample=next(iter(catalog.SAMPLES)))
    page = client.get(f"/api/domains/{D}/page").json()
    assert page["kpis"]["datalake_rows"] > 0
    summary = next(o for o in client.get(f"/api/domains/{D}/systems/adyen").json()["objects"]
                   if o["object"] == "adyen_settlement_detail")
    with catalog.engine_session(settings) as engine:
        assert summary["datalake_rows"] == engine.count_current(spec, "datalake")


def test_favicon_is_served_from_the_built_app(settings, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    c = TestClient(create_app(settings, web_dist=dist))
    assert c.get("/favicon.svg").text == "<svg/>"
    assert c.get("/domains/x").text == "<html></html>"
