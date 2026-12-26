"""Work items from Jira and Confluence for requests (D134).

The request agent reads a linked Jira story and Confluence pages as sources. In production PRISM is an MCP
client of the organisation's Jira and Confluence MCP servers and calls only their read tools (D85). Until a
server URL and sign-in are set, `mode: mock` answers from synthetic stories and pages shipped here, through
the same functions, so the request flow can be built and tested end to end.

Settings live in the gitignored settings.local.yaml under `work_items:`; no token is ever stored there, only
the name of the environment variable that holds it.
"""

from __future__ import annotations

import re
from typing import Any

from prism.core import settings_store
from prism.core.config import Settings

SERVICES = ("jira", "confluence")
MODES = ("mock", "mcp")
AUTHS = ("oauth", "token")
URL = re.compile(r"^https://[A-Za-z0-9.-]+(:\d{2,5})?(/[A-Za-z0-9._~/-]*)?$")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,80}$")
STORY_KEY = re.compile(r"^[A-Z][A-Z0-9]{1,9}-\d{1,7}$")
DEFAULTS: dict[str, Any] = {"mode": "mock", "server_url": None, "auth": "oauth", "token_env": None}

# Synthetic stories and pages: no real tickets, people or systems.
MOCK_STORIES: list[dict[str, Any]] = [
    {"key": "FIN-101", "summary": "Daily settled totals per merchant",
     "status": "Ready for refinement", "type": "Story", "reporter": "finance analyst",
     "description": "As a finance analyst I need the settled amount per merchant per day, in each currency, so "
                    "that I can reconcile payouts against the bank statement every morning.",
     "acceptance_criteria": ["One row per merchant, settlement date and currency.",
                             "Totals match the settlement detail rows for the same day.",
                             "Available by 06:00 UTC for the previous day."],
     "pages": ["CONF-2001"]},
    {"key": "FIN-102", "summary": "Card transactions with masked card token for disputes",
     "status": "To do", "type": "Story", "reporter": "disputes analyst",
     "description": "As a disputes analyst I want every card transaction joined to its card token, never the "
                    "full card number, so that I can find the transactions behind a chargeback.",
     "acceptance_criteria": ["One row per transaction.", "The full card number never appears.",
                             "Transactions without a card token still appear, with a blank token."],
     "pages": ["CONF-2002"]},
    {"key": "FIN-103", "summary": "Monthly fee summary per merchant",
     "status": "To do", "type": "Story", "reporter": "finance controller",
     "description": "As a finance controller I want the fees we were charged per merchant per month, split by "
                    "fee type, for the month-end report.",
     "acceptance_criteria": ["One row per merchant, month and fee type.",
                             "Fees are decimal amounts in the settlement currency."],
     "pages": ["CONF-2001"]},
]
MOCK_PAGES: list[dict[str, Any]] = [
    {"id": "CONF-2001", "title": "Settlement reporting glossary", "space": "Finance data",
     "body": "Settlement date: the date the payment provider settled the batch, in UTC.\n"
             "Merchant: the merchant account that received the payment.\n"
             "Fees: commission, markup, scheme fees and interchange, reported per settled row.\n"
             "Reconciliation compares settled totals per merchant and day with the bank statement."},
    {"id": "CONF-2002", "title": "Card data handling rules", "space": "Finance data",
     "body": "Full card numbers are never stored outside the vault. Reports use the card token.\n"
             "Masked values keep the last four digits only. Dispute reports may show the token."},
]


class WorkItemsError(ValueError):
    """A setting or lookup that cannot be done; the message is safe to show."""


class WorkItemsUnavailable(RuntimeError):
    """The configured server cannot be reached from this build; the message says what to do."""


def _stored(settings: Settings) -> dict[str, Any]:
    raw = settings_store._read_local(settings).get("work_items") or {}
    return raw if isinstance(raw, dict) else {}


def config(settings: Settings, service: str) -> dict[str, Any]:
    if service not in SERVICES:
        raise WorkItemsError(f"unknown service {service!r}")
    stored = _stored(settings).get(service) or {}
    return {**DEFAULTS, **{k: v for k, v in stored.items() if k in DEFAULTS}}


def view(settings: Settings) -> dict[str, Any]:
    out: dict[str, Any] = {"editable": settings_store.ui_editable(settings)}
    for service in SERVICES:
        cfg = config(settings, service)
        out[service] = {**cfg, "token_set": bool(cfg["token_env"] and _env(settings, cfg["token_env"]))}
    return out


def _env(settings: Settings, name: str) -> str | None:
    import os

    return os.environ.get(name) or settings_store._env_file_value(settings, name)


def _validate(service: str, values: dict[str, Any]) -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    for key, value in values.items():
        if key not in DEFAULTS:
            raise WorkItemsError(f"{service}: unknown setting {key!r}")
        cfg[key] = value.strip() if isinstance(value, str) else value
    if cfg["mode"] not in MODES:
        raise WorkItemsError(f"{service}: mode must be one of {', '.join(MODES)}")
    if cfg["auth"] not in AUTHS:
        raise WorkItemsError(f"{service}: sign-in must be one of {', '.join(AUTHS)}")
    if cfg["server_url"] in ("", None):
        cfg["server_url"] = None
    elif not URL.match(str(cfg["server_url"])):
        raise WorkItemsError(f"{service}: the MCP server URL must start with https:// and have no user or query")
    if cfg["token_env"] in ("", None):
        cfg["token_env"] = None
    elif not ENV_NAME.match(str(cfg["token_env"])):
        raise WorkItemsError(f"{service}: the token variable must be an environment variable name, for example JIRA_MCP_TOKEN")
    if cfg["mode"] == "mcp" and not cfg["server_url"]:
        raise WorkItemsError(f"{service}: an MCP server URL is needed when the mode is MCP server")
    if cfg["mode"] == "mcp" and cfg["auth"] == "token" and not cfg["token_env"]:
        raise WorkItemsError(f"{service}: name the environment variable that holds the token")
    return cfg


def save(settings: Settings, values: dict[str, Any]) -> dict[str, Any]:
    if not settings_store.ui_editable(settings):
        raise settings_store.SettingsLocked("Settings are read-only here (settings.ui_editable is false).")
    data = settings_store._read_local(settings)
    current = data.get("work_items") if isinstance(data.get("work_items"), dict) else {}
    for service in SERVICES:
        if service in values:
            if not isinstance(values[service], dict):
                raise WorkItemsError(f"{service}: expected an object")
            current[service] = _validate(service, values[service])
    data["work_items"] = current
    settings_store._write_local(settings, data)
    return view(settings)


def _need_mock(settings: Settings, service: str) -> None:
    cfg = config(settings, service)
    if cfg["mode"] == "mcp":
        name = "Jira" if service == "jira" else "Confluence"
        raise WorkItemsUnavailable(
            f"{name} is set to the MCP server at {cfg['server_url']}, but this build of PRISM has no MCP client yet. "
            f"Switch {name} to Mock in Settings > Jira and Confluence to keep working with synthetic items.")


def _provenance(service: str) -> dict[str, str]:
    return {"service": service, "server": "mock", "tool": "get_issue" if service == "jira" else "get_page"}


def search_stories(settings: Settings, query: str = "") -> list[dict[str, Any]]:
    _need_mock(settings, "jira")
    q = query.strip().lower()
    hits = [s for s in MOCK_STORIES if not q or q in s["key"].lower() or q in s["summary"].lower()
            or q in s["description"].lower()]
    return [{"key": s["key"], "summary": s["summary"], "status": s["status"]} for s in hits]


def fetch_story(settings: Settings, key: str) -> dict[str, Any]:
    key = key.strip().upper()
    if not STORY_KEY.match(key):
        raise WorkItemsError(f"{key!r} is not a Jira key such as FIN-101")
    _need_mock(settings, "jira")
    for story in MOCK_STORIES:
        if story["key"] == key:
            return {**story, "source": _provenance("jira")}
    raise WorkItemsError(f"Jira story {key} was not found")


def fetch_page(settings: Settings, ref: str) -> dict[str, Any]:
    ref = ref.strip()
    _need_mock(settings, "confluence")
    for page in MOCK_PAGES:
        if ref in (page["id"], page["title"]):
            return {**page, "source": _provenance("confluence")}
    raise WorkItemsError(f"Confluence page {ref!r} was not found")


def story_text(story: dict[str, Any]) -> str:
    lines = [f"{story['key']}: {story['summary']}", "", story["description"], "", "Acceptance criteria:"]
    lines += [f"- {c}" for c in story.get("acceptance_criteria") or []]
    return "\n".join(lines)


def test_connection(settings: Settings, service: str) -> dict[str, Any]:
    cfg = config(settings, service)
    if cfg["mode"] == "mock":
        count = len(MOCK_STORIES) if service == "jira" else len(MOCK_PAGES)
        kind = "stories" if service == "jira" else "pages"
        return {"ok": True, "mode": "mock", "message": f"Mock server answers with {count} synthetic {kind}."}
    try:
        _need_mock(settings, service)
    except WorkItemsUnavailable as exc:
        return {"ok": False, "mode": "mcp", "message": str(exc)}
    return {"ok": True, "mode": cfg["mode"], "message": ""}  # pragma: no cover - mcp client not built
