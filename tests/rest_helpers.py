"""Shared pieces of the REST API tests (D177): a domain with a source system on the demo API, and a fake server."""

from __future__ import annotations

import json

from prism.connectors.rest_api import Connection, RestSession
from prism.core import catalog, rest_source, source_types

D = "finance_accounting"
SYS = "bookings"
OBJ = "bookings_booking_times"
PATH = "/v1/booking-times"

SOURCE = {
    "request": {"method": "GET", "path": PATH},
    "response": {"records_path": "$.data", "total_path": "$.meta.total"},
    "paging": {"style": "page_number", "param": "page", "size_param": "per_page", "size": 100},
    "extract": "incremental",
    "window": {"kind": "changed_since", "from_param": "updated_from", "to_param": "updated_to"},
    "watermark_column": "updated_at",
    "initial_from": "2026-10-01",
    "deletes": "flag",
    "deleted_when": {"path": "$.status", "equals": "deleted"},
}


def add_system(settings, system=SYS):
    source_types.add_system(settings, D, system, "rest_api")
    rest_source.use_demo(settings, D, system)


def draft(settings, lists=None, **changes):
    """Lists stay text in one column unless a test says otherwise."""
    lists = lists or {"*": "text"}
    source = {**SOURCE, **changes}
    source = {k: v for k, v in source.items() if v is not None}
    tried = rest_source.try_it(settings, D, SYS, source)
    return rest_source.draft_object(settings, D, SYS, OBJ, {**tried["source"], **source}, tried["sample_id"],
                                    lists=lists)


def onboard(settings, lists=None, **changes):
    """A published object on the demo API."""
    d = catalog.get_draft(settings, draft(settings, lists, **changes)["id"])
    assert d["valid"], d["errors"]
    catalog.approve_draft(settings, d["id"], checked=[i["id"] for i in d["review"] or []])
    catalog.publish_draft(settings, d["id"])
    return catalog.load_object(settings, D, OBJ)


class Server:
    """Answers from a list, one a call; an exception in the list is raised."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sent = []

    def send(self, method, url, headers, body, timeout):
        self.sent.append((method, url, headers, body))
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        status, out, content = answer
        return status, out, content if isinstance(content, bytes) else json.dumps(content).encode()


def session(server, auth=None, **more):
    waits = []
    conn = Connection.from_dict({"base_url": "https://api.example.com", "auth": auth or {"flow": "none"}})
    s = RestSession(conn, server, sleep=waits.append, requests_per_minute=6000, clock=lambda: 0.0, **more)
    s._gap = 0.0
    return s, waits
