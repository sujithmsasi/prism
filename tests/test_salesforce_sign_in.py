"""Sign in with Salesforce (D111): the OAuth 2.0 web server flow with PKCE, the refresh token kept encrypted in
PRISM's own store, and the demo org's stand-in login page. No network: the stand-in org answers every call."""

import base64
import hashlib
import json
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.connectors.salesforce import Credentials, SalesforceAuthError, SalesforceSession, forget_tokens
from prism.connectors.salesforce import auth as sf_auth
from prism.connectors.salesforce.client import exchange_code
from prism.connectors.salesforce.mock_org import MockOrg
from prism.core import local_systems, salesforce_source, secret_store, source_types

D = "finance_accounting"
REF = "PRISM_CRM_URL"
CALLBACK = "http://localhost:8000/api/salesforce/oauth/callback"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv(REF, "")
    forget_tokens()
    salesforce_source._sign_ins.clear()
    yield
    forget_tokens()


@pytest.fixture
def crm(settings):
    source_types.add_system(settings, D, "crm", "salesforce")
    return settings


def _query(url: str) -> dict[str, str]:
    return dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))


# PKCE and the authorize URL ---------------------------------------------------------------------------------

def test_pkce_challenge_is_the_s256_of_the_verifier():
    verifier, challenge = sf_auth.pkce_pair()
    assert 43 <= len(verifier) <= 128 and set(verifier) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == expected
    assert sf_auth.pkce_pair()[0] != verifier


def test_authorize_url_asks_for_a_code_with_pkce_and_a_refresh_token():
    url = sf_auth.authorize_url("https://example.my.salesforce.com/", "key", CALLBACK, "st", "ch")
    assert url.startswith("https://example.my.salesforce.com/services/oauth2/authorize?")
    q = _query(url)
    assert q == {"response_type": "code", "client_id": "key", "redirect_uri": CALLBACK, "state": "st",
                 "code_challenge": "ch", "code_challenge_method": "S256", "scope": "api refresh_token",
                 "prompt": "login consent"}


# The org's side: the code grant ---------------------------------------------------------------------------

def _code(org: MockOrg, verifier: str, client_id: str = "key", redirect: str = CALLBACK) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return org.authorize(client_id, redirect, challenge, username="ana@example.com")


def test_code_exchange_returns_a_refresh_token_that_then_signs_in():
    org = MockOrg(client_id="key")
    verifier, _ = sf_auth.pkce_pair()
    got = exchange_code("mock://demo-org", "key", _code(org, verifier), CALLBACK, verifier, transport=org)
    assert got["refresh_token"].startswith("5Aep") and got["username"] == "ana@example.com"
    assert got["instance_url"] == "mock://demo-org" and "access_token" not in got
    creds = Credentials(flow="refresh_token", instance_url="mock://demo-org", client_id="key",
                        refresh_token=got["refresh_token"])
    assert SalesforceSession(creds, org).describe_global()


@pytest.mark.parametrize("change, error", [
    ({"verifier": "x" * 50}, "invalid code verifier"),
    ({"redirect": "http://localhost:5173/api/salesforce/oauth/callback"}, "callback URL is not on the external"),
    ({"client_id": "other"}, "consumer key is not known"),
])
def test_code_exchange_refuses_a_wrong_verifier_redirect_or_client(change, error):
    org = MockOrg()
    verifier, _ = sf_auth.pkce_pair()
    code = _code(org, verifier)
    with pytest.raises(SalesforceAuthError, match=error):
        exchange_code("mock://demo-org", change.get("client_id", "key"), code, change.get("redirect", CALLBACK),
                      change.get("verifier", verifier), transport=org)


def test_a_code_works_once():
    org = MockOrg()
    verifier, _ = sf_auth.pkce_pair()
    code = _code(org, verifier)
    exchange_code("mock://demo-org", "key", code, CALLBACK, verifier, transport=org)
    with pytest.raises(SalesforceAuthError, match="invalid authorization code"):
        exchange_code("mock://demo-org", "key", code, CALLBACK, verifier, transport=org)


def test_no_refresh_token_back_names_the_missing_scope():
    class NoRefresh(MockOrg):
        def _code_grant(self, form):
            status, body = super()._code_grant(form)
            data = json.loads(body)
            data.pop("refresh_token", None)
            return status, json.dumps(data).encode()

    org = NoRefresh()
    verifier, _ = sf_auth.pkce_pair()
    with pytest.raises(SalesforceAuthError, match="refresh_token, offline_access"):
        exchange_code("mock://demo-org", "key", _code(org, verifier), CALLBACK, verifier, transport=org)


def test_a_revoked_refresh_token_says_sign_in_again_and_valid_until_revoked():
    org = MockOrg(refresh_token="5Aep-good")
    creds = Credentials(flow="refresh_token", instance_url="mock://demo-org", client_id="key",
                        refresh_token="5Aep-revoked")
    with pytest.raises(SalesforceAuthError, match="sign in again.*valid until revoked"):
        SalesforceSession(creds, org).token()


# PRISM's side: start, callback, status ------------------------------------------------------------------------

def test_start_needs_a_consumer_key_for_a_real_org(crm):
    with pytest.raises(salesforce_source.SalesforceSourceError, match="salesforce.oauth.client_id"):
        salesforce_source.start_sign_in(crm, D, "crm", "https://example.my.salesforce.com", "http://localhost:8000")


def test_start_refuses_a_plain_http_org(crm):
    crm.salesforce = {"oauth": {"client_id": "3MVG9key"}}
    with pytest.raises(salesforce_source.SalesforceSourceError, match="https"):
        salesforce_source.start_sign_in(crm, D, "crm", "http://example.my.salesforce.com", "http://localhost:8000")


def test_start_opens_the_orgs_login_page_with_the_configured_key_and_this_apps_callback(crm):
    crm.salesforce = {"oauth": {"client_id": "3MVG9key"}}
    out = salesforce_source.start_sign_in(crm, D, "crm", "https://example.my.salesforce.com/", "http://localhost:8000")
    assert out["authorize_url"].startswith("https://example.my.salesforce.com/services/oauth2/authorize?")
    q = _query(out["authorize_url"])
    assert q["client_id"] == "3MVG9key" and q["redirect_uri"] == CALLBACK and q["state"] == out["state"]
    assert out["callback_url"] == CALLBACK
    assert salesforce_source.sign_in_status(out["state"])["status"] == "pending"
    setup = salesforce_source.sign_in_setup(crm, D, "crm", "http://localhost:5173")
    assert setup["configured"] and setup["callback_url"] == "http://localhost:5173/api/salesforce/oauth/callback"
    assert "3MVG9key" not in json.dumps(setup)  # the key is shown masked


def test_a_configured_redirect_uri_wins(crm):
    crm.salesforce = {"oauth": {"client_id": "k", "redirect_uri": "http://localhost:8010/api/salesforce/oauth/callback"}}
    out = salesforce_source.start_sign_in(crm, D, "crm", "https://example.my.salesforce.com", "http://localhost:5173")
    assert _query(out["authorize_url"])["redirect_uri"] == "http://localhost:8010/api/salesforce/oauth/callback"


def test_the_consumer_secret_comes_from_the_env_var_config_names(crm, monkeypatch):
    monkeypatch.setenv("PRISM_SF_CONSUMER_SECRET", "s3cret-value")
    crm.salesforce = {"oauth": {"client_id": "k", "client_secret_env": "PRISM_SF_CONSUMER_SECRET"}}
    assert salesforce_source.oauth_config(crm)["client_secret"] == "s3cret-value"


def test_unknown_or_expired_state_fails_without_saving(crm):
    out = salesforce_source.finish_sign_in(crm, "nope", "code")
    assert out["status"] == "failed" and "expired or was already used" in out["message"]
    assert salesforce_source.sign_in_status("nope")["status"] == "unknown"


def test_an_expired_sign_in_is_forgotten(crm, monkeypatch):
    out = salesforce_source.start_sign_in(crm, D, "crm", "mock://demo-org", "http://localhost:8000")
    salesforce_source._sign_ins[out["state"]]["created"] -= salesforce_source.SIGN_IN_TTL_SECONDS + 1
    assert salesforce_source.sign_in_status(out["state"])["status"] == "unknown"


def test_access_denied_in_the_window_is_reported(crm):
    out = salesforce_source.start_sign_in(crm, D, "crm", "mock://demo-org", "http://localhost:8000")
    done = salesforce_source.finish_sign_in(crm, out["state"], error="access_denied",
                                            error_description="end-user denied authorization")
    assert done["status"] == "failed" and "not allowed" in done["message"]
    assert salesforce_source.sign_in_status(out["state"])["status"] == "failed"
    assert not salesforce_source.connection_view(crm, D, "crm")["configured"]


# The whole flow through the API, on the demo org ----------------------------------------------------------

def test_sign_in_through_the_api_saves_an_encrypted_refresh_token_connection(crm, tmp_path, caplog):
    client = TestClient(create_app(crm, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/systems/crm/salesforce"
    setup = client.get(f"{base}/sign-in").json()
    assert setup["callback_url"] == "http://testserver/api/salesforce/oauth/callback"

    start = client.post(f"{base}/sign-in", json={"instance_url": "mock://demo-org"})
    assert start.status_code == 200, start.text
    login = start.json()["authorize_url"]
    assert login.startswith("http://testserver/api/salesforce/oauth/demo-login?")

    page = client.get(login)
    assert page.status_code == 200 and "Allow as demo.user@example.com" in page.text
    allow = page.text.split("href='")[1].split("'")[0].replace("&amp;", "&")
    assert allow.startswith("http://testserver/api/salesforce/oauth/callback?code=")

    done = client.get(allow)
    assert done.status_code == 200 and "Signed in to Salesforce" in done.text
    assert "prism-salesforce-sign-in" in done.text and "5Aep" not in done.text  # no token in the page
    assert done.headers["cache-control"] == "no-store" and done.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in done.headers["content-security-policy"]
    status = client.get(f"/api/salesforce/oauth/status/{start.json()['state']}").json()
    assert status == {"status": "done", "message": status["message"], "username": "demo.user@example.com"}

    view = client.get(f"{base}/connection").json()
    assert view["configured"] and view["source"] == "store" and view["details"]["flow"] == "refresh_token"
    assert view["details"]["username"] == "demo.user@example.com" and view["details"]["set"]["refresh_token"]
    assert "5Aep" not in json.dumps(view)
    saved = json.loads(secret_store.get(crm, REF))
    assert saved["refresh_token"].startswith("5Aep") and saved["client_id"] == "demo-consumer-key"
    assert local_systems.env_file_value(crm, REF) is None
    assert b"5Aep" not in secret_store.db_path(crm).read_bytes()

    forget_tokens()
    tested = client.post(f"{base}/connection/test", json={}).json()
    assert tested["ok"] and tested["message"].startswith("Signed in with the saved refresh token (demo.user@")
    assert client.get(f"{base}/objects").json()["objects"]
    assert saved["refresh_token"] not in caplog.text

    again = client.get(allow)  # the same code and state cannot be replayed
    assert "did not finish" in again.text


def test_the_demo_login_page_links_only_to_a_pending_demo_sign_ins_own_callback(crm, tmp_path):
    client = TestClient(create_app(crm, web_dist=tmp_path / "no-dist"))
    page = "/api/salesforce/oauth/demo-login"
    for query in ({"client_id": "x", "code_challenge": "c", "redirect_uri": "javascript:alert(1)//", "state": "s"},
                  {"client_id": "x", "code_challenge": "c", "redirect_uri": "https://evil.example/", "state": "s"}):
        r = client.get(page, params=query)
        assert r.status_code == 422 and "evil" not in r.text and "javascript" not in r.text
    start = client.post(f"/api/domains/{D}/systems/crm/salesforce/sign-in", json={"instance_url": "mock://demo-org"})
    q = _query(start.json()["authorize_url"])
    assert client.get(page, params={**q, "redirect_uri": "https://evil.example/"}).status_code == 422
    assert client.get(page, params={**q, "state": "other"}).status_code == 422
    assert client.get(page, params=q).status_code == 200


def test_a_real_org_sign_in_has_no_demo_login_page(crm, tmp_path):
    crm.salesforce = {"oauth": {"client_id": "3MVG9key"}}
    client = TestClient(create_app(crm, web_dist=tmp_path / "no-dist"))
    start = client.post(f"/api/domains/{D}/systems/crm/salesforce/sign-in",
                        json={"instance_url": "https://example.my.salesforce.com"})
    q = _query(start.json()["authorize_url"])
    assert client.get("/api/salesforce/oauth/demo-login", params=q).status_code == 422


def test_other_mock_hosts_are_refused(crm):
    with pytest.raises(salesforce_source.SalesforceSourceError, match="only stand-in org"):
        salesforce_source.start_sign_in(crm, D, "crm", "mock://other", "http://localhost:8000")


def test_signing_in_keeps_nothing_from_the_previous_connection(crm):
    salesforce_source.save_connection(crm, D, "crm", {"flow": "client_credentials", "instance_url": "mock://demo-org",
                                                      "client_id": "old-app-key", "client_secret": "old-app-secret"})
    out = salesforce_source.start_sign_in(crm, D, "crm", "mock://demo-org", "http://localhost:8000")
    _sign_in_on_demo(crm, out)
    saved = json.loads(secret_store.get(crm, REF))
    assert saved["flow"] == "refresh_token" and "client_secret" not in saved
    assert saved["client_id"] == "demo-consumer-key"


def _sign_in_on_demo(settings, out):
    url = salesforce_source.demo_authorize(_query(out["authorize_url"]))
    q = _query(url)
    return salesforce_source.finish_sign_in(settings, q["state"], q["code"])


def test_another_apps_key_goes_out_with_its_own_secret_never_the_configured_one(crm, monkeypatch):
    monkeypatch.setenv("PRISM_SF_CONSUMER_SECRET", "configured-app-secret")
    crm.salesforce = {"oauth": {"client_id": "configured-key", "client_secret_env": "PRISM_SF_CONSUMER_SECRET"}}
    base = "http://localhost:8000"
    own = salesforce_source.start_sign_in(crm, D, "crm", "mock://demo-org", base)
    assert salesforce_source._sign_ins[own["state"]]["client_secret"] == "configured-app-secret"
    other = salesforce_source.start_sign_in(crm, D, "crm", "mock://demo-org", base, client_id="other-key")
    assert salesforce_source._sign_ins[other["state"]]["client_secret"] == ""
    typed = salesforce_source.start_sign_in(crm, D, "crm", "mock://demo-org", base, client_id="other-key",
                                            client_secret="other-secret")
    assert salesforce_source._sign_ins[typed["state"]]["client_secret"] == "other-secret"
    done = _sign_in_on_demo(crm, typed)
    assert done["status"] == "done"
    assert json.loads(secret_store.get(crm, REF))["client_secret"] == "other-secret"


def test_an_unexpected_failure_still_ends_the_sign_in(crm, monkeypatch):
    out = salesforce_source.start_sign_in(crm, D, "crm", "mock://demo-org", "http://localhost:8000")
    monkeypatch.setattr(secret_store, "put", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    done = _sign_in_on_demo(crm, out)
    assert done["status"] == "failed" and "unexpectedly" in done["message"]
    assert salesforce_source.sign_in_status(out["state"])["status"] == "failed"
    assert salesforce_source._sign_ins[out["state"]]["verifier"] == ""


def test_a_bad_key_on_save_is_a_422_not_a_crash(crm, tmp_path, monkeypatch):
    monkeypatch.setenv(secret_store.KEY_ENV, "not-a-key")
    client = TestClient(create_app(crm, web_dist=tmp_path / "no-dist"))
    r = client.post(f"/api/domains/{D}/systems/crm/salesforce/connection/demo")
    assert r.status_code == 422 and "not a valid key" in r.json()["detail"]


def test_the_identity_url_must_be_on_the_orgs_host():
    from prism.connectors.salesforce.client import _same_org_host

    assert _same_org_host("https://login.salesforce.com/id/00D/005", "https://example.my.salesforce.com")
    assert _same_org_host("https://example.my.salesforce.com/id/00D/005", "https://example.my.salesforce.com")
    assert not _same_org_host("https://evil.example/id", "https://example.my.salesforce.com")
    assert not _same_org_host("http://example.my.salesforce.com/id", "https://example.my.salesforce.com")


def test_the_callback_is_refused_from_another_machine(crm, tmp_path):
    client = TestClient(create_app(crm, web_dist=tmp_path / "no-dist"), client=("10.1.2.3", 50000))
    assert client.get("/api/salesforce/oauth/callback?state=x&code=y").status_code == 403
    assert client.post(f"/api/domains/{D}/systems/crm/salesforce/sign-in",
                       json={"instance_url": "mock://demo-org"}).status_code == 403
    assert client.get("/api/salesforce/oauth/demo-login?state=x").status_code == 403


# The encrypted store ----------------------------------------------------------------------------------------

def test_store_encrypts_at_rest_and_deletes(settings):
    secret_store.put(settings, "PRISM_X", '{"refresh_token": "5Aep-abc"}')
    assert secret_store.get(settings, "PRISM_X") == '{"refresh_token": "5Aep-abc"}'
    assert b"5Aep-abc" not in secret_store.db_path(settings).read_bytes()
    assert secret_store.names(settings) == ["PRISM_X"]
    secret_store.put(settings, "PRISM_X", None)
    assert secret_store.get(settings, "PRISM_X") is None


def test_key_file_is_outside_the_warehouse_and_owner_only(settings):
    import os
    import stat

    secret_store.put(settings, "PRISM_X", "v")
    key = secret_store.key_file()
    assert key.exists() and settings.warehouse not in key.parents
    if os.name != "nt":
        assert stat.S_IMODE(key.stat().st_mode) == 0o600


def test_a_lost_or_other_key_says_sign_in_again(settings, tmp_path, monkeypatch):
    secret_store.put(settings, "PRISM_X", "v")
    monkeypatch.setenv(secret_store.KEY_FILE_ENV, str(tmp_path / "other" / "missing.key"))
    with pytest.raises(secret_store.SecretStoreError, match="key .* is missing"):
        secret_store.get(settings, "PRISM_X")
    from cryptography.fernet import Fernet

    monkeypatch.setenv(secret_store.KEY_ENV, Fernet.generate_key().decode())
    with pytest.raises(secret_store.SecretStoreError, match="another key"):
        secret_store.get(settings, "PRISM_X")
    assert secret_store.key_location() == f"env {secret_store.KEY_ENV}"


def test_a_bad_env_key_is_explained(settings, monkeypatch):
    monkeypatch.setenv(secret_store.KEY_ENV, "not-a-key")
    with pytest.raises(secret_store.SecretStoreError, match="not a valid key"):
        secret_store.put(settings, "PRISM_X", "v")


def test_a_connection_in_env_is_still_read_and_moves_into_the_store_on_save(crm):
    old = Credentials(flow="client_credentials", instance_url="mock://demo-org", client_id="demo-consumer-key",
                      client_secret="old-secret-value").to_json()
    local_systems.write_env(crm, REF, old)
    view = salesforce_source.connection_view(crm, D, "crm")
    assert view["configured"] and view["source"] == ".env"
    salesforce_source.save_connection(crm, D, "crm", {"flow": "client_credentials", "api_version": "67.0"})
    assert local_systems.env_file_value(crm, REF) is None
    saved = json.loads(secret_store.get(crm, REF))
    assert saved["client_secret"] == "old-secret-value" and saved["api_version"] == "67.0"
    assert salesforce_source.connection_view(crm, D, "crm")["source"] == "store"


def test_a_store_that_cannot_decrypt_shows_on_the_form_instead_of_failing(crm, tmp_path, monkeypatch):
    salesforce_source.use_demo_org(crm, D, "crm")
    monkeypatch.setenv(secret_store.KEY_FILE_ENV, str(tmp_path / "gone.key"))
    view = salesforce_source.connection_view(crm, D, "crm")
    assert not view["configured"] and "sign in to the connection again" in view["error"]


# The callback URL is on localhost (D119) -------------------------------------------------------------------

@pytest.mark.parametrize("base, callback", [
    ("http://127.0.0.1:8010/", "http://localhost:8010/api/salesforce/oauth/callback"),
    ("http://[::1]:8010", "http://localhost:8010/api/salesforce/oauth/callback"),
    ("http://127.0.0.1", "http://localhost/api/salesforce/oauth/callback"),
    ("http://localhost:5173", "http://localhost:5173/api/salesforce/oauth/callback"),
])
def test_a_loopback_address_becomes_localhost_because_salesforce_refuses_other_http_callbacks(crm, base, callback):
    crm.salesforce = {"oauth": {"client_id": "3MVG9key"}}
    setup = salesforce_source.sign_in_setup(crm, D, "crm", base)
    assert setup["callback_url"] == callback and setup["callback_warning"] is None
    out = salesforce_source.start_sign_in(crm, D, "crm", "https://example.my.salesforce.com", base)
    assert _query(out["authorize_url"])["redirect_uri"] == callback


def test_a_configured_https_callback_is_used_as_is(crm):
    crm.salesforce = {"oauth": {"client_id": "k", "redirect_uri": "https://prism.example.com/api/salesforce/oauth/callback"}}
    setup = salesforce_source.sign_in_setup(crm, D, "crm", "http://127.0.0.1:8010")
    assert setup["callback_url"] == "https://prism.example.com/api/salesforce/oauth/callback"
    assert setup["callback_warning"] is None


def test_an_http_callback_on_another_host_is_flagged_on_the_form(crm):
    setup = salesforce_source.sign_in_setup(crm, D, "crm", "http://prism-box:8000")
    assert "only for localhost" in setup["callback_warning"] and "redirect_uri" in setup["callback_warning"]


def test_signing_in_from_127_0_0_1_completes_on_the_localhost_callback(crm, tmp_path):
    client = TestClient(create_app(crm, web_dist=tmp_path / "no-dist"), base_url="http://127.0.0.1:8010")
    start = client.post(f"/api/domains/{D}/systems/crm/salesforce/sign-in", json={"instance_url": "mock://demo-org"})
    q = _query(start.json()["authorize_url"])
    assert q["redirect_uri"] == "http://localhost:8010/api/salesforce/oauth/callback"
    page = client.get(start.json()["authorize_url"])
    allow = page.text.split("href='")[1].split("'")[0].replace("&amp;", "&")
    assert allow.startswith("http://localhost:8010/api/salesforce/oauth/callback?code=")
    done = client.get(allow)
    assert "Signed in to Salesforce" in done.text and "127.0.0.1" in done.text  # tells a tab on 127.0.0.1 too
    assert client.get(f"/api/salesforce/oauth/status/{q['state']}").json()["status"] == "done"
