"""A stand-in Salesforce org for the demo and the tests (D110): no network, no real org.

It answers the same endpoints the client calls, with the same shapes Salesforce returns: the OAuth token endpoint
for every flow PRISM supports (including the authorization code exchange with PKCE behind Sign in with
Salesforce, whose login page `authorize` stands in for), the identity URL, the API version list, describeGlobal, describe, /limits/recordCount and
`SELECT COUNT()`. Its objects cover the cases onboarding must handle: standard and custom objects with
`IsDeleted` and `SystemModstamp`, a field history object with neither, a share object, change event entities,
compound address fields and a base64 field that the Bulk API cannot query.

A connection whose instance URL is `mock://demo-org` uses it (Use the demo org on the Connection form). Tests
build their own `MockOrg` to check credentials, block the password flow or expire tokens after a few calls.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.parse
from typing import Any

API_VERSIONS = ("66.0", "67.0", "68.0")
HOST = "mock://demo-org"


def _f(name: str, type_: str, label: str | None = None, *, nillable: bool = True, precision: int = 0,
       scale: int = 0, length: int = 0, custom: bool | None = None, compound: str | None = None,
       calculated: bool = False) -> dict[str, Any]:
    return {"name": name, "label": label or name.removesuffix("__c").replace("_", " "), "type": type_,
            "nillable": nillable, "precision": precision, "scale": scale, "length": length,
            "custom": name.endswith("__c") if custom is None else custom, "compoundFieldName": compound,
            "calculated": calculated}


def _audit() -> list[dict[str, Any]]:
    return [_f("CreatedDate", "datetime", "Created Date", nillable=False),
            _f("CreatedById", "reference", "Created By ID", nillable=False),
            _f("LastModifiedDate", "datetime", "Last Modified Date", nillable=False),
            _f("SystemModstamp", "datetime", "System Modstamp", nillable=False)]


def _id() -> list[dict[str, Any]]:
    return [_f("Id", "id", "Record ID", nillable=False, length=18),
            _f("IsDeleted", "boolean", "Deleted", nillable=False)]


OBJECTS: dict[str, dict[str, Any]] = {
    "Account": {"label": "Account", "count": 12_840, "fields": [
        *_id(), _f("MasterRecordId", "reference", "Master Record ID"),
        _f("Name", "string", "Account Name", nillable=False, length=255),
        _f("Type", "picklist", "Account Type"), _f("Industry", "picklist"),
        _f("BillingStreet", "textarea", "Billing Street", compound="BillingAddress"),
        _f("BillingCity", "string", "Billing City", compound="BillingAddress"),
        _f("BillingPostalCode", "string", "Billing Zip/Postal Code", compound="BillingAddress"),
        _f("BillingCountry", "string", "Billing Country", compound="BillingAddress"),
        _f("BillingAddress", "address", "Billing Address"),
        _f("AnnualRevenue", "currency", "Annual Revenue", precision=18, scale=0),
        _f("NumberOfEmployees", "int", "Employees", precision=8),
        _f("OwnerId", "reference", "Owner ID", nillable=False), *_audit()]},
    "Contact": {"label": "Contact", "count": 30_211, "fields": [
        *_id(), _f("MasterRecordId", "reference", "Master Record ID"), _f("AccountId", "reference", "Account ID"),
        _f("FirstName", "string", "First Name"), _f("LastName", "string", "Last Name", nillable=False),
        _f("Email", "email"), _f("MailingCity", "string", "Mailing City", compound="MailingAddress"),
        _f("MailingAddress", "address", "Mailing Address"), *_audit()]},
    "Opportunity": {"label": "Opportunity", "count": 48_502, "fields": [
        *_id(), _f("AccountId", "reference", "Account ID"),
        _f("Name", "string", "Name", nillable=False, length=120),
        _f("StageName", "picklist", "Stage", nillable=False),
        _f("Amount", "currency", "Amount", precision=18, scale=2),
        _f("Probability", "percent", "Probability (%)", precision=3, scale=0),
        _f("CloseDate", "date", "Close Date", nillable=False), _f("IsClosed", "boolean", "Closed", nillable=False),
        _f("ExpectedRevenue", "currency", "Expected Amount", precision=18, scale=2, calculated=True),
        *_audit()]},
    "Invoice__c": {"label": "Invoice", "count": 210_377, "custom": True, "fields": [
        *_id(), _f("Name", "string", "Invoice Number", nillable=False, custom=False),
        _f("Account__c", "reference", "Account"),
        _f("Invoice_Amount__c", "currency", "Invoice Amount", precision=16, scale=2),
        _f("Currency_Code__c", "picklist", "Currency Code"), _f("Invoice_Date__c", "date", "Invoice Date"),
        _f("Due_Date__c", "date", "Due Date"), _f("Paid__c", "boolean", "Paid", nillable=False), *_audit()]},
    "Payment__c": {"label": "Payment", "count": 185_904, "custom": True, "fields": [
        *_id(), _f("Name", "string", "Payment Number", nillable=False, custom=False),
        _f("Invoice__c", "reference", "Invoice", nillable=False),
        _f("Amount__c", "currency", "Amount", precision=16, scale=2, nillable=False),
        _f("Paid_On__c", "datetime", "Paid On"), _f("Method__c", "picklist", "Payment Method"),
        _f("Receipt__c", "base64", "Receipt Scan"), *_audit()]},
    "AccountHistory": {"label": "Account History", "count": 96_118, "replicateable": False, "fields": [
        _f("Id", "id", "Account History ID", nillable=False), _f("AccountId", "reference", "Account ID",
                                                                  nillable=False),
        _f("Field", "picklist", "Changed Field", nillable=False), _f("OldValue", "anyType", "Old Value"),
        _f("NewValue", "anyType", "New Value"), _f("CreatedById", "reference", "Created By ID", nillable=False),
        _f("CreatedDate", "datetime", "Created Date", nillable=False)]},
    "AccountShare": {"label": "Account Share", "count": 25_002, "fields": [
        _f("Id", "id", "Account Share ID", nillable=False), _f("AccountId", "reference", "Account ID"),
        _f("UserOrGroupId", "reference", "User or Group ID"), _f("AccountAccessLevel", "picklist"),
        _f("IsDeleted", "boolean", "Deleted", nillable=False),
        _f("LastModifiedDate", "datetime", "Last Modified Date", nillable=False)]},
}
# Change event entities exist for objects that can be selected for Change Data Capture; they are not queryable.
CHANGE_EVENTS = ("AccountChangeEvent", "ContactChangeEvent", "OpportunityChangeEvent", "Invoice__ChangeEvent")


def _global_entry(name: str, meta: dict[str, Any] | None) -> dict[str, Any]:
    if meta is None:  # a change event
        return {"name": name, "label": name, "custom": name.endswith("__ChangeEvent"), "queryable": False,
                "replicateable": False, "retrieveable": False, "deprecatedAndHidden": False}
    return {"name": name, "label": meta["label"], "custom": meta.get("custom", False), "queryable": True,
            "replicateable": meta.get("replicateable", True), "retrieveable": True, "deprecatedAndHidden": False}


def _claims(assertion: str) -> dict[str, Any]:
    try:
        payload = assertion.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}


class MockOrg:
    """A Transport (see client.Transport) that is a Salesforce org.

    client_id / client_secret: the values the org accepts; None accepts any non-empty value (the demo org).
    token_uses: how many API calls a token serves before the org answers 401 INVALID_SESSION_ID (0: no limit).
    expires_in: put expires_in in token responses (seconds), as some org policies do.
    """

    def __init__(self, *, client_id: str | None = None, client_secret: str | None = None,
                 username: str | None = None, password: str | None = None, refresh_token: str | None = None,
                 password_flow_blocked: bool = False, token_uses: int = 0, expires_in: int | None = None,
                 instance: str = HOST):
        self.client_id, self.client_secret = client_id, client_secret
        self.username, self.password, self.refresh_token = username, password, refresh_token
        self.password_flow_blocked = password_flow_blocked
        self.token_uses = token_uses
        self.expires_in = expires_in
        self.instance = instance
        self._tokens: dict[str, int] = {}  # access token -> calls left (-1: no limit)
        self._codes: dict[str, dict[str, str]] = {}  # authorization code -> client, redirect, challenge, user
        self._issued_refresh: set[str] = set()
        self._users: dict[str, str] = {}  # access token -> username, for the identity URL
        self.calls: list[tuple[str, str]] = []  # (method, path) of every call, for tests
        self.issued = 0

    # Login page (web server flow, D111) ----------------------------------------------------------------------

    def authorize(self, client_id: str, redirect_uri: str, code_challenge: str,
                  username: str = "demo.user@example.com") -> str:
        """What the org's login and consent page does when the person allows access: issue a one-time code."""
        if not client_id or (self.client_id is not None and client_id != self.client_id):
            raise ValueError("client identifier invalid")
        if not redirect_uri or not code_challenge:
            raise ValueError("redirect_uri and code_challenge are required")
        code = "aPrxmock" + secrets.token_urlsafe(16)
        self._codes[code] = {"client_id": client_id, "redirect_uri": redirect_uri, "challenge": code_challenge,
                             "username": username}
        return code

    # Transport -------------------------------------------------------------------------------------------------

    def request(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                timeout: float) -> tuple[int, bytes]:
        parsed = urllib.parse.urlparse(url)
        path, query = parsed.path, dict(urllib.parse.parse_qsl(parsed.query))
        self.calls.append((method, path))
        if path == "/services/oauth2/token" and method == "POST":
            return self._token(dict(urllib.parse.parse_qsl((body or b"").decode("ascii"))))
        if path == "/services/data/" or path == "/services/data":
            return 200, json.dumps([{"version": v, "label": f"v{v}", "url": f"/services/data/v{v}"}
                                    for v in API_VERSIONS]).encode()
        token = (headers.get("Authorization") or "").removeprefix("Bearer ").strip()
        left = self._tokens.get(token)
        if left is None or left == 0:
            return 401, json.dumps([{"errorCode": "INVALID_SESSION_ID",
                                     "message": "Session expired or invalid"}]).encode()
        if left > 0:
            self._tokens[token] = left - 1
        if path.startswith("/id/"):  # the identity URL from the token response
            return 200, json.dumps({"username": self._users.get(token, "integration.user@example.com"),
                                    "organization_id": "00Dmock", "user_id": "005mock"}).encode()
        return self._api(path, query)

    # Endpoints ---------------------------------------------------------------------------------------------------

    def _deny(self, error: str, description: str) -> tuple[int, bytes]:
        return 400, json.dumps({"error": error, "error_description": description}).encode()

    def _ok_client(self, form: dict[str, str], secret: bool = True) -> tuple[int, bytes] | None:
        cid = form.get("client_id", "")
        if not cid or (self.client_id is not None and cid != self.client_id):
            return self._deny("invalid_client_id", "client identifier invalid")
        if secret:
            sec = form.get("client_secret", "")
            if not sec or (self.client_secret is not None and sec != self.client_secret):
                return self._deny("invalid_client", "invalid client credentials")
        return None

    def _token(self, form: dict[str, str]) -> tuple[int, bytes]:
        grant = form.get("grant_type", "")
        if grant == "client_credentials":
            denied = self._ok_client(form)
        elif grant == "urn:ietf:params:oauth:grant-type:jwt-bearer":
            claims = _claims(form.get("assertion", ""))
            denied = None
            if not claims or (self.client_id is not None and claims.get("iss") != self.client_id):
                denied = self._deny("invalid_client_id", "client identifier invalid")
            elif not claims.get("sub") or (self.username is not None and claims["sub"] != self.username):
                denied = self._deny("invalid_grant", "user hasn't approved this consumer")
            elif claims.get("aud") not in ("https://login.salesforce.com", "https://test.salesforce.com"):
                denied = self._deny("invalid_grant", "audience is invalid")
            elif int(claims.get("exp", 0)) < time.time():
                denied = self._deny("invalid_grant", "expired authorization code")
        elif grant == "authorization_code":
            return self._code_grant(form)
        elif grant == "refresh_token":
            denied = self._ok_client(form, secret=False)
            rt = form.get("refresh_token", "")
            if not denied and (not rt or (self.refresh_token is not None and rt != self.refresh_token
                                          and rt not in self._issued_refresh)):
                denied = self._deny("invalid_grant", "expired access/refresh token")
        elif grant == "password":
            if self.password_flow_blocked:
                return self._deny("invalid_grant", "authentication failure")
            denied = self._ok_client(form)
            if not denied and (not form.get("username") or not form.get("password")
                               or (self.username is not None and form["username"] != self.username)
                               or (self.password is not None and form["password"] != self.password)):
                denied = self._deny("invalid_grant", "authentication failure")
        else:
            return self._deny("unsupported_grant_type", "grant type not supported")
        if denied:
            return denied
        return 200, json.dumps(self._issue()).encode()

    def _code_grant(self, form: dict[str, str]) -> tuple[int, bytes]:
        pending = self._codes.pop(form.get("code", ""), None)  # a code works once
        if pending is None:
            return self._deny("invalid_grant", "invalid authorization code")
        if form.get("client_id") != pending["client_id"]:
            return self._deny("invalid_client_id", "client identifier invalid")
        if form.get("redirect_uri") != pending["redirect_uri"]:
            return self._deny("redirect_uri_mismatch", "redirect_uri must match configuration")
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
        if not verifier or challenge.decode("ascii") != pending["challenge"]:
            return self._deny("invalid_grant", "invalid code verifier")
        body = self._issue(username=pending["username"])
        body["refresh_token"] = f"5Aepmock.demo-refresh-{self.issued:04d}"
        self._issued_refresh.add(body["refresh_token"])
        body["scope"] = "api refresh_token"
        return 200, json.dumps(body).encode()

    def _issue(self, username: str = "") -> dict[str, Any]:
        self.issued += 1
        token = f"00Dmock!demo-access-{self.issued:04d}"
        self._tokens[token] = self.token_uses or -1
        if username:
            self._users[token] = username
        body: dict[str, Any] = {"access_token": token, "instance_url": self.instance,
                                "id": f"{self.instance}/id/00Dmock/005mock", "token_type": "Bearer",
                                "issued_at": str(int(time.time() * 1000)), "scope": "api"}
        if self.expires_in is not None:
            body["expires_in"] = self.expires_in
        return body

    def _api(self, path: str, query: dict[str, str]) -> tuple[int, bytes]:
        parts = path.strip("/").split("/")  # services data vXX ...
        if len(parts) < 4 or parts[:2] != ["services", "data"] or parts[2].removeprefix("v") not in API_VERSIONS:
            return 404, json.dumps([{"errorCode": "NOT_FOUND", "message": "The requested resource does not exist"}]
                                   ).encode()
        rest = parts[3:]
        if rest == ["sobjects"]:
            entries = [_global_entry(n, m) for n, m in OBJECTS.items()] + [_global_entry(n, None)
                                                                           for n in CHANGE_EVENTS]
            return 200, json.dumps({"encoding": "UTF-8", "maxBatchSize": 200, "sobjects": entries}).encode()
        if len(rest) == 3 and rest[0] == "sobjects" and rest[2] == "describe":
            meta = OBJECTS.get(rest[1])
            if meta is None:
                return 404, json.dumps([{"errorCode": "NOT_FOUND",
                                         "message": f"The requested resource does not exist: {rest[1]}"}]).encode()
            return 200, json.dumps({**_global_entry(rest[1], meta), "fields": meta["fields"]}).encode()
        if rest == ["limits", "recordCount"]:
            names = [n for n in query.get("sObjects", "").split(",") if n in OBJECTS]
            return 200, json.dumps({"sObjects": [{"name": n, "count": OBJECTS[n]["count"]} for n in names]}).encode()
        if rest == ["query"]:
            q = query.get("q", "")
            name = q.rsplit(" ", 1)[-1]
            if not q.upper().startswith("SELECT COUNT() FROM ") or name not in OBJECTS:
                return 400, json.dumps([{"errorCode": "MALFORMED_QUERY", "message": "unsupported query"}]).encode()
            return 200, json.dumps({"totalSize": OBJECTS[name]["count"], "done": True, "records": []}).encode()
        return 404, json.dumps([{"errorCode": "NOT_FOUND", "message": "The requested resource does not exist"}]
                               ).encode()


_demo: MockOrg | None = None


def demo_org() -> MockOrg:
    """The process-wide demo org: accepts any non-empty credentials for every flow."""
    global _demo
    if _demo is None:
        _demo = MockOrg()
    return _demo
