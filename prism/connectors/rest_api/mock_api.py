"""PRISM's demo REST API: synthetic booking times, no network (D177).

A connection whose address is `mock://demo-api` uses it (Use the demo API on the connection form). One endpoint covers
every paging style and date filter PRISM knows, so any setting can be tried:

    GET or POST /v1/booking-times
      page, per_page      page number          offset, limit     offset
      after, limit        cursor               every answer also has links.next and a Link header
      updated_from, updated_to   last changed   date_from, date_to   booking date
    POST /oauth/token     client id and secret -> a token

Fixed parameter `demo_fault` makes it misbehave, to see what PRISM says: rate_limit, expired_token, server_error,
repeat_cursor, ignore_filter, missing_records, login_page.
"""

from __future__ import annotations

import base64
import copy
import json
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from data.synthetic.booking_times import NEW_FIELD, booking, bookings, iso
from prism.connectors.rest_api.connection import DEMO_URL

RECORDS_PATH = "/v1/booking-times"
DEMO_CONNECTION: dict[str, Any] = {
    "base_url": DEMO_URL, "auth": {"flow": "oauth_client_credentials", "token_url": f"{DEMO_URL}/oauth/token",
                                   "client_id": "demo-client", "client_secret": "demo-client-secret"}}
API_KEY = "demo-api-key"  # the other sign-ins the demo accepts
FIXED_TOKEN = "demo-fixed-token"
BASIC = ("demo-user", "demo-password")
MAX_SIZE = 200
# A command to paste on New object, to see the whole flow without an API of your own.
DEMO_CURL = (f"curl '{DEMO_URL}{RECORDS_PATH}?page=1&per_page=50&updated_from=2026-10-01T00:00:00Z' \\\n"
             f"  -H 'X-Api-Key: {API_KEY}'")


def encode(value: Any) -> str:
    """JSON text that keeps an amount such as 25.50 as 25.50."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k)}: {encode(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(encode(v) for v in value) + "]"
    return str(value) if isinstance(value, Decimal) else json.dumps(value, ensure_ascii=False)


class DemoApi:
    def __init__(self, records: list[dict[str, Any]] | None = None):
        self.records = copy.deepcopy(records if records is not None else bookings())
        self.calls: list[tuple[str, str]] = []  # (method, path and query), for tests
        self._lock = threading.Lock()
        self._tokens: set[str] = set()
        self._issued = 0
        self._failed: set[str] = set()
        self._changes = 0

    # HTTP -----------------------------------------------------------------------------------------------------

    def send(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
             timeout: float) -> tuple[int, dict[str, str], bytes]:
        parsed = urllib.parse.urlparse(url)
        with self._lock:
            self.calls.append((method, parsed.path + (f"?{parsed.query}" if parsed.query else "")))
            if parsed.path == "/oauth/token":
                return self._token(headers, body)
            query = dict(urllib.parse.parse_qsl(parsed.query))
            sent = {k.lower(): v for k, v in headers.items()}
            if not self._allowed(sent, query):
                return self._json(401, {"message": "Sign-in needed"})
            if parsed.path != RECORDS_PATH:
                return self._json(404, {"message": f"No route {parsed.path}"})
            if method == "POST":
                try:
                    query.update({k: str(v) for k, v in json.loads(body or b"{}").items()})
                except ValueError:
                    return self._json(400, {"message": "The body is not JSON"})
            return self._records(query)

    def _json(self, status: int, data: Any, headers: dict[str, str] | None = None
              ) -> tuple[int, dict[str, str], bytes]:
        return status, {"content-type": "application/json", **(headers or {})}, encode(data).encode("utf-8")

    def _token(self, headers: dict[str, str], body: bytes | None) -> tuple[int, dict[str, str], bytes]:
        form = dict(urllib.parse.parse_qsl((body or b"").decode("ascii")))
        client = (form.get("client_id"), form.get("client_secret"))
        basic = headers.get("Authorization", "").removeprefix("Basic ")
        if basic:
            user, _, secret = base64.b64decode(basic).decode().partition(":")
            client = (urllib.parse.unquote(user), urllib.parse.unquote(secret))
        auth = DEMO_CONNECTION["auth"]
        if client != (auth["client_id"], auth["client_secret"]):
            return self._json(401, {"error": "invalid_client", "error_description": "Unknown client id or secret"})
        self._issued += 1
        token = f"demo-access-token-{self._issued:04d}"
        self._tokens.add(token)
        return self._json(200, {"access_token": token, "token_type": "Bearer", "expires_in": 900})

    def _allowed(self, headers: dict[str, str], query: dict[str, str]) -> bool:
        if headers.get("x-api-key") == API_KEY or query.pop("api_key", None) == API_KEY:
            return True
        kind, _, value = headers.get("authorization", "").partition(" ")
        if kind == "Basic":
            return value == base64.b64encode(":".join(BASIC).encode()).decode()
        return kind == "Bearer" and (value in self._tokens or value == FIXED_TOKEN)

    def expire_tokens(self) -> None:
        with self._lock:
            self._tokens.clear()

    def _once(self, fault: str, page: str) -> bool:
        """A fault that happens on the first call for a page and is gone on the next try."""
        key = f"{fault}:{page}"
        if key in self._failed:
            self._failed.discard(key)
            return False
        self._failed.add(key)
        return True

    def _records(self, query: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
        fault = query.get("demo_fault", "")
        place = query.get("page") or query.get("offset") or query.get("after") or "1"
        if fault == "rate_limit" and place not in ("1", "0") and self._once(fault, place):
            return self._json(429, {"message": "Too many calls"}, {"retry-after": "0"})
        if fault == "server_error" and self._once(fault, place):
            return self._json(503, {"message": "Try again"}, {"retry-after": "0"})
        if fault == "expired_token" and place not in ("1", "0") and self._once(fault, place):
            self._tokens.clear()
            return self._json(401, {"message": "The token has ended"})
        if fault == "login_page":
            return 200, {"content-type": "text/html"}, b"<html><body>Please sign in</body></html>"

        rows = sorted(self.records, key=lambda r: (r["updated_at"], r["id"]))
        if fault != "ignore_filter":
            for low, high, field, cut in (("updated_from", "updated_to", "updated_at", 20),
                                          ("date_from", "date_to", "booking_time", 10)):
                if query.get(low):
                    rows = [r for r in rows if r[field][:cut] >= query[low][:cut]]
                if query.get(high):
                    rows = [r for r in rows if r[field][:cut] <= query[high][:cut]]
        try:
            size = min(int(query.get("per_page") or query.get("limit") or 50), MAX_SIZE)
            if "offset" in query:
                start = int(query["offset"])
            elif query.get("after"):
                start = int(base64.urlsafe_b64decode(query["after"]).decode())
            else:
                start = (int(query.get("page") or 1) - 1) * size
        except ValueError:
            return self._json(400, {"message": "page, offset, limit and after must be ones this API gave you"})
        page = rows[max(start, 0):max(start, 0) + max(size, 1)]
        end = start + len(page)
        more = end < len(rows)
        cursor = base64.urlsafe_b64encode(str(end).encode()).decode() if more else None
        if fault == "repeat_cursor" and place != "1":
            cursor = query.get("after")
            page = page[:1] if start % 2 else page
        link = None
        if more:
            keep = {k: v for k, v in query.items() if k not in ("page", "offset", "after")}
            link = f"{DEMO_URL}{RECORDS_PATH}?{urllib.parse.urlencode({**keep, 'after': cursor})}"
        data: dict[str, Any] = {"data": page, "meta": {"total": len(rows), "next_cursor": cursor, "has_more": more},
                                "links": {"next": link}}
        if fault == "missing_records" and place in ("1", "0") and page:
            data["meta"]["total"] = len(rows) + 5
        return self._json(200, data, {"link": f'<{link}>; rel="next"'} if link else None)

    # Changes --------------------------------------------------------------------------------------------------

    def change_records(self, now: datetime | None = None) -> dict[str, Any]:
        """Change three bookings, touch one without a change, add two and mark one deleted, all three minutes ago.
        From then on every new or changed booking also carries a new field, `channel`."""
        import random

        now = (now or datetime.now(timezone.utc)) - timedelta(minutes=3)
        with self._lock:
            self._changes += 1
            n = self._changes
            live = [r for r in self.records if r["status"] != "deleted"]
            at = [(n * 7 + i * 13) % len(live) for i in range(5)]
            chosen = [live[i] for i in dict.fromkeys(at)]
            changed = []
            for r in chosen[:3]:
                r["party_size"] += 1
                r["status"] = "confirmed"
                r[NEW_FIELD] = "phone"
                r["updated_at"] = iso(now)
                changed.append(r["id"])
            chosen[3]["updated_at"] = iso(now)
            chosen[4]["status"] = "deleted"
            chosen[4]["updated_at"] = iso(now)
            added = []
            for _ in range(2):
                r = booking(len(self.records) + 1, now, now + timedelta(days=9), random.Random(n * 100 + len(added)))
                r.update(status="confirmed", updated_at=iso(now), **{NEW_FIELD: "web"})
                self.records.append(r)
                added.append(r["id"])
            return {"changed": changed, "touched": [chosen[3]["id"]], "deleted": [chosen[4]["id"]], "added": added,
                    "new_field": NEW_FIELD}


_demo: DemoApi | None = None
_demo_lock = threading.Lock()


def demo_api() -> DemoApi:
    global _demo
    with _demo_lock:
        if _demo is None:
            _demo = DemoApi()
        return _demo


def reset_demo_api() -> DemoApi:
    global _demo
    with _demo_lock:
        _demo = DemoApi()
        return _demo
