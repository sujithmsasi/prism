"""The first load of a JSON object: parts are prepared at the same time and saved once (D178)."""

from __future__ import annotations

import copy
import dataclasses
import json
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from prism.core import json_first_load, json_source
from prism.engine.local_iceberg import LocalIcebergEngine
from tests.conftest import REPO
from tests.test_json_source import (ORDER, _small_parts, current, engine, lines, load, order,  # noqa: F401 (fixtures)
                                    order_spec)

DAY = date(2026, 12, 1)
SAME = {"business_date": DAY, "name": "orders.json"}  # the same file on the same day: a run after a stop carries on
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
    r = load(spec, ORDERS, use=use, **SAME)
    assert r["status"] == "failed" and engine.count(spec, "datalake") == 0
    done.append(0)
    monkeypatch.setattr(json_source, "split_file", lambda *a, **kw: pytest.fail("the file was split again"))
    r = load(spec, ORDERS, use=use, **SAME)
    assert r["status"] == "succeeded" and done == [1, 2, 0, 3, 4] and r["json"]["records"] == 7
    assert len(rows(engine, spec)) == 7 and len(rows(engine, spec, "line")) == 14
    assert {x["batch_id"][:-7] for x in engine.read_table(spec, "datalake")} == {r["batch_id"]}  # not the stopped run's


def test_after_a_stop_while_saving_no_row_is_there_twice(settings, engine, load, monkeypatch):
    spec, use = order_spec(), _small_parts(settings, workers=1)
    save = json_first_load.add_files

    def dies(eng, table, *args):
        if table.object == spec.object:  # the record's own table is saved last
            raise RuntimeError("the machine stopped")
        save(eng, table, *args)

    monkeypatch.setattr(json_first_load, "add_files", dies)
    assert load(spec, ORDERS, use=use, **SAME)["status"] == "failed"
    assert engine.count(spec.child_spec("line"), "datalake") == 14 and engine.count(spec, "datalake") == 0
    monkeypatch.setattr(json_first_load, "add_files", save)
    assert load(spec, ORDERS, use=use, **SAME)["status"] == "succeeded"
    assert len(rows(engine, spec)) == 7 and len(rows(engine, spec, "line")) == 14


def test_after_a_stop_the_run_still_says_why_records_were_left_out(settings, load, monkeypatch):
    spec, use = order_spec(source={"keep": {"path": "$.kind", "equals": "order"}}), _small_parts(settings, workers=1)
    records = [*({**o, "kind": "order"} for o in ORDERS), order("Q", 1, kind="quote")]

    def dies(*_):
        raise RuntimeError("the machine stopped")

    with monkeypatch.context() as m:
        m.setattr(json_first_load, "add_files", dies)
        stopped = load(spec, records, use=use, **SAME)
    done = load(spec, records, use=use, **SAME)
    assert (stopped["status"], done["status"]) == ("failed", "succeeded")
    assert done["json"]["left_out"] == 1 and done["json"]["left_out_why"].endswith("Left out: 1 with quote.")
    assert done["json"]["left_out_why"] == stopped["json"]["left_out_why"]


def test_a_changed_spec_starts_again(settings, engine, load):
    use, bad = _small_parts(settings, workers=1), [*ORDERS, order("8", 1, total="x")]
    assert load(order_spec(), bad, use=use)["status"] == "stopped_tests_failed"
    fewer = order_spec(columns=[c for c in order_spec().model_dump()["columns"] if c["name"] != "total"])
    assert load(fewer, bad, use=use)["status"] == "succeeded" and len(current(engine, fewer, "order_no")) == 8


# A run that stopped, and what may have changed before the next one -----------------------------------------------------

def _stopped_after_two_parts(load, monkeypatch, spec, use, **kw):
    prepare = json_first_load.prepare_part

    def dies(job):
        if job.number == 3:
            raise RuntimeError("the machine stopped")
        return prepare(job)

    with monkeypatch.context() as m:
        m.setattr(json_first_load, "prepare_part", dies)
        assert load(spec, ORDERS, use=use, **SAME, **kw)["status"] == "failed"


def _stopped_before_the_last_save(load, monkeypatch, spec, use):
    save = json_first_load.add_files

    def dies(eng, table, *args):
        if table.object == spec.object:
            raise RuntimeError("the machine stopped")
        save(eng, table, *args)

    with monkeypatch.context() as m:
        m.setattr(json_first_load, "add_files", dies)
        assert load(spec, ORDERS, use=use, **SAME)["status"] == "failed"


def test_a_part_that_failed_is_prepared_again(settings, engine, load, monkeypatch):
    use = _small_parts(settings, workers=1)

    def full(*_, **__):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(json_first_load.pq, "write_table", full)
        assert load(order_spec(), ORDERS, use=use, **SAME)["status"] == "failed"
    assert load(order_spec(), ORDERS, use=use, **SAME)["status"] == "succeeded"


def test_a_rule_made_less_strict_starts_again(settings, engine, load):
    use, bad = _small_parts(settings, workers=1), [*ORDERS, order("8", 1, site={})]
    columns = copy.deepcopy(ORDER["columns"])
    columns[2]["required"] = True
    assert load(order_spec(columns=columns), bad, use=use, **SAME)["status"] == "stopped_tests_failed"
    assert load(order_spec(), bad, use=use, **SAME)["status"] == "succeeded"


def test_all_rows_follow_the_spec_of_the_run_that_loads_them(settings, engine, load, monkeypatch):
    use = _small_parts(settings, workers=1)
    _stopped_after_two_parts(load, monkeypatch, order_spec(), use)
    spec = order_spec(spec_version=2, datalake={"effective_date": "business_date"})
    assert load(spec, ORDERS, use=use, **SAME)["status"] == "succeeded"
    found = engine.read_table(spec, "datalake")
    assert len(found) == 7 and {(r["schema_version"], r["record_effective_date"].date()) for r in found} == {(2, DAY)}


def test_a_lost_index_after_a_stop_loses_no_record(settings, engine, load, monkeypatch):
    use = _small_parts(settings, workers=1)
    _stopped_after_two_parts(load, monkeypatch, order_spec(), use)
    for file in (use.warehouse / "_prism" / "json_index").glob("*.db"):
        file.unlink()
    assert load(order_spec(), ORDERS, use=use, **SAME)["status"] == "succeeded"
    assert engine.count(order_spec(), "datalake") == 7


@pytest.mark.parametrize("mode", ["incremental_file", "full_file"])
@pytest.mark.parametrize("state", ["kept", "deleted"])
def test_another_file_after_a_stop_while_saving_leaves_no_line_without_its_order(settings, engine, load, monkeypatch, mode,
                                                                               state):
    use, spec = _small_parts(settings, workers=1), order_spec(load_mode=mode)
    _stopped_before_the_last_save(load, monkeypatch, spec, use)
    if state == "deleted":  # the state folder may be deleted at any time
        for file in (use.warehouse / "_prism" / "json_parts").rglob("plan.json"):
            file.unlink()
    assert load(spec, ORDERS[3:], use=use, **SAME)["status"] == "succeeded"
    assert {x[0] for x in lines(engine, spec)} == {"4", "5", "6", "7"}


def test_a_stop_right_after_a_save_gives_no_row_twice(settings, engine, load, monkeypatch):
    use, spec = _small_parts(settings, workers=1), order_spec(datalake={"history": "append"})
    save = json_first_load.add_files

    def dies(*args):
        save(*args)
        raise RuntimeError("the machine stopped")

    for _ in spec.child_specs() + [spec]:
        with monkeypatch.context() as m:
            m.setattr(json_first_load, "add_files", dies)
            assert load(spec, ORDERS, use=use, **SAME)["status"] == "failed"
    r = load(spec, ORDERS, use=use, **SAME)
    assert r["status"] == "succeeded" and all(c["passed"] for c in r["checks"])
    assert engine.count(spec, "datalake") == 7 and engine.count(spec.child_spec("line"), "datalake") == 14


def test_a_late_process_of_an_earlier_run_changes_nothing(settings, engine, load, monkeypatch):
    use, spec, prepare, old = _small_parts(settings, workers=1), order_spec(), json_first_load.prepare_part, []

    def keeps(job):
        old.append(job)
        raise RuntimeError("the machine stopped")

    def with_the_old_one(job):
        number = prepare(job)
        try:
            prepare(old[0])
        except OSError:
            pass  # its folder is gone
        return number

    with monkeypatch.context() as m:
        m.setattr(json_first_load, "prepare_part", keeps)
        load(spec, [order(f"old{i}", i) for i in range(1, 8)], use=use, **SAME)
    monkeypatch.setattr(json_first_load, "prepare_part", with_the_old_one)
    assert load(spec, ORDERS, use=use, **SAME)["status"] == "succeeded"
    assert [x[0] for x in current(engine, spec, "order_no")] == [str(i) for i in range(1, 8)]
    assert len(lines(engine, spec)) == 14


def beat(file: str) -> None:
    """Work that never ends, and shows that it is alive."""
    while True:
        Path(file).write_text(str(time.time()))
        time.sleep(0.05)


def test_the_processes_end_with_the_run(tmp_path):
    files = [tmp_path / "a", tmp_path / "b"]
    code = ("import sys; from prism.core.json_first_load import _at_the_same_time; "
            "from tests.test_json_first_load import beat; "
            "list(_at_the_same_time(2, beat, [(f,) for f in sys.argv[1:]]))")
    run = subprocess.Popen([sys.executable, "-c", code, *map(str, files)], cwd=REPO)
    until = time.time() + 60
    while not all(f.exists() for f in files) and time.time() < until:
        time.sleep(0.1)
    assert all(f.exists() for f in files)
    run.kill()
    run.wait()
    time.sleep(2)
    last = [f.read_text() for f in files]
    time.sleep(0.5)
    assert [f.read_text() for f in files] == last


def test_a_folder_name_with_a_space(settings, tmp_path):
    use = dataclasses.replace(_small_parts(settings, workers=1), warehouse=tmp_path / "my data" / "warehouse")
    engine, file = LocalIcebergEngine(use), tmp_path / "orders.json"
    file.write_text(json.dumps({"orders": ORDERS}))
    r = json_source.run_json_file(use, order_spec(), engine, file)
    engine.close()
    assert r["status"] == "succeeded", r["message"]
