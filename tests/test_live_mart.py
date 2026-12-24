"""A live mart (D211): a small mart that works out another model again from the newest rows, without waiting for it."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import (catalog, changed_rows, job_bundle, lineage, live_model, model_steps, modelling, register, run_groups,
                        workflows)
from prism.core.model_spec import ModelSpec
from prism.core.modelling import ModelError
from prism.core.repo_link import DomainRepo
from prism.core.workflow_spec import WorkflowNode
from tests.test_day_check import sample, sql  # noqa: F401 (sample is a fixture)
from tests.test_day_check_models import CARD, DAY, TXN, D, checked, load_inputs, model, small
from tests.test_register import publish_object
from tests.test_run_groups import group
from tests.test_spark_engine import spark_ok  # noqa: F401 (a fixture)

MASTER, LIVE = "merchant_activity", "merchant_activity_live"
MASTER_PRINT = "14903274e895adb5de3ba5f8586ad3668a70cd3de5db2c5d5cecf399d6732527"  # both as they were before D211
MASTER_SQL = "f4b17312e8141b3f176278e56b4907e07321ddd4e055a8a2d6a8e45e89860b06"
VALUES = ["total_signed_amount", "transactions"]
LAST = "(SELECT MIN(transaction_id) FROM onetimetransaction)"


@pytest.fixture
def ready(settings, sample):  # noqa: F811
    load_inputs(settings)
    return settings


def live(name=LIVE, sql_text="SELECT m.merchant_account, m.total_signed_amount, m.transactions FROM m", ref=MASTER, alias="m",
         key=("merchant_account",), load=None, **over) -> dict:
    return {"domain": D, "model": name, "layer": "mart", "key": list(key),
            "inputs": [{"ref": ref, "alias": alias, "kind": "model", "read": "live"}],
            "build": {"mode": "sql", "sql": sql_text},
            "load": {"pattern": "merge", "delete_missing": True, "when_no_rows": "succeed_empty", **(load or {})}, **over}


def publish(settings, data) -> None:
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, data["model"])


def run(settings, name, engine=None):
    done = modelling.run_model(settings, D, name, engine=engine)
    assert done["status"] == "passed", done["message"]
    return done


def rows(settings, name, columns=("merchant_account", *VALUES), engine=None):
    data = modelling.model_data(settings, D, name, limit=10_000, engine=engine)["rows"]
    return sorted(tuple(str(r[c]) for c in columns) for r in data)


def built(settings, data):
    """The rows that a model gives now, without writing them."""
    found = modelling.preview(settings, D, data, limit=10_000)
    assert found["ok"], found
    return found


def refused(settings, data) -> str:
    with pytest.raises(ModelError) as exc:
        modelling.save_model(settings, D, data)
    return str(exc.value)


# A1: specs without the new fields ---------------------------------------------------------------------------------

def test_specs_that_do_not_use_it_stay_as_they_are(settings):
    """A1: no new field in the YAML, the JSON or the print of a model that does not read live."""
    for name in modelling.model_names(settings, D):
        spec, _ = modelling.load_model(settings, D, name)
        text = modelling.dump_model(spec)
        assert "run_after_load" not in text and "live" not in text
        assert "run_after_load" not in spec.model_dump_json()
        assert live_model.expanded(settings, spec) is spec
    spec, _ = modelling.load_model(settings, D, MASTER)
    assert changed_rows.model_print(spec) == MASTER_PRINT and spec.load.model_dump() == {
        "pattern": "merge", "change_detection": "record_hash", "when_no_rows": "skip", "delete_missing": False, "publish": "wap"}
    compiled = json.dumps(modelling.spark_compiled(settings, spec), sort_keys=True)
    assert hashlib.sha256(compiled.encode()).hexdigest() == MASTER_SQL


def test_the_new_fields_are_written_and_read_back(settings):
    data = live(load={"run_after_load": True})
    text = modelling.dump_model(ModelSpec.model_validate(data))
    out = yaml.safe_load(text)
    assert out["inputs"][0]["read"] == "live" and out["load"]["run_after_load"] is True
    publish(settings, data)
    assert modelling.load_model(settings, D, LIVE)[0].load.run_after_load is True


@pytest.mark.parametrize("over, message", [
    ({"layer": "master"}, "only a mart"),
    ({"inputs": [{"ref": TXN, "alias": "m", "kind": "object", "read": "live"}]}, "always read from the datalake"),
    ({"load": {"pattern": "append"}}, "adds rows"),
    ({"load": {"pattern": "merge", "rebuild": "changed", "delete_missing": True}}, "all its rows"),
    ({"load": {"pattern": "merge"}}, "removes the rows"),
    ({"inputs": [{"ref": MASTER, "alias": "m", "kind": "model"}],
      "load": {"pattern": "merge", "delete_missing": True, "run_after_load": True}}, "reads a model live"),
    ({"build": {"mode": "steps", "output": "a", "steps": [{"name": "a", "type": "sql", "sql": "SELECT * FROM m"}]}}, "in steps"),
])
def test_a_live_mart_that_cannot_work_is_refused(over, message):
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate({**live(), **over})


# A3, A5: the newest numbers ---------------------------------------------------------------------------------------

def test_new_rows_show_without_a_run_of_the_master(ready, sample):  # noqa: F811
    """A3: the live mart has the new totals, and the saved master still has the old ones."""
    run(ready, MASTER)
    before = rows(ready, MASTER)
    publish(ready, live())
    run(ready, LIVE)
    assert rows(ready, LIVE) == before and len(before) == 3
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2), transaction_type = 'sale' WHERE transaction_id = {LAST}")
    load_inputs(ready)
    done = run(ready, LIVE)
    assert rows(ready, MASTER) == before != rows(ready, LIVE)
    assert {i["ref"] for i in done["inputs"]} == {TXN, CARD}  # the saved master is not read
    run(ready, MASTER)
    assert rows(ready, LIVE) == rows(ready, MASTER)


@pytest.mark.parametrize("change", [
    f"UPDATE onetimetransaction SET transaction_type = 'refund' WHERE transaction_id = {LAST}",
    f"UPDATE onetimetransaction SET amount = 12345.67 WHERE transaction_id = {LAST}",
    f"DELETE FROM onetimetransaction WHERE transaction_id = {LAST}",
])
def test_a_refund_a_new_amount_and_a_delete(ready, sample, change):  # noqa: F811
    """A5: the same numbers as a full run of the master at that moment."""
    publish(ready, live())
    run(ready, LIVE)
    before = rows(ready, LIVE)
    sql(sample, change)
    load_inputs(ready)
    run(ready, LIVE)
    run(ready, MASTER)
    assert rows(ready, LIVE) == rows(ready, MASTER) != before


def test_a_row_that_the_sql_no_longer_gives_goes_away(ready):
    """A live mart of today only: the merchants of yesterday are removed, also when nothing is left."""
    publish(ready, live(inputs=[{"ref": MASTER, "alias": "m", "kind": "model", "read": "live", "filter": "transactions > 0"}]))
    run(ready, LIVE)
    assert len(rows(ready, LIVE)) == 3
    publish(ready, live(inputs=[{"ref": MASTER, "alias": "m", "kind": "model", "read": "live", "filter": "transactions < 0"}]))
    run(ready, LIVE)
    assert rows(ready, LIVE) == []


def test_a_run_that_changes_nothing_makes_no_save(ready):
    publish(ready, live())
    run(ready, LIVE)
    with catalog.engine_session(ready) as engine:
        saves = len(engine.catalog.load_table(f"mart.{LIVE}").snapshots())
    assert "3 unchanged" in run(ready, LIVE)["message"]
    with catalog.engine_session(ready) as engine:
        assert len(engine.catalog.load_table(f"mart.{LIVE}").snapshots()) == saves


# The one SQL ------------------------------------------------------------------------------------------------------

def same(settings, name: str, columns: str, *, key: tuple[str, ...]) -> None:
    """The live rows of a model are the rows that the model gives itself."""
    spec, _ = modelling.load_model(settings, D, name)
    alone = built(settings, spec.model_dump(mode="json"))["rows"]
    cols = [c.strip() for c in columns.split(",")]
    got = built(settings, live(sql_text=f"SELECT {columns} FROM m", ref=name, key=key))
    assert sorted(json.dumps([r[c] for c in cols]) for r in got["rows"]) == \
        sorted(json.dumps([r[c] for c in cols]) for r in alone) and alone
    assert all(i["kind"] == "object" for i in got["inputs"])


def test_every_seeded_model_gives_the_same_rows_live(ready):
    names = [n for n in modelling.model_names(ready, D)]
    for name in names:
        spec, _ = modelling.load_model(ready, D, name)
        columns = [c["name"] for c in modelling.model_detail(ready, D, name)["target_columns"]]
        same(ready, name, ", ".join(columns), key=tuple(spec.key))


def test_two_models_with_the_same_alias_do_not_mix(ready):
    """A6: `t` is the transactions in one model and the cards in the other."""
    publish(ready, small("by_card", "SELECT t.pan_id, SUM(t.amount) AS amount FROM t GROUP BY 1", ("pan_id",),
                         inputs=[{"ref": TXN, "alias": "t"}]))
    publish(ready, small("card", "WITH c AS (SELECT * FROM t) SELECT c.pan_id, c.card_scheme FROM c", ("pan_id",),
                         inputs=[{"ref": CARD, "alias": "t"}]))
    mart = live(sql_text="SELECT t.pan_id, t.amount, c.card_scheme FROM t JOIN c USING (pan_id)", key=("pan_id",),
                inputs=[{"ref": "by_card", "alias": "t", "kind": "model", "read": "live"},
                        {"ref": "card", "alias": "c", "kind": "model", "read": "live"}])
    got = {r["pan_id"]: (r["amount"], r["card_scheme"]) for r in built(ready, mart)["rows"]}
    amounts = {r["pan_id"]: r["amount"] for r in built(ready, model(ready, "by_card"))["rows"]}
    schemes = {r["pan_id"]: r["card_scheme"] for r in built(ready, model(ready, "card"))["rows"]}
    assert got == {k: (v, schemes[k]) for k, v in amounts.items() if k in schemes} and got


def test_a_model_that_reads_a_model_goes_down_to_the_objects(ready):
    publish(ready, small("daily", "SELECT txn.transaction_id, txn.merchant_account, txn.amount FROM txn",
                         inputs=[{"ref": TXN, "alias": "txn", "filter": "transaction_type = :kind"}],
                         params=[{"name": "kind", "type": "string", "default": "sale"}]))
    publish(ready, small("shop", "SELECT txn.merchant_account, SUM(txn.amount) AS amount, COUNT(*) AS n FROM txn GROUP BY 1",
                         ("merchant_account",), layer="master",
                         inputs=[{"ref": "daily", "alias": "txn", "kind": "model", "filter": "amount > :low"}],
                         params=[{"name": "low", "type": "decimal", "default": "10.5"}]))
    same(ready, "shop", "merchant_account, amount, n", key=("merchant_account",))
    spec = ModelSpec.model_validate(live(sql_text="SELECT m.merchant_account, m.amount FROM m", ref="shop"))
    whole = live_model.expanded(ready, spec)
    assert [(i.ref, i.kind, i.read, i.filter) for i in whole.inputs] == [(TXN, "object", "current", "transaction_type = 'sale'")]
    assert "10.5" in whole.build.sql and ":low" not in whole.build.sql


@pytest.mark.parametrize("text", [
    "WITH txn AS (SELECT * FROM txn WHERE amount > 5) SELECT transaction_id, amount FROM txn",
    "WITH a AS (SELECT * FROM txn), txn AS (SELECT transaction_id, amount * 2 AS amount FROM a) SELECT * FROM txn",
    "SELECT TXN.transaction_id, 'é :txn txn' AS note, \"txn\".amount FROM \"txn\" -- txn :nothing",
    "SELECT a.transaction_id, b.amount FROM txn a JOIN txn AS b ON a.transaction_id = b.transaction_id",
    "SELECT t.transaction_id, t.amount FROM txn t WHERE EXISTS (SELECT 1 FROM pan WHERE pan.pan_id = t.pan_id) "
    "AND t.amount > (SELECT AVG(amount) FROM txn)",
    "SELECT transaction_id, amount FROM txn WHERE amount > 5 UNION ALL SELECT transaction_id, -1 FROM txn WHERE amount <= 5",
    "SELECT transaction_id, amount FROM (SELECT txn.*, row_number() OVER (ORDER BY amount) AS n FROM txn) txn WHERE n < 9",
    "SELECT txn.transaction_id, CAST(:business_date AS DATE) AS day, txn.amount::DECIMAL(18, 2) AS amount FROM txn",
])
def test_names_that_look_like_an_input(ready, text):
    """A name is changed only where it is the input: not a CTE, an alias, a text or a comment."""
    publish(ready, small("tricky", text, inputs=[{"ref": TXN, "alias": "txn"}, {"ref": CARD, "alias": "pan"}]))
    columns = ", ".join(c["name"] for c in modelling.model_detail(ready, D, "tricky")["target_columns"])
    same(ready, "tricky", columns, key=("transaction_id",))


def test_a_whole_number_stays_a_decimal():
    assert model_steps.with_values("SELECT :n / 3", {"n": ("decimal", "10")}) == "SELECT CAST(10 AS DECIMAL(2, 0)) / 3"
    assert model_steps.with_values("SELECT :n", {"n": ("decimal", "-10")}) == "SELECT CAST(-10 AS DECIMAL(2, 0))"
    assert model_steps.with_values("SELECT :n", {"n": ("decimal", "10.50")}) == "SELECT 10.50"


def test_values_of_parameters_are_written_with_their_type(ready):
    kinds = [("d", "date", "2026-01-31"), ("s", "string", "it's \\ :x"), ("i", "integer", 7), ("n", "decimal", "-1.25"),
             ("b", "boolean", True)]
    publish(ready, small("typed", "SELECT txn.transaction_id, :d AS d, :s AS s, :i AS i, :n - 1 AS n, :b AS b FROM txn",
                         params=[{"name": n, "type": t, "default": v} for n, t, v in kinds]))
    same(ready, "typed", "transaction_id, d, s, i, n, b", key=("transaction_id",))


def test_a_mart_with_a_mapping_and_a_saved_table_next_to_the_live_one(ready):
    """Only the live input is worked out again. Verify still says which rows a join does not find."""
    run(ready, MASTER)
    publish(ready, small("few", "SELECT txn.merchant_account, COUNT(*) AS n FROM txn GROUP BY 1 ORDER BY 1 LIMIT 2", ("merchant_account",)))
    data = live(inputs=[{"ref": MASTER, "alias": "m", "kind": "model", "read": "live"},
                        {"ref": MASTER, "alias": "saved", "kind": "model"}, {"ref": "few", "alias": "f", "kind": "model"}],
                build={"mode": "mapping", "mapping": {
                    "primary": "m", "columns": [{"name": "merchant_account", "expr": "m.merchant_account"},
                                                {"name": "gap", "expr": "m.total_signed_amount - saved.total_signed_amount"},
                                                {"name": "n", "expr": "f.n"}],
                    "joins": [{"input": "saved", "on": [{"left": "m.merchant_account", "right": "merchant_account"}]},
                              {"input": "f", "on": [{"left": "m.merchant_account", "right": "merchant_account"}]}]}})
    found = built(ready, data)
    assert len(found["rows"]) == 3 and all(float(r["gap"]) == 0 for r in found["rows"])
    assert [w["message"] for w in found["warnings"]] == ["1 of 3 rows find no match in f (kept with empty columns)."]
    assert ("model", MASTER) in {(i["kind"], i["ref"]) for i in found["inputs"]}


def test_the_columns_that_a_run_writes_are_not_there(ready):
    """created_ts and key_hash come with a save, and a live read has no save."""
    found = modelling.preview(ready, D, live(sql_text="SELECT m.merchant_account, m.created_ts AS at FROM m"))
    assert not found["ok"] and "created_ts" in found["error"]


def test_the_published_model_is_followed_and_not_its_draft(ready):
    publish(ready, live())
    def now():
        return sorted(built(ready, live())["rows"], key=str)

    before = now()
    text = json.dumps(model(ready, MASTER)).replace("'refund'", "'R'")
    modelling.save_model(ready, D, json.loads(text))
    assert now() == before
    modelling.publish_model(ready, D, MASTER)
    assert now() != before


def test_the_job_reads_only_objects(ready):
    spec = ModelSpec.model_validate(live())
    compiled = modelling.spark_compiled(ready, spec)
    assert {i["alias"] for i in compiled["inputs"]} == {"m__txn", "m__pan"} and compiled["steps"] == []
    assert [s["name"] for s in compiled["stages"]] == [LIVE] and compiled["params"] == {"business_date": "date"}


# A7: what is refused ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("inner, message", [
    ({"load": {"pattern": "append"}}, "adds rows on each run"),
    ({"params": [{"name": "low", "type": "integer"}], "build": {"mode": "sql", "sql": "SELECT * FROM txn WHERE amount > :low"}},
     "parameter low has no default value"),
    ({"inputs": [{"ref": TXN, "alias": "txn", "read": "history"}]}, "every version"),
    ({"inputs": [{"ref": TXN, "alias": "txn", "read": "changes"}]}, "only changed rows"),
    ({"build": {"mode": "steps", "output": "b", "steps": [
        {"name": "a", "type": "sql", "sql": "SELECT * FROM txn", "compute": "athena"},
        {"name": "b", "type": "sql", "sql": "SELECT transaction_id, amount FROM a"}]}}, "Athena"),
    ({"load": {"pattern": "merge"}, "build": {
        "mode": "sql", "sql": "SELECT transaction_id, amount FROM txn WHERE CAST(updated_at AS DATE) = :business_date"}},
     "keeps the rows of earlier runs"),
])
def test_a_model_that_cannot_be_read_live(ready, inner, message):
    """A7: the message names the inner model and the reason, also when it is two models down."""
    publish(ready, small("inner_one", **{**{"sql_text": "SELECT transaction_id, amount FROM txn"}, **inner}))
    said = refused(ready, live(sql_text="SELECT m.transaction_id, m.amount FROM m", ref="inner_one", key=("transaction_id",)))
    assert "inner_one" in said and message in said, said
    publish(ready, small("outer_one", "SELECT i.transaction_id, i.amount FROM i",
                         inputs=[{"ref": "inner_one", "alias": "i", "kind": "model"}]))
    said = refused(ready, live(sql_text="SELECT m.transaction_id, m.amount FROM m", ref="outer_one", key=("transaction_id",)))
    assert "inner_one" in said and message in said, said


def test_a_model_that_changes_later_stops_the_run_with_the_reason(ready):
    publish(ready, small(sql_text="SELECT transaction_id, amount FROM txn"))
    publish(ready, live(sql_text="SELECT m.transaction_id, m.amount FROM m", ref="daily", key=("transaction_id",)))
    run(ready, LIVE)
    publish(ready, small(sql_text="SELECT transaction_id, amount FROM txn", load={"pattern": "append"}))
    done = modelling.run_model(ready, D, LIVE)
    assert done["status"] == "failed" and "daily" in done["message"] and "adds rows" in done["message"]


TWICE = "SELECT transaction_id, currency_code, amount FROM txn UNION ALL SELECT transaction_id, currency_code, amount + 1 FROM txn"


@pytest.mark.parametrize("tests", [{"generated": ["key_not_null"]}, {"generated": ["key_unique"]}])
def test_a_followed_model_that_gives_a_key_twice_stops_the_run(ready, tests):
    """Its table keeps one row for each key, or it does not write at all, so its SQL would give other totals."""
    publish(ready, small("twice", TWICE, layer="master", tests=tests, load={"pattern": "merge", "delete_missing": True}))
    publish(ready, live_model.make(ready, D, "twice", values=["amount"], key=["currency_code"])["spec"])
    done = modelling.run_model(ready, D, "twice_live")
    assert done["status"] == "failed" and "twice" in done["message"], done
    assert "twice gives 40 keys more than once" in done["message"] and "Correct twice" in done["message"]


def test_a_base_behind_it_that_gives_a_key_twice_stops_the_run(ready):
    publish(ready, small("twice", TWICE, tests={"generated": []}, load={"pattern": "merge", "delete_missing": True}))
    publish(ready, small("total", "SELECT currency_code, SUM(amount) AS amount FROM t GROUP BY 1", ("currency_code",), layer="master",
                         inputs=[{"ref": "twice", "alias": "t", "kind": "model"}]))
    publish(ready, live_model.make(ready, D, "total", values=["amount"])["spec"])
    done = modelling.run_model(ready, D, "total_live")
    assert done["status"] == "failed" and any("twice" in t["message"] and t["status"] == "failed" for t in done["tests"]), done


def test_an_empty_and_a_blank_key_are_the_same_key(ready):
    text = "SELECT CASE WHEN n = 1 THEN '' WHEN n > 2 THEN CAST(transaction_id AS VARCHAR) END AS transaction_id, amount FROM (SELECT *, row_number() OVER (ORDER BY transaction_id) AS n FROM txn)"
    publish(ready, small("blank", text, layer="master", tests={"generated": []}, load={"pattern": "full"}))
    publish(ready, live(sql_text="SELECT m.transaction_id, m.amount FROM m", ref="blank", key=("transaction_id",)))
    assert modelling.run_model(ready, D, LIVE)["status"] == "failed"


def test_a_model_built_in_steps_over_a_model(ready):
    publish(ready, small("daily", "SELECT txn.transaction_id, txn.merchant_account, txn.amount, txn.updated_at FROM txn"))
    steps = [{"name": "last", "type": "latest_per_key", "from": "d", "partition_by": ["merchant_account"], "order_by": ["updated_at desc", "transaction_id"]},
             {"name": "out", "type": "sql", "sql": "SELECT merchant_account, amount FROM last"}]
    data = small("newest", key=("merchant_account",), layer="master", inputs=[{"ref": "daily", "alias": "d", "kind": "model"}])
    publish(ready, {**data, "build": {"mode": "steps", "steps": steps, "output": "out"}})
    run(ready, "daily")
    run(ready, "newest")
    publish(ready, live(sql_text="SELECT m.merchant_account, m.amount FROM m", ref="newest"))
    run(ready, LIVE)
    assert rows(ready, LIVE, ("merchant_account", "amount")) == rows(ready, "newest", ("merchant_account", "amount"))


def test_a_column_that_only_a_saved_table_has_is_named(ready):
    publish(ready, small("daily", "SELECT txn.transaction_id, txn.amount FROM txn"))
    run(ready, "daily")
    publish(ready, small("newest", "SELECT d.transaction_id, d.updated_ts AS seen FROM d", layer="master",
                         inputs=[{"ref": "daily", "alias": "d", "kind": "model"}]))
    message = refused(ready, live(sql_text="SELECT m.transaction_id, m.seen FROM m", ref="newest", key=("transaction_id",)))
    assert "newest" in message and "updated_ts" in message and "saved table" in message


# A8: the run after a load -----------------------------------------------------------------------------------------

def load(settings, name=TXN, **kw):
    return catalog.run_object(settings, catalog.load_object(settings, D, name), business_date=DAY, **kw)


def test_a_load_runs_the_live_mart(ready, sample):  # noqa: F811
    publish(ready, live(load={"run_after_load": True}))
    publish(ready, live("not_asked"))
    modelling.save_model(ready, D, live("only_a_draft", load={"run_after_load": True}))
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    out = load(ready)
    assert out[-1]["status"] == "succeeded"
    assert [(r["model"], r["status"]) for r in out[-1]["live_marts"]] == [(LIVE, "passed")]
    first = modelling.model_detail(ready, D, LIVE)["runs"][0]
    assert first["started_by"] == f"load of {TXN}" and first["started"] >= out[-1]["finished"]
    run(ready, MASTER)
    assert rows(ready, LIVE) == rows(ready, MASTER)
    assert not modelling.model_detail(ready, D, "not_asked")["runs"] and not modelling.model_detail(ready, D, "only_a_draft")["runs"]
    again = load(ready)  # the same file: nothing new, so nothing to do
    assert again[-1]["status"] == "skipped_already_loaded" and "live_marts" not in again[-1]
    assert len(modelling.model_detail(ready, D, LIVE)["runs"]) == 1


def test_a_load_of_another_object_does_not_run_it(ready):
    publish(ready, live(load={"run_after_load": True}))
    assert "live_marts" not in load(ready, "adyen_settlement_detail", sample="clean")[-1]


@pytest.mark.parametrize("break_it", ["the model behind it", "an error that PRISM does not expect"])
def test_a_live_mart_that_fails_never_fails_the_load(ready, sample, monkeypatch, break_it):  # noqa: F811
    """A8: the load is good, the mart shows the error, and its old rows stay."""
    publish(ready, small("shop", "SELECT txn.merchant_account, SUM(txn.amount) AS amount FROM txn GROUP BY 1", ("merchant_account",)))
    publish(ready, live(sql_text="SELECT m.merchant_account, m.amount FROM m", ref="shop", load={"run_after_load": True}))
    run(ready, LIVE)
    before = rows(ready, LIVE, ("merchant_account", "amount"))
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    if break_it.startswith("the model"):
        publish(ready, small("shop", "SELECT txn.merchant_account, SUM(txn.amount) AS total FROM txn GROUP BY 1", ("merchant_account",)))
    else:
        monkeypatch.setattr(modelling, "_build", lambda *a, **kw: 1 / 0)
    out = load(ready)
    assert out[-1]["status"] == "succeeded" and out[-1]["live_marts"][0]["status"] == "failed"
    monkeypatch.undo()
    detail = modelling.model_detail(ready, D, LIVE)
    assert detail["runs"][0]["status"] == "failed" and detail["runs"][0]["message"] and len(detail["runs"]) == 2
    assert rows(ready, LIVE, ("merchant_account", "amount")) == before


def test_a_model_that_a_live_mart_follows_is_not_deleted(ready):
    publish(ready, small("shop", "SELECT txn.merchant_account, SUM(txn.amount) AS amount FROM txn GROUP BY 1", ("merchant_account",)))
    publish(ready, live(sql_text="SELECT m.merchant_account, m.amount FROM m", ref="shop"))
    with pytest.raises(ModelError, match=LIVE):
        modelling.delete_model(ready, D, "shop")


def test_the_published_live_mart_counts_and_not_only_its_draft(ready):
    publish(ready, small("shop", "SELECT txn.merchant_account, SUM(txn.amount) AS amount FROM txn GROUP BY 1", ("merchant_account",)))
    publish(ready, live(sql_text="SELECT m.merchant_account, m.amount FROM m", ref="shop"))
    modelling.save_model(ready, D, live())  # the draft follows another model
    with pytest.raises(ModelError, match=LIVE):
        modelling.delete_model(ready, D, "shop")


def test_the_run_is_for_the_newest_business_date_that_was_loaded(ready, sample):  # noqa: F811
    """The day before is loaded after midnight, and an old day that is loaded again does not take the mart back."""
    data = live_model.make(ready, D, MASTER, values=VALUES, where="etl_business_date = :business_date")["spec"]
    publish(ready, data)
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    load(ready)
    done = modelling.model_detail(ready, D, LIVE)["runs"][0]
    assert done["params"]["business_date"] == DAY.isoformat() and done["rows_out"] == 3
    modelling.run_model(ready, D, MASTER, params={"business_date": DAY})
    assert checked(ready, LIVE)["word"] == "same"
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    catalog.run_object(ready, catalog.load_object(ready, D, TXN), business_date=DAY - timedelta(days=3))
    assert modelling.model_detail(ready, D, LIVE)["runs"][0]["params"]["business_date"] == DAY.isoformat()
    assert run(ready, LIVE)["params"]["business_date"] == DAY.isoformat()  # and when a person starts it


def test_a_master_that_ran_for_another_day_is_behind_and_not_different(ready):
    publish(ready, live_model.make(ready, D, MASTER, values=VALUES, where="etl_business_date = :business_date")["spec"])
    run(ready, LIVE)
    other = (DAY - timedelta(days=1)).isoformat()
    modelling.run_model(ready, D, MASTER, params={"business_date": other})
    result = checked(ready, LIVE)
    assert result["word"] == "behind" and other in result["reason"] and f"Run {MASTER} for {DAY}" in result["reason"], result
    modelling.run_model(ready, D, MASTER, params={"business_date": DAY})
    assert checked(ready, LIVE)["word"] == "same"


def test_an_object_that_the_mart_reads_itself_also_starts_it(ready, sample):  # noqa: F811
    publish(ready, small("cards", "SELECT pan.pan_id, pan.card_scheme FROM pan", ("pan_id",), inputs=[{"ref": CARD, "alias": "pan"}]))
    data = live(sql_text="SELECT txn.transaction_id, txn.amount, m.card_scheme FROM txn LEFT JOIN m ON m.pan_id = txn.pan_id",
                ref="cards", key=("transaction_id",), load={"run_after_load": True})
    publish(ready, {**data, "inputs": [{"ref": TXN, "alias": "txn"}, *data["inputs"]]})
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    assert [r["model"] for r in load(ready)[-1]["live_marts"]] == [LIVE]
    assert {x["ref"] for x in modelling.model_detail(ready, D, LIVE)["live"]["sources"]} == {TXN, CARD}


def test_one_live_mart_that_breaks_does_not_stop_the_others(ready, sample, monkeypatch):  # noqa: F811
    for name in ("a_live", "b_live"):
        publish(ready, live(name, load={"run_after_load": True}))
    really = modelling.run_model
    monkeypatch.setattr(modelling, "run_model", lambda s, d, name, **kw: 1 / 0 if name == "a_live" else really(s, d, name, **kw))
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    out = load(ready)[-1]
    assert out["status"] == "succeeded" and [(r["model"], r["status"]) for r in out["live_marts"]] == [("a_live", "failed"), ("b_live", "passed")]


def test_the_group_run_is_on_record_before_its_live_marts(ready, sample, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(live_model, "after_loads", lambda s, d, loads, engine: seen.append(
        [r["status"] for r in run_groups.group_detail(s, d, "cards")["runs"]]) or [{"model": LIVE, "status": "passed", "message": ""}])
    run_groups.save_draft(ready, D, "cards", group(members=[TXN, CARD]))
    out = run_groups.run_group(ready, D, "cards", business_date=DAY, force=True)
    assert seen == [["succeeded"]]
    kept = run_groups.group_detail(ready, D, "cards")["runs"]
    assert len(kept) == 1 and kept[0]["live_marts"] == out["live_marts"]


def test_a_group_that_is_deleted_during_its_live_marts(ready, sample, monkeypatch):  # noqa: F811
    def after(s, d, loads, engine):
        run_groups._paths(s, d, "cards")["runs"].unlink()
        return [{"model": LIVE, "status": "passed", "message": ""}]

    monkeypatch.setattr(live_model, "after_loads", after)
    run_groups.save_draft(ready, D, "cards", group(members=[TXN, CARD]))
    assert run_groups.run_group(ready, D, "cards", business_date=DAY, force=True)["status"] == "succeeded"


def test_the_command_line_runs_them_too(ready, sample, monkeypatch, capsys):  # noqa: F811
    from prism import cli

    monkeypatch.setattr(live_model, "after_loads", lambda s, d, loads, engine: [{"model": f"after {o}", "status": "passed", "message": "Done."} for o in loads])
    spec = catalog.load_object(ready, D, "adyen_settlement_detail")
    cli._run_live_marts(ready, spec, [], None)
    assert "live mart after adyen_settlement_detail: passed. Done." in capsys.readouterr().out


def test_a_run_group_runs_the_live_mart_once_at_the_end(ready, sample):  # noqa: F811
    publish(ready, live(load={"run_after_load": True}))
    run_groups.save_draft(ready, D, "cards", group(members=[TXN, CARD]))
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    out = run_groups.run_group(ready, D, "cards", business_date=DAY, force=True)
    assert [r["model"] for r in out["live_marts"]] == [LIVE]
    assert len(modelling.model_detail(ready, D, LIVE)["runs"]) == 1


# A4: the end of day check -----------------------------------------------------------------------------------------

def test_the_end_of_day_check_compares_with_the_saved_master(ready, sample):  # noqa: F811
    """A4: Behind while the master is the older one, and Same after it ran."""
    run(ready, MASTER)
    made = live_model.make(ready, D, MASTER, values=VALUES)
    assert made["spec"]["model"] == LIVE
    publish(ready, {**made["spec"], "load": {**made["spec"]["load"], "run_after_load": False}})  # here the test runs it
    run(ready, LIVE)
    assert checked(ready, LIVE)["word"] == "same"
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2), transaction_type = 'sale' WHERE transaction_id = {LAST}")
    load_inputs(ready)
    result = checked(ready, LIVE)  # both are from before the load
    assert result["word"] == "behind" and TXN in result["reason"] and "Run it, then check" in result["reason"]
    run(ready, LIVE)
    result = checked(ready, LIVE)
    assert result["word"] == "behind", result
    assert result["reason"].startswith(f"{MASTER} has not run since {TXN} was loaded. Run {MASTER}, then check.")
    assert {ln["line"]: ln["word"] for ln in result["lines"]} == {"total_signed_amount": "different", "transactions": "same"}
    run(ready, MASTER)
    result = checked(ready, LIVE)
    assert result["word"] == "same" and [ln["word"] for ln in result["lines"]] == ["same", "same"], result


def test_the_check_finds_a_live_mart_that_is_wrong(ready):
    modelling.run_model(ready, D, MASTER, params={"business_date": DAY})
    data = live_model.make(ready, D, MASTER, values=["total_signed_amount"])["spec"]
    text = json.dumps(data).replace("m.total_signed_amount", "m.total_signed_amount + 1 AS total_signed_amount", 1)
    publish(ready, json.loads(text))
    run(ready, LIVE)
    result = checked(ready, LIVE)
    assert result["word"] == "different" and result["lines"][0]["difference"] == "3.00", result


def test_new_logic_in_the_master_is_behind_until_both_ran(ready):
    run(ready, MASTER)
    publish(ready, live_model.make(ready, D, MASTER, values=VALUES)["spec"])
    run(ready, LIVE)
    publish(ready, json.loads(json.dumps(model(ready, MASTER)).replace("'refund'", "'R'")))
    result = checked(ready, LIVE)
    assert result["word"] == "not_checked" and "or a model that it follows, was changed after the run" in result["reason"]
    run(ready, LIVE)
    result = checked(ready, LIVE)
    assert result["word"] == "behind" and f"{MASTER} was changed after its last run" in result["reason"], result
    run(ready, MASTER)
    assert checked(ready, LIVE)["word"] == "same"


def test_a_model_that_cannot_be_read_live_any_more_says_so(ready):
    publish(ready, small(sql_text="SELECT transaction_id, amount FROM txn", layer="master"))
    publish(ready, live_model.make(ready, D, "daily", values=["amount"])["spec"])
    run(ready, "daily_live")
    publish(ready, small(sql_text="SELECT transaction_id, amount FROM txn", layer="master", load={"pattern": "append"}))
    result = checked(ready, "daily_live")
    assert result["word"] == "not_checked" and "adds rows" in result["reason"], result


def test_a_draft_that_ran_has_to_be_published_first(ready):
    run(ready, MASTER)
    publish(ready, live_model.make(ready, D, MASTER, values=VALUES)["spec"])
    run(ready, LIVE)
    modelling.save_model(ready, D, json.loads(json.dumps(model(ready, MASTER)).replace("'refund'", "'R'")))
    run(ready, MASTER)  # builds the draft
    result = checked(ready, LIVE)
    assert result["word"] == "behind" and "Publish the draft or discard it" in result["reason"], result


def test_a_followed_model_whose_last_run_wrote_nothing(ready):
    publish(ready, small("big", "SELECT transaction_id, amount FROM txn WHERE amount > 0", layer="master", load={"pattern": "merge"}))
    run(ready, "big")
    publish(ready, small("big", "SELECT transaction_id, amount FROM txn WHERE amount < 0", layer="master", load={"pattern": "merge"}))
    assert modelling.run_model(ready, D, "big")["status"] == "skipped"
    publish(ready, live_model.make(ready, D, "big", values=["amount"])["spec"])
    run(ready, "big_live")
    result = checked(ready, "big_live")
    assert result["word"] == "behind" and "The last run of big wrote nothing" in result["reason"], result


def test_a_draft_of_the_master_does_not_change_the_date(ready):
    """Only the published version says which objects are behind the mart, also for the day of the check."""
    publish(ready, small("shop", "SELECT txn.merchant_account, SUM(txn.amount) AS amount FROM txn GROUP BY 1", ("merchant_account",), layer="master"))
    publish(ready, live_model.make(ready, D, "shop", values=["amount"])["spec"])
    run(ready, "shop")
    catalog.run_object(ready, catalog.load_object(ready, D, CARD), business_date=DAY + timedelta(days=1), force=True)
    data = model(ready, "shop")
    modelling.save_model(ready, D, {**data, "inputs": [*data["inputs"], {"ref": CARD, "alias": "pan"}]})
    assert run(ready, "shop_live")["params"]["business_date"] == DAY.isoformat()
    assert checked(ready, "shop_live")["word"] == "same"


def test_a_followed_model_that_asks_for_the_month_end(ready):
    text = "SELECT txn.merchant_account, SUM(CASE WHEN :is_month_end THEN 0 ELSE txn.amount END) AS amount FROM txn GROUP BY 1"
    publish(ready, small("shop", text, ("merchant_account",), layer="master"))
    publish(ready, live_model.make(ready, D, "shop", values=["amount"])["spec"])
    run(ready, "shop_live")
    modelling.run_model(ready, D, "shop", params={"business_date": "2026-11-30"})
    result = checked(ready, "shop_live")
    assert result["word"] == "behind" and "shop ran for 2026-11-30" in result["reason"], result


def test_another_day_is_named_also_when_an_object_of_the_mart_is_newer(ready, sample):  # noqa: F811
    text = "SELECT txn.pan_id, SUM(txn.amount) + day(:business_date) AS amount FROM txn GROUP BY 1"
    publish(ready, small("shop", text, ("pan_id",), layer="master"))
    data = live(sql_text="SELECT pan.pan_id, m.amount FROM pan JOIN m ON m.pan_id = pan.pan_id", ref="shop", key=("pan_id",),
                day_check={"lines": [{"name": "amount", "input": "m", "input_value": "SUM(amount)", "table_value": "SUM(amount)"}]})
    publish(ready, {**data, "inputs": [{"ref": CARD, "alias": "pan"}, *data["inputs"]]})
    run(ready, LIVE)
    modelling.run_model(ready, D, "shop", params={"business_date": "2026-12-22"})
    assert checked(ready, LIVE)["word"] == "behind"
    sql(sample, "UPDATE paninfo SET card_scheme = 'new' WHERE pan_id = (SELECT MIN(pan_id) FROM paninfo)")
    load(ready, CARD)
    result = checked(ready, LIVE)
    assert result["word"] == "behind" and "shop ran for 2026-12-22" in result["reason"], result


def test_a_later_run_that_failed_does_not_hide_equal_numbers(ready, sample):  # noqa: F811
    publish(ready, small("shop", "SELECT txn.merchant_account, SUM(txn.amount) * :rate AS amount FROM txn GROUP BY 1", ("merchant_account",),
                         layer="master", params=[{"name": "rate", "type": "integer", "default": 1}]))
    publish(ready, live_model.make(ready, D, "shop", values=["amount"])["spec"])
    run(ready, "shop")
    run(ready, "shop_live")
    assert modelling.run_model(ready, D, "shop", params={"rate": "many"})["status"] == "failed"
    result = checked(ready, "shop_live")
    assert result["word"] == "same", result
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    load_inputs(ready)
    run(ready, "shop_live")
    result = checked(ready, "shop_live")
    assert result["word"] == "behind" and "The last run of shop failed" in result["reason"], result


def test_a_draft_that_never_ran_is_not_named(ready):
    run(ready, MASTER)
    publish(ready, live_model.make(ready, D, MASTER, values=VALUES)["spec"])
    publish(ready, json.loads(json.dumps(model(ready, MASTER)).replace("'refund'", "'R'")))
    run(ready, LIVE)
    modelling.save_model(ready, D, json.loads(json.dumps(model(ready, MASTER)).replace("'R'", "'S'")))
    result = checked(ready, LIVE)
    assert "used its draft" not in result["reason"] and "Publish the draft or discard it" in result["reason"], result


def test_a_master_that_never_ran(ready):
    publish(ready, live_model.make(ready, D, MASTER, values=VALUES)["spec"])
    run(ready, LIVE)
    result = checked(ready, LIVE)
    assert result["word"] == "behind" and f"{MASTER} has not run yet" in result["reason"], result


def test_a_saved_base_between_the_objects_and_the_master_is_named(ready, sample):  # noqa: F811
    publish(ready, small("daily", "SELECT txn.transaction_id, txn.merchant_account, txn.amount FROM txn"))
    publish(ready, small("shop", "SELECT d.merchant_account, SUM(d.amount) AS amount FROM d GROUP BY 1", ("merchant_account",),
                         layer="master", inputs=[{"ref": "daily", "alias": "d", "kind": "model"}]))
    run(ready, "daily")
    run(ready, "shop")
    publish(ready, live_model.make(ready, D, "shop", values=["amount"])["spec"])
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    load_inputs(ready)
    run(ready, "shop_live")
    result = checked(ready, "shop_live")
    assert result["word"] == "behind" and f"daily has not run since {TXN} was loaded" in result["reason"], result
    run(ready, "daily")
    result = checked(ready, "shop_live")
    assert result["word"] == "behind" and "shop has not run since daily" in result["reason"], result
    run(ready, "shop")
    assert checked(ready, "shop_live")["word"] == "same"


# Make a live mart -------------------------------------------------------------------------------------------------

def test_make_a_live_mart(ready):
    detail = live_model.make(ready, D, MASTER, values=VALUES)
    assert detail["status"] == "draft"
    spec = yaml.safe_load(detail["yaml"])
    assert spec["inputs"] == [{"ref": MASTER, "alias": "m", "kind": "model", "read": "live"}]
    assert (spec["layer"], spec["key"], spec["freshness_tier"]) == ("mart", ["merchant_account"], "near_real_time")
    assert spec["load"]["run_after_load"] and spec["load"]["delete_missing"] and spec["load"]["when_no_rows"] == "succeed_empty"
    assert [c["name"] for c in spec["columns"]] == ["merchant_account", *VALUES, "etl_business_date"]
    assert spec["day_check"]["lines"] == [
        {"name": v, "input": "m", "input_value": f"SUM({v})", "table_value": f"SUM({v})"} for v in VALUES]


def test_fewer_keys_add_the_values_up(ready):
    """One row for each currency from a table with one row for each transaction."""
    publish(ready, {**model(ready, "card_transaction"), "model": "cards", "layer": "master"})
    detail = live_model.make(ready, D, "cards", key=["currency_code"], values=["signed_amount"], name="card_now",
                             where="signed_amount > 0")
    spec = detail["spec"]
    assert spec["key"] == ["currency_code"] and "GROUP BY" in spec["build"]["sql"] and spec["inputs"][0]["filter"] == "signed_amount > 0"
    modelling.publish_model(ready, D, "card_now")
    run(ready, "cards")
    run(ready, "card_now")
    assert checked(ready, "card_now")["word"] == "same"


def test_a_text_or_a_time_is_compared_by_its_values(ready):
    lines = live_model.make(ready, D, MASTER, values=["last_transaction_ts"])["spec"]["day_check"]["lines"]
    assert lines[0]["input_value"] == "COUNT(DISTINCT last_transaction_ts)" == lines[0]["table_value"]


@pytest.mark.parametrize("ask, message", [
    ({"values": []}, "at least one value"),
    ({"values": ["nope"]}, "no column nope"),
    ({"values": VALUES, "key": []}, "at least one column"),
    ({"values": ["merchant_account"]}, "both a key and a value"),
    ({"values": VALUES, "where": "nope = 1"}, "nope"),
    ({"values": VALUES, "where": "SUM(transactions) > 1"}, "condition on one row"),
    ({"values": VALUES, "name": MASTER}, "already"),
    ({"values": VALUES, "name": "Not Good"}, "snake_case"),
    ({"values": ["card_schemes"], "key": ["transactions"]}, "cannot be added up"),
])
def test_an_ask_that_cannot_work(ready, ask, message):
    with pytest.raises((ModelError, ValidationError), match=message):
        live_model.make(ready, D, MASTER, **ask)
    assert modelling.model_names(ready, D) == [n for n in modelling.model_names(ready, D) if "live" not in n]


def test_only_a_published_master_or_mart(ready):
    modelling.save_model(ready, D, small("new_one", layer="master"))
    with pytest.raises(ModelError, match="Publish new_one first"):
        live_model.make(ready, D, "new_one", values=["amount"])
    publish(ready, small("a_base"))
    with pytest.raises(ModelError, match="master or a mart"):
        live_model.make(ready, D, "a_base", values=["amount"])


def test_the_api(ready):
    client = TestClient(create_app(ready))
    url = f"/api/domains/{D}/models/{MASTER}/live"
    made = client.post(url, json={"values": VALUES})
    assert made.status_code == 200 and made.json()["spec"]["model"] == LIVE
    again = client.post(url, json={"values": VALUES})
    assert again.status_code == 409 and "already" in again.json()["detail"]


# A10: what the page says -------------------------------------------------------------------------------------------

def test_the_page_says_up_to_when(ready):
    publish(ready, live(load={"run_after_load": True}, freshness_tier="near_real_time"))
    detail = modelling.model_detail(ready, D, LIVE)
    assert detail["live"]["follows"] == [{"model": MASTER, "layer": "master"}] and detail["live"]["data_up_to"] is None
    ended = {n: catalog.runs_for(ready, catalog.load_object(ready, D, n))[0]["finished"] for n in (TXN, CARD)}
    run(ready, LIVE)
    out = modelling.model_detail(ready, D, LIVE)["live"]
    assert out["data_up_to"] == max(ended.values()) and {s["ref"]: s["loaded"] for s in out["sources"]} == ended
    assert out["slow"] is None and "live" not in modelling.model_detail(ready, D, MASTER)


def test_a_run_that_takes_longer_than_the_refresh_gets_a_warning(ready):
    publish(ready, live(freshness_tier="near_real_time", refresh={"every": "5 minutes"}))
    run(ready, LIVE)
    path = modelling._paths(ready, D, LIVE)["runs"]  # noqa: SLF001
    record = json.loads(path.read_text(encoding="utf-8"))
    record["started"] = "2026-12-24T10:00:00+00:00"
    record["finished"] = "2026-12-24T10:07:00+00:00"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    said = modelling.model_detail(ready, D, LIVE)["live"]["slow"]
    assert said == ("The last run took 7 minutes, and new numbers are expected every 5 minutes. Choose fewer values, or a simpler "
                    "model to follow.")


def flags(settings, name):
    row = next(r for r in register.register(settings, D)["tables"] if r["name"] == name and r["kind"] == "model")
    return {f["code"]: f["message"] for f in row["flags"]}


def test_the_register_looks_at_the_objects_behind(ready):
    publish(ready, {**model(ready, MASTER), "freshness_tier": "end_of_day"})
    publish(ready, live(freshness_tier="near_real_time"))
    for name in (TXN, CARD):
        publish_object(ready, name, freshness_tier="near_real_time")
    assert "slow_input" not in flags(ready, LIVE)  # the master is slow, and it is not read
    publish_object(ready, TXN, freshness_tier="end_of_day")
    assert TXN in flags(ready, LIVE)["slow_input"] and MASTER not in flags(ready, LIVE)["slow_input"]


def test_a_live_mart_with_many_values_gets_a_flag(ready):
    values = [f"amount_{n}" for n in range(11)]
    publish(ready, small("wide", "SELECT txn.transaction_id, " + ", ".join(f"txn.amount + {n} AS amount_{n}" for n in range(11))
                         + " FROM txn", layer="master"))
    publish(ready, live_model.make(ready, D, "wide", values=values)["spec"])
    assert "11 values" in flags(ready, "wide_live")["many_live_values"]
    publish(ready, live_model.make(ready, D, "wide", values=values[:10], name="fewer")["spec"])
    assert "many_live_values" not in flags(ready, "fewer")


# Others that read a model's inputs --------------------------------------------------------------------------------

def test_a_workflow_waits_for_the_objects_and_not_for_the_master(ready):
    publish(ready, live())
    node = WorkflowNode(name="now", model=LIVE)
    assert workflows._reads(ready, D, node) == {("object", TXN), ("object", CARD)}  # noqa: SLF001


def test_the_lineage_names_the_model_that_is_followed(ready):
    publish(ready, live())
    graph = lineage.graph(ready, D)
    assert not graph.tables[lineage.table_id(D, LIVE, "mart")]["problem"]
    column = (lineage.table_id(D, LIVE, "mart"), "transactions")
    assert [e.source for e in graph.edges if e.target == column] == [(lineage.table_id(D, MASTER, "master"), "transactions")]


def test_changed_rows_are_not_offered(ready):
    found = modelling.changed_rows_options(ready, D, live())
    assert not found["possible"] and "all its rows" in found["reason"]


def test_a_live_mart_waits_with_its_pull_request(ready):
    """The job config for AWS is a later part, so nothing half ready leaves PRISM."""
    spec = ModelSpec.model_validate(live())
    repo = DomainRepo(repo="a/b", root="data/prism")
    said = job_bundle.model_reasons(ready, spec, "0.12.0", repo, job_bundle.MODEL_ADAPTER)
    assert any("reads a model live" in r for r in said)


# A9: both engines --------------------------------------------------------------------------------------------------

def test_both_engines_give_the_same_rows(spark_ok, ready, sample):  # noqa: F811
    load_inputs(ready, engine="spark")
    publish(ready, live_model.make(ready, D, MASTER, values=[*VALUES, "last_transaction_ts"])["spec"])
    run(ready, LIVE)
    run(ready, LIVE, engine="spark")
    columns = ("merchant_account", *VALUES, "last_transaction_ts", "etl_business_date")
    here, there = rows(ready, LIVE, columns), rows(ready, LIVE, columns, engine="spark")
    assert here == there and len(here) == 3
    sql(sample, f"UPDATE onetimetransaction SET amount = ROUND(amount + 1000, 2) WHERE transaction_id = {LAST}")
    out = load(ready, engine="spark")
    assert out[-1]["live_marts"] == [{"model": LIVE, "status": "passed", "message": out[-1]["live_marts"][0]["message"]}]
    assert rows(ready, LIVE, columns) == here != rows(ready, LIVE, columns, engine="spark")
    load(ready)
    assert rows(ready, LIVE, columns) == rows(ready, LIVE, columns, engine="spark")
    publish(ready, small("twice", TWICE, layer="master", tests={"generated": []}, load={"pattern": "merge", "delete_missing": True}))
    publish(ready, live_model.make(ready, D, "twice", values=["amount"], key=["currency_code"])["spec"])
    done = modelling.run_model(ready, D, "twice_live", engine="spark")
    assert done["status"] == "failed" and "twice gives 40 keys more than once" in done["message"], done
