"""Import existing job from an AWS Glue job or a linked repository (D118). AWS and GitHub are faked."""

import io
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, domain_repos, import_sources, legacy_import
from prism.core import domains as domain_ops
from prism.core.github_client import GitHubError

D = "finance_accounting"
SCRIPT = (Path(__file__).parent / "fixtures" / "legacy" / "customer_profile_master_job.py").read_text()
REPO = "example-org/customer-aws"


class AccessDenied(Exception):
    response = {"Error": {"Code": "AccessDeniedException", "Message": "User arn:aws:iam::000000000000:user/x is not"}}


class FakeGlue:
    def __init__(self, jobs):
        self.jobs = jobs
        self.calls = []

    def get_jobs(self, **kw):
        self.calls.append(("get_jobs", kw))
        if "NextToken" not in kw:
            return {"Jobs": self.jobs[:1], "NextToken": "t2"}
        return {"Jobs": self.jobs[1:]}

    def get_job(self, JobName):
        self.calls.append(("get_job", JobName))
        for j in self.jobs:
            if j["Name"] == JobName:
                return {"Job": j}
        raise AccessDenied()


class FakeS3:
    def __init__(self, objects):
        self.objects = objects

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)].encode())}


class FakeSession:
    region_name = "us-east-2"

    def __init__(self, glue, s3):
        self._clients = {"glue": glue, "s3": s3}

    def client(self, name):
        return self._clients[name]


def glue_job(name, script, kind="glueetl", args=None):
    return {"Name": name, "Command": {"Name": kind, "ScriptLocation": script}, "GlueVersion": "5.0",
            "WorkerType": "G.1X", "NumberOfWorkers": 2, "LastModifiedOn": datetime(2026, 12, 9, tzinfo=timezone.utc),
            "DefaultArguments": args or {}}


@pytest.fixture
def aws(monkeypatch):
    jobs = [
        glue_job("legacy-test-customer-profile-master", "s3://test-bucket/scripts/customer_profile_master.py",
                 args={"--datalake-formats": "iceberg", "--enable-glue-datacatalog": "true",
                       "--warehouse_uri": "s3://test-bucket/warehouse/", "--local_timezone": "America/Chicago",
                       "--catalog_type": "glue", "--db_password": "hunter2"}),
        glue_job("legacy-test-stream", "s3://test-bucket/scripts/stream.py", kind="gluestreaming"),
        glue_job("legacy-test-seed", "s3://test-bucket/scripts/seed.py"),
    ]
    glue = FakeGlue(jobs)
    s3 = FakeS3({("test-bucket", "scripts/customer_profile_master.py"): SCRIPT})
    seen = {}

    def session(profile, region):
        seen.update(profile=profile, region=region)
        return FakeSession(glue, s3)

    monkeypatch.setattr(import_sources, "_session", session)
    return {"glue": glue, "seen": seen}


def test_lists_spark_and_python_jobs_across_pages(aws):
    out = import_sources.list_glue_jobs("personal", "us-east-2")
    assert [j["name"] for j in out["jobs"]] == ["legacy-test-customer-profile-master", "legacy-test-seed"]
    assert out["jobs"][0]["workers"] == 2 and out["jobs"][0]["glue_version"] == "5.0"
    assert out["region"] == "us-east-2"
    assert len([c for c in aws["glue"].calls if c[0] == "get_jobs"]) == 2
    assert [j["name"] for j in import_sources.list_glue_jobs(None, None, "seed")["jobs"]] == ["legacy-test-seed"]


def test_fetches_script_and_the_jobs_own_arguments(aws):
    out = import_sources.fetch_glue_job("personal", "us-east-2", "legacy-test-customer-profile-master")
    assert out["script"] == SCRIPT
    assert out["filename"] == "customer_profile_master.py"
    assert out["source"]["kind"] == "glue_job" and out["source"]["worker_type"] == "G.1X"
    args = {a["name"]: a for a in out["arguments"]}
    assert set(args) == {"warehouse_uri", "local_timezone", "catalog_type", "db_password"}  # Glue's own left out
    assert args["db_password"]["value"] == "****" and args["db_password"]["masked"]


def test_aws_errors_are_short_and_never_echo_ids(aws):
    with pytest.raises(import_sources.SourceError) as exc:
        import_sources.fetch_glue_job(None, "us-east-2", "no-such-job")
    assert "access denied" in str(exc.value)
    assert "000000000000" not in str(exc.value)
    with pytest.raises(import_sources.SourceError, match="pick a Glue job"):
        import_sources.fetch_glue_job(None, None, "bad name; rm")


def test_glue_job_arguments_and_origin_reach_the_draft(settings, aws):
    picked = import_sources.fetch_glue_job("personal", "us-east-2", "legacy-test-customer-profile-master")
    out = legacy_import.analyse(settings, D, picked["script"], source=picked["source"], arguments=picked["arguments"])
    stack = [r for r in out["replaced"] if r["kind"] == "job_argument"]
    assert [r["found"] for r in stack] == ["--warehouse_uri = s3://test-bucket/warehouse/"]
    asked = {q["found"].split(" ")[0] for q in out["questions"] if q["kind"] == "job_argument"}
    assert asked == {"--catalog_type", "--db_password", "--local_timezone"}
    assert "hunter2" not in str(out)
    assert out["spec"]["agent"]["rationale"][0].startswith("Imported from AWS Glue job legacy-test-customer-profile-master")


def test_without_boto3_the_message_says_how_to_add_it(monkeypatch):
    import builtins

    real = builtins.__import__

    def no_boto3(name, *a, **kw):
        if name == "boto3":
            raise ImportError("no boto3")
        return real(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", no_boto3)
    with pytest.raises(import_sources.SourceError, match=r'pip install -e "\.\[aws\]"'):
        import_sources.list_glue_jobs(None, "us-east-2")


# Linked repository ---------------------------------------------------------------------------------

class FakeGitHub:
    def __init__(self, files):
        self.files = files

    def branch_sha(self, repo, branch):
        assert (repo, branch) == (REPO, "main")
        return "c0ffee1234567890"

    def tree(self, repo, sha):
        return {p: f"sha-{p}" for p in self.files}

    def blob_text(self, repo, sha):
        return self.files[sha.removeprefix("sha-")]


@pytest.fixture
def linked(settings, monkeypatch):
    current = catalog.load_domain(settings, D)
    domain_ops.update(settings, D, {"owner": current.owner, "description": current.description,
                                    "repositories": [{"repo": REPO, "default": True}]})
    gh = FakeGitHub({"glue/customer_profile_master.py": SCRIPT, "glue/README.md": "# jobs",
                     "sql/daily.sql": "SELECT 1 AS x", "prism/specs/x.yaml": "a: 1"})
    monkeypatch.setattr(domain_repos, "client", lambda s: gh)
    return gh


def test_lists_and_reads_scripts_in_a_linked_repo(settings, linked):
    files = import_sources.repo_files(settings, D, REPO)
    assert files["files"] == ["glue/customer_profile_master.py", "sql/daily.sql"]
    out = import_sources.fetch_repo_file(settings, D, REPO, "glue/customer_profile_master.py")
    assert out["script"] == SCRIPT and out["source"]["commit"] == "c0ffee1234567890"
    draft = legacy_import.analyse(settings, D, out["script"], source=out["source"])
    assert draft["spec"]["agent"]["rationale"][0].startswith(f"Imported from {REPO}:glue/customer_profile_master.py")


def test_repo_must_be_linked_and_paths_are_checked(settings, linked):
    with pytest.raises(import_sources.SourceError, match="not linked"):
        import_sources.repo_files(settings, D, "someone/else")
    with pytest.raises(import_sources.SourceError, match="pick a .py or .sql file"):
        import_sources.fetch_repo_file(settings, D, REPO, "../secrets.py.txt")
    with pytest.raises(import_sources.SourceError, match="not on main"):
        import_sources.fetch_repo_file(settings, D, REPO, "glue/missing.py")


def test_github_errors_become_source_errors(settings, linked, monkeypatch):
    def broken(s):
        raise GitHubError("No GitHub token: set PRISM_GITHUB_TOKEN in Settings > Domain repositories")

    monkeypatch.setattr(domain_repos, "client", broken)
    with pytest.raises(import_sources.SourceError, match="No GitHub token"):
        import_sources.repo_files(settings, D, REPO)


def test_api(settings, aws, linked, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    jobs = client.get(f"/api/domains/{D}/models/import/glue-jobs", params={"profile": "personal", "region": "us-east-2"})
    assert jobs.status_code == 200 and len(jobs.json()["jobs"]) == 2
    picked = client.post(f"/api/domains/{D}/models/import/glue-job",
                         json={"profile": "personal", "region": "us-east-2", "name": "legacy-test-customer-profile-master"})
    assert picked.status_code == 200
    body = picked.json()
    analysed = client.post(f"/api/domains/{D}/models/import/analyse",
                           json={"script": body["script"], "source": body["source"], "arguments": body["arguments"]})
    assert analysed.status_code == 200 and analysed.json()["source"]["kind"] == "glue_job"
    missing = client.post(f"/api/domains/{D}/models/import/glue-job", json={"name": "no-such-job"})
    assert missing.status_code == 422
    files = client.get(f"/api/domains/{D}/models/import/repo-files", params={"repo": REPO})
    assert files.json()["files"][0] == "glue/customer_profile_master.py"
    one = client.post(f"/api/domains/{D}/models/import/repo-file", json={"repo": REPO, "path": "sql/daily.sql"})
    assert one.json()["script"] == "SELECT 1 AS x"
    assert client.get(f"/api/domains/{D}/models/import/repo-files", params={"repo": "x/y"}).status_code == 422
