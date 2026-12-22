"""Page after page of records from one request (D176).

A short page does not end a pull, because some APIs filter a page after cutting it. The pull fails, and nothing is
loaded, when a page or a cursor comes back twice, or when it passes max_pages. The caller compares the number of
records with the total the API gave (rest_pull).
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from prism.connectors.rest_api.client import Answer, RestApiError, RestSession
from prism.core import json_path
from prism.core.spec import RestApiSource

MAX_PAGES = 10_000


@dataclass
class Page:
    number: int
    body: bytes       # as the API sent it
    records: list[Any]
    total: int | None  # how many records the API says there are
    path: str


def window_value(moment: datetime | date, fmt: str, zone: str = "UTC") -> str | int:
    """A window edge the way the API reads it. A plain date is the start of that day in the spec's time zone."""
    if not isinstance(moment, datetime):
        if fmt == "date":
            return moment.isoformat()
        moment = datetime.combine(moment, time.min, tzinfo=ZoneInfo(zone))
    if fmt == "iso_utc":
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if fmt == "epoch_seconds":
        return int(moment.timestamp())
    if fmt == "epoch_millis":
        return int(moment.timestamp() * 1000)
    local = moment.astimezone(ZoneInfo(zone))
    return local.date().isoformat() if fmt == "date" else local.strftime(fmt)


def nested(params: dict[str, Any]) -> dict[str, Any]:
    """A POST body from flat names: filter.from becomes {"filter": {"from": ...}}."""
    out: dict[str, Any] = {}
    for name, value in params.items():
        at = out
        *parents, leaf = name.split(".")
        for p in parents:
            at = at.setdefault(p, {})
        at[leaf] = value
    return out


def _query(params: dict[str, Any]) -> str:
    return urllib.parse.urlencode({k: ("true" if v else "false") if isinstance(v, bool) else v
                                   for k, v in params.items()})


def parse_body(answer: Answer, path: str) -> Any:
    try:
        return json_path.loads(answer.body)
    except (ValueError, UnicodeDecodeError) as exc:
        kind = answer.headers.get("content-type", "").split(";")[0]
        looks = " It sent a web page, which is often a sign-in or error page." \
            if "html" in kind or answer.body.lstrip()[:1] == b"<" else ""
        raise RestApiError(f"the API answered {path} with something that is not JSON.{looks}", 200) from exc


def find_records(body: Any, records_path: str) -> list[Any]:
    """The list of records at the path. One object counts as one record, and null as none. Raises RestApiError."""
    found = json_path.get(body, records_path)
    if found is json_path.MISSING:
        names = ", ".join(json_path.format_path((k,)) for k in list(body)[:8]) if isinstance(body, dict) else ""
        raise RestApiError(f"the answer has no {records_path}, where the list of records should be."
                           + (f" It has {names}" if names else ""), 200)
    if found is None:
        return []
    records = [found] if isinstance(found, dict) else found
    if not isinstance(records, list) or any(not isinstance(r, dict) for r in records):
        raise RestApiError(f"{records_path} is not a list of records", 200)
    return records


def _number(value: Any) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _more(value: Any) -> bool | None:
    if value is json_path.MISSING or value is None:
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in ("", "false", "no", "n", "0")


def link_next(header: str | None) -> str | None:
    """The rel="next" address of a Link header (RFC 8288)."""
    for part in re.findall(r"<([^>]*)>([^<]*)", header or ""):
        rel = re.search(r";\s*rel\s*=\s*(?:\"([^\"]*)\"|([^\s;,]+))", part[1], re.I)
        if rel and "next" in (rel.group(1) or rel.group(2) or "").lower().split():
            return part[0]
    return None


def fetch_pages(session: RestSession, source: RestApiSource, window: dict[str, Any] | None = None, *,
                max_pages: int = MAX_PAGES) -> Iterator[Page]:
    """Every page of the request, in order. window holds the date filter's parameters with their values."""
    req, paging = source.request, source.paging
    base = {**req.params, **(window or {})}
    if paging.size_param and paging.size:
        base[paging.size_param] = paging.size
    style = paging.style
    position: Any = paging.first_page if style == "page_number" else 0 if style == "offset" else None
    url = session.url_for(req.path)
    link: str | None = None
    seen_pages: dict[str, int] = {}
    seen_cursors: set[str] = set()
    read = 0
    total_reached = False  # on page 1 already
    for number in range(1, max_pages + 1):
        params = dict(base)
        if position is not None:
            params[paging.param or ""] = position
        looking = number == 2 and total_reached
        try:
            if link is not None:  # the API's own link carries every parameter
                answer = session.call("GET", link, req.headers)
            elif req.method == "POST":
                answer = session.call("POST", url, req.headers, json.dumps(nested(params)).encode("utf-8"))
            else:
                answer = session.call("GET", url + (f"?{_query(params)}" if params else ""), req.headers)
        except RestApiError as exc:
            if looking and exc.status in (400, 404, 416, 422):
                return  # the API has no page 2
            raise
        body = parse_body(answer, req.path)
        records = find_records(body, source.response.records_path)
        total = _number(json_path.get(body, source.response.total_path)) if source.response.total_path else None
        if records:
            digest = hashlib.sha256(json_path.dumps(records).encode("utf-8")).hexdigest()
            if digest in seen_pages and looking:
                return  # asked for a page past the end, the API sent the only page again
            if digest in seen_pages:
                raise RestApiError(f"page {number} has the same records as page {seen_pages[digest]}, so the API "
                                   "does not move on. Check the paging settings")
            seen_pages[digest] = number
        read += len(records)
        yield Page(number, answer.body, records, total, req.path)

        if style == "none":
            return
        if style in ("page_number", "offset"):
            more = _more(json_path.get(body, paging.more_path)) if paging.more_path else None
            if not records or more is False:
                return
            if total is not None and number == 1 and read >= total:
                total_reached = True  # one page has them all, or the total counts this page only: page 2 tells
            elif total is not None and not total_reached and read >= total:
                return
            position += 1 if style == "page_number" else (paging.size or len(records))
            continue
        if paging.more_path and _more(json_path.get(body, paging.more_path)) is False:
            return
        if style == "cursor":
            value = (answer.headers.get(paging.next_header.lower()) if paging.next_header
                     else json_path.to_text(json_path.get(body, paging.next_path or "$")))
            if not value:
                return
            if value in seen_cursors:
                raise RestApiError(f"the API gave the same cursor twice, on page {number}. Check the paging settings")
            seen_cursors.add(value)
            position = value
            continue
        found = (link_next(answer.headers.get("link")) if style == "link_header"
                 else json_path.to_text(json_path.get(body, paging.next_path or "$")))
        if not found:
            return
        link = urllib.parse.urljoin(answer.url, found)
        if link in seen_cursors:
            raise RestApiError(f"the API gave the same next link twice, on page {number}. Check the paging settings")
        seen_cursors.add(link)
    raise RestApiError(f"the pull passed {max_pages:,} pages and stopped. Check the paging settings, or ask for more "
                       "records on a page")
