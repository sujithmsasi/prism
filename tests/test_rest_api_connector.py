"""The REST API connector (D176, D177): the connection, sign-in, trying again, staying on one server, and every way
of paging. Nothing here uses the network."""

from datetime import date, datetime, timezone
from http import client

import pytest
from rest_helpers import PATH, Server, session

from prism.connectors import http
from prism.connectors.rest_api import Connection, ConnectionInvalid, RestApiError, RestSession, SignInRefused
from prism.connectors.rest_api.client import forget_tokens, retry_after
from prism.connectors.rest_api.mock_api import API_KEY, BASIC, DEMO_CONNECTION, FIXED_TOKEN, DemoApi
from prism.connectors.rest_api.pages import fetch_pages, link_next, nested, window_value
from prism.core.spec import RestApiSource

OK = (200, {}, {"data": []})


@pytest.fixture(autouse=True)
def _tokens():
    forget_tokens()
    yield
    forget_tokens()


# Connection -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("details, said", [
    ({"base_url": ""}, "give the API address"),
    ({"base_url": "http://api.example.com"}, "must start with https"),
    ({"base_url": "ftp://api.example.com"}, "must be a web address"),
    ({"base_url": "https://user:pw@api.example.com"}, "take the user name and password out"),
    ({"base_url": "https://api.example.com?key=1"}, "has a [?] or #"),
    ({"base_url": "mock://other"}, "not PRISM's demo API"),
    ({"base_url": "https://api.example.com", "auth": {"flow": "api_key", "name": "X-Api-Key"}}, "needs the key"),
    ({"base_url": "https://api.example.com", "auth": {"flow": "api_key", "name": "Cookie", "value": "a"}},
     "browser cookie"),
    ({"base_url": "https://api.example.com", "auth": {"flow": "bearer_token", "token": "a\nb"}}, "line break"),
    ({"base_url": "https://api.example.com", "auth": {"flow": "magic"}}, "not a sign-in PRISM knows"),
])
def test_a_connection_that_is_not_complete_or_safe_is_refused(details, said):
    with pytest.raises(ConnectionInvalid, match=said):
        Connection.from_dict(details).check()


def test_plain_http_is_fine_on_this_machine_and_the_public_view_has_no_secret():
    assert Connection.from_dict({"base_url": "http://localhost:9000/"}).check().base_url == "http://localhost:9000"
    c = Connection.from_dict(DEMO_CONNECTION).check()
    assert "demo-client-secret" not in str(c.public())
    assert c.public()["set"]["client_secret"] is True
    assert Connection.from_json(c.to_json()).check() == c


# Sign-in ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("auth", [
    DEMO_CONNECTION["auth"], {**DEMO_CONNECTION["auth"], "client_auth": "body"},
    {"flow": "api_key", "name": "X-Api-Key", "value": API_KEY},
    {"flow": "api_key", "name": "api_key", "value": API_KEY, "in": "query"},
    {"flow": "bearer_token", "token": FIXED_TOKEN},
    {"flow": "basic", "username": BASIC[0], "password": BASIC[1]},
])
def test_every_sign_in_works_against_the_demo_api(auth):
    s = RestSession(Connection.from_dict({"base_url": "mock://demo-api", "auth": auth}), DemoApi())
    answer = s.call("GET", s.url_for(PATH))
    assert answer.status == 200 and API_KEY not in answer.url


def test_a_token_is_reused_and_renewed_once_when_the_api_refuses_it():
    api = DemoApi()
    s = RestSession(Connection.from_dict(DEMO_CONNECTION), api)
    s.call("GET", s.url_for(PATH))
    s.call("GET", s.url_for(PATH))
    assert sum(p == "/oauth/token" for _, p in api.calls) == 1
    api.expire_tokens()
    s.call("GET", s.url_for(PATH))
    assert sum(p == "/oauth/token" for _, p in api.calls) == 2


def test_a_refused_sign_in_is_said_plainly_and_only_tried_as_often_as_it_helps():
    server = Server((401, {}, {"message": "bad key"}))
    s, waits = session(server, {"flow": "api_key", "name": "X-Api-Key", "value": "k"})
    with pytest.raises(SignInRefused, match="refused the sign-in .status 401.. It said: bad key"):
        s.call("GET", s.url_for("/x"))
    assert len(server.sent) == 1 and waits == []
    bad = {**DEMO_CONNECTION, "auth": {**DEMO_CONNECTION["auth"], "client_secret": "wrong"}}
    with pytest.raises(SignInRefused, match="refused the client id and secret"):
        RestSession(Connection.from_dict(bad), DemoApi()).token()


# Trying again -----------------------------------------------------------------------------------------------

def test_a_busy_api_is_given_the_time_it_asks_for():
    server = Server((429, {"retry-after": "7"}, {}), (503, {"retry-after": "3"}, {}), OK)
    s, waits = session(server)
    assert s.call("GET", s.url_for("/x")).status == 200
    assert waits == [7.0, 3.0] and s.calls == 3


def test_server_errors_and_dropped_connections_wait_longer_each_time_then_fail():
    server = Server((500, {}, {}), http.Unreachable("api.example.com did not answer"), OK)
    s, waits = session(server)
    s.call("GET", s.url_for("/x"))
    assert 1 <= waits[0] < 2 <= waits[1] < 3
    server = Server((502, {}, {}))
    s, waits = session(server)
    with pytest.raises(RestApiError, match="an error of its own at /x .status 502"):
        s.call("GET", s.url_for("/x"))
    assert len(server.sent) == 5 and len(waits) == 4


def test_a_wait_that_is_too_long_ends_the_run():
    s, waits = session(Server((429, {"retry-after": "3600"}, {})))
    with pytest.raises(RestApiError, match="wait 3,600 seconds"):
        s.call("GET", s.url_for("/x"))
    assert waits == []


@pytest.mark.parametrize("status, said", [(400, "Check the parameters"), (403, "Ask its team for access"),
                                          (404, "nothing at /x"), (418, "with status 418")])
def test_other_refusals_fail_at_once(status, said):
    server = Server((status, {}, {"error": {"message": "why"}}))
    s, _ = session(server)
    with pytest.raises(RestApiError, match=said) as exc:
        s.call("GET", s.url_for("/x"))
    assert len(server.sent) == 1 and exc.value.status == status and "why" in str(exc.value)


def test_retry_after_can_be_a_date():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    assert retry_after("Tue, 01 Dec 2026 12:00:30 GMT", now) == 30
    assert retry_after("soon") is None


def test_calls_are_spaced_to_the_limit():
    now = [0.0]
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    conn = Connection.from_dict({"base_url": "https://api.example.com"})
    s = RestSession(conn, Server(OK), sleep=sleep, clock=lambda: now[0], requests_per_minute=30)
    for _ in range(3):
        s.call("GET", s.url_for("/x"))
    assert waits == [2.0, 2.0]


# Staying on one server --------------------------------------------------------------------------------------

def test_the_sign_in_never_leaves_the_server():
    key = {"flow": "api_key", "name": "X-Api-Key", "value": "k"}
    server = Server((302, {"location": "https://evil.example.net/x"}, {}))
    s, _ = session(server, key)
    with pytest.raises(RestApiError, match="another server .evil.example.net"):
        s.call("GET", s.url_for("/x"))
    assert len(server.sent) == 1
    s, _ = session(Server((302, {"location": "/y"}, {}), OK), key)
    assert s.call("GET", s.url_for("/x")).url == "https://api.example.com/y"
    link = Server((200, {}, {"data": [{"id": 1}], "next": "https://evil.example.net/p2"}))
    s, _ = session(link, key)
    with pytest.raises(RestApiError, match="another server"):
        list(fetch_pages(s, source(paging={"style": "next_link", "next_path": "$.next"})))
    assert len(link.sent) == 1


# Paging -----------------------------------------------------------------------------------------------------

def source(**changes):
    data = {"system": "s", "request": {"path": PATH}, "response": {"records_path": "$.data"}}
    return RestApiSource.model_validate({**data, **changes})


def demo():
    api = DemoApi()
    return RestSession(Connection.from_dict(DEMO_CONNECTION), api), api


SIZE = {"size_param": "per_page", "size": 100}
STYLES = [
    {"style": "page_number", "param": "page", **SIZE},
    {"style": "page_number", "param": "page", "more_path": "$.meta.has_more", **SIZE},
    {"style": "offset", "param": "offset", "size_param": "limit", "size": 100},
    {"style": "cursor", "param": "after", "next_path": "$.meta.next_cursor", "size_param": "limit", "size": 100},
    {"style": "next_link", "next_path": "$.links.next", **SIZE},
    {"style": "link_header", **SIZE},
]


@pytest.mark.parametrize("paging", STYLES, ids=lambda p: p["style"])
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_every_way_of_paging_reads_every_record_once(paging, method):
    s, api = demo()
    src = source(paging=paging, request={"path": PATH, "method": method})
    ids = [r["id"] for page in fetch_pages(s, src) for r in page.records]
    assert len(ids) == len(set(ids)) == len(api.records)


def test_the_window_is_sent_on_every_page_and_a_post_body_is_nested():
    s, api = demo()
    window = {"updated_from": "2026-10-10T00:00:00Z", "updated_to": "2026-10-20T00:00:00Z"}
    pages = list(fetch_pages(s, source(paging={"style": "page_number", "param": "page", "size_param": "per_page",
                                               "size": 20}), window))
    assert all("2026-10-10" <= r["updated_at"] <= "2026-10-20T00:00:00Z" for p in pages for r in p.records)
    assert all("updated_from" in p for m, p in api.calls if m == "GET")
    assert nested({"filter.from": 1, "filter.to": 2, "page": 1}) == {"filter": {"from": 1, "to": 2}, "page": 1}


def test_an_api_that_does_not_move_on_is_stopped():
    s, _ = session(Server((200, {}, {"data": [{"id": 1}]})))
    with pytest.raises(RestApiError, match="page 2 has the same records as page 1"):
        list(fetch_pages(s, source(paging={"style": "page_number", "param": "page"})))
    s, _ = demo()
    with pytest.raises(RestApiError, match="same cursor twice|same records"):
        list(fetch_pages(s, source(paging=STYLES[3], request={"path": PATH, "params": {
            "demo_fault": "repeat_cursor"}})))
    s, _ = demo()
    with pytest.raises(RestApiError, match="passed 2 pages"):
        list(fetch_pages(s, source(paging=STYLES[0]), max_pages=2))


@pytest.mark.parametrize("fault", ["rate_limit", "server_error", "expired_token"])
def test_a_fault_in_the_middle_does_not_lose_or_repeat_a_record(fault):
    api = DemoApi()
    s = RestSession(Connection.from_dict(DEMO_CONNECTION), api, sleep=lambda n: None)
    src = source(paging=STYLES[0], request={"path": PATH, "params": {"demo_fault": fault}})
    assert sum(len(p.records) for p in fetch_pages(s, src)) == len(api.records)


def test_a_web_page_and_a_wrong_records_path_are_explained():
    s, _ = demo()
    with pytest.raises(RestApiError, match="not JSON. It sent a web page"):
        list(fetch_pages(s, source(request={"path": PATH, "params": {"demo_fault": "login_page"}})))
    s, _ = demo()
    with pytest.raises(RestApiError, match=r"has no \$.items.*It has \$.data, \$.meta"):
        list(fetch_pages(s, source(response={"records_path": "$.items"})))


def test_link_header_and_window_values():
    assert link_next('<https://a/x?p=1>; rel="prev", <https://a/x?p=3>; rel="next"') == "https://a/x?p=3"
    assert link_next(None) is None
    day = date(2026, 6, 1)
    assert window_value(day, "date") == "2026-06-01"
    assert window_value(day, "iso_utc", "Asia/Kolkata") == "2026-05-31T18:30:00Z"
    assert window_value(day, "epoch_seconds") == 1780272000
    assert window_value(datetime(2026, 6, 1, 1, tzinfo=timezone.utc), "%d/%m/%Y", "America/New_York") == "31/05/2026"


# Totals, pages past the end, links and dropped answers -------------------------------------------------------

PAGED = {"style": "page_number", "param": "page"}
TOTAL = {"records_path": "$.data", "total_path": "$.count"}


def _page(first, count, total):
    return (200, {}, {"count": total, "data": [{"id": i} for i in range(first, first + count)]})


def test_a_total_that_counts_one_page_only_does_not_end_the_pull():
    s, _ = session(Server(_page(0, 50, 50), _page(50, 50, 50), _page(100, 20, 20), _page(0, 0, 0)))
    pages = list(fetch_pages(s, source(paging=PAGED, response=TOTAL)))
    assert sum(len(p.records) for p in pages) == 120


@pytest.mark.parametrize("past_the_end", [_page(0, 0, 50), _page(0, 50, 50), (404, {}, {"message": "no such page"})])
def test_one_page_with_everything_ends_quietly(past_the_end):
    s, _ = session(Server(_page(0, 50, 50), past_the_end))
    assert sum(len(p.records) for p in fetch_pages(s, source(paging=PAGED, response=TOTAL))) == 50


def test_a_real_total_saves_the_last_call():
    server = Server(_page(0, 50, 80), _page(50, 30, 80))
    s, _ = session(server)
    assert len(list(fetch_pages(s, source(paging=PAGED, response=TOTAL)))) == 2 and len(server.sent) == 2


def test_a_next_link_with_spaces_is_sent_safely():
    server = Server((200, {}, {"data": [{"id": 1}], "next": "/x?from=2026-01-01 00:00:00&q=a%20b&page=2"}),
                    (200, {}, {"data": [{"id": 2}], "next": None}))
    s, _ = session(server, {"flow": "api_key", "name": "api_key", "value": "SUPERSECRET", "in": "query"})
    assert len(list(fetch_pages(s, source(paging={"style": "next_link", "next_path": "$.next"})))) == 2
    assert server.sent[1][1].startswith("https://api.example.com/x?from=2026-01-01%2000:00:00&q=a%20b&page=2")


@pytest.mark.parametrize("error", [client.InvalidURL("bad '/x?api_key=SUPERSECRET'"), client.IncompleteRead(b"SUPER")])
def test_an_answer_cut_short_is_no_answer_and_shows_no_address(monkeypatch, error):
    def broken(*_a, **_k):
        raise error

    monkeypatch.setattr(http.urllib.request, "urlopen", broken)
    with pytest.raises(http.Unreachable) as said:
        http.send("GET", "https://api.example.com/x?api_key=SUPERSECRET", {}, None, 5)
    assert "SUPER" not in str(said.value) and "api.example.com" in str(said.value)
