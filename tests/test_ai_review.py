"""AI confidence and the check list before accepting (D153): every AI suggestion says how sure it is and why,
and an accept needs every check list item ticked."""

import json
from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import ai_draft, ai_review, assistant, catalog, lifecycle, llm, onboard, plain_language
from prism.core import change_requests as cr
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec
from tests.request_helpers import accept_build

D = "finance_accounting"
O = "adyen_settlement_detail"
REPO_DEMO = __import__("pathlib").Path(__file__).resolve().parents[1] / "data" / "demo" / "payouts_v1.csv"


# Confidence rules ------------------------------------------------------------------------------------------

def test_the_lowest_signal_sets_the_level_and_low_asks_for_review():
    out = ai_review.combine([("high", "Key matches."), ("low", "A guess."), ("medium", "Few rows.")])
    assert out == {"level": "low", "reasons": ["A guess.", "Few rows.", "Key matches."], "needs_review": True}
    assert ai_review.combine([("high", "Key matches.")])["needs_review"] is False


def test_the_model_can_lower_its_rating_but_never_raise_it():
    assert ai_review.model_signal({"level": "high", "reason": "All good."}) is None
    assert ai_review.model_signal("nonsense") is None
    level, reason = ai_review.model_signal("low", "The key is a guess.")
    assert level == "low" and reason == "The AI itself is not sure: The key is a guess."
    out = ai_review.combine([("high", "Key matches."), ai_review.model_signal({"level": "medium"})])
    assert out["level"] == "medium"


# AI object draft -------------------------------------------------------------------------------------------

@pytest.fixture
def sample(settings):
    return onboard.save_sample(settings, REPO_DEMO.name, REPO_DEMO.read_bytes())


@pytest.fixture
def big_sample(settings):
    """The demo payouts file grown to 30 rows, each with its own payout reference."""
    lines = REPO_DEMO.read_text(encoding="utf-8").strip().splitlines()
    header, rows = lines[0], lines[1:]
    out = [header] + [rows[i % len(rows)].replace("PO0601", f"PO{i:02d}01", 1) for i in range(30)]
    return onboard.save_sample(settings, "payouts_big.csv", ("\n".join(out) + "\n").encode())


@pytest.fixture
def big(settings, big_sample):
    profile = catalog.profile_sample(settings, big_sample["id"])
    draft = onboard.draft_from_profile(profile, domain=D, system="adyen", obj="adyen_payouts", owner="Finance")
    rows = ai_draft.read_sample_rows(onboard.get_sample(settings, big_sample["id"])["path"], 100)
    return profile, draft, rows


@pytest.fixture
def base(settings, sample):
    profile = catalog.profile_sample(settings, sample["id"])
    draft = onboard.draft_from_profile(profile, domain=D, system="adyen", obj="adyen_payouts", owner="Finance")
    rows = ai_draft.read_sample_rows(onboard.get_sample(settings, sample["id"])["path"])
    return profile, draft, rows


def reply(spec, confidence=None):
    body = {"spec": spec, "rationale": ["Payout Reference is unique."]}
    if confidence:
        body["confidence"] = confidence
    return json.dumps(body)


def run_draft(monkeypatch, profile, draft, rows, replies):
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: replies.pop(0))
    return ai_draft.draft_with_ai(llm.LLMSettings(), profile, rows, draft)


def test_a_draft_that_keeps_the_sample_key_and_passes_every_check_is_high(monkeypatch, big):
    profile, draft, rows = big
    assert len(rows) >= ai_review.MIN_ROWS and profile["candidate_key"] == ["Payout Reference"]
    out = run_draft(monkeypatch, profile, draft, rows, [reply(draft)])
    conf = out["confidence"]
    assert conf["level"] == "high" and not conf["needs_review"]
    assert any("filled and unique in the sample" in r for r in conf["reasons"])


def test_a_key_picked_from_names_few_rows_or_retries_are_medium(monkeypatch, big):
    profile, draft, rows = big
    picked = {**draft, "key": [*draft["key"], "batch_number"]}
    out = run_draft(monkeypatch, profile, draft, rows, [reply(picked)])
    assert out["confidence"]["level"] == "medium"
    assert "was picked from column names" in out["confidence"]["reasons"][0]

    out = run_draft(monkeypatch, profile, draft, rows[:5], [reply(draft)])
    assert out["confidence"]["level"] == "medium" and "Only 5 sample rows" in out["confidence"]["reasons"][0]

    out = run_draft(monkeypatch, profile, draft, rows, ["not json", reply(draft)])
    assert out["tries"] == 2 and "try 2" in out["confidence"]["reasons"][0]


def test_the_model_saying_low_makes_the_draft_need_review(monkeypatch, base):
    profile, draft, rows = base
    out = run_draft(monkeypatch, profile, draft, rows,
                    [reply(draft, {"level": "low", "reason": "Status values may change."})])
    assert out["confidence"]["level"] == "low" and out["confidence"]["needs_review"]
    assert "own_confidence" not in out


def test_a_rule_based_draft_has_no_confidence(monkeypatch, base):
    profile, draft, rows = base
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: (_ for _ in ()).throw(llm.LLMUnavailable("No key.")))
    out = ai_draft.draft_with_ai(llm.LLMSettings(), profile, rows, draft)
    assert out["drafter"] == "rules" and "confidence" not in out


def test_an_ai_draft_is_approved_only_with_every_item_ticked(monkeypatch, settings, sample, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    profile = catalog.profile_sample(settings, sample["id"])
    rule = onboard.draft_from_profile(profile, domain=D, system="adyen", obj="adyen_payouts", owner="x")
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: reply(rule))
    body = {"domain": D, "system": "adyen", "object": "adyen_payouts", "sample_id": sample["id"], "use_ai": True}
    draft = client.post("/api/onboard", json=body).json()
    assert draft["drafter"] == "ai" and draft["ai"]["confidence"]["level"] in ai_review.LEVELS
    ids = [i["id"] for i in draft["review"]]
    assert ids[:3] == ["key", "load", "sensitive"]
    r = client.post(f"/api/drafts/{draft['id']}/approve", json={"checked": ids[:1]})
    assert r.status_code == 409 and "Still open: Load pattern" in r.json()["detail"]
    r = client.post(f"/api/drafts/{draft['id']}/approve", json={"checked": ids})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert r.json()["review_checked"]["items"] == ids


def test_a_rule_based_draft_needs_no_ticks(settings, sample):
    draft = catalog.onboard_draft(settings, D, "adyen", "adyen_payouts", sample["id"])
    assert draft["drafter"] == "rules"
    assert catalog.get_draft(settings, draft["id"])["review"] is None
    assert catalog.approve_draft(settings, draft["id"])["status"] == "approved"


# The check list --------------------------------------------------------------------------------------------

def test_the_check_list_names_key_load_pattern_personal_columns_and_rules(settings):
    live = catalog.load_object(settings, D, O)
    data = live.model_dump(mode="json")
    data["columns"].append({"name": "shopper_email", "source": "Shopper Email", "type": "string"})
    data["load_mode"] = "full_file"
    data["tests"]["business"] = [{"name": "positive", "rule": f"{live.key[0]} IS NOT NULL", "status": "to_confirm"}]
    items = {i["id"]: i for i in ai_review.spec_checklist(ObjectSpec.model_validate(data), live)}
    assert set(items) == {"key", "load", "sensitive", "rules"}
    assert items["key"]["text"].startswith(", ".join(live.key)[:5]) and not items["key"]["changed"]
    assert items["load"]["changed"] and items["load"]["text"].startswith("Each file has all the rows")
    assert "shopper_email" in items["sensitive"]["text"] and items["sensitive"]["changed"]
    assert "positive" in items["rules"]["text"]


def test_without_personal_names_the_list_still_asks_to_look():
    spec = ObjectSpec.model_validate({
        "domain": D, "object": "x", "owner": "o", "source": {"system": "s", "connector": "file_csv",
                                               "location": "l", "file_pattern": "*.csv"},
        "columns": [{"name": "ref", "source": "Ref", "type": "string", "required": True}], "key": ["ref"]})
    [_, _, sensitive] = ai_review.spec_checklist(spec)
    assert sensitive["text"].startswith("No column name looks personal")


# Assistant proposals ---------------------------------------------------------------------------------------

def _text(t):
    return SimpleNamespace(type="text", text=t)


def _tool(name, id_="t1", **args):
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=args)


def _response(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop)


@pytest.fixture
def online(monkeypatch):
    replies = []
    monkeypatch.setattr(llm, "status", lambda s: {**s.public(), "available": True, "reason": None})
    monkeypatch.setattr(llm, "converse", lambda *_a, **_k: replies.pop(0))
    return replies


def _yaml(settings, change):
    data = yaml.safe_load(dump_object_spec(catalog.load_object(settings, D, O)))
    change(data)
    return yaml.safe_dump(data, sort_keys=False)


def _describe(data):
    data["description"] = "Settlement rows, one per journal entry."


def test_a_proposal_from_the_spec_alone_is_medium_and_after_reading_data_high(settings, online):
    spec_yaml = _yaml(settings, _describe)
    online += [_response(_tool("propose_spec_change", domain=D, object=O, title="Describe", spec_yaml=spec_yaml)),
               _response(_text("Done."))]
    [p] = assistant.chat(settings, [{"role": "user", "content": "describe"}])["proposals"]
    assert p["confidence"]["level"] == "medium"
    assert any("did not read the live spec" in r for r in p["confidence"]["reasons"])
    assert [i["id"] for i in p["review"]] == ["key", "load", "sensitive"] + (
        ["rules"] if any(t.status == "to_confirm" for t in catalog.load_object(settings, D, O).tests.business) else [])

    online += [_response(_tool("get_object", "a", domain=D, object=O)),
               _response(_tool("list_runs", "b", domain=D, object=O)),
               _response(_tool("propose_spec_change", "c", domain=D, object=O, title="Describe",
                               spec_yaml=spec_yaml)),
               _response(_text("Done."))]
    [p] = assistant.chat(settings, [{"role": "user", "content": "describe"}])["proposals"]
    assert p["confidence"]["level"] == "high" and not p["confidence"]["needs_review"]


def test_a_breaking_proposal_or_an_unsure_model_is_low(settings, online):
    dropped = _yaml(settings, lambda d: d["columns"].pop(-2))
    online += [_response(_tool("propose_spec_change", domain=D, object=O, title="Drop", spec_yaml=dropped)),
               _response(_text("Done."))]
    [p] = assistant.chat(settings, [{"role": "user", "content": "drop"}])["proposals"]
    assert p["change"]["kind"] == "breaking" and p["confidence"]["level"] == "low"
    assert p["confidence"]["reasons"][0].startswith("This change can break")

    online += [_response(_tool("propose_spec_change", domain=D, object=O, title="Describe",
                               spec_yaml=_yaml(settings, _describe), confidence="low",
                               confidence_reason="I guessed the meaning.")),
               _response(_text("Done."))]
    [p] = assistant.chat(settings, [{"role": "user", "content": "describe"}])["proposals"]
    assert p["confidence"]["needs_review"] and "I guessed the meaning." in " ".join(p["confidence"]["reasons"])


def test_saving_a_proposal_needs_every_item_ticked(settings):
    spec_yaml = _yaml(settings, _describe)
    with pytest.raises(lifecycle.LifecycleError, match="Still open: Key columns"):
        assistant.save_proposal_as_draft(settings, D, O, spec_yaml)
    ids = [i["id"] for i in assistant.proposal_for(settings, D, O, spec_yaml)["review"]]
    assert assistant.save_proposal_as_draft(settings, D, O, spec_yaml, ids)["status"] == lifecycle.DRAFT


# Fix with agent --------------------------------------------------------------------------------------------

def _to_verify(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", "originator", model="card_transaction")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "ok", "owner")
    cr.accept(settings, D, req["id"], "owner")
    cr.accept(settings, D, req["id"], "owner")
    return accept_build(settings, D, req["id"], "owner")


def _fail(settings, req_id, line_id, **result):
    path = cr._dir(settings, D, req_id) / "request.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for r in data["verify"]["results"]:
        if r["id"] == line_id:
            r.update(result)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_fix_options_say_how_sure_they_are_and_need_their_ticks(settings):
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    _fail(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
          text="The full card number never appears", card_hits={"risk_profile_reference": 11})
    plan = cr.fix_plan(settings, D, req["id"], line, "steward")["fixes"][line]
    options = {o["id"]: o for o in plan["options"]}
    guess = options["not_card_columns"]
    assert guess["confidence"]["level"] == "medium" and "Guessed from the column names" in \
        guess["confidence"]["reasons"][0]
    assert [c["id"] for c in guess["checks"]] == ["sensitive"]
    rebuild = options["rebuild"]
    assert rebuild["confidence"]["level"] == "medium"
    assert [c["id"] for c in rebuild["checks"]] == ["key", "load", "sensitive"]
    with pytest.raises(cr.RequestError, match="Still open: Personal or card columns"):
        cr.apply_fix(settings, D, req["id"], line, "not_card_columns", "steward")
    req = cr.apply_fix(settings, D, req["id"], line, "not_card_columns", "steward", checked=["sensitive"])
    assert req["card_check"]["not_card_columns"] == ["risk_profile_reference"]


def test_dropping_example_columns_is_low():
    option = {"id": "drop_example_columns", "action": {"type": "drop_example_columns", "columns": ["a", "b"]}}
    out = ai_review.fix_review(option, {"id": "A3", "missing_columns": ["a", "b"]})
    assert out["confidence"]["level"] == "low" and out["checks"][0]["text"] == "A3 does not need a and b."
    rebuild = {"id": "rebuild", "action": {"type": "rebuild", "note": "Add column a to the output."}}
    assert ai_review.fix_review(rebuild, {"id": "A3", "missing_columns": ["a"]})["confidence"]["level"] == "low"


# Plain words ------------------------------------------------------------------------------------------------

def test_every_reason_and_check_list_line_is_plain_english(settings):
    texts = []
    spec = catalog.load_object(settings, D, O)
    texts += [i["text"] for i in ai_review.spec_checklist(spec)]
    texts += ai_review.proposal_confidence({"kind": "breaking"}, [], read_spec=False)["reasons"]
    texts += ai_review.proposal_confidence({"kind": "compatible"}, ["query_data"], read_spec=True)["reasons"]
    for kind in ("own_check", "not_card_columns", "remove_example", "drop_example_columns", "rebuild"):
        out = ai_review.fix_review({"id": kind, "action": {"type": kind, "columns": ["a"]}},
                                   {"id": "A1", "text": "Refunds are negative."}, ["transaction_id"])
        texts += out["confidence"]["reasons"] + [c["text"] for c in out["checks"]]
    profile = {"candidate_key": ["Ref"], "columns": [{"header": "Ref", "type": "string"}]}
    spec_data = {"key": ["ref"], "columns": [{"name": "ref", "source": "Ref", "type": "int"}]}
    texts += ai_review.draft_confidence(spec_data, profile, 5, 2)["reasons"]
    problems = {t: plain_language.check_text(t) for t in texts}
    assert not {t: p for t, p in problems.items() if p}
