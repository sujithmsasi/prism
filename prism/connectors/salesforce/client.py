"""A small Salesforce REST client: sign in, list objects, describe them, count records (D110), and read records
through REST query/queryAll and Bulk API 2.0 query jobs (D120).

Standard library only (urllib), so PRISM needs no new dependency for it. The HTTP layer is a `Transport`, so tests
and the demo org (`mock_org`) swap it without touching the sign-in or token refresh code.

Token refresh: Salesforce access tokens usually come without an expiry (the org's session timeout decides), so the
session asks for a new token when a call is refused with 401 (INVALID_SESSION_ID) and repeats the call once. When
the token response does carry expires_in, the token is renewed a minute before it runs out. Tokens stay in memory
for the life of the process, keyed by the connection, and are never written anywhere.

Refresh token rotation (D122): an app with rotation on answers every refresh with a new refresh token and revokes
the one just used. The session then signs in with the new one, records old -> new for every other session in the
process, and hands it to `on_rotate` so the caller can save it. Sign-ins are serialised, so two runs never spend
the same refresh token, and a session that holds a rotated-away token follows the chain before it signs in.

Every call is logged to the app log (D89) as `prism.salesforce`: method, path, status and time, never headers,
tokens or request bodies.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any, Protocol

from prism.connectors.salesforce.auth import Credentials, SalesforceAuthError, Token, code_request, explain, \
    parse_token, token_request

_log = logging.getLogger("prism.salesforce")
USER_AGENT = "prism-salesforce-connector"
RECORD_COUNT_BATCH = 100  # objects per /limits/recordCount call, to keep the URL short


class SalesforceError(RuntimeError):
    """A call that failed; the message is safe to show."""

    def __init__(self, message: str, status: int | None = None, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class Transport(Protocol):
    def request(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                timeout: float) -> tuple[int, bytes]: ...


class UrllibTransport:
    def request(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                timeout: float) -> tuple[int, bytes]:
        status, _, raw = self.request_with_headers(method, url, headers, body, timeout)
        return status, raw

    def request_with_headers(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                             timeout: float) -> tuple[int, dict[str, str], bytes]:
        """The call, with the response headers (lower-case names): Bulk API 2.0 pages its results by a header."""
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (https URL checked in Credentials)
                return (getattr(resp, "status", 200), {k.lower(): v for k, v in resp.headers.items()},
                        resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read() or b""
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            host = urllib.parse.urlparse(url).netloc
            raise SalesforceError(f"could not reach {host}: {getattr(exc, 'reason', exc)}") from None


def _send(transport: Transport, method: str, url: str, headers: dict[str, str], body: bytes | None,
          timeout: float) -> tuple[int, dict[str, str], bytes]:
    """A call through any transport; one without response headers answers with none."""
    with_headers = getattr(transport, "request_with_headers", None)
    if with_headers is not None:
        return with_headers(method, url, headers, body, timeout)
    status, raw = transport.request(method, url, headers, body, timeout)
    return status, {}, raw


def transport_for(creds: Credentials) -> Transport:
    """The demo org for a mock:// instance URL, else real HTTPS."""
    if creds.is_demo:
        from prism.connectors.salesforce.mock_org import demo_org

        return demo_org()
    return UrllibTransport()


_tokens: dict[str, Token] = {}
_tokens_lock = threading.Lock()
_rotated: dict[str, str] = {}  # sha256 of a refresh token Salesforce rotated away -> the token that replaced it
_sign_in_lock = threading.Lock()  # one token request at a time: a rotated refresh token works once


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _cache_key(creds: Credentials) -> str:
    return hashlib.sha256(creds.to_json().encode("utf-8")).hexdigest()


def forget_tokens() -> None:
    with _tokens_lock:
        _tokens.clear()
        _rotated.clear()


def _rest_error(body: bytes) -> tuple[str, str]:
    """(errorCode, message) from a REST error body: [{"errorCode": ..., "message": ...}] or an OAuth error."""
    try:
        data = json.loads(body or b"null")
    except ValueError:
        return "", body[:200].decode("utf-8", "replace")
    if isinstance(data, list) and data and isinstance(data[0], dict):
        return str(data[0].get("errorCode", "")), str(data[0].get("message", ""))
    if isinstance(data, dict):
        return str(data.get("error") or data.get("errorCode") or ""), str(
            data.get("error_description") or data.get("message") or "")
    return "", ""


def exchange_code(instance_url: str, client_id: str, code: str, redirect_uri: str, code_verifier: str, *,
                  client_secret: str = "", transport: Transport | None = None, timeout: float = 30.0
                  ) -> dict[str, str]:
    """Finish Sign in with Salesforce (D111): trade the one-time code for tokens.

    Returns instance_url (the org's own My Domain URL, which can differ from the login URL typed), refresh_token
    and username (from the identity URL, blank when it cannot be read). The access token is used once here and
    not returned; the refresh token is the credential PRISM keeps.
    """
    from prism.core import app_log

    if transport is None:
        transport = transport_for(Credentials(flow="refresh_token", instance_url=instance_url))
    url, form = code_request(instance_url, client_id, code, redirect_uri, code_verifier, client_secret)
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
               "User-Agent": USER_AGENT}
    status, raw = transport.request("POST", url, headers, urllib.parse.urlencode(form).encode("ascii"), timeout)
    if status != 200:
        error, description = _rest_error(raw)
        _log.warning("Salesforce sign-in (authorization_code) -> %s: %s", status, error or status)
        raise SalesforceAuthError(explain(error or str(status), description, "refresh_token"))
    body = json.loads(raw)
    token = parse_token(body, "refresh_token")
    app_log.register_secret(token.access_token)
    refresh = str(body.get("refresh_token") or "")
    if not refresh:
        raise SalesforceAuthError(
            "Salesforce signed you in but sent no refresh token. Open the external client app's OAuth settings. Add "
            "the scope 'Perform requests at any time (refresh_token, offline_access)', then sign in again.")
    app_log.register_secret(refresh)
    username = ""
    identity = str(body.get("id") or "")
    if identity and not _same_org_host(identity, instance_url, token.instance_url):
        identity = ""  # never send the access token to a host the org did not name
    if identity:
        try:
            st, raw_id = transport.request("GET", identity, {"Authorization": f"Bearer {token.access_token}",
                                                             "Accept": "application/json",
                                                             "User-Agent": USER_AGENT}, None, timeout)
            if st == 200:
                username = str(json.loads(raw_id).get("username") or "")
        except (SalesforceError, OSError, ValueError):
            username = ""
    _log.info("Salesforce sign-in (authorization_code) -> 200")
    return {"instance_url": token.instance_url, "refresh_token": refresh, "username": username}


def _same_org_host(url: str, *instances: str) -> bool:
    """The identity URL is on the org's own host or a Salesforce login host, over https (or the demo org)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "mock":
        return any(i.startswith("mock://") for i in instances)
    hosts = {urllib.parse.urlparse(i).hostname for i in instances}
    host = parsed.hostname or ""
    return parsed.scheme == "https" and (host in hosts or host.endswith(".salesforce.com"))


class SalesforceSession:
    def __init__(self, creds: Credentials, transport: Transport | None = None, *, api_version: str = "",
                 timeout: float = 30.0, on_rotate: Callable[[str, str], None] | None = None):
        """on_rotate(old, new): called with the refresh tokens when Salesforce rotates them, to save the new one."""
        from prism.core import app_log

        creds.check()
        for secret in creds.secrets():
            app_log.register_secret(secret)
        self.creds = creds
        self.transport = transport or transport_for(creds)
        self.timeout = timeout
        self._version = creds.api_version or api_version
        self.token_requests = 0
        self.on_rotate = on_rotate

    # Sign-in -----------------------------------------------------------------------------------------------

    def _fetch_token(self) -> Token:
        from prism.core import app_log

        url, form = token_request(self.creds)
        started = time.monotonic()
        self.token_requests += 1
        status, raw = self.transport.request(
            "POST", url, {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
                          "User-Agent": USER_AGENT}, urllib.parse.urlencode(form).encode("ascii"), self.timeout)
        ms = int((time.monotonic() - started) * 1000)
        if status != 200:
            error, description = _rest_error(raw)
            _log.warning("Salesforce sign-in (%s) -> %s in %d ms: %s", self.creds.flow, status, ms, error or status)
            raise SalesforceAuthError(explain(error or str(status), description, self.creds.flow))
        body = json.loads(raw)
        token = parse_token(body, self.creds.flow)
        app_log.register_secret(token.access_token)
        _log.debug("Salesforce sign-in (%s) -> 200 in %d ms", self.creds.flow, ms)
        new_refresh = str(body.get("refresh_token") or "") if self.creds.flow == "refresh_token" else ""
        if new_refresh and new_refresh != self.creds.refresh_token:
            self._rotate(new_refresh)
        return token

    def _rotate(self, new_refresh: str) -> None:
        """Salesforce rotated the refresh token: the old one is revoked, so use and keep the new one."""
        from dataclasses import replace

        from prism.core import app_log

        app_log.register_secret(new_refresh)
        old = self.creds.refresh_token
        with _tokens_lock:
            _rotated[_digest(old)] = new_refresh
        self.creds = replace(self.creds, refresh_token=new_refresh)
        _log.info("Salesforce sign-in: the org rotated the refresh token; signing in with the new one from now on")
        if self.on_rotate is None:
            return
        try:
            self.on_rotate(old, new_refresh)
        except Exception as exc:  # noqa: BLE001 - the new token still works in this process
            _log.warning("Salesforce sign-in: could not save the rotated refresh token (%s); it works until PRISM "
                         "restarts, then sign in again", exc)

    def _follow_rotation(self) -> None:
        """Move to the newest refresh token when another session in this process saw this one rotated away."""
        if self.creds.flow != "refresh_token":
            return
        from dataclasses import replace

        seen: set[str] = set()
        with _tokens_lock:
            while (newer := _rotated.get(_digest(self.creds.refresh_token))) and newer not in seen:
                seen.add(newer)
                self.creds = replace(self.creds, refresh_token=newer)

    def token(self, *, renew: bool = False, refused: Token | None = None) -> Token:
        """The current access token. renew: the org refused one; with refused, a token another session already
        got in its place is used instead of asking again."""
        self._follow_rotation()
        with _tokens_lock:
            current = _tokens.get(_cache_key(self.creds))
        if current is not None and not renew and not current.stale():
            return current
        with _sign_in_lock:
            self._follow_rotation()
            with _tokens_lock:
                current = _tokens.get(_cache_key(self.creds))
            replaced = current is not None and refused is not None and current.access_token != refused.access_token
            if current is None or current.stale() or (renew and not replaced):
                current = self._fetch_token()
                with _tokens_lock:
                    _tokens[_cache_key(self.creds)] = current
        return current

    # Calls -------------------------------------------------------------------------------------------------

    def call(self, method: str, path: str, query: dict[str, str] | None = None, *, body: bytes | None = None,
             content_type: str = "application/json", accept: str = "application/json"
             ) -> tuple[int, dict[str, str], bytes]:
        """A call on the org's instance, raw: a 401 renews the token and repeats the call once; 400 and up raise."""
        token: Token | None = None
        for attempt in (1, 2):
            token = self.token(renew=attempt == 2, refused=token)
            url = token.instance_url + path + ("?" + urllib.parse.urlencode(query) if query else "")
            headers = {"Authorization": f"Bearer {token.access_token}", "Accept": accept, "User-Agent": USER_AGENT}
            if body is not None:
                headers["Content-Type"] = content_type
            started = time.monotonic()
            status, resp_headers, raw = _send(self.transport, method, url, headers, body, self.timeout)
            ms = int((time.monotonic() - started) * 1000)
            if status == 401 and attempt == 1:
                _log.info("Salesforce %s %s -> 401 in %d ms: token refused, signing in again", method, path, ms)
                continue
            if status >= 400:
                code, message = _rest_error(raw)
                _log.warning("Salesforce %s %s -> %s in %d ms: %s", method, path, status, ms, code or message)
                raise SalesforceError(_explain_rest(status, code, message, path), status, code)
            _log.debug("Salesforce %s %s -> %s in %d ms", method, path, status, ms)
            return status, resp_headers, raw
        raise SalesforceError("the org refused the new token too")  # pragma: no cover (loop returns or raises)

    def request(self, method: str, path: str, query: dict[str, str] | None = None,
                json_body: Any = None) -> Any:
        """A REST call answered with JSON (decimals kept exact)."""
        body = None if json_body is None else json.dumps(json_body).encode("utf-8")
        _, _, raw = self.call(method, path, query, body=body)
        return json.loads(raw, parse_float=Decimal) if raw else None

    def get(self, path: str, query: dict[str, str] | None = None) -> Any:
        return self.request("GET", path, query)

    # API version -------------------------------------------------------------------------------------------

    @property
    def api_version(self) -> str:
        """The pinned version (credentials, then config), else the newest the org offers."""
        if not self._version:
            versions = self.get("/services/data/") or []
            if not versions:
                raise SalesforceError("the org lists no REST API versions")
            self._version = str(max(versions, key=lambda v: float(v["version"]))["version"])
        return self._version

    def _data(self, path: str) -> str:
        return f"/services/data/v{self.api_version}{path}"

    # Metadata ----------------------------------------------------------------------------------------------

    def describe_global(self) -> list[dict[str, Any]]:
        return list((self.get(self._data("/sobjects/")) or {}).get("sobjects") or [])

    def describe(self, sobject: str) -> dict[str, Any]:
        return self.get(self._data(f"/sobjects/{urllib.parse.quote(sobject)}/describe/"))

    def record_counts(self, names: list[str]) -> dict[str, int]:
        """Approximate record counts from /limits/recordCount (cheap; refreshed by Salesforce about daily)."""
        out: dict[str, int] = {}
        for i in range(0, len(names), RECORD_COUNT_BATCH):
            batch = names[i:i + RECORD_COUNT_BATCH]
            data = self.get(self._data("/limits/recordCount"), {"sObjects": ",".join(batch)}) or {}
            for item in data.get("sObjects") or []:
                out[str(item.get("name"))] = int(item.get("count") or 0)
        return out

    def count(self, sobject: str) -> int:
        data = self.get(self._data("/query/"), {"q": f"SELECT COUNT() FROM {sobject}"}) or {}
        return int(data.get("totalSize") or 0)

    # Records (D120) ----------------------------------------------------------------------------------------

    def query_pages(self, soql: str, *, include_deleted: bool = False) -> Iterator[list[dict[str, Any]]]:
        """REST query (or queryAll, which also returns deleted and archived rows), one page of records at a time,
        following nextRecordsUrl. Records come without their `attributes`; values are as the REST API types them."""
        data = self.get(self._data("/queryAll/" if include_deleted else "/query/"), {"q": soql}) or {}
        while True:
            yield [{k: v for k, v in r.items() if k != "attributes"} for r in data.get("records") or []]
            nxt = data.get("nextRecordsUrl")
            if data.get("done", True) or not nxt:
                return
            data = self.get(str(nxt)) or {}

    def bulk_query(self, soql: str, *, include_deleted: bool = False, max_records: int = 0,
                   poll_seconds: float = 2.0, timeout_seconds: float = 900.0,
                   sleep: Callable[[float], None] = time.sleep, on_state: Callable[[str], None] | None = None
                   ) -> "BulkResult":
        """Run a Bulk API 2.0 query job to the end: create it, poll until JobComplete (waits grow to 30 seconds),
        and return a handle that reads its CSV results page by page (Sforce-Locator). A job that fails, is aborted
        or runs past timeout_seconds raises; one past the timeout is aborted first."""
        job = self.request("POST", self._data("/jobs/query"), json_body={
            "operation": "queryAll" if include_deleted else "query", "query": soql, "contentType": "CSV",
            "columnDelimiter": "COMMA", "lineEnding": "LF"}) or {}
        job_id = str(job.get("id") or "")
        if not job_id:
            raise SalesforceError("Salesforce created no Bulk API query job")
        started, wait, state = time.monotonic(), poll_seconds, str(job.get("state") or "")
        while True:
            info = self.get(self._data(f"/jobs/query/{job_id}")) or {}
            new_state = str(info.get("state") or "")
            if new_state != state and on_state is not None:
                on_state(new_state)
            state = new_state
            if state == "JobComplete":
                return BulkResult(self, job_id, int(info.get("numberRecordsProcessed") or 0), max_records)
            if state in ("Failed", "Aborted"):
                raise SalesforceError(f"Bulk API query job {job_id} {state.lower()}: "
                                      f"{info.get('errorMessage') or 'no reason given'}")
            if time.monotonic() - started > timeout_seconds:
                try:
                    self.request("PATCH", self._data(f"/jobs/query/{job_id}"), json_body={"state": "Aborted"})
                except SalesforceError:
                    pass
                raise SalesforceError(f"Bulk API query job {job_id} did not finish in {int(timeout_seconds)} "
                                      "seconds; it was aborted")
            sleep(wait)
            wait = min(wait * 2, 30.0)



class BulkResult:
    """A finished Bulk API 2.0 query job: its CSV results, a page at a time, then the job deleted."""

    def __init__(self, session: SalesforceSession, job_id: str, records: int, max_records: int = 0):
        self.session, self.job_id, self.records, self.max_records = session, job_id, records, max_records
        self.pages = 0

    def csv_pages(self) -> Iterator[bytes]:
        """Each page's CSV (header row included), following Sforce-Locator until it reads 'null'."""
        path = self.session._data(f"/jobs/query/{self.job_id}/results")
        locator = ""
        while True:
            query = {}
            if locator:
                query["locator"] = locator
            if self.max_records:
                query["maxRecords"] = str(self.max_records)
            _, headers, raw = self.session.call("GET", path, query or None, accept="text/csv")
            self.pages += 1
            yield raw
            locator = headers.get("sforce-locator", "null")
            if not locator or locator == "null":
                return

    def delete(self) -> None:
        """Delete the finished job; best effort, Salesforce removes jobs after seven days anyway."""
        try:
            self.session.call("DELETE", self.session._data(f"/jobs/query/{self.job_id}"))
        except SalesforceError:
            pass


def _explain_rest(status: int, code: str, message: str, path: str) -> str:
    if status == 401:
        return f"the org refused the access token even after signing in again ({code or status}: {message})"
    if status == 403:
        return (f"the integration user may not call this API ({code or status}: {message}); check its profile or "
                "permission set: API Enabled and View Setup and Configuration")
    if status == 404:
        return f"not found in the org: {path.rsplit('/sobjects/', 1)[-1].strip('/') or path} ({message or code})"
    return f"Salesforce answered {status}: {code + ': ' if code else ''}{message}".rstrip(": ")
