"""The app log (D89): file, ring buffer, request ids, tracebacks, masked secrets, level from Settings or env."""

import io
import json
import logging
import urllib.error

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import app_log, navigation, run_log
from prism.core.github_client import GitHubClient, GitHubError

log = logging.getLogger("prism.test")


@pytest.fixture
def logged(settings):
    app_log.setup(settings, console=False)
    return settings


def lines(**kw):
    return app_log.tail(**kw)["lines"]


def file_entries(settings):
    path = app_log.log_file(settings)
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


# Masking ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text, hidden", [
    ("token ghp_" + "a" * 36, "ghp_"),
    ("github_pat_" + "b" * 40, "github_pat_"),
    ("Authorization: Bearer abcdefghijklmnop", "abcdefghijklmnop"),
    ("key sk-ant-api03-zzzzzzzzzz", "sk-ant-"),
    ("AKIAABCDEFGHIJKLMNOP in config", "AKIAABCDEFGHIJKLMNOP"),
    ("mssql://svc_user:Sup3rS3cret@db.example/x", "Sup3rS3cret"),
    ("jdbc url ...;password=hunter22;encrypt=true", "hunter22"),
    ('{"api_key": "abcd1234efgh"}', "abcd1234efgh"),
])
def test_redact_masks_secret_shapes(text, hidden):
    out = app_log.redact(text)
    assert hidden not in out and "***" in out


def test_redact_masks_key_value_secrets_when_an_env_secret_is_a_common_word(monkeypatch):
    """Seen on a Windows laptop: an env var such as X_PASSWORD=password was masked first, which hid the key
    `password=` and left its value in the log."""
    monkeypatch.setenv("PRISM_TEST_PASSWORD", "password")
    out = app_log.redact("jdbc url ...;password=hunter22;encrypt=true")
    assert "hunter22" not in out and "***" in out


def test_redact_masks_registered_and_env_secrets(monkeypatch):
    app_log.register_secret("plain-looking-value-123")
    monkeypatch.setenv("SOME_SERVICE_PASSWORD", "correct-horse-battery")
    out = app_log.redact("a plain-looking-value-123 and correct-horse-battery")
    assert out == "a *** and ***"


def test_token_never_reaches_the_log_even_in_a_traceback(logged):
    try:
        raise RuntimeError("calling with " + "gh" + "p_" + "x" * 36)  # split so the source line holds no token
    except RuntimeError:
        log.exception("boom")
    entry = lines()[-1]
    assert entry["level"] == "ERROR" and "x" * 36 not in entry["exc"] and "RuntimeError" in entry["exc"]
    assert "x" * 36 not in app_log.log_file(logged).read_text(encoding="utf-8")


# File, ring and tail ---------------------------------------------------------------------------------------

def test_records_go_to_the_file_as_json_and_to_the_ring(logged):
    log.info("hello %s", "world")
    log.debug("hidden at INFO")
    entry = file_entries(logged)[-1]
    assert entry["message"] == "hello world" and entry["level"] == "INFO" and entry["logger"] == "prism.test"
    assert entry["time"].endswith("+00:00")  # UTC
    assert [x["message"] for x in lines()] == ["hello world"]
    assert app_log.log_file(logged).parent == logged.root / "logs"  # PRISM_LOG_DIR from conftest


def test_tail_filters_and_cursor(logged):
    log.info("first")
    log.warning("second")
    token = app_log.request_id.set("req-1")
    log.error("third from a request")
    app_log.request_id.reset(token)
    assert [x["message"] for x in lines(level="WARNING")] == ["second", "third from a request"]
    assert [x["message"] for x in lines(text="THIRD")] == ["third from a request"]
    assert [x["request_id"] for x in lines(request="req-1")] == ["req-1"]
    first = app_log.tail()
    log.info("fourth")
    after = app_log.tail(after=first["next"])
    assert [x["message"] for x in after["lines"]] == ["fourth"]
    restarted = app_log.tail(after=first["next"] + 1000)
    assert restarted["reset"] and len(restarted["lines"]) == 4


def test_restart_loads_the_end_of_the_file(logged):
    log.error("before the restart")
    app_log.setup(logged, console=False)
    assert any(x["message"] == "before the restart" for x in lines())


def test_rotation_keeps_writing_when_windows_refuses_the_rename(logged, monkeypatch):
    handler = app_log._state["file"]
    handler.maxBytes = 200

    def locked(self):
        raise PermissionError("[WinError 32] The process cannot access the file")

    monkeypatch.setattr(app_log.logging.handlers.RotatingFileHandler, "doRollover", locked)
    for i in range(10):
        log.info("line %d with some padding to pass the size limit", i)
    assert file_entries(logged)[-1]["message"].startswith("line 9")
    assert handler._retry_after > 0


def test_run_log_lines_reach_the_app_log(logged):
    run_log.log("Run now: x.y on the local engine")
    run_log.log("stage 3 done", "spark")
    assert [x["message"] for x in lines(logger="prism.run")] == ["Run now: x.y on the local engine"]  # spark at DEBUG


# Level --------------------------------------------------------------------------------------------------------

def test_level_from_settings_page_applies_now_and_persists(logged):
    view = app_log.set_level(logged, "debug")
    assert view["level"] == "DEBUG" and view["source"] == "settings.local.yaml"
    assert "level: DEBUG" in (logged.root / "settings.local.yaml").read_text()
    log.debug("now visible")
    assert lines()[-1]["message"] == "now visible"
    assert app_log.set_level(logged, None)["source"] == "config.yaml"
    with pytest.raises(app_log.LoggingSettingsError):
        app_log.set_level(logged, "LOUD")


def test_env_var_wins_and_locks(logged, monkeypatch):
    monkeypatch.setenv(app_log.LEVEL_ENV, "warn")
    view = app_log.view(logged)
    assert view["level"] == "WARNING" and view["locked"] and view["source"] == "env:PRISM_LOG_LEVEL"
    with pytest.raises(app_log.LoggingSettingsError, match="PRISM_LOG_LEVEL"):
        app_log.set_level(logged, "DEBUG")


# GitHub calls ---------------------------------------------------------------------------------------------

def test_failed_github_call_is_logged_with_permission_headers_not_the_token(logged, monkeypatch):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found",
                                     {"X-Accepted-GitHub-Permissions": "contents=write", "X-GitHub-Request-Id": "AB:12"},
                                     io.BytesIO(b'{"message": "Not Found"}'))

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    gh = GitHubClient("github_pat_" + "q" * 40)
    with pytest.raises(GitHubError):
        gh.create_branch("o/fin", "b", "sha")
    entry = lines(logger="prism.github")[-1]
    assert entry["level"] == "WARNING" and "POST /repos/o/fin/git/refs -> 404" in entry["message"]
    assert "contents=write" in entry["message"] and "AB:12" in entry["message"]
    assert "github_pat_" not in app_log.log_file(logged).read_text(encoding="utf-8")


# API ----------------------------------------------------------------------------------------------------------

@pytest.fixture
def client(logged, tmp_path):
    return TestClient(create_app(logged, web_dist=tmp_path / "no-dist"))


def test_requests_get_an_id_and_are_logged(client):
    res = client.get("/api/domains", headers={"X-Request-ID": "abc-123"})
    assert res.status_code == 200 and res.headers["X-Request-ID"] == "abc-123"
    entry = next(x for x in lines(logger="prism.http") if x["request_id"] == "abc-123")
    assert entry["message"].startswith("GET /api/domains -> 200")
    assert len(client.get("/api/domains", headers={"X-Request-ID": "bad id!"}).headers["X-Request-ID"]) == 12


def test_unhandled_error_is_logged_with_traceback_and_answered_with_the_id(client, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("search index missing")

    monkeypatch.setattr(navigation, "search", broken)
    res = client.get("/api/search?q=x")
    assert res.status_code == 500
    body = res.json()
    assert "RuntimeError: search index missing" in body["detail"] and body["request_id"] == res.headers["X-Request-ID"]
    failed = [x for x in lines(request=body["request_id"]) if x["exc"]]
    assert failed and "broken" in failed[0]["exc"] and "Traceback" in failed[0]["exc"]


def test_refused_request_logs_the_core_error_behind_it(client):
    res = client.get("/api/objects/finance_accounting/does_not_exist")
    assert res.status_code == 404 and res.json()["request_id"]
    entry = next(x for x in lines(request=res.json()["request_id"]) if "refused" in x["message"])
    assert entry["exc"] and "NotFound" in entry["exc"]


def test_logs_endpoint_settings_and_browser_errors(client):
    client.post("/api/logs/client", json={"message": "TypeError: x is undefined", "detail": "at App.tsx:10",
                                          "url": "http://localhost/#/logs"})
    out = client.get("/api/logs", params={"level": "ERROR", "logger": "prism.web"}).json()
    assert out["active"] and out["server_level"] == "INFO"
    assert "Browser: TypeError: x is undefined at http://localhost/#/logs" in out["lines"][-1]["message"]
    view = client.get("/api/settings/logging").json()
    assert view["level"] == "INFO" and view["file"].endswith("prism.log") and view["levels"][0] == "DEBUG"
    saved = client.put("/api/settings/logging", json={"level": "DEBUG"})
    assert saved.status_code == 200 and saved.json()["level"] == "DEBUG"
    assert client.put("/api/settings/logging", json={"level": "nope"}).status_code == 422
    download = client.get("/api/logs/download")
    assert download.status_code == 200 and "Browser: TypeError" in download.text


def test_browser_errors_are_rate_limited(logged):
    app_log._client_times.clear()
    results = [app_log.client_event("ERROR", f"e{i}") for i in range(35)]
    assert results.count(True) == 30
    app_log._client_times.clear()
