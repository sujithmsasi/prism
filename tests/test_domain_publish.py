"""Publish to domain repo (D86): registry, bundle rendering, pull requests and status, against a fake GitHub."""

import io
import json
import urllib.error

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, domain_publish, domain_repos, job_bundle
from prism.core import domains as domain_ops
from prism.core.repo_link import DomainRepo
from prism.core.spec import DomainSpec
from prism.core.github_client import GitHubClient, GitHubError, blob_sha

DOMAIN = "finance_accounting"
OBJ = "adyen_settlement_detail"
REPO = {"repo": "example-org/finance-accounting-aws", "lumen_version": "0.3.1"}


class FakeGitHub:
    """In-memory stand-in for GitHubClient: one repository with branches, commits, trees and pull requests."""

    def __init__(self, files=None, branches=("main",)):
        self.commits = {"c0": dict(files or {"README.md": "# domain repo\n"})}
        self.branches = {b: "c0" for b in branches}
        self.pulls = []
        self.checks = {}
        self.calls = []

    def get_repo(self, repo):
        return {"full_name": repo, "default_branch": "main", "permissions": {"push": True}}

    def branch_sha(self, repo, branch):
        if branch not in self.branches:
            raise GitHubError("Not found on GitHub (404)", 404)
        return self.branches[branch]

    def branch_exists(self, repo, branch):
        return branch in self.branches

    def tree(self, repo, sha):
        return {p: blob_sha(c) for p, c in self.commits[sha].items()}

    def commit_files(self, repo, base_sha, files, message):
        sha = f"c{len(self.commits)}"
        self.commits[sha] = {**self.commits[base_sha], **files}
        self.calls.append(("commit", message, sorted(files)))
        return sha

    def create_branch(self, repo, branch, sha):
        self.branches[branch] = sha

    def find_pull(self, repo, head, state="open"):
        return next((p for p in self.pulls if p["head"]["ref"] == head and p["state"] == state), None)

    def create_pull(self, repo, *, head, base, title, body):
        pull = {"number": len(self.pulls) + 1, "state": "open", "merged": False, "merged_at": None, "title": title,
                "body": body, "html_url": f"https://github.example/{repo}/pull/{len(self.pulls) + 1}",
                "head": {"ref": head, "sha": self.branches[head]}, "base": {"ref": base}, "merge_commit_sha": None}
        self.pulls.append(pull)
        return pull

    def get_pull(self, repo, number):
        return self.pulls[number - 1]

    def check_runs(self, repo, sha):
        return self.checks.get(sha, [])

    def merge(self, number):
        pull = self.pulls[number - 1]
        self.commits["m"] = self.commits[pull["head"]["sha"]]
        self.branches[pull["base"]["ref"]] = "m"
        pull.update(state="closed", merged=True, merged_at="2026-12-04T05:00:00Z", merge_commit_sha="m")


@pytest.fixture
def fake(monkeypatch):
    gh = FakeGitHub()
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    return gh


def link(settings, *repos):
    current = catalog.load_domain(settings, DOMAIN)
    return domain_ops.update(settings, DOMAIN, {"owner": current.owner, "description": current.description,
                                                "repositories": list(repos)})


@pytest.fixture
def registered(settings):
    link(settings, REPO)
    return settings


def repo_of(settings):
    return catalog.load_domain(settings, DOMAIN).repository_for("adyen")


# Repository links on the domain ------------------------------------------------------------------------------

def test_link_is_kept_on_the_domain_with_defaults(registered):
    domain = catalog.load_domain(registered, DOMAIN)
    assert len(domain.repositories) == 1
    only = domain.repositories[0]
    assert only.default and only.name == "default" and only.base_branch == "main" and only.lumen_version == "0.3.1"
    # A repo domain keeps the edit in this workspace (D76/D77), never in specs/.
    assert "repositories" in (registered.warehouse / "_prism" / "overrides" / f"{DOMAIN}.json").read_text()
    assert domain_repos.view(registered)["domains"][0]["repositories"][0]["repo"] == REPO["repo"]


def test_editing_details_keeps_links_unless_sent(registered):
    domain_ops.update(registered, DOMAIN, {"owner": "new owner"})
    assert catalog.load_domain(registered, DOMAIN).repositories[0].repo == REPO["repo"]
    domain_ops.update(registered, DOMAIN, {"owner": "new owner", "repositories": []})
    assert catalog.load_domain(registered, DOMAIN).repositories == []


def test_several_links_resolve_by_source_system(settings):
    link(settings, {**REPO, "name": "main", "default": True},
         {"repo": "example-org/bank-gateway-aws", "name": "gateway", "systems": ["bank_gateway"]})
    domain = catalog.load_domain(settings, DOMAIN)
    assert domain.repository_for("adyen").name == "main"
    assert domain.repository_for("bank_gateway").name == "gateway"
    assert domain.repository_for("adyen", "gateway").name == "gateway"
    assert domain.repository_for("adyen", "missing") is None


def test_created_domain_can_link_repositories(settings):
    out = domain_ops.create(settings, {"domain": "hr", "owner": "people team", "source_systems": [],
                                       "repositories": [{"repo": "example-org/hr-aws", "lumen_version": "", "root": ""}]})
    assert out["repositories"][0]["repo"] == "example-org/hr-aws" and out["repositories"][0]["default"]
    assert catalog.load_domain(settings, "hr").repositories[0].lumen_version == "0.1.0"


@pytest.mark.parametrize("repos, message", [
    ([{"repo": "a/b", "name": "x"}, {"repo": "c/d", "name": "x", "default": True}], "unique"),
    ([{"repo": "a/b", "name": "x"}, {"repo": "c/d", "name": "y"}], "exactly one"),
    ([{"repo": "a/b", "name": "x", "default": True, "systems": ["s"]}, {"repo": "c/d", "name": "y", "systems": ["s"]}],
     "two repositories"),
])
def test_domain_refuses_bad_link_sets(repos, message):
    with pytest.raises(ValueError, match=message):
        DomainSpec.model_validate({"domain": "x", "owner": "o", "repositories": repos})


@pytest.mark.parametrize("values, message", [
    ({"repo": "not a repo"}, "owner/name"),
    ({"repo": "a/b", "lumen_version": "latest"}, "release number"),
    ({"repo": "a/b", "spec_path": "specs/{system}.yaml"}, "must contain"),
    ({"repo": "a/b", "spec_path": "../{object}.yaml"}, "relative"),
    ({"repo": "a/b", "job_path": "jobs/{owner}/{object}.json"}, "only"),
    ({"repo": "a/b", "root": "../x"}, "plain folder"),
    ({"repo": "a/b", "base_branch": "has space"}, "branch names"),
    ({"repo": "a/b", "name": "Bad Name"}, "link names"),
    ({"repo": "a/b", "unknown": 1}, "xtra"),
])
def test_link_refuses_bad_values(settings, values, message):
    with pytest.raises(domain_ops.DomainError, match=message):
        link(settings, values)


def test_token_is_write_only(settings, monkeypatch):
    monkeypatch.delenv("PRISM_GITHUB_TOKEN", raising=False)
    view = domain_repos.set_token(settings, "github_pat_" + "a" * 30 + "wxyz")
    assert view["token"] == {"env_var": "PRISM_GITHUB_TOKEN", "set": True, "last4": "wxyz", "source": ".env"}
    assert "github_pat_" not in json.dumps(view)
    assert "PRISM_GITHUB_TOKEN=github_pat_" in (settings.root / ".env").read_text()
    with pytest.raises(domain_repos.RegistryError):
        domain_repos.set_token(settings, "bad token with spaces")
    assert domain_repos.set_token(settings, None)["token"]["set"] is False


def test_connection_steps(settings, fake):
    result = domain_repos.test_connection(settings, REPO)
    assert result["ok"] and [s["name"] for s in result["steps"]] == ["token", "repository", "branch"]
    missing = domain_repos.test_connection(settings, {**REPO, "base_branch": "develop"})
    assert not missing["ok"] and "develop not found" in missing["message"]
    bad = domain_repos.test_connection(settings, {"repo": "nope"})
    assert not bad["ok"] and bad["steps"][0]["name"] == "config"


def test_connection_without_token(settings, monkeypatch):
    monkeypatch.delenv("PRISM_GITHUB_TOKEN", raising=False)
    result = domain_repos.test_connection(settings, REPO)
    assert not result["ok"] and result["steps"][0]["name"] == "token"


# Bundle --------------------------------------------------------------------------------------------------------

def test_bundle_files_paths_and_digest(registered):
    spec = catalog.load_object(registered, DOMAIN, OBJ)
    bundle = job_bundle.render(registered, spec, repo_of(registered))
    paths = {f.kind: f.path for f in bundle.files}
    assert paths == {"spec": "prism/specs/adyen/adyen_settlement_detail.yaml",
                     "job": "prism/generated/jobs/adyen/adyen_settlement_detail.json",
                     "infra": "prism/generated/cloudformation/adyen/adyen_settlement_detail.yaml",
                     "lock": "prism/prism.lock",
                     "workflow": ".github/workflows/prism-deploy.yml"}
    lock = json.loads(next(f.content for f in bundle.files if f.kind == "lock"))
    assert lock["contract"] == "prism-lock/v1" and lock["lumen"] == {"version": "0.3.1"}
    spec_text = next(f.content for f in bundle.files if f.kind == "spec")
    assert bundle.digest == job_bundle.spec_digest(spec_text)
    job = json.loads(next(f.content for f in bundle.files if f.kind == "job"))
    assert job["contract"] == "prism-job/v1"
    assert job["spec"] == {"version": 1, "path": paths["spec"], "digest": bundle.digest}
    assert job["lumen"] == {"version": "0.3.1", "adapter": "glue_spark", "entry_point": "lumen.entry.glue"}
    assert job["settings"]["scd2"]["columns"]["is_current"] == "latest_row_indicator"
    assert job["deploy"]["stack"] == "prism-finance-accounting-adyen-adyen-settlement-detail"
    # Pure: rendering twice gives the same bytes.
    again = job_bundle.render(registered, spec, repo_of(registered))
    assert [f.content for f in again.files] == [f.content for f in bundle.files]


def test_cloudformation_glue_uses_parameters_not_resources(registered):
    spec = catalog.load_object(registered, DOMAIN, OBJ)
    bundle = job_bundle.render(registered, spec, repo_of(registered))
    template = yaml.safe_load(next(f.content for f in bundle.files if f.kind == "infra"))
    assert list(template["Resources"]) == ["Job"]  # no buckets or roles created: shared infrastructure owns them
    job = template["Resources"]["Job"]["Properties"]
    assert job["Role"] == {"Ref": "JobRoleArn"} and job["GlueVersion"] == "5.1"
    assert "lumen/0.3.1/glue/lumen-0.3.1-py3-none-any.whl" in job["DefaultArguments"]["--additional-python-modules"]["Fn::Sub"]
    assert job["DefaultArguments"]["--job_config_uri"] == {
        "Fn::Sub": "${DomainArtifactUri}/prism/generated/jobs/adyen/adyen_settlement_detail.json"}
    assert set(template["Parameters"]) == {"Environment", "JobRoleArn", "DomainArtifactUri", "WarehouseUri",
                                           "LumenArtifactBucket"}
    assert template["Metadata"]["prism"]["spec_digest"] == bundle.digest


def test_lambda_adapter_and_name_limit(registered):
    spec = catalog.load_object(registered, DOMAIN, "eft_payment_instruction")
    bundle = job_bundle.render(registered, spec, repo_of(registered), adapter="lambda_pyiceberg",
                               picked_by="Data engineer")
    assert bundle.reason == "picked by Data engineer at publish"
    template = yaml.safe_load(next(f.content for f in bundle.files if f.kind == "infra"))
    fn = template["Resources"]["Function"]["Properties"]
    assert fn["PackageType"] == "Image" and fn["Code"]["ImageUri"] == {"Fn::Sub": "${LumenImageUri}:0.3.1"}
    name = fn["FunctionName"]["Fn::Sub"].removeprefix("${Environment}-")
    assert len(name) <= 48 and len("preprod-" + name) <= 64


def test_routing_rules_and_unpublishable_adapters(registered):
    repo = repo_of(registered)
    jdbc = catalog.load_object(registered, DOMAIN, "paninfo")
    assert job_bundle.route(registered, jdbc)[0] == "glue_spark"
    (registered.root / "config.yaml").write_text(yaml.safe_dump({"runtime": {"routing": [
        {"match": {"connector": ["file_csv", "cdc"]}, "adapter": "lambda_pyiceberg"}], "default": "glue_spark"}}))
    adyen = catalog.load_object(registered, DOMAIN, OBJ)
    adapter, reason = job_bundle.route(registered, adyen)
    assert adapter == "lambda_pyiceberg" and "rule 1" in reason
    stream = job_bundle.render(registered, adyen, repo, adapter="emr_serverless_spark")
    assert not stream.publishable and stream.warnings and "infra" not in {f.kind for f in stream.files}
    with pytest.raises(job_bundle.BundleError):
        job_bundle.route(registered, adyen, "nonsense")


def test_root_and_custom_layout(settings):
    repo = DomainRepo(repo="a/b", root="data/prism", spec_path="{system}/specs/{object}.yaml",
                      job_path="{system}/jobs/{object}.json", infra_path="{system}/cfn/{object}.yaml")
    assert repo.path(repo.spec_path, DOMAIN, "adyen", OBJ) == "data/prism/adyen/specs/adyen_settlement_detail.yaml"
    assert repo.managed_dirs() == ["data/prism"]
    workflow = job_bundle.render_workflow(repo)
    assert 'find "data/prism" -name' in workflow and "branches: [main]" in workflow


def test_workflow_is_company_free_and_uses_oidc(registered):
    workflow = job_bundle.render_workflow(repo_of(registered))
    parsed = yaml.safe_load(workflow)
    assert parsed["permissions"] == {"id-token": "write", "contents": "read"}
    assert "vars.AWS_DEPLOY_ROLE_ARN" in workflow and "aws-access-key-id" not in workflow
    assert "arn:aws" not in workflow and "s3://" not in workflow.replace("s3://<bucket>/<prefix>", "")


# Publish -------------------------------------------------------------------------------------------------------

def test_preview_compares_with_base_branch(registered, fake):
    out = domain_publish.preview(registered, DOMAIN, OBJ)
    assert out["repo_error"] is None and out["publishable"] and not out["up_to_date"]
    assert {f["status"] for f in out["files"]} == {"new"}
    assert out["branch"] == "prism/finance_accounting/adyen/adyen_settlement_detail-v1"


def test_preview_without_token_still_renders(registered, monkeypatch):
    monkeypatch.delenv("PRISM_GITHUB_TOKEN", raising=False)
    out = domain_publish.preview(registered, DOMAIN, OBJ)
    assert "No GitHub token" in out["repo_error"] and {f["status"] for f in out["files"]} == {"unknown"}


def test_preview_needs_a_linked_repository(settings, fake):
    with pytest.raises(domain_publish.PublishError, match="Edit domain"):
        domain_publish.preview(settings, DOMAIN, OBJ)


def test_publish_goes_to_the_systems_link_or_the_picked_one(settings, fake):
    link(settings, {**REPO, "name": "main", "default": True},
         {"repo": "example-org/adyen-aws", "name": "adyen", "systems": ["adyen"]})
    assert domain_publish.preview(settings, DOMAIN, OBJ)["repo"]["repo"] == "example-org/adyen-aws"
    picked = domain_publish.preview(settings, DOMAIN, OBJ, repo_name="main")
    assert picked["repo"]["repo"] == REPO["repo"] and [lk["name"] for lk in picked["links"]] == ["main", "adyen"]
    entry = domain_publish.open_pull_request(settings, DOMAIN, OBJ, repo_name="main")["publish"]
    assert entry["link"] == "main" and entry["repo"] == REPO["repo"]


def test_open_pull_request_then_status_through_merge_and_deploy(registered, fake):
    out = domain_publish.open_pull_request(registered, DOMAIN, OBJ)
    entry = out["publish"]
    assert entry["number"] == 1 and entry["version"] == 1 and entry["repo"] == REPO["repo"]
    assert entry["files"] == [".github/workflows/prism-deploy.yml",
                              "prism/generated/cloudformation/adyen/adyen_settlement_detail.yaml",
                              "prism/generated/jobs/adyen/adyen_settlement_detail.json", "prism/prism.lock",
                              "prism/specs/adyen/adyen_settlement_detail.yaml"]
    pull = fake.pulls[0]
    assert pull["base"]["ref"] == "main" and pull["title"].startswith("PRISM: publish")
    assert entry["digest"] in pull["body"] and "0.3.1" in pull["body"]
    assert out["status"]["latest"]["state"] == "open"

    fake.checks[pull["head"]["sha"]] = [{"name": "lint", "status": "completed", "conclusion": "success", "url": None}]
    assert domain_publish.status(registered, DOMAIN, OBJ)["latest"]["checks"]["state"] == "passed"

    fake.merge(1)
    fake.checks["m"] = [{"name": "deploy", "status": "in_progress", "conclusion": None, "url": None}]
    latest = domain_publish.status(registered, DOMAIN, OBJ)["latest"]
    assert latest["state"] == "merged" and latest["deploy"]["state"] == "running" and latest["checks"] is None
    fake.checks["m"][0].update(status="completed", conclusion="failure")
    assert domain_publish.status(registered, DOMAIN, OBJ)["latest"]["deploy"]["state"] == "failed"

    # Same version again: the repository has it, so there is nothing to publish.
    with pytest.raises(domain_publish.PublishError, match="nothing to publish"):
        domain_publish.open_pull_request(registered, DOMAIN, OBJ)
    assert domain_publish.preview(registered, DOMAIN, OBJ)["up_to_date"]


def test_second_publish_keeps_the_repos_own_workflow(registered, fake):
    fake.commits["c0"][".github/workflows/prism-deploy.yml"] = "# the domain team's own version\n"
    domain_publish.open_pull_request(registered, DOMAIN, OBJ)
    assert ".github/workflows/prism-deploy.yml" not in fake.calls[0][2]
    statuses = {f["path"]: f["status"] for f in domain_publish.preview(registered, DOMAIN, OBJ)["files"]}
    assert statuses[".github/workflows/prism-deploy.yml"] == "kept"


def test_open_pr_refuses_duplicate_open_pull(registered, fake):
    domain_publish.open_pull_request(registered, DOMAIN, OBJ)
    fake.branches["main"] = "c0"  # pretend main moved back, so files differ again
    with pytest.raises(domain_publish.PublishError, match="already open"):
        domain_publish.open_pull_request(registered, DOMAIN, OBJ)


def test_status_marks_newer_spec_versions(registered, fake):
    domain_publish.open_pull_request(registered, DOMAIN, OBJ)
    spec = catalog.load_object(registered, DOMAIN, OBJ)
    from prism.core import lifecycle

    lifecycle.publish_local(registered, spec.model_dump(mode="json"), spec, {"note": "test"})
    latest = domain_publish.status(registered, DOMAIN, OBJ)["latest"]
    assert latest["behind"] and latest["current_version"] == 2


def test_status_without_publishes(registered, fake):  # noqa: D103
    out = domain_publish.status(registered, DOMAIN, OBJ)
    assert out == {"configured": True, "repo": REPO["repo"], "history": [], "latest": None, "error": None}


# API -----------------------------------------------------------------------------------------------------------

def test_api_round_trip(settings, fake):
    client = TestClient(create_app(settings))
    domain = client.get(f"/api/domains/{DOMAIN}").json()
    saved = client.put(f"/api/domains/{DOMAIN}", json={"owner": domain["owner"], "repositories": [REPO]})
    assert saved.status_code == 200 and saved.json()["repositories"][0]["repo"] == REPO["repo"]
    bad = client.put(f"/api/domains/{DOMAIN}", json={"owner": domain["owner"], "repositories": [{"repo": "x"}]})
    assert bad.status_code == 422
    overview = client.get("/api/settings/domain-repos").json()
    assert any(d["domain"] == DOMAIN and d["repositories"] for d in overview["domains"])
    assert client.post("/api/settings/domain-repos/test", json={"values": REPO}).json()["ok"]
    preview = client.get(f"/api/objects/{DOMAIN}/{OBJ}/domain-repo/preview").json()
    assert preview["adapter"] == "glue_spark" and len(preview["files"]) == 5
    opened = client.post(f"/api/objects/{DOMAIN}/{OBJ}/domain-repo/publish", json={})
    assert opened.status_code == 200 and opened.json()["publish"]["number"] == 1
    again = client.post(f"/api/objects/{DOMAIN}/{OBJ}/domain-repo/publish", json={})
    assert again.status_code == 409
    status = client.get(f"/api/objects/{DOMAIN}/{OBJ}/domain-repo/status").json()
    assert status["latest"]["state"] == "open"
    assert client.get(f"/api/objects/{DOMAIN}/nope/domain-repo/status").status_code == 404


# Real client over a fake transport ---------------------------------------------------------------------------

class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_github_client_requests(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url, req.get_header("Authorization"),
                     json.loads(req.data) if req.data else None))
        if req.full_url.endswith("/git/commits/base"):
            return _Resp(json.dumps({"tree": {"sha": "t0"}}).encode())
        if req.full_url.endswith("/git/trees"):
            return _Resp(json.dumps({"sha": "t1"}).encode())
        return _Resp(json.dumps({"sha": "c1"}).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    gh = GitHubClient("secret-token", "https://ghe.example/api/v3/")
    assert gh.commit_files("o/r", "base", {"b.txt": "b", "a.txt": "a"}, "msg") == "c1"
    assert [s[0] for s in seen] == ["GET", "POST", "POST"]
    assert seen[1][1] == "https://ghe.example/api/v3/repos/o/r/git/trees"
    assert [e["path"] for e in seen[1][3]["tree"]] == ["a.txt", "b.txt"] and seen[1][3]["base_tree"] == "t0"
    assert seen[2][3] == {"message": "msg", "tree": "t1", "parents": ["base"]}
    assert seen[0][2] == "Bearer secret-token"


def test_github_client_errors_never_echo_the_token(monkeypatch):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {},
                                     io.BytesIO(b'{"message": "Resource not accessible: workflow scope"}'))

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    gh = GitHubClient("secret-token")
    with pytest.raises(GitHubError) as exc:
        gh.get_repo("o/r")
    assert exc.value.status == 403 and "Workflows permission" in str(exc.value)
    assert "secret-token" not in str(exc.value)


def test_blob_sha_matches_git():
    assert blob_sha("hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


@pytest.mark.parametrize("given", ["https://github.com/example-org/fin-aws", "https://ghe.example/example-org/fin-aws.git",
                                   "git@github.com:example-org/fin-aws.git", "example-org/fin-aws"])
def test_repository_url_is_kept_as_owner_name(given):
    assert DomainRepo(repo=given).repo == "example-org/fin-aws"
