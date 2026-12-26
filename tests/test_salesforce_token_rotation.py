"""Refresh token rotation (D122): when the app answers a refresh with a new refresh token and revokes the old one,
PRISM signs in with the new one from then on, in every session of the process, and saves it with the connection."""

import threading

import pytest

from prism.connectors.salesforce import Credentials, SalesforceAuthError, SalesforceSession, forget_tokens
from prism.connectors.salesforce.mock_org import MockOrg, demo_org, reset_demo_org
from prism.core import salesforce_source, source_types

D = "finance_accounting"
REF = "PRISM_CRM_URL"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv(REF, "")
    forget_tokens()
    reset_demo_org()
    yield
    forget_tokens()
    reset_demo_org()


def rt(token="5Aep-first", host="https://example.my.salesforce.com"):
    return Credentials.from_dict({"flow": "refresh_token", "instance_url": host, "client_id": "key-1234567890",
                                  "refresh_token": token})


def test_a_rotated_refresh_token_is_used_for_the_next_sign_in_and_handed_back():
    org = MockOrg(refresh_token="5Aep-first", rotate_refresh=True)
    saved = []
    session = SalesforceSession(rt(), org, api_version="68.0", on_rotate=lambda old, new: saved.append((old, new)))
    session.token()
    first_new = session.creds.refresh_token
    assert first_new != "5Aep-first" and saved == [("5Aep-first", first_new)]
    session.token(renew=True)  # the old token is revoked: this works only with the new one
    assert session.token_requests == 2 and len(saved) == 2 and saved[1][0] == first_new
    with pytest.raises(SalesforceAuthError, match="expired access/refresh token"):
        SalesforceSession(rt(), org)._fetch_token()


def test_another_session_holding_the_old_token_follows_the_rotation():
    org = MockOrg(refresh_token="5Aep-first", rotate_refresh=True)
    SalesforceSession(rt(), org, api_version="68.0").token()
    later = SalesforceSession(rt(), org, api_version="68.0")  # built from the connection as it was read before
    later.token(renew=True)
    assert later.creds.refresh_token != "5Aep-first" and later.token_requests == 1


def test_parallel_renewals_never_spend_the_same_refresh_token_twice():
    org = MockOrg(refresh_token="5Aep-first", rotate_refresh=True)
    errors = []

    def run():
        try:
            SalesforceSession(rt(), org, api_version="68.0").describe_global()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert org.issued == 1  # the first sign-in serves the others


def test_a_refused_call_uses_the_token_another_session_already_renewed():
    org = MockOrg(refresh_token="5Aep-first", rotate_refresh=True)
    a = SalesforceSession(rt(), org, api_version="68.0")
    b = SalesforceSession(rt(), org, api_version="68.0")
    old = a.token()
    a.token(renew=True, refused=old)
    b.token(renew=True, refused=old)  # b saw the same token refused: a's replacement serves it
    assert b.token_requests == 0


@pytest.fixture
def crm(settings):
    source_types.add_system(settings, D, "crm", "salesforce")
    system = salesforce_source.salesforce_system(settings, D, "crm")
    salesforce_source.write_secret(settings, REF, rt(host="mock://demo-org").to_json())
    demo_org().rotate_refresh = True
    return settings, system


def test_runs_save_the_rotated_refresh_token_so_a_restart_still_signs_in(crm):
    settings, system = crm
    salesforce_source.list_objects(settings, D, "crm")
    saved = salesforce_source.saved_credentials(settings, system)
    assert saved.refresh_token != "5Aep-first" and saved.client_id == "key-1234567890"
    forget_tokens()  # a restart: nothing in memory
    assert salesforce_source.list_objects(settings, D, "crm")["objects"]


def test_a_newer_sign_in_is_not_overwritten_by_a_late_rotation(crm):
    settings, system = crm
    salesforce_source.write_secret(settings, REF, rt("5Aep-newer-sign-in", host="mock://demo-org").to_json())
    assert not salesforce_source.save_rotated_refresh_token(settings, system, "5Aep-first", "5Aep-rotated")
    assert salesforce_source.saved_credentials(settings, system).refresh_token == "5Aep-newer-sign-in"
