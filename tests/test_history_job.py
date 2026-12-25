"""History, keys, links and code lists in the job configs (D219): what LUMEN needs to run them, and the jobs that read a table with
old versions."""

from __future__ import annotations

import json

import duckdb
import pyarrow as pa
import pytest
import sqlglot

from prism.core import domain_publish, job_bundle, lumen_pins, modelling, surrogate_keys
from prism.core.domain_publish import PublishError
from prism.core.github_client import GitHubError
from tests.test_code_lists import LIST, VALUES, coded, put_list
from tests.test_domain_publish import REPO, FakeGitHub, link
from tests.test_model_history import CARD, D, FROM, LATEST, SRC, card
from tests.test_model_links import PAID, PAY, SK, VERSION, Linked, keyed, paid
from tests.test_model_publish import MODEL

NEW = {**REPO, "lumen_version": "0.14.0"}
CAN = "spec_field:model_history"
SALES, LIMITS = "card_sales", "card_limits"


class GitHub:
    """Some repositories, each with its own files."""

    def __init__(self, *names):
        self.repos = {n: FakeGitHub() for n in names}

    def __getattr__(self, name):
        def call(repo, *args, **kw):
            return getattr(self.repos[repo], name)(repo, *args, **kw)
        return call

    def lacks_workflow_scope(self):
        return False


@pytest.fixture
def gh(monkeypatch):
    from prism.core import domain_repos

    fake = GitHub(REPO["repo"], "example-org/other-aws")
    monkeypatch.setattr(domain_repos, "client", lambda settings: fake)
    return fake


@pytest.fixture
def world(settings):
    link(settings, NEW)
    out = Linked(settings)
    for name in (SRC, PAY):
        modelling.publish_model(settings, D, name)
    return out


def reader(name=SALES, sql="SELECT c.country, COUNT(*) AS cards FROM c GROUP BY 1", **over) -> dict:
    return {"domain": D, "model": name, "layer": "mart", "key": ["country"], "inputs": [{"ref": CARD, "alias": "c", "kind": "model"}],
            "build": {"mode": "sql", "sql": sql}, **over}


def publish(settings, data) -> None:
    modelling.save_model(settings, D, data, keep_versions=True)
    modelling.publish_model(settings, D, data["model"])


def job(settings, name) -> dict:
    return domain_publish._model_bundle(settings, D, name)[2].job


def send(settings, gh, name, merge=True, **kw) -> dict:
    """Publish a model to its repository; the files that the pull request wrote."""
    done = domain_publish.open_model_pull_request(settings, D, name, **kw)["publish"]
    repo = gh.repos[done["repo"]]
    if merge:
        repo.merge(done["number"])
    return {p: repo.commits[done["commit"]][p] for p in done["files"]}


def job_file(name) -> str:
    return f"prism/generated/jobs/_models/{name}.json"


def in_repo(gh, name, repo=REPO["repo"]) -> dict:
    fake = gh.repos[repo]
    return json.loads(fake.commits[fake.branches["main"]][job_file(name)])


def plain(**over) -> dict:
    return card(history="scd1", **over)


# The job of the model itself --------------------------------------------------------------------------------------------

def test_the_job_says_how_versions_are_made(world):
    publish(world.settings, keyed(versions={"starts": "changed_on", "not_for": ["limit_amount"], "new_logic": "new_version"}))
    out = job(world.settings, CARD)
    history = out["compiled"]["history"]
    assert (history["starts"], history["not_for"], history["new_logic"]) == ("changed_on", ["limit_amount"], "new_version")
    assert history["end_missing_keys"] is True and history["split_by"] == LATEST and history["shortest_ms"] == 1
    assert history["version_number"]["column"] == VERSION and FROM in history["version_number"]["sql"]
    assert history["properties"]["logic"]["name"] == "prism.versions" and len(history["properties"]["logic"]["value"]) == 64
    assert out["settings"]["scd2"]["columns"]["effective_from"] == FROM and out["settings"]["scd2"]["open_end"].startswith("9999")
    assert out["compiled"]["digest"] == job_bundle.compiled_digest(out["compiled"]) and CAN in out["requires"]


def test_the_logic_is_the_same_until_the_sql_changes(world):
    def logic(data):
        publish(world.settings, data)
        return job(world.settings, CARD)["compiled"]["history"]["properties"]["logic"]["value"]

    first = logic(card())
    assert logic(card(description="another text")) == first
    assert logic(card("SELECT s.card_id, upper(s.country) AS country, s.limit_amount, s.changed_on FROM s")) != first


def test_a_model_without_these_settings_has_the_same_job_as_before(world):
    publish(world.settings, plain())
    out = job(world.settings, CARD)
    assert not {"history", "keys", "checks"} & out["compiled"].keys() and "code_lists" not in out and CAN not in out["requires"]
    assert all("rows" not in i for i in out["inputs"])


def run_check(check: dict, **tables: pa.Table) -> list[tuple]:
    con = duckdb.connect()
    for name, data in tables.items():
        con.register(name, data)
    return [con.execute(sqlglot.transpile(check[k], read="spark", write="duckdb")[0]).fetchall() for k in ("sql", "examples") if k in check]


def test_the_checks_are_sql_that_counts_the_wrong_rows(world):
    s = world.settings
    put_list(s)
    publish(s, keyed())
    data = paid({"no_match": "fail"}, sql="SELECT p.payment_id, p.card, p.paid_at, 'ZZ' AS code FROM p", surrogate_key="payment_sk",
                codes=[{"column": "kind", "list": LIST, "system": "aps", "from_column": "code"}])
    publish(s, data)
    checks = {c["name"]: c for c in job(s, PAID)["compiled"]["checks"]}
    assert {n: c["on_failure"] for n, c in checks.items()} == {
        "payment_sk_no_clash": "fail", "payment_sk_no_clash_with_table": "fail", f"{SK}_match": "fail", "kind_codes": "warn"}
    out = pa.table({"payment_id": [1, 2, 3], "card": pa.array([10, 11, None], pa.int64()), "payment_sk": [5, 5, 6],
                    SK: [surrogate_keys.number([c]) for c in ("10", "11", "")], "code": ["R", "ZZ", "ZZ"],
                    "kind": pa.array(["refund", None, None], pa.string())})
    assert run_check(checks["payment_sk_no_clash"], __out=out) == [[(1,)]]
    assert run_check(checks["kind_codes"], __out=out) == [[(2,)], [("ZZ", 2)]]
    there, = checks[f"{SK}_match"]["tables"]
    assert there == {"name": "__keys_other_0", "table": f"master.{CARD}", "columns": {SK: "bigint"}}
    cards = pa.table({SK: [surrogate_keys.number(["10"])]})
    assert run_check(checks[f"{SK}_match"], __out=out, __keys_other_0=cards) == [[(1,)]]  # card 11; the blank is no mistake
    own, = checks["payment_sk_no_clash_with_table"]["tables"]
    assert own["table"] == f"base.{PAID}" and own["columns"] == {"payment_id": "bigint", "payment_sk": "bigint"}


def test_a_link_to_a_version_reads_all_versions_in_aws(world):
    publish(world.settings, keyed())
    publish(world.settings, paid({"as_of": "paid_at"}))
    out = job(world.settings, PAID)
    history = next(i for i in out["inputs"] if i["ref"] == CARD)
    assert history["read"] == "history" and "rows" not in history
    match, = out["compiled"]["checks"]
    assert match["tables"][0]["columns"] == {SK: "bigint", FROM: "timestamp"}


def test_the_job_says_which_links_must_be_the_same_as_before(world):
    publish(world.settings, keyed(history="scd1"))
    publish(world.settings, paid(load={"pattern": "merge", "delete_missing": False}))
    keys = job(world.settings, PAID)["compiled"]["keys"]
    assert keys["property"] == "prism.keys" and keys["value"].startswith(f"{SK}=link-") and keys["same_as_before"] == [SK]
    publish(world.settings, paid())  # each run builds every row
    assert job(world.settings, PAID)["compiled"]["keys"]["same_as_before"] == []


# The jobs that read the table ------------------------------------------------------------------------------------------

def test_a_table_that_gets_history_takes_its_readers_with_it(world, gh):
    """A20: two readers in the repository, and both job configs are in the pull request."""
    s = world.settings
    publish(s, plain())
    publish(s, reader())
    publish(s, reader(LIMITS, "SELECT c.country, SUM(c.limit_amount) AS limits FROM c GROUP BY 1"))
    for name in (CARD, SALES, LIMITS):
        send(s, gh, name)
    before = in_repo(gh, SALES)
    publish(s, card())
    shown = domain_publish.model_preview(s, D, CARD)
    assert shown["publishable"] and {f["path"]: f["status"] for f in shown["files"]}[job_file(SALES)] == "changed"
    files = send(s, gh, CARD)
    assert {job_file(n) for n in (CARD, SALES, LIMITS)} <= files.keys()
    after = in_repo(gh, SALES)
    assert after["inputs"][0]["rows"] == "latest" and CAN in after["requires"]
    after["inputs"][0].pop("rows")
    after["requires"].remove(CAN)
    assert after == before  # nothing else of the reader changes, so it keeps the version that a person approved
    body = gh.repos[REPO["repo"]].pulls[-1]["body"]
    assert "reads only the latest rows" in body and f"must take only the rows where {LATEST} is 'Y'" in body
    # The next publish finds nothing to do, and a new version of a reader keeps the mark
    assert job_file(SALES) not in [f["path"] for f in domain_publish.model_preview(s, D, CARD)["files"] if f["status"] == "changed"]
    publish(s, reader(description="new text"))
    assert json.loads(send(s, gh, SALES)[job_file(SALES)])["inputs"][0]["rows"] == "latest"


def test_a_release_that_cannot_keep_history_is_refused(world, gh):
    """A20, second half."""
    link(world.settings, REPO)
    publish(world.settings, card())
    with pytest.raises(PublishError, match="keeps history. LUMEN can do this from release 0.14.0"):
        domain_publish.open_model_pull_request(world.settings, D, CARD)


def test_a_reader_on_an_older_release_stops_the_publish(world, gh):
    s = world.settings
    publish(s, plain())
    publish(s, reader())
    lumen_pins.set_pin(s, D, "models", SALES, "0.13.0")
    for name in (CARD, SALES):
        send(s, gh, name)
    publish(s, card())
    shown = domain_publish.model_preview(s, D, CARD)
    assert not shown["publishable"] and f"{SALES} reads master.{CARD}, and its job uses LUMEN 0.13.0" in shown["refusal"]
    with pytest.raises(PublishError, match="It would count the old versions too"):
        domain_publish.open_model_pull_request(s, D, CARD)


def test_a_reader_in_another_repository_goes_first(world, gh):
    s = world.settings
    link(s, {**NEW, "name": "main", "default": True}, {"repo": "example-org/other-aws", "lumen_version": "0.14.0", "name": "other"})
    publish(s, plain())
    publish(s, reader())
    send(s, gh, CARD)
    send(s, gh, SALES, repo_name="other")
    publish(s, card())
    with pytest.raises(PublishError, match=f"its job is in example-org/other-aws.*Publish {SALES} again first"):
        domain_publish.open_model_pull_request(s, D, CARD)
    publish(s, reader(description="again"))
    send(s, gh, SALES, repo_name="other")
    assert CARD in json.dumps(sorted(send(s, gh, CARD)))


def test_a_repository_that_nobody_can_read_stops_the_publish(world, gh, monkeypatch):
    s = world.settings
    link(s, {**NEW, "name": "main", "default": True}, {"repo": "example-org/other-aws", "lumen_version": "0.14.0", "name": "other"})
    publish(s, card())
    other = gh.repos["example-org/other-aws"]
    monkeypatch.setattr(other, "branch_sha", lambda *a: (_ for _ in ()).throw(GitHubError("Not found on GitHub (404)", 404)))
    with pytest.raises(PublishError, match="PRISM could not read example-org/other-aws"):
        domain_publish.open_model_pull_request(s, D, CARD)
    gh.repos["example-org/other-aws"] = FakeGitHub(empty=True)
    send(s, gh, CARD)


def test_a_reader_with_an_older_release_waits_only_when_the_table_has_history_there(world, gh):
    s = world.settings
    publish(s, card())
    publish(s, reader())
    lumen_pins.set_pin(s, D, "models", SALES, "0.13.0")
    send(s, gh, SALES)  # the table keeps no versions in AWS yet
    lumen_pins.set_pin(s, D, "models", SALES, "0.14.0")
    publish(s, reader(description="two"))
    send(s, gh, SALES)
    send(s, gh, CARD)
    lumen_pins.set_pin(s, D, "models", SALES, "0.13.0")
    publish(s, reader(description="three"))
    with pytest.raises(PublishError, match="which keeps old versions in AWS.*this job uses 0.13.0"):
        domain_publish.open_model_pull_request(s, D, SALES)


def test_a_new_default_release_cannot_take_a_job_back(world, gh):
    s = world.settings
    publish(s, card())
    send(s, gh, CARD)
    link(s, REPO)
    with pytest.raises(PublishError, match=f"The job of {CARD} works with old versions"):
        domain_publish.open_model_pull_request(s, D, MODEL)


def test_a_live_mart_and_the_day_check_name_the_latest_rows(world):
    s = world.settings
    line = {"name": "cards", "input": "c", "input_value": "COUNT(*)", "table_value": "SUM(cards)"}
    publish(s, card(day_check={"lines": [{"name": "n", "input": "s", "input_value": "COUNT(*)", "table_value": "COUNT(*)"}]}))
    assert job(s, CARD)["day_check"]["table_rows"] == "latest"
    publish(s, reader(day_check={"lines": [line]}))
    out = job(s, SALES)
    assert out["inputs"][0]["rows"] == "latest" and out["day_check"]["table_rows"] == "all"


# Code lists -------------------------------------------------------------------------------------------------------------

def test_a_job_shows_that_its_code_list_has_changed(world, gh):
    s = world.settings

    def changed():
        return domain_publish.model_status(s, D, CARD)["latest"]["changed_lists"]

    put_list(s)
    publish(s, coded())
    first = json.loads(send(s, gh, CARD)[job_file(CARD)])
    assert [(c["list"], c["version"]) for c in first["code_lists"]] == [(LIST, 1)] and changed() == []
    assert f"The values of these code lists are in the job: {LIST} (version 1)" in gh.repos[REPO["repo"]].pulls[-1]["body"]
    put_list(s, [{**VALUES[0], "meaning": "Another text"}, *VALUES[1:]])
    assert changed() == []  # the model takes the standard value, not the meaning
    put_list(s, [{**VALUES[0], "value": "money_back"}, *VALUES[1:]])
    assert changed() == [LIST]
    again = json.loads(send(s, gh, CARD)[job_file(CARD)])  # the same version of the model
    assert again["code_lists"][0]["version"] == 3 and "money_back" in again["compiled"]["sql"] and changed() == []
