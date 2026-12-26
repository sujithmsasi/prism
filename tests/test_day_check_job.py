"""The end of day check in the job configs (D210): the SQL that LUMEN runs in AWS for both sides of each number."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from decimal import Decimal

import duckdb
import pytest
import sqlglot

from prism.core import catalog, day_check_job, domain_publish, job_bundle, modelling
from prism.core.model_spec import ModelSpec
from prism.core.run_group_spec import RunGroupSpec
from prism.core.spec import ObjectSpec
from tests.test_day_check import DAY, NAMED, TXN, cdc_loaded, checked, incremental, sample, terms, txn, with_check  # noqa: F401
from tests.test_day_check_models import AMOUNT, D, KIND, LINE, ROWS, label, load_inputs, model, ready, run, small  # noqa: F401
from tests.test_day_check_models import checked as checked_model
from tests.test_domain_publish import REPO, _run_checks, _write_repo, link, repo_of
from tests.test_spark_engine import spark_ok  # noqa: F401 (a fixture)


def object_job(settings, spec, **kw) -> dict:
    link(settings, REPO)
    return job_bundle.render(settings, spec, repo_of(settings), **kw)


def lake(settings, layer, name):
    with catalog.engine_session(settings, "local") as engine:
        return engine.load_arrow(layer, name)


def ask(sql: str, **tables) -> list[dict]:
    """Spark SQL of a block, run in DuckDB."""
    con = duckdb.connect()
    for name, data in tables.items():
        con.register(name, data)
    return con.execute(sqlglot.transpile(sql, read="spark", write="duckdb")[0]).to_arrow_table().to_pylist()


# Objects -----------------------------------------------------------------------------------------------------------

def test_an_object_without_the_setting_is_published_as_before(settings):
    bundle = object_job(settings, txn(settings))
    assert "day_check" not in bundle.job and not any("end of day check" in w for w in bundle.warnings)


def test_a_database_object_has_sql_for_both_sides(settings, sample):  # noqa: F811
    """A16: both texts give the numbers that the check in PRISM shows."""
    spec = with_check(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    block = object_job(settings, spec).job["day_check"]
    assert block["contract"] == "prism-day-check-job/v1" and block["kind"] == "object"
    assert block["digest"] == job_bundle.compiled_digest(block)
    assert (block["source"]["kind"], block["target"]["table"]) == ("database", f"datalake.{spec.table_name}")
    with sqlite3.connect(sample / "finance.aps.db") as con:
        con.row_factory = sqlite3.Row
        text = block["source"]["sql"].replace('"aps".', "")
        source = {r["group_value"]: dict(r) for r in con.execute(text)}  # by the names in `lines`, as LUMEN reads them
    target = {r["group_value"]: r for r in ask(block["target"]["sql"], table_rows=lake(settings, "datalake", spec.table_name))}
    shown = {(ln["line"], ln["group"]): ln for ln in checked(settings, spec)["lines"]}
    assert [ln["name"] for ln in block["lines"]] == ["rows", *NAMED["totals"]]
    assert sum(r["row_count"] for r in target.values()) == int(shown["rows", None]["target"])
    decimals = block["lines"][1]["decimals"]
    for group, row in target.items():
        want = Decimal(shown["amount", group]["target"])
        assert row["total_1"] == want and round(Decimal(str(source[group]["total_1"])), decimals) == want
        assert source[group]["row_count"] == row["row_count"]
    assert block["split"] == {"column": "currency_code", "type": spec.column("currency_code").type}


def test_files_are_compared_by_the_keys_that_landed(settings):
    job = object_job(settings, terms()).job["day_check"]
    assert job["source"]["kind"] == "landed_files" and job["source"]["rows"] == "last_row_of_each_key"
    assert "FROM landed_rows" in job["source"]["sql"] and "key_hash IN (SELECT key_hash FROM landed_rows)" in job["target"]["sql"]
    whole = object_job(settings, terms(load_mode="full_file")).job["day_check"]
    assert whole["source"]["rows"] == "last_full_file" and "landed_rows" not in whole["target"]["sql"]
    each = object_job(settings, terms(datalake={"history": "append"})).job["day_check"]
    assert each["source"]["rows"] == "all_rows" and each["params"] == {"business_date": "date"}
    place = each["target"]["sql_params"][0]
    assert each["target"]["sql"][place["start"]:place["end"]] == ":business_date"


def test_change_files_leave_out_deleted_keys(settings):
    spec = with_check(catalog.load_object(settings, D, "payment_in_transit"))
    cdc_loaded(settings, spec)
    block = object_job(settings, spec).job["day_check"]
    assert block["source"]["rows"] == "last_change_of_each_key"
    table = lake(settings, "datalake", spec.table_name)
    landed = [{**r, "op_type": "I"} for r in table.to_pylist() if r["latest_row_indicator"] == "Y"]
    kept = len(landed)
    landed += [{**landed[0], "key_hash": "gone", "op_type": "D"}, {**landed[1], "op_type": "B"}]
    con = duckdb.connect()
    con.register("table_rows", table)
    import pyarrow as pa

    con.register("landed_rows", pa.Table.from_pylist(landed, schema=table.schema))
    rows = [sum(r[1] for r in con.execute(sqlglot.transpile(block[side]["sql"], read="spark", write="duckdb")[0]).fetchall())
            for side in ("source", "target")]
    assert rows == [kept] * 2


def test_sensitive_totals_do_not_reach_the_job(settings, monkeypatch):
    label(monkeypatch, "amount", "hide")
    block = object_job(settings, with_check(txn(settings))).job["day_check"]
    assert "amount" not in block["source"]["sql"] + block["target"]["sql"] and [ln["name"] for ln in block["lines"]] == ["rows"]
    assert "sensitive" in block["notes"][0]


def test_a_source_that_prism_cannot_compare_has_no_block(settings):
    data = with_check(txn(settings)).model_dump(mode="json")
    spec = ObjectSpec.model_validate({**data, "datalake": {**data["datalake"], "history": "append"}})
    bundle = object_job(settings, spec)
    assert "day_check" not in bundle.job and any("cannot be checked in AWS" in w for w in bundle.warnings)


def test_a_source_that_is_left_out_has_no_block(settings):
    settings = replace(settings, day_check={"skip_sources": ["aps"]})
    bundle = object_job(settings, with_check(txn(settings)))
    assert "day_check" not in bundle.job and any("skip_sources" in w for w in bundle.warnings)


def test_the_note_names_the_release(settings):
    warnings = " ".join(object_job(settings, with_check(txn(settings))).warnings)
    assert "end of day check from release 0.12.0" in warnings
    (settings.root / "config.yaml").write_text("runtime:\n  day_check_since: 0.1.0\n")
    warnings = " ".join(object_job(settings, with_check(txn(settings))).warnings)
    assert "end of day check from release" not in warnings


def test_a_run_group_has_the_block_of_each_member(settings):
    link(settings, REPO)
    group = RunGroupSpec.model_validate({"domain": D, "name": "evening", "members": [{"object": TXN}, {"object": "paninfo"}],
                                         "budget": {"max_minutes": 30}})
    members = [with_check(txn(settings)), catalog.load_object(settings, D, "paninfo")]
    bundle = job_bundle.render_group(settings, group, "x", members, repo_of(settings))
    found = {m["object"]: m.get("day_check") for m in bundle.job["members"]}
    alone = job_bundle.render(settings, members[0], repo_of(settings)).job["day_check"]
    assert found == {TXN: alone, "paninfo": None}
    assert bundle.publishable and bundle.refusal is None


def test_the_note_does_not_stop_a_run_group(settings, monkeypatch):
    from prism.core import domain_repos, run_groups
    from tests.test_domain_publish import FakeGitHub
    from tests.test_run_groups import _published_group

    gh = FakeGitHub()
    monkeypatch.setattr(domain_repos, "client", lambda s: gh)
    data = with_check(txn(settings))
    monkeypatch.setattr(catalog, "load_object", lambda s, d, o, real=catalog.load_object, **k: data if o == TXN else real(s, d, o, **k))
    _published_group(settings)
    assert run_groups.live_group(settings, D, "daily_small")
    preview = domain_publish.group_preview(settings, D, "daily_small")
    assert preview["publishable"] and any("end of day check from release 0.12.0" in w for w in preview["warnings"])
    assert domain_publish.open_group_pull_request(settings, D, "daily_small")["publish"]["number"] == 1


# Models ------------------------------------------------------------------------------------------------------------

def model_block(settings, data) -> dict:
    return day_check_job.model_block(settings, ModelSpec.model_validate(data))


def test_a_model_has_sql_for_both_sides_of_each_line(ready):
    by = {**AMOUNT, "by": {"input": "currency_code", "table": "currency"}, "tolerance": 0.05, "input_where": "amount > 0"}
    data = small(sql_text="SELECT txn.transaction_id, txn.amount, txn.currency_code AS currency FROM txn",
                 day_check={"lines": [ROWS, by]})
    run(ready, data)
    block = model_block(ready, data)
    assert (block["kind"], block["table"], block["table_rows"]) == ("model", "base.daily", "all")
    assert [(ln["name"], ln["input"], ln["split"], ln["tolerance"]) for ln in block["lines"]] == [
        ("rows", "txn", False, 0), ("amount", "txn", True, 0.05)]
    with modelling_input(ready) as (txn_rows, table):
        shown = {(ln["line"], ln["group"]): ln for ln in checked_model(ready, "daily")["lines"]}
        for ln in block["lines"]:
            for side, rows in (("source", ask(ln["source_sql"], txn=txn_rows)), ("target", ask(ln["table_sql"], table_rows=table))):
                for r in rows:
                    group = r["group_value"].upper() if r["group_value"] else None
                    assert Decimal(r["value"]) == Decimal(shown[ln["name"], group][side]), (ln["name"], side)


class modelling_input:
    """The current rows of the input, and the table of the model."""

    def __init__(self, settings):
        self.settings = settings

    def __enter__(self):
        rows = lake(self.settings, "datalake", catalog.load_object(self.settings, D, TXN).table_name)
        return rows, lake(self.settings, "base", "daily")

    def __exit__(self, *exc):
        return None


def test_the_block_is_in_the_job_config_of_the_model(settings, sample):  # noqa: F811
    modelling.save_model(settings, D, model(settings, "merchant_activity", LINE))
    modelling.publish_model(settings, D, "merchant_activity")
    link(settings, REPO)
    bundle = domain_publish._model_bundle(settings, D, "merchant_activity", None)[2]
    block = bundle.job["day_check"]
    assert block["digest"] == job_bundle.compiled_digest(block) and block["lines"][0]["name"] == "signed_amount"
    assert "'refund'" in block["lines"][0]["source_sql"]
    assert any("end of day check from release 0.12.0" in w for w in bundle.warnings)
    assert "day_check" not in domain_publish._model_bundle(settings, D, "settlement_entry", None)[2].job


def test_parameters_keep_their_place(settings):
    line = {**ROWS, "input_where": "transaction_type = :kind"}
    block = model_block(settings, small(params=KIND, load={"pattern": "full"}, day_check={"lines": [line]}))
    found = block["lines"][0]
    place = found["source_params"][0]
    assert found["source_sql"][place["start"]:place["end"]] == ":kind" and block["params"] == {"kind": "string"}


def test_what_prism_does_not_compare_is_not_sent(settings, monkeypatch):
    label(monkeypatch, "currency_code", "hide")
    lines = [ROWS, {**AMOUNT, "name": "wrong", "table_value": "SUM(nope)"},
             {**ROWS, "name": "coins", "input_where": "currency_code = 'EUR'"}]
    block = model_block(settings, small(day_check={"lines": lines}))
    assert [ln["name"] for ln in block["lines"]] == ["rows"] and "EUR" not in json.dumps(block)
    assert "no column nope" in " ".join(block["notes"]) and "sensitive" in " ".join(block["notes"])
    merge = model_block(settings, small(params=KIND, load={"pattern": "merge"}, day_check={"lines": [ROWS]},
                                        inputs=[{"ref": TXN, "alias": "txn", "filter": "transaction_type = :kind"}]))
    assert merge["lines"] == [] and "earlier runs" in merge["notes"][0]
    assert model_block(settings, small(load={"pattern": "append"}, day_check={"lines": [ROWS]}))["table_rows"] == "last_run"


@pytest.mark.parametrize("line, left_out", [
    ({**AMOUNT, "input_value": "SUM(amount) -- all"}, True),
    ({**ROWS, "input_where": "transaction_type = :nope"}, True),
    ({**AMOUNT, "by": {"input": "currency_code", "table": "desc"}}, False),
])
def test_one_line_never_stops_the_publish(settings, line, left_out):
    text = 'SELECT txn.transaction_id, txn.amount, txn.currency_code AS "desc" FROM txn'
    modelling.save_model(settings, D, small(sql_text=text, day_check={"lines": [{**line, "name": "odd"}, ROWS]}))
    modelling.publish_model(settings, D, "daily")
    link(settings, REPO)
    block = domain_publish._model_bundle(settings, D, "daily", None)[2].job["day_check"]
    assert [ln["name"] for ln in block["lines"]] == ([] if left_out else ["odd"]) + ["rows"]
    assert ("Line odd is left out" in " ".join(block["notes"])) == left_out


def test_an_input_that_cannot_be_read_never_stops_the_publish(settings, monkeypatch):
    def fails(*a, **k):
        raise modelling.ModelError("no")

    data = small(day_check={"lines": [ROWS]})
    monkeypatch.setattr(modelling, "_input_schema", fails)
    block = model_block(settings, data)
    assert block["lines"] == [] and "App logs" in block["notes"][0]


def test_an_alias_can_be_a_word_of_sql(settings):
    data = small(sql_text='SELECT "values".transaction_id FROM "values"', inputs=[{"ref": TXN, "alias": "values"}],
                 day_check={"lines": [{**ROWS, "input": "values"}]})
    assert "FROM `values`" in " ".join(model_block(settings, data)["lines"][0]["source_sql"].split())


def test_a_split_line_also_has_the_total_for_all_rows(settings):
    """With too many values, the largest value of each cannot be added up, so the line is asked again without the split."""
    line = {**AMOUNT, "input_value": "MAX(amount)", "table_value": "MAX(amount)",
            "by": {"input": "transaction_id", "table": "transaction_id"}}
    found = model_block(settings, small(day_check={"lines": [line, ROWS]}))["lines"]
    assert "GROUP BY" in found[0]["source_sql"] and "GROUP BY" not in found[0]["all_rows"]["source_sql"]
    assert "GROUP BY" not in found[0]["all_rows"]["table_sql"] and "all_rows" not in found[1]


def test_a_draft_of_an_input_does_not_change_the_block(settings):
    def coins(name):
        return small("coins", f"SELECT txn.transaction_id, txn.amount AS {name} FROM txn")

    modelling.save_model(settings, D, coins("total"))
    modelling.publish_model(settings, D, "coins")
    top = small("tops", "SELECT c.transaction_id, c.total FROM c", layer="master", inputs=[{"ref": "coins", "alias": "c", "kind": "model"}],
                day_check={"lines": [{**AMOUNT, "input": "c", "input_value": "SUM(total)", "table_value": "SUM(total)"}]})
    before = model_block(settings, top)
    modelling.save_model(settings, D, coins("other_name"))
    assert before["lines"] and model_block(settings, top) == before


def test_the_pull_request_check_finds_a_changed_block(settings, sample, tmp_path):  # noqa: F811
    bundle = object_job(settings, with_check(txn(settings)))
    _write_repo(bundle, tmp_path / "repo")
    proc, events = _run_checks(tmp_path / "repo", tmp_path)
    assert events["day_check_sql"]["check"]["state"] == "passed", proc.stdout
    path = next(tmp_path.glob("repo/**/jobs/**/onetimetransaction.json"))
    path.write_text(path.read_text().replace("COUNT(*)", "COUNT(1)"))
    proc, events = _run_checks(tmp_path / "repo", tmp_path)
    assert proc.returncode == 1 and events["day_check_sql"]["check"]["state"] == "failed"


def test_the_sql_runs_on_spark_and_gives_the_same_numbers(spark_ok, ready):  # noqa: F811
    load_inputs(ready, engine="spark")
    spec, data = with_check(txn(ready)), model(ready, "merchant_activity", LINE)
    run(ready, data, "spark")
    want = {ln["line"]: Decimal(ln["target"]) for ln in checked_model(ready)["lines"]}
    with catalog.engine_session(ready, "spark") as engine:
        spark = engine.spark
        table = engine.table_df if hasattr(engine, "table_df") else lambda layer, name: spark.createDataFrame(
            engine.load_arrow(layer, name))
        datalake = table("datalake", spec.table_name)
        datalake.createOrReplaceTempView("table_rows")
        block = object_job(ready, spec).job["day_check"]
        got = [r.asDict() for r in spark.sql(block["target"]["sql"]).collect()]
        assert sum(r["row_count"] for r in got) == 40 and sum(r["total_1"] for r in got) == Decimal("418204.02")
        line = model_block(ready, data)["lines"][0]
        datalake.createOrReplaceTempView("txn")
        table("master", "merchant_activity").createOrReplaceTempView("table_rows")
        for text in (line["source_sql"], line["table_sql"]):
            assert spark.sql(text).collect()[0]["value"] == want["signed_amount"]
