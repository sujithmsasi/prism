"""The first load of a JSON object: parts are prepared at the same time and saved once (D178)."""

from __future__ import annotations

from datetime import date

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from prism.core import json_first_load, json_source
from tests.test_json_source import _small_parts, current, engine, lines, load, order, order_spec  # noqa: F401 (fixtures)

ORDERS = [order(str(i), i, i + 1) for i in range(1, 8)]


def rows(engine, spec, table=None):
    """The rows without what differs from run to run."""
    spec = spec.child_spec(table) if table else spec
    skip = {"batch_id", "load_timestamp", "load_date", "record_effective_date", "etl_business_date", "source_file"}
    found = [{k: v for k, v in r.items() if k not in skip} for r in engine.read_table(spec, "datalake")]
    return sorted(found, key=str)


def test_it_gives_the_same_tables_as_one_part_after_another(settings, engine, load):
    one, two = order_spec(object="order_a"), order_spec(object="order_b")
    slow = load(one, ORDERS, use=_small_parts(settings))
    fast = load(two, ORDERS, use=_small_parts(settings, workers=2))
    assert (slow["status"], fast["status"]) == ("succeeded", "succeeded"), fast["message"]
    assert fast["json"]["first_load"] and not slow["json"]["first_load"]
    assert fast["rows"] == slow["rows"] and all(c["passed"] for c in fast["checks"])
    assert [c["name"] for c in fast["checks"]] == [c["name"] for c in slow["checks"]]
    assert rows(engine, two) == rows(engine, one) and len(rows(engine, two)) == 7
    assert rows(engine, two, "line") == rows(engine, one, "line") and len(rows(engine, two, "line")) == 14
    assert engine.count(two, "staging") == engine.count(one, "staging") == 1  # the last part, as before


def test_a_table_gets_one_file_and_not_one_for_each_part(settings, engine, load):
    """Every later load looks into each file of a table, so many small files make all of them slow."""
    spec, use = order_spec(), _small_parts(settings, workers=2)
    load(spec, ORDERS, use=use)
    assert [len(list(engine.table(t, "datalake").scan().plan_files())) for t in (spec, spec.child_spec("line"))] == [1, 1]


def test_a_very_large_table_gets_several_files(tmp_path, monkeypatch):
    files = [tmp_path / f"{n}.parquet" for n in range(4)]
    for n, f in enumerate(files):
        pq.write_table(pa.table({"n": [n] * 10}), f)
    monkeypatch.setattr(json_first_load, "FILE_BYTES", files[0].stat().st_size * 2)
    out = json_first_load.join_files(tmp_path / "all", files)
    assert [pq.read_table(f)["n"].to_pylist() for f in out] == [[0] * 10 + [1] * 10, [2] * 10 + [3] * 10]


def test_changes_after_it_load_as_usual(settings, engine, load):
    use, spec = _small_parts(settings, workers=1), order_spec()
    load(spec, ORDERS, use=use)
    r = load(spec, [order("1", 4), order("9", 1)], use=use)
    assert not r["json"]["first_load"] and r["rows"]["datalake_inserted"] == 1 and r["rows"]["datalake_updated"] == 1
    assert len(current(engine, spec, "order_no")) == 8 and len(lines(engine, spec)) == 14
    assert load(spec, ORDERS[1:], use=use)["json"]["unchanged"] == 6


def test_a_record_in_two_parts_gives_one_row_with_its_last_values(settings, engine, load):
    r = load(order_spec(), [*ORDERS, order("1", 50), order("2", state="void")], use=_small_parts(settings, workers=1))
    assert r["status"] == "succeeded" and all(c["passed"] for c in r["checks"])
    found = dict(current(engine, order_spec(), "order_no", "total"))
    assert len(found) == 6 and found["1"].startswith("50") and "2" not in found
    assert len(lines(engine, order_spec())) == 11


def test_wrong_data_in_one_part_loads_nothing(settings, engine, load):
    r = load(order_spec(), [*ORDERS, order("8", 1, total="x")], use=_small_parts(settings, workers=1))
    assert r["status"] == "stopped_tests_failed" and "part 4 of 4" in r["message"] and "Nothing was loaded" in r["message"]
    assert engine.count(order_spec(), "datalake") == 0 and engine.count(order_spec().child_spec("line"), "datalake") == 0


def test_after_a_stop_only_the_missing_parts_are_prepared(settings, engine, load, monkeypatch):
    spec, use, done = order_spec(), _small_parts(settings, workers=1), []
    prepare = json_first_load.prepare_part

    def dies(job):
        if job.number == 3 and len(done) == 2:
            raise RuntimeError("the machine stopped")
        done.append(job.number)
        return prepare(job)

    monkeypatch.setattr(json_first_load, "prepare_part", dies)
    day = date(2026, 12, 1)
    r = load(spec, ORDERS, use=use, business_date=day)
    assert r["status"] == "failed" and engine.count(spec, "datalake") == 0
    done.append(0)
    monkeypatch.setattr(json_source, "split_file", lambda *a, **kw: pytest.fail("the file was split again"))
    r = load(spec, ORDERS, use=use, business_date=day)
    assert r["status"] == "succeeded" and done == [1, 2, 0, 3, 4] and r["json"]["records"] == 7
    assert len(rows(engine, spec)) == 7 and len(rows(engine, spec, "line")) == 14
    assert {x["batch_id"][:-7] for x in engine.read_table(spec, "datalake")} == {r["batch_id"]}  # not the stopped run's


def test_after_a_stop_while_saving_no_row_is_there_twice(settings, engine, load, monkeypatch):
    spec, use = order_spec(), _small_parts(settings, workers=1)
    save = json_first_load.add_files

    def dies(eng, table, files):
        if table.object == spec.object:  # the record's own table is saved last
            raise RuntimeError("the machine stopped")
        save(eng, table, files)

    monkeypatch.setattr(json_first_load, "add_files", dies)
    assert load(spec, ORDERS, use=use, business_date=date(2026, 12, 1))["status"] == "failed"
    assert engine.count(spec.child_spec("line"), "datalake") == 14 and engine.count(spec, "datalake") == 0
    monkeypatch.setattr(json_first_load, "add_files", save)
    assert load(spec, ORDERS, use=use, business_date=date(2026, 12, 1))["status"] == "succeeded"
    assert len(rows(engine, spec)) == 7 and len(rows(engine, spec, "line")) == 14


def test_a_changed_spec_starts_again(settings, engine, load):
    use, bad = _small_parts(settings, workers=1), [*ORDERS, order("8", 1, total="x")]
    assert load(order_spec(), bad, use=use)["status"] == "stopped_tests_failed"
    fewer = order_spec(columns=[c for c in order_spec().model_dump()["columns"] if c["name"] != "total"])
    assert load(fewer, bad, use=use)["status"] == "succeeded" and len(current(engine, fewer, "order_no")) == 8
