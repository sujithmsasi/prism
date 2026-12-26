import json
import sys
import types

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import ai_draft, catalog, llm, onboard, sensitive_data
from prism.core.spec import ObjectSpec

D = "finance_accounting"
REPO_DEMO = __import__("pathlib").Path(__file__).resolve().parents[1] / "data" / "demo" / "payouts_v1.csv"

NAMES = {
    "Merchant Account": ("merchant_account", "string", False, None),
    "Payout Reference": ("payout_reference", "string", True, "^PO[0-9]+$"),
    "Payout Date": ("payout_ts", "timestamp", True, None),
    "Batch Number": ("batch_number", "int", True, None),
    "Currency": ("currency_code", "string", True, "^[A-Z]{3}$"),
    "Gross Amount": ("gross_amount", "decimal(18,2)", True, None),
    "Fees": ("fee_amount", "decimal(18,2)", True, None),
    "Net Amount": ("net_amount", "decimal(18,2)", True, None),
    "Status": ("payout_status", "string", False, None),
    "Bank Account": ("bank_account_masked", "string", False, None),
}


def good_reply(base, **spec_overrides):
    columns = [
        {"name": n, "source": h, "type": t, "required": r, "pattern": p, "time_zone_from": None,
         "description": f"The {h.lower()} of the payout."}
        for h, (n, t, r, p) in NAMES.items()
    ]
    spec = {**base, "columns": columns, "key": ["payout_reference"], "domain": "should_be_ignored",
            "owner": "someone else",
            "tests": {"generated": base["tests"]["generated"] + ["made_up"],
                      "business": [{"name": "net_equals_gross_minus_fees",
                                    "rule": "net_amount = gross_amount - fee_amount",
                                    "description": "Net is gross less fees."}]}}
    spec.update(spec_overrides)
    return "Here you go:\n```json\n" + json.dumps(
        {"spec": spec, "rationale": ["Payout Reference is unique and filled.", "Amounts are decimals."]}
    ) + "\n```"


@pytest.fixture
def sample(settings):
    return onboard.save_sample(settings, REPO_DEMO.name, REPO_DEMO.read_bytes())


@pytest.fixture
def base(settings, sample):
    profile = catalog.profile_sample(settings, sample["id"])
    return profile, onboard.draft_from_profile(profile, domain=D, system="adyen", obj="adyen_payouts",
                                               owner="Finance data team")


def fake_complete(replies):
    calls = []

    def complete(_llm, system, messages, max_tokens=16000):
        calls.append([dict(m) for m in messages])
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return complete, calls


def test_ai_draft_validates_pins_choices_and_keeps_rationale(monkeypatch, base, settings, sample):
    profile, draft = base
    complete, calls = fake_complete([good_reply(draft)])
    monkeypatch.setattr(llm, "complete", complete)
    rows = ai_draft.read_sample_rows(onboard.get_sample(settings, sample["id"])["path"])
    result = ai_draft.draft_with_ai(llm.LLMSettings(), profile, rows, draft)
    assert result["drafter"] == "ai" and result["notice"] is None and result["tries"] == 1
    spec = ObjectSpec.model_validate(result["spec"])
    assert spec.domain == D and spec.owner == "Finance data team" and spec.object == "adyen_payouts"
    assert spec.column("currency_code").pattern == "^[A-Z]{3}$"
    assert "made_up" not in spec.tests.generated
    assert spec.tests.business[0].status == "to_confirm"
    assert result["rationale"][0].startswith("Payout Reference")
    # only the profile, sample rows and the rule draft are sent
    sent = calls[0][0]["content"]
    assert "Column profile" in sent and "PO060100000" in sent and len(rows) == ai_draft.SAMPLE_ROWS


def test_ai_draft_retries_with_validation_errors(monkeypatch, base):
    profile, draft = base
    bad = good_reply(draft, key=["not_a_column"])
    complete, calls = fake_complete([bad, good_reply(draft)])
    monkeypatch.setattr(llm, "complete", complete)
    result = ai_draft.draft_with_ai(llm.LLMSettings(), profile, [], draft)
    assert result["drafter"] == "ai" and result["tries"] == 2
    assert "does not validate" in calls[1][-1]["content"] and "not_a_column" in calls[1][-1]["content"]


def test_ai_draft_rejects_dropped_headers_then_falls_back(monkeypatch, base):
    profile, draft = base
    dropped = json.loads(good_reply(draft).split("```json\n")[1].split("\n```")[0])
    dropped["spec"]["columns"] = dropped["spec"]["columns"][:-1]
    complete, _ = fake_complete([json.dumps(dropped), "not json", json.dumps(dropped)])
    monkeypatch.setattr(llm, "complete", complete)
    result = ai_draft.draft_with_ai(llm.LLMSettings(), profile, [], draft)
    # the rule draft comes back with the guard's labels: the payout file's Bank Account is restricted
    assert result["drafter"] == "rules" and result["spec"] == ai_draft.label_columns(draft, sensitive_data.Guard(), [])
    assert next(c for c in result["spec"]["columns"] if c["source"] == "Bank Account")["classification"] == "restricted"
    assert "did not validate after 3 tries" in result["notice"] and "Bank Account" in result["notice"]


def test_ai_unavailable_falls_back_with_notice(monkeypatch, base):
    profile, draft = base
    complete, _ = fake_complete([llm.LLMUnavailable("No API key: set ANTHROPIC_API_KEY in .env and restart PRISM.")])
    monkeypatch.setattr(llm, "complete", complete)
    result = ai_draft.draft_with_ai(llm.LLMSettings(), profile, [], draft)
    # the rule draft comes back with the guard's labels: the payout file's Bank Account is restricted
    assert result["drafter"] == "rules" and result["spec"] == ai_draft.label_columns(draft, sensitive_data.Guard(), [])
    assert next(c for c in result["spec"]["columns"] if c["source"] == "Bank Account")["classification"] == "restricted"
    assert result["notice"].startswith("AI draft unavailable: No API key")


def test_status_without_key_or_sdk(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setitem(sys.modules, "anthropic", types.ModuleType("anthropic"))
    s = llm.status(llm.LLMSettings())
    assert not s["available"] and "ANTHROPIC_API_KEY" in s["reason"]
    monkeypatch.setitem(sys.modules, "boto3", None)
    assert llm.status(llm.LLMSettings(provider="bedrock", model_id="x"))["reason"].startswith("Bedrock needs boto3")
    monkeypatch.setitem(sys.modules, "anthropic", None)
    assert "pip install" in llm.status(llm.LLMSettings())["reason"]
    with pytest.raises(llm.LLMUnavailable, match="pip install"):
        llm.complete(llm.LLMSettings(), "s", [{"role": "user", "content": "x"}])


def test_settings_from_config_and_dotenv(tmp_path, monkeypatch, settings):
    for var in ("ANTHROPIC_API_KEY", "PRISM_LLM_PROVIDER", "PRISM_LLM_MODEL", "PRISM_LLM_REGION", "MY_KEY"):
        monkeypatch.delenv(var, raising=False)
    defaults = llm.load_llm_settings(settings)
    assert defaults.provider == "anthropic" and defaults.model_id == "claude-opus-5-5"
    (tmp_path / "config.yaml").write_text(
        "llm:\n  provider: bedrock\n  model_id: \"<model id>\"\n  region: eu-west-1\n  api_key_env: MY_KEY\n",
        encoding="utf-8")
    (tmp_path / ".env").write_text("# comment\nMY_KEY='abc'\nEMPTY=\n", encoding="utf-8")
    s = llm.load_llm_settings(settings)
    assert (s.provider, s.model_id, s.region, s.api_key_env) == ("bedrock", "anthropic.claude-opus-5-5",
                                                                 "eu-west-1", "MY_KEY")
    import os
    assert os.environ["MY_KEY"] == "abc"
    monkeypatch.setenv("MY_KEY", "already set")
    llm.load_dotenv(tmp_path)
    assert os.environ["MY_KEY"] == "already set"


def test_onboard_api_with_ai_and_fallback(monkeypatch, settings, tmp_path, sample):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    status = client.get("/api/ai/status").json()
    assert status["available"] is False and status["model"] == "claude-opus-5-5"

    body = {"domain": D, "system": "adyen", "object": "adyen_payouts", "sample_id": sample["id"], "use_ai": True}
    draft = client.post("/api/onboard", json=body).json()
    assert draft["valid"] and draft["drafter"] == "rules"
    assert draft["ai"]["notice"].startswith("AI draft unavailable")
    client.delete(f"/api/drafts/{draft['id']}")

    profile = catalog.profile_sample(settings, sample["id"])
    rule = onboard.draft_from_profile(profile, domain=D, system="adyen", obj="adyen_payouts", owner="x")
    complete, _ = fake_complete([good_reply(rule)])
    monkeypatch.setattr(llm, "complete", complete)
    draft = client.post("/api/onboard", json=body).json()
    assert draft["valid"], draft["errors"]
    assert draft["drafter"] == "ai" and draft["ai"]["rationale"]
    assert draft["spec"]["columns"][4]["name"] == "currency_code"
    assert "currency_code" in draft["yaml"]


def test_ai_draft_is_checked_against_the_sample(monkeypatch, base, settings, sample):
    profile, draft = base
    rows = ai_draft.read_sample_rows(onboard.get_sample(settings, sample["id"])["path"], onboard.PROFILE_ROWS)
    reply = json.loads(good_reply(draft).split("```json\n")[1].split("\n```")[0])
    reply["spec"]["columns"][0]["pattern"] = "^Shop[0-9]+$"   # does not match DemoStoreEU
    reply["spec"]["columns"][8]["required"] = True             # status is filled; fine
    complete, calls = fake_complete([json.dumps(reply), good_reply(draft)])
    monkeypatch.setattr(llm, "complete", complete)
    result = ai_draft.draft_with_ai(llm.LLMSettings(), profile, rows[:5], draft, check_rows=rows)
    assert result["drafter"] == "ai" and result["tries"] == 2
    assert "does not match pattern" in calls[1][-1]["content"]
    assert len(calls[0][0]["content"]) < 20000  # only a few rows are sent, not the whole file


SSO_CONFIG = """[profile demo-sso]
sso_session = demo
sso_account_id = 000000000000
sso_role_name = ExampleRole
region = eu-west-1
[sso-session demo]
sso_start_url = https://example.invalid/start
sso_region = eu-west-1
sso_registration_scopes = sso:account:access
"""


@pytest.fixture
def sso_profile(tmp_path, monkeypatch):
    pytest.importorskip("boto3")
    (tmp_path / "aws").mkdir()
    (tmp_path / "aws" / "config").write_text(SSO_CONFIG, encoding="utf-8")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "aws" / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "aws" / "credentials"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for var in ("AWS_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("PRISM_AWS_PROFILE", "demo-sso")
    return llm.LLMSettings(provider="bedrock", model_id="anthropic.claude-opus-5-5")


def test_bedrock_sso_profile_needs_no_api_key(sso_profile, monkeypatch):
    pytest.importorskip("anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    s = llm.status(sso_profile)
    assert s["available"], s
    assert llm.bedrock_region(sso_profile) == "eu-west-1"  # from the profile, no llm.region needed
    monkeypatch.setenv("PRISM_AWS_PROFILE", "missing")
    assert "aws configure sso" in llm.status(sso_profile)["reason"]


@pytest.mark.parametrize("api", ["mantle", "invoke"])
def test_bedrock_expired_sso_session_says_to_log_in(sso_profile, api):
    pytest.importorskip("anthropic")
    sso_profile.bedrock_api = api
    with pytest.raises(llm.LLMUnavailable, match="aws sso login --profile demo-sso"):
        llm.complete(sso_profile, "s", [{"role": "user", "content": "x"}])


def test_ai_business_rules_must_hold_on_the_sample(monkeypatch, base, settings, sample):
    profile, draft = base
    rows = ai_draft.read_sample_rows(onboard.get_sample(settings, sample["id"])["path"], onboard.PROFILE_ROWS)
    reply = json.loads(good_reply(draft).split("```json\n")[1].split("\n```")[0])
    reply["spec"]["tests"]["business"] = [{"name": "tiny", "rule": "gross_amount < 100", "description": "x"}]
    prose = json.loads(json.dumps(reply))
    prose["spec"]["tests"]["business"] = [{"name": "words", "rule": "net is gross less fees", "description": "x"}]
    complete, calls = fake_complete([json.dumps(reply), json.dumps(prose), good_reply(draft)])
    monkeypatch.setattr(llm, "complete", complete)
    result = ai_draft.draft_with_ai(llm.LLMSettings(), profile, rows[:5], draft, check_rows=rows)
    assert result["drafter"] == "ai" and result["tries"] == 3
    assert "business test tiny fails on" in calls[1][-1]["content"]
    assert "business test words" in calls[2][-1]["content"]
