"""Changes that come late or again (D61, D205): what is current in the datalake and in base, on both engines."""

import random
from datetime import date, datetime, timedelta, timezone

import pytest

from prism.core import catalog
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
    _, base = _load(engine, spec, ["I05a | U10b D11b", "I05a | D10a | I12b", "I05a U07b"])
    assert base == [None, "b", "b"]
