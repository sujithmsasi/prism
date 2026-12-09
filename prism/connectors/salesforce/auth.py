"""Salesforce sign-in: the connection secret and the OAuth 2.0 flows that turn it into an access token (D110).

A Salesforce connection is one JSON document. Locally it is the value of the method's connection_ref in .env
(written by the Connection form, never shown again); in AWS it is the Secrets Manager secret of the same name, with
the same fields, so the runtime reads exactly what PRISM tested.

    {"flow": "client_credentials", "instance_url": "https://<my-domain>.my.salesforce.com",
     "client_id": "...", "client_secret": "..."}

Flows, in the order PRISM recommends them:

- client_credentials: server to server with no user sign-in. The external client app runs as one integration
  user. Needs the org's My Domain URL; Salesforce returns no refresh token, so PRISM asks for a new access token
  when the old one is refused.
- jwt_bearer: a certificate on the external client app, a private key here, and the integration user's username.
  Each token request signs a fresh, three-minute assertion, so there is no refresh token to keep either.
- refresh_token: "Sign in with Salesforce". PRISM opens the org's login page (the OAuth 2.0 web server flow with
  PKCE, D111), the person signs in and allows access, and the refresh token Salesforce returns is saved. It is
  exchanged for an access token whenever one is needed, here and in the runtime. Only the instance URL is typed;
  the consumer key of the org's one external client app for PRISM comes from config. A refresh token issued
  elsewhere can still be pasted.
- password: username, password and security token. Salesforce retires this flow for connected apps on
  2027-02-20, it is off by default in newer orgs, and external client apps do not offer it, so it is a fallback
  for an existing connected app only.

Nothing here writes a token to disk or to a log; secrets are registered with the app log so a stray message is
masked (D89).
"""

from __future__ import annotations

import base64
import json
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

TOKEN_PATH = "/services/oauth2/token"
JWT_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer"
JWT_LIFETIME_SECONDS = 180  # Salesforce accepts an assertion that expires within three minutes
PASSWORD_FLOW_RETIRES = "2027-02-20"
PRODUCTION_AUDIENCE = "https://login.salesforce.com"
SANDBOX_AUDIENCE = "https://test.salesforce.com"

FLOWS: list[dict[str, Any]] = [
    {"id": "client_credentials", "label": "Client credentials", "recommended": True,
     "needs": ["instance_url", "client_id", "client_secret"],
     "hint": "Server to server. The external client app runs as an integration user; no password and no refresh "
             "token to keep."},
    {"id": "jwt_bearer", "label": "JWT bearer (certificate)", "recommended": True,
     "needs": ["instance_url", "client_id", "username", "private_key"],
     "hint": "The app holds a certificate; PRISM signs a short-lived assertion with the private key for the "
             "integration user."},
    {"id": "refresh_token", "label": "Sign in with Salesforce (browser)", "recommended": True, "sign_in": True,
     "needs": ["instance_url", "client_id", "refresh_token"],
     "hint": "Enter the instance URL and sign in to Salesforce in the window that opens; PRISM keeps the refresh "
             "token it gets back. Needs the org's external client app for PRISM (its consumer key is in config)."},
    {"id": "password", "label": "Username and password (retiring)", "recommended": False,
     "needs": ["instance_url", "client_id", "client_secret", "username", "password"],
     "hint": f"Salesforce retires this flow for connected apps on {PASSWORD_FLOW_RETIRES}; newer orgs block it and "
             "external client apps do not offer it. Use it only with an existing connected app.",
     "retires": PASSWORD_FLOW_RETIRES},
]
FLOW_IDS = tuple(f["id"] for f in FLOWS)
SECRET_FIELDS = ("client_secret", "password", "security_token", "refresh_token", "private_key")
DEMO_HOST = "mock://demo-org"


AUTHORIZE_PATH = "/services/oauth2/authorize"
DEFAULT_SCOPE = "api refresh_token"


class SalesforceAuthError(RuntimeError):
    """Sign-in failed; the message is safe to show (no secret, no token)."""


@dataclass
class Credentials:
    flow: str = "client_credentials"
    instance_url: str = ""          # the org's My Domain URL, https://<name>.my.salesforce.com
    client_id: str = ""             # the external client app's consumer key
    client_secret: str = ""
    username: str = ""              # jwt_bearer and password: the integration user
    password: str = ""
    security_token: str = ""        # password flow, when the org asks for one
    private_key: str = ""           # jwt_bearer: PEM text (newlines as \n in JSON)
    private_key_file: str = ""      # jwt_bearer, locally: path to the PEM file instead of the text
    refresh_token: str = ""
    audience: str = ""              # jwt_bearer: login.salesforce.com, or test.salesforce.com for a sandbox
    api_version: str = ""           # pins the REST API version; blank uses config, then the org's latest
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Credentials":
        known = {k for k in cls.__dataclass_fields__ if k != "extra"}
        values = {k: str(v).strip() if v is not None else "" for k, v in data.items() if k in known}
        creds = cls(**values, extra={k: v for k, v in data.items() if k not in known})
        creds.instance_url = creds.instance_url.rstrip("/")
        return creds

    @classmethod
    def from_json(cls, text: str) -> "Credentials":
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise SalesforceAuthError("the saved value is not a Salesforce connection (JSON from the Connection "
                                      "form)") from exc
        if not isinstance(data, dict):
            raise SalesforceAuthError("the saved value is not a Salesforce connection (a JSON object)")
        return cls.from_dict(data)

    def to_json(self) -> str:
        data = {k: v for k, v in asdict(self).items() if k != "extra" and v}
        return json.dumps({**data, **self.extra}, separators=(",", ":"))

    @property
    def is_demo(self) -> bool:
        return self.instance_url.startswith("mock://")

    @property
    def sandbox(self) -> bool:
        host = urllib.parse.urlparse(self.instance_url).netloc.lower()
        return ".sandbox." in host or host.startswith("test.")

    def secrets(self) -> list[str]:
        return [v for v in (getattr(self, f) for f in SECRET_FIELDS) if v]

    def public(self) -> dict[str, Any]:
        """What the form may show again: no secret, only whether each one is set."""
        return {"flow": self.flow, "instance_url": self.instance_url, "client_id": _masked(self.client_id),
                "username": self.username, "audience": self.audience, "api_version": self.api_version,
                "private_key_file": self.private_key_file,
                "set": {f: bool(getattr(self, f)) for f in SECRET_FIELDS}}

    def missing(self) -> list[str]:
        """The fields the chosen flow still needs."""
        flow = next((f for f in FLOWS if f["id"] == self.flow), None)
        if flow is None:
            return ["flow"]
        out = []
        for name in flow["needs"]:
            if name == "private_key":
                if not (self.private_key or self.private_key_file):
                    out.append("private key")
            elif not getattr(self, name):
                out.append(name.replace("_", " "))
        return out

    def check(self) -> None:
        if self.flow not in FLOW_IDS:
            raise SalesforceAuthError(f"unknown sign-in flow {self.flow!r}; use one of {', '.join(FLOW_IDS)}")
        todo = self.missing()
        if todo:
            raise SalesforceAuthError(f"the {self.flow} flow still needs: {', '.join(todo)}")
        if not self.is_demo:
            parsed = urllib.parse.urlparse(self.instance_url)
            if parsed.scheme != "https" or not parsed.netloc:
                raise SalesforceAuthError("instance URL must be the org's https My Domain URL, for example "
                                          "https://example.my.salesforce.com")


def _masked(value: str) -> str:
    return f"…{value[-4:]}" if len(value) > 8 else ("set" if value else "")


@dataclass
class Token:
    access_token: str
    instance_url: str
    issued_at: float
    expires_at: float | None = None  # only when Salesforce says (expires_in); otherwise a refused call refreshes
    flow: str = ""

    def stale(self, now: float | None = None, margin: float = 60.0) -> bool:
        return self.expires_at is not None and (now or time.time()) >= self.expires_at - margin


def token_request(creds: Credentials, now: float | None = None) -> tuple[str, dict[str, str]]:
    """The token endpoint URL and form fields for the credentials' flow."""
    creds.check()
    url = creds.instance_url + TOKEN_PATH
    if creds.flow == "client_credentials":
        return url, {"grant_type": "client_credentials", "client_id": creds.client_id,
                     "client_secret": creds.client_secret}
    if creds.flow == "jwt_bearer":
        return url, {"grant_type": JWT_GRANT, "assertion": jwt_assertion(creds, now)}
    if creds.flow == "refresh_token":
        form = {"grant_type": "refresh_token", "client_id": creds.client_id, "refresh_token": creds.refresh_token}
        if creds.client_secret:
            form["client_secret"] = creds.client_secret
        return url, form
    return url, {"grant_type": "password", "client_id": creds.client_id, "client_secret": creds.client_secret,
                 "username": creds.username, "password": creds.password + creds.security_token}


def pkce_pair() -> tuple[str, str]:
    """A PKCE code verifier and its S256 challenge (RFC 7636): 43 to 128 URL-safe characters, then SHA-256."""
    import hashlib
    import secrets

    verifier = secrets.token_urlsafe(64)[:96]
    return verifier, _b64(hashlib.sha256(verifier.encode("ascii")).digest())


def authorize_url(instance_url: str, client_id: str, redirect_uri: str, state: str, code_challenge: str,
                  scope: str = DEFAULT_SCOPE) -> str:
    """The org's login and consent page for the web server flow with PKCE (D111)."""
    query = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
             "code_challenge": code_challenge, "code_challenge_method": "S256", "scope": scope,
             "prompt": "login consent"}
    return f"{instance_url.rstrip('/')}{AUTHORIZE_PATH}?{urllib.parse.urlencode(query)}"


def code_request(instance_url: str, client_id: str, code: str, redirect_uri: str, code_verifier: str,
                 client_secret: str = "") -> tuple[str, dict[str, str]]:
    """The token endpoint URL and form fields that exchange an authorization code for tokens."""
    form = {"grant_type": "authorization_code", "code": code, "client_id": client_id, "redirect_uri": redirect_uri,
            "code_verifier": code_verifier}
    if client_secret:
        form["client_secret"] = client_secret
    return instance_url.rstrip("/") + TOKEN_PATH, form


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def private_key_pem(creds: Credentials) -> bytes:
    if creds.private_key:
        return creds.private_key.replace("\\n", "\n").encode("utf-8")
    path = Path(creds.private_key_file).expanduser()
    try:
        return path.read_bytes()
    except OSError as exc:
        raise SalesforceAuthError(f"cannot read the private key file: {exc.strerror or exc}") from exc


def jwt_assertion(creds: Credentials, now: float | None = None) -> str:
    """A signed RS256 assertion: iss = consumer key, sub = username, aud = login or test URL, exp = now + 3 min.

    Signing uses `cryptography`, a core dependency since D111 (it also encrypts stored secrets)."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding
    except ImportError as exc:
        raise SalesforceAuthError("the JWT bearer flow needs the cryptography package: reinstall PRISM "
                                  "(pip install -e .), or use another sign-in") from exc
    audience = creds.audience or (SANDBOX_AUDIENCE if creds.sandbox else PRODUCTION_AUDIENCE)
    issued = int(now or time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    claims = {"iss": creds.client_id, "sub": creds.username, "aud": audience, "exp": issued + JWT_LIFETIME_SECONDS}
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    try:
        key = serialization.load_pem_private_key(private_key_pem(creds), password=None)
        signature = key.sign(signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())  # type: ignore[union-attr]
    except (ValueError, TypeError) as exc:
        raise SalesforceAuthError("the private key is not an unencrypted RSA key in PEM format") from exc
    return f"{signing_input}.{_b64(signature)}"


ERROR_HINTS = {
    "invalid_client_id": "the consumer key is not known to this org: check the client id and the instance URL",
    "invalid_client": "the consumer secret is wrong, or this flow is not enabled on the app",
    "unsupported_grant_type": "this flow is not enabled on the app or in the org",
    "invalid_grant": "the org refused the sign-in",
    "redirect_uri_mismatch": "the callback URL is not on the external client app: add the exact callback URL shown "
                             "on the form to the app's OAuth settings",
    "access_denied": "access was not allowed in the Salesforce window",
    "OAUTH_APP_BLOCKED": "the app is blocked in this org: ask the Salesforce admin to unblock it",
    "OAUTH_APP_ACCESS_DENIED": "your user is not allowed to use this app: ask the Salesforce admin to add your "
                               "profile or permission set to it",
}


def explain(error: str, description: str, flow: str) -> str:
    """A readable message for a token endpoint error, with what to check for the flow."""
    hint = ERROR_HINTS.get(error, "the org refused the sign-in")
    text = f"{hint} ({error}: {description})" if description else f"{hint} ({error})"
    if flow == "password" and error in ("invalid_grant", "unsupported_grant_type"):
        text += (". The username-password flow is blocked by default in newer orgs and retires on "
                 f"{PASSWORD_FLOW_RETIRES}: use client credentials or JWT bearer")
    elif flow == "client_credentials" and error in ("invalid_grant", "invalid_request"):
        text += ". Check that Client Credentials Flow is enabled on the app with a Run As user, and that the URL is "
        text += "the org's My Domain URL"
    elif flow == "refresh_token" and error == "invalid_grant":
        text += (". The refresh token was revoked or expired: sign in again. Set the app's refresh token policy to "
                 "'valid until revoked' so it does not lapse after an idle period. A user keeps at most 5 sign-ins "
                 "per app, so a sixth (another machine or tool) revokes the oldest; with refresh token rotation on, "
                 "only the newest token works and another copy of this connection stops")
    elif flow == "jwt_bearer" and error == "invalid_grant":
        text += (". Check that the certificate on the app matches the private key, the user is pre-authorized for "
                 "the app (admin approved), and the audience is login or test to match the org")
    return text


def parse_token(body: dict[str, Any], flow: str, now: float | None = None) -> Token:
    now = now or time.time()
    expires = body.get("expires_in")
    try:
        expires_at = now + float(expires) if expires not in (None, "") else None
    except (TypeError, ValueError):
        expires_at = None
    if not body.get("access_token") or not body.get("instance_url"):
        raise SalesforceAuthError("the token endpoint answered without an access token or instance URL")
    return Token(access_token=str(body["access_token"]), instance_url=str(body["instance_url"]).rstrip("/"),
                 issued_at=now, expires_at=expires_at, flow=flow)
