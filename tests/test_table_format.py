"""Iceberg table format 3 for one object or one model (D198). A table never goes back from 3 to 2."""

from __future__ import annotations

import shutil
from dataclasses import replace

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from data.synthetic.generate import write_fixtures
from prism.api.app import create_app
from prism.core import catalog, domain_publish, job_bundle, modelling, query, run_log, spec_io, table_format
from prism.core.spec import ObjectSpec
from test_domain_publish import REPO, link, repo_of
from test_run_groups import _published_group
from test_model_publish import _bundle, fake  # noqa: F401 - a fixture
from tests.conftest import REPO as REPO_DIR, payment_term_spec
from tests.test_rebuild_changed import BASE, MASTER, TXN, chain, make  # noqa: F401 - a fixture
from tests.test_spark_engine import _assert_same, _changed_copy, _run_both, spark_ok  # noqa: F401 - a fixture

D = "finance_accounting"
MERGE = {"pattern": "merge", "table_format": 3}
ACTIVITY = "merchant_activity"
SPLIT = job_bundle.SPLIT_ADAPTER


def in_format_3(settings, name: str) -> ObjectSpec:
    data = catalog.load_object(settings, D, name).model_dump(mode="json")
    data["datalake"]["table_format"] = 3
    return ObjectSpec.model_validate(data)


def publish(settings, model: str, **change) -> None:
    data = modelling.load_model(settings, D, model)[0].model_dump(mode="json", by_alias=True, exclude_none=True)
    modelling.save_model(settings, D, {**data, **change})
    modelling.publish_model(settings, D, model)


def _publish_object(settings, name: str, **datalake) -> None:
    draft = catalog.start_draft(settings, D, name)
    spec = catalog.load_object(settings, D, name).model_dump(mode="json")
    spec["datalake"].update(datalake)
    catalog.save_draft(settings, draft["id"], spec)
    catalog.approve_draft(settings, draft["id"], confirm_breaking=True)
    catalog.publish_draft(settings, draft["id"])


def choose(w, model: str, wanted: int, **load) -> None:
    """Set the format of a model of the rebuild tests; its twin stays in format 2."""
    data = modelling.load_model(w.settings, D, model)[0].model_dump(mode="json", exclude_none=True)
    w.put({**data, "load": {**data["load"], "table_format": wanted, **load}})


def lines(log_id: str) -> list[str]:
    return [x["text"] for x in run_log.live(log_id)["lines"]]


# The specs (A1, A10) ----------------------------------------------------------------------------------------------

def test_a_spec_without_the_setting_stays_as_it_was(settings):
    for spec in catalog.live_specs(settings, D):
        text = spec_io.dump_object_spec(spec)
        assert "table_format" not in text and spec_io.parse_object_spec(text) == spec
    for name in modelling.model_names(settings, D):
        assert "table_format" not in modelling.dump_model(modelling.load_model(settings, D, name)[0])


def test_the_setting_is_written_and_read_again(settings):
    text = spec_io.dump_object_spec(in_format_3(settings, "paninfo"))
    assert yaml.safe_load(text)["datalake"]["table_format"] == 3
    assert spec_io.parse_object_spec(text).datalake.table_format == 3
    publish(settings, BASE, load=MERGE)
    spec = modelling.load_model(settings, D, BASE)[0]
    assert spec.load.table_format == 3 and yaml.safe_load(modelling.dump_model(spec))["load"]["table_format"] == 3


def test_format_3_needs_a_load_that_merges(settings):
    with pytest.raises(ValidationError, match="only gets new rows"):
        payment_term_spec(datalake={"history": "append", "table_format": 3})
    for pattern in ("append", "full"):
        with pytest.raises((modelling.ModelError, ValidationError), match=f"This one is {pattern}, so keep format 2"):
            publish(settings, BASE, load={**MERGE, "pattern": pattern})


def test_the_approver_sees_that_the_change_cannot_be_undone(settings):
    old, new = catalog.load_object(settings, D, "paninfo"), in_format_3(settings, "paninfo")
    change = catalog.classify_change(old, new)
    assert change["kind"] == "breaking" and "cannot go back" in change["breaking"][0]
    assert catalog.classify_change(new, old)["kind"] == "compatible"


# The engines (A3 to A8) -------------------------------------------------------------------------------------------

@pytest.mark.spark
def test_a_model_table_moves_to_format_3_and_never_back(make, spark_ok):  # noqa: F811
    w = make("spark")
    w.load()
    w.save()
    w.both()
    assert table_format.about(w.settings, D, "model", BASE)["now"] == 2
    choose(w, BASE, 3)
    w.set(TXN, 0, status="held")
    w.load(TXN)
    built = w.both(log_id="up")
    assert built["mode"] == "changed" and built["rows"] == 1  # the check and the place in the changes still hold
    assert any("is now in Iceberg format 3" in x for x in lines("up"))
    assert table_format.about(w.settings, D, "model", BASE)["tables"] == {f"base.{BASE}": 3}
    w.set(TXN, 1, status="held")
    w.load(TXN)
    w.both()  # a merge on the format 3 table
    n = query.run_query(w.settings, D, f"SELECT count(*) AS n FROM base.{BASE}", engine="spark")["rows"]
    assert n == query.run_query(w.settings, D, f"SELECT count(*) AS n FROM base.{BASE}_twin", engine="spark")["rows"]

    choose(w, BASE, 2)
    w.set(TXN, 2, status="held")
    w.load(TXN)
    w.both(all_rows=True, log_id="down")
    assert sum("stays in Iceberg format 3" in x for x in lines("down")) == 1
    data = modelling.load_model(w.settings, D, BASE)[0].model_dump(mode="json", exclude_none=True)
    data["build"]["sql"] = data["build"]["sql"].replace("txn.status,", "txn.status, txn.pan_id AS card,")
    w.put({**data, "columns": []})
    w.run()  # other columns: the whole table is written again
    data["load"] = None
    w.put({**data, "columns": [], "inputs": [{k: v for k, v in i.items() if k != "touches"} for i in data["inputs"]]})
    w.run()  # no load block any more: all rows, from Python
    assert table_format.about(w.settings, D, "model", BASE)["now"] == 3


@pytest.mark.spark
def test_a_new_table_is_made_in_format_3_and_its_change_list_in_2(make, spark_ok):  # noqa: F811
    w = make("spark")
    w.load()
    chain(w)
    choose(w, BASE, 3)
    choose(w, MASTER, 3)
    w.both(BASE)
    w.both(MASTER)
    from prism.engine.spark_iceberg import static_table

    assert static_table(w.settings, "base", BASE).format_version == 3
    assert static_table(w.settings, "base", f"{BASE}_changes").format_version == 2
    for n in range(2):  # the base changes twice, then the master reads both saves
        w.set(TXN, n, status=f"held {n}", amount=100 + n)
        w.load(TXN)
        w.both(BASE)
    assert w.both(MASTER)["mode"] == "changed"


@pytest.mark.spark
def test_a_datalake_in_format_3_keeps_the_same_history(spark_ok, settings, spec, tmp_path):  # noqa: F811
    fx = write_fixtures(tmp_path / "fx")
    files = [fx["clean"]]
    for n in range(2):
        files.append(_changed_copy(files[-1], tmp_path / "fx" / f"settlement_detail_report_batch_101_v{n + 2}.csv", n,
                                   "Merchant Reference", f"changed-{n}"))
    three = spec.model_copy(update={"datalake": spec.datalake.model_copy(update={"table_format": 3})})
    both = _run_both(settings, three, files)
    _assert_same(three, both)
    engine = both["spark"][0]
    made = {layer: engine._iceberg_table(engine.ident(three, layer)).operations().current().formatVersion()
            for layer in ("staging", "datalake", "base")}
    assert made == {"staging": 2, "datalake": 3, "base": 3}


def test_the_local_engine_says_that_it_writes_format_2(settings):
    publish(settings, BASE, load=MERGE)
    out = modelling.run_model(settings, D, BASE, log_id="here")
    assert out["status"] == "passed", out["message"]
    assert sum("the local engine cannot write format 3" in x for x in lines("here")) == 1
    (run,) = catalog.run_object(settings, in_format_3(settings, "adyen_settlement_detail"), sample="clean", log_id="lake")
    assert run["status"] == "succeeded", run["message"]
    assert sum("datalake.fin_adyen_settlement_detail is written in Iceberg format 2" in x for x in lines("lake")) == 1


# Publish (A9) -----------------------------------------------------------------------------------------------------

def test_a_model_in_format_3_waits_for_the_lumen_release_that_writes_it(settings, fake):  # noqa: F811
    link(settings, {**REPO, "lumen_version": "0.10.0"})
    publish(settings, BASE, load=MERGE)
    said = "LUMEN can write it from release 0.11.0, and this job uses 0.10.0"
    preview = domain_publish.model_preview(settings, D, BASE)
    assert not preview["publishable"] and said in preview["warnings"][0]
    (settings.root / "config.yaml").write_text("runtime:\n  table_format_since: 0.10.0\n")
    assert domain_publish.model_preview(settings, D, BASE)["publishable"]
    bundle = _bundle(settings, BASE)
    assert "table_format:3" in bundle.job["requires"] and bundle.job["load"]["table_format"] == 3
    body = domain_publish.model_pr_body(bundle, repo_of(settings), [], "someone", None)
    assert "**Iceberg table format 3**: `card_transaction`" in body and "cannot go back" in body


def test_an_object_in_format_3_waits_too_and_never_loads_on_a_lambda(settings):
    link(settings, {**REPO, "lumen_version": "0.10.0"})
    spec = in_format_3(settings, "adyen_settlement_detail")
    old = job_bundle.render(settings, spec, repo_of(settings))
    assert not old.publishable and "from release 0.11.0" in old.refusal
    link(settings, {**REPO, "lumen_version": "0.11.0"})
    on_lambda = job_bundle.render(settings, spec, repo_of(settings), adapter="lambda_pyiceberg")
    assert not on_lambda.publishable and "can write only format 2" in on_lambda.refusal
    link(settings, {**REPO, "lumen_version": "0.11.0", "glue_version": "5.0"})
    old_glue = job_bundle.render(settings, spec, repo_of(settings))
    assert not old_glue.publishable and "from version 5.1, and this link runs Glue 5.0" in old_glue.refusal
    link(settings, {**REPO, "lumen_version": "0.11.0"})
    bundle = job_bundle.render(settings, spec, repo_of(settings))
    assert bundle.publishable
    assert "`adyen_settlement_detail`. The next run moves" in domain_publish.pr_body(
        bundle, repo_of(settings), [], "someone", None, None)
    split = job_bundle.render(settings, in_format_3(settings, "payment_in_transit"), repo_of(settings))
    assert split.adapter == SPLIT and split.publishable
    assert set(split.job["split"]["datalake"]["on_lambda_when"].values()) == {0}
    body = domain_publish.pr_body(split, repo_of(settings), [], "someone", None, None)
    assert "always runs in Glue, because a Lambda cannot write Iceberg format 3" in body and "0 MB" not in body


def athena_step(settings, step: int = 0) -> str:
    """The seeded model with steps, one of them in Athena. Returns the object that this step reads."""
    data = modelling.load_model(settings, D, ACTIVITY)[0].model_dump(mode="json", by_alias=True, exclude_none=True)
    data["build"]["steps"][step]["compute"] = "athena"
    publish(settings, ACTIVITY, build=data["build"])
    ((_, name),) = table_format.athena_reads(modelling.load_model(settings, D, ACTIVITY)[0])
    return name


def test_an_athena_step_cannot_read_a_table_in_format_3(settings, fake, tmp_path):  # noqa: F811
    name = athena_step(settings)
    link(settings, {**REPO, "lumen_version": "0.11.0"})
    bundle = job_bundle.render(settings, in_format_3(settings, name), repo_of(settings))
    assert not bundle.publishable and f"an Athena step reads it in {ACTIVITY}" in bundle.refusal
    assert domain_publish.model_preview(settings, D, ACTIVITY)["publishable"]
    settings = replace(settings, specs=shutil.copytree(REPO_DIR / "specs", tmp_path / "specs"))
    path = next(settings.specs.rglob(f"{name}.yaml"))
    path.write_text(spec_io.dump_object_spec(in_format_3(settings, name)), encoding="utf-8")
    preview = domain_publish.model_preview(settings, D, ACTIVITY)
    assert not preview["publishable"] and f"{name} asks for Iceberg table format 3" in preview["warnings"][0]


def test_an_athena_step_written_in_sql_counts_too(settings):
    data = modelling.load_model(settings, D, ACTIVITY)[0].model_dump(mode="json", by_alias=True, exclude_none=True)
    first = data["build"]["steps"][0]
    data["build"]["steps"][0] = {"name": first["name"], "type": "sql", "compute": "athena", "sql": f"SELECT * FROM {first['from']}"}
    publish(settings, ACTIVITY, build=data["build"])
    ((_, name),) = table_format.athena_reads(modelling.load_model(settings, D, ACTIVITY)[0])
    link(settings, {**REPO, "lumen_version": "0.11.0"})
    assert not job_bundle.render(settings, in_format_3(settings, name), repo_of(settings)).publishable


def test_a_run_group_does_not_bring_format_3_to_a_job_on_lambda(settings, fake):  # noqa: F811
    """The group writes the member's new spec, so the member's own job in the repository must be able to run it."""
    name = "adyen_settlement_detail"
    link(settings, {**REPO, "lumen_version": "0.11.0"})
    domain_publish.open_pull_request(settings, D, name, adapter="lambda_pyiceberg")
    fake.merge(1)
    _publish_object(settings, name, table_format=3)
    _published_group(settings)
    link(settings, {**REPO, "lumen_version": "0.11.0"})
    preview = domain_publish.group_preview(settings, D, "daily_small")
    assert not preview["publishable"] and "can write only format 2" in preview["refusal"]


def test_a_table_that_had_format_3_is_never_written_on_a_lambda_again(settings):
    link(settings, {**REPO, "lumen_version": "0.11.0"})
    name = "payment_in_transit"
    _publish_object(settings, name, table_format=3)
    _publish_object(settings, name, table_format=2)
    spec = catalog.load_object(settings, D, name)
    assert spec.datalake.table_format == 2
    split = job_bundle.render(settings, spec, repo_of(settings))
    assert split.publishable and set(split.job["split"]["datalake"]["on_lambda_when"].values()) == {0}
    refused = job_bundle.render(settings, spec, repo_of(settings), adapter="lambda_pyiceberg").refusal
    assert "An earlier version of payment_in_transit had Iceberg table format 3" in refused
    publish(settings, BASE, load=MERGE)
    publish(settings, BASE, load={"pattern": "merge"})
    assert "a table cannot go back" in table_format.why(settings, modelling.load_model(settings, D, BASE)[0])


# The page (A2, A7) ------------------------------------------------------------------------------------------------

def test_the_page_gets_the_warning_and_who_reads_the_table(settings):
    name = athena_step(settings)
    client = TestClient(create_app(settings))
    got = client.get(f"/api/domains/{D}/table-format/object/{name}").json()
    assert got == {"warning": list(table_format.WARNING), "tables": {}, "now": None, "athena_models": [ACTIVITY]}
    new = client.get(f"/api/domains/{D}/table-format/model/not_saved_yet")
    assert new.status_code == 200 and new.json()["athena_models"] == []
    assert client.get(f"/api/domains/{D}/table-format/other/x").status_code == 422
