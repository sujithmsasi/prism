"""Salesforce connections (D110): sign in with OAuth, refresh the token, list and describe objects, and import
chosen objects as drafted specs. Everything runs against the stand-in org in prism/connectors/salesforce/mock_org."""

import json
import logging

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.connectors.salesforce import Credentials, SalesforceAuthError, SalesforceSession, forget_tokens
from prism.connectors.salesforce import auth as sf_auth
from prism.connectors.salesforce.mock_org import MockOrg
from prism.core import catalog, domains as domain_ops, job_bundle, lifecycle, local_systems, salesforce_source, \
    secret_store, source_types, system_methods
from prism.core.spec import SalesforceSource

D = "finance_accounting"
REF = "PRISM_CRM_URL"
SECRET = "very-secret-consumer-value"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv(REF, "")  # write_env sets the process env too; this restores it after each test
    forget_tokens()
    yield
    forget_tokens()


@pytest.fixture
def crm(settings):
    source_types.add_system(settings, D, "crm", "salesforce")
    salesforce_source.use_demo_org(settings, D, "crm")
    return settings


def cc(**over):
    data = {"flow": "client_credentials", "instance_url": "mock://demo-org", "client_id": "key-1234567890",
            "client_secret": SECRET, **over}
    return Credentials.from_dict(data)


# Credentials and flows -------------------------------------------------------------------------------------------

def test_credentials_round_trip_and_never_show_secrets():
    creds = cc(api_version="66.0")
    again = Credentials.from_json(creds.to_json())
    assert again == creds
    public = creds.public()
    assert SECRET not in json.dumps(public) and "key-1234567890" not in json.dumps(public)
    assert public["client_id"] == "…7890" and public["set"]["client_secret"] is True


@pytest.mark.parametrize("flow,needs", [
    ("client_credentials", ["instance url", "client id", "client secret"]),
    ("jwt_bearer", ["instance url", "client id", "username", "private key"]),
    ("refresh_token", ["instance url", "client id", "refresh token"]),
    ("password", ["instance url", "client id", "client secret", "username", "password"]),
])
def test_each_flow_says_what_it_still_needs(flow, needs):
    assert Credentials(flow=flow).missing() == needs


def test_a_real_org_needs_an_https_my_domain_url():
    with pytest.raises(SalesforceAuthError, match="https My Domain URL"):
        cc(instance_url="http://example.my.salesforce.com").check()
    cc(instance_url="https://example.my.salesforce.com").check()


def test_token_requests_per_flow():
    url, form = sf_auth.token_request(cc(instance_url="https://example.my.salesforce.com"))
    assert url == "https://example.my.salesforce.com/services/oauth2/token"
    assert form == {"grant_type": "client_credentials", "client_id": "key-1234567890", "client_secret": SECRET}
    _, form = sf_auth.token_request(Credentials(flow="password", instance_url="mock://x", client_id="c",
                                                client_secret="s", username="u", password="pw", security_token="TOK"))
    assert form["grant_type"] == "password" and form["password"] == "pwTOK"
    _, form = sf_auth.token_request(Credentials(flow="refresh_token", instance_url="mock://x", client_id="c",
                                                refresh_token="r"))
    assert form == {"grant_type": "refresh_token", "client_id": "c", "refresh_token": "r"}


def test_jwt_assertion_is_signed_for_the_right_audience(tmp_path):
    rsa = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.rsa")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    key_file = tmp_path / "server.key"
    key_file.write_text(pem)
    creds = Credentials(flow="jwt_bearer", instance_url="https://example--uat.sandbox.my.salesforce.com",
                        client_id="consumer", username="integration@example.invalid", private_key_file=str(key_file))
    token = sf_auth.jwt_assertion(creds, now=1_000_000)
    header, claims, signature = token.split(".")
    decoded = json.loads(sf_auth.base64.urlsafe_b64decode(claims + "=="))
    assert decoded == {"iss": "consumer", "sub": "integration@example.invalid", "aud": "https://test.salesforce.com",
                       "exp": 1_000_180}
    key.public_key().verify(sf_auth.base64.urlsafe_b64decode(signature + "=="), f"{header}.{claims}".encode(),
                            padding.PKCS1v15(), hashes.SHA256())
    # the same key as PEM text in the secret (newlines escaped, as in a JSON secret) signs too
    inline = Credentials(flow="jwt_bearer", instance_url="mock://demo-org", client_id="consumer", username="u",
                         private_key=pem.replace("\n", "\\n"))
    session = SalesforceSession(inline, MockOrg(client_id="consumer"))
    assert session.describe_global()


def test_jwt_without_cryptography_says_how_to_install_it(monkeypatch):
    import sys

    for name in [m for m in sys.modules if m == "cryptography" or m.startswith("cryptography.")] + ["cryptography"]:
        monkeypatch.setitem(sys.modules, name, None)  # import fails as if the extra were not installed
    creds = Credentials(flow="jwt_bearer", instance_url="mock://demo-org", client_id="c", username="u",
                        private_key="pem")
    with pytest.raises(SalesforceAuthError, match=r"reinstall PRISM \(pip install -e \.\)"):
        sf_auth.jwt_assertion(creds)


def test_cryptography_is_a_core_dependency():
    import tomllib
    from pathlib import Path

    data = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert "cryptography>=42" in data["project"]["dependencies"]  # encrypts stored secrets (D111)
    assert data["project"]["optional-dependencies"]["salesforce-jwt"] == []  # old install commands still work


# Sign-in, refresh and errors ---------------------------------------------------------------------------------------

def test_a_refused_token_is_renewed_once_and_the_call_repeated():
    org = MockOrg(token_uses=2)
    session = SalesforceSession(cc(), org, api_version="68.0")
    for _ in range(5):
        assert session.describe("Account")["name"] == "Account"
    assert session.token_requests == 3  # calls 1-2, 3-4, 5


def test_a_token_with_an_expiry_is_renewed_before_it_runs_out():
    org = MockOrg(expires_in=30)  # inside the one-minute margin: every call gets a fresh token
    session = SalesforceSession(cc(), org, api_version="68.0")
    session.describe_global()
    session.describe_global()
    assert session.token_requests == 2


def test_tokens_are_reused_across_sessions_of_one_connection():
    org = MockOrg()
    SalesforceSession(cc(), org, api_version="68.0").describe_global()
    second = SalesforceSession(cc(), org, api_version="68.0")
    second.describe_global()
    assert second.token_requests == 0


def test_without_a_pin_the_newest_api_version_is_used():
    assert SalesforceSession(cc(), MockOrg()).api_version == "68.0"
    assert SalesforceSession(cc(api_version="66.0"), MockOrg()).api_version == "66.0"


def test_a_wrong_secret_says_what_to_check():
    session = SalesforceSession(cc(client_secret="wrong-secret"), MockOrg(client_secret=SECRET), api_version="68.0")
    with pytest.raises(SalesforceAuthError, match="consumer secret is wrong"):
        session.describe_global()


def test_a_blocked_password_flow_points_to_the_recommended_flows():
    creds = Credentials(flow="password", instance_url="mock://demo-org", client_id="c", client_secret="s",
                        username="u", password="p")
    with pytest.raises(SalesforceAuthError, match="retires on 2027-02-20: use client credentials or JWT bearer"):
        SalesforceSession(creds, MockOrg(password_flow_blocked=True), api_version="68.0").describe_global()


def test_secrets_and_tokens_stay_out_of_the_log(caplog):
    caplog.set_level(logging.DEBUG, logger="prism.salesforce")
    org = MockOrg(token_uses=1)
    session = SalesforceSession(cc(), org, api_version="68.0")
    session.describe("Account")
    session.describe("Contact")
    with pytest.raises(Exception):
        session.describe("Nope__c")
    text = caplog.text
    assert "describe" in text and "401" in text
    assert SECRET not in text and "demo-access" not in text


# Connection on the source system --------------------------------------------------------------------------------

def test_demo_connection_is_stored_encrypted_as_json_never_in_the_spec_or_env(crm):
    view = salesforce_source.connection_view(crm, D, "crm")
    assert view["configured"] and view["is_demo"] and view["connection_ref"] == REF
    assert "demo-consumer-secret" not in json.dumps(view)
    assert view["source"] == "store" and local_systems.env_file_value(crm, REF) is None
    saved = json.loads(secret_store.get(crm, REF))
    assert saved["flow"] == "client_credentials" and saved["client_secret"] == "demo-consumer-secret"
    assert b"demo-consumer" not in secret_store.db_path(crm).read_bytes()  # encrypted at rest
    system = (crm.warehouse / "_prism" / "systems" / f"{D}.yaml").read_text()
    assert "demo-consumer" not in system and REF in system


def test_saving_again_keeps_blank_secrets_and_drops_what_the_new_flow_does_not_use(crm):
    salesforce_source.save_connection(crm, D, "crm", {"flow": "client_credentials", "client_id": "",
                                                      "client_secret": "", "api_version": "67.0"})
    saved = json.loads(secret_store.get(crm, REF))
    assert saved["client_secret"] == "demo-consumer-secret" and saved["api_version"] == "67.0"
    salesforce_source.save_connection(crm, D, "crm", {"flow": "refresh_token", "refresh_token": "5Aep-refresh"})
    saved = json.loads(secret_store.get(crm, REF))
    assert saved["flow"] == "refresh_token" and saved["refresh_token"] == "5Aep-refresh"
    assert saved["client_secret"] == "demo-consumer-secret"  # optional for refresh_token, kept
    salesforce_source.save_connection(crm, D, "crm", {"flow": "password", "username": "u", "password": "p"})
    saved = json.loads(secret_store.get(crm, REF))
    assert "refresh_token" not in saved
    assert "retires" in salesforce_source.connection_view(crm, D, "crm")["warning"]


def test_saving_refuses_a_flow_without_its_fields(crm):
    with pytest.raises(salesforce_source.SalesforceSourceError, match="needs: username, private key"):
        salesforce_source.save_connection(crm, D, "crm", {"flow": "jwt_bearer"})


def test_test_connection_signs_in_and_counts_queryable_objects(crm):
    result = salesforce_source.test_connection(crm, D, "crm")
    assert result["ok"], result
    assert result["objects"] == 7 and result["api_version"] == "68.0"
    assert result["message"].startswith("Signed in with client credentials: 7 queryable objects")


def test_without_a_connection_listing_says_where_to_set_it(settings):
    source_types.add_system(settings, D, "crm", "salesforce")
    assert salesforce_source.test_connection(settings, D, "crm")["ok"] is False
    with pytest.raises(salesforce_source.SalesforceSourceError, match="Connection and objects tab"):
        salesforce_source.list_objects(settings, D, "crm")


def test_a_system_without_salesforce_is_refused(settings):
    with pytest.raises(salesforce_source.SalesforceSourceError, match="no Salesforce method"):
        salesforce_source.connection_view(settings, D, "aps")


# Listing, describing and importing ---------------------------------------------------------------------------------

def test_objects_are_listed_with_kind_counts_and_cdc(crm):
    listed = salesforce_source.list_objects(crm, D, "crm")
    by = {o["name"]: o for o in listed["objects"]}
    assert sorted(by) == ["Account", "AccountHistory", "AccountShare", "Contact", "Invoice__c", "Opportunity",
                          "Payment__c"]  # change events are not queryable and are left out
    assert by["Invoice__c"]["category"] == "custom" and by["AccountHistory"]["category"] == "history"
    assert by["Account"]["cdc"] and by["Invoice__c"]["cdc"] and not by["Payment__c"]["cdc"]
    assert by["Opportunity"]["rows"] == 48_502 and listed["is_demo"]


def test_describe_plans_key_watermark_deletes_and_skips_compound_fields(crm):
    account = salesforce_source.describe_object(crm, D, "crm", "Account")
    assert account["key"] == ["id"] and account["watermark"] == "SystemModstamp"
    assert account["delete_modes"] == ["query_all", "key_compare", "none"] and account["deletes"] == "query_all"
    assert [s["name"] for s in account["skipped"]] == ["BillingAddress"]
    history = salesforce_source.describe_object(crm, D, "crm", "AccountHistory")
    assert history["watermark"] == "CreatedDate" and history["delete_modes"] == ["key_compare", "none"]
    assert history["deletes"] == "none"  # append-only
    share = salesforce_source.describe_object(crm, D, "crm", "AccountShare")
    assert share["watermark"] == "LastModifiedDate" and share["deletes"] == "query_all"


def test_spec_types_follow_the_describe():
    t = salesforce_source.spec_type
    assert t({"type": "currency", "precision": 16, "scale": 2}) == "decimal(16,2)"
    assert t({"type": "percent", "precision": 3, "scale": 0}) == "decimal(3,0)"
    assert t({"type": "double", "precision": 0, "scale": 4}) == "decimal(18,4)"
    assert t({"type": "datetime"}) == "timestamp" and t({"type": "date"}) == "date"
    assert t({"type": "boolean"}) == "boolean" and t({"type": "int"}) == "int" and t({"type": "long"}) == "bigint"
    assert t({"type": "reference"}) == "string" and t({"type": "picklist"}) == "string"
    assert t({"type": "address"}) is None and t({"type": "base64"}) is None
    assert salesforce_source.column_name("Invoice_Amount__c") == "invoice_amount"
    assert salesforce_source.change_event_name("Invoice__c") == "Invoice__ChangeEvent"


def test_import_drafts_bulk_and_pubsub_objects_from_the_describe(crm):
    result = salesforce_source.import_objects(crm, D, "crm", [
        {"name": "Account"}, {"name": "Invoice__c", "api": "pubsub_api"}, {"name": "AccountHistory"},
        {"name": "Payment__c", "api": "pubsub_api"}, {"name": "Nope__c"}])
    by = {r["name"]: r for r in result["results"]}
    assert by["Account"]["status"] == "drafted" and by["Account"]["object"] == "account"
    assert by["Payment__c"]["status"] == "error" and "no change event channel" in by["Payment__c"]["message"]
    assert by["Nope__c"]["status"] == "error"

    drafts = {d["object"]: d for d in catalog.lifecycle.list_drafts(crm, D, open_only=True)}
    account = drafts["account"]
    assert account["valid"], account["errors"]
    spec = account["spec"]
    assert spec["source"] == {"system": "crm", "connector": "salesforce", "api": "bulk_api", "sobject": "Account",
                              "extract": "incremental", "watermark_column": "system_modstamp", "deletes": "query_all"}
    cols = {c["name"]: c for c in spec["columns"]}
    assert spec["key"] == ["id"] and cols["id"]["required"]
    assert cols["annual_revenue"]["type"] == "decimal(18,0)" and cols["billing_city"]["source"] == "BillingCity"
    assert "billing_address" not in cols and "Left out: BillingAddress" in spec["description"]
    assert "25 records at import" in spec["description"] and spec["load_mode"] == "incremental_file"
    assert spec["datalake"] == {"history": "scd2", "effective_date": "column", "effective_date_column": "system_modstamp"}

    invoice = drafts["invoice"]["spec"]
    assert invoice["source"]["channel"] == "/data/Invoice__ChangeEvent" and "deletes" not in invoice["source"]
    assert invoice["freshness_tier"] == "near_real_time" and invoice["group"] == "custom"
    assert {c["name"]: c["type"] for c in invoice["columns"]}["invoice_amount"] == "decimal(16,2)"

    history = drafts["account_history"]["spec"]
    assert history["source"]["watermark_column"] == "created_date" and history["source"]["deletes"] == "none"

    listed = {o["name"]: o for o in salesforce_source.list_objects(crm, D, "crm")["objects"]}
    assert listed["Account"]["draft_object"] == "account" and listed["Contact"]["draft_id"] is None
    again = salesforce_source.import_objects(crm, D, "crm", [{"name": "Account"}])["results"][0]
    assert again["message"] == "an open draft exists"


def test_import_and_publish_then_it_shows_as_in_prism(crm):
    result = salesforce_source.import_objects(crm, D, "crm", [{"name": "Opportunity"}], publish=True)
    assert result["results"][0]["status"] == "published", result
    spec = catalog.load_object(crm, D, "opportunity")
    assert isinstance(spec.source, SalesforceSource) and spec.source.deletes == "query_all"
    assert spec.column("expected_revenue").description.startswith("Expected Amount; formula field")
    listed = {o["name"]: o for o in salesforce_source.list_objects(crm, D, "crm")["objects"]}
    assert listed["Opportunity"]["object"] == "opportunity"
    again = salesforce_source.import_objects(crm, D, "crm", [{"name": "Opportunity"}])["results"][0]
    assert again["status"] == "exists"


def test_deletes_is_only_for_bulk_api():
    assert SalesforceSource(system="crm", sobject="Account", deletes="key_compare").deletes == "key_compare"
    with pytest.raises(ValueError, match="deletes applies to bulk_api"):
        SalesforceSource(system="crm", sobject="Account", api="pubsub_api", channel="/data/AccountChangeEvent",
                         deletes="query_all")


# AWS: the job config names the secret, never the sign-in ------------------------------------------------------------

def test_salesforce_job_config_names_its_secret_and_api_version(crm):
    salesforce_source.import_objects(crm, D, "crm", [{"name": "Account"}], publish=True)
    current = catalog.load_domain(crm, D)
    domain_ops.update(crm, D, {"owner": current.owner, "description": current.description,
                               "repositories": [{"repo": "example-org/finance-accounting-aws",
                                                 "lumen_version": "0.1.0"}]})
    from prism.core import domain_publish

    bundle = domain_publish._bundle(crm, D, "account", None)[2]
    assert bundle.job["salesforce"] == {"connection": {"ref": REF}, "api_version": "68.0"}
    text = json.dumps(bundle.job)
    assert "demo-consumer" not in text and "mock://" not in text
    notes = " ".join(job_bundle.salesforce_notes([bundle.job]))
    assert f"Secrets Manager secret {REF}" in notes and "secretsmanager:GetSecretValue" in notes


def test_other_job_configs_carry_no_salesforce_block(settings):
    current = catalog.load_domain(settings, D)
    domain_ops.update(settings, D, {"owner": current.owner, "description": current.description,
                                    "repositories": [{"repo": "example-org/finance-accounting-aws",
                                                      "lumen_version": "0.1.0"}]})
    from prism.core import domain_publish

    bundle = domain_publish._bundle(settings, D, "paninfo", None)[2]
    assert "salesforce" not in bundle.job and job_bundle.salesforce_notes([bundle.job]) == []


# API ----------------------------------------------------------------------------------------------------------------

def test_api_connection_list_and_import(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    assert client.post(f"/api/domains/{D}/source-systems", json={"name": "crm", "connector": "salesforce"}).status_code == 200
    base = f"/api/domains/{D}/systems/crm/salesforce"
    assert client.get(f"{base}/connection").json()["configured"] is False
    assert client.post(f"{base}/connection/test", json={"details": {"flow": "client_credentials",
                                                                     "instance_url": "mock://demo-org",
                                                                     "client_id": "a", "client_secret": "b"}}
                       ).json()["ok"] is True
    saved = client.put(f"{base}/connection", json={"details": {"flow": "client_credentials",
                                                               "instance_url": "mock://demo-org", "client_id": "a",
                                                               "client_secret": SECRET}})
    assert saved.status_code == 200 and SECRET not in saved.text
    assert client.post(f"{base}/connection/demo").json()["is_demo"] is True
    objects = client.get(f"{base}/objects").json()["objects"]
    assert "Account" in {o["name"] for o in objects}
    assert client.get(f"{base}/objects/Invoice__c").json()["channel"] == "/data/Invoice__ChangeEvent"
    imported = client.post(f"{base}/import", json={"objects": [{"name": "Contact"}]}).json()
    assert imported["results"][0]["object"] == "contact"
    assert client.post(f"{base}/import", json={"objects": []}).status_code == 422
    assert client.get(f"/api/domains/{D}/systems/aps/salesforce/connection").status_code == 422


# The New object wizard drafts one object from its describe (D124) ---------------------------------------------

def test_wizard_import_takes_the_object_name_and_full_every_run(crm):
    out = salesforce_source.import_objects(crm, D, "crm", [
        {"name": "Account", "api": "rest_api", "object": "crm_accounts", "extract": "full"}])
    r = out["results"][0]
    assert r["status"] == "drafted" and r["object"] == "crm_accounts"
    spec = lifecycle.get_draft(crm, r["draft_id"])["spec"]
    assert spec["source"]["extract"] == "full" and spec["source"].get("watermark_column") is None
    assert spec["load_mode"] == "full_file" and spec.get("datalake", {}).get("effective_date") != "column"


def test_wizard_import_defaults_to_a_full_first_pull_then_incremental(crm):
    r = salesforce_source.import_objects(crm, D, "crm", [{"name": "Account", "api": "bulk_api", "object": "acct"}])["results"][0]
    spec = lifecycle.get_draft(crm, r["draft_id"])["spec"]
    assert spec["source"]["extract"] == "incremental" and spec["source"]["watermark_column"] == "system_modstamp"


@pytest.mark.parametrize("name,message", [("Bad Name", "snake_case"), ("adyen_settlement_detail", "already used")])
def test_wizard_import_refuses_a_bad_or_taken_object_name(crm, name, message):
    r = salesforce_source.import_objects(crm, D, "crm", [{"name": "Account", "object": name}])["results"][0]
    assert r["status"] == "error" and message in r["message"]


# Named connections (D124) ----------------------------------------------------------------------------------------

def test_a_system_keeps_named_connections_each_with_its_own_secret(crm):
    system_methods.add_connection(crm, D, "crm", "service_org", "Service Cloud org")
    conns = salesforce_source.connections(crm, D, "crm")
    assert [(c["name"], c["connection_ref"], c["configured"]) for c in conns] == [
        ("default", REF, True), ("service_org", "PRISM_CRM_SERVICE_ORG_URL", False)]
    salesforce_source.use_demo_org(crm, D, "crm", connection="service_org")
    view = salesforce_source.connection_view(crm, D, "crm", connection="service_org")
    assert view["configured"] and view["connection_ref"] == "PRISM_CRM_SERVICE_ORG_URL"
    with pytest.raises(salesforce_source.SalesforceSourceError, match="no Salesforce connection named nope"):
        salesforce_source.connection_view(crm, D, "crm", connection="nope")


def test_objects_import_and_publish_through_their_connection(crm):
    system_methods.add_connection(crm, D, "crm", "service_org")
    salesforce_source.use_demo_org(crm, D, "crm", connection="service_org")
    salesforce_source.import_objects(crm, D, "crm", [{"name": "Account"}], publish=True)  # the default org's
    out = salesforce_source.import_objects(crm, D, "crm", [{"name": "Account", "object": "service_account"}],
                                           publish=True, connection="service_org")
    assert out["results"][0]["status"] == "published"  # Account in another org is not "already in PRISM"
    spec = catalog.load_object(crm, D, "service_account")
    assert spec.source.connection == "service_org"
    listed = salesforce_source.list_objects(crm, D, "crm", connection="service_org")
    assert next(o for o in listed["objects"] if o["name"] == "Account")["object"] == "service_account"
    refs = job_bundle.connection_refs(crm, D, "salesforce")
    assert job_bundle.salesforce_block(crm, spec, refs)["connection"]["ref"] == "PRISM_CRM_SERVICE_ORG_URL"


def test_a_connection_in_use_cannot_be_removed(crm):
    system_methods.add_connection(crm, D, "crm", "service_org")
    salesforce_source.use_demo_org(crm, D, "crm", connection="service_org")
    salesforce_source.import_objects(crm, D, "crm", [{"name": "Account"}], connection="service_org")
    with pytest.raises(system_methods.MethodError, match="read through service_org"):
        system_methods.remove_connection(crm, D, "crm", "service_org")


def test_an_unused_connection_is_removed_with_its_secret(crm):
    system_methods.add_connection(crm, D, "crm", "service_org")
    salesforce_source.use_demo_org(crm, D, "crm", connection="service_org")
    system_methods.remove_connection(crm, D, "crm", "service_org")
    assert [c["name"] for c in salesforce_source.connections(crm, D, "crm")] == ["default"]
    assert secret_store.get(crm, "PRISM_CRM_SERVICE_ORG_URL") is None


@pytest.mark.parametrize("name,message", [("default", "default is the method's own"), ("Bad", "snake")])
def test_connection_names_are_checked(crm, name, message):
    with pytest.raises(system_methods.MethodError, match=message):
        system_methods.add_connection(crm, D, "crm", name)


def test_named_connections_through_the_api(crm, tmp_path):
    client = TestClient(create_app(crm))
    base = f"/api/domains/{D}/systems/crm/salesforce"
    assert client.post(f"{base}/connections", json={"name": "service_org"}).status_code == 200
    assert client.post(f"{base}/connection/demo?connection=service_org").json()["connection_ref"] == "PRISM_CRM_SERVICE_ORG_URL"
    assert [c["name"] for c in client.get(f"{base}/connections").json()] == ["default", "service_org"]
    assert client.post(f"{base}/connections", json={"name": "service_org"}).status_code == 422
    assert client.delete(f"{base}/connections/service_org").status_code == 200


def test_named_connections_on_a_repo_system_are_kept_in_this_workspace(settings):
    system_methods.add_method(settings, D, "adyen", "salesforce")
    system_methods.add_connection(settings, D, "adyen", "eu_org")
    assert [c["name"] for c in salesforce_source.connections(settings, D, "adyen")] == ["default", "eu_org"]
    system_methods.remove_connection(settings, D, "adyen", "eu_org")
    assert [c["name"] for c in salesforce_source.connections(settings, D, "adyen")] == ["default"]
