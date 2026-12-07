"""Demo sign-in (D47), domain onboarding (D46) and the activity log (D48)."""

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import activity, auth, catalog, domain_store, domains, lifecycle

NEW_DOMAIN = {
    "domain": "treasury",
    "owner": "Treasury data owner",
    "description": "Cash positions and bank balances.",
    "steward": "Treasury steward",
    "classification": "confidential",
    "tags": ["Cash", " liquidity ", ""],
    "source_systems": [
        {"name": "bank_statements", "connector": "file_csv", "description": "Daily statements"},
        {"name": "treasury_db", "connector": "jdbc", "landing_location": ""},
    ],
}


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def write_config(settings, text):
    (settings.root / "config.yaml").write_text(text, encoding="utf-8")


# Sign-in -----------------------------------------------------------------------------------------

def test_token_round_trip_and_tamper():
    token = auth.make_token("admin", hours=1)
    assert auth.read_token(token) == "admin"
    payload, sig = token.rsplit(".", 1)
    assert auth.read_token(payload + "." + sig[:-2] + "xx") is None
    assert auth.read_token(auth.make_token("admin", hours=1, now=0)) is None  # expired
    assert auth.read_token(None) is None and auth.read_token("garbage") is None


def test_default_users_and_password(settings, monkeypatch):
    monkeypatch.delenv("PRISM_DEMO_PASSWORD", raising=False)
    cfg = auth.public_config(settings)
    assert cfg["enabled"] and not cfg["enforce_api"]
    assert [u["role"] for u in cfg["users"]] == ["admin", "engineer", "steward", "viewer"]
    assert cfg["password_hint"] == "prism"
    user, token = auth.sign_in(settings, "Admin ", "prism")
    assert user["role"] == "admin" and auth.user_from_token(settings, token)["username"] == "admin"
    with pytest.raises(auth.AuthError):
        auth.sign_in(settings, "admin", "wrong")
    with pytest.raises(auth.AuthError):
        auth.sign_in(settings, "nobody", "prism")


def test_password_from_env_hides_hint(settings, monkeypatch):
    monkeypatch.setenv("PRISM_DEMO_PASSWORD", "s3cret-demo")
    assert auth.public_config(settings)["password_hint"] is None
    with pytest.raises(auth.AuthError):
        auth.sign_in(settings, "admin", "prism")
    assert auth.sign_in(settings, "admin", "s3cret-demo")[0]["username"] == "admin"


def test_users_from_config(settings):
    write_config(settings, "auth:\n  users:\n  - {username: ops, name: Ops lead, role: steward}\n"
                           "  - {username: odd, role: superuser}\n")
    users = auth.load_config(settings).users
    assert users == [{"username": "ops", "name": "Ops lead", "role": "steward"},
                     {"username": "odd", "name": "odd", "role": "viewer"}]


def test_login_flow_sets_cookie_and_names_draft_author(client, settings, monkeypatch):
    monkeypatch.delenv("PRISM_DEMO_PASSWORD", raising=False)
    monkeypatch.delenv("PRISM_APPROVER", raising=False)
    assert client.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "no"}).status_code == 401
    r = client.post("/api/auth/login", json={"username": "engineer", "password": "prism"})
    assert r.status_code == 200 and auth.COOKIE in r.cookies
    assert client.get("/api/auth/me").json()["user"]["name"] == "Data engineer"

    draft = client.post("/api/objects/finance_accounting/adyen_settlement_detail/drafts", json={}).json()
    assert draft["author"] == "Data engineer"
    assert lifecycle.approver_name() == "local user"  # outside a request nobody is signed in

    client.post("/api/auth/logout")
    assert client.get("/api/auth/me").status_code == 401
    kinds = [a["kind"] for a in activity.feed(settings)]
    assert "sign_in" in kinds and "sign_out" in kinds


def test_api_open_by_default_and_enforced_when_configured(client, settings, monkeypatch):
    monkeypatch.delenv("PRISM_DEMO_PASSWORD", raising=False)
    assert client.get("/api/domains").status_code == 200
    write_config(settings, "auth:\n  enforce_api: true\n")
    assert client.get("/api/domains").status_code == 401
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/auth/config").status_code == 200
    client.post("/api/auth/login", json={"username": "viewer", "password": "prism"})
    assert client.get("/api/domains").status_code == 200


def test_auth_disabled(client, settings):
    write_config(settings, "auth:\n  enabled: false\n")
    assert client.get("/api/auth/me").json() == {"enabled": False, "user": None}


# Domain onboarding -------------------------------------------------------------------------------

def test_preview_fills_defaults_and_validates(settings):
    result = domains.preview(settings, NEW_DOMAIN)
    assert result["valid"], result["errors"]
    spec = yaml.safe_load(result["yaml"])
    assert spec["tags"] == ["cash", "liquidity"]
    assert spec["source_systems"][0]["methods"][0]["landing_location"] == "landing/treasury/bank_statements/"
    assert spec["source_systems"][1]["methods"][0]["connection_ref"] == "PRISM_TREASURY_DB_URL"

    bad = domains.preview(settings, {**NEW_DOMAIN, "domain": "Treasury Ops", "owner": ""})
    assert not bad["valid"] and bad["errors"][0]["loc"] == ["domain"]
    clash = domains.preview(settings, {**NEW_DOMAIN, "domain": "finance_accounting"})
    assert clash["errors"] == [{"loc": ["domain"], "msg": "a domain named finance_accounting already exists"}]


def test_create_then_list_load_onboard_and_delete(settings):
    domains.create(settings, NEW_DOMAIN, actor="Platform admin")
    assert domain_store.origin(settings, "treasury") == "local"
    listed = {d["domain"]: d for d in catalog.list_domains(settings)}
    assert listed["treasury"]["origin"] == "local" and listed["finance_accounting"]["origin"] == "repo"
    assert catalog.load_domain(settings, "treasury").classification == "confidential"
    with pytest.raises(domains.DomainError):
        domains.create(settings, NEW_DOMAIN)

    cards = {c["domain"]: c for c in domains.portfolio(settings)}
    assert cards["treasury"]["kpis"]["objects"] == 0 and len(cards["treasury"]["systems"]) == 2
    assert cards["finance_accounting"]["kpis"]["objects"] >= 1

    with pytest.raises(domains.DomainError):
        domains.delete(settings, "finance_accounting")
    with pytest.raises(catalog.NotFound):
        domains.delete(settings, "nope")
    domains.delete(settings, "treasury", actor="Platform admin")
    assert domain_store.origin(settings, "treasury") is None
    kinds = [a["kind"] for a in activity.feed(settings, kind="domain")]
    assert kinds == ["domain_deleted", "domain_created"]


def test_domain_api(client, settings):
    assert client.post("/api/domains/preview", json={"spec": NEW_DOMAIN}).json()["valid"]
    created = client.post("/api/domains", json={"spec": NEW_DOMAIN})
    assert created.status_code == 200 and created.json()["origin"] == "local"
    assert client.post("/api/domains", json={"spec": NEW_DOMAIN}).status_code == 422
    assert client.get("/api/domains/treasury/page").json()["owner"] == "Treasury data owner"
    assert {c["domain"] for c in client.get("/api/portfolio").json()} == {"finance_accounting", "treasury"}
    assert client.delete("/api/domains/finance_accounting").status_code == 409
    assert client.delete("/api/domains/treasury").status_code == 200
    assert client.get("/api/domains/treasury").status_code == 404


def test_reset_removes_ui_domains(client, settings):
    client.post("/api/domains", json={"spec": NEW_DOMAIN})
    client.post("/api/local/reset")
    assert [d["domain"] for d in client.get("/api/domains").json()] == ["finance_accounting"]


# Activity ----------------------------------------------------------------------------------------

def test_activity_includes_runs_and_filters(client, settings):
    client.post("/api/objects/finance_accounting/adyen_settlement_detail/runs", json={"sample": "clean"})
    activity.record(settings, "sign_in", "Platform admin", "Platform admin signed in")
    feed = client.get("/api/activity").json()
    assert {"run", "sign_in"} <= {a["kind"] for a in feed}
    assert all(a["kind"] == "run" for a in client.get("/api/activity?kind=run").json())
    with pytest.raises(ValueError):
        activity.record(settings, "nonsense", None, "x")
