"""Calls to a REST API: sign-in, waiting and trying again, and staying on the same server (D176, D177).

- A 401 gets a new token once (OAuth only), then fails.
- 429, and 503 with Retry-After, wait as long as the API says. 408, 5xx and a dropped connection are tried up to 5
  times, waiting 1, 2, 4 and 8 seconds with a little randomness.
- 400, 403, 404, 422 and the rest fail at once with the status and a short part of the API's message.
- A redirect is followed only on the same server, so a sign-in header never reaches another one.
- Calls are spaced to stay under requests_per_minute.

Every call is logged to the app log (D89) as `prism.rest_api`: method, path, status and time. Never the parameters,
headers, sign-in or bodies.
"""

from __future__ import annotations

import json
import logging
import random
import ssl
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Protocol

from prism.connectors import http
from prism.connectors.rest_api.connection import Connection, ConnectionInvalid, Token, basic_value, origin, \
    parse_token

_log = logging.getLogger("prism.rest_api")
USER_AGENT = "prism-rest-connector"
MAX_ATTEMPTS = 5
MAX_REDIRECTS = 5
MAX_WAIT_SECONDS = 300.0  # a longer Retry-After ends the run instead of holding it
MAX_PAGE_BYTES = 50 * 1024 * 1024
DEFAULT_REQUESTS_PER_MINUTE = 60
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}


class RestApiError(RuntimeError):
    """A call that failed; the message is safe to show. status is None when no answer came at all, and 200 when the
    API answered with something PRISM cannot read."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class SignInRefused(RestApiError):
    """The API or its token address refused the saved sign-in."""


@dataclass
class Answer:
    status: int
    headers: dict[str, str]
    body: bytes
    url: str


class Transport(Protocol):
    def send(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
             timeout: float) -> tuple[int, dict[str, str], bytes]: ...


class HttpsTransport:
    def __init__(self, ca_bundle: str = ""):
        self._context: ssl.SSLContext | None = None
        if ca_bundle:
            if not Path(ca_bundle).is_file():
                raise ConnectionInvalid(f"the certificate file {ca_bundle} is not on this machine")
            try:
                self._context = ssl.create_default_context(cafile=ca_bundle)
            except (ssl.SSLError, OSError) as exc:
                raise ConnectionInvalid(f"the certificate file {ca_bundle} cannot be read: {exc}") from exc

    def send(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
             timeout: float) -> tuple[int, dict[str, str], bytes]:
        return http.send(method, url, headers, body, timeout, follow_redirects=False, context=self._context,
                         max_bytes=MAX_PAGE_BYTES)


def transport_for(connection: Connection) -> Transport:
    if connection.is_demo:
        from prism.connectors.rest_api.mock_api import demo_api

        return demo_api()
    return HttpsTransport(connection.ca_bundle)


_tokens: dict[str, Token] = {}
_tokens_lock = threading.Lock()


def forget_tokens() -> None:
    with _tokens_lock:
        _tokens.clear()


def retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """Seconds to wait from a Retry-After header: a number, or a date (RFC 9110)."""
    if not value:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max((when - (now or datetime.now(timezone.utc))).total_seconds(), 0.0)


def error_text(body: bytes) -> str:
    """A short, masked part of the API's own message, or blank for a page of HTML."""
    from prism.core.app_log import redact

    try:
        data = json.loads(body[:20_000] or b"null")
    except ValueError:
        return ""
    if isinstance(data, list) and data:
        data = data[0]
    for name in ("message", "error_description", "detail", "title", "error"):
        value = data.get(name) if isinstance(data, dict) else None
        if isinstance(value, dict):
            value = value.get("message")
        if isinstance(value, str) and value.strip():
            return redact(" ".join(value.split()))[:200]
    return ""


def explain(status: int, path: str, message: str) -> str:
    said = f" The API said: {message}" if message else ""
    if status == 400 or status == 422:
        return f"the API did not accept the request to {path} (status {status}). Check the parameters.{said}"
    if status == 403:
        return f"the API does not let this sign-in read {path} (status 403). Ask its team for access.{said}"
    if status == 404:
        return f"the API has nothing at {path} (status 404). Check the path.{said}"
    if status == 429:
        return f"the API says we call it too often (status 429). Lower the calls a minute.{said}"
    if status >= 500:
        return f"the API had an error of its own at {path} (status {status}). Try again later.{said}"
    return f"the API answered {path} with status {status}.{said}"


class RestSession:
    def __init__(self, connection: Connection, transport: Transport | None = None, *, timeout: float = 60.0,
                 requests_per_minute: int = DEFAULT_REQUESTS_PER_MINUTE, max_attempts: int = MAX_ATTEMPTS,
                 sleep: Callable[[float], None] | None = None, clock: Callable[[], float] = time.monotonic):
        from prism.core import app_log

        self.connection = connection.check()
        for secret in self.connection.secrets():
            app_log.register_secret(secret)
        self.transport = transport or transport_for(self.connection)
        self.timeout = timeout
        self.max_attempts = max_attempts
        self._sleep = sleep or time.sleep
        self._clock = clock
        # The demo API is in this process: spacing its calls would only slow the demo down.
        self._gap = 0.0 if self.connection.is_demo else 60.0 / max(requests_per_minute, 1)
        self._last: float | None = None
        self.calls = 0
        self.waited = 0.0

    # Sign-in --------------------------------------------------------------------------------------------------

    def _token_key(self) -> str:
        import hashlib

        return hashlib.sha256(self.connection.to_json().encode()).hexdigest()

    def token(self, refused: Token | None = None) -> Token:
        """The OAuth token in memory, or a new one when it is missing, ends soon, or was just refused."""
        with _tokens_lock:
            current = _tokens.get(self._token_key())
            if current is not None and not current.stale() and current is not refused:
                return current
            current = self._fetch_token()
            _tokens[self._token_key()] = current
            return current

    def _fetch_token(self) -> Token:
        from prism.core import app_log

        auth = self.connection.auth
        form = {"grant_type": "client_credentials"}
        form.update({k: auth[k] for k in ("scope", "audience") if auth.get(k)})
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json",
                   "User-Agent": USER_AGENT}
        if auth.get("client_auth") == "body":
            form.update(client_id=auth["client_id"], client_secret=auth["client_secret"])
        else:
            quoted = (urllib.parse.quote(auth["client_id"], safe=""), urllib.parse.quote(auth["client_secret"],
                                                                                         safe=""))
            headers["Authorization"] = f"Basic {basic_value(*quoted)}"
        url = auth["token_url"]
        try:
            answer = self._try("POST", url, lambda: headers, urllib.parse.urlencode(form).encode("ascii"))
        except RestApiError as exc:
            raise SignInRefused(f"the token address did not work: {exc}", exc.status) from exc
        if answer.status >= 300:
            raise SignInRefused(f"the token address refused the client id and secret (status {answer.status})."
                                + (f" It said: {m}" if (m := error_text(answer.body)) else ""), answer.status)
        try:
            token = parse_token(json.loads(answer.body))
        except ValueError as exc:  # ConnectionInvalid too
            raise SignInRefused(str(exc) if isinstance(exc, ConnectionInvalid)
                                else "the token address did not answer with JSON") from exc
        app_log.register_secret(token.value)
        return token

    @staticmethod
    def _safe(url: str) -> str:
        """The address with spaces and other characters a request cannot carry written as %20 and so on."""
        return urllib.parse.quote(url, safe="%/:=&?~#+!$,;'@()*[]")

    def _signed(self, url: str, headers: dict[str, str], token: Token | None) -> tuple[str, dict[str, str]]:
        auth, flow = self.connection.auth, self.connection.flow
        if flow == "api_key" and auth["in"] == "query":
            if auth["name"] not in dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query)):
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode({auth["name"]: auth["value"]})
        elif flow == "api_key":
            headers = {**headers, auth["name"]: auth["value"]}
        elif flow == "bearer_token":
            headers = {**headers, "Authorization": f"Bearer {auth['token']}"}
        elif flow == "basic":
            headers = {**headers, "Authorization": f"Basic {basic_value(auth['username'], auth['password'])}"}
        elif token is not None:
            headers = {**headers, "Authorization": f"Bearer {token.value}"}
        return url, headers

    # Calls ----------------------------------------------------------------------------------------------------

    def _pace(self) -> None:
        if self._gap and self._last is not None:
            wait = self._gap - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    def _wait(self, seconds: float) -> None:
        self.waited += seconds
        self._sleep(seconds)

    def _try(self, method: str, url: str, headers: Callable[[], dict[str, str]], body: bytes | None) -> Answer:
        """One request, tried again while the answer says try later. Any other status comes back to the caller."""
        path = urllib.parse.urlparse(url).path or "/"
        for attempt in range(1, self.max_attempts + 1):
            self._pace()
            started = time.monotonic()
            self.calls += 1
            last = attempt == self.max_attempts
            try:
                status, resp_headers, raw = self.transport.send(method, url, headers(), body, self.timeout)
            except http.TooLarge as exc:
                raise RestApiError(f"{path}: {exc}. Ask for fewer records on a page", 200) from None
            except http.Unreachable as exc:
                _log.warning("%s %s -> no answer (try %d)", method, path, attempt)
                if last:
                    raise RestApiError(str(exc)) from None
                self._wait(2 ** (attempt - 1) + random.random() / 2)  # noqa: S311 - spacing, not security
                continue
            ms = int((time.monotonic() - started) * 1000)
            _log.log(logging.DEBUG if status < 400 else logging.WARNING, "%s %s -> %s in %d ms", method, path, status,
                     ms)
            if status in RETRY_STATUSES and not last:
                asked = retry_after(resp_headers.get("retry-after")) if status in (429, 503) else None
                if asked is not None and asked > MAX_WAIT_SECONDS:
                    raise RestApiError(f"the API asked us to wait {asked:,.0f} seconds before the next call. Run "
                                       "again after that", status)
                self._wait(asked if asked is not None else 2 ** (attempt - 1) + random.random() / 2)  # noqa: S311
                continue
            return Answer(status, resp_headers, raw, url)
        raise AssertionError("unreachable")  # pragma: no cover

    def call(self, method: str, url: str, headers: dict[str, str] | None = None, body: bytes | None = None) -> Answer:
        """A signed-in call on the connection's own server. Status 400 and up raises RestApiError."""
        base = {"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})}
        if body is not None:
            base["Content-Type"] = "application/json"
        oauth = self.connection.flow == "oauth_client_credentials"
        token = self.token() if oauth else None
        renewed = False
        redirects = 0
        while True:
            url = self._safe(url)
            if origin(url) != self.connection.origin:
                raise RestApiError(f"the API sent us to another server ({urllib.parse.urlparse(url).netloc}). PRISM "
                                   "stays on the connection's own server, so the sign-in is never sent elsewhere")
            signed, sent = self._signed(url, base, token)
            answer = self._try(method, signed, lambda sent=sent: sent, body)
            path = urllib.parse.urlparse(url).path or "/"
            if answer.status in (301, 302, 303, 307, 308) and answer.headers.get("location"):
                redirects += 1
                if redirects > MAX_REDIRECTS or method != "GET":
                    raise RestApiError(f"{path} keeps sending us on to another address", answer.status)
                url = urllib.parse.urljoin(url, answer.headers["location"])
                continue
            if answer.status == 401:
                if oauth and not renewed:
                    renewed = True
                    token = self.token(refused=token)
                    continue
                said = error_text(answer.body)
                hint = " The fixed token may have ended." if self.connection.flow == "bearer_token" else ""
                raise SignInRefused(f"the API refused the sign-in (status 401).{hint}"
                                    + (f" It said: {said}" if said else ""), 401)
            if answer.status >= 300:
                raise RestApiError(explain(answer.status, path, error_text(answer.body)), answer.status)
            answer.url = url  # without a key that goes in the query
            return answer

    def url_for(self, path: str) -> str:
        return self.connection.base_url + path
