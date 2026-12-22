"""How PRISM reaches a REST API and signs in: the connection, one JSON document kept as a secret (D176, D177).

    {"base_url": "https://api.example.com", "auth": {"flow": "api_key", "name": "X-Api-Key", "value": "...",
                                                      "in": "header"}, "ca_bundle": "path to a PEM file, optional"}

The spec holds neither the address nor any key. Locally the document sits encrypted in PRISM's store (D111); in AWS it
is the Secrets Manager secret of the same name, which the deployment puts there.
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

DEMO_URL = "mock://demo-api"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# Each sign-in the connection form offers: the fields it needs, those it may have, and which are secret.
FLOWS: list[dict[str, Any]] = [
    {"id": "none", "label": "No sign-in", "needs": [], "optional": [], "hint": "An open API that anyone can call."},
    {"id": "api_key", "label": "API key", "needs": ["name", "value"], "optional": ["in"],
     "hint": "A key sent with every call. A header is safer: a key in the address can end up in other systems' logs."},
    {"id": "bearer_token", "label": "Fixed token", "needs": ["token"], "optional": [],
     "hint": "A long-lived token the API's team gave you. If it ends, every run fails until you save a new one."},
    {"id": "basic", "label": "User name and password", "needs": ["username", "password"], "optional": [],
     "hint": "Basic sign-in. Use a service account, not your own."},
    {"id": "oauth_client_credentials", "label": "OAuth client id and secret",
     "needs": ["token_url", "client_id", "client_secret"], "optional": ["scope", "audience", "client_auth"],
     "hint": "PRISM asks the token address for a short token and gets a new one when it ends. Best for daily runs."},
]
FLOW_IDS = tuple(f["id"] for f in FLOWS)
SECRET_FIELDS = ("value", "token", "password", "client_secret")
AUTH_FIELDS = ("name", "value", "in", "token", "username", "password", "token_url", "client_id", "client_secret",
               "scope", "audience", "client_auth")
FIELD_LABELS = {"name": "key name", "value": "key", "token": "token", "username": "user name", "password": "password",
                "token_url": "token address", "client_id": "client id", "client_secret": "client secret"}


class ConnectionInvalid(ValueError):
    """A connection that is not complete or not safe; the message is safe to show."""


def _check_url(url: str, what: str) -> str:
    """An https address without a user name, a query or a fragment. Plain http only for this machine."""
    url = (url or "").strip().rstrip("/")
    if not url:
        raise ConnectionInvalid(f"give the {what}")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "mock":
        if url != DEMO_URL and not url.startswith(DEMO_URL + "/"):
            raise ConnectionInvalid(f"{url} is not PRISM's demo API. Use {DEMO_URL}")
        return url
    try:
        host, _ = parsed.hostname, parsed.port
    except ValueError as exc:
        raise ConnectionInvalid(f"the {what} is not a web address PRISM can read") from exc
    if not host or parsed.scheme not in ("http", "https"):
        raise ConnectionInvalid(f"the {what} must be a web address such as https://api.example.com")
    if parsed.username or parsed.password:
        raise ConnectionInvalid(f"take the user name and password out of the {what}. Pick a sign-in instead")
    if parsed.scheme == "http" and host not in LOCAL_HOSTS:
        raise ConnectionInvalid(f"the {what} must start with https://. Plain http would send your key in the open")
    if parsed.query or parsed.fragment:
        raise ConnectionInvalid(f"the {what} has a ? or # in it. Give only the address before that")
    return url


@dataclass
class Connection:
    base_url: str = ""
    flow: str = "none"
    auth: dict[str, str] = field(default_factory=dict)
    ca_bundle: str = ""

    @property
    def is_demo(self) -> bool:
        return self.base_url.startswith(DEMO_URL)

    @property
    def host(self) -> str:
        return urllib.parse.urlparse(self.base_url).netloc

    @property
    def origin(self) -> tuple[str, str, int | None]:
        return origin(self.base_url)

    def check(self) -> "Connection":
        self.base_url = _check_url(self.base_url, "API address")
        flow = next((f for f in FLOWS if f["id"] == self.flow), None)
        if flow is None:
            raise ConnectionInvalid(f"{self.flow!r} is not a sign-in PRISM knows. Use one of {', '.join(FLOW_IDS)}")
        used = {*flow["needs"], *flow["optional"]}
        self.auth = {k: str(v).strip() for k, v in self.auth.items() if k in used and str(v or "").strip()}
        missing = [FIELD_LABELS[n] for n in flow["needs"] if not self.auth.get(n)]
        if missing:
            raise ConnectionInvalid(f"{flow['label']} sign-in needs the {' and the '.join(missing)}")
        if any("\r" in v or "\n" in v for v in self.auth.values()):
            raise ConnectionInvalid("a sign-in value has a line break in it. Paste it again on one line")
        if self.flow == "api_key":
            if self.auth.setdefault("in", "header") not in ("header", "query"):
                raise ConnectionInvalid("the key goes in a header or in the query")
            if self.auth["in"] == "header" and not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+", self.auth["name"]):
                raise ConnectionInvalid("the key name is not a header name. Use one such as X-Api-Key")
            if self.auth["name"].lower() == "cookie":
                raise ConnectionInvalid("a browser cookie belongs to a person and ends soon. Ask the API's team for "
                                       "an API key or a client id and secret")
        if self.flow == "oauth_client_credentials":
            self.auth["token_url"] = _check_url(self.auth["token_url"], "token address")
            if self.auth.setdefault("client_auth", "basic_header") not in ("basic_header", "body"):
                raise ConnectionInvalid("client_auth is basic_header or body")
        self.ca_bundle = self.ca_bundle.strip()
        return self

    # As stored, and as shown ----------------------------------------------------------------------------------

    @classmethod
    def from_dict(cls, data: Any) -> "Connection":
        if not isinstance(data, dict):
            raise ConnectionInvalid("the saved connection is not a JSON object")
        auth = data.get("auth") or {}
        if not isinstance(auth, dict):
            raise ConnectionInvalid("auth must be a JSON object")
        return cls(base_url=str(data.get("base_url") or ""), flow=str(auth.get("flow") or "none"),
                   auth={k: str(auth[k]) for k in AUTH_FIELDS if auth.get(k) not in (None, "")},
                   ca_bundle=str(data.get("ca_bundle") or ""))

    @classmethod
    def from_json(cls, text: str) -> "Connection":
        try:
            return cls.from_dict(json.loads(text))
        except json.JSONDecodeError as exc:
            raise ConnectionInvalid("the saved connection is not JSON") from exc

    def to_json(self) -> str:
        data: dict[str, Any] = {"base_url": self.base_url, "auth": {"flow": self.flow, **self.auth}}
        if self.ca_bundle:
            data["ca_bundle"] = self.ca_bundle
        return json.dumps(data, sort_keys=True)

    def public(self) -> dict[str, Any]:
        """What a screen may show: no secret, only whether each one is set."""
        shown = {k: v for k, v in self.auth.items() if k not in SECRET_FIELDS}
        return {"base_url": self.base_url, "flow": self.flow, "auth": shown, "ca_bundle": self.ca_bundle,
                "set": {k: bool(self.auth.get(k)) for k in SECRET_FIELDS}}

    def secrets(self) -> list[str]:
        out = [self.auth[k] for k in SECRET_FIELDS if self.auth.get(k)]
        if self.flow == "basic":
            out.append(basic_value(self.auth["username"], self.auth["password"]))
        return out


def origin(url: str) -> tuple[str, str, int | None]:
    """Scheme, host and port: two addresses on the same server have the same one."""
    p = urllib.parse.urlparse(url)
    port = p.port or {"https": 443, "http": 80}.get(p.scheme)
    return p.scheme, (p.hostname or "").lower(), port


def basic_value(user: str, password: str) -> str:
    return base64.b64encode(f"{user}:{password}".encode()).decode("ascii")


@dataclass
class Token:
    value: str
    expires_at: float | None = None  # time.monotonic()

    def stale(self) -> bool:
        return self.expires_at is not None and time.monotonic() >= self.expires_at


def parse_token(body: Any) -> Token:
    """The access token of an OAuth answer; renewed a minute before it ends."""
    token = str((body or {}).get("access_token") or "") if isinstance(body, dict) else ""
    if not token:
        raise ConnectionInvalid("the token address answered without an access_token")
    try:
        seconds = float(body.get("expires_in") or 0)
    except (TypeError, ValueError):
        seconds = 0
    return Token(token, time.monotonic() + max(seconds - 60, seconds / 2) if seconds > 0 else None)
