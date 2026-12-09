"""A small Salesforce REST client: sign in, list objects, describe them, count records (D110).

Standard library only (urllib), so PRISM needs no new dependency for it. The HTTP layer is a `Transport`, so tests
and the demo org (`mock_org`) swap it without touching the sign-in or token refresh code.

Token refresh: Salesforce access tokens usually come without an expiry (the org's session timeout decides), so the
session asks for a new token when a call is refused with 401 (INVALID_SESSION_ID) and repeats the call once. When
the token response does carry expires_in, the token is renewed a minute before it runs out. Tokens stay in memory
for the life of the process, keyed by the connection, and are never written anywhere.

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
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (https URL checked in Credentials)
                return getattr(resp, "status", 200), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read() or b""
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            host = urllib.parse.urlparse(url).netloc
            raise SalesforceError(f"could not reach {host}: {getattr(exc, 'reason', exc)}") from None


def transport_for(creds: Credentials) -> Transport:
    """The demo org for a mock:// instance URL, else real HTTPS."""
    if creds.is_demo:
        from prism.connectors.salesforce.mock_org import demo_org

        return demo_org()
    return UrllibTransport()


_tokens: dict[str, Token] = {}
_tokens_lock = threading.Lock()


def _cache_key(creds: Credentials) -> str:
    return hashlib.sha256(creds.to_json().encode("utf-8")).hexdigest()


def forget_tokens() -> None:
    with _tokens_lock:
        _tokens.clear()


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
            "Salesforce signed you in but sent no refresh token. In the external client app's OAuth settings, add "
            "the scope 'Perform requests at any time (refresh_token, offline_access)' and sign in again.")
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
                 timeout: float = 30.0):
        from prism.core import app_log

        creds.check()
        for secret in creds.secrets():
            app_log.register_secret(secret)
        self.creds = creds
        self.transport = transport or transport_for(creds)
        self.timeout = timeout
        self._version = creds.api_version or api_version
        self.token_requests = 0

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
        token = parse_token(json.loads(raw), self.creds.flow)
        app_log.register_secret(token.access_token)
        _log.debug("Salesforce sign-in (%s) -> 200 in %d ms", self.creds.flow, ms)
        return token

    def token(self, *, renew: bool = False) -> Token:
        key = _cache_key(self.creds)
        with _tokens_lock:
            current = _tokens.get(key)
        if current is None or renew or current.stale():
            current = self._fetch_token()
            with _tokens_lock:
                _tokens[key] = current
        return current

    # Calls -------------------------------------------------------------------------------------------------

    def request(self, method: str, path: str, query: dict[str, str] | None = None) -> Any:
        """A REST call on the org's instance; a 401 renews the token and repeats the call once."""
        for attempt in (1, 2):
            token = self.token(renew=attempt == 2)
            url = token.instance_url + path + ("?" + urllib.parse.urlencode(query) if query else "")
            started = time.monotonic()
            status, raw = self.transport.request(method, url, {
                "Authorization": f"Bearer {token.access_token}", "Accept": "application/json",
                "User-Agent": USER_AGENT}, None, self.timeout)
            ms = int((time.monotonic() - started) * 1000)
            if status == 401 and attempt == 1:
                _log.info("Salesforce %s %s -> 401 in %d ms: token refused, signing in again", method, path, ms)
                continue
            if status >= 400:
                code, message = _rest_error(raw)
                _log.warning("Salesforce %s %s -> %s in %d ms: %s", method, path, status, ms, code or message)
                raise SalesforceError(_explain_rest(status, code, message, path), status, code)
            _log.debug("Salesforce %s %s -> %s in %d ms", method, path, status, ms)
            return json.loads(raw) if raw else None
        raise SalesforceError("the org refused the new token too")  # pragma: no cover (loop returns or raises)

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


def _explain_rest(status: int, code: str, message: str, path: str) -> str:
    if status == 401:
        return f"the org refused the access token even after signing in again ({code or status}: {message})"
    if status == 403:
        return (f"the integration user may not call this API ({code or status}: {message}); check its profile or "
                "permission set: API Enabled and View Setup and Configuration")
    if status == 404:
        return f"not found in the org: {path.rsplit('/sobjects/', 1)[-1].strip('/') or path} ({message or code})"
    return f"Salesforce answered {status}: {code + ': ' if code else ''}{message}".rstrip(": ")
