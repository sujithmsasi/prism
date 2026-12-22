"""Onboarding a REST API object (D176, D177): the connection, a pasted curl command, a sample answer, Try it, the draft
and its check list. Everything runs against the demo API."""

import json

import pytest
from fastapi.testclient import TestClient
from rest_helpers import D, OBJ, PATH, SOURCE, SYS, add_system, draft, onboard

from prism.api.app import create_app
from prism.connectors.rest_api.client import forget_tokens
from prism.connectors.rest_api.mock_api import API_KEY, demo_api, reset_demo_api
from prism.core import ai_draft, catalog, job_bundle, lifecycle, llm, rest_curl, rest_pull, rest_source, source_types
from prism.core.repo_link import DomainRepo
from prism.core.spec import looks_secret

URL = "https://api.example.com/v1/bookings"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(rest_source, "_sleep", lambda s: None)
    monkeypatch.setattr(rest_pull, "_sleep", lambda s: None)
    forget_tokens()
    reset_demo_api()
    yield
    forget_tokens()
    reset_demo_api()


@pytest.fixture
def api(settings):
    add_system(settings)
    return settings


def by_id(answer):
    return {s["id"]: s for s in answer["settings"]}


# curl -------------------------------------------------------------------------------------------------------

def test_a_curl_command_fills_in_the_form_and_its_key_is_hidden():
    r = rest_curl.read(f"""curl -X GET '{URL}?status=open&page=1&pageSize=50&updatedSince=2026-01-01T00:00:00Z' \\
        -H 'X-Api-Key: s3cret-key' -H 'Accept: application/json' -H 'X-Tenant: north'""")
    assert r.request == {"method": "GET", "path": "/v1/bookings", "params": {"status": "open"},
                         "headers": {"X-Tenant": "north"}}
    assert r.paging == {"style": "page_number", "param": "page", "size_param": "pageSize", "size": 50}
    assert r.window == {"kind": "changed_since", "from_param": "updatedSince", "to_param": None, "format": "iso_utc"}
    assert r.connection.base_url == "https://api.example.com" and r.connection.auth["value"] == "s3cret-key"
    assert "s3cret-key" not in r.clean and "[secret]" in r.clean


@pytest.mark.parametrize("command, flow", [
    (f"curl -u svc:pa55word {URL}", "basic"),
    (f"curl --user=svc:pa55word {URL}", "basic"),
    (f"curl {URL} -H 'Authorization: Basic c3ZjOnBhNTV3b3Jk'", "basic"),
    (f"curl {URL} -H 'authorization: bearer pa55word'", "bearer_token"),
    (f"curl {URL} -H 'Authorization: pa55word'", "api_key"),
    (f"curl '{URL}?api_key=pa55word&limit=10'", "api_key"),
    (f"curl {URL}", "none"),
])
def test_each_sign_in_is_recognised_and_never_shown(command, flow):
    r = rest_curl.read(command)
    assert r.connection.flow == flow
    assert "pa55word" not in r.clean and "c3ZjOnBhNTV3b3Jk" not in r.clean
    assert "pa55word" not in json.dumps([r.request, r.notes])


def test_a_post_body_becomes_flat_parameters():
    r = rest_curl.read(f"""curl {URL}/search -d '{{"filter": {{"dateFrom": "2026-01-01", "dateTo": "2026-01-31"}},
        "offset": 0, "limit": 200, "sites": ["A"]}}'""")
    assert r.request["method"] == "POST" and r.request["params"] == {}
    assert r.paging == {"style": "offset", "param": "offset", "size_param": "limit", "size": 200}
    assert r.window == {"kind": "date_range", "from_param": "filter.dateFrom", "to_param": "filter.dateTo",
                        "format": "date"}
    assert any("sites" in n for n in r.notes)


@pytest.mark.parametrize("text, said", [
    ("", "paste the curl command first"), ("wget https://x.example.com", "does not look like a curl"),
    (f"curl '{URL}", "quote in this command is not closed"), (f"curl -b 'sid=1' {URL}", "browser cookie"),
    (f"curl {URL} -H 'Cookie: sid=1'", "browser cookie"), (f"curl -X DELETE {URL}", "changes data"),
    ("curl http://api.example.com/x", "must start with https"), (f"curl {URL} {URL}", "more than one address"),
])
def test_a_command_prism_cannot_use_says_why(text, said):
    with pytest.raises(rest_curl.CurlError, match=said):
        rest_curl.read(text)


def test_a_curl_for_another_server_does_not_replace_a_real_connection(api):
    rest_source.save_connection(api, D, SYS, {"base_url": "https://one.example.com",
                                              "auth": {"flow": "bearer_token", "token": "keep-me"}})
    r = rest_source.from_curl(api, D, SYS, f"curl {URL} -H 'X-Api-Key: other'")
    assert r["connection_saved"] is False and any("PRISM kept it" in n for n in r["notes"])
    assert r["connection"]["details"]["base_url"] == "https://one.example.com"


# Connection -------------------------------------------------------------------------------------------------

def test_a_blank_secret_keeps_the_saved_one_only_for_the_same_server(api):
    key = {"flow": "api_key", "name": "X-Api-Key", "value": "saved-key"}
    rest_source.save_connection(api, D, SYS, {"base_url": "https://one.example.com", "auth": key})
    blank = {"flow": "api_key", "name": "X-Key"}
    view = rest_source.save_connection(api, D, SYS, {"base_url": "https://one.example.com", "auth": blank}, 120)
    assert view["details"]["auth"]["name"] == "X-Key" and view["details"]["set"]["value"]
    assert view["requests_per_minute"] == 120 and "saved-key" not in json.dumps(view)
    with pytest.raises(rest_source.RestSourceError, match="needs the key"):
        rest_source.save_connection(api, D, SYS, {"base_url": "https://two.example.com", "auth": blank})
    with pytest.raises(rest_source.RestSourceError, match="1 to 6000"):
        rest_source.save_connection(api, D, SYS, None, 0)


def test_test_connection_says_what_happened(api):
    assert rest_source.test_connection(api, D, SYS) == {"ok": True, "message": "The token address gave PRISM a token"}
    assert rest_source.test_connection(api, D, SYS, path=PATH)["ok"]
    bad = rest_source.test_connection(api, D, SYS, {"base_url": "mock://demo-api", "auth": {
        "flow": "bearer_token", "token": "wrong"}}, PATH)
    assert bad["ok"] is False and "refused the sign-in" in bad["message"]


# Sample -----------------------------------------------------------------------------------------------------

def test_a_sample_answer_shows_the_records_fields_key_paging_and_deletes(api):
    body = {"result": {"items": [
        {"ref": f"R{i}", "when": "2026-05-01T10:00:00", "deleted": i == 3, "amount": 10.50, "modified_at":
         f"2026-05-0{i + 1}T10:00:00Z", "tags": ["a"]} for i in range(5)], "totalCount": 12,
        "paging": {"next": "https://api.example.com/x?p=2"}}}
    r = rest_source.from_sample(api, D, SYS, [json.dumps(body)], {"request": {"path": "/v2/stays"}})
    src = r["source"]
    assert src["response"] == {"records_path": "$.result.items", "total_path": "$.result.totalCount"}
    assert src["paging"] == {"style": "next_link", "next_path": "$.result.paging.next"}
    assert src["deletes"] == "flag" and src["deleted_when"] == {"path": "$.deleted", "equals": "true"}
    assert r["profile"]["candidate_key"] == ["$.ref"] and r["object"] == "bookings_stays"
    types = {c["header"]: c["type"] for c in r["profile"]["columns"]}
    assert types["$.amount"] == "decimal(18,2)" and types["$.when"] == "timestamp" and types["$.tags"] == "string"
    known = by_id(r)
    assert known["paging"]["status"] == "sample" and known["date_filter"]["status"] == "unknown"
    assert known["time_zone"]["status"] == "unknown" and known["date_filter"]["question"] in r["questions"]
    assert r["calls"] == 0 and demo_api().calls == []


@pytest.mark.parametrize("text, said", [("", "paste a sample"), ('{"data": [', "not complete JSON"),
                                        ('{"data": []}', "no records in it")])
def test_a_sample_that_cannot_be_used_says_why(api, text, said):
    with pytest.raises(rest_source.RestSourceError, match=said):
        rest_source.from_sample(api, D, SYS, [text])


# Try it -----------------------------------------------------------------------------------------------------

def test_one_try_it_after_a_curl_command_checks_every_setting(api):
    read = rest_source.from_curl(
        api, D, SYS, f"curl 'mock://demo-api{PATH}?page=1&per_page=50&updated_from=2026-12-01T00:00:00Z' "
                     f"-H 'X-Api-Key: {API_KEY}'")
    assert read["source"]["recheck"] == {"every": "weekly", "days": 30}  # page numbers can skip a moved record
    r = rest_source.try_it(api, D, SYS, read["source"])
    known = by_id(r)
    assert r["ok"] and [known[k]["status"] for k in rest_source.MUST_CHECK] == ["checked"] * 4
    assert r["source"]["response"]["records_path"] == "$.data" and r["source"]["watermark_column"] == "updated_at"
    assert r["calls"] <= 6


def test_try_it_finds_a_filter_the_api_ignores_and_a_wrong_key(api):
    ignored = {**SOURCE, "request": {"path": PATH, "params": {"demo_fault": "ignore_filter"}}}
    known = by_id(rest_source.try_it(api, D, SYS, ignored, ["status"]))
    assert known["date_filter"]["status"] == "failed" and "outside that range" in known["date_filter"]["note"]
    assert known["key"]["status"] == "failed" and "more than one record" in known["key"]["note"]
    assert known["paging"]["status"] == "checked"


def test_try_it_says_when_paging_does_not_move(api):
    stuck = {**SOURCE, "paging": {"style": "page_number", "param": "pagina", "size_param": "per_page", "size": 50}}
    known = by_id(rest_source.try_it(api, D, SYS, stuck))
    assert known["paging"]["status"] == "failed" and "same records" in known["paging"]["note"]


def test_try_it_with_a_refused_sign_in_or_a_wrong_path_is_an_answer_not_an_error(api):
    rest_source.save_connection(api, D, SYS, {"base_url": "mock://demo-api", "auth": {
        "flow": "bearer_token", "token": "ended"}})
    r = rest_source.try_it(api, D, SYS, SOURCE)
    assert r["ok"] is False and by_id(r)["sign_in"]["status"] == "failed" and "fixed token may have ended" in r["message"]
    rest_source.use_demo(api, D, SYS)
    r = rest_source.try_it(api, D, SYS, {**SOURCE, "request": {"path": "/v9/nothing"}})
    assert r["ok"] is False and "nothing at /v9/nothing" in r["message"]


def test_a_cursor_without_its_parameter_is_asked_for_not_guessed(api):
    r = rest_source.try_it(api, D, SYS, {"request": {"path": PATH}})
    assert r["source"]["paging"] == {"style": "next_link", "next_path": "$.links.next"}
    assert by_id(r)["paging"]["status"] == "checked"
    body = {"data": [{"id": i} for i in range(5)], "meta": {"nextToken": "abc"}}
    r = rest_source.from_sample(api, D, SYS, [json.dumps(body)], {"request": {"path": PATH}})
    assert r["source"]["paging"] == {"style": "cursor", "next_path": "$.meta.nextToken"}
    assert by_id(r)["paging"]["status"] == "unknown"
    again = rest_source.from_sample(api, D, SYS, [json.dumps(body)], r["source"])
    assert "does not know which parameter" in by_id(again)["paging"]["note"]


# Draft ------------------------------------------------------------------------------------------------------

def test_the_draft_asks_a_person_to_tick_only_what_try_it_did_not_prove(api):
    d = catalog.get_draft(api, draft(api)["id"])
    assert d["valid"] and d["review"] is None
    changed = {**d["spec"], "source": {**d["spec"]["source"], "paging": {"style": "page_number", "param": "p"}}}
    d = catalog.save_draft(api, d["id"], changed)
    assert [i["id"] for i in d["review"]] == ["rest_paging"]
    assert d["review"][0]["text"].startswith("This setting or the connection changed after Try it.")
    with pytest.raises(catalog.lifecycle.LifecycleError, match="Still open: Paging"):
        catalog.approve_draft(api, d["id"])
    catalog.approve_draft(api, d["id"], checked=["rest_paging"])


def test_a_draft_from_a_sample_alone_asks_for_everything(api):
    sample = json.dumps({"data": demo_api().records[:5]}, default=str)
    r = rest_source.from_sample(api, D, SYS, [sample], {"request": {"path": PATH}})
    d = rest_source.draft_object(api, D, SYS, OBJ, r["source"], r["sample_id"])
    review = catalog.get_draft(api, d["id"])["review"]
    assert [i["id"] for i in review] == [f"rest_{k}" for k in rest_source.MUST_CHECK]
    assert "Every run reads everything" in review[-1]["text"]


def test_the_ai_never_sees_the_text_of_a_list_and_a_rename_is_followed(api, monkeypatch):
    seen = {}

    def answer(cfg, profile, rows, base, **more):
        seen.update(profile=json.dumps(profile, default=str), rows=json.dumps(rows, default=str))
        spec = json.loads(json.dumps(base))
        for c in spec["columns"]:
            if c["name"] == "updated_at":
                c["name"] = "last_changed_ts"
        merged = ai_draft.merge_proposal({"columns": spec["columns"]}, base,
                                         [c["source"] for c in base["columns"]])
        return {"spec": merged, "drafter": "ai"}

    for r in demo_api().records:
        r["slots"][0]["email"] = "hidden.person@example.com"
    monkeypatch.setattr(ai_draft, "draft_with_ai", answer)
    monkeypatch.setattr(llm, "load_llm_settings", lambda s: None)
    r = rest_source.try_it(api, D, SYS, SOURCE)
    d = rest_source.draft_object(api, D, SYS, OBJ, {**r["source"], **SOURCE}, r["sample_id"], use_ai=True,
                                 lists={"$.slots": "text"})
    assert "hidden.person" not in seen["rows"] + seen["profile"] and "a list, kept as JSON text" in seen["rows"]
    assert d["spec"]["source"]["watermark_column"] == "last_changed_ts"
    slots = next(c for c in d["spec"]["columns"] if c["source"] == "$.slots")
    assert slots["classification"] == next(c for c in d["spec"]["columns"] if c["source"] == "$.guest.email"
                                           )["classification"]

    lifecycle.discard_draft(api, d["id"])  # with a table of its own, the AI is not told of the list at all
    d = rest_source.draft_object(api, D, SYS, OBJ, {**r["source"], **SOURCE}, r["sample_id"], use_ai=True)
    assert "slots" not in seen["rows"] + seen["profile"]
    [table] = d["spec"]["child_tables"]
    assert {c["name"]: bool(c.get("classification")) for c in table["columns"]}["email"]


# Its own source type ----------------------------------------------------------------------------------------

def test_rest_api_is_a_source_type_of_its_own_and_runs_here(settings):
    kinds = {t["id"]: t for t in source_types.SOURCE_TYPES}
    assert kinds["rest_api"]["label"] == "REST API" and kinds["rest_api"]["runs"]


def test_a_rest_api_object_cannot_be_published_to_the_domain_repository_yet(api):
    spec = onboard(api)
    bundle = job_bundle.render(api, spec, DomainRepo(repo="o/r"))
    assert bundle.adapter == "rest_pull" and not any(f.kind == "infra" for f in bundle.files)
    assert any("cannot be published yet. It needs LUMEN 0.8.0" in w for w in bundle.warnings)
    other = job_bundle.render(api, spec, DomainRepo(repo="o/r"), adapter="glue_spark")
    assert other.blocked and any("cannot read a REST API" in w for w in other.warnings)


# API --------------------------------------------------------------------------------------------------------

def test_the_whole_flow_over_the_api(settings):
    client = TestClient(create_app(settings), client=("127.0.0.1", 5000))
    source_types.add_system(settings, D, SYS, "rest_api")
    base = f"/api/domains/{D}/systems/{SYS}/rest"
    assert client.get(f"{base}/connection").json()["configured"] is False
    assert client.post(f"{base}/try", json={"source": SOURCE}).status_code == 400
    assert client.post(f"{base}/connection/demo").json()["is_demo"]
    assert client.post(f"{base}/connection/test", json={}).json()["ok"]
    assert client.post(f"{base}/curl", json={"text": "wget"}).status_code == 400
    tried = client.post(f"{base}/try", json={"source": SOURCE}).json()
    made = client.post(f"{base}/draft", json={"object": OBJ, "source": tried["source"],
                                              "sample_id": tried["sample_id"], "key": ["id"]}).json()
    client.post(f"/api/drafts/{made['id']}/approve", json={}).raise_for_status()
    client.post(f"/api/drafts/{made['id']}/publish").raise_for_status()
    options = client.get(f"/api/objects/{D}/{OBJ}/run-options").json()
    assert any(o["value"] == "pull_range" and o["range"] for o in options)
    ran = client.post(f"/api/objects/{D}/{OBJ}/runs", json={"sample": "pull"})
    assert ran.status_code == 200 and ran.json()["results"][0]["status"] == "succeeded"
    detail = client.get(f"/api/objects/{D}/{OBJ}").json()
    assert "demo-client-secret" not in json.dumps(detail)
    away = TestClient(create_app(settings), client=("10.0.0.9", 5000))
    assert away.put(f"{base}/connection", json={"details": None}).status_code == 403


# What a wrong or careless answer must never do --------------------------------------------------------------

@pytest.mark.parametrize("name, secret", [
    ("x-functions-key", True), ("X-App-Key", True), ("authToken", True), ("X-Auth", True), ("sessionid", True),
    ("authkey", True), ("key", True), ("sig", True), ("clientSecret", True), ("X-Site", False), ("author", False),
    ("page_token", False), ("nextPageToken", False), ("sort_key", False), ("monkey", False), ("status", False),
])
def test_names_that_carry_a_key(name, secret):
    assert looks_secret(name) is secret


@pytest.mark.parametrize("command", [
    f"curl '{URL}?api_key=ab/cd+SECRET1&site=N'", f"curl '{URL}?api_key=ab%2fcd%3dSECRET1'",
    f"curl {URL} -H 'x-functions-key: abSECRET1'", f"curl {URL} -d '{{\"q\": {{\"authToken\": \"abSECRET1\"}}}}'",
    f"curl -u svc:abSECRET1 {URL}",
])
def test_a_key_is_hidden_however_it_is_written(command):
    r = rest_curl.read(command)
    assert "SECRET1" not in r.clean + json.dumps([r.request, r.paging, r.window, r.notes])
    assert rest_curl.read(r.clean).hidden


def test_reading_the_cleaned_command_again_keeps_the_saved_key(api):
    rest_source.save_connection(api, D, SYS, None)
    first = rest_source.from_curl(api, D, SYS, f"curl '{URL}?site=N' -H 'X-Api-Key: real-key-123'")
    again = rest_source.from_curl(api, D, SYS, first["clean"].replace("site=N", "site=S"))
    assert again["connection_saved"] is False and again["source"]["request"]["params"] == {"site": "S"}
    assert rest_source.saved_connection(api, rest_source.rest_system(api, D, SYS)).auth["value"] == "real-key-123"
    rest_source.save_connection(api, D, SYS, None)
    with pytest.raises(rest_source.RestSourceError, match="Paste the command again with its real key"):
        rest_source.from_curl(api, D, SYS, first["clean"])


def test_the_demo_command_can_be_read_twice(api):
    from prism.connectors.rest_api.mock_api import DEMO_CURL

    first = rest_source.from_curl(api, D, SYS, DEMO_CURL)  # the demo connection has another sign-in, which stays
    again = rest_source.from_curl(api, D, SYS, first["clean"])
    assert again["source"] == first["source"] and not again["connection_saved"]
    assert "kept the sign-in" in " ".join(again["notes"])


def test_a_new_key_keeps_the_address_and_certificate_file(api):
    base = "https://api.example.com/api/v2"
    rest_source.save_connection(api, D, SYS, {"base_url": base, "ca_bundle": "/certs/ca.pem", "auth": {
        "flow": "api_key", "name": "X-Api-Key", "value": "old"}})
    out = rest_source.from_curl(api, D, SYS, f"curl {base}/bookings -H 'X-Api-Key: new-key-123'")
    saved = rest_source.saved_connection(api, rest_source.rest_system(api, D, SYS))
    assert (saved.base_url, saved.ca_bundle, saved.auth["value"]) == (base, "/certs/ca.pem", "new-key-123")
    assert out["source"]["request"]["path"] == "/bookings"


def test_a_count_of_this_page_is_not_taken_as_the_total(api):
    records = [{"id": str(i)} for i in range(50)]
    assert rest_source.paging_hints({"count": 50, "data": records}, "$.data")["total_path"] is None
    assert rest_source.paging_hints({"count": 180, "data": records}, "$.data")["total_path"] == "$.count"


def test_a_changed_connection_or_time_zone_needs_a_new_check(api):
    d = draft(api)
    assert catalog.get_draft(api, d["id"])["review"] is None
    spec = catalog.get_draft(api, d["id"])["spec"]
    catalog.save_draft(api, d["id"], {**spec, "source": {**spec["source"], "time_zone": "Asia/Kolkata"}})
    assert [i["id"] for i in catalog.get_draft(api, d["id"])["review"]] == ["rest_date_filter"]
    catalog.save_draft(api, d["id"], spec)
    rest_source.save_connection(api, D, SYS, {"base_url": "https://other.example.net", "auth": {
        "flow": "bearer_token", "token": "wrong"}})
    items = catalog.get_draft(api, d["id"])["review"]
    assert [i["id"] for i in items] == ["rest_sign_in", "rest_paging", "rest_key", "rest_date_filter"]
    assert all(i["changed"] for i in items)


def test_a_failed_try_it_takes_back_the_old_checks(api):
    good = rest_source.try_it(api, D, SYS, SOURCE)
    bad = rest_source.try_it(api, D, SYS, {**SOURCE, "response": {"records_path": "$.wrong"}},
                             sample_id=good["sample_id"])
    assert [(s["id"], s["status"]) for s in bad["settings"]] == [("records", "failed")]
    d = rest_source.draft_object(api, D, SYS, OBJ, good["source"], good["sample_id"])
    assert len(catalog.get_draft(api, d["id"])["review"]) == 4


def test_every_setting_survives_the_spec_file(api):
    from prism.core.spec import ObjectSpec
    from prism.core.spec_io import dump_object_spec, parse_object_spec

    spec = catalog.get_draft(api, draft(api)["id"])["spec"]
    spec["source"].update(
        request={"method": "POST", "path": PATH, "params": {"all": True, "limit": 5, "code": "007"},
                 "headers": {"X-Site": "north"}},
        paging={"style": "cursor", "param": "after", "next_header": "X-Next", "more_path": "$.more", "size_param": "n",
                "size": 50},
        window={"kind": "date_range", "from_param": "from", "to_param": "to", "format": "%d/%m/%Y", "days_back": 3,
                "days_ahead": 90, "date_column": "booking_time"},
        recheck=None, time_zone="Asia/Kolkata", initial_from="2026-01-01")
    spec = ObjectSpec.model_validate(spec)
    assert parse_object_spec(dump_object_spec(spec)).source == spec.source
