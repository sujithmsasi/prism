"""The job config of a live mart (D213): what LUMEN needs to run it in AWS, with and without rows that wait in staging."""

from __future__ import annotations

import json

import duckdb
import pytest
import sqlglot
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, domain_publish, job_bundle, job_start, live_job, live_model, modelling, standard_columns, waiting
from prism.core.domain_publish import PublishError
from tests.test_day_check import sample  # noqa: F401 (a fixture)
from tests.test_day_check_job import ask
from tests.test_day_check_models import DAY, D, load_inputs, small
from tests.test_domain_publish import REPO, FakeGitHub, _run_checks, _write_repo, link, repo_of
from tests.test_live_mart import MASTER, VALUES, live, publish
from tests.test_live_staging import CDC, COLUMNS, Feed, mart
from tests.test_run_groups import _new_version, _published_group
from tests.test_spark_engine import spark_ok  # noqa: F401 (a fixture)

NEW = {**REPO, "lumen_version": "0.13.0"}


@pytest.fixture
def feed(settings, tmp_path):
    link(settings, REPO)
    return Feed(settings, tmp_path)


@pytest.fixture
def fake(monkeypatch):
    from prism.core import domain_repos

    gh = FakeGitHub()
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    return gh


def bundle(settings, name):
    return domain_publish._model_bundle(settings, D, name)[2]


def job(settings, name) -> dict:
    return bundle(settings, name).job


def held(settings, name) -> list[str]:
    spec, repo, found, _ = domain_publish._model_bundle(settings, D, name)
    return domain_publish._model_held(settings, spec, found, repo)


def object_bundle(settings, name=CDC, **kw):
    return job_bundle.render(settings, catalog.load_object(settings, D, name), repo_of(settings), **kw)


# Without waiting rows: a normal model job -------------------------------------------------------------------------

def test_a_live_mart_is_a_normal_job_over_the_datalake(settings, sample):  # noqa: F811
    """A17: only objects as inputs, the SQL inside the digest, and nothing new for LUMEN to run."""
    link(settings, REPO)
    load_inputs(settings)
    publish(settings, live_model.make(settings, D, MASTER, values=VALUES)["spec"])
    out = job(settings, "merchant_activity_live")
    assert {i["kind"] for i in out["inputs"]} == {"object"} and {i["read"] for i in out["inputs"]} == {"current"}
    assert all(i["table"].startswith("datalake.") for i in out["inputs"])
    compiled = out["compiled"]
    assert {i["alias"] for i in compiled["inputs"]} == {i["alias"] for i in out["inputs"]}
    assert all(i["alias"] in compiled["sql"] for i in out["inputs"])
    assert "live" not in compiled and live_job.CAPABILITY not in out["requires"]
    assert compiled["digest"] == job_bundle.compiled_digest(compiled)
    assert held(settings, "merchant_activity_live") == []


def test_the_sql_gives_the_rows_of_the_run_in_prism(settings, sample):  # noqa: F811
    link(settings, REPO)
    load_inputs(settings)
    publish(settings, live())
    out = job(settings, "merchant_activity_live")
    tables, con = {}, duckdb.connect()
    with catalog.engine_session(settings, "local") as engine:
        for i in out["inputs"]:
            tables[i["alias"]] = modelling._object_rows(con, catalog.load_table_spec(settings, D, i["ref"]), engine.load_arrow(
                "datalake", i["table"].split(".")[1]), "current", settings)[0]
    filters = {i["alias"]: i["filter"] for i in out["compiled"]["inputs"] if i["filter"]}
    for alias, data in tables.items():
        con.register(f"all_{alias}", data)
        con.execute(f"CREATE TEMP VIEW {alias} AS SELECT * FROM all_{alias}" + (
            f" WHERE {sqlglot.transpile(filters[alias], read='spark', write='duckdb')[0]}" if alias in filters else ""))
    text = out["compiled"]["sql"]
    for place in sorted(out["compiled"]["sql_params"], key=lambda p: -p["start"]):
        text = f"{text[:place['start']]}DATE '{DAY}'{text[place['end']:]}"
    found = con.execute(sqlglot.transpile(text, read="spark", write="duckdb")[0]).to_arrow_table().to_pylist()
    shown = modelling.preview(settings, D, live(), limit=10_000)["rows"]
    columns = ("merchant_account", *VALUES)
    want, got = (sorted(tuple(str(r[c]) for c in columns) for r in data) for data in (shown, found))
    assert got and got == want


def test_the_job_checks_that_no_model_behind_it_repeats_a_key(feed):
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20))
    publish(feed.settings, small("by_status", "SELECT p.transit_status, p.amount FROM p", ("transit_status",), layer="master",
                                 inputs=[{"ref": CDC, "alias": "p"}], load={"pattern": "merge"}))
    publish(feed.settings, live_model.make(feed.settings, D, "by_status", values=["amount"])["spec"])
    out = job(feed.settings, "by_status_live")
    test, = out["compiled"]["key_tests"]
    assert test["model"] == "by_status"
    with catalog.engine_session(feed.settings, "local") as engine:
        rows = engine.load_arrow("datalake", feed.spec.table_name)
    assert ask(test["sql"], **{out["inputs"][0]["alias"]: rows}) == [{"n": 1}]


def test_the_notes_say_what_lumen_must_know(settings, sample):  # noqa: F811
    link(settings, REPO)
    publish(settings, live(load={"run_after_load": True}))
    said = bundle(settings, "merchant_activity_live").warnings
    assert any("`read: live` and `run_after_load`" in w and "refuse the spec" in w for w in said)
    assert any("after a load" in w and "scheduler" in w for w in said)
    publish(settings, live())
    said = bundle(settings, "merchant_activity_live").warnings
    assert any("`read: live`" in w for w in said) and not any("run_after_load" in w for w in said)
    assert not any("live" in w for w in bundle(settings, MASTER).warnings)


def test_the_end_of_day_check_names_the_saved_table(settings, sample):  # noqa: F811
    """The job reads the objects, so the check needs to know which table stands behind the name in its lines."""
    link(settings, REPO)
    where = "transactions > 0 AND etl_business_date = :business_date"
    publish(settings, live_model.make(settings, D, MASTER, values=VALUES, where=where)["spec"])
    block = job(settings, "merchant_activity_live")["day_check"]
    only, = block["inputs"]
    assert (only["alias"], only["table"]) == ("m", f"master.{MASTER}")
    assert "transactions > 0" in only["filter"] and [p["name"] for p in only["filter_params"]] == ["business_date"]
    assert block["params"] == {"business_date": "date"} and block["digest"] == job_bundle.compiled_digest(block)
    line = {"name": "n", "input": "m", "input_value": "COUNT(*)", "table_value": "COUNT(*)"}
    publish(settings, {**small("plain", "SELECT m.merchant_account, m.transactions FROM m", ("merchant_account",), layer="mart",
                               inputs=[{"ref": MASTER, "alias": "m", "kind": "model"}]),
                       "day_check": {"lines": [line]}})
    assert "inputs" not in job(settings, "plain")["day_check"]


def test_the_preview_lets_it_through(settings, sample, fake):  # noqa: F811
    link(settings, REPO)
    publish(settings, live(load={"run_after_load": True}))
    found = domain_publish.model_preview(settings, D, "merchant_activity_live")
    assert found["publishable"] and {i["kind"] for i in found["inputs"]} == {"object"}
    assert not any("Not published to this repository yet: " + MASTER in w for w in found["warnings"])


# With waiting rows ----------------------------------------------------------------------------------------------------

def test_waiting_rows_are_in_the_job_only_when_an_object_can_have_them(feed):
    """A17: the datalake step of an object has its own clock, so its rows wait in staging in between."""
    publish(feed.settings, mart())
    out = job(feed.settings, "transit_live")
    assert "live" not in out["compiled"] and held(feed.settings, "transit_live") == []

    job_start.save(feed.settings, D, CDC, {"datalake_every": 30})
    out = job(feed.settings, "transit_live")
    assert [i["read"] for i in out["inputs"]] == ["live"] and live_job.CAPABILITY in out["requires"]
    one, = out["compiled"]["live"]
    table = feed.spec.table_name
    assert (one["alias"], one["datalake"], one["staging"]) == ("m", f"datalake.{table}", f"staging.{table}")
    assert one["sequence_column"] == feed.spec.source.sequence_column
    assert out["compiled"]["digest"] == job_bundle.compiled_digest(out["compiled"])
    why, = held(feed.settings, "transit_live")
    assert CDC in why and "0.13.0" in why and "0.3.1" in why


def test_a_release_that_names_it_can_run_the_mart(feed, fake):
    publish(feed.settings, mart())
    job_start.save(feed.settings, D, CDC, {"datalake_every": 30})
    assert "0.13.0" in domain_publish.model_preview(feed.settings, D, "transit_live")["refusal"]
    link(feed.settings, NEW)
    found = domain_publish.model_preview(feed.settings, D, "transit_live")
    assert held(feed.settings, "transit_live") == [] and found["refusal"] is None
    assert not any("`read: live`" in w for w in found["warnings"])
    link(feed.settings, REPO)
    (feed.settings.root / "config.yaml").write_text(yaml.safe_dump({"runtime": {"live_since": "0.3.0"}}))
    assert held(feed.settings, "transit_live") == []


def run_live_sql(settings, spec, one, engine) -> list[dict]:
    """The block as LUMEN runs it: both views have every column that it names, blank where the table does not have it."""
    lake, rows, blanks = waiting.read(settings, engine, spec)

    def view(name, columns, have):
        have = {f.lower() for f in have}
        return f"SELECT {', '.join(c if c in have else f'NULL AS {c}' for c in columns)} FROM {name}"

    con = duckdb.connect()
    con.register("all_lake", lake), con.register("all_waiting", rows)
    con.execute(f"CREATE TEMP VIEW __lake AS {view('all_lake', one['datalake_columns'], lake.column_names)}")
    con.execute(f"CREATE TEMP VIEW __waiting AS {view('all_waiting', one['waiting_columns'], rows.column_names)}")
    out = []
    for text in ([] if blanks else [one["sql"]]) + [one["sql_without_flags"]]:
        out.append(con.execute(sqlglot.transpile(text, read="spark", write="duckdb")[0]).to_arrow_table().to_pylist())
    assert all(sorted(map(str, o)) == sorted(map(str, out[0])) for o in out)
    return out[0]


@pytest.mark.parametrize("over", [{}, {"history": "append"}])
def test_the_live_sql_gives_the_rows_that_prism_reads(feed, over):
    feed.spec = feed.spec.model_copy(update={"datalake": feed.spec.datalake.model_copy(update=over)})
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20), ("I", 4, "initiated", 40))
    feed.load(("U", 1, "settled", 11), ("D", 2, "initiated", 20), ("I", 3, "initiated", 30), to="staging")
    feed.load(("U", 3, "settled", 33), to="staging")
    one = live_job.input_block(feed.settings, "m", feed.spec)
    with catalog.engine_session(feed.settings, "local") as engine:
        found = run_live_sql(feed.settings, feed.spec, one, engine)
        lake, rows, _ = waiting.read(feed.settings, engine, feed.spec)
        con = duckdb.connect()
        con.register("__lake", lake), con.register("__waiting", rows)
        text = waiting.current_rows_sql(feed.settings, feed.spec, lake.column_names, rows.column_names)
        shown = con.sql(text).to_arrow_table().to_pylist()

    def values(data):
        return sorted(tuple(str(r[c]) for c in (*COLUMNS, feed.settings.col("batch_id"))) for r in data)

    assert values(found) == values(shown)
    if not over:
        assert [v[:3] for v in values(found)] == [("1", "settled", "11.00"), ("3", "settled", "33.00"),
                                                  ("4", "initiated", "40.00")]


def test_every_column_of_the_views_has_its_type(feed):
    one = live_job.input_block(feed.settings, "m", feed.spec)
    assert one["datalake_columns"]["amount"] == feed.spec.column("amount").type
    assert one["waiting_columns"][waiting.BATCH_NO] == "bigint" and one["waiting_columns"]["key_hash"] == "string"
    names = {standard_columns.name(feed.settings, c) for c in standard_columns.COLUMNS if c.group == "history"}
    assert names <= set(one["datalake_columns"]) and not names & set(one["waiting_columns"])
    assert not any(c.staging_only and c.name in one["datalake_columns"] for c in feed.spec.columns)


def test_the_live_sql_runs_on_spark(settings, tmp_path, spark_ok):  # noqa: F811
    feed = Feed(settings, tmp_path, "spark")
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20))
    feed.load(("U", 1, "settled", 11), ("D", 2, "initiated", 20), ("I", 3, "initiated", 30), to="staging")
    one = live_job.input_block(settings, "m", feed.spec)
    with catalog.engine_session(settings, "spark") as engine:
        lake, rows, _ = waiting.read(settings, engine, feed.spec)
        for text in (one["sql"], one["sql_without_flags"]):
            got = engine.frame_of(text, {"__lake": lake, "__waiting": rows}).collect()
            assert sorted(tuple(str(r[c]) for c in COLUMNS) for r in got) == [("1", "settled", "11.00"),
                                                                              ("3", "initiated", "30.00")]


# The clock of the datalake step ---------------------------------------------------------------------------------------

def test_the_datalake_step_can_have_its_own_clock(settings):
    link(settings, NEW)
    before = object_bundle(settings)
    assert "every_minutes" not in json.dumps(before.job) and not before.blocked
    done = job_start.save(settings, D, CDC, {"datalake_every": 30})
    assert done["datalake_every"] == 30 and done["start"] == "orchestrator"
    after = object_bundle(settings)
    assert after.job["split"]["datalake"]["every_minutes"] == 30 and after.publishable
    assert {k: v for k, v in after.job["split"]["datalake"].items() if k != "every_minutes"} == before.job["split"]["datalake"]
    job_start.set_mode(settings, D, CDC, "file_arrival")
    assert job_start.describe(settings, D, CDC)["datalake_every"] == 30
    done = job_start.save(settings, D, CDC, {"datalake_every": None})
    assert done["datalake_every"] is None and done["start"] == "file_arrival"


def test_an_object_with_its_own_clock_waits_for_the_release(settings):
    link(settings, REPO)
    job_start.save(settings, D, CDC, {"datalake_every": 30})
    found = object_bundle(settings)
    assert found.blocked and any("0.13.0" in w and "30 minutes" in w for w in found.warnings)
    on_glue = object_bundle(settings, adapter="glue_spark")  # it loads both steps in one run
    assert not on_glue.blocked and "split" not in on_glue.job


@pytest.mark.parametrize("minutes", [0, 4, 1441, "30", True, 7.5])
def test_a_wrong_clock_is_refused(settings, minutes):
    with pytest.raises(job_start.StartError, match="5 to 1440"):
        job_start.save(settings, D, CDC, {"datalake_every": minutes})


def test_only_rows_that_can_wait_get_a_clock(settings):
    with pytest.raises(job_start.StartError, match="files"):
        job_start.save(settings, D, "paninfo", {"datalake_every": 30})
    full = "eft_return"
    about = job_start.describe(settings, D, full)
    assert "full copy" in about["datalake_waits"]
    with pytest.raises(job_start.StartError, match="full copy"):
        job_start.save(settings, D, full, {"datalake_every": 30})


def test_the_page_names_the_live_marts_to_publish_again(feed):
    publish(feed.settings, mart())
    assert job_start.describe(feed.settings, D, CDC)["live_marts"] == ["transit_live"]
    assert job_start.describe(feed.settings, D, "adyen_settlement_detail")["live_marts"] == []


def test_the_clock_through_the_api(settings):
    client = TestClient(create_app(settings))
    url = f"/api/objects/{D}/{CDC}/job-start"
    assert client.get(url).json()["datalake_every"] is None
    assert client.put(url, json={"datalake_every": 60}).json()["datalake_every"] == 60
    assert client.put(url, json={"start": "file_arrival"}).json()["datalake_every"] == 60
    out = client.put(url, json={"start": "orchestrator", "datalake_every": None}).json()
    assert (out["start"], out["datalake_every"]) == ("orchestrator", None)
    assert client.put(url, json={"datalake_every": 2}).status_code == 400


def test_the_pull_request_checks_the_live_sql(feed, tmp_path):
    publish(feed.settings, mart())
    job_start.save(feed.settings, D, CDC, {"datalake_every": 30})
    found = bundle(feed.settings, "transit_live")
    root = tmp_path / "repo"
    _write_repo(found, root)
    assert _run_checks(root, tmp_path)[1]["compiled_sql"]["check"]["state"] == "passed"
    path = root / next(f.path for f in found.files if f.kind == "model_job")
    changed = json.loads(path.read_text())
    changed["compiled"]["live"][0]["sql"] += " LIMIT 1"
    path.write_text(json.dumps(changed, indent=2) + "\n")
    assert _run_checks(root, tmp_path)[1]["compiled_sql"]["check"]["state"] == "failed"


# What must not leave PRISM, and what the person is told ------------------------------------------------------------

def by_status(settings, sql="SELECT p.transit_status, SUM(p.amount) AS amount FROM p GROUP BY 1", **over) -> dict:
    return small("by_status", sql, ("transit_status",), layer="master", inputs=[{"ref": CDC, "alias": "p"}], **over)


def test_a_mart_that_follows_a_draft_is_not_published(feed):
    """PRISM can read a model that was never published from its draft. A pull request cannot have such SQL."""
    modelling.save_model(feed.settings, D, by_status(feed.settings))
    publish(feed.settings, small("closed", "SELECT s.transit_status, s.amount FROM s", ("transit_status",), layer="master",
                                 inputs=[{"ref": "by_status", "alias": "s", "kind": "model"}]))
    publish(feed.settings, live("closed_live", "SELECT m.transit_status, m.amount FROM m", "closed", key=("transit_status",)))
    with pytest.raises(PublishError, match="by_status has no published version"):
        bundle(feed.settings, "closed_live")
    modelling.publish_model(feed.settings, D, "by_status")
    assert bundle(feed.settings, "closed_live").job["inputs"][0]["ref"] == CDC


def test_a_run_group_does_not_take_an_object_past_its_release(settings, fake):
    link(settings, REPO)
    domain_publish.open_pull_request(settings, D, CDC)
    fake.merge(1)
    job_start.save(settings, D, CDC, {"datalake_every": 30})
    _new_version(settings, CDC)
    assert not domain_publish.preview(settings, D, CDC)["publishable"]
    _published_group(settings, members=("paninfo", CDC))
    found = domain_publish.group_preview(settings, D, "daily_small")
    assert not found["publishable"] and any(CDC in w and "0.13.0" in w for w in found["warnings"])
    with pytest.raises(PublishError, match="0.13.0"):
        domain_publish.open_group_pull_request(settings, D, "daily_small")


def test_a_clock_on_an_engine_without_a_datalake_step_is_named(settings):
    link(settings, REPO)
    job_start.save(settings, D, CDC, {"datalake_every": 30})
    assert any("one run" in w and "Right after staging" in w for w in object_bundle(settings, adapter="glue_spark").warnings)
    job_start.save(settings, D, CDC, {"datalake_every": None})
    assert not any("one run" in w for w in object_bundle(settings, adapter="glue_spark").warnings)


def test_the_preview_of_a_followed_model_names_its_live_marts(feed, fake):
    publish(feed.settings, by_status(feed.settings))
    said = domain_publish.model_preview(feed.settings, D, "by_status")["warnings"]
    assert not any("live mart" in w for w in said)
    publish(feed.settings, live_model.make(feed.settings, D, "by_status", values=["amount"])["spec"])
    said = domain_publish.model_preview(feed.settings, D, "by_status")["warnings"]
    assert any("by_status_live" in w and "again" in w for w in said)


def test_a_model_that_cannot_be_read_does_not_stop_the_page(feed):
    publish(feed.settings, mart())
    path, = (feed.settings.warehouse / "_prism" / "models" / D / "transit_live").glob("published.yaml")
    path.write_text(path.read_text().replace("read: live", "read: lively"))
    assert job_start.describe(feed.settings, D, CDC)["live_marts"] == []
