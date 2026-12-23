"""The business glossary (D195): the rules of a column, how models inherit them, and the business terms."""

import json

import pytest

from test_rerun_rename import _onboard_payouts

from prism.core import catalog, glossary, lineage, modelling, term_names
from prism.core.glossary import GlossaryError

D = "finance_accounting"
TXN, PAN = f"{D}.onetimetransaction@datalake", f"{D}.paninfo@datalake"
ACTIVITY = f"{D}.merchant_activity@master"


def save(settings, name, sql, key, ref="onetimetransaction", kind="object", layer="master", **over):
    spec, _ = modelling.load_model(settings, D, "merchant_activity")
    modelling.save_model(settings, D, {
        **spec.model_dump(mode="json"), "model": name, "layer": layer, "load": None, "params": [], "tests": {}, "columns": [],
        "inputs": [{"ref": ref, "alias": "src", "kind": kind}], "key": [key], "build": {"mode": "sql", "sql": sql}, **over})
    modelling.publish_model(settings, D, name)
    return f"{D}.{name}@{layer}"


def rules(settings, table, column):
    seen = glossary.table_view(settings, D, table)
    return next(c for c in seen["columns"] if c["name"] == column)["rules"]


def column(settings, table, name):
    return next(c for c in glossary.table_view(settings, D, table)["columns"] if c["name"] == name)


def term(settings, name="Merchant Account Number", **over):
    return glossary.save_term(settings, D, {"name": name, "definition": "The number of a merchant's account.", **over}, who="Asha")


# Inheritance (A1 to A4) -------------------------------------------------------------------------------------------

def test_a_model_gets_the_rules_of_the_datalake_column_it_copies(settings):
    tid = term(settings)["id"]
    glossary.save_column(settings, D, TXN, "merchant_account",
                         {"cde": True, "level": "Tier 2", "term": tid, "description": "The shop that took the payment."}, "Asha")
    table = save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src", "transaction_id")
    got = rules(settings, table, "shop")
    for rule, value in {"cde": True, "level": "Tier 2", "term": tid, "description": "The shop that took the payment."}.items():
        assert (got[rule]["value"], got[rule]["by"], got[rule]["checked"]) == (value, "inherited", True), rule
        assert got[rule]["source"] == {"table": TXN, "column": "merchant_account"}
    assert got["calculation"]["value"] == "Copied from onetimetransaction.merchant_account, with no change."


def test_the_rules_pass_through_a_model_to_the_next_one(settings):
    glossary.save_column(settings, D, TXN, "merchant_account", {"cde": True})
    save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src", "transaction_id", layer="base")
    mart = save(settings, "shop_list", "SELECT CAST(shop AS VARCHAR) AS shop_code, transaction_id FROM src", "transaction_id",
                ref="shops", kind="model", layer="mart")
    got = rules(settings, mart, "shop_code")["cde"]
    assert got["value"] is True and got["source"] == {"table": TXN, "column": "merchant_account"}


def test_a_seeded_model_that_goes_through_many_steps_inherits_too(settings):
    glossary.save_column(settings, D, TXN, "merchant_account", {"cde": True})
    assert rules(settings, ACTIVITY, "merchant_account")["cde"]["by"] == "inherited"


def test_no_cde_said_by_a_person_is_inherited_too(settings):
    glossary.save_column(settings, D, PAN, "pan_token", {"cde": False})
    table = save(settings, "cards", "SELECT pan_id, pan_token FROM src", "pan_id", ref="paninfo")
    got = rules(settings, table, "pan_token")
    assert got["cde"]["value"] is False and got["cde"]["checked"] and got["level"]["value"] is None


def test_a_worked_out_column_takes_the_highest_classification_and_nothing_else(settings):
    glossary.save_column(settings, D, PAN, "card_scheme", {"description": "The card brand.", "cde": True})
    labels = {c["name"]: c["rules"]["classification"]["value"] for c in glossary.table_view(settings, D, PAN)["columns"]}
    high = next(n for n, v in labels.items() if v == "restricted")
    table = save(settings, "cards", f"SELECT pan_id, concat({high}, card_scheme) AS mixed FROM src", "pan_id", ref="paninfo")
    got = rules(settings, table, "mixed")
    assert got["classification"]["value"] == "restricted" and got["classification"]["by"] == "inherited"
    assert got["description"]["value"] is None and got["term"]["value"] is None
    assert got["cde"]["value"] is True and "sensitive" in got["cde"]["reason"] and not got["cde"]["checked"]
    assert got["level"] == {**got["level"], "value": "Tier 1", "checked": False}


def test_a_persons_value_is_never_replaced(settings):
    table = save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src", "transaction_id")
    glossary.save_column(settings, D, table, "shop", {"description": "Our own words.", "cde": False, "classification": "public"})
    glossary.save_column(settings, D, TXN, "merchant_account", {"description": "Other words.", "cde": True})
    assert glossary.save_drafts(settings, D, table, [{"column": "shop", "description": "Agent words.", "cde": True}]) == []
    got = rules(settings, table, "shop")
    assert got["description"]["value"] == "Our own words." and got["cde"]["value"] is False
    assert got["classification"]["value"] == "public"


def test_taking_a_value_away_brings_the_inherited_one_back(settings):
    table = save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src", "transaction_id")
    glossary.save_column(settings, D, TXN, "merchant_account", {"cde": True})
    glossary.save_column(settings, D, table, "shop", {"cde": False})
    glossary.save_column(settings, D, table, "shop", {"cde": None})
    assert rules(settings, table, "shop")["cde"]["by"] == "inherited"


def test_a_value_asks_for_a_new_look_when_the_column_is_made_in_a_new_way(settings):
    table = save(settings, "sums", "SELECT merchant_account, SUM(amount) AS total FROM src GROUP BY 1", "merchant_account")
    glossary.save_column(settings, D, table, "total", {"calculation": "The sum of all payments."})
    assert not rules(settings, table, "total")["calculation"]["stale"]
    save(settings, "sums", "SELECT merchant_account, SUM(-amount) AS total FROM src GROUP BY 1", "merchant_account")
    got = column(settings, table, "total")
    assert got["rules"]["calculation"]["value"] == "The sum of all payments." and got["rules"]["calculation"]["stale"]
    assert any("made in a new way" in x["message"] for x in got["to_check"])


def test_a_model_that_cannot_be_followed_inherits_nothing(settings, monkeypatch):
    table = save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src", "transaction_id")
    glossary.save_column(settings, D, TXN, "merchant_account", {"cde": True})
    monkeypatch.setattr(lineage, "_model_relation", lambda *a: (None, "PRISM cannot read this SQL"))
    got = column(settings, table, "shop")
    assert got["kind"] == "unknown" and got["rules"]["cde"]["value"] is False
    assert got["rules"]["classification"]["value"] is None


def test_the_rules_start_at_the_datalake(settings):
    """Nothing comes from the source system, and a standard column keeps its standard meaning in a model."""
    for c in glossary.table_view(settings, D, TXN)["columns"]:
        assert not c["inputs"] and all(r["source"] is None for r in c["rules"].values()), c["name"]
    day = rules(settings, ACTIVITY, "etl_business_date")["description"]
    assert day["value"] and day["checked"]


def test_a_column_with_the_same_name_gets_the_new_words_of_its_input(settings):
    """Publishing a model copies the description of an input column with the same name. That copy is nobody's own words."""
    table = save(settings, "shops", "SELECT merchant_account, transaction_id FROM src", "transaction_id")
    glossary.save_column(settings, D, TXN, "merchant_account", {"description": "The shop that took the payment."})
    got = rules(settings, table, "merchant_account")["description"]
    assert (got["value"], got["by"]) == ("The shop that took the payment.", "inherited")


def test_a_worked_out_column_with_the_name_of_its_input_needs_its_own_description(settings):
    table = save(settings, "sums", "SELECT merchant_account, SUM(amount) AS amount FROM src GROUP BY 1", "merchant_account")
    got = column(settings, table, "amount")
    assert got["rules"]["description"]["value"] is None and "description" in [x["rule"] for x in got["to_check"]]


def test_a_description_written_in_the_mapping_is_the_models_own(settings):
    got = rules(settings, f"{D}.settlement_entry@base", "total_fees")["description"]
    assert got["by"] == "spec" and got["checked"]


def test_a_union_with_a_fixed_value_is_not_a_plain_copy(settings):
    glossary.save_column(settings, D, TXN, "merchant_account", {"cde": True})
    table = save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src UNION ALL "
                 "SELECT 'unknown' AS shop, transaction_id FROM src", "transaction_id")
    got = column(settings, table, "shop")
    assert got["kind"] == "worked_out" and not got["rules"]["cde"]["value"]
    assert "Copied" not in (got["rules"]["calculation"]["value"] or "")


def test_a_label_that_a_person_set_is_stronger_than_a_guess_from_the_name(settings):
    base = save(settings, "places", "SELECT merchant_account AS pin_code, transaction_id FROM src", "transaction_id", layer="base")
    assert rules(settings, base, "pin_code")["classification"]["value"] == "restricted"
    glossary.save_column(settings, D, base, "pin_code", {"classification": "internal"})
    table = save(settings, "place_list", "SELECT pin_code, transaction_id FROM src", "transaction_id", ref="places", kind="model")
    got = rules(settings, table, "pin_code")
    assert (got["classification"]["value"], got["classification"]["by"]) == ("internal", "inherited") and not got["cde"]["value"]


def test_a_person_can_say_that_a_value_is_still_right(settings):
    table = save(settings, "sums", "SELECT merchant_account, SUM(amount) AS total FROM src GROUP BY 1", "merchant_account")
    glossary.save_column(settings, D, table, "total", {"description": "All payments."}, "Asha")
    glossary.save_drafts(settings, D, table, [{"column": "total", "cde": True}])
    save(settings, "sums", "SELECT merchant_account, SUM(-amount) AS total FROM src GROUP BY 1", "merchant_account")
    assert rules(settings, table, "total")["cde"]["stale"]
    glossary.accept(settings, D, table, ["total"], "Ravi", still_right=True)
    got = rules(settings, table, "total")
    assert not any(r["stale"] for r in got.values())
    assert got["description"]["value"] == "All payments." and got["cde"]["by"] == "person" and got["cde"]["who"] == "Ravi"


# What PRISM suggests ----------------------------------------------------------------------------------------------

def test_the_label_of_a_datalake_column_is_changed_on_its_spec(settings):
    with pytest.raises(GlossaryError, match="spec of this object"):
        glossary.save_column(settings, D, TXN, "amount", {"classification": "public"})


def test_every_seeded_column_has_rules(settings):
    """No table of the seeds is left out, and columns that PRISM adds need nothing."""
    seen = glossary.overview(settings, D)
    assert {t["layer"] for t in seen["tables"]} >= {"datalake", "base", "master"}
    for t in seen["tables"]:
        for c in glossary.table_view(settings, D, t["id"])["columns"]:
            assert c["rules"]["classification"]["value"], (t["id"], c["name"])
            assert not (c["system"] and c["to_check"])


def test_two_signs_together_suggest_a_cde(settings):
    table = save(settings, "sums", "SELECT merchant_account, SUM(amount) AS total FROM src GROUP BY 1", "merchant_account",
                 tests={"business": [{"name": "total_is_positive", "rule": "total >= 0"}]})
    got = rules(settings, table, "total")
    assert got["cde"]["value"] is True and "total" in got["cde"]["reason"] and "test" in got["cde"]["reason"]
    assert got["level"]["value"] is None  # PRISM does not know which teams use it


@pytest.mark.parametrize("change, message", [
    ({"level": "Gold"}, "Tier 1"), ({"cde": "maybe"}, "yes or no"), ({"owner": "x"}, "no rule owner"),
    ({"description": "x" * 2001}, "too long")])
def test_a_wrong_value_is_refused(settings, change, message):
    with pytest.raises(GlossaryError, match=message):
        glossary.save_column(settings, D, TXN, "amount", change)


def test_a_table_or_column_that_is_not_there(settings):
    for table, name in ((f"{D}.nothing@datalake", "amount"), (TXN, "nothing"), (f"{D}.onetimetransaction@staging", "amount")):
        with pytest.raises(catalog.NotFound):
            glossary.save_column(settings, D, table, name, {"cde": True})
    with pytest.raises(GlossaryError, match="adds the column"):
        glossary.save_column(settings, D, TXN, "record_hash", {"cde": True})


def test_the_rules_follow_a_renamed_object(settings):
    glossary.save_column(settings, D, TXN, "amount", {"cde": True})
    glossary.save_table(settings, D, TXN, {"data_owner": "Payments lead"})
    glossary.rename_object(settings, D, "onetimetransaction", "card_payment", [])
    data = json.loads((settings.warehouse / "_prism" / "glossary" / f"{D}.json").read_text(encoding="utf-8"))
    assert list(data["columns"]) == [f"{D}.card_payment@datalake.amount"] and list(data["tables"]) == [f"{D}.card_payment@datalake"]


def test_a_rename_and_a_delete_in_prism_reach_the_glossary(settings, tmp_path):
    """Through the real rename and delete. What was left behind under the new name never wins."""
    _onboard_payouts(settings, tmp_path, "card_payout")
    old, new = f"{D}.card_payout@datalake", f"{D}.payouts@datalake"
    name = next(c["name"] for c in glossary.table_view(settings, D, old)["columns"] if not c["system"])
    glossary.save_column(settings, D, old, name, {"description": "Paid out."})
    path = settings.warehouse / "_prism" / "glossary" / f"{D}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["columns"][f"{new}.{name}"] = {"description": {"value": "Left behind.", "by": "person", "made_from": None}}
    path.write_text(json.dumps(data), encoding="utf-8")
    catalog.rename_object(settings, D, "card_payout", "payouts")
    assert rules(settings, new, name)["description"]["value"] == "Paid out."
    catalog.delete_object(settings, D, "payouts")
    assert json.loads(path.read_text(encoding="utf-8"))["columns"] == {}


def test_deleting_a_model_takes_its_rules_away(settings):
    table = save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src", "transaction_id")
    glossary.save_column(settings, D, table, "shop", {"cde": True})
    glossary.save_column(settings, D, TXN, "amount", {"cde": True})
    modelling.delete_model(settings, D, "shops")
    data = json.loads((settings.warehouse / "_prism" / "glossary" / f"{D}.json").read_text(encoding="utf-8"))
    assert list(data["columns"]) == [f"{TXN}.amount"]


def test_a_renamed_input_does_not_ask_for_a_new_look(settings):
    table = save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src", "transaction_id")
    g = glossary.Glossary(settings, D)
    before = g.made_from((table, "shop"))
    g.data["was"] = {"onetimetransaction": "older_name"}
    assert g.made_from((table, "shop")) != before  # the print has the first name of the input
    glossary.save_column(settings, D, TXN, "amount", {"cde": True})
    glossary.rename_object(settings, D, "onetimetransaction", "card_payment", [])
    assert glossary._load(settings, D)["was"] == {"card_payment": "onetimetransaction"}


def test_the_glossary_can_live_in_another_folder(settings, tmp_path):
    settings.glossary = {"folder": str(tmp_path / "private")}
    term(settings)
    assert (tmp_path / "private" / f"{D}.json").exists() and not (settings.warehouse / "_prism" / "glossary").exists()


# Drafts and accepting (A7, A12) -------------------------------------------------------------------------------------

def test_accept_makes_the_drafts_the_persons_own(settings):
    glossary.save_drafts(settings, D, ACTIVITY, [{
        "column": "total_signed_amount", "description": "All payments less refunds.", "calculation": "Sum of the amounts.",
        "cde": True, "reason": "It is paid out.", "owner": "Somebody", "level": "Tier 3",
        "term": {"name": "Merchant Net Payment Amount", "definition": "The money a merchant took in, after refunds.", "owner": "Somebody"}}])
    before = rules(settings, ACTIVITY, "total_signed_amount")
    assert {r: before[r]["by"] for r in ("description", "calculation", "cde", "term")} == dict.fromkeys(
        ("description", "calculation", "cde", "term"), "agent")
    assert before["level"]["value"] is None and before["cde"]["reason"] == "It is paid out."
    seen = glossary.accept(settings, D, ACTIVITY, ["total_signed_amount"], "Asha")
    after = next(c for c in seen["columns"] if c["name"] == "total_signed_amount")
    assert all(after["rules"][r]["by"] == "person" for r in ("description", "calculation", "cde", "term"))
    assert [x["rule"] for x in after["to_check"]] == ["level"]
    kept = glossary.overview(settings, D)["terms"][0]
    assert kept["status"] == "checked" and kept["owner"] is None and kept["who"] == "Asha"


def test_accept_does_not_take_a_draft_that_is_out_of_date(settings):
    table = save(settings, "sums", "SELECT merchant_account, SUM(amount) AS total FROM src GROUP BY 1", "merchant_account")
    glossary.save_drafts(settings, D, table, [{"column": "total", "calculation": "The sum."}])
    save(settings, "sums", "SELECT merchant_account, MAX(amount) AS total FROM src GROUP BY 1", "merchant_account")
    glossary.accept(settings, D, table)
    assert rules(settings, table, "total")["calculation"]["by"] == "agent"


def test_accept_leaves_a_term_that_was_not_drafted_here(settings):
    """The page's Accept all covers a table. A draft term that a column inherits is checked where it was drafted."""
    glossary.save_drafts(settings, D, TXN, [{"column": "merchant_account", "term": {"name": "Merchant Number", "definition": "A number."}}])
    glossary.save_drafts(settings, D, ACTIVITY, [{"column": "total_signed_amount", "description": "All payments."}])
    glossary.accept(settings, D, ACTIVITY, None, "Asha")
    assert glossary.overview(settings, D)["terms"][0]["status"] == "draft"


def test_two_drafts_with_one_meaning_share_a_term(settings):
    glossary.save_drafts(settings, D, TXN, [{"column": "merchant_account", "term": {"name": "Merchant Number", "synonyms": ["Shop Number"]}}])
    glossary.save_drafts(settings, D, ACTIVITY, [{"column": "card_schemes", "term": {"name": "Shop No"}}])
    seen = glossary.overview(settings, D)["terms"]
    assert [t["name"] for t in seen] == ["Merchant Number"]
    assert {u["column"] for u in seen[0]["used_by"]} >= {"merchant_account", "card_schemes"}


# Terms (A5, A6) -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name, rule, better", [
    ("stl_dt", "symbols", "Settlement Date"), ("PSP Reference", "acronym", None), ("settlement Amount", "capitals", "Settlement Amount"),
    ("Merchant #", "symbols", "Merchant Number"), ("Fee %", "symbols", "Fee Percentage"), ("Refund Flag", "last_word", "Refund Indicator"),
    ("Capture Eff Date", "short_form", "Capture Effective Date"), ("Account Type", "general", None),
    ("settlementDate", "camel_case", "Settlement Date"), ("Yes Or No Mark If A Payment Was Ever Charged Back", "long", None)])
def test_a_name_that_breaks_a_rule_gets_a_better_one(name, rule, better):
    got = term_names.check(name)
    assert rule in [p["rule"] for p in got["problems"]]
    if better:
        assert got["better"] == better and term_names.problems(better) == []


@pytest.mark.parametrize("name", ["Merchant Net Payment Amount", "Chargeback Indicator", "Terms and Conditions Date", "Settlement Date"])
def test_a_good_name_has_no_problem(name):
    assert term_names.check(name) == {"name": name, "problems": [], "better": None}


def test_the_same_name_or_synonym_is_found(settings):
    term(settings, "Merchant Number", synonyms=["Shop Number"])
    for name in ("Merchant No", "Shop Number"):
        assert "in_use" in [p["rule"] for p in glossary.check_name(settings, D, name)["problems"]]
        with pytest.raises(GlossaryError, match="Use that term again"):
            term(settings, name)
    assert glossary.check_name(settings, D, "Merchant Number", f"{D}/merchant_number")["problems"] == []


def test_a_term_in_the_catalogue_is_locked(settings):
    tid = term(settings)["id"]
    glossary.save_term(settings, D, {"status": "in_catalogue"}, tid)
    with pytest.raises(GlossaryError, match="changed there first"):
        glossary.save_term(settings, D, {"definition": "New words."}, tid)
    assert glossary.save_drafts(settings, D, TXN, [{"column": "merchant_account", "term": {"name": "Merchant Account Number", "definition": "x"}}])
    kept = glossary.overview(settings, D)["terms"][0]
    assert kept["definition"] == "The number of a merchant's account." and kept["status"] == "in_catalogue"
    glossary.save_term(settings, D, {"status": "draft"}, tid)
    assert glossary.save_term(settings, D, {"definition": "New words."}, tid)["status"] == "checked"


def test_a_new_state_does_not_open_the_lock(settings):
    tid = term(settings)["id"]
    glossary.save_term(settings, D, {"status": "in_catalogue"}, tid)
    for status in ("checked", "retired", "draft"):
        with pytest.raises(GlossaryError, match="changed there first"):
            glossary.save_term(settings, D, {"definition": "New words.", "status": status}, tid)
    glossary.save_term(settings, D, {"status": "draft"}, tid)
    with pytest.raises(GlossaryError, match="was in the data catalogue"):
        glossary.delete_term(settings, D, tid)


def test_a_retired_term_is_something_to_check(settings):
    tid = term(settings)["id"]
    glossary.save_column(settings, D, ACTIVITY, "merchant_account", {"term": tid})
    glossary.save_term(settings, D, {"status": "retired"}, tid)
    got = column(settings, ACTIVITY, "merchant_account")
    assert "The term Merchant Account Number is retired. Choose another one." in [x["message"] for x in got["to_check"]]
    assert {t["id"]: t["status"] for t in glossary.table_view(settings, D, ACTIVITY)["terms"]} == {tid: "retired"}
    with pytest.raises(GlossaryError, match="Bring it back"):
        term(settings)
    assert glossary.save_term(settings, D, {"status": "draft"}, tid)["status"] == "draft"


def test_the_id_of_a_term_stays_when_its_name_changes(settings):
    tid = term(settings)["id"]
    assert tid == f"{D}/merchant_account_number"
    assert glossary.save_term(settings, D, {"name": "Shop Account Number"}, tid)["id"] == tid


def test_only_a_draft_term_can_be_deleted(settings):
    tid = term(settings, definition=None)["id"]
    glossary.save_column(settings, D, TXN, "merchant_account", {"term": tid})
    glossary.delete_term(settings, D, tid)
    assert rules(settings, TXN, "merchant_account")["term"]["value"] is None
    kept = term(settings)["id"]
    with pytest.raises(GlossaryError, match="retired"):
        glossary.delete_term(settings, D, kept)


def test_the_details_of_a_table(settings):
    seen = glossary.save_table(settings, D, ACTIVITY, {"master_layer": "Enterprise master", "business_stewards": "Finance steward"})
    assert seen["details"]["master_layer"] == "Enterprise master" and seen["details"]["technical_stewards"] is None
    total = next(c for c in seen["columns"] if c["name"] == "total_signed_amount")
    assert total["calculation_needed"] and "calculation" in [x["rule"] for x in total["to_check"]]
    with pytest.raises(GlossaryError):
        glossary.save_table(settings, D, ACTIVITY, {"colour": "blue"})
