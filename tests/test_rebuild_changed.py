"""Models that build only the changed rows (D192). Each case runs the model both ways, and the tables must be equal."""

from __future__ import annotations

import hashlib
import shutil
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
import yaml
from pydantic import ValidationError

from prism.core import catalog, change_list, changed_check, changed_rows, modelling
from prism.core.model_spec import ModelSpec
from prism.core.sample_data import sample_table
from tests.conftest import REPO
from tests.test_model_inputs_engines import spark_ok  # noqa: F401 - a fixture

D = "finance_accounting"
T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
TXN, PAN, SD = "onetimetransaction", "paninfo", "adyen_settlement_detail"
PAN_TOUCHES = "SELECT txn.transaction_id FROM txn JOIN pan ON pan.pan_id = txn.pan_id"
ENGINES = ["local", pytest.param("spark", marks=pytest.mark.spark)]


class World:
    """Three seeded objects with their change lists on. `rows` is the source; `load` sends all of it as a full file."""

    def __init__(self, settings, engine: str):
        self.settings, self.engine, self.day = settings, engine, 0
        self.rows: dict[str, list[dict]] = {}
        for name in (TXN, PAN, SD):
            self.edit(name, load_mode="full_file", datalake={"history": "scd2", "change_list": True})
            self.rows[name] = sample_table(self.spec(name)).to_pylist()
        cards = [r["pan_id"] for r in self.rows[PAN]]
        paid = sorted({r["psp_reference"] for r in self.rows[SD]})
        for i, r in enumerate(self.rows[TXN]):  # every transaction has a card, and some a settlement row
            r["pan_id"] = cards[i % 5]
            r["psp_reference"] = paid[i] if i < len(paid) else f"none-{i}"

    def path(self, name: str):
        return next(self.settings.specs.rglob(f"{name}.yaml"))

    def edit(self, name: str, **over) -> None:
        self.path(name).write_text(yaml.safe_dump({**yaml.safe_load(self.path(name).read_text()), **over}, sort_keys=False))

    def spec(self, name: str):
        return catalog.load_table_spec(self.settings, D, name)

    def load(self, *names: str) -> None:
        self.day += 1
        at, c = T0 + timedelta(days=self.day), self.settings.col
        with catalog.engine_session(self.settings, self.engine) as eng:
            for name in names or self.rows:
                spec = self.spec(name)
                about = {c("batch_id"): f"b{self.day}-{name}", c("load_timestamp"): at, c("op_type"): "I",
                         c("schema_version"): 1, c("source_file"): "f.csv", c("etl_business_date"): at.date()}
                rows = [{**r, **about, c("record_hash"): hashlib.sha256(repr(sorted(r.items(), key=str)).encode()).hexdigest()}
                        for r in self.rows[name]]
                eng.write_staging(spec, rows)
                eng.merge_datalake(spec, rows, at)

    def set(self, name: str, n: int, **values) -> None:
        self.rows[name][n] = {**self.rows[name][n], **values}

    # The model, and its twin that builds all rows -------------------------------------------------------------
    def save(self, model: str = "card_transaction", check: bool = True, touches: dict | None = None, **load) -> None:
        data = modelling.load_model(self.settings, D, model)[0].model_dump(mode="json", exclude_none=True)
        data["load"] = {**(data.get("load") or {}), "pattern": "merge", "delete_missing": True, **load}
        self.put({**data, "model": f"{model}_twin", "load": dict(data["load"])})
        data["load"]["rebuild"] = "changed"
        given = {"txn": {"transaction_id": "transaction_id"}, "pan": PAN_TOUCHES} if touches is None else touches
        for i in data["inputs"]:
            i.pop("touches", None)
            if i["alias"] in given:
                i["touches"] = given[i["alias"]]
        self.put(data)
        if check:
            found = changed_check.check(self.settings, D, model, rounds=3)
            assert found["passed"], found

    def put(self, data: dict) -> None:
        modelling.save_model(self.settings, D, data)
        modelling.publish_model(self.settings, D, data["model"])

    def run(self, model: str = "card_transaction", **kw) -> dict:
        out = modelling.run_model(self.settings, D, model, engine=self.engine, **kw)
        assert out["status"] == "passed", out["message"]
        return out

    def both(self, model: str = "card_transaction", **kw) -> dict:
        """Run the model and its twin, and compare the tables."""
        out = self.run(model, **kw)
        self.run(f"{model}_twin", **{k: v for k, v in kw.items() if k == "params"})
        assert self.table(model) == self.table(f"{model}_twin")
        return out["built"]

    def table(self, model: str) -> dict:
        layer = modelling.load_model(self.settings, D, model)[0].layer
        with catalog.engine_session(self.settings, self.engine) as eng:
            rows = eng.load_arrow(layer, model).to_pylist()
        assert len({r["key_hash"] for r in rows}) == len(rows)
        return {r["key_hash"]: r["record_hash"] for r in rows}

    def place(self, model: str = "card_transaction") -> changed_rows.Place | None:
        layer = modelling.load_model(self.settings, D, model)[0].layer
        with catalog.engine_session(self.settings, self.engine) as eng:
            return changed_rows.Place.load(eng.model_place(layer, model))


@pytest.fixture
def make(tmp_path, settings, request):
    def world(engine: str = "local") -> World:
        if engine == "spark":
            request.getfixturevalue("spark_ok")
        shutil.copytree(REPO / "specs", tmp_path / "specs")
        return World(replace(settings, specs=tmp_path / "specs"), engine)

    return world


def names(built: dict) -> dict:
    return {i["ref"]: i["rows"] for i in built.get("inputs", [])}


# A3 ------------------------------------------------------------------------------------------------------------

def test_a_model_without_the_setting_keeps_its_files_as_they_were(settings):
    for name in ("card_transaction", "settlement_entry", "merchant_activity"):
        spec, _ = modelling.load_model(settings, D, name)
        text = modelling.dump_model(spec)
        assert not any(w in text for w in ("rebuild", "touches", "on_change", "full_every"))
        if spec.load is not None:
            assert set(spec.load.model_dump()) == {"pattern", "change_detection", "when_no_rows", "delete_missing", "publish"}


def test_the_setting_is_written_and_read_again(settings):
    data = modelling.load_model(settings, D, "card_transaction")[0].model_dump(mode="json")
    data["load"] = {"rebuild": "changed", "full_every": "2 day"}
    data["inputs"][0]["touches"] = {"transaction_id": "transaction_id"}
    data["inputs"][1] |= {"touches": PAN_TOUCHES + ";", "on_change": "ignore"}
    spec = ModelSpec.model_validate(data)
    assert ModelSpec.model_validate(yaml.safe_load(modelling.dump_model(spec))) == spec
    assert spec.load.full_every == "2 days" and spec.inputs[1].touches == PAN_TOUCHES
    for load in ({"pattern": "append"}, {"pattern": "full"}):
        with pytest.raises(ValidationError, match="only the changed rows can be built with pattern: merge"):
            ModelSpec.model_validate({**data, "load": {**load, "rebuild": "changed"}})
    data["inputs"][0]["touches"] = {"status": "status"}
    with pytest.raises(ValidationError, match="not a key column"):
        ModelSpec.model_validate(data)


# A4 to A8 -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("engine", ENGINES)
def test_only_the_touched_rows_are_built(make, engine):
    w = make(engine)
    w.load()
    w.save()
    first = w.both()
    n = first["of"]
    assert first == {"mode": "all", "rows": n, "of": n, "reason": "No earlier run saved which changes it had read"}

    w.set(PAN, 2, issuer_country="XX")
    w.set(TXN, 0, amount=Decimal("1.23"))
    w.set(TXN, 1, status="changed")
    w.load(TXN, PAN)
    cards = sum(r["pan_id"] == w.rows[PAN][2]["pan_id"] for r in w.rows[TXN])
    built = w.both()
    assert built["mode"] == "changed" and names(built) == {TXN: 2, PAN: cards}
    assert built["rows"] == cards + 2 < n == built["of"]

    again = w.run()
    assert again["built"] == {"mode": "changed", "rows": 0, "of": n, "inputs": []}
    assert "Nothing changed" in again["message"]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("history", ["scd2", "append"])
def test_a_row_that_moves_to_another_parent_touches_both(make, engine, history):
    w = make(engine)
    for name in (TXN, PAN):
        w.edit(name, load_mode="incremental_file", datalake={"history": history, "change_list": True})
    w.load()
    data = {"domain": D, "model": "per_card", "layer": "master", "key": ["pan_id"],
            "inputs": [{"ref": TXN, "alias": "txn"}],
            "build": {"mode": "sql", "sql": "SELECT pan_id, COUNT(*) AS n, SUM(amount) AS total FROM txn GROUP BY pan_id"}}
    w.put(data)
    w.save("per_card", touches={"txn": {"pan_id": "pan_id"}})
    w.both("per_card")
    before, after = w.rows[TXN][0]["pan_id"], w.rows[PAN][7]["pan_id"]
    assert before != after
    w.set(TXN, 0, pan_id=after)
    w.load(TXN)
    built = w.both("per_card")
    cards = {r["pan_id"] for r in w.rows[TXN]} | {before}  # an append-only table gets, and lists, the whole file again
    assert built["mode"] == "changed" and names(built) == {TXN: 2 if history == "scd2" else len(cards)}


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("delete_missing", [True, False])
def test_an_input_row_that_is_gone(make, engine, delete_missing):
    w = make(engine)
    w.load()
    w.save(delete_missing=delete_missing)
    n = w.both()["of"]
    del w.rows[TXN][3]
    w.load(TXN)
    out = w.both()
    assert out == {"mode": "changed", "rows": 0, "of": n - delete_missing, "inputs": [
        {"ref": TXN, "alias": "txn", "rows": 1}]}


@pytest.mark.parametrize("engine", ENGINES)
def test_a_key_with_a_blank_part_is_updated_and_not_added_again(make, engine):
    w = make(engine)
    fee = 5
    w.set(SD, fee, modification_reference=None)
    w.load()
    w.save("settlement_entry", touches={"sd": {k: k for k in w.spec(SD).key}, "txn": {"psp_reference": "psp_reference"}})
    n = w.both("settlement_entry")["of"]
    w.set(SD, fee, commission=Decimal("9.99"))
    w.set(TXN, 0, status="late")
    w.load(SD, TXN)
    built = w.both("settlement_entry")
    assert built["mode"] == "changed" and built["of"] == n and names(built) == {SD: 1, TXN: 1}


@pytest.mark.parametrize("engine", ENGINES)
def test_a_run_that_fails_in_the_write_is_done_again(make, engine, monkeypatch):
    w = make(engine)
    w.load()
    w.save()
    w.both()
    place = w.place()
    w.set(TXN, 0, status="changed")
    w.load(TXN)
    from prism.engine.local_iceberg import LocalIcebergEngine
    from prism.engine.spark_iceberg import SparkIcebergEngine

    def broken(*a, **k):
        raise modelling.ModelError("the disk is full")

    with monkeypatch.context() as m:
        m.setattr(LocalIcebergEngine, "replace_table", broken)
        m.setattr(SparkIcebergEngine, "_merge_model", broken)
        assert modelling.run_model(w.settings, D, "card_transaction", engine=engine)["status"] == "failed"
    assert w.place() == place
    w.set(TXN, 1, status="changed")
    w.load(TXN)
    assert names(w.both()) == {TXN: 2}


# A9: when all rows are built -------------------------------------------------------------------------------------

@contextmanager
def later(days: int):
    """Runs in the block think it is some days later."""
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(days=days)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(modelling, "datetime", Clock)
        yield


@pytest.mark.parametrize("engine", ENGINES)
def test_a_run_builds_all_rows_when_the_changes_cannot_be_trusted(make, engine):
    w = make(engine)
    w.load()
    w.save()
    w.both()

    # The change list says that everything may have changed: here a load wrote no list in between
    w.edit(PAN, datalake={"history": "scd2"})
    w.set(PAN, 0, issuer_country="YY")
    w.load(PAN)
    assert f"{PAN} changed, and it keeps no change list" in w.both()["reason"]
    w.edit(PAN, datalake={"history": "scd2", "change_list": True})
    w.set(PAN, 1, issuer_country="YY")
    w.load(PAN)
    assert "keeps no change list, or did not keep one yet at the last run" in w.both()["reason"]
    w.set(PAN, 1, issuer_country="ZZ")
    w.load(PAN)
    assert w.both()["mode"] == "changed"

    # The same, but the model did not run while the list was off: the list itself says it
    w.edit(PAN, datalake={"history": "scd2"})
    w.set(PAN, 0, issuer_country="QQ")
    w.load(PAN)
    w.edit(PAN, datalake={"history": "scd2", "change_list": True})
    w.set(PAN, 1, issuer_country="QQ")
    w.load(PAN)
    assert w.both()["reason"] == f"The change list of {PAN} says that all its rows may have changed"

    # An input without `touches`, and one that waits
    w.save(touches={"txn": {"transaction_id": "transaction_id"}})
    assert "has a new version since the last run" in w.both()["reason"]
    w.set(PAN, 1, issuer_country="WW")
    w.load(PAN)
    assert w.both()["reason"] == f"{PAN} changed, and the model does not say which rows a change there touches"


def test_the_table_of_an_input_was_put_back(make):
    w = make()
    w.load()
    w.save()
    w.both()
    w.set(TXN, 0, status="changed")
    w.load(TXN)
    with catalog.engine_session(w.settings) as eng:
        tbl = eng.catalog.load_table(f"datalake.{w.spec(TXN).table_name}")
        first = tbl.metadata.snapshots[0].snapshot_id
    w.both()
    with catalog.engine_session(w.settings) as eng:
        tbl = eng.catalog.load_table(f"datalake.{w.spec(TXN).table_name}")
        with tbl.manage_snapshots() as ms:
            ms.rollback_to_snapshot(first)
    built = w.run()["built"]
    assert built["reason"] == f"The table of {TXN} was made again or put back to an earlier time"


def test_an_input_read_from_sample_rows_builds_all_rows(make):
    w = make()
    w.load(TXN)
    w.save()
    w.both()
    w.set(TXN, 0, status="changed")
    w.load(TXN)
    assert w.both()["reason"].startswith(f"{PAN} was not read from its own table on this engine")


@pytest.mark.spark
def test_an_input_read_from_the_other_engine_builds_all_rows(make, spark_ok):  # noqa: F811
    w = make()
    w.load()
    w.save()
    w.engine = "spark"  # the inputs are loaded on the local engine only
    for _ in range(2):
        built = w.run()["built"]
        assert built["mode"] == "all"
    assert "was not read from its own table on this engine" in built["reason"]


def test_many_touched_rows_build_all_rows(make, monkeypatch):
    w = make()
    w.load()
    w.save()
    w.both()
    monkeypatch.setattr(changed_rows, "FEW_ROWS", 2)
    for i in range(6):
        w.set(TXN, i, status="changed")
    w.load(TXN)
    built = w.both()
    assert built["reason"] == f"6 of {built['of']} rows are touched. That is more than 10%, so building all rows is as quick"
    assert built["corrected"] == 0
    w.settings.models["changed_rows_limit"] = 0.9
    for i in range(6):
        w.set(TXN, i, status="again")
    w.load(TXN)
    assert w.both()["mode"] == "changed"


def test_a_key_from_two_inputs_when_both_change_in_one_run(make, monkeypatch):
    """The old key needs the old card and the old transaction, and both have moved on."""
    w = make()
    for i, r in enumerate(w.rows[TXN]):
        w.set(TXN, i, pan_id=w.rows[PAN][0 if i == 0 else 1]["pan_id"], currency_code="EUR")
    w.set(PAN, 0, card_scheme="S1")
    w.load()
    data = {"domain": D, "model": "schemes", "layer": "master", "key": ["k"], "history": "scd1",
            "inputs": [{"ref": TXN, "alias": "txn"}, {"ref": PAN, "alias": "pan"}],
            "load": {"pattern": "merge", "delete_missing": True}, "build": {"mode": "sql", "sql": """
                SELECT pan.card_scheme || '-' || txn.currency_code AS k, SUM(txn.amount) AS a, COUNT(*) AS n
                FROM txn JOIN pan ON pan.pan_id = txn.pan_id GROUP BY 1"""}}
    w.put({**data, "model": "schemes_twin"})
    w.put(modelling.with_changed_rows(w.settings, D, data)[0])
    monkeypatch.setattr(modelling, "changed_check_passed", lambda *a: True)
    w.both("schemes")
    w.set(PAN, 0, card_scheme="S2")
    w.set(TXN, 0, currency_code="USD")
    w.load(TXN, PAN)
    w.both("schemes")


def test_a_model_that_reads_the_history_columns(make):
    w = make()
    w.load()
    data = {"domain": D, "model": "versions", "layer": "master", "key": ["transaction_id"], "history": "scd1",
            "inputs": [{"ref": TXN, "alias": "txn", "read": "history"}],
            "load": {"pattern": "merge", "delete_missing": True}, "build": {"mode": "sql", "sql": """
                SELECT transaction_id, COUNT(*) AS n, MAX(record_effective_date) AS since FROM txn GROUP BY 1"""}}
    w.put({**data, "model": "versions_twin"})
    w.put(modelling.with_changed_rows(w.settings, D, data)[0])
    assert changed_check.check(w.settings, D, "versions", rounds=3)["passed"]
    w.both("versions")
    w.set(TXN, 0, status="changed")
    w.load(TXN)
    built = w.both("versions")
    assert (built["mode"], built["rows"]) == ("changed", 1)


@pytest.mark.parametrize("engine", ENGINES)
def test_a_row_written_again_with_the_same_values_was_not_wrong(make, engine):
    w = make(engine)
    w.load()
    w.save(change_detection="none")
    w.both()
    out = w.run(all_rows=True)
    assert out["built"]["corrected"] == 0 and "wrong" not in out["message"]


@pytest.mark.spark
def test_kept_rows_on_spark_are_worked_out_once(settings, spark_ok):  # noqa: F811
    """Spark lets a persisted frame go when the name it was read by is dropped."""
    from pyspark.sql import functions as F

    with catalog.engine_session(settings, "spark") as eng:
        seen = eng.spark.sparkContext.accumulator(0)

        def look(x):
            seen.add(1)
            return x

        rows = eng.spark.range(50).select(F.udf(look, "bigint")("id").alias("id"))
        kept, n = eng.rows_as_they_are(eng.query_frame("SELECT * FROM r", {"r": rows}))
        for _ in range(3):
            assert eng.query_frame("SELECT * FROM r WHERE id >= 0", {"r": kept}).count() == n == 50
        assert seen.value == 50


def test_a_wrong_limit_in_the_config_is_not_used(settings):
    for value in (0, 20, "a", True, None):
        settings.models["changed_rows_limit"] = value
        assert changed_rows.limit(settings) == changed_rows.LIMIT


def test_a_parameter_with_another_value_builds_all_rows(make):
    w = make()
    w.load()
    w.save("merchant_activity", touches={"txn": {"merchant_account": "merchant_account"}, "pan": None})
    for day in ("2026-11-02", "2026-11-03"):
        built = w.both("merchant_activity", params={"business_date": day})
    assert built["reason"] == "business_date is not the same as in the last run"
    w.set(TXN, 0, amount=Decimal("5.00"))
    w.load(TXN)
    built = w.both("merchant_activity", params={"business_date": "2026-11-03"})
    assert built["mode"] == "changed" and names(built) == {TXN: 1}


def test_all_rows_are_built_again_after_some_days_and_compared(make):
    w = make()
    w.load()
    w.save(full_every="3 days")
    w.both()
    w.set(TXN, 0, status="changed")
    w.load(TXN)
    with later(2):
        assert w.both()["mode"] == "changed"
    w.set(TXN, 0, status="again")
    w.load(TXN)
    with later(4):
        built = w.both()
    assert built["reason"] == "All rows were last built more than 3 days ago" and built["corrected"] == 0
    with later(5):
        assert w.both()["mode"] == "changed"


@pytest.mark.parametrize("engine", ENGINES)
def test_a_build_of_all_rows_counts_the_rows_it_corrected(make, engine, monkeypatch):
    w = make(engine)
    w.load()
    w.save(check=False, touches={"txn": {"transaction_id": "transaction_id"},
                                 "pan": "SELECT pan.pan_id AS transaction_id FROM pan"})  # wrong on purpose
    monkeypatch.setattr(modelling, "changed_check_passed", lambda *a: True)
    w.both()
    w.set(PAN, 0, issuer_country="YY")
    w.load(PAN)
    assert w.run()["built"]["mode"] == "changed"
    w.set(TXN, 1, status="changed")  # a waiting change is not a wrong row
    w.load(TXN)
    out = w.run(all_rows=True)
    card = w.rows[PAN][0]["pan_id"]
    wrong = sum(r["pan_id"] == card != r["transaction_id"] for r in w.rows[TXN])
    assert out["built"]["reason"] == "You asked for it" and out["built"]["corrected"] == wrong > 0
    assert f"Warning: {wrong} rows were wrong" in out["message"]
    assert w.run(all_rows=True)["built"]["corrected"] == 0


@pytest.mark.parametrize("engine", ENGINES)
def test_changes_of_an_ignored_input_wait_and_are_named(make, engine):
    w = make(engine)
    w.load()
    w.save(check=False, touches={"txn": {"transaction_id": "transaction_id"}})
    data = modelling.load_model(w.settings, D, "card_transaction")[0].model_dump(mode="json")
    data["inputs"][1]["on_change"] = "ignore"
    w.put(data)
    assert changed_check.check(w.settings, D, "card_transaction", rounds=3)["passed"]
    w.run()
    w.set(PAN, 0, issuer_country="YY")
    w.load(PAN)
    for _ in range(2):
        built = w.run()["built"]
        assert (built["mode"], built["rows"], built["ignored"]) == ("changed", 0, [PAN])
    built = w.both(all_rows=True)
    assert built["ignored"] == [PAN] and "corrected" not in built
    assert "ignored" not in w.run()["built"]


@pytest.mark.parametrize("engine", ENGINES)
def test_random_changes_through_the_engine(make, engine):
    """A11 on the tables of an engine: a few rounds. The 200 rounds run in memory, in test_sql_reach.py."""
    import random

    rng = random.Random(3)
    w = make(engine)
    w.load()
    w.save()
    w.both()
    modes = set()
    for _ in range(4 if engine == "spark" else 8):
        for name in (TXN, PAN):
            for _ in range(rng.randint(0, 2)):
                n, other = rng.randrange(len(w.rows[name])), rng.choice(w.rows[name])
                column = rng.choice([c for c in w.rows[name][n] if c not in w.spec(name).key])
                w.set(name, n, **{column: other[column]})
            if rng.random() < 0.4:
                del w.rows[name][rng.randrange(len(w.rows[name]))]
        w.load(TXN, PAN)
        modes.add(w.both()["mode"])
    assert modes == {"changed"}


# A12 and A13: the check ----------------------------------------------------------------------------------------

def test_the_check_finds_a_wrong_touches_and_names_the_input(make):
    w = make()
    w.load()
    w.save(check=False, touches={"txn": {"transaction_id": "transaction_id"},
                                 "pan": "SELECT pan.pan_id AS transaction_id FROM pan"})
    found = changed_check.check(w.settings, D, "card_transaction")
    assert not found["passed"]
    by_ref = {i["ref"]: i for i in found["inputs"]}
    assert by_ref[TXN]["status"] == "passed" and by_ref[PAN]["status"] == "failed"
    assert by_ref[PAN]["rows"][0]["problem"] == "has old values" and "transaction_id" in by_ref[PAN]["rows"][0]["key"]
    w.both()
    assert w.both()["reason"].startswith("Check changed rows has not passed")


def test_a_pass_holds_only_for_the_same_text_of_the_model_and_its_inputs(make):
    w = make()
    w.load()
    w.save()
    w.both()
    assert w.both()["mode"] == "changed"
    columns = yaml.safe_load(w.path(PAN).read_text())["columns"]
    w.edit(PAN, columns=[{**c, "type": "bigint"} if c["name"] == "expiry_year" else c for c in columns])
    assert w.both()["reason"].startswith("Check changed rows has not passed")
    assert changed_check.check(w.settings, D, "card_transaction", rounds=3)["passed"]
    assert w.both()["mode"] == "changed"


def test_touches_that_cannot_work_is_refused_in_words(make):
    w = make()
    for sql, said in {
        "SELECT txn.status FROM txn JOIN pan ON pan.pan_id = txn.pan_id": "It can give key columns only: transaction_id",
        "SELECT txn.transaction_id FROM txn": "does not read pan",
        "SELECT txn.transaction_id FROM nothing JOIN pan": "does not run",
        "SELECT txn.transaction_id FROM txn JOIN pan ON pan.pan_id = :run_id": "cannot use parameters",
    }.items():
        w.save(check=False, touches={"pan": sql})
        found = changed_check.check(w.settings, D, "card_transaction")
        assert not found["passed"] and said in found["error"], found


def test_the_list_of_changes_is_read_from_the_saved_place_only(make):
    """docs/change-list.md, "Reading it": a run reads what came after its place, and an older list is not enough."""
    w = make()
    w.load()
    spec = w.spec(TXN)
    with catalog.engine_session(w.settings) as eng:
        first = eng.save_place("datalake", spec.table_name)
    w.set(TXN, 0, status="one")
    w.load(TXN)
    w.set(TXN, 1, status="two")
    w.load(TXN)
    with catalog.engine_session(w.settings) as eng:
        now, listed = eng.save_place("datalake", spec.table_name), change_list.table_name(spec.table_name)
        everything, keys = eng.listed_keys("datalake", listed, first["list"], now["list"])
        assert not everything and keys.num_rows == 2
        assert eng.listed_keys("datalake", listed, now["list"], first["list"]) == (False, None)
        assert eng.listed_keys("datalake", listed, 1, now["list"]) == (False, None)


# A18: a model that follows the changes of another model -----------------------------------------------------------

BASE, MASTER, MART = "card_transaction", "card_total", "issuer_total"


def chain(w: World, mart: bool = False) -> None:
    """A master that reads the base model, and a mart that reads the master, each with its twin."""
    w.save()
    total = {"spec_version": 1, "domain": D, "owner": "domain owner", "history": "scd1", "tests": {"generated": ["key_unique"]}}
    w.put({**total, "model": MASTER, "layer": "master", "description": "One row for each card.", "key": ["pan_token"],
           "inputs": [{"ref": BASE, "alias": "t", "kind": "model"}],
           "build": {"mode": "sql", "sql": "SELECT t.pan_token, max(t.issuer_country) AS issuer_country, count(*) AS n, "
                                           "sum(t.signed_amount) AS amount FROM t GROUP BY t.pan_token"}})
    w.save(MASTER, touches={"t": {"pan_token": "pan_token"}})
    if mart:
        w.put({**total, "model": MART, "layer": "mart", "description": "One row for each country.",
               "key": ["issuer_country"], "inputs": [{"ref": MASTER, "alias": "c", "kind": "model"}],
               "build": {"mode": "sql", "sql": "SELECT c.issuer_country, count(*) AS cards, sum(c.amount) AS amount "
                                               "FROM c GROUP BY c.issuer_country"}})
        w.save(MART, touches={"c": {"issuer_country": "issuer_country"}})


def model_list(w: World, layer: str, model: str) -> list[dict]:
    """The rows of a model's change list, oldest first."""
    with catalog.engine_session(w.settings, w.engine) as eng:
        rows = eng.load_arrow(layer, change_list.table_name(model)).to_pylist()
    return sorted(rows, key=lambda r: (r[w.settings.col("load_timestamp")], r["key_hash"] or ""))


@pytest.mark.parametrize("engine", ENGINES)
def test_a_master_builds_only_what_changed_in_its_base_model(make, engine):
    w = make(engine)
    w.load()
    chain(w)
    w.both(BASE)
    assert w.both(MASTER)["reason"].startswith("No earlier run saved")
    first = w.rows[TXN][0]
    other = next(r["pan_id"] for r in w.rows[PAN] if r["pan_id"] != first["pan_id"] and r["pan_id"] in {t["pan_id"] for t in w.rows[TXN]})
    w.set(TXN, 0, pan_id=other)  # to another card: both cards have a new total
    w.load(TXN)
    assert w.both(BASE)["rows"] == 1
    built = w.both(MASTER)
    assert built["mode"] == "changed" and built["rows"] == 2 and names(built) == {BASE: 2}
    # A run of the base that finds nothing leaves nothing for the master
    w.both(BASE)
    built = w.both(MASTER)
    assert built["mode"] == "changed" and built["rows"] == 0


@pytest.mark.parametrize("engine", ENGINES)
def test_the_change_list_of_a_model(make, engine):
    w = make(engine)
    w.load()
    w.save()
    w.both()
    rows = model_list(w, "base", BASE)
    assert [(r["change_type"], r["key_hash"]) for r in rows] == [("A", None)]  # a new table: read all of it
    w.set(TXN, 0, status="held")
    new = {**w.rows[TXN][1], "transaction_id": 999_999}
    gone = w.rows[TXN].pop()
    w.rows[TXN].append(new)
    w.load(TXN)
    out = w.run()
    rows = model_list(w, "base", BASE)[1:]
    assert sorted(r["change_type"] for r in rows) == ["D", "I", "U"] and not any(r["changed_columns"] for r in rows)
    assert len({r["key_hash"] for r in rows}) == 3 and gone["transaction_id"] != new["transaction_id"]
    c = w.settings.col
    assert {r[c("batch_id")] for r in rows} == {out["run_id"]}
    assert all(r[c("load_timestamp")] and r[c("etl_business_date")] and r["load_date"] for r in rows)
    w.run()  # nothing changed: nothing more in the list, and the table still says where the list is
    w.run(all_rows=True)
    assert len(model_list(w, "base", BASE)) == 4
    with catalog.engine_session(w.settings, w.engine) as eng:
        assert eng.save_place("base", BASE)["list"]


@pytest.mark.parametrize("engine", ENGINES)
def test_a_build_of_all_rows_lists_the_real_differences(make, engine):
    """A mart follows a master, a master a base. When the base builds all its rows, the others still build a few."""
    w = make(engine)
    w.load()
    chain(w, mart=True)
    for m in (BASE, MASTER, MART):
        w.both(m)
    w.set(TXN, 0, amount=Decimal("999.99"))
    w.load(TXN)
    assert w.both(BASE, all_rows=True)["mode"] == "all"
    assert w.both(MASTER)["rows"] == 1
    built = w.both(MART)
    assert built["mode"] == "changed" and built["rows"] == 1 and names(built) == {MASTER: 1}


@pytest.mark.parametrize("engine", ENGINES)
def test_new_columns_in_a_base_model_build_all_rows_of_its_master(make, engine):
    w = make(engine)
    w.load()
    chain(w)
    w.both(BASE)
    w.both(MASTER)
    data = modelling.load_model(w.settings, D, BASE)[0].model_dump(mode="json", exclude_none=True)
    data["build"]["sql"] = data["build"]["sql"].replace("txn.status,", "txn.status, txn.pan_id AS card,")
    w.put({**data, "columns": []})
    w.save()
    w.both(BASE)
    assert model_list(w, "base", BASE)[-1]["change_type"] == "A"
    assert changed_check.check(w.settings, D, MASTER, rounds=3)["passed"]
    w.both(MASTER)  # the base has other columns, so its text is new for the master
    w.set(TXN, 0, amount=Decimal("5.00"))
    w.load(TXN)
    w.both(BASE)
    assert w.both(MASTER)["mode"] == "changed"


def test_a_master_whose_base_model_builds_all_rows_does_the_same(make):
    w = make()
    w.load()
    chain(w)
    data = modelling.load_model(w.settings, D, BASE)[0].model_dump(mode="json", exclude_none=True)
    w.put({**data, "load": {**data["load"], "rebuild": "all"}})
    changed_check.check(w.settings, D, MASTER, rounds=3)
    w.run(BASE)
    w.both(MASTER)
    w.set(TXN, 0, amount=Decimal("5.00"))
    w.load(TXN)
    w.run(BASE)
    assert "it keeps no change list" in w.both(MASTER)["reason"]


@pytest.mark.parametrize("engine", ENGINES)
def test_an_input_model_with_no_rows_left(make, engine):
    """Its rows then do not come from its own table (D128), so what it listed says nothing about them."""
    w = make(engine)
    w.load()
    chain(w)
    w.both(BASE)
    w.both(MASTER)
    with catalog.engine_session(w.settings, w.engine) as eng:
        if engine == "local":
            eng.catalog.load_table(f"base.{BASE}").delete("transaction_id IS NOT NULL")
        else:
            eng.spark.sql(f"DELETE FROM {eng.cat}.base.{BASE} WHERE transaction_id IS NOT NULL")
        assert eng.save_place("base", BASE) is None
    assert "was not read from its own table" in w.both(MASTER)["reason"]


@pytest.mark.parametrize("engine", ENGINES)
def test_a_master_reads_its_base_as_of_the_save_it_notes(make, engine, monkeypatch):
    """Another PRISM can finish a run of the base while the master runs. The master must not use rows that its saved
    place does not have: their old values would be nowhere when they change again."""
    w = make(engine)
    w.load()
    chain(w)
    w.both(BASE)
    w.both(MASTER)
    before = w.table(MASTER)
    taken = changed_rows.Rebuild.__init__

    def then_the_base_moves(self, *a, **k):
        taken(self, *a, **k)
        if self.spec.model == MASTER:
            w.set(TXN, 0, amount=Decimal("77.00"))
            w.load(TXN)
            w.run(BASE)

    with monkeypatch.context() as m:
        m.setattr(changed_rows.Rebuild, "__init__", then_the_base_moves)
        w.run(MASTER, all_rows=True)
    assert w.table(MASTER) == before
    assert w.both(MASTER)["rows"] == 1


@pytest.mark.parametrize("engine", ENGINES)
def test_a_base_run_that_fails_in_the_write_lists_its_changes_again(make, engine, monkeypatch):
    w = make(engine)
    w.load()
    chain(w)
    w.both(BASE)
    w.both(MASTER)
    w.set(TXN, 0, amount=Decimal("5.00"))
    w.load(TXN)

    def broken(*a, **k):
        raise RuntimeError("the disk is full")

    with monkeypatch.context() as m:
        if engine == "local":
            from pyiceberg.table import Table

            m.setattr(Table, "overwrite", broken)
        else:
            from prism.engine.spark_iceberg import SparkIcebergEngine

            m.setattr(SparkIcebergEngine, "_merge_model", broken)
        with pytest.raises(RuntimeError):
            modelling.run_model(w.settings, D, BASE, engine=engine)
    built = w.both(MASTER)
    assert built["mode"] == "changed" and built["rows"] == 0  # the base table did not move
    w.both(BASE)
    assert w.both(MASTER)["rows"] == 1


@pytest.mark.parametrize("engine", ENGINES)
def test_random_changes_through_a_chain_of_models(make, engine):
    import random

    rng = random.Random(5)
    w = make(engine)
    w.load()
    chain(w, mart=True)
    for m in (BASE, MASTER, MART):
        w.both(m)
    modes = set()
    for _ in range(3 if engine == "spark" else 8):
        for name in (TXN, PAN):
            for _ in range(rng.randint(0, 2)):
                n, other = rng.randrange(len(w.rows[name])), rng.choice(w.rows[name])
                column = rng.choice([c for c in w.rows[name][n] if c not in w.spec(name).key])
                w.set(name, n, **{column: other[column]})
            if rng.random() < 0.3:
                del w.rows[name][rng.randrange(len(w.rows[name]))]
        w.load(TXN, PAN)
        # The base can run more than once before the others do
        ran = [BASE] + [m for m in (MASTER, MART) if rng.random() < 0.7]
        for m in ran:
            w.run(m)
    for m in (BASE, MASTER, MART):
        modes.add(w.both(m)["mode"])
    assert modes == {"changed"}


def test_no_model_takes_the_name_of_a_change_list(make):
    w = make()
    w.save(check=False)
    data = modelling.load_model(w.settings, D, BASE)[0].model_dump(mode="json", exclude_none=True)
    data["load"]["rebuild"] = "all"
    for i in data["inputs"]:
        i.pop("touches", None)
    taken = {**data, "model": f"{BASE}_changes"}
    with pytest.raises(modelling.ModelError, match="The change list of card_transaction is the table base.card_transaction_changes"):
        modelling.save_model(w.settings, D, taken)
    modelling.save_model(w.settings, D, {**taken, "layer": "master"})  # another layer, another table
    modelling.save_model(w.settings, D, {**data, "model": "other_changes"})
    following = modelling.load_model(w.settings, D, BASE)[0].model_dump(mode="json", exclude_none=True)
    with pytest.raises(modelling.ModelError, match="The change list of other is the table base.other_changes"):
        modelling.save_model(w.settings, D, {**following, "model": "other"})


@pytest.mark.parametrize("engine", ENGINES)
def test_a_change_list_and_a_model_never_share_a_table(make, engine):
    """The list stays when the setting is turned off, and its rows must not become rows of a model."""
    w = make(engine)
    w.load()
    w.save()
    w.run()
    data = modelling.load_model(w.settings, D, BASE)[0].model_dump(mode="json", exclude_none=True)
    off = {**data, "load": {**data["load"], "rebuild": "all"}}
    w.put(off)
    w.put({**off, "model": f"{BASE}_changes"})
    out = modelling.run_model(w.settings, D, f"{BASE}_changes", engine=engine)
    assert out["status"] == "failed" and "base.card_transaction_changes is the change list of card_transaction" in out["message"]
    assert [r["change_type"] for r in model_list(w, "base", BASE)] == ["A"]
    # The other way round: the model is there first
    w.put({**off, "model": "other_changes"})
    w.run("other_changes")
    before = w.table("other_changes")
    modelling._paths(w.settings, D, "other_changes")["published"].unlink()  # deleted; its table stays
    w.put({**data, "model": "other"})
    out = modelling.run_model(w.settings, D, "other", engine=engine)
    assert out["status"] == "failed" and "base.other_changes is not a change list" in out["message"], out["message"]
    with catalog.engine_session(w.settings, engine) as eng:
        assert eng.load_arrow("base", "other_changes").num_rows == len(before)


@pytest.mark.parametrize("engine", ENGINES)
def test_two_input_models_that_change_in_one_run_one_with_a_filter(make, engine):
    w = make(engine)
    w.load()
    chain(w)
    joined = "SELECT t.transaction_id, t.status, c.n FROM t LEFT JOIN c ON c.pan_token = t.pan_token"
    w.put({"spec_version": 1, "domain": D, "owner": "domain owner", "history": "scd1", "model": "with_total",
           "layer": "master", "description": "Each settled transaction with the number of its card.",
           "key": ["transaction_id"], "inputs": [{"ref": BASE, "alias": "t", "kind": "model", "filter": "status <> 'held'"},
                                                 {"ref": MASTER, "alias": "c", "kind": "model"}],
           "build": {"mode": "sql", "sql": joined}, "tests": {"generated": ["key_unique"]}})
    w.save("with_total", touches={"t": {"transaction_id": "transaction_id"},
                                  "c": joined.replace("t.status, c.n", "").replace("transaction_id, ", "transaction_id ").replace("LEFT ", "")})
    for m in (BASE, MASTER, "with_total"):
        w.both(m)
    for values in ({"status": "held"}, {"status": "ok", "pan_id": w.rows[PAN][1]["pan_id"]}):  # out of the filter, and in again
        w.set(TXN, 0, **values)
        w.rows[TXN].pop()
        w.load(TXN)
        w.both(BASE)
        w.both(MASTER)
        built = w.both("with_total")
        assert built["mode"] == "changed" and set(names(built)) == {BASE, MASTER}


def test_the_list_of_a_model_is_in_the_form_the_query_page_and_the_job_config(make):
    from prism.core import query

    w = make()
    w.load()
    chain(w)
    spec = modelling.load_model(w.settings, D, MASTER)[0]
    found = modelling.changed_rows_options(w.settings, D, spec.model_dump(mode="json", exclude_none=True))
    assert found["inputs"][0]["change_list"] is True
    w.both(BASE)
    listed = {(t["layer"], t["table"]) for t in query.list_tables(w.settings, D)["tables"]}
    assert ("base", f"{BASE}_changes") in listed and ("master", f"{MASTER}_changes") not in listed
    assert modelling.spark_compiled(w.settings, spec)["changed_rows"]["change_list"] == f"master.{MASTER}_changes"


# The API of the model form and the Runs page ---------------------------------------------------------------------

def test_the_form_can_ask_check_and_run_through_the_api(make):
    from fastapi.testclient import TestClient

    from prism.api.app import create_app

    w = make()
    w.load()
    client, base = TestClient(create_app(w.settings)), f"/api/domains/{D}/models"
    spec = client.get(f"{base}/card_transaction").json()["spec"]
    found = client.post(f"{base}/changed-rows", json={"spec": spec}).json()
    assert found["possible"] and [i["change_list"] for i in found["inputs"]] == [True, True]
    clock = {**spec, "build": {"mode": "sql", "sql": "SELECT transaction_id, CURRENT_DATE AS d FROM txn"}}
    assert "Use :business_date" in client.post(f"{base}/changed-rows", json={"spec": clock}).json()["reason"]

    data, _ = modelling.with_changed_rows(w.settings, D, spec)
    detail = client.put(f"{base}/card_transaction", json={"spec": data}).json()
    assert detail["changed_check"] is None and detail["spec"]["load"]["rebuild"] == "changed"
    assert client.post(f"{base}/card_transaction/check-changed").json()["passed"]
    check = client.get(f"{base}/card_transaction").json()["changed_check"]
    assert check["passed"] and check["current"]
    client.post(f"{base}/card_transaction/run")
    assert client.post(f"{base}/card_transaction/run").json()["built"]["mode"] == "changed"
    assert client.post(f"{base}/card_transaction/run?all_rows=true").json()["built"]["reason"] == "You asked for it"
    runs = client.get(f"{base}/card_transaction").json()["runs"]
    assert runs[0]["built"]["corrected"] == 0
    bad = client.post(f"{base}/preview", json={"spec": {**data, "build": clock["build"]}}).json()
    assert not bad["ok"] and "cannot build only its changed rows" in bad["error"]
