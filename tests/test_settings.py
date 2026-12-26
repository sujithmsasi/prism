import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import aws_profiles, llm, settings_store

AWS_CONFIG = """[default]
region = us-east-1

[profile demo-sso]
sso_session = demo
sso_account_id = 111122223333
sso_role_name = DataEngineer
region = eu-west-1

[profile legacy-sso]
sso_start_url = https://example-portal.invalid/start
sso_region = eu-west-1
sso_account_id = 444455556666
sso_role_name = Reader

[sso-session demo]
sso_start_url = https://example-portal.invalid/start
sso_region = eu-west-1
"""


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "PRISM_LLM_PROVIDER", "PRISM_LLM_MODEL", "PRISM_LLM_REGION",
                "PRISM_AWS_PROFILE"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def aws_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".aws" / "sso" / "cache").mkdir(parents=True)
    (home / ".aws" / "config").write_text(AWS_CONFIG, encoding="utf-8")
    (home / ".aws" / "credentials").write_text("[static-keys]\naws_access_key_id = x\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("AWS_CONFIG_FILE", raising=False)
    monkeypatch.delenv("AWS_SHARED_CREDENTIALS_FILE", raising=False)
    return home


def _token(home, key, expires):
    name = hashlib.sha1(key.encode()).hexdigest() + ".json"
    body = {"accessToken": "secret-token-value", "expiresAt": expires.strftime("%Y-%m-%dT%H:%M:%SZ")}
    (home / ".aws" / "sso" / "cache" / name).write_text(json.dumps(body), encoding="utf-8")


def test_precedence_default_config_local_env(settings, monkeypatch):
    fields = llm.resolve_llm_fields(settings)
    assert fields["provider"]["source"] == "default" and fields["provider"]["value"] is None
    (settings.root / "config.yaml").write_text("llm:\n  provider: anthropic\n  region: eu-west-1\n", encoding="utf-8")
    assert llm.resolve_llm_fields(settings)["region"]["source"] == "config.yaml"
    settings_store.save_llm(settings, {"provider": "bedrock", "region": "eu-central-1", "aws_profile": "demo-sso"})
    fields = llm.resolve_llm_fields(settings)
    assert (fields["region"]["value"], fields["region"]["source"]) == ("eu-central-1", "settings.local.yaml")
    cfg = llm.load_llm_settings(settings)
    assert cfg.provider == "bedrock" and cfg.model_id == "anthropic.claude-opus-5-5" and cfg.aws_profile == "demo-sso"
    monkeypatch.setenv("PRISM_LLM_REGION", "us-west-2")
    view = settings_store.llm_view(settings)
    assert view["fields"]["region"] == {"value": "us-west-2", "effective": "us-west-2",
                                        "source": "env:PRISM_LLM_REGION", "env_var": "PRISM_LLM_REGION",
                                        "locked": True}
    with pytest.raises(settings_store.SettingsError, match="PRISM_LLM_REGION"):
        settings_store.save_llm(settings, {"region": "eu-west-2"})
    monkeypatch.delenv("PRISM_LLM_REGION")
    settings_store.reset_field(settings, "region")
    assert llm.resolve_llm_fields(settings)["region"]["source"] == "config.yaml"
    assert "secret" not in (settings.root / "settings.local.yaml").read_text(encoding="utf-8")


def test_validation_rejects_bad_values(settings):
    for values, msg in [({"provider": "openai"}, "provider"), ({"region": "Europe"}, "region"),
                        ({"effort": "huge"}, "effort"), ({"model_id": "a b"}, "spaces"),
                        ({"timeout_seconds": 1}, "between"), ({"api_key": "x"}, "unknown")]:
        with pytest.raises(settings_store.SettingsError, match=msg):
            settings_store.save_llm(settings, values)


def test_read_only_when_config_says_so(settings):
    (settings.root / "config.yaml").write_text("settings:\n  ui_editable: false\n", encoding="utf-8")
    assert settings_store.llm_view(settings)["editable"] is False
    with pytest.raises(settings_store.SettingsLocked):
        settings_store.save_llm(settings, {"effort": "high"})
    with pytest.raises(settings_store.SettingsLocked):
        settings_store.set_api_key(settings, "sk-test-12345678")


def test_api_key_is_write_only_and_keeps_other_env_lines(settings):
    env = settings.root / ".env"
    env.write_text("# local\nPRISM_GITHUB_TOKEN=\nANTHROPIC_API_KEY=old-key-0000\nOTHER=1\n", encoding="utf-8")
    view = settings_store.set_api_key(settings, "sk-ant-test-abcdWXYZ")
    assert view["api_key"] == {"env_var": "ANTHROPIC_API_KEY", "set": True, "last4": "WXYZ", "source": ".env",
                               "file_last4": None}
    assert env.read_text(encoding="utf-8") == "# local\nPRISM_GITHUB_TOKEN=\nANTHROPIC_API_KEY=sk-ant-test-abcdWXYZ\nOTHER=1\n"
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-test-abcdWXYZ"
    assert "sk-ant-test-abcdWXYZ" not in json.dumps(view)
    with pytest.raises(settings_store.SettingsError, match="does not look like"):
        settings_store.set_api_key(settings, "has space in it")
    view = settings_store.set_api_key(settings, "")
    assert view["api_key"]["set"] is False and "ANTHROPIC_API_KEY" not in env.read_text(encoding="utf-8")
    assert "ANTHROPIC_API_KEY" not in os.environ


def test_a_system_key_names_the_unused_key_in_env(settings, monkeypatch):
    """A key set in the computer's own environment wins over .env: the page says which key is used and which is not."""
    (settings.root / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-saved-1111\n", encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-system-VwAA")
    view = settings_store.api_key_view(settings, "ANTHROPIC_API_KEY")
    assert view == {"env_var": "ANTHROPIC_API_KEY", "set": True, "last4": "VwAA", "source": "env:ANTHROPIC_API_KEY",
                    "file_last4": "1111"}
    with pytest.raises(settings_store.SettingsError, match="system environment variable"):
        settings_store.set_api_key(settings, "")


def test_profiles_from_aws_files_with_masked_accounts_and_session_status(aws_home):
    now = datetime.now(timezone.utc)
    _token(aws_home, "demo", now + timedelta(hours=6))
    _token(aws_home, "https://example-portal.invalid/start", now - timedelta(minutes=5))
    profiles = {p["name"]: p for p in aws_profiles.list_profiles(now)}
    assert list(profiles) == ["default", "demo-sso", "legacy-sso", "static-keys"]
    demo = profiles["demo-sso"]
    assert demo["kind"] == "sso" and demo["region"] == "eu-west-1" and demo["account"] == "••••••••3333"
    assert demo["session"]["state"] == "signed_in" and 6 * 3600 - 5 <= demo["session"]["seconds_left"] <= 6 * 3600
    assert profiles["legacy-sso"]["session"]["state"] == "expired"
    assert profiles["static-keys"]["kind"] == "static" and profiles["default"]["kind"] == "other"
    text = json.dumps(profiles)
    assert "111122223333" not in text and "secret-token-value" not in text and "example-portal" not in text


def test_missing_aws_files_give_no_profiles(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("AWS_CONFIG_FILE", raising=False)
    monkeypatch.delenv("AWS_SHARED_CREDENTIALS_FILE", raising=False)
    assert aws_profiles.list_profiles() == []
    assert aws_profiles.sso_status("x", None)["state"] == "not_signed_in"


def test_sso_login_job_with_the_cli_faked(monkeypatch):
    def ok(profile):
        return ([f"Attempting to open https://device.sso.example.invalid/ for {profile}",
                 "Then enter the code:", "ABCD-EFGH", "Successfully logged into Start URL"], 0)

    job = aws_profiles.start_sso_login("demo-sso", runner=ok)
    for _ in range(100):
        job = aws_profiles.sso_login_job(job["id"])
        if job["state"] != "running":
            break
    assert job["state"] == "succeeded" and job["code"] == "ABCD-EFGH"
    assert job["url"].startswith("https://device.sso.example.invalid")

    job = aws_profiles.start_sso_login("demo-sso", runner=lambda p: (["cancelled"], 1))
    for _ in range(100):
        job = aws_profiles.sso_login_job(job["id"])
        if job["state"] != "running":
            break
    assert job["state"] == "failed"

    monkeypatch.setattr(aws_profiles, "aws_cli", lambda: None)
    job = aws_profiles.start_sso_login("demo-sso")
    assert job["state"] == "cli_missing" and job["command"] == "aws sso login --profile demo-sso"
    with pytest.raises(LookupError):
        aws_profiles.sso_login_job("nope")


def test_connection_test_steps_and_status_pill(settings, monkeypatch):
    pytest.importorskip("anthropic")
    status = settings_store.connection_status(settings)
    assert status["state"] == "not_set_up" and "API key" in status["message"]
    result = settings_store.run_connection_test(settings)
    assert not result["ok"] and [s["name"] for s in result["steps"]] == ["sdk", "credentials"]

    settings_store.set_api_key(settings, "sk-ant-test-abcdWXYZ")
    assert settings_store.connection_status(settings)["state"] == "untested"
    calls = []

    def fake_complete(cfg, system, messages, max_tokens):
        calls.append((cfg.provider, cfg.model_id, max_tokens))
        return "OK"

    monkeypatch.setattr(llm, "complete", fake_complete)
    result = settings_store.run_connection_test(settings)
    assert result["ok"] and [s["name"] for s in result["steps"]] == ["sdk", "credentials", "call"]
    assert calls == [("anthropic", "claude-opus-5-5", 1024)]
    status = settings_store.connection_status(settings)
    assert status["state"] == "connected" and status["tested_at"]

    def failing(cfg, system, messages, max_tokens):
        raise llm.LLMUnavailable("The provider rejected the credentials. Check the API key.")

    monkeypatch.setattr(llm, "complete", failing)
    result = settings_store.run_connection_test(settings)
    assert not result["ok"] and result["message"].startswith("The provider rejected")
    assert settings_store.connection_status(settings)["state"] == "failed"

    # Testing unsaved values does not record a result.
    monkeypatch.setattr(llm, "complete", fake_complete)
    settings_store.run_connection_test(settings, {"model_id": "claude-other"})
    assert calls[-1][1] == "claude-other"
    assert settings_store.connection_status(settings)["state"] == "failed"


def test_bedrock_test_stops_at_an_expired_sso_session(settings, aws_home, monkeypatch):
    pytest.importorskip("anthropic")
    pytest.importorskip("boto3")
    _token(aws_home, "demo", datetime.now(timezone.utc) - timedelta(hours=1))
    settings_store.save_llm(settings, {"provider": "bedrock", "aws_profile": "demo-sso"})
    status = settings_store.connection_status(settings)
    assert status["state"] == "sso_expired" and "aws sso login --profile demo-sso" in status["message"]
    result = settings_store.run_connection_test(settings)
    assert result["steps"][-1]["action"] == "sso_login" and not result["ok"]
    missing = settings_store.run_connection_test(settings, {"aws_profile": "nope"})
    assert "not in your AWS config" in missing["message"]


def test_settings_api_never_returns_the_key_and_refuses_remote_writes(settings, tmp_path, aws_home):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    view = client.get("/api/settings/llm").json()
    assert view["fields"]["provider"]["effective"] == "anthropic" and view["api_key"]["set"] is False
    r = client.put("/api/settings/llm/api-key", json={"api_key": "sk-ant-test-abcdWXYZ"})
    assert r.status_code == 200 and "sk-ant-test-abcdWXYZ" not in r.text and r.json()["api_key"]["last4"] == "WXYZ"
    assert client.put("/api/settings/llm", json={"values": {"region": "nope"}}).status_code == 422
    saved = client.put("/api/settings/llm", json={"values": {"effort": "medium"}}).json()
    assert saved["fields"]["effort"]["source"] == "settings.local.yaml"
    assert client.delete("/api/settings/llm/effort").json()["fields"]["effort"]["source"] == "default"
    names = [p["name"] for p in client.get("/api/settings/llm/aws-profiles").json()["profiles"]]
    assert "demo-sso" in names
    assert client.post("/api/settings/llm/sso-login", json={"profile": "nope"}).status_code == 404
    assert client.get("/api/settings/llm/status").json()["state"] in {"untested", "not_set_up"}

    remote = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"), client=("10.0.0.5", 5000))
    assert remote.put("/api/settings/llm", json={"values": {"effort": "high"}}).status_code == 403
    assert remote.put("/api/settings/llm/api-key", json={"api_key": "sk-ant-test-abcdWXYZ"}).status_code == 403
    assert remote.get("/api/settings/llm").status_code == 200
