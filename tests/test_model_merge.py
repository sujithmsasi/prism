"""Models written on Spark (D191): rows stay in Spark and one MERGE writes only the new and changed ones.

Each case runs the same model on the local engine too, and the two tables must hold the same rows and hashes."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pyarrow as pa
import pytest

from prism.core import catalog, modelling, query, row_hash
from tests.test_model_inputs_engines import spark_ok  # noqa: F401 - a fixture
from tests.test_model_steps import steps_spec

pytestmark = [pytest.mark.spark, pytest.mark.usefixtures("spark_ok")]
D = "finance_accounting"
STAMPS = ("created_ts", "updated_ts")


def model(changed: str = "FALSE", where: str = "TRUE", extra: str = "", load: dict | None = None, **over) -> dict:
    """A model with one column of each common type. `changed` picks the rows that get a new amount."""
    sql = f"""SELECT t.transaction_id, t.merchant_account,
       CASE WHEN {changed} THEN CAST(t.amount AS DECIMAL(18,2)) + 1 ELSE CAST(t.amount AS DECIMAL(18,2)) END AS amount,
       CAST(t.transaction_ts AS DATE) AS transaction_date, t.updated_at, t.status = 'open' AS is_open,
       CASE WHEN t.transaction_id = 2 THEN NULL ELSE t.status END AS status{extra}
FROM t WHERE {where}"""
    return {"domain": D, "model": "mm", "layer": "master", "inputs": [{"ref": "onetimetransaction", "alias": "t"}],
            "build": {"mode": "sql", "sql": sql}, "key": ["transaction_id"], "load": load or {"pattern": "merge"},
            **over}


def run(settings, data: dict, engine: str = "spark") -> dict:
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, data["model"])
    out = modelling.run_model(settings, D, data["model"], engine=engine)
    assert out["status"] == "passed", out["message"]
    return out


def both(settings, data: dict) -> dict:
    """Run on both engines; the counts and the tables must be equal."""
    local, spark = run(settings, data, "local"), run(settings, data)
    assert spark.get("counts") == local.get("counts")
    assert table(settings, data, "spark") == table(settings, data, "local")
    return spark


def arrow(settings, data: dict, engine: str = "spark") -> pa.Table:
    with catalog.engine_session(settings, engine) as eng:
        out = eng.load_arrow(data["layer"], data["model"])
    assert out is not None
    return out


def table(settings, data: dict, engine: str = "spark") -> list:
    rows = arrow(settings, data, engine).to_pylist()
    return sorted((sorted((k, str(v)) for k, v in r.items() if k not in STAMPS) for r in rows), key=str)


def by_id(settings, data: dict) -> dict:
    return {r["transaction_id"]: r for r in arrow(settings, data).to_pylist()}


def snapshots(settings, data: dict) -> list[str]:
    with catalog.engine_session(settings, "spark") as eng:
        ident = f"{eng.cat}.{data['layer']}.{data['model']}"
        return [r[0] for r in eng.spark.sql(f"SELECT operation FROM {ident}.snapshots ORDER BY committed_at").collect()]


def no_table_in_python(monkeypatch) -> None:
    """Fail when a run brings a whole result into Python or writes the whole table again."""
    from prism.engine.spark_iceberg import SparkIcebergEngine

    def refuse(*a, **k):
        raise AssertionError("the whole table went through Python")

    for name in ("replace_table", "load_arrow", "run_sql", "run_stages"):
        monkeypatch.setattr(SparkIcebergEngine, name, refuse)


def test_only_changed_rows_are_written_with_one_merge(settings, monkeypatch):
    first = both(settings, model())
    before = by_id(settings, model())
    assert first["counts"]["inserted"] == len(before) > 4
    data = model(changed="t.transaction_id = 3", where="TRUE")
    run(settings, data, "local")
    saves = snapshots(settings, data)
    with monkeypatch.context() as m:
        no_table_in_python(m)
        second = run(settings, data)
    assert second["counts"] == {"inserted": 0, "updated": 1, "unchanged": len(before) - 1, "deleted": 0}
    assert second["message"].startswith("Audited") and f"{len(before)} rows in the table" in second["message"]
    assert len(snapshots(settings, data)) == len(saves) + 1
    after = by_id(settings, data)
    assert after[3]["amount"] == before[3]["amount"] + 1
    assert after[3]["updated_ts"] > before[3]["updated_ts"] and after[3]["created_ts"] == before[3]["created_ts"]
    assert all(after[k] == before[k] for k in before if k != 3)
    assert table(settings, data) == table(settings, data, "local")


def test_nothing_changed_writes_nothing(settings):
    n = both(settings, model())["rows_out"]
    saves = snapshots(settings, model())
    again = run(settings, model())
    assert again["counts"] == {"inserted": 0, "updated": 0, "unchanged": n, "deleted": 0}
    assert snapshots(settings, model()) == saves


def test_a_table_written_by_the_code_before_is_merged_into(settings):
    """The hashes made in Spark equal the ones PRISM's Python code wrote, so no row comes twice."""
    data = model()
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, "mm")
    spec, _ = modelling.load_model(settings, D, "mm")
    long_ago = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with catalog.engine_session(settings, "spark") as eng:
        output = modelling._build(settings, eng, spec)["output"]
        modelling._write_declared(eng, spec, spec.load, output, long_ago)
    data = model(changed="t.transaction_id IN (3, 4)")
    out = run(settings, data)
    n = output.num_rows
    assert out["counts"] == {"inserted": 0, "updated": 2, "unchanged": n - 2, "deleted": 0}
    rows = by_id(settings, data)
    assert len(rows) == arrow(settings, data).num_rows == n
    assert {k for k, r in rows.items() if r["updated_ts"] != long_ago} == {3, 4}
    assert all(r["created_ts"] == long_ago for r in rows.values())


@pytest.mark.parametrize("delete_missing", [False, True])
def test_new_and_gone_rows(settings, delete_missing):
    load = {"pattern": "merge", "delete_missing": delete_missing}
    both(settings, model(where="t.transaction_id > 2", load=load))
    out = both(settings, model(where="t.transaction_id <> 4", load=load))
    assert out["counts"]["inserted"] == 2 and out["counts"]["deleted"] == int(delete_missing)
    assert (4 in by_id(settings, model())) is not delete_missing


def test_the_only_change_is_a_gone_row(settings):
    load = {"pattern": "merge", "delete_missing": True}
    both(settings, model(load=load))
    out = both(settings, model(where="t.transaction_id <> 4", load=load))
    assert {k: v for k, v in out["counts"].items() if k != "unchanged"} == {"inserted": 0, "updated": 0, "deleted": 1}


def test_change_detection_none_writes_every_row(settings):
    load = {"pattern": "merge", "change_detection": "none"}
    n = both(settings, model(load=load))["rows_out"]
    assert both(settings, model(load=load))["counts"]["updated"] == n


def test_a_key_with_a_blank_part_is_updated_and_not_added_again(settings):
    key = {"key": ["transaction_id", "status"]}
    both(settings, model(**key))
    out = both(settings, model(changed="t.transaction_id = 2", **key))
    assert out["counts"]["updated"] == 1 and out["counts"]["inserted"] == 0


def test_a_blank_number_or_date_in_the_key(settings):
    """The lowest and highest key would leave out a blank one, so they are not used then."""
    extra = ",\n       CASE WHEN t.transaction_id = 2 THEN NULL ELSE t.transaction_id END AS blank_id"
    key = {"key": ["merchant_account", "blank_id"], "tests": {"generated": []}}
    both(settings, model(extra=extra, **key))
    out = both(settings, model(changed="t.transaction_id IN (2, 3)", extra=extra, **key))
    assert out["counts"]["updated"] == 2 and out["counts"]["inserted"] == 0


def test_more_changed_keys_than_the_merge_names(settings, monkeypatch):
    from prism.engine import spark_iceberg

    monkeypatch.setattr(spark_iceberg, "MERGE_KEYS", 1)
    both(settings, model())
    assert both(settings, model(changed="t.transaction_id < 5"))["counts"]["updated"] > 1


def test_columns_that_come_go_or_change_type(settings):
    both(settings, model())
    more = both(settings, model(extra=", t.currency_code"))
    assert more["counts"]["updated"] == more["rows_out"]
    kept = both(settings, model(where="t.transaction_id > 3"))  # the rows that are kept lose the column too
    assert kept["counts"]["unchanged"] == 0 and "currency_code" not in arrow(settings, model()).schema.names
    typed = model(where="t.transaction_id > 3")
    typed["build"]["sql"] = typed["build"]["sql"].replace("DECIMAL(18,2)", "DECIMAL(20,3)")
    both(settings, typed)
    assert arrow(settings, typed).schema.field("amount").type.scale == 3
    created = {r["created_ts"] for r in by_id(settings, typed).values()}
    assert len(created) == 1  # a new layout is not a new row


def test_a_table_that_had_no_load_block(settings):
    data = model()
    data.pop("load")
    both(settings, data)
    out = both(settings, model(changed="t.transaction_id = 3"))
    assert out["counts"]["updated"] == 1 and out["counts"]["inserted"] == 0


def test_a_table_that_was_appended_to_gets_one_row_for_each_key(settings):
    data = model(load={"pattern": "append"}, tests={"generated": ["key_not_null"]})
    both(settings, data)
    n = both(settings, data)["rows_out"]
    assert arrow(settings, data).num_rows == 2 * n
    out = run(settings, model(changed="t.transaction_id = 3"))
    assert out["counts"]["updated"] == 1 and arrow(settings, model()).num_rows == n


def test_append_adds_rows_and_reads_none_back(settings, monkeypatch):
    data = model(load={"pattern": "append"}, tests={"generated": ["key_not_null"]})
    n = run(settings, data)["rows_out"]
    with monkeypatch.context() as m:
        no_table_in_python(m)
        out = run(settings, data)
    assert out["counts"]["inserted"] == n and arrow(settings, data).num_rows == 2 * n
    assert snapshots(settings, data)[-1] == "append"


@pytest.mark.parametrize("load", [None, {"pattern": "full"}])
def test_other_models_load_as_before(settings, load):
    data = model()
    data.pop("load") if load is None else data.update(load=load)
    both(settings, data)
    data["build"]["sql"] = model(changed="t.transaction_id = 3", where="t.transaction_id < 5")["build"]["sql"]
    both(settings, data)
    assert max(by_id(settings, data)) < 5


def test_a_steps_model_with_kept_steps(settings, monkeypatch):
    data = steps_spec(load={"pattern": "merge"})
    for st, keep in zip(data["build"]["steps"], ("cache", "checkpoint", "table", "none")):
        st["keep"] = keep
    first = both(settings, data)
    with monkeypatch.context() as m:
        no_table_in_python(m)
        second = run(settings, data)
    assert second["counts"]["unchanged"] == first["rows_out"] == second["rows_out"]
    local = modelling.run_model(settings, D, "ms", engine="local")
    assert second["steps"] == local["steps"] and all(s["rows"] for s in second["steps"])
    assert [(t["name"], t["status"]) for t in second["tests"]] == [(t["name"], t["status"]) for t in local["tests"]]


def test_input_filters_and_parameters(settings, monkeypatch):
    data = steps_spec(load={"pattern": "merge"})
    data["inputs"][0]["filter"] = "status = :open_status"
    with monkeypatch.context() as m:
        no_table_in_python(m)
        spark = run(settings, data)
    assert spark["rows_out"] == run(settings, data, "local")["rows_out"] > 0
    assert table(settings, data) == table(settings, data, "local")


def test_a_failed_check_writes_nothing(settings):
    both(settings, model())
    saves = snapshots(settings, model())
    rule = {"name": "small", "rule": "amount < 0", "status": "active"}
    data = model(changed="TRUE", tests={"business": [rule]}, key=["merchant_account"])
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, "mm")
    spark, local = (modelling.run_model(settings, D, "mm", engine=e) for e in ("spark", "local"))
    assert spark["status"] == "failed" and spark["message"] == local["message"]
    assert [(t["name"], t["status"], t["message"]) for t in spark["tests"]] == \
        [(t["name"], t["status"], t["message"]) for t in local["tests"]]
    assert snapshots(settings, model()) == saves


@pytest.mark.parametrize("when, status", [("skip", "skipped"), ("fail", "failed"), ("succeed_empty", "passed")])
def test_a_model_with_no_rows(settings, when, status):
    data = model(where="FALSE", load={"pattern": "merge", "when_no_rows": when})
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, "mm")
    out = modelling.run_model(settings, D, "mm", engine="spark")
    assert out["status"] == status, out["message"]


def test_the_key_of_the_model_changes(settings):
    """The rows keep the hash of the old key. The lowest and highest value of the new key would leave them out."""
    extra = ", t.transaction_id AS a, t.transaction_id + 100 AS b"
    for where in ("TRUE", "t.transaction_id <> 4"):
        both(settings, model(extra=extra, where=where, key=["a"]))
        swapped = extra.replace("t.transaction_id AS a", "0 - t.transaction_id AS a") \
            .replace("t.transaction_id + 100 AS b", "t.transaction_id AS b")
        out = both(settings, model(extra=swapped, where=where, key=["b"]))
        assert out["counts"]["inserted"] == 0
        both(settings, model(changed="t.transaction_id = 3", extra=swapped, where=where, key=["b"]))


@pytest.mark.parametrize("before, after", [
    ("'abc'", "7"), ("DATE '2026-01-02'", "7"), ("CAST(123456 AS DECIMAL(18,2))", "CAST(1.5 AS DECIMAL(5,2))")])
def test_a_column_gets_a_type_its_old_values_do_not_fit(settings, before, after):
    both(settings, model(extra=f", {before} AS x"))
    assert both(settings, model(extra=f", {after} AS x"))["counts"]["inserted"] == 0


def test_a_row_that_is_kept_does_not_fit_the_new_type(settings):
    both(settings, model(extra=", 'abc' AS x"))
    data = model(extra=", 7 AS x", where="t.transaction_id <> 4")
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, "mm")
    out = modelling.run_model(settings, D, "mm", engine="spark")
    assert out["status"] == "failed" and "Column x is now int" in out["message"]
    assert "Nothing is written" in out["message"]
    data["load"]["delete_missing"] = True
    assert run(settings, data)["counts"]["deleted"] == 1


@pytest.mark.parametrize("load", [None, {"pattern": "merge"}])
def test_a_filter_that_fails_on_the_rows_is_recorded(settings, load):
    data = model()
    data.pop("load") if load is None else data.update(load=load)
    data["inputs"][0]["filter"] = "transaction_id / (transaction_id - 2) > 0"
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, "mm")
    out = modelling.run_model(settings, D, "mm", engine="spark")
    assert out["status"] == "failed" and out["message"].startswith("input t: filter does not run in Spark SQL")


def test_an_empty_text_and_a_blank_are_the_same_value(settings):
    """The hash does not tell them apart, so neither engine writes the row again."""
    both(settings, model(extra=", CASE WHEN t.transaction_id = 3 THEN '' ELSE 'x' END AS note"))
    out = both(settings, model(extra=", CASE WHEN t.transaction_id = 3 THEN NULL ELSE 'x' END AS note"))
    assert out["counts"]["updated"] == 0


def test_a_rule_is_checked_the_same_way_in_verify_and_in_a_run(settings):
    rule = {"name": "odd", "rule": "transaction_id / (transaction_id - 2) <> 5", "status": "active"}
    data = model(tests={"business": [rule]})
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, "mm")
    seen = modelling.preview(settings, D, data, engine="spark")["tests"]
    done = modelling.run_model(settings, D, "mm", engine="spark")["tests"]
    assert [(t["name"], t["status"]) for t in seen] == [(t["name"], t["status"]) for t in done]
    assert [t["status"] for t in seen if t["name"] == "odd"] == ["error"]  # Spark refuses to divide by zero


def test_rows_with_the_same_key_give_one_row(settings):
    data = model(extra=", t.status AS state", key=["state"], tests={"generated": ["key_not_null"]})
    first = both(settings, data)
    rows = arrow(settings, data).num_rows
    assert first["rows_out"] > first["counts"]["inserted"] == rows
    assert both(settings, data)["counts"] == {"inserted": 0, "updated": 0, "unchanged": rows, "deleted": 0}


def test_a_column_with_the_name_of_an_audit_column_is_refused(settings):
    data = model(extra=", t.created_at AS created_ts")
    for engine in ("spark", "local"):
        out = modelling.preview(settings, D, data, engine=engine)
        assert not out["ok"] and "PRISM adds the column created_ts to every model table" in out["error"]
    modelling.save_model(settings, D, data)
    with pytest.raises(modelling.ModelError, match="created_ts"):
        modelling.publish_model(settings, D, "mm")


def test_columns_named_like_words_the_merge_uses(settings):
    extra = ", 1 AS _op, 2 AS _n, 3 AS _created, 4 AS rows"
    load = {"pattern": "merge", "delete_missing": True}
    both(settings, model(extra=extra, load=load))
    both(settings, model(changed="t.transaction_id = 3", where="t.transaction_id <> 4", extra=extra, load=load))
    both(settings, model(extra=extra + ", 5 AS _there", load=load))


def test_the_query_page_counts_a_replaced_row_once(settings):
    run(settings, model())
    n = run(settings, model(changed="t.transaction_id < 5"))["rows_out"]
    found = query.list_tables(settings, D, "spark")["tables"]
    assert [t["rows"] for t in found if t["name"] == "master.mm"] == [n]


def test_no_work_table_is_left(settings):
    run(settings, model())
    with catalog.engine_session(settings, "spark") as eng:
        eng.spark.sql(f"CREATE TABLE {eng.cat}.work.mm__result__dead (a INT) USING iceberg")  # a run that was killed
    run(settings, model(changed="t.transaction_id = 3"))
    with catalog.engine_session(settings, "spark") as eng:
        assert eng.spark.sql(f"SHOW TABLES IN {eng.cat}.work").count() == 0


def test_spark_and_python_make_the_same_hashes(settings):
    """Every type that Spark formats itself, and one it does not (a number with a floating point)."""
    ts = pa.timestamp("us", tz="UTC")
    when = datetime(2026, 2, 3, 4, 5, 6, tzinfo=timezone.utc)
    cols = {
        "s": pa.array(["a", None, "", "é \x1f'"]), "i": pa.array([1, None, -3, 0], pa.int32()),
        "b": pa.array([2**40, None, 0, -1], pa.int64()), "f": pa.array([True, None, False, True]),
        "m": pa.array([Decimal("0.00"), None, Decimal("-0.50"), Decimal("12345678.90")], pa.decimal128(18, 2)),
        "x": pa.array([Decimal("0.0000000001"), None, Decimal(0), Decimal(5)], pa.decimal128(38, 10)),
        "d": pa.array([date(2026, 1, 2), None, date(1, 1, 1), date(9999, 12, 31)]),
        "t": pa.array([when, None, when.replace(microsecond=120), datetime(9999, 12, 31, tzinfo=timezone.utc)], ts),
    }
    nested = {"z": "CAST(t AS TIMESTAMP_NTZ)", "at": "array(t, NULL)", "az": "array(CAST(t AS TIMESTAMP_NTZ))",
              "ax": "array(x)", "st": "named_struct('timestamp', t, 'd', d, 'm', array(m))", "mp": "map(n, t)",
              "bin": "CAST(s AS BINARY)", "small": "CAST(i AS SMALLINT)", "fl": "CAST(i AS FLOAT)"}
    plain = pa.table({**cols, "n": pa.array([0, 1, 2, 3])})
    for tab in (plain.drop(["x"]), plain, plain.append_column("r", pa.array([1e10, None, 0.1, 1e-7]))):
        names = tab.schema.names
        used = {k: v for k, v in nested.items() if "x" in names or k == "z"}  # "z" alone: all of it made in Spark
        with catalog.engine_session(settings, "spark") as eng:
            df = eng.frame_from_arrow(tab)
            df = df.selectExpr("*", *(f"{sql} AS {name}" for name, sql in used.items()))
            got = {r["n"]: r for r in eng.with_hashes(df, names).select("n", "key_hash", "record_hash").toArrow().to_pylist()}
            rows = modelling._utc(df.toArrow()).to_pylist()
        for r in rows:
            assert got[r["n"]]["key_hash"] == row_hash.key_hash(r, names)
            assert got[r["n"]]["record_hash"] == row_hash.record_hash(r, [*names, *used])
