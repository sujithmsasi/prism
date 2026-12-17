"""The model samples run on Spark from their files alone, the way LUMEN's tests run them (D157).

A reference for LUMEN's harness: read job.json, make each input from its rows and column types, apply the input
filters, write parameter values into the marked places, run the stages, and compare the last stage's rows with
expected/output.jsonl. Needs PySpark, Java 17+ and the Iceberg Spark runtime; skipped otherwise.
"""

from __future__ import annotations

import json

import pytest

import prism_contracts
from prism.core import catalog, model_steps
from prism_contracts import compare

pytestmark = pytest.mark.spark


@pytest.fixture(scope="module")
def spark_ok():
    from prism.engine.spark_iceberg import spark_status

    status = spark_status()
    if not status["available"]:
        pytest.skip(f"Spark engine not available: {status['reason']}")
    return True


def _frame(spark, folder, item):
    """An input as a DataFrame: the sample rows as text, then cast to the declared Spark types."""
    rows = compare.read_jsonl(folder / item["rows"])
    names = [c["name"] for c in item["columns"]]
    text = [tuple(None if r.get(n) is None else str(r[n]).lower() if isinstance(r[n], bool) else str(r[n])
                  for n in names) for r in rows]
    raw = spark.createDataFrame(text, ", ".join(f"`{n}` string" for n in names))
    return raw.selectExpr(*[f"CAST(`{c['name']}` AS {c['type']}) AS `{c['name']}`" for c in item["columns"]])


@pytest.mark.parametrize("name", ["model_mapping", "model_steps_stages"])
def test_model_sample_runs_on_spark_from_its_files(spark_ok, settings, name):
    folder = prism_contracts.fixture_dir(name)
    case = next(c for c in prism_contracts.cases() if c["name"] == name)
    step = case["steps"][0]
    job = json.loads((folder / step["job"]).read_text(encoding="utf-8"))
    compiled = job["compiled"]
    assert compiled["digest"] == compare_digest(compiled)
    params = _values(job, step["params"])
    types = compiled["params"]
    with catalog.engine_session(settings, "spark") as engine:
        views = {}
        filters = {i["alias"]: i for i in compiled["inputs"]}
        for item in step["inputs"]:
            df = _frame(engine.spark, folder, item)
            flt = filters.get(item["alias"], {})
            if flt.get("filter"):
                df = df.where(model_steps.bind_spark(flt["filter"], flt["filter_params"], params, types))
            views[item["alias"]] = df
        stages = [{**s, "sql": model_steps.bind_spark(s["sql"], s["sql_params"], params, types)}
                  for s in compiled["stages"]]
        rows = engine.run_stages(stages, views, work=f"contract_{name}").to_pylist()
    expect = step["expect"]
    wanted = compare.read_jsonl(folder / expect["rows"])
    found = compare.differences(rows, wanted, columns=expect["columns"], sort_by=expect["sort_by"],
                                unordered_lists=expect["unordered_lists"])
    assert not found, "\n".join(found)


def _values(job, given):
    """Parameter values from the job config alone: built-ins (business_date, run_id, is_month_end), then each
    declared parameter's default, then the values the step gives (LUMEN takes those from --param_<name>)."""
    from datetime import date, timedelta

    day = date.fromisoformat(given["business_date"])
    values = {"business_date": day, "run_id": "contract", "is_month_end": (day + timedelta(days=1)).month != day.month}
    values.update({p["name"]: p.get("default") for p in job["params"]})
    values.update({k: v for k, v in given.items() if k != "business_date"})
    return values


def compare_digest(block):
    from prism.core.job_bundle import compiled_digest

    return compiled_digest(block)
