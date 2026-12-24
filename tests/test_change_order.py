"""Changes that come late or again (D61, D205): what is current in the datalake and in base, on both engines."""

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
    # A limit that D205 names: a delete of a key that the datalake never had leaves nothing to compare with
    "a delete that comes before the insert": ("D10a | I05a", "a"),
}
APPEND = ["the first file again after a delete", "a late update from before the delete", "made again after the delete",
          "an older update", "the last file again"]


def _batches(names):
    """File by file, the changes of all stories together. The number of a story is its key."""
    steps = [[step.split() for step in STORIES[name][0].split("|")] for name in names]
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


def _load(engine, spec, names):
    """Load the files. Returns the current value of each story in the datalake and in base."""
    for at, rows in _batches(names):
        engine.write_staging(spec, rows)
        lake = engine.merge_datalake(spec, rows, at)
        base = engine.merge_base(spec, rows, at)
        for got in (lake, base):
            assert got.inserted + got.updated + got.skipped == len(rows), (at, got)
    lake = {r["payment_id"]: r["transit_status"] for r in engine.read_table(spec, "datalake")
            if r.get("latest_row_indicator") == "Y"}
    base = {r["payment_id"]: r["transit_status"] for r in engine.read_table(spec, "base")}
    return {n: lake.get(i) for i, n in enumerate(names)}, {n: base.get(i) for i, n in enumerate(names)}


def test_the_datalake_and_base_end_with_the_same_right_value(engine, settings):
    lake, base = _load(engine, catalog.load_object(settings, D, "payment_in_transit"), list(STORIES))
    expected = {name: value for name, (_, value) in STORIES.items()}
    assert lake == expected
    assert base == expected


def test_base_leaves_out_older_changes_when_the_datalake_keeps_every_row(engine, settings):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    spec = spec.model_copy(update={"datalake": spec.datalake.model_copy(update={"history": "append"})})
    _, base = _load(engine, spec, APPEND)
    assert base == {name: STORIES[name][1] for name in APPEND}

