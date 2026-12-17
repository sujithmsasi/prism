"""Glue 6.1 on new repository links, Graviton worker types and the publish preview note (D135)."""
import json

import pytest
import yaml
from pydantic import ValidationError

from prism.core import catalog, job_bundle
from prism.core.repo_link import DEFAULT_GLUE_VERSION, GLUE_LUMEN_SINCE, DomainRepo, glue_release
from test_domain_publish import DOMAIN, OBJ, REPO, link, repo_of
from test_model_publish import INFRA as MODEL_INFRA
from test_model_publish import JOB as MODEL_JOB
from test_model_publish import MODEL
from test_model_publish import _bundle as _model_bundle
from test_qlik_lambda_split import SPLIT, _split, _template
from test_run_groups import _group_bundle, _published_group

GRAVITON = "G.1X.GRAVITON"


def _file(bundle, kind):
    return next(f.content for f in bundle.files if f.kind == kind)


def _object_bundle(settings, **link_values):
    link(settings, {**REPO, **link_values})
    return job_bundle.render(settings, catalog.load_object(settings, DOMAIN, OBJ), repo_of(settings))


# The link ---------------------------------------------------------------------------------------------------------

def test_new_links_default_to_glue_61_on_graviton():  # A1
    repo = DomainRepo(repo="a/b")
    assert DEFAULT_GLUE_VERSION == "6.1"
    assert repo.glue_version == "6.1" and repo.glue_workers == "graviton"


@pytest.mark.parametrize("version, workers, expected", [  # A2
    ("5.1", "graviton", "G.1X"),
    ("6.0", "graviton", GRAVITON),  # Graviton workers need Glue 6.0 or later
    ("6.1", "graviton", GRAVITON),
    ("7.0", "graviton", GRAVITON),
    ("6.1", "x86", "G.1X"),
])
def test_worker_type_follows_glue_version_and_workers(version, workers, expected):
    repo = DomainRepo(repo="a/b", glue_version=version, glue_workers=workers)
    assert repo.glue_worker_type("G.1X") == expected
    assert repo.glue_worker_type(GRAVITON) == expected  # an already-suffixed size is not suffixed twice


def test_glue_release_compares_by_number():
    assert glue_release("6.1") > glue_release("6.0") > glue_release("5.1")
    assert glue_release("10.0") > glue_release("9.9")


def test_unknown_worker_architecture_is_refused():  # A9
    with pytest.raises(ValidationError):
        DomainRepo(repo="a/b", glue_workers="arm")


def test_a_saved_link_keeps_its_glue_version_when_the_domain_is_edited(settings):  # A8
    link(settings, {**REPO, "glue_version": "5.1"})
    stored = catalog.load_domain(settings, DOMAIN).repositories[0].model_dump(mode="json")
    current = catalog.load_domain(settings, DOMAIN)
    from prism.core import domains as domain_ops

    domain_ops.update(settings, DOMAIN, {"owner": "someone-else", "description": current.description})
    after = catalog.load_domain(settings, DOMAIN).repositories[0]
    assert stored["glue_version"] == "5.1" and after.glue_version == "5.1" and after.glue_workers == "graviton"
    assert after.glue_worker_type("G.1X") == "G.1X"


# Rendering --------------------------------------------------------------------------------------------------------

def test_object_on_a_default_link_is_glue_61_graviton(settings):  # A3
    bundle = _object_bundle(settings)
    props = yaml.safe_load(_file(bundle, "infra"))["Resources"]["Job"]["Properties"]
    assert props["GlueVersion"] == "6.1" and props["WorkerType"] == GRAVITON and props["NumberOfWorkers"] == 2
    job = json.loads(_file(bundle, "job"))
    assert job["resources"]["worker_type"] == GRAVITON  # the job config and the template agree


def test_links_on_glue_51_render_as_before(settings):  # A4 (object)
    bundle = _object_bundle(settings, glue_version="5.1")
    props = yaml.safe_load(_file(bundle, "infra"))["Resources"]["Job"]["Properties"]
    assert props["GlueVersion"] == "5.1" and props["WorkerType"] == "G.1X"
    assert json.loads(_file(bundle, "job"))["resources"]["worker_type"] == "G.1X"


def test_x86_workers_on_glue_61(settings):
    bundle = _object_bundle(settings, glue_workers="x86")
    props = yaml.safe_load(_file(bundle, "infra"))["Resources"]["Job"]["Properties"]
    assert props["GlueVersion"] == "6.1" and props["WorkerType"] == "G.1X"


def test_split_datalake_job_is_graviton_and_the_lambda_is_unchanged(settings):  # A5
    bundle = _split(settings, adapter=SPLIT)
    resources = _template(bundle)["Resources"]
    assert resources["DatalakeJob"]["Properties"]["WorkerType"] == GRAVITON
    assert resources["DatalakeJob"]["Properties"]["GlueVersion"] == "6.1"
    job = json.loads(_file(bundle, "job"))
    assert job["resources"]["glue"]["worker_type"] == GRAVITON
    assert job["resources"]["lambda"] == job_bundle.RESOURCES["lambda_pyiceberg"]
    assert job_bundle.RESOURCES[SPLIT]["glue"]["worker_type"] == "G.1X"  # the shared defaults are not changed


def test_run_group_on_a_default_link_is_graviton(settings):  # A6 (group)
    _published_group(settings)
    bundle = _group_bundle(settings)
    props = yaml.safe_load(_file(bundle, "infra"))["Resources"]["Job"]["Properties"]
    assert props["GlueVersion"] == "6.1" and props["WorkerType"] == GRAVITON
    assert json.loads(_file(bundle, "group_job"))["resources"]["worker_type"] == GRAVITON


def test_run_group_on_glue_51_is_x86(settings):  # A4 (group)
    _published_group(settings)
    link(settings, {**REPO, "glue_version": "5.1"})
    bundle = _group_bundle(settings)
    assert yaml.safe_load(_file(bundle, "infra"))["Resources"]["Job"]["Properties"]["WorkerType"] == "G.1X"
    assert json.loads(_file(bundle, "group_job"))["resources"]["worker_type"] == "G.1X"


def test_glue_model_on_a_default_link_is_graviton(settings):  # A6 (model)
    link(settings, REPO)
    bundle = _model_bundle(settings)
    props = yaml.safe_load(_file(bundle, "infra"))["Resources"]["Job"]["Properties"]
    assert props["GlueVersion"] == "6.1" and props["WorkerType"] == GRAVITON
    assert json.loads(_file(bundle, "model_job"))["resources"]["worker_type"] == GRAVITON
    assert job_bundle.MODEL_RESOURCES["glue_spark"]["worker_type"] == "G.1X"


def test_glue_model_on_glue_51_and_emr_model_untouched(settings):  # A4 (model)
    link(settings, {**REPO, "glue_version": "5.1"})
    assert json.loads(_file(_model_bundle(settings), "model_job"))["resources"]["worker_type"] == "G.1X"
    link(settings, REPO)
    emr = json.loads(_file(_model_bundle(settings, adapter="emr_serverless_spark"), "model_job"))
    assert "worker_type" not in json.dumps(emr["resources"])


# The publish preview note -----------------------------------------------------------------------------------------

def test_glue_note_when_the_lumen_release_predates_glue_6():  # A7
    since = ".".join(str(n) for n in GLUE_LUMEN_SINCE[DEFAULT_GLUE_VERSION])
    repo = DomainRepo(repo="a/b", lumen_version="0.1.1")
    notes = job_bundle.glue_notes(repo, "glue_spark")
    assert len(notes) == 1 and since in notes[0] and "0.1.1" in notes[0] and "x86" in notes[0]
    assert job_bundle.glue_notes(repo, "glue_spark", lumen_version=since) == []  # the job's own pin wins
    assert job_bundle.glue_notes(repo.model_copy(update={"lumen_version": since}), "glue_spark") == []
    assert job_bundle.glue_notes(repo.model_copy(update={"glue_version": "5.1"}), "glue_spark") == []
    assert job_bundle.glue_notes(repo, "lambda_pyiceberg") == []  # no Glue job, nothing to say
    assert len(job_bundle.glue_notes(repo, SPLIT)) == 1  # the split's datalake runs on Glue


def test_publish_preview_carries_the_glue_note(settings, fake):
    from prism.core import domain_publish

    link(settings, {**REPO, "lumen_version": "0.1.1"})
    preview = domain_publish.preview(settings, DOMAIN, OBJ)
    assert any("Glue 6" in w for w in preview["warnings"])
    assert preview["publishable"]  # a note, never a block


@pytest.fixture
def fake(monkeypatch):
    from prism.core import domain_repos
    from test_domain_publish import FakeGitHub

    gh = FakeGitHub()
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    return gh


def test_a_lumen_move_rewrites_worker_types_for_the_links_current_glue_version(settings, fake):
    """A job in the repository moved to the domain's new default LUMEN gets the link's worker type in its job config
    and template, so a link set back to Glue 5.1 never writes Graviton workers next to GlueVersion 5.1."""
    from prism.core import domain_publish

    link(settings, REPO)
    domain_publish.open_model_pull_request(settings, DOMAIN, MODEL)
    fake.merge(1)
    link(settings, {**REPO, "lumen_version": "0.4.0", "glue_version": "5.1"})
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, OBJ)["files"]}
    assert json.loads(files[MODEL_JOB]["content"])["resources"]["worker_type"] == "G.1X"
    props = yaml.safe_load(files[MODEL_INFRA]["content"])["Resources"]["Job"]["Properties"]
    assert props["GlueVersion"] == "5.1" and props["WorkerType"] == "G.1X"
