"""One action at a time on a request, and the page can see it (D172).

A page that was left and opened again while the agent worked showed the old state with its buttons on. A second
click then waited for the first action and ran on a state nobody had seen; for "Send queued changes" it failed with
"The note is empty". The request now says what PRISM is doing on it, and a second action is refused at once.
"""

import threading

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import change_requests as cr
from prism.core import llm
from tests.test_requests import _to_review_on_card_transaction

D = "finance_accounting"
TEXT = "I need the settled amount per merchant per day for the reconciliation team"


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


@pytest.fixture
def slow_turn(monkeypatch):
    """Once armed, the agent's capture turn waits until the test lets it finish, as a long build does."""
    started, release = threading.Event(), threading.Event()
    real = cr._agent_turn

    def turn(*args, **kwargs):
        started.set()
        assert release.wait(10), "the test never let the agent finish"
        return real(*args, **kwargs)

    def arm():
        monkeypatch.setattr(cr, "_agent_turn", turn)
        return started, release

    return arm


def _in_background(fn, *args, **kwargs):
    out: dict = {}

    def target():
        try:
            out["value"] = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - the test reads it back
            out["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, out


def test_the_request_shows_what_prism_is_doing_and_refuses_a_second_action(settings, slow_turn):
    req = cr.create_request(settings, D, TEXT, "originator")
    assert req.get("working") is None
    started, release = slow_turn()
    thread, out = _in_background(cr.send_message, settings, D, req["id"], "Per day in UTC, please.", "originator")
    try:
        assert started.wait(10)
        seen = cr.get_request(settings, D, req["id"])  # what the page gets when it is opened again
        assert seen["working"]["action"] == "send_message" and seen["working"]["by"] == "originator"
        assert seen["working"]["label"] and seen["working"]["since"]
        with pytest.raises(cr.RequestError, match="still working on this request"):
            cr.send_message(settings, D, req["id"], "And by merchant.", "steward")
        with pytest.raises(cr.RequestError, match="started by originator"):
            cr.delete_request(settings, D, req["id"], "originator")
    finally:
        release.set()
        thread.join(10)
    assert "error" not in out, out.get("error")
    assert out["value"]["working"] is None  # the action's own answer is the state after the work
    after = cr.get_request(settings, D, req["id"])
    assert after["working"] is None
    assert [m["text"] for m in after["messages"] if m["role"] == "person"][-1] == "Per day in UTC, please."
    cr.send_message(settings, D, req["id"], "And by merchant.", "steward")  # free again once the work is done


def test_a_failed_action_frees_the_request(settings, monkeypatch):
    req = cr.create_request(settings, D, TEXT, "originator")

    def boom(*_args, **_kwargs):
        raise RuntimeError("agent fell over")

    monkeypatch.setattr(cr, "_agent_turn", boom)
    with pytest.raises(RuntimeError):
        cr.send_message(settings, D, req["id"], "Per day in UTC, please.", "originator")
    assert cr.working_on(D, req["id"]) is None


def test_other_requests_are_not_marked_busy(settings, slow_turn):
    one = cr.create_request(settings, D, TEXT, "originator")
    two = cr.create_request(settings, D, "Daily refunds per merchant", "originator")
    started, release = slow_turn()
    thread, _out = _in_background(cr.send_message, settings, D, one["id"], "Per day in UTC, please.", "originator")
    try:
        assert started.wait(10)
        assert cr.get_request(settings, D, two["id"])["working"] is None
    finally:
        release.set()
        thread.join(10)


def test_the_api_shows_the_work_and_says_why_a_second_click_is_refused(settings, client, slow_turn):
    req = cr.create_request(settings, D, TEXT, "originator")
    base = f"/api/domains/{D}/requests/{req['id']}"
    started, release = slow_turn()
    thread, _out = _in_background(cr.send_message, settings, D, req["id"], "Per day in UTC, please.", "originator")
    try:
        assert started.wait(10)
        assert client.get(base).json()["working"]["action"] == "send_message"
        r = client.post(f"{base}/messages", json={"text": "again"})
        assert r.status_code == 409 and "still working on this request" in r.json()["detail"]
    finally:
        release.set()
        thread.join(10)
    assert client.get(base).json()["working"] is None


def test_sending_queued_changes_twice_says_they_were_already_sent(settings):
    req = _to_review_on_card_transaction(settings)
    flag = next(f for f in req["flags"] if f["stage"] == "review")
    cr.resolve_flag(settings, D, req["id"], flag["id"], "drop pan_token", "steward", change=True)
    req = cr.send_back(settings, D, req["id"], "", "steward")  # the first click: the queued change goes to Build
    assert req["stage"] == "build"
    with pytest.raises(cr.RequestError, match="nothing to send") as caught:
        cr.send_back(settings, D, req["id"], "", "steward")  # a second click from a page that showed the old state
    assert "already done" in str(caught.value)
