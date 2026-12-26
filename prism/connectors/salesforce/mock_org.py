"""A stand-in Salesforce org for the demo and the tests (D110): no network, no real org.

It answers the same endpoints the client calls, with the same shapes Salesforce returns: the OAuth token endpoint
for every flow PRISM supports (including the authorization code exchange with PKCE behind Sign in with
Salesforce, whose login page `authorize` stands in for), the identity URL, the API version list, describeGlobal, describe, /limits/recordCount and
`SELECT COUNT()`, and since D120 records: REST query and queryAll with nextRecordsUrl paging and Bulk API 2.0
query jobs (create, poll, CSV results paged by Sforce-Locator, abort, delete), over a small SOQL subset
(`SELECT f, ... FROM Object [WHERE f > dt AND f <= dt]`, `Id IN (...)`). Records can be changed, added, deleted
(IsDeleted, seen only by queryAll) and purged, so incremental pulls and deletes have something to find. Its objects
cover the cases onboarding must handle: standard and custom objects with
`IsDeleted` and `SystemModstamp`, a field history object with neither, a share object, change event entities,
compound address fields and a base64 field that the Bulk API cannot query.

A connection whose instance URL is `mock://demo-org` uses it (Use the demo org on the Connection form). Tests
build their own `MockOrg` to check credentials, block the password flow or expire tokens after a few calls.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import secrets
import threading
import time
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

API_VERSIONS = ("66.0", "67.0", "68.0")
HOST = "mock://demo-org"
RECORDS_PER_OBJECT = 25  # records the org holds per object (the describe counts stay larger, as at import)
KEY_PREFIX = {"Account": "001", "Contact": "003", "Opportunity": "006", "Invoice__c": "a01", "Payment__c": "a02",
              "AccountHistory": "017", "AccountShare": "00r"}
PICKLISTS = {"Type": ["Customer", "Partner", "Prospect"], "Industry": ["Banking", "Retail", "Energy"],
             "StageName": ["Prospecting", "Negotiation", "Closed Won"], "Currency_Code__c": ["EUR", "USD", "GBP"],
             "Method__c": ["Card", "Bank transfer"], "AccountAccessLevel": ["Read", "Edit"],
             "Field": ["Name", "Industry"]}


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
    page_size: records per REST query page (Salesforce uses 2,000; small here so paging is exercised).
    bulk_polls: how many status checks a Bulk query job answers InProgress before JobComplete.
    rotate_refresh: refresh token rotation on the app: each refresh answers with a new refresh token and revokes
    the one used (D122).
    """

    def __init__(self, *, client_id: str | None = None, client_secret: str | None = None,
                 username: str | None = None, password: str | None = None, refresh_token: str | None = None,
                 password_flow_blocked: bool = False, token_uses: int = 0, expires_in: int | None = None,
                 instance: str = HOST, page_size: int = 10, bulk_polls: int = 1, rotate_refresh: bool = False):
        self.client_id, self.client_secret = client_id, client_secret
        self.username, self.password, self.refresh_token = username, password, refresh_token
        self.password_flow_blocked = password_flow_blocked
        self.token_uses = token_uses
        self.expires_in = expires_in
        self.instance = instance
        self._tokens: dict[str, int] = {}  # access token -> calls left (-1: no limit)
        self._codes: dict[str, dict[str, str]] = {}  # authorization code -> client, redirect, challenge, user
        self._issued_refresh: set[str] = set()
        self.rotate_refresh = rotate_refresh
        self._revoked_refresh: set[str] = set()
        self._users: dict[str, str] = {}  # access token -> username, for the identity URL
        self.calls: list[tuple[str, str]] = []  # (method, path) of every call, for tests
        self.issued = 0
        self.page_size = page_size
        self.bulk_polls = bulk_polls
        self.fail_bulk = ""  # set to an error message: the next Bulk query job fails with it
        self._lock = threading.RLock()
        self._started = datetime.now(timezone.utc).replace(microsecond=0)
        self._records: dict[str, dict[str, dict[str, Any]]] = {}  # object -> Id -> field values (typed)
        self._next: dict[str, int] = {}
        self._cursors: dict[str, list[dict[str, Any]]] = {}
        self._jobs: dict[str, dict[str, Any]] = {}
        self._events: list[dict[str, Any]] = []  # change events (D121), oldest first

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
        status, _, raw = self.request_with_headers(method, url, headers, body, timeout)
        return status, raw

    def request_with_headers(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                             timeout: float) -> tuple[int, dict[str, str], bytes]:
        out = self._request(method, url, headers, body)  # (status, body) or (status, body, headers)
        return out[0], (out[2] if len(out) == 3 else {}), out[1]

    def _request(self, method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple:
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
        with self._lock:
            return self._api(path, query, method, body)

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
            if not denied and (not rt or rt in self._revoked_refresh
                               or (self.refresh_token is not None and rt != self.refresh_token
                                   and rt not in self._issued_refresh)):
                denied = self._deny("invalid_grant", "expired access/refresh token")
            if not denied and self.rotate_refresh:
                body = self._issue()
                body["refresh_token"] = f"5Aepmock.demo-refresh-{self.issued:04d}"
                self._issued_refresh.add(body["refresh_token"])
                self._revoked_refresh.add(rt)
                self._issued_refresh.discard(rt)
                return 200, json.dumps(body).encode()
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

    def _api(self, path: str, query: dict[str, str], method: str = "GET", body: bytes | None = None) -> tuple:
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
        if rest in (["query"], ["queryAll"]):
            q = query.get("q", "")
            name = q.rsplit(" ", 1)[-1]
            if q.upper().startswith("SELECT COUNT() FROM ") and name in OBJECTS:
                # the live records, while /limits/recordCount answers the larger cached figure, as real orgs can
                live = sum(1 for r in self.records(name).values() if not r.get("IsDeleted"))
                return 200, json.dumps({"totalSize": live, "done": True, "records": []}).encode()
            try:
                sobject, fields, rows = self._select(q, include_deleted=rest == ["queryAll"])
            except ValueError as exc:
                return _malformed(str(exc))
            return self._page(parts[2], [{"attributes": {"type": sobject}, **{f: _rest(r.get(f)) for f in fields}}
                                         for r in rows], cursor="")
        if len(rest) == 2 and rest[0] in ("query", "queryAll") and rest[1] in self._cursors:
            return self._page(parts[2], self._cursors.pop(rest[1]), cursor=rest[1])
        if rest[:2] == ["jobs", "query"]:
            return self._bulk(rest[2:], method, query, body)
        return 404, json.dumps([{"errorCode": "NOT_FOUND", "message": "The requested resource does not exist"}]
                               ).encode()


    # Records (D120) -------------------------------------------------------------------------------------------

    def records(self, sobject: str) -> dict[str, dict[str, Any]]:
        """The object's records by Id, made on first use: RECORDS_PER_OBJECT of them, changed over the three days
        before the org started."""
        with self._lock:
            if sobject not in self._records:
                self._records[sobject] = {}
                self._next[sobject] = 0
                for i in range(1, RECORDS_PER_OBJECT + 1):
                    self._new(sobject, self._started - timedelta(days=3) + timedelta(minutes=97 * i))
            return self._records[sobject]

    def _new(self, sobject: str, at: datetime, **values: Any) -> str:
        self._next[sobject] += 1
        i = self._next[sobject]
        rid = f"{KEY_PREFIX.get(sobject, 'a0Z')}Mk{i:013d}"
        row = {f["name"]: _fake(sobject, f, i, at) for f in OBJECTS[sobject]["fields"]}
        row.update({"Id": rid, **values})
        self._records[sobject][rid] = row
        return rid

    def _stamp(self, row: dict[str, Any], at: datetime | None = None) -> None:
        at = at or datetime.now(timezone.utc)
        for f in ("LastModifiedDate", "SystemModstamp"):
            if f in row:
                row[f] = at

    def update(self, sobject: str, rid: str, **values: Any) -> None:
        with self._lock:
            row = self.records(sobject)[rid]
            row.update(values)
            self._stamp(row)
            self._emit(sobject, "DELETE" if values.get("IsDeleted") else "UPDATE", rid, row)

    def touch(self, sobject: str, rid: str) -> None:
        """Save a record without changing a value: SystemModstamp moves, nothing else."""
        self.update(sobject, rid)

    def add(self, sobject: str, **values: Any) -> str:
        with self._lock:
            self.records(sobject)
            now = datetime.now(timezone.utc)
            rid = self._new(sobject, now, **values)
            self._stamp(self._records[sobject][rid], now)
            self._emit(sobject, "CREATE", rid, self._records[sobject][rid])
            return rid

    def delete(self, sobject: str, rid: str) -> None:
        """Move a record to the Recycle Bin: only queryAll still returns it, with IsDeleted true."""
        self.update(sobject, rid, IsDeleted=True)

    def purge(self, sobject: str, rid: str) -> None:
        """Delete a record for good (emptied from the Recycle Bin): no query returns it any more."""
        with self._lock:
            self.records(sobject).pop(rid, None)

    def demo_changes(self, sobject: str) -> dict[str, Any]:
        """What Change records in the demo org does: three records changed, two added, one deleted (when the object
        has IsDeleted) and one saved without a change."""
        if sobject not in OBJECTS:
            raise ValueError(f"the demo org has no object {sobject}")
        with self._lock:
            live = [rid for rid, r in self.records(sobject).items() if not r.get("IsDeleted")]
            fields = {f["name"]: f for f in OBJECTS[sobject]["fields"]}
            target = next((n for n, f in fields.items() if f["type"] in ("string", "picklist", "currency", "int",
                                                                           "email") and n not in ("Id",)
                           and not n.endswith("Id")), None)
            changed = live[1:4]
            for n, rid in enumerate(changed, start=1):
                row = self._records[sobject][rid]
                if target:
                    self.update(sobject, rid, **{target: _changed(fields[target], row.get(target), n)})
            added = [self.add(sobject) for _ in range(2)]
            deleted = []
            if "IsDeleted" in fields and len(live) > 5:
                self.delete(sobject, live[5])
                deleted.append(live[5])
            touched = live[6:7]
            for rid in touched:
                self.touch(sobject, rid)
            return {"object": sobject, "changed": changed, "added": added, "deleted": deleted, "touched": touched,
                    "field": target}

    # Change Data Capture (D121) ---------------------------------------------------------------------------------

    def _emit(self, sobject: str, change_type: str, rid: str, row: dict[str, Any]) -> None:
        """Record a change event, as Salesforce does for objects selected for Change Data Capture."""
        if change_event_entity(sobject) not in CHANGE_EVENTS:
            return
        self._events.append({"replay": len(self._events) + 1, "entity": sobject, "type": change_type, "ids": [rid],
                             "commit_ms": int(datetime.now(timezone.utc).timestamp() * 1000),
                             "fields": {k: _rest(v) for k, v in row.items() if k != "Id"}})

    def tip(self) -> bytes:
        """The replay id of the newest change event (the point a LATEST subscription starts from)."""
        return _replay(len(self._events))

    def subscriber(self) -> "MockSubscriber":
        return MockSubscriber(self)

    # SOQL --------------------------------------------------------------------------------------------------------

    def _select(self, soql: str, *, include_deleted: bool, bulk: bool = False
                ) -> tuple[str, list[str], list[dict[str, Any]]]:
        m = SELECT.match(soql.strip())
        if not m:
            raise ValueError("unsupported query")
        fields = [f.strip() for f in m.group(1).split(",")]
        sobject = m.group(2)
        if sobject not in OBJECTS:
            raise ValueError(f"sObject type '{sobject}' is not supported")
        known = {f["name"]: f for f in OBJECTS[sobject]["fields"]}
        for f in fields:
            if f not in known:
                raise ValueError(f"No such column '{f}' on entity '{sobject}'")
            if bulk and known[f]["type"] in ("address", "location", "base64"):
                raise ValueError(f"FeatureNotEnabled: field {f} of type {known[f]['type']} is not supported by "
                                 "Bulk API 2.0 query")
        tests = [_condition(c) for c in re.split(r"\s+AND\s+", m.group(3), flags=re.I)] if m.group(3) else []
        rows = [r for r in self.records(sobject).values()
                if (include_deleted or not r.get("IsDeleted")) and all(t(r) for t in tests)]
        if m.group(4):
            rows.sort(key=lambda r: (r.get(m.group(4)) is None, r.get(m.group(4))))
        return sobject, fields, rows

    def _page(self, version: str, rows: list[dict[str, Any]], cursor: str) -> tuple[int, bytes]:
        page, rest = rows[:self.page_size], rows[self.page_size:]
        body: dict[str, Any] = {"totalSize": len(rows), "done": not rest, "records": page}
        if rest:
            cid = f"01gMock{secrets.token_hex(4)}-{self.page_size}"
            self._cursors[cid] = rest
            body["nextRecordsUrl"] = f"/services/data/{version}/query/{cid}"
        return 200, json.dumps(body).encode()

    # Bulk API 2.0 ------------------------------------------------------------------------------------------------

    def _bulk(self, rest: list[str], method: str, query: dict[str, str], body: bytes | None) -> tuple:
        if not rest and method == "POST":
            try:
                req = json.loads(body or b"{}")
            except ValueError:
                return _malformed("the job request is not JSON")
            if req.get("operation") not in ("query", "queryAll") or req.get("contentType", "CSV") != "CSV":
                return 400, json.dumps([{"errorCode": "INVALIDJOB", "message": "operation must be query or queryAll"}]
                                       ).encode()
            if req.get("query", "").upper().startswith("SELECT COUNT()"):
                return _malformed("Aggregate queries are not supported by Bulk API 2.0")
            try:
                sobject, fields, rows = self._select(req.get("query", ""), include_deleted=req["operation"] ==
                                                     "queryAll", bulk=True)
            except ValueError as exc:
                return _malformed(str(exc))
            jid = f"750Mock{secrets.token_hex(5)}"
            self._jobs[jid] = {"id": jid, "operation": req["operation"], "object": sobject, "state": "UploadComplete",
                               "fields": fields, "rows": rows, "polls": self.bulk_polls, "error": self.fail_bulk}
            self.fail_bulk = ""
            return 200, json.dumps(_job_view(self._jobs[jid])).encode()
        job = self._jobs.get(rest[0]) if rest else None
        if job is None:
            return 404, json.dumps([{"errorCode": "NOT_FOUND", "message": "job not found"}]).encode()
        if len(rest) == 1 and method == "GET":
            if job["state"] in ("UploadComplete", "InProgress"):
                if job["polls"] > 0:
                    job["polls"] -= 1
                    job["state"] = "InProgress"
                else:
                    job["state"] = "Failed" if job["error"] else "JobComplete"
            return 200, json.dumps(_job_view(job)).encode()
        if len(rest) == 1 and method == "PATCH":
            job["state"] = "Aborted"
            return 200, json.dumps(_job_view(job)).encode()
        if len(rest) == 1 and method == "DELETE":
            self._jobs.pop(rest[0], None)
            return 204, b""
        if rest[1:] == ["results"] and method == "GET":
            if job["state"] != "JobComplete":
                return 400, json.dumps([{"errorCode": "INVALIDJOB", "message": "job is not complete"}]).encode()
            start = int(base64.b64decode(query["locator"] + "=" * (-len(query["locator"]) % 4)).decode()) if query.get("locator") else 0
            size = int(query.get("maxRecords") or 0) or len(job["rows"]) or 1
            page = job["rows"][start:start + size]
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow(job["fields"])
            w.writerows([[_bulk_value(r.get(f)) for f in job["fields"]] for r in page])
            nxt = start + size
            locator = base64.b64encode(str(nxt).encode()).decode().rstrip("=") if nxt < len(job["rows"]) else "null"
            return 200, buf.getvalue().encode(), {"sforce-locator": locator, "sforce-numberofrecords": str(len(page))}
        return 404, json.dumps([{"errorCode": "NOT_FOUND", "message": "The requested resource does not exist"}]
                               ).encode()


def change_event_entity(sobject: str) -> str:
    """Account -> AccountChangeEvent; Invoice__c -> Invoice__ChangeEvent."""
    return sobject[:-3] + "__ChangeEvent" if sobject.endswith("__c") else sobject + "ChangeEvent"


def _replay(n: int) -> bytes:
    return n.to_bytes(8, "big")


class MockSubscriber:
    """A Pub/Sub subscriber on the demo org (D121): returns the change events after the replay id at once, without
    waiting out the window. A LATEST subscription (no replay id) sees nothing, as nothing changes during the call."""

    def __init__(self, org: MockOrg):
        self.org = org
        self.listens: list[tuple[str, bytes | None, float]] = []

    def listen(self, topic: str, replay_id: bytes | None, seconds: float):
        from prism.connectors.salesforce.pubsub import ListenResult, PubSubError, explain, from_payload

        self.listens.append((topic, replay_id, seconds))
        entity = topic.rsplit("/", 1)[-1]
        if not topic.startswith("/data/") or entity not in CHANGE_EVENTS:
            raise PubSubError(explain("NOT_FOUND", f"topic {topic} not found", topic))
        sobject = next(n for n in OBJECTS if change_event_entity(n) == entity)
        with self.org._lock:
            after = int.from_bytes(replay_id, "big") if replay_id else len(self.org._events)
            events = [from_payload(_replay(e["replay"]), {"ChangeEventHeader": {
                          "entityName": e["entity"], "changeType": e["type"], "recordIds": e["ids"],
                          "commitTimestamp": e["commit_ms"]}, **e["fields"]})
                      for e in self.org._events if e["replay"] > after and e["entity"] == sobject]
            return ListenResult(events, self.org.tip(), 0.0)


SELECT = re.compile(r"^SELECT\s+(.+?)\s+FROM\s+(\w+)(?:\s+WHERE\s+(.+?))?(?:\s+ORDER\s+BY\s+(\w+)(?:\s+ASC)?)?$",
                    re.I | re.S)
CONDITION = re.compile(r"^(\w+)\s*(>=|<=|!=|=|>|<)\s*(\S+)$")
IN_LIST = re.compile(r"^(\w+)\s+IN\s*\((.*)\)$", re.I | re.S)
OPS = {">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
       "=": lambda a, b: a == b, "!=": lambda a, b: a != b}


def _literal(text: str) -> Any:
    if text.startswith("'") and text.endswith("'"):
        return text[1:-1]
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)", text):
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        return date.fromisoformat(text)
    try:
        return Decimal(text)
    except ArithmeticError:
        raise ValueError(f"unexpected token: '{text}'") from None


def _condition(text: str):
    text = text.strip()
    m = IN_LIST.match(text)
    if m:
        values = {_literal(v.strip()) for v in m.group(2).split(",") if v.strip()}
        return lambda r, f=m.group(1): r.get(f) in values
    m = CONDITION.match(text)
    if not m:
        raise ValueError(f"unexpected token in WHERE: '{text}'")
    field, op, value = m.group(1), m.group(2), _literal(m.group(3))
    return lambda r: r.get(field) is not None and OPS[op](r[field], value)


def _malformed(message: str) -> tuple[int, bytes]:
    return 400, json.dumps([{"errorCode": "MALFORMED_QUERY", "message": message}]).encode()


def _job_view(job: dict[str, Any]) -> dict[str, Any]:
    view = {k: job[k] for k in ("id", "operation", "object", "state")}
    view.update(contentType="CSV", apiVersion=float(API_VERSIONS[-1]), columnDelimiter="COMMA", lineEnding="LF")
    if job["state"] == "JobComplete":
        view["numberRecordsProcessed"] = len(job["rows"])
    if job["state"] == "Failed":
        view["errorMessage"] = job["error"]
    return view


def _fake(sobject: str, field: dict[str, Any], i: int, at: datetime) -> Any:
    """A plausible value for a field of record i, last changed at `at`."""
    name, kind = field["name"], field["type"]
    if name == "IsDeleted":
        return False
    if name in ("LastModifiedDate", "SystemModstamp"):
        return at
    if name == "CreatedDate":
        return at - timedelta(days=30)
    if kind in ("address", "location", "anyType") or field.get("calculated"):
        return None
    if kind == "base64":
        return None
    if kind in ("reference", "id"):
        if name in ("AccountId", "Account__c"):
            return f"001Mk{(i % 5) + 1:013d}"
        if name == "Invoice__c":
            return f"a01Mk{(i % 5) + 1:013d}"
        return None if name == "MasterRecordId" else f"005Mk{(i % 4) + 1:013d}"
    if kind == "picklist":
        options = PICKLISTS.get(name, ["A", "B"])
        return options[i % len(options)]
    if kind == "boolean":
        return i % 3 == 0
    if kind == "int":
        return 10 * i
    if kind in ("currency", "percent", "double"):
        scale = int(field.get("scale") or 0)
        whole = max(int(field.get("precision") or 18) - scale, 1)
        value = Decimal((1000 + 37 * i) % (10 ** min(whole, 6)))
        return value.quantize(Decimal(1).scaleb(-scale)) if kind != "percent" else Decimal(10 * (i % 10))
    if kind == "date":
        return (at - timedelta(days=i)).date()
    if kind == "datetime":
        return at - timedelta(hours=i)
    if kind == "email":
        return f"person{i}@example.com"
    label = str(field.get("label") or name)
    return f"{label} {i}"


def _changed(field: dict[str, Any], value: Any, n: int) -> Any:
    if field["type"] in ("currency", "int"):
        return (value or 0) + 100 * n
    if field["type"] == "picklist":
        options = PICKLISTS.get(field["name"], ["A", "B"])
        return options[(options.index(value) + 1) % len(options)] if value in options else options[0]
    return f"{value} (changed)"


def _iso(moment: datetime, rest: bool) -> str:
    text = moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}"
    return text + ("+0000" if rest else "Z")


def _rest(value: Any) -> Any:
    """A value as the REST API writes it in JSON: datetimes with +0000, numbers as JSON numbers."""
    if isinstance(value, datetime):
        return _iso(value, rest=True)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _bulk_value(value: Any) -> str:
    """A value as Bulk API 2.0 writes it in CSV: datetimes with Z, booleans in lower case, null as empty."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return _iso(value, rest=False)
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


_demo: MockOrg | None = None


def demo_org() -> MockOrg:
    """The process-wide demo org: accepts any non-empty credentials for every flow."""
    global _demo
    if _demo is None:
        _demo = MockOrg()
    return _demo


def reset_demo_org() -> None:
    """Start the demo org again with fresh records (tests)."""
    global _demo
    _demo = None
