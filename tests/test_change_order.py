"""Changes that come late or again (D61, D205): what is current in the datalake and in base, on both engines."""

import csv
import random
from datetime import date, datetime, timedelta, timezone

import pytest

from data.synthetic import qlik_cdc
from prism.core import catalog, query
from prism.core.ledger import Ledger
from prism.core.pipeline import run_file
from prism.engine.spark_iceberg import spark_status

D = "finance_accounting"
T0 = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)

# Each story is about one key. A step is a file: operation, sequence and value of its changes. "--" is no sequence, as in
# a full load. The last word is the value that is current at the end, in both tables, or None.
STORIES = {
    "the first file again after a delete": ("I05a | D10a | I05a", None),
    "a late update from before the delete": ("I05a | D10a | U07x", None),
    "insert and delete in one file, then the insert again": ("I05a D10a | I05a", None),
    "made again after the delete": ("I05a | D10a | I12b", "b"),
    "made again, with a late update in the same file": ("I05a | D10a | U07x I12b", "b"),
    "an older update": ("I05a | U20b | U10x", "b"),
    "the last file again": ("I05a | U20b | U20b", "b"),
    "an insert at the sequence of the delete": ("I05a | D10a | I10b", None),
    "the sequence starts again after a new full load": ("I50a | U60b | I--c | U01d", "d"),
    "a delete after a new full load": ("I50a | D60a | I--c | D01c", None),
    "made again after a new full load": ("I50a | D60a | I--c | D01c | I02d", "d"),
    "a full load and a change with a low sequence in one file": ("I50a | I--c U01d", "c"),
    "a full load row after changes in one file": ("I05a U10b I--c", "c"),
    # The record hash is made of the values, so an update and its delete have the same one
    "an update and its delete in one file": ("I05a | U10b D11b", None),
    "made, deleted and made again in one file": ("I10b D11b I12b", "b"),
    "changed, deleted and made again in one file": ("I05a | U10b D11b I12b", "b"),
    "a late change and a new one with the same values": ("I05b | U10c | U07a U12a", "a"),
    "a corrected file with the same sequences": ("I05a | U10b | U10c", "b"),
    "a delete at the sequence of the current version": ("I05a | U10b | D10b", "b"),
    # Two limits that D205 names: the datalake keeps no row of these changes, so their sequence is not known later
    "a delete that comes before the insert": ("D10a | I05a", "a"),
    "a late change after one that changed no value": ("I05a | U20a | U10x", "x"),
}


def _batches(stories):
    """File by file, the changes of all stories together. The number of a story is its key."""
    steps = [[step.split() for step in story.split("|")] for story in stories]
    for i in range(max(map(len, steps))):
        at = T0 + timedelta(hours=i)
        yield at, [{"payment_id": key, "header__change_seq": None if c[1:3] == "--" else c[1:3], "op_type": c[0],
                    "transit_status": c[3:], "record_hash": f"hash of {c[3:]}", "header__timestamp": at,
                    "load_timestamp": at, "etl_business_date": date(2026, 11, 30), "batch_id": f"batch {i}",
                    "source_file": f"file {i}", "schema_version": 1}
                   for key, story in enumerate(steps) if i < len(story) for c in story[i]]


@pytest.fixture(params=["local", pytest.param("spark", marks=pytest.mark.spark)])
def engine(request, settings):
    if request.param == "spark" and not spark_status()["available"]:
        pytest.skip(f"Spark engine not available: {spark_status()['reason']}")
    engine = catalog.make_engine(settings, request.param)
    yield engine
    engine.close()


def _load(engine, spec, stories):
    """Load the files. Returns the current value of each story in the datalake and in base."""
    for at, rows in _batches(stories):
        engine.write_staging(spec, rows)
        lake = engine.merge_datalake(spec, rows, at)
        base = engine.merge_base(spec, rows, at)
        for got in (lake, base):
            assert got.inserted + got.updated + got.skipped == len(rows), (at, got)
    lake = {r["payment_id"]: r["transit_status"] for r in engine.read_table(spec, "datalake")
            if r.get("latest_row_indicator") == "Y"}
    base = {r["payment_id"]: r["transit_status"] for r in engine.read_table(spec, "base")}
    return [lake.get(i) for i in range(len(stories))], [base.get(i) for i in range(len(stories))]


def test_the_datalake_and_base_end_with_the_same_right_value(engine, settings):
    lake, base = _load(engine, catalog.load_object(settings, D, "payment_in_transit"), [s for s, _ in STORIES.values()])
    expected = {name: value for name, (_, value) in STORIES.items()}
    assert dict(zip(STORIES, lake)) == expected
    assert dict(zip(STORIES, base)) == expected


def _random_stories(n):
    """Keys with 4 files each, of up to 3 changes in any order. No two changes of a key have the same sequence, except
    that a file can come again. Some rows have no sequence."""
    rnd, out = random.Random(205), []
    for _ in range(n):
        order = rnd.sample(range(1, 99), 12)
        files = [" ".join(f"{rnd.choice('IUUD')}{'--' if rnd.random() < 0.08 else format(order.pop(), '02d')}"
                          f"{rnd.choice('abc')}" for _ in range(rnd.randint(1, 3))) for _ in range(3)]
        out.append(" | ".join([*files, rnd.choice(files)]))
    return out


@pytest.mark.spark
def test_random_files_leave_the_same_rows_in_both_tables_and_on_both_engines(settings, tmp_path):
    if not spark_status()["available"]:
        pytest.skip(f"Spark engine not available: {spark_status()['reason']}")
    spec, stories, found = catalog.load_object(settings, D, "payment_in_transit"), _random_stories(400), {}
    for name in ("local", "spark"):
        engine = catalog.make_engine(settings, name)
        lake, base = _load(engine, spec, stories)
        engine.close()
        assert {s: v for s, v in zip(stories, base)} == {s: v for s, v in zip(stories, lake)}, name
        found[name] = dict(zip(stories, lake))
    assert found["spark"] == found["local"]


def test_with_every_row_kept_base_takes_the_last_change_of_each_file(engine, settings):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    spec = spec.model_copy(update={"datalake": spec.datalake.model_copy(update={"history": "append"})})
    # B is the row before an update. It has the sequence of its update and is never the last change
    _, base = _load(engine, spec, ["I05a | U10b D11b", "I05a | D10a | I12b", "I05a U07b", "I05a | U10b B10a", "I--c U05b"])
    assert base == [None, "b", "b", "b", "c"]


# Whole files, with the real record hash -------------------------------------------------------------------------------

class Loads:
    """Load Qlik files one after another. A file is a list of (payment, operation, sequence, status)."""

    def __init__(self, engine, settings, tmp_path):
        self.engine, self.settings, self.folder, self.n = engine, settings, tmp_path, 0
        self.spec = catalog.load_object(settings, D, "payment_in_transit")

    def with_base(self, spec=None, **changes):
        spec = spec or self.spec
        return spec.model_copy(update={"base": spec.base.model_copy(update=changes)})

    def other_layout(self):
        """The next spec version: value_date stays in staging only, so the record hash is made of other columns."""
        columns = [c.model_copy(update={"staging_only": c.name == "value_date"}) for c in self.spec.columns]
        return self.spec.model_copy(update={"spec_version": 2, "columns": columns})

    def file(self, name, *changes):
        row, path = qlik_cdc.feeds()["initial"][0], self.folder / f"payment_in_transit__ct_{name}.csv"
        words = {"I": "INSERT", "U": "UPDATE", "D": "DELETE"}
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(row))
            writer.writeheader()
            writer.writerows({**row, "payment_id": key, "payment_reference": f"P{key}", "header__change_seq": f"{seq:035d}",
                              "header__change_oper": op, "header__operation": words[op], "transit_status": status,
                              "header__timestamp": f"2026-12-01 10:{seq:02d}:00.000000"} for key, op, seq, status in changes)
        return path

    def load(self, path, spec=None, base_fails=False, datalake_fails=False):
        self.n += 1
        merge, lake = self.engine.merge_base, self.engine.merge_datalake

        def broken(*_):
            raise RuntimeError("the table is not there")

        if base_fails:
            self.engine.merge_base = broken
        if datalake_fails:
            self.engine.merge_datalake = broken
        got = run_file(self.settings, spec or self.spec, path, self.engine, now=T0 + timedelta(hours=self.n), force=True)
        self.engine.merge_base, self.engine.merge_datalake = merge, lake
        assert got.status == ("failed" if base_fails or datalake_fails else "succeeded"), got.message

    def rows(self, spec, layer):
        """The current rows: the columns of the spec, and the load they came from."""
        names = [*(c.name for c in spec.columns if not c.staging_only), "batch_id", "source_file", "record_hash"]
        return {r["payment_id"]: {n: r[n] for n in names} for r in self.engine.read_table(spec, layer)
                if r.get("latest_row_indicator", "Y") == "Y"}

    def same(self, spec=None):
        """The status of each payment, after a look that base has exactly the current rows of the datalake."""
        lake, base = (self.rows(spec or self.spec, layer) for layer in ("datalake", "base"))
        assert base == lake
        return {k: r["transit_status"] for k, r in base.items()}


@pytest.fixture
def loads(engine, settings, tmp_path):
    return Loads(engine, settings, tmp_path)


def _two_files(loads):
    return (loads.file("a", (1, "I", 5, "initiated"), (2, "I", 5, "initiated")),
            loads.file("b", (1, "U", 10, "settled"), (2, "D", 10, "initiated"), (3, "I", 10, "in_transit")))


def test_a_file_that_failed_at_base_loads_again_under_another_layout(loads):
    a, b = _two_files(loads)
    loads.load(a)
    loads.load(b, base_fails=True)
    loads.load(b, loads.other_layout())
    assert loads.same(loads.other_layout()) == {1: "settled", 3: "in_transit"}


def test_a_file_that_failed_at_base_loads_again_after_a_newer_one(loads):
    a, b = _two_files(loads)
    loads.load(a)
    loads.load(b, base_fails=True)
    loads.load(loads.file("c", (3, "U", 20, "settled")))
    loads.load(b)
    assert loads.same() == {1: "settled", 3: "settled"}


def test_base_turned_on_later_gets_the_current_rows(loads):
    off, new = loads.with_base(enabled=False), loads.other_layout()
    files = _two_files(loads)
    for f in files:
        loads.load(f, off)
    for f in files:
        loads.load(f, new)
    assert loads.same(new) == {1: "settled", 3: "in_transit"}


def test_a_corrected_file_with_the_same_sequences_leaves_both_tables_alike(loads):
    loads.load(loads.file("a", (1, "I", 5, "initiated")))
    loads.load(loads.file("b", (1, "U", 10, "returned"), (3, "I", 10, "returned")), base_fails=True)
    loads.load(loads.file("c", (1, "U", 10, "settled"), (3, "I", 10, "settled")))
    assert loads.same() == {1: "returned", 3: "returned"}


def test_an_older_file_leaves_base_alone_also_without_dedupe(loads):
    spec = loads.with_base(dedupe="none")
    first = loads.file("a", (1, "I", 5, "initiated"))
    for f in (first, loads.file("b", (1, "U", 10, "settled")), loads.file("c", (1, "U", 15, "initiated")), first):
        loads.load(f, spec)
    assert loads.same(spec) == {1: "initiated"}


def test_a_base_with_history_closes_a_deleted_key(loads):
    """D214: the delete gives the latest version its end. The delete row itself is no version, and an old file brings
    nothing back."""
    spec = loads.with_base(history="scd2")
    a, b = _two_files(loads)
    for f in (a, b, a):
        loads.load(f, spec)
    lake, base = loads.rows(spec, "datalake"), loads.rows(spec, "base")
    assert {k: r["transit_status"] for k, r in base.items()} == {1: "settled", 3: "in_transit"} and base == lake
    closed = [r for r in loads.engine.read_table(spec, "base") if r["payment_id"] == 2]
    assert [(r["transit_status"], r["latest_row_indicator"], r["header__change_oper"]) for r in closed] == [("initiated", "N", "I")]
    assert closed[0]["record_effective_date"] < closed[0]["record_expiration_date"] < datetime(9999, 1, 1, tzinfo=timezone.utc)


def test_a_key_made_again_after_a_delete_gets_a_new_version_in_base(loads):
    spec = loads.with_base(history="scd2")
    for name, change in (("a", (1, "I", 5, "initiated")), ("b", (1, "D", 10, "initiated")), ("c", (1, "I", 12, "again"))):
        loads.load(loads.file(name, change), spec)
    found = sorted((r for r in loads.engine.read_table(spec, "base")), key=lambda r: r["record_effective_date"])
    assert [(r["transit_status"], r["latest_row_indicator"]) for r in found] == [("initiated", "N"), ("again", "Y")]
    assert found[0]["record_expiration_date"] <= found[1]["record_effective_date"]


def test_a_base_with_history_closes_a_key_that_a_full_file_no_longer_has(engine, settings, tmp_path):
    """D214: a full file has no delete row. The datalake closes the key, and base does the same."""
    spec = catalog.load_object(settings, D, "eft_batch_summary")
    spec = spec.model_copy(update={"base": spec.base.model_copy(update={"history": "scd2"})})

    def load(n, *refs, spec=spec):
        path = tmp_path / f"batch_summary_{n}.csv"
        path.write_text("Batch Reference,Currency,Total Amount,Instruction Count\n" + "".join(f"{r},USD,5.00,1\n" for r in refs))
        got = run_file(settings, spec, path, engine, now=T0 + timedelta(hours=n))
        assert got.status == "succeeded", got.message

    def flags(layer):
        return sorted((r["batch_ref"], r["latest_row_indicator"]) for r in engine.read_table(spec, layer))

    load(1, "A", "B", "C")
    load(2, "A", "C")
    assert flags("base") == flags("datalake") == [("A", "Y"), ("B", "N"), ("C", "Y")]
    keep = {r["key_hash"] for r in engine.read_table(spec, "datalake") if r["batch_ref"] == "A"}
    assert engine.close_missing_keys(spec, keep, T0 + timedelta(hours=3)) == 1  # after the last part of a large extract
    assert flags("base") == flags("datalake") == [("A", "Y"), ("B", "N"), ("C", "N")]
    load(4, "A", "B")
    assert flags("base") == [("A", "Y"), ("B", "N"), ("B", "Y"), ("C", "N")]
    found = {t["name"]: t.get("latest_only") for t in query.list_tables(settings, D, "spark" if "spark" in engine.name else "local")["tables"]}
    assert found[f"base.{spec.table_name}"] == "latest_row_indicator IS DISTINCT FROM 'N'"


def test_a_key_that_base_did_not_close_is_closed_by_the_next_file(engine, settings, tmp_path, monkeypatch):
    """The run stopped before base, or base kept no history then."""
    old = catalog.load_object(settings, D, "eft_batch_summary")
    spec = old.model_copy(update={"base": old.base.model_copy(update={"history": "scd2"})})

    def load(n, *refs, spec=spec, at=0):
        path = tmp_path / f"batch_summary_{n}.csv"
        path.write_text("Batch Reference,Currency,Total Amount,Instruction Count\n" + "".join(f"{r},USD,5.00,1\n" for r in refs))
        return run_file(settings, spec, path, engine, now=T0 + timedelta(hours=n, minutes=at), force=True).status

    def base():
        return {r["batch_ref"]: r["latest_row_indicator"] for r in engine.read_table(spec, "base") if r["latest_row_indicator"]}

    assert load(1, "A", "B", "C", spec=old) == load(2, "A", "C", "D", spec=old) == "succeeded"  # scd1: B stays in base
    assert load(3, "A", "C", "D", "E") == "succeeded"
    closed = [r for r in engine.read_table(spec, "base") if r["batch_ref"] == "B"]
    assert [r["latest_row_indicator"] for r in closed] == ["N"] and closed[0]["record_effective_date"] is not None

    def broken(*_):
        raise RuntimeError("base is not there")

    with monkeypatch.context() as m:
        m.setattr(engine, "merge_base", broken)
        assert load(4, "A", "C", "D") == "failed"
    assert load(4, "A", "C", "D", at=5) == "succeeded"
    assert base()["E"] == "N"


# A base table that is turned on later, or was off for some time (D215) --------------------------------------------------

def _last_run(loads):
    return [r for r in Ledger(loads.settings.warehouse).runs() if r["object"] == loads.spec.object][-1]


@pytest.mark.parametrize("history", ["scd1", "scd2"])
def test_a_base_turned_on_later_gets_all_the_current_rows(loads, history):
    off, on = loads.with_base(enabled=False), loads.with_base(history=history)
    a, b = _two_files(loads)
    loads.load(a, off)
    loads.load(b, off)
    loads.load(loads.file("c", (4, "I", 20, "initiated")), on)
    assert loads.same(on) == {1: "settled", 3: "in_transit", 4: "initiated"}
    run = _last_run(loads)
    assert run["rows"]["base_inserted"] == 1 and run["rows"]["base_total"] == 3 and run["rows"]["base_caught_up"] == 2
    assert "2 rows that the datalake had already" in run["message"]


@pytest.mark.parametrize("history", ["scd1", "scd2"])
def test_a_base_that_was_off_for_some_files_follows_the_datalake_again(loads, history):
    """One key changed, one was deleted and one is new while base was off. The next file has none of them."""
    off, on = loads.with_base(enabled=False), loads.with_base(history=history)
    a, b = _two_files(loads)
    loads.load(a, on)
    loads.load(b, off)
    loads.load(loads.file("c", (4, "I", 20, "initiated")), on)
    assert loads.same(on) == {1: "settled", 3: "in_transit", 4: "initiated"}
    if history == "scd2":
        flags = sorted((r["payment_id"], r["transit_status"], r["latest_row_indicator"]) for r in loads.engine.read_table(on, "base"))
        assert flags == [(1, "initiated", "N"), (1, "settled", "Y"), (2, "initiated", "N"), (3, "in_transit", "Y"),
                         (4, "initiated", "Y")]


@pytest.mark.parametrize("history", ["scd1", "scd2"])
def test_a_base_that_was_always_on_has_nothing_to_catch_up(loads, history):
    """Then the two tables are compared only in the first load."""
    spec, compare, compared = loads.with_base(history=history), loads.engine._compare_base, []
    loads.engine._compare_base = lambda *a, **kw: compared.append(1) or compare(*a, **kw)
    for f in (*_two_files(loads), loads.file("c", (1, "D", 20, "settled"), (3, "U", 20, "settled"))):
        loads.load(f, spec)
        run = _last_run(loads)
        assert "base_caught_up" not in run["rows"] and run["message"] == "loaded and reconciled"
    assert len(compared) == 1
    assert loads.engine.match_base(spec, T0 + timedelta(days=1)) == 0 and len(compared) == 2


def test_a_file_that_failed_at_the_datalake_reaches_base_with_the_datalake(loads):
    """Spark takes the waiting rows of the failed file to the datalake together with the next file."""
    a, b = _two_files(loads)
    loads.load(a)
    loads.load(b, datalake_fails=True)
    loads.load(loads.file("c", (4, "I", 20, "initiated")))
    assert 4 in loads.same()
    loads.load(b)
    assert loads.same() == {1: "settled", 3: "in_transit", 4: "initiated"}


def test_a_base_turned_on_later_gets_the_rows_of_earlier_files(engine, settings, tmp_path):
    """The same for a source with no change files, where the next file has only new keys."""
    on = catalog.load_object(settings, D, "eft_batch_summary").model_copy(update={"load_mode": "incremental_file"})
    off = on.model_copy(update={"base": on.base.model_copy(update={"enabled": False})})
    for n, (spec, refs) in enumerate(((off, "AB"), (on, "C"))):
        path = tmp_path / f"batch_summary_{n}.csv"
        path.write_text("Batch Reference,Currency,Total Amount,Instruction Count\n" + "".join(f"{r},USD,5.00,1\n" for r in refs))
        assert run_file(settings, spec, path, engine, now=T0 + timedelta(hours=n)).status == "succeeded"
    assert sorted(r["batch_ref"] for r in engine.read_table(on, "base")) == ["A", "B", "C"]
