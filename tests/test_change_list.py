"""The change list (D187): each datalake load writes one row for each key it touched, with the columns that changed."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from data.synthetic.qlik_cdc import write_files
from prism.api.app import create_app
from prism.core import catalog, change_list, job_bundle, json_source, lifecycle, query
from prism.connectors.file_csv import land_file
from prism.core.pipeline import run_file
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec, parse_object_spec
from prism.engine.local_iceberg import LocalIcebergEngine
from tests.conftest import payment_term_spec
from tests.test_datalake_scd2 import rows
from tests.test_json_source import _small_parts, load, order, order_spec  # noqa: F401 (load is a fixture)
from tests.test_spark_engine import _run_both, spark_ok  # noqa: F401 (spark_ok is a fixture)

D = "finance_accounting"
T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
ON = {"change_list": True}


def day(n):
    return T0 + timedelta(days=n)


@pytest.fixture
def engine(settings):
    e = LocalIcebergEngine(settings)
    yield e
    e.close()


def terms(**over):
    return payment_term_spec(**{"load_mode": "incremental_file", "datalake": ON, **over})


def put(engine, spec, values, n, **kw):
    return engine.merge_datalake(spec, rows(spec, engine.settings, values, day(n), **kw), day(n))


def listed(engine, spec, n=None):
    """{key: (type, columns)} of the whole list, or of the load on day n."""
    data = engine.load_arrow("datalake", change_list.table_name(spec.table_name))
    by_hash = {r["key_hash"]: "|".join(str(r[k]) for k in spec.key) for r in engine.read_table(spec, "datalake")}
    return {by_hash.get(r["key_hash"]): (r["change_type"], r["changed_columns"])
            for r in (data.to_pylist() if data is not None else []) if n is None or r["load_timestamp"] == day(n)}


def last_save(engine, spec):
    return engine._last_save(engine.table(spec, "datalake"))


def list_snapshot(engine, spec):
    return engine.catalog.load_table(f"datalake.{change_list.table_name(spec.table_name)}").current_snapshot().snapshot_id


# What a load writes -----------------------------------------------------------------------------------------------

def test_an_object_without_a_change_list_loads_as_before(settings, engine):
    spec = terms(datalake={})
    put(engine, spec, {1: "A"}, 0)
    put(engine, spec, {1: "B"}, 1)
    assert engine.load_arrow("datalake", change_list.table_name(spec.table_name)) is None
    assert change_list.POSITION not in last_save(engine, spec)
    assert "change_list" not in dump_object_spec(spec)
    text = dump_object_spec(terms())
    assert "change_list: true" in text and parse_object_spec(text) == terms()


def test_the_first_load_writes_one_row_that_says_everything(settings, engine):
    spec = terms()
    put(engine, spec, {1: "A", 2: "B", 3: "C"}, 0)
    data = engine.load_arrow("datalake", change_list.table_name(spec.table_name)).to_pylist()
    assert data == [{"key_hash": None, "change_type": "A", "changed_columns": None, "batch_id": "b01",
                     "load_timestamp": T0, "etl_business_date": None, "load_date": T0.date()}]
    assert last_save(engine, spec)[change_list.POSITION] == str(list_snapshot(engine, spec))


def test_a_later_load_lists_new_and_changed_keys_with_the_columns(settings, engine):
    spec = terms()
    put(engine, spec, {1: "A", 2: "B", 3: "C"}, 0)
    batch = rows(spec, settings, {1: "A2", 2: "B", 4: "D"}, day(1))
    batch[0]["days_due"] = 45
    engine.merge_datalake(spec, batch, day(1))
    # updated_at is another value too: rows() writes the load's time in it
    assert listed(engine, spec, 1) == {"1": ("U", ["term_code", "days_due", "updated_at"]), "4": ("I", None)}
    assert last_save(engine, spec)[change_list.POSITION] == str(list_snapshot(engine, spec))
    put(engine, spec, {2: "B"}, 2)  # nothing changed: no save, and no list
    assert listed(engine, spec, 2) == {}


def test_a_full_file_lists_the_keys_it_no_longer_has(settings, engine):
    spec = terms(load_mode="full_file")
    put(engine, spec, {1: "A", 2: "B"}, 0)
    put(engine, spec, {1: "A", 3: "C"}, 1)
    assert listed(engine, spec, 1) == {"2": ("D", None), "3": ("I", None)}


def test_keys_missing_from_a_file_in_parts_are_listed_with_the_run(settings, engine):
    spec = terms()
    put(engine, spec, {1: "A", 2: "B"}, 0)
    keep = {r["key_hash"] for r in engine.read_table(spec, "datalake") if r["payment_term_id"] == 1}
    assert engine.close_missing_keys(spec, keep, day(1), day(1).date(), "b02") == 1
    data = engine.load_arrow("datalake", change_list.table_name(spec.table_name)).to_pylist()
    assert [(r["change_type"], r["batch_id"], r["etl_business_date"]) for r in
            sorted(data, key=lambda r: r["load_timestamp"])] == [("A", "b01", None), ("D", "b02", day(1).date())]


def test_an_append_only_table_lists_its_new_rows_once_for_each_key(settings, engine):
    spec = terms(datalake={"history": "append", **ON})
    put(engine, spec, {1: "A"}, 0)
    batch = rows(spec, settings, {1: "B", 2: "C"}, day(1))
    engine.merge_datalake(spec, batch + batch[:1], day(1))
    assert listed(engine, spec, 1) == {"1": ("I", None), "2": ("I", None)}


def test_a_load_with_no_rows_saves_nothing(settings, engine):
    spec = terms(datalake={"history": "append", **ON})
    engine.merge_datalake(spec, [], T0)
    assert engine.table(spec, "datalake").current_snapshot() is None


@pytest.mark.parametrize("gone", ["removed", "staging_only"])
def test_a_column_that_leaves_the_datalake_is_named_while_it_had_a_value(settings, engine, gone):
    spec = terms()
    put(engine, spec, {1: "A", 2: "B"}, 0)
    data = spec.model_dump(mode="json")
    if gone == "removed":
        data["columns"] = [c for c in data["columns"] if c["name"] != "days_due"]
    else:
        next(c for c in data["columns"] if c["name"] == "days_due")["staging_only"] = True
    later = ObjectSpec.model_validate(data)

    def again(n):
        batch = [{**r, "updated_at": T0, "record_hash": f"{n}"} for r in rows(spec, settings, {1: "A"}, day(n))]
        engine.merge_datalake(later, batch, day(n))

    again(1)
    assert listed(engine, later, 1) == {"1": ("U", ["days_due"])}
    again(2)  # it was blank already
    assert listed(engine, later, 2) == {"1": ("U", [])}


def cdc_spec(settings, **over):
    data = catalog.load_object(settings, D, "payment_in_transit").model_dump(mode="json")
    data["datalake"]["change_list"] = True
    return ObjectSpec.model_validate({**data, **over})


def run_cdc(settings, engine, files, start=T0):
    spec = cdc_spec(settings)
    for i, f in enumerate(files):
        got = run_file(settings, spec, land_file(settings, spec, f), engine, now=start + timedelta(days=i),
                       business_date=(start + timedelta(days=i)).date())
        assert got.status == "succeeded", got.message
    return spec


def test_a_change_file_gives_the_net_result_for_each_key(settings, engine, tmp_path):
    """The second file changes three payments (one twice), deletes one, and adds two (one changed again)."""
    paths = write_files(tmp_path / "cdc")
    spec = run_cdc(settings, engine, [paths["initial"], paths["changes"]])
    got = listed(engine, spec, 1)
    kinds = sorted(kind for kind, _ in got.values())
    assert kinds == ["D", "I", "I", "U", "U", "U"]
    assert {c for kind, cols in got.values() if kind == "U" for c in cols} == {"transit_status"}
    assert all(cols for kind, cols in got.values() if kind == "U")


def odd_changes(settings, spec):
    """Two batches: changed back, deleted and there again, came and went, and a delete of a key that never was."""
    c = settings.col

    def change(pid, seq, op, status, n):
        r = {x.name: None for x in spec.columns}
        r.update(payment_id=pid, transit_status=status)
        r[spec.source.sequence_column] = seq
        return {**r, c("batch_id"): f"b{n}", c("load_timestamp"): day(n), c("op_type"): op, c("schema_version"): 1,
                c("record_hash"): f"{pid}-{status}", c("source_file"): "f.csv", c("etl_business_date"): None}

    return [change(1, "01", "I", "a", 0), change(2, "02", "I", "a", 0)], [
        change(1, "03", "U", "b", 1), change(1, "04", "U", "a", 1),  # back to what it was
        change(2, "05", "D", "a", 1), change(2, "06", "I", "c", 1),  # deleted, then there again
        change(3, "07", "I", "a", 1), change(3, "08", "D", "a", 1),  # came and went
        change(4, "09", "D", "a", 1)]  # was never here


def test_a_key_that_came_and_went_or_changed_back(settings, engine):
    spec = cdc_spec(settings)
    for n, batch in enumerate(odd_changes(settings, spec)):
        engine.merge_datalake(spec, batch, day(n))
    got = listed(engine, spec, 1)
    assert got == {"1": ("U", []), "2": ("U", ["transit_status"]), "3": ("D", None)}


# No lost change ---------------------------------------------------------------------------------------------------

def test_a_failed_datalake_save_moves_no_position_and_the_next_run_lists_the_changes(settings, engine, monkeypatch):
    spec = terms()
    put(engine, spec, {1: "A"}, 0)
    before = last_save(engine, spec)[change_list.POSITION]
    real = engine._arrow_kept

    def broken(*a):
        raise RuntimeError("disk full")

    monkeypatch.setattr(engine, "_arrow_kept", broken)
    with pytest.raises(RuntimeError):
        put(engine, spec, {1: "B"}, 1)
    assert last_save(engine, spec)[change_list.POSITION] == before
    monkeypatch.setattr(engine, "_arrow_kept", real)
    put(engine, spec, {1: "B"}, 2)
    assert listed(engine, spec, 2) == {"1": ("U", ["term_code", "updated_at"])}
    assert last_save(engine, spec)[change_list.POSITION] == str(list_snapshot(engine, spec))


def test_a_save_without_a_list_makes_the_next_load_say_everything(settings, engine):
    spec, off = terms(), terms(datalake={})
    put(engine, spec, {1: "A"}, 0)
    put(engine, off, {1: "B"}, 1)  # the change list was off for this load
    put(engine, spec, {1: "C"}, 2)
    assert listed(engine, spec, 2) == {None: ("A", None)}
    put(engine, spec, {1: "D"}, 3)
    assert listed(engine, spec, 3)["1"][0] == "U"


def test_the_next_parts_of_a_first_load_do_not_list_every_new_key(settings, engine):
    spec = terms()
    engine.merge_datalake(spec, rows(spec, settings, {1: "A"}, T0), T0)
    engine.merge_datalake(spec, rows(spec, settings, {2: "B"}, T0), T0)
    data = engine.load_arrow("datalake", change_list.table_name(spec.table_name)).to_pylist()
    assert [r["change_type"] for r in data] == ["A", "A"]


def test_turning_an_append_table_into_history_starts_the_list_again(settings, engine):
    put(engine, terms(datalake={"history": "append", **ON}), {1: "A"}, 0)
    spec = terms()
    put(engine, spec, {1: "B"}, 1)
    assert listed(engine, spec, 1) == {None: ("A", None)}


def test_a_new_name_of_a_load_column_reaches_the_list(settings, engine):
    spec = terms()
    put(engine, spec, {1: "A"}, 0)
    settings.landing_columns["batch_id"] = "load_batch"
    settings.earlier_columns["batch_id"] = ["batch_id"]
    put(engine, spec, {1: "B"}, 1)
    data = engine.load_arrow("datalake", change_list.table_name(spec.table_name))
    assert data.column_names == ["key_hash", "change_type", "changed_columns", "load_batch", "load_timestamp",
                                 "etl_business_date", "load_date"]
    assert sorted(data["load_batch"].to_pylist()) == ["b01", "b02"]


# JSON objects and their child tables ------------------------------------------------------------------------------

@pytest.mark.parametrize("workers", [0, 2])
def test_a_child_table_has_a_list_with_the_key_of_the_record(settings, engine, load, workers):  # noqa: F811
    spec = order_spec(datalake=ON)
    child = spec.child_spec("line")
    first = load(spec, [order("1", 5, 6), order("2", 7), order("3", 8)], use=_small_parts(settings, workers=workers))
    assert first["status"] == "succeeded", first["message"]
    for t in (spec, child):
        data = engine.load_arrow("datalake", change_list.table_name(t.table_name)).to_pylist()
        assert {r["change_type"] for r in data} == {"A"}, t.object
        assert len(data) == (1 if workers else 2)  # one save, or one for each part

    got = load(spec, [order("1", 5), order("2", 9)])
    assert got["status"] == "succeeded", got["message"]
    parents = {r["order_no"]: r["key_hash"] for r in engine.read_table(spec, "datalake")}
    data = engine.load_arrow("datalake", change_list.table_name(child.table_name)).to_pylist()
    new = {(r["parent_key_hash"], r["change_type"], tuple(r["changed_columns"] or ())) for r in data
           if r["change_type"] != "A"}
    assert new == {(parents["1"], "D", ()), (parents["2"], "U", ("item", "amount"))}
    assert {r["batch_id"] for r in data if r["change_type"] != "A"} == {got["batch_id"]}


# The table goes with its object -----------------------------------------------------------------------------------

def test_rename_and_delete_take_the_list_along(settings, engine):
    spec = terms(object="one_term")
    put(engine, spec, {1: "A"}, 0)
    put(engine, spec, {1: "B"}, 1)
    new = spec.model_copy(update={"object": "other_term"})
    assert engine.rename_tables(spec.table_name, new.table_name) == ["datalake"]
    assert engine.load_arrow("datalake", change_list.table_name(spec.table_name)) is None
    assert engine.load_arrow("datalake", change_list.table_name(new.table_name)).num_rows == 2


def test_deleting_an_object_deletes_its_list(settings, engine):
    spec = cdc_spec(settings)
    batch = {**{c.name: None for c in spec.columns}, "payment_id": 1, "key_hash": "k", "batch_id": "b",
             "load_timestamp": T0, "record_hash": "h", "op_type": "I"}
    engine.merge_datalake(spec, [batch], T0)
    ident = f"datalake.{change_list.table_name(spec.table_name)}"
    assert engine.catalog.table_exists(ident)
    folder = settings.warehouse / "spark" / "datalake" / change_list.table_name(spec.table_name)
    folder.mkdir(parents=True)
    assert "datalake" in catalog.delete_object(settings, D, spec.object)["tables_dropped"]["local"]
    assert not engine.catalog.table_exists(ident) and not folder.exists()


def test_two_tables_cannot_have_the_name_of_a_change_list():
    spec = terms(object="term")
    other = terms(object="term_changes", datalake={})
    with pytest.raises(lifecycle.LifecycleError, match="The change list of term and the table of term_changes"):
        catalog._check_change_list_names(spec, [other], lambda t: False)
    with pytest.raises(lifecycle.LifecycleError):
        catalog._check_change_list_names(other, [spec], lambda t: False)
    off = terms(object="term", datalake={})
    catalog._check_change_list_names(off, [other], lambda t: False)
    with pytest.raises(lifecycle.LifecycleError):  # turned off, but its table is still there
        catalog._check_change_list_names(other, [off], lambda t: t == off.table_name)


def test_a_change_list_is_found_after_it_is_turned_off(settings, engine):
    assert not change_list.has_table(settings, terms().table_name)
    put(engine, terms(), {1: "A"}, 0)
    put(engine, terms(datalake={}), {1: "B"}, 1)
    assert change_list.has_table(settings, terms().table_name)


def test_turning_it_on_is_a_change_that_breaks_nothing():
    change = catalog.classify_change(terms(datalake={}), terms())
    assert change == {"kind": "compatible", "breaking": [], "compatible": ["change list turned on"]}


def test_the_query_panel_lists_a_table_once(settings, monkeypatch):
    monkeypatch.setattr(catalog, "live_tables", lambda *a: [terms(object="term", datalake={}),
                                                            terms(object="term_changes", datalake={})])
    names = [(t["layer"], t["table"]) for t in query._domain_targets(settings, D)]
    assert len(names) == len(set(names))


# The page ---------------------------------------------------------------------------------------------------------

def test_recent_changes_by_load(settings, engine, monkeypatch):
    spec = terms()
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=3)

    def at(n, values, **more):
        when = start + timedelta(days=n)
        batch = [{**r, "batch_id": f"run_{n}", **more} for r in rows(spec, settings, values, when)]
        engine.merge_datalake(spec, batch, when)

    assert change_list.recent(settings, spec)["exists"] is False
    at(0, {1: "A", 2: "B"})
    at(1, {1: "A2", 2: "B2", 3: "C"})
    got = change_list.recent(settings, spec)
    assert (got["on"], got["exists"], [x["batch_id"] for x in got["loads"]]) == (True, True, ["run_1", "run_0"])
    assert got["loads"][0]["tables"] == [{
        "object": "payment_term", "table": spec.table_name, "all": False, "new": 1, "changed": 2, "gone": 0,
        "columns": [{"name": "term_code", "rows": 2}, {"name": "updated_at", "rows": 2}]}]
    assert got["loads"][1]["tables"][0]["all"] is True
    assert change_list.recent(settings, spec, days=1)["loads"] == []
    monkeypatch.setattr(change_list, "SHOW_LOADS", 1)
    got_one = change_list.recent(settings, spec)
    assert (got_one["total_loads"], [x["batch_id"] for x in got_one["loads"]]) == (2, ["run_1"])
    assert date.fromisoformat(got["loads"][0]["time"][:10]) == (start + timedelta(days=1)).date()


def test_the_page_does_not_wait_for_a_load(settings, engine):
    put(engine, terms(), {1: "A"}, 0)
    done = threading.Event()
    with catalog.engine_session(settings, "local"):  # a load holds this lock while it runs
        threading.Thread(target=lambda: (change_list.recent(settings, terms()), done.set()), daemon=True).start()
        assert done.wait(20)


def test_the_page_and_the_query_panel_read_the_list(settings, engine, tmp_path, monkeypatch):
    spec = run_cdc(settings, engine, write_files(tmp_path / "cdc").values(), datetime.now(timezone.utc) - timedelta(days=2))
    api = TestClient(create_app(settings))
    path = f"/api/objects/{D}/payment_in_transit/changes"
    got = api.get(path).json()
    assert got["on"] is False and got["exists"] is True  # the published spec has it off
    counts = got["loads"][0]["tables"][0]
    assert (counts["new"], counts["changed"], counts["gone"]) == (2, 3, 1)
    assert counts["columns"] == [{"name": "transit_status", "rows": 3}]
    assert api.get(f"/api/objects/{D}/no_such/changes").status_code == 404
    name = f"datalake.{change_list.table_name(spec.table_name)}"
    tables = {t["name"]: t for t in query.list_tables(settings, D)["tables"]}
    assert tables[name]["rows"] == 7 and "optional" not in tables[name]
    assert not [n for n in tables if n.endswith("_changes") and n != name]
    sql = f"SELECT changed_columns FROM {name} WHERE change_type = 'U'"
    found = api.post(f"/api/domains/{D}/query", json={"sql": sql})
    assert found.status_code == 200, found.text
    assert [r["changed_columns"] for r in found.json()["rows"]] == [["transit_status"]] * 3


def test_publish_waits_for_the_lumen_release_that_writes_the_list(settings):
    spec = terms(object="payment_term")
    repo = job_bundle.DomainRepo(repo="example/finance", lumen_version="0.3.0")
    bundle = job_bundle.render(settings, spec, repo)
    said = job_bundle.change_list_reason(settings, [spec], "0.3.0")
    assert "from release 0.9.0" in said and said in bundle.warnings and not bundle.publishable
    assert job_bundle.render(settings, spec, repo, lumen_version="0.9.0").publishable
    assert job_bundle.change_list_reason(settings, [terms(datalake={})], "0.1.0") is None


# Both engines write the same list ---------------------------------------------------------------------------------

def both_lists(settings, spec, both):
    """The list of each engine, without the order of the rows."""
    local, _ = both["local"]
    spark, _ = both["spark"]
    name = change_list.table_name(spec.table_name)
    out = []
    for data in (local.load_arrow("datalake", name), spark.load_arrow("datalake", name)):
        found = [{k: v.astimezone(timezone.utc) if isinstance(v, datetime) else v for k, v in r.items()}
                 for r in data.to_pylist()]
        out.append((data.column_names, sorted(found, key=lambda r: (str(r["load_timestamp"]), str(r["key_hash"])))))
    return out


def check_position(engine, spec):
    ident = f"{engine.cat}.datalake.{change_list.table_name(spec.table_name)}"
    assert engine._last_save(engine.ident(spec, "datalake"))[change_list.POSITION] == str(engine._current_snapshot(ident))
    assert engine.spark.conf.get(f"spark.sql.iceberg.snapshot-property.{change_list.POSITION}", None) is None


@pytest.mark.spark
def test_spark_writes_the_same_list_from_change_files(spark_ok, settings, tmp_path):  # noqa: F811
    spec, paths = cdc_spec(settings), write_files(tmp_path / "cdc")
    both = _run_both(settings, spec, [paths["initial"], paths["changes"]])
    local, spark = both_lists(settings, spec, both)
    assert spark == local and len(local[1]) == 7
    check_position(both["spark"][0], spec)
    shown = [change_list.recent(settings.__class__(**{**settings.__dict__, "warehouse": settings.root / n / "warehouse"}),
                                spec, n, days=5000)["loads"] for n in ("local", "spark")]
    assert shown[0] == shown[1] and len(shown[0]) == 2
    both["local"][0].close()


@pytest.mark.spark
@pytest.mark.parametrize("history", ["scd2", "append"])
def test_spark_writes_the_same_list_from_full_files(spark_ok, settings, tmp_path, history):  # noqa: F811
    spec = terms(load_mode="full_file" if history == "scd2" else "incremental_file",
                 datalake={"history": history, **ON}, source={
        "system": "aps", "connector": "file_csv", "location": f"landing/{D}/aps/term/", "file_pattern": "*.csv"})
    files = []
    for n, lines_ in enumerate([["1,A,30,", "2,B,30,", "3,C,30,"], ["1,A,30,", "2,B2,45,2026-11-01 00:00:00", "4,D,10,"]]):
        files.append(tmp_path / f"term_{n}.csv")
        files[-1].write_text("\n".join(["payment_term_id,term_code,days_due,updated_at", *lines_]) + "\n")
    both = _run_both(settings, spec, files)
    assert [r.status for r in both["spark"][1]] == ["succeeded"] * 2, both["spark"][1][-1].message
    local, spark = both_lists(settings, spec, both)
    assert spark == local
    kinds = sorted((r["change_type"], r["changed_columns"] or []) for r in local[1])
    assert kinds == ([("A", []), ("D", []), ("I", []), ("U", ["term_code", "days_due", "updated_at"])]
                     if history == "scd2" else [("A", []), ("I", []), ("I", []), ("I", [])])
    check_position(both["spark"][0], spec)
    both["local"][0].close()


@pytest.mark.spark
def test_spark_lists_closed_rows_and_child_tables(spark_ok, settings, tmp_path):  # noqa: F811
    spec = order_spec(datalake=ON)
    child = spec.child_spec("line")
    out = {}
    for name in ("local", "spark"):
        s = settings.__class__(**{**settings.__dict__, "warehouse": settings.root / name / "warehouse"})
        engine = catalog.make_engine(s, name)
        for n, records in enumerate([[order("1", 5, 6), order("2", 7)], [order("1", 5), order("2", 9)]]):
            file = tmp_path / f"orders_{n}.json"
            file.write_text(json.dumps({"orders": records}))
            got = json_source.run_json_file(s, spec, engine, file, now=day(n), business_date=day(n).date())
            assert got["status"] == "succeeded", got["message"]
        out[name] = (engine, None)
    for t in (spec, child):
        local, spark = both_lists(settings, t, out)
        assert spark == local, t.object
    assert sorted(r["change_type"] for r in local[1]) == ["A", "D", "U"]
    engine = out["spark"][0]
    check_position(engine, child)
    keys = set(engine.current_keys(spec))
    gone = sorted(keys)[0]
    assert engine.close_missing_keys(spec, keys - {gone}, day(3), day(3).date(), "last") == 1
    last = [r for r in engine.load_arrow("datalake", change_list.table_name(spec.table_name)).to_pylist()
            if r["batch_id"] == "last"]
    assert [(r["key_hash"], r["change_type"]) for r in last] == [(gone, "D")]
    check_position(engine, spec)
    out["local"][0].close()


@pytest.mark.spark
def test_spark_gives_the_same_net_result_for_odd_changes(spark_ok, settings):  # noqa: F811
    spec, both = cdc_spec(settings), {}
    data = spec.model_dump(mode="json")
    data["columns"] = [c for c in data["columns"] if c["name"] != "payment_reference"]
    later = ObjectSpec.model_validate(data)  # a column that leaves the datalake
    first, second = odd_changes(settings, spec)
    first = [{**r, "payment_reference": "r"} for r in first]
    for name in ("local", "spark"):
        s = settings.__class__(**{**settings.__dict__, "warehouse": settings.root / name / "warehouse"})
        engine = catalog.make_engine(s, name)
        for n, (use, batch) in enumerate([(spec, first), (later, second)]):
            engine.write_staging(use, batch)
            engine.merge_datalake(use, batch, day(n))
        both[name] = (engine, None)
    local, spark = both_lists(settings, later, both)
    assert spark == local
    assert sorted((r["change_type"], r["changed_columns"] or []) for r in local[1]) == [
        ("A", []), ("D", []), ("U", ["payment_reference"]), ("U", ["transit_status", "payment_reference"])]
    both["local"][0].close()


@pytest.mark.spark
def test_spark_says_everything_again_after_a_load_without_a_list(spark_ok, settings):  # noqa: F811
    s = settings.__class__(**{**settings.__dict__, "warehouse": settings.root / "spark" / "warehouse"})
    engine = catalog.make_engine(s, "spark")
    spec, off = terms(), terms(datalake={})
    for n, use in enumerate([spec, off, spec, spec]):
        batch = rows(use, s, {1: f"v{n}"}, day(n))
        engine.write_staging(use, batch)
        engine.merge_datalake(use, batch, day(n))
    data = engine.load_arrow("datalake", change_list.table_name(spec.table_name)).to_pylist()
    assert sorted((r["batch_id"], r["change_type"]) for r in data) == [("b01", "A"), ("b03", "A"), ("b04", "U")]
