"""Demo sign-in (D47). Not an identity provider and not a security boundary.

The users and their roles come from the `auth` section of config.yaml (or config.example.yaml). Every
demo user signs in with one shared demo password, read from an env var (PRISM_DEMO_PASSWORD by default) and
"prism" when that is not set. A session is a signed cookie: HMAC-SHA256 over the username and expiry,
with a key from PRISM_SESSION_SECRET, or a random key per process (a restart signs everyone out).

The signed-in user's display name is used as the author of spec drafts (lifecycle.approver_name). The API
only refuses unsigned requests when `auth.enforce_api` is true; by default the sign-in gates the UI.
A real deployment swaps this for the organisation's SSO (OIDC) in front of the app.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import yaml

from prism.core.config import Settings

COOKIE = "prism_session"
DEFAULT_PASSWORD = "prism"
DEFAULT_TTL_HOURS = 12
ROLES = {
    "admin": "Platform admin: settings, domains and every object",
    "engineer": "Data engineer: onboard, edit, run and publish specs",
    "steward": "Data steward: review and approve specs",
    "viewer": "Viewer: read-only",
    # Roles from directory groups (D169); see prism.core.access for what each may do on a request.
    "governance_lead": "Data governance lead: the Access page and the groups sent to IS",
    "product_owner": "Product owner: raises requests and accepts their intent",
    "de_lead": "Data engineering technical lead: accepts and approves ingestion, base and master requests",
    "ds_lead": "Data science lead: accepts and approves mart requests",
    "data_scientist": "Data scientist: builds mart models",
}
DEFAULT_USERS = [
    {"username": "admin", "name": "Platform admin", "role": "admin"},
    {"username": "engineer", "name": "Data engineer", "role": "engineer"},
    {"username": "steward", "name": "Data steward", "role": "steward"},
    {"username": "viewer", "name": "Read-only viewer", "role": "viewer"},
]

_process_key = secrets.token_bytes(32)
current_user: ContextVar[dict[str, Any] | None] = ContextVar("prism_current_user", default=None)


class AuthError(ValueError):
    """Wrong username or password; the message is safe to show."""


@dataclass
class AuthConfig:
    enabled: bool
    enforce_api: bool
    users: list[dict[str, str]]
    password_env: str
    session_hours: float

    def password(self) -> str:
        return os.environ.get(self.password_env, "").strip() or DEFAULT_PASSWORD

    def using_default_password(self) -> bool:
        return not os.environ.get(self.password_env, "").strip()


def _raw(settings: Settings) -> dict[str, Any]:
    for name in ("config.yaml", "config.example.yaml"):
        path = settings.root / name
        if path.exists():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            section = raw.get("auth") if isinstance(raw, dict) else None
            return section if isinstance(section, dict) else {}
    return {}


def _directory_users(settings: Settings) -> list[dict[str, str]] | None:
    """With the mock directory as the people source (D169), people sign in with their employee id."""
    from prism.core import access

    if access.source(settings) != "mock":
        return None
    return [{"username": u["id"], "name": u["name"], "role": access.main_role(u["roles"])} for u in access.MOCK_USERS]


def load_config(settings: Settings) -> AuthConfig:
    raw = _raw(settings)
    users = []
    for u in _directory_users(settings) or raw.get("users") or DEFAULT_USERS:
        if not isinstance(u, dict) or not u.get("username"):
            continue
        role = u.get("role") if u.get("role") in ROLES else "viewer"
        users.append({"username": str(u["username"]), "name": str(u.get("name") or u["username"]), "role": role})
    return AuthConfig(
        enabled=bool(raw.get("enabled", True)),
        enforce_api=bool(raw.get("enforce_api", False)),
        users=users,
        password_env=str(raw.get("password_env") or "PRISM_DEMO_PASSWORD"),
        session_hours=float(raw.get("session_hours") or DEFAULT_TTL_HOURS),
    )


def public_config(settings: Settings) -> dict[str, Any]:
    """What the sign-in page shows. The password hint appears only while the built-in demo password is in use."""
    cfg = load_config(settings)
    return {
        "enabled": cfg.enabled,
        "enforce_api": cfg.enforce_api,
        "users": [{**u, "role_description": ROLES[u["role"]]} for u in cfg.users],
        "password_hint": DEFAULT_PASSWORD if cfg.using_default_password() else None,
        "sso": {"available": False, "label": "Single sign-on (SSO)", "message": "Not configured in this environment"},
    }


def _key() -> bytes:
    secret = os.environ.get("PRISM_SESSION_SECRET", "").strip()
    return hashlib.sha256(secret.encode()).digest() if secret else _process_key


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(username: str, hours: float = DEFAULT_TTL_HOURS, now: float | None = None) -> str:
    payload = _b64(json.dumps({"u": username, "exp": int((time.time() if now is None else now) + hours * 3600)}).encode())
    sig = _b64(hmac.new(_key(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def read_token(token: str | None, now: float | None = None) -> str | None:
    """The username in a valid, unexpired token, else None."""
    if not token or "." not in token:
        return None
    payload, sig = token.rsplit(".", 1)
    expected = _b64(hmac.new(_key(), payload.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(_unb64(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("exp", 0) < (time.time() if now is None else now):
        return None
    return data.get("u")


def find_user(settings: Settings, username: str | None) -> dict[str, Any] | None:
    if not username:
        return None
    user = next((u for u in load_config(settings).users if u["username"] == username), None)
    return {**user, "role_description": ROLES[user["role"]]} if user else None


def sign_in(settings: Settings, username: str, password: str) -> tuple[dict[str, Any], str]:
    """Check the demo credentials; returns the user and a session token."""
    cfg = load_config(settings)
    user = find_user(settings, (username or "").strip().lower())
    if user is None or not hmac.compare_digest((password or "").encode(), cfg.password().encode()):
        raise AuthError("Unknown user or wrong password")
    from prism.core import access

    if access.source(settings) == "mock":
        access.mark_seen(settings, user["username"])  # these groups work: they show Active on the Access page
    return user, make_token(user["username"], cfg.session_hours)


def user_from_token(settings: Settings, token: str | None) -> dict[str, Any] | None:
    return find_user(settings, read_token(token))


def actor_name() -> str | None:
    """Display name of the user signed in on the current request, if any."""
    user = current_user.get()
    return user["name"] if user else None
