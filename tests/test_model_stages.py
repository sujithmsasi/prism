"""Stages for big model jobs (D156): a step can keep its rows (cache, persist, checkpoint or a work table) and carry
Spark hints (broadcast, repartition, coalesce). PRISM cuts the model into stages at those steps, ships each stage as
its own Spark SQL query in the compiled block, runs the same stages on its own Spark engine, suggests where keeping
a step helps, and Import existing job carries the script's cache, persist, checkpoint and hints over to the steps."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from prism.core import legacy_import, model_steps, modelling
from prism.core.model_spec import ModelSpec
from test_domain_publish import REPO, link

D = "finance_accounting"
MODEL = "merchant_activity"  # latest_txn > txn_signed > txn_card > (by_currency, merchant_totals) > profile


def _data(settings) -> dict:
    spec, _ = modelling.load_model(settings, D, MODEL, prefer_draft=False)
    return spec.model_dump(mode="json", by_alias=True, exclude_none=True)


def _step(data: dict, name: str) -> dict:
    return next(st for st in data["build"]["steps"] if st["name"] == name)


def _spec(data: dict) -> ModelSpec:
    return ModelSpec.model_validate(data)


def _staged(data: dict) -> dict:
    _step(data, "txn_card").update(keep="cache", hints={"broadcast": ["pan"],
                                                        "repartition": {"by": ["merchant_account"], "partitions": 4}})
    _step(data, "by_currency").update(keep="persist", storage="disk")
    _step(data, "profile")["hints"] = {"broadcast": ["c"], "coalesce": 1}
    return data


# S1: the step fields -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("change, message", [
    ({"keep": "cache", "storage": "disk"}, "storage is only for keep: persist"),
    ({"keep": "cache", "checkpoint": True}, "checkpoint already writes a work table"),
    ({"hints": {"repartition": {"partitions": 4}, "coalesce": 2}}, "pick repartition or coalesce"),
    ({"hints": {"repartition": {}}}, "repartition needs columns"),
    ({"hints": {"broadcast": ["txn_card"]}}, "cannot broadcast itself"),
    ({"compute": "athena", "keep": "cache"}, "runs in Athena"),
    ({"keep": "memory"}, "keep"),
])
def test_step_keep_and_hints_are_checked(settings, change, message):
    data = _data(settings)
    _step(data, "txn_card").update(change)
    with pytest.raises(ValidationError, match=message):
        _spec(data)


def test_older_checkpoint_reads_as_a_work_table(settings):
    data = _data(settings)
    _step(data, "txn_card")["checkpoint"] = True
    st = next(s for s in _spec(data).build.steps if s.name == "txn_card")
    assert st.kept() == "table" and st.keep == "none"


# S2: where stages start ----------------------------------------------------------------------------------------

def test_no_keep_is_one_stage_with_the_whole_model(settings):
    spec = _spec(_data(settings))
    steps = model_steps.used_steps(spec)
    assert model_steps.stage_groups(spec, steps) == [steps]


def test_a_kept_step_ends_a_stage_and_a_step_a_later_stage_reads_gets_its_own(settings):
    data = _data(settings)
    _step(data, "by_currency")["keep"] = "cache"
    spec = _spec(data)
    groups = model_steps.stage_groups(spec, model_steps.used_steps(spec))
    # by_currency ends a stage; it reads txn_card, which merchant_totals (a later stage) also reads, so txn_card
    # ends its own stage and both read it by name
    assert groups == [["latest_txn", "txn_signed", "txn_card"], ["by_currency"], ["merchant_totals", "profile"]]


# S3: the compiled stages ---------------------------------------------------------------------------------------

def test_compiled_stages_carry_sql_keep_storage_and_release(settings):
    spec = _spec(_staged(_data(settings)))
    block = modelling.spark_compiled(settings, spec)
    stages = block["stages"]
    assert [s["name"] for s in stages] == ["txn_card", "by_currency", "profile"]
    assert [s["steps"] for s in stages] == [["latest_txn", "txn_signed", "txn_card"], ["by_currency"],
                                            ["merchant_totals", "profile"]]
    assert [(s["keep"], s["storage"]) for s in stages] == [("cache", None), ("persist", "disk"), ("none", None)]
    # both kept stages are read last by the output stage; they are let go after the output is written
    assert [s["release"] for s in stages] == [[], [], ["by_currency", "txn_card"]]
    assert stages[-1]["name"] == spec.build.output
    assert "FROM txn_card" in stages[1]["sql"]
    for s in stages:
        assert "WITH " not in s["sql"] and s["sql"].rstrip().endswith(f") AS {s['name']}")  # steps as subqueries
        assert all(s["sql"][m["start"]:m["end"]] == f":{m['name']}" for m in s["sql_params"])
    assert {m["name"] for m in stages[2]["sql_params"]} == {"open_status", "business_date"}


def test_hints_are_written_as_spark_hints(settings):
    stages = modelling.spark_compiled(settings, _spec(_staged(_data(settings))))["stages"]
    first, last = stages[0]["sql"], stages[2]["sql"]
    assert "BROADCAST(pan)" in first and "REPARTITION(4, merchant_account)" in first
    assert first.index("/*+") < first.index("pan.card_scheme")  # on the step's own query, the join
    assert "BROADCAST(c)" in last and "COALESCE(1)" in last  # the alias the SQL uses, which Spark matches on
    whole = modelling.spark_compiled(settings, _spec(_staged(_data(settings))))["sql"]
    assert "BROADCAST(pan)" in whole and "COALESCE(1)" in whole


def test_a_broadcast_the_step_does_not_join_is_refused(settings):
    data = _data(settings)
    _step(data, "txn_signed")["hints"] = {"broadcast": ["pan"]}
    with pytest.raises(modelling.ModelError, match="broadcast pan is not joined in this step"):
        modelling.spark_compiled(settings, _spec(data))


def test_a_spread_hint_on_a_union_wraps_it(settings):
    data = _data(settings)
    data["build"]["steps"].insert(3, {"name": "card_rows", "type": "union", "inputs": ["txn_card", "txn_card"],
                                      "hints": {"coalesce": 2}})
    _step(data, "by_currency")["from"] = "card_rows"
    spec = _spec(data)
    sql = modelling.spark_compiled(settings, spec)["sql"]
    assert "COALESCE(2)" in sql and "AS __hint" in sql


def test_a_sql_model_is_one_stage(settings):
    link(settings, REPO)
    spec, _ = modelling.load_model(settings, D, "card_transaction", prefer_draft=False)
    block = modelling.spark_compiled(settings, spec)
    assert block["stages"] == [{"name": "card_transaction", "steps": [], "sql": block["sql"],
                                "sql_params": block["sql_params"], "keep": "none", "storage": None, "release": []}]


def test_a_work_table_stage_frees_what_it_read_right_after_it(settings):
    data = _data(settings)
    _step(data, "txn_card")["keep"] = "cache"
    _step(data, "merchant_totals")["keep"] = "table"
    stages = modelling.spark_compiled(settings, _spec(data))["stages"]
    names = [s["name"] for s in stages]
    assert names == ["txn_card", "by_currency", "merchant_totals", "profile"]
    # merchant_totals reads txn_card and works its rows out at once, but by_currency also reads txn_card and is
    # worked out only when the output stage runs, so txn_card stays until the output is written
    assert stages[names.index("merchant_totals")]["release"] == []
    assert stages[-1]["release"] == ["merchant_totals", "txn_card"]


def test_a_cache_is_released_at_a_work_table_stage_when_nothing_later_needs_it(settings):
    data = _data(settings)
    _step(data, "txn_signed")["keep"] = "cache"
    _step(data, "txn_card")["keep"] = "table"
    stages = modelling.spark_compiled(settings, _spec(data))["stages"]
    by_name = {s["name"]: s for s in stages}
    # only txn_card reads txn_signed, and a work table works its rows out at once
    assert by_name["txn_card"]["release"] == ["txn_signed"]
    assert stages[-1]["release"] == ["txn_card"]


# S4: suggestions ----------------------------------------------------------------------------------------------

def test_a_step_read_twice_gets_a_cache_suggestion(settings):
    data = _data(settings)
    _step(data, "txn_card")["joins"].append({"input": "txn", "how": "left",
                                             "on": [{"left": "txn_signed.transaction_id", "right": "transaction_id"}]})
    spec = _spec(data)
    tips = model_steps.keep_suggestions(spec)
    assert [t["keep"] for t in tips["txn_card"]] == ["cache"]
    assert "2 later steps read this step (by_currency, merchant_totals)" in tips["txn_card"][0]["message"]
    _step(data, "txn_card")["keep"] = "cache"
    assert "txn_card" not in model_steps.keep_suggestions(_spec(data))


def test_a_join_of_three_tables_read_once_gets_a_persist_suggestion(settings):
    data = _data(settings)
    _step(data, "by_currency")["from"] = "txn_signed"  # now only merchant_totals reads txn_card
    _step(data, "txn_card")["joins"].append({"input": "txn", "how": "left",
                                             "on": [{"left": "txn_signed.transaction_id", "right": "transaction_id"}]})
    tips = model_steps.keep_suggestions(_spec(data))
    assert [t["keep"] for t in tips["txn_card"]] == ["persist"]


def test_preview_shows_keep_and_suggestions_per_step(settings):
    out = modelling.preview(settings, D, _data(settings))
    assert out["ok"], out.get("error")
    card = next(s for s in out["steps"] if s["name"] == "txn_card")
    assert card["keep"] == "none" and card["suggestions"][0]["keep"] == "cache"


# S5: Import existing job -------------------------------------------------------------------------------------

SCRIPT = '''
from pyspark.sql import SparkSession, functions as F
from pyspark import StorageLevel
spark = SparkSession.builder.getOrCreate()
txn = spark.sql("SELECT * FROM aps.onetimetransaction WHERE status <> 'X'")
txn = txn.repartition(16, "merchant_account")
txn.persist(StorageLevel.DISK_ONLY)
txn.createOrReplaceTempView("txn_clean")
pan = spark.table("aps.paninfo")
joined = spark.sql("""SELECT /*+ BROADCAST(p), SHUFFLE_HASH(t) */ t.merchant_account, t.amount, p.card_scheme
  FROM txn_clean t LEFT JOIN aps.paninfo p ON t.pan_id = p.pan_id""").cache()
joined.createOrReplaceTempView("joined")
spark.sql("CACHE TABLE totals AS SELECT merchant_account, SUM(amount) AS total FROM joined GROUP BY merchant_account")
spark.catalog.cacheTable("txn_clean")
final = spark.sql("""SELECT j.merchant_account, t.total FROM joined j
  JOIN totals t ON j.merchant_account = t.merchant_account""").coalesce(4)
final.localCheckpoint()
'''


def test_import_carries_keep_and_hints_onto_steps(settings):
    out = legacy_import.analyse(settings, D, SCRIPT)
    steps = {st["name"]: st for st in out["steps"]}
    # cacheTable on line 15 comes after persist on line 7: the last call wins
    assert steps["txn_clean"]["keep"] == "cache" and "storage" not in steps["txn_clean"]
    assert steps["txn_clean"]["hints"] == {"repartition": {"by": ["merchant_account"], "partitions": 16}}
    assert steps["joined"]["keep"] == "cache" and steps["joined"]["hints"] == {"broadcast": ["p"]}
    assert steps["totals"]["keep"] == "cache"  # CACHE TABLE ... AS SELECT
    assert steps["final"]["keep"] == "checkpoint" and steps["final"]["hints"] == {"coalesce": 4}
    assert "/*+" not in steps["joined"]["sql"]
    kinds = [(r["kind"], r["line"]) for r in out["replaced"]]
    assert ("keep", 7) in kinds and ("spark_hint", 6) in kinds and ("spark_hint", 10) in kinds
    assert any(q["kind"] == "spark_hint" and "SHUFFLE_HASH" in q["found"] for q in out["questions"])


def test_import_keeps_persist_storage_and_places_a_dataframe_broadcast(settings):
    script = '''
from pyspark import StorageLevel
from pyspark.sql.functions import broadcast
spark.sql("SELECT * FROM aps.onetimetransaction").persist(StorageLevel.MEMORY_ONLY).createOrReplaceTempView("t")
p = spark.table("aps.paninfo")
small = broadcast(p)
spark.sql("SELECT t.merchant_account, x.card_scheme FROM t JOIN aps.paninfo x ON t.pan_id = x.pan_id").createOrReplaceTempView("out")
'''
    out = legacy_import.analyse(settings, D, script)
    steps = {st["name"]: st for st in out["steps"]}
    assert steps["t"]["keep"] == "persist" and steps["t"]["storage"] == "memory"
    assert any(q["kind"] == "spark_hint" and "broadcast(p)" in q["found"] for q in out["questions"])


def test_import_names_the_kept_variable_and_asks_about_variable_counts(settings):
    script = '''
big = spark.table("aps.paninfo").cache()
n = 8
spark.sql("SELECT pan_id FROM aps.paninfo").repartition(n).createOrReplaceTempView("pans")
spark.sql("SELECT p.pan_id AS pan, p.card_scheme FROM pans p").createOrReplaceTempView("out")
'''
    out = legacy_import.analyse(settings, D, script)
    speed = [q for q in out["questions"] if q["kind"] == "speed"]
    assert any("big is kept" in q["question"] for q in speed)  # not "spark"
    assert any("from a variable" in q["question"] for q in speed)


def test_import_broadcast_needs_a_real_join_not_a_column_of_the_same_name(settings):
    script = '''
from pyspark.sql.functions import broadcast
spark.sql("SELECT pan_id FROM aps.paninfo").createOrReplaceTempView("pan")
small = broadcast(pan)
spark.sql("SELECT t.pan, t.amount FROM aps.onetimetransaction t JOIN aps.paninfo x ON t.pan_id = x.pan_id").createOrReplaceTempView("out")
'''
    out = legacy_import.analyse(settings, D, script)
    assert all("hints" not in st for st in out["steps"])
    assert any(q["kind"] == "spark_hint" and "no step joins it" in q["question"] for q in out["questions"])


def test_an_imported_model_with_keep_and_hints_compiles_to_stages(settings):
    out = legacy_import.analyse(settings, D, SCRIPT, mapping={"aps.onetimetransaction": "onetimetransaction",
                                                              "aps.paninfo": "paninfo"})
    spec = out["spec"]
    spec["key"] = ["merchant_account"]
    model = _spec(spec)
    stages = modelling.spark_compiled(settings, model)["stages"]
    assert [s["keep"] for s in stages] == ["cache", "cache", "cache", "checkpoint"]
    assert "BROADCAST(p)" in stages[1]["sql"]


# S6: PRISM's Spark engine runs the stages ------------------------------------------------------------------------

@pytest.fixture(scope="module")
def spark_ok():
    from prism.engine.spark_iceberg import spark_status

    status = spark_status()
    if not status["available"]:
        pytest.skip(f"Spark engine not available: {status['reason']}")


@pytest.mark.spark
@pytest.mark.parametrize("keep", ["cache", "persist", "checkpoint", "table"])
def test_spark_runs_the_stages_with_the_same_rows_as_one_query(spark_ok, settings, keep):
    data = _staged(_data(settings))
    _step(data, "txn_card")["keep"] = keep
    local = modelling.preview(settings, D, _data(settings))
    staged = modelling.preview(settings, D, data, engine="spark")
    assert local["ok"], local.get("error")
    assert staged["ok"], staged.get("error")
    key = lambda r: r["merchant_account"]  # noqa: E731
    assert sorted(staged["rows"], key=key) == sorted(local["rows"], key=key)
    assert staged["engine_sql"].count("-- stage ") == 3


@pytest.mark.spark
def test_spark_applies_the_broadcast_hint(spark_ok, settings):
    from prism.core.config import load_settings
    from prism.engine.spark_iceberg import get_session

    spark = get_session(load_settings())
    spark.createDataFrame([(1, "a")], ["k", "v"]).createOrReplaceTempView("big_t")
    spark.createDataFrame([(1, "x")], ["k", "w"]).createOrReplaceTempView("small_t")
    data = {"domain": D, "model": "hinted", "layer": "base", "key": ["k"],
            "inputs": [{"ref": "onetimetransaction", "alias": "big_t"}, {"ref": "paninfo", "alias": "small_t"}],
            "build": {"mode": "steps", "output": "j", "steps": [
                {"name": "j", "type": "sql", "sql": "SELECT b.k, b.v, s.w FROM big_t b LEFT JOIN small_t s ON b.k = s.k",
                 "hints": {"broadcast": ["small_t"]}}]}}
    text = modelling.with_hints(_spec(data), "WITH j AS (SELECT b.k, b.v, s.w FROM big_t AS b LEFT JOIN small_t AS s "
                                             "ON b.k = s.k) SELECT * FROM j", ["j"])
    plan = spark.sql(text)._jdf.queryExecution().optimizedPlan().toString()
    assert "strategy=broadcast" in plan


@pytest.mark.spark
def test_a_cached_stage_is_read_from_the_cache_by_later_stages(spark_ok, settings, monkeypatch):
    """Stage SQL has no WITH (Spark 4.1 fails when one query reads two DataFrame views built from WITH queries and
    one reads the other), and a cached stage is served from the cache by the stages that read it."""
    from prism.core.config import load_settings
    from prism.engine.spark_iceberg import SparkIcebergEngine

    engine = SparkIcebergEngine(load_settings())
    plans: list[str] = []
    src = engine.spark.createDataFrame([(1, "a"), (2, "b"), (2, "c")], ["k", "v"])
    frame = type(src)  # the classic DataFrame class, which defines its own toArrow
    real = frame.toArrow

    def spy(self):
        plans.append(self._jdf.queryExecution().optimizedPlan().toString())
        return real(self)

    monkeypatch.setattr(frame, "toArrow", spy)
    stages = [
        {"name": "s1", "sql": "WITH x AS (SELECT k, upper(v) AS v FROM src), x2 AS (SELECT * FROM x) SELECT * FROM x2",
         "keep": "cache", "release": []},
        {"name": "s2", "sql": "WITH y AS (SELECT k, count(*) AS n FROM s1 GROUP BY k) SELECT * FROM y",
         "keep": "cache", "release": []},
        {"name": "s3", "sql": "WITH z AS (SELECT s1.k, s1.v, s2.n FROM s1 JOIN s2 ON s1.k = s2.k) SELECT * FROM z",
         "keep": "none", "release": ["s1", "s2"]},
    ]
    for st in stages:
        st["sql"] = modelling.without_ctes(st["sql"])
    out = engine.run_stages(stages, {"src": src}, work="t")
    assert sorted(out.to_pylist(), key=lambda r: r["v"]) == [
        {"k": 1, "v": "A", "n": 1}, {"k": 2, "v": "B", "n": 2}, {"k": 2, "v": "C", "n": 2}]
    assert "InMemoryRelation" in plans[-1]
    assert not engine.spark.catalog.tableExists("s1")  # views are dropped after the run


def test_without_ctes_keeps_hints_parameters_and_aliases():
    text = ("WITH a AS (SELECT /*+ BROADCAST(p) */ x FROM t JOIN p ON t.k = p.k), "
            "b AS (SELECT * FROM a AS q WHERE x > :v) SELECT * FROM b")
    out = modelling.without_ctes(text)
    assert "WITH " not in out and "BROADCAST(p)" in out and ":v" in out
    assert ") AS q" in out and out.rstrip().endswith(") AS b")
    assert modelling.without_ctes("SELECT 1 AS x") == "SELECT 1 AS x"


def test_without_ctes_inlines_an_inner_with_first_and_keeps_its_own_names():
    out = modelling.without_ctes("WITH x AS (SELECT 1 AS a), y AS (WITH x AS (SELECT 2 AS a) SELECT * FROM x) "
                                 "SELECT * FROM x JOIN y ON x.a = y.a")
    assert "WITH " not in out
    inner = out[out.index(") AS x\nJOIN"):]
    assert "2 AS a" in inner and "1 AS a" not in inner  # y still reads its own x


def test_a_random_step_read_twice_in_one_stage_is_refused():
    with pytest.raises(modelling.ModelError, match="uses a random value and is read twice"):
        modelling.without_ctes("WITH r AS (SELECT rand() AS v FROM t) SELECT * FROM r AS a JOIN r AS b ON a.v = b.v")


def test_a_sql_step_with_its_own_with_compiles_to_a_stage_without_with(settings):
    data = _data(settings)
    _step(data, "profile")["sql"] = ("WITH txn_card AS (SELECT * FROM merchant_totals) "
                                     "SELECT t.*, CAST(:business_date AS DATE) AS etl_business_date FROM txn_card t")
    stages = modelling.spark_compiled(settings, _spec(data))["stages"]
    assert all("WITH " not in s["sql"] for s in stages)


def test_keep_storage_and_hints_survive_save_and_reload(settings):  # specs-from-the-ui: the form's fields round-trip
    data = _staged(_data(settings))
    modelling.save_model(settings, D, data)
    spec, _ = modelling.load_model(settings, D, MODEL)
    steps = {st.name: st for st in spec.build.steps}
    assert steps["txn_card"].keep == "cache" and steps["txn_card"].hints.broadcast == ["pan"]
    assert steps["txn_card"].hints.repartition.by == ["merchant_account"]
    assert steps["by_currency"].keep == "persist" and steps["by_currency"].storage == "disk"
    assert steps["profile"].hints.coalesce == 1
    assert steps["latest_txn"].keep == "none" and steps["latest_txn"].hints is None
