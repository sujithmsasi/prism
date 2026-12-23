"""Sensitive-data guard (D154): labels from a swappable scheme, masked values before every AI call."""

import json
import types

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import ai_draft, ai_log, assistant, catalog, llm, onboard, request_agent
from prism.core import sensitive_data as sd
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec

D = "finance_accounting"
EMAIL = "asha.rao@example.com"
CARD = "4111 1111 1111 1111"  # a published test card number
IBAN = "GB82WEST12345698765432"  # the standard example IBAN


@pytest.fixture(autouse=True)
def _fresh():
    ai_log.clear_memory()
    sd.forget_notes()
    yield
    ai_log.clear_memory()
    sd.forget_notes()


# Value checks and shapes ---------------------------------------------------------------------------------------

def test_value_checks_find_emails_cards_ibans_and_phones_only():
    assert sd.value_kind(EMAIL) == "email"
    assert sd.value_kind(CARD) == "card_number" and sd.value_kind("4111111111111111") == "card_number"
    assert sd.value_kind("4111111111111112") is None  # wrong check digit: an id, not a card
    assert sd.value_kind(IBAN) == "iban" and sd.value_kind("GB82WEST12345698765433") is None
    assert sd.value_kind("+91 98765 43210") == "phone"
    for plain in ("2026-12-01 10:00:00", "12345678", "PO1001", "EUR", "1250.50", "xxxx.x@xxxx.xxx", None, 42):
        assert sd.value_kind(plain) is None, plain


def test_a_mask_keeps_the_format_and_nothing_else():
    assert sd.shape("AB-1234") == "XX-9999"
    assert sd.shape(EMAIL) == "xxxx.xxx@xxxxxxx.xxx"
    assert sd.shape(1250.5) == "9999.9" and sd.shape(None) is None and sd.shape(True) is True


# The scheme ------------------------------------------------------------------------------------------------------

def test_the_default_scheme_is_the_one_in_the_example_config(settings):
    from prism.core.config import REPO_ROOT, load_settings

    from_example = sd.load_scheme(load_settings(REPO_ROOT, REPO_ROOT / "config.example.yaml"))
    assert from_example == sd.Scheme(source="config")
    assert sd.load_scheme(settings) == sd.Scheme()  # no block: the default


def test_an_organisation_scheme_replaces_the_default():
    scheme = sd.parse_scheme({"labels": {"open": "keep", "personal": "mask", "secret": "hide"},
                              "unlabelled": "open", "names": {"personal": "email, mobile"},
                              "values": {"card_number": "secret", "iban": "none"}})
    assert list(scheme.labels) == ["open", "personal", "secret"] and scheme.names == {"personal": ("email", "mobile")}
    assert scheme.values == {"card_number": "secret"}
    assert scheme.label_from_name("shopper_email") == "personal" and scheme.label_from_name("iban") is None
    assert scheme.action("typo") == "hide"  # an unknown label counts as the highest


@pytest.mark.parametrize("raw, words", [
    ({"labels": {"a": "show"}}, "keep, mask or hide"),
    ({"labels": {"a": "keep"}, "unlabelled": "b"}, "not one of the labels"),
    ({"labels": {"a": "keep"}, "names": {"b": ["x"]}}, "not one of the labels"),
    ({"labels": {"a": "keep"}, "values": {"passport": "a"}}, "not a value check"),
])
def test_a_broken_scheme_is_refused_with_the_reason(raw, words, settings):
    with pytest.raises(sd.SchemeError, match=words):
        sd.parse_scheme(raw)
    settings.sensitive_data = raw
    view = sd.view(settings)
    assert words in view["problem"] and view["source"] == "default"


# Labels ----------------------------------------------------------------------------------------------------------

def test_a_label_comes_from_the_spec_then_the_name_then_the_values(settings):
    guard = sd.Guard.for_settings(settings, known={"notes": "public", "merchant_ref": "restricted"})
    rows = [{"shopper_email": "x", "contact": EMAIL, "notes": EMAIL, "merchant_ref": "M1", "amount": "10.00",
             "has_iban": "Y", "iban_count": "1", "batch_id": EMAIL}]
    labels = guard.classify(list(rows[0]), rows)
    assert labels == {"shopper_email": "confidential", "contact": "confidential", "notes": "public",
                      "merchant_ref": "restricted", "amount": "internal", "has_iban": "internal",
                      "iban_count": "internal", "batch_id": "internal"}  # audit columns are never flagged
    assert guard.found_by["shopper_email"] == "name" and guard.found_by["contact"] == "values"
    assert guard.found_by["notes"] == "spec"


def test_file_headers_are_matched_like_column_names():
    scheme = sd.Scheme()
    assert scheme.label_from_name("Shopper Email") == "confidential"
    assert scheme.label_from_name("shopperIban") == "restricted" and scheme.label_from_name("PAN") == "restricted"
    assert scheme.label_from_name("Merchant Account") is None


def test_a_bank_account_column_is_restricted_by_name():
    # Payout files carry the receiving bank account; its id column is flagged too, as the scheme matches name parts.
    scheme = sd.Scheme()
    assert scheme.label_from_name("Bank Account") == "restricted"
    assert scheme.label_from_name("bank_account") == "restricted"
    assert scheme.label_from_name("bank_account_id") == "restricted"
    assert scheme.label_from_name("bank_name") is None


MISSED = {
    "restricted": """acct_no acct_nbr account_no card_no debit_card_no cc_num passphrase passcode pin pin_number
        security_code access_code social_security_number social_insurance_number sin_number drivers_license_number
        driver_license_no driving_licence dl_number state_id biometric_id fingerprint diagnosis diagnosis_code
        medical_history treatment_code gender_identity dna dna_sample finger_print customer_signature signature_image
        tax_number tin npi national_provider_identifier health_information health_condition government_id""",
    "confidential": """age customer_age birthday latitude longitude geolocation gps_location credit_score salary
        annual_income net_worth debt_income_ratio account_balance current_balance health_insurance_number
        health_plan_member_id policy_number policy_no cellphone work_telephone_number emergency_contact member_name
        insured_name middle_name postal_code vin vehicle_identification_number vehicle_serial_number license_plate
        plate_number veteran_status pnr pnr_number loyalty_number frequent_flyer_number member_number
        known_traveler_number""",
}


@pytest.mark.parametrize("label, name", [(label, n) for label, names in MISSED.items() for n in names.split()])
def test_more_sensitive_columns_are_found_by_name(label, name):
    assert sd.Scheme().label_from_name(name) == label


@pytest.mark.parametrize("name", ["email", "work_phone", "mobile_number", "first_name", "last_name", "customer_name",
                                  "home_address", "mailing_address"])
def test_personal_contact_columns_stay_masked(name):
    scheme = sd.Scheme()
    assert scheme.label_from_name(name) == "confidential" and scheme.action("confidential") == "mask"


@pytest.mark.parametrize("name", ["Merchant Account", "balance", "batch_balances_to_payout", "country_code", "status_code",
                                  "state", "page_number", "message", "policy_type", "member_type", "coverage",
                                  "tax_treatment", "card_scheme", "shipping_cost", "last_updated", "has_diagnosis",
                                  "transaction_id", "batch_number", "bank_name", "signature", "hmac_signature",
                                  "tax_amount", "tax_code", "gender", "health_check_status", "has_signature"])
def test_ordinary_columns_are_not_flagged_by_name(name):
    assert sd.Scheme().label_from_name(name) is None


def test_a_driving_licence_and_a_diagnosis_do_not_reach_the_ai():
    out = sd.Guard().rows([{"drivers_license_number": "D1234567", "diagnosis": "asthma", "member_name": "Asha Rao",
                            "amount": "12.50"}])
    assert out == [{"drivers_license_number": "[hidden]", "diagnosis": "[hidden]", "member_name": "Xxxx Xxx",
                    "amount": "12.50"}]


def test_one_value_in_many_does_not_flag_a_column():
    guard = sd.Guard()
    rows = [{"ref": EMAIL}] + [{"ref": f"PO{i}"} for i in range(5)]
    assert guard.classify(["ref"], rows) == {"ref": "internal"}


def test_the_existing_review_check_uses_the_same_names():
    assert not request_agent.sensitive_name("has_bcmc_iban_bic") and not request_agent.sensitive_name("iban_count")
    assert request_agent.sensitive_name("bcmc_iban_bic") and request_agent.sensitive_name("shopper_email")


# Masking ---------------------------------------------------------------------------------------------------------

def test_rows_are_masked_or_hidden_and_the_report_names_columns_only():
    guard = sd.Guard()
    out = guard.rows([{"shopper_email": EMAIL, "card_number": CARD, "amount": 12.5, "status": "Paid"}])
    assert out == [{"shopper_email": "xxxx.xxx@xxxxxxx.xxx", "card_number": sd.HIDDEN, "amount": 12.5,
                    "status": "Paid"}]
    report = guard.report()
    assert report["masked"] == ["shopper_email"] and report["hidden"] == ["card_number"]
    assert EMAIL not in json.dumps(report) and "4111" not in json.dumps(report)


def test_text_that_quotes_a_value_is_scrubbed():
    guard = sd.Guard()
    guard.rows([{"shopper_email": EMAIL, "ref": "PO1"}])
    text = guard.text(f"row 2: shopper_email='{EMAIL}', ref='PO1'; card {CARD} and iban {IBAN} in a note")
    assert EMAIL not in text and "4111" not in text and IBAN not in text
    assert "ref='PO1'" in text and "shopper_email='xxxx.xxx@xxxxxxx.xxx'" in text


def test_tool_results_of_any_shape_are_masked():
    guard = sd.Guard()
    out = guard.any({"rows": [{"iban": IBAN, "n": 1}], "sample": {"shopper_email": EMAIL}, "note": f"see {EMAIL}"})
    assert out == {"rows": [{"iban": sd.HIDDEN, "n": 1}], "sample": {"shopper_email": "xxxx.xxx@xxxxxxx.xxx"},
                   "note": "see xxxx.xxx@xxxxxxx.xxx"}  # a value it masked before keeps its shape


# The last line inside the LLM module -----------------------------------------------------------------------------

def _response(text="OK"):
    return types.SimpleNamespace(stop_reason="end_turn", content=[types.SimpleNamespace(type="text", text=text)],
                                 usage=types.SimpleNamespace(input_tokens=10, output_tokens=2,
                                                             cache_read_input_tokens=0, cache_creation_input_tokens=0))


def _fake_client(monkeypatch, sent):
    class Messages:
        def create(self, **params):
            sent.append(params)
            return _response()

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "_client", lambda _l: types.SimpleNamespace(messages=Messages()))


def test_no_email_card_or_iban_leaves_in_any_ai_call(monkeypatch, tmp_path):
    sent = []
    _fake_client(monkeypatch, sent)
    guard = sd.Guard()
    rows = guard.rows([{"shopper_email": EMAIL, "ref": "PO1"}])
    convo = [{"role": "user", "content": f"Why did the payment for {EMAIL} fail? Rows: {json.dumps(rows)}"},
             {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "x", "input": {}}]},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1",
                                           "content": f"card {CARD}, iban {IBAN}"}]}]
    with ai_log.scope(feature="assistant"):
        llm.converse(llm.LLMSettings(log_dir=tmp_path), "Role.", convo, tools=[])
    out = json.dumps(sent[0]["messages"])
    assert EMAIL not in out and "4111" not in out and IBAN not in out
    assert "xxxx.xxx@xxxxxxx.xxx" in out  # the masked shape is left as it is
    assert EMAIL in convo[0]["content"]  # the caller's own list is not changed
    line = ai_log.calls(tmp_path)[0]
    assert line["masked_columns"] == ["shopper_email"] and line["replaced_values"] == 3
    log_text = (tmp_path / ai_log.FILE_NAME).read_text()
    assert EMAIL not in log_text and "4111" not in log_text
    assert ai_log.totals(ai_log.calls(tmp_path))["guarded"] == 1


# AI spec drafting ------------------------------------------------------------------------------------------------

SAMPLE = ("Payment Ref,Shopper Email,Card,Amount,Status\n"
          + "".join(f"P{i:03d},shopper{i}@example.com,{CARD if i % 2 else '5500 0000 0000 0004'},{i}.50,Paid\n"
                    for i in range(1, 9)))


@pytest.fixture
def personal_sample(settings):
    return onboard.save_sample(settings, "payments_with_personal.csv", SAMPLE.encode())


def test_onboarding_proposes_labels_without_ai(settings, personal_sample):
    draft = catalog.onboard_draft(settings, D, "adyen", "adyen_personal", personal_sample["id"])
    labels = {c["source"]: c.get("classification") for c in draft["spec"]["columns"]}
    assert labels == {"Payment Ref": None, "Shopper Email": "confidential", "Card": "restricted", "Amount": None,
                      "Status": None}


def test_ai_drafting_sees_masked_values_only_and_cannot_lower_a_label(monkeypatch, settings, personal_sample):
    profile = catalog.profile_sample(settings, personal_sample["id"])
    base = onboard.draft_from_profile(profile, domain=D, system="adyen", obj="adyen_personal", owner="x")
    rows = ai_draft.read_sample_rows(onboard.get_sample(settings, personal_sample["id"])["path"])
    sent = []

    def reply(lower: bool) -> str:
        cols = [{**c, "classification": ("public" if lower and c["source"] == "Card" else c.get("classification"))}
                for c in ai_draft.label_columns(base, sd.Guard(), rows)["columns"]]
        for c in cols:
            if c["source"] == "Payment Ref":
                c["required"] = True
            if c["source"] == "Status":
                c["classification"] = "confidential"  # raising is allowed
        return json.dumps({"spec": {**base, "columns": cols, "key": [cols[0]["name"]]}, "rationale": ["ok"]})

    def complete(_l, system, messages, max_tokens=0):
        sent.append(json.dumps(messages))
        return reply(lower=True)

    monkeypatch.setattr(llm, "complete", complete)
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    out = ai_draft.draft_with_ai(llm.LLMSettings(), profile, rows[:3], base, check_rows=rows)
    assert out["drafter"] == "ai", out["notice"]
    labels = {c["source"]: c.get("classification") for c in out["spec"]["columns"]}
    assert labels["Card"] == "restricted" and labels["Status"] == "confidential"
    assert "shopper1@example.com" not in sent[0] and "4111" not in sent[0] and "5500" not in sent[0]
    assert "xxxxxxx9@xxxxxxx.xxx" in sent[0] and sd.HIDDEN in sent[0]
    assert out["guard"] == {"masked": ["Shopper Email"], "hidden": ["Card"],
                            "labels": {"Shopper Email": "confidential", "Card": "restricted"},
                            "found_by": {"Shopper Email": "name", "Card": "values"}}


def test_a_retry_message_never_quotes_a_sensitive_value(monkeypatch, settings, personal_sample):
    profile = catalog.profile_sample(settings, personal_sample["id"])
    base = onboard.draft_from_profile(profile, domain=D, system="adyen", obj="adyen_personal", owner="x")
    rows = ai_draft.read_sample_rows(onboard.get_sample(settings, personal_sample["id"])["path"])
    sent = []

    def complete(_l, system, messages, max_tokens=0):
        sent.append(json.dumps(messages))
        cols = [dict(c) for c in base["columns"]]
        cols[1]["type"] = "int"  # Shopper Email as int: the sample check quotes a failing value
        return json.dumps({"spec": {**base, "columns": cols}})

    monkeypatch.setattr(llm, "complete", complete)
    out = ai_draft.draft_with_ai(llm.LLMSettings(), profile, rows[:2], base, check_rows=rows)
    assert out["drafter"] == "rules" and len(sent) == ai_draft.MAX_TRIES
    assert "does not parse as int" in sent[1]
    assert not any(f"shopper{i}@example.com" in s for s in sent for i in range(1, 9))


# Model drafting and the assistant --------------------------------------------------------------------------------

def test_the_model_agent_masks_its_input_rows(settings, monkeypatch):
    from prism.core import model_agent, modelling

    real = modelling._rows
    monkeypatch.setattr(modelling, "_rows", lambda table: [{**r, "shopper_email": EMAIL} for r in real(table)])
    sent = []
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})

    def complete(_l, system, messages, max_tokens=0):
        sent.append(json.dumps(messages))
        raise llm.LLMUnavailable("stop")

    monkeypatch.setattr(llm, "complete", complete)
    model_agent.draft_model(settings, llm.LLMSettings(), D, "lines", "base",
                            [{"ref": "onetimetransaction", "alias": "txn", "kind": "object"}], "conform_and_join", "x")
    assert EMAIL not in sent[0] and "xxxx.xxx@xxxxxxx.xxx" in sent[0]


def test_assistant_query_results_reach_the_model_masked(settings):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    catalog.run_object(settings, spec, sample="clean")
    session = assistant._Session(settings)
    out = session.t_query_data(D, f"SELECT '{EMAIL}' AS shopper_email, psp_reference FROM "
                                  "datalake.fin_adyen_settlement_detail", limit=2)
    assert out["rows"][0]["shopper_email"] == "xxxx.xxx@xxxxxxx.xxx" and out["rows"][0]["psp_reference"]
    check = session.t_check_requirement(D, "no shopper emails", f"SELECT '{EMAIL}' AS shopper_email FROM "
                                        "datalake.fin_adyen_settlement_detail", "no_rows")
    assert check["sample"][0]["shopper_email"] == "xxxx.xxx@xxxxxxx.xxx"
    assert session.checks[0]["sample"][0]["shopper_email"] == EMAIL  # the person's own screen keeps the value
    assert session.guard_report() == {"masked": ["shopper_email"], "hidden": []}


def test_labels_on_a_domain_spec_are_used(settings):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    data = yaml.safe_load(dump_object_spec(spec))
    data["columns"][0]["classification"] = "restricted"
    labelled = ObjectSpec.model_validate(data)
    assert sd.spec_labels([labelled]) == {labelled.columns[0].name: "restricted"}
    guard = sd.Guard(known=sd.spec_labels([labelled]))
    assert guard.rows([{labelled.columns[0].name: "M1"}]) == [{labelled.columns[0].name: sd.HIDDEN}]


# The spec field and the API --------------------------------------------------------------------------------------

def test_the_spec_keeps_a_label_and_refuses_a_bad_one(spec):
    data = yaml.safe_load(dump_object_spec(spec))
    data["columns"][0]["classification"] = "confidential"
    again = ObjectSpec.model_validate(yaml.safe_load(dump_object_spec(ObjectSpec.model_validate(data))))
    assert again.columns[0].classification == "confidential" and again.columns[1].classification is None
    assert "classification" not in dump_object_spec(spec)  # specs without labels are unchanged
    data["columns"][0]["classification"] = "Very Secret"
    with pytest.raises(ValueError, match="sensitivity label"):
        ObjectSpec.model_validate(data)


def test_the_api_shows_the_scheme(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    body = client.get("/api/sensitive-data").json()
    assert [x["label"] for x in body["labels"]] == ["public", "internal", "confidential", "restricted"]
    assert body["labels"][2]["ai"] == "mask" and body["problem"] is None and body["unlabelled"] == "internal"
