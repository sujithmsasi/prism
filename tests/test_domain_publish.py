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

    def __init__(self, files=None, branches=("main",), empty=False, writable=True, scopes=None):
        self.scopes = scopes
        self.commits = {} if empty else {"c0": dict(files or {"README.md": "# domain repo\n"})}
        self.branches = {} if empty else {b: "c0" for b in branches}
        self.pulls = []
        self.checks = {}
        self.calls = []
        self.writable = writable

    def lacks_workflow_scope(self):
        return self.scopes is not None and "workflow" not in self.scopes

    def _empty(self):
        if not self.commits:
            raise GitHubError("GitHub returned 409: Git Repository is empty.", 409, "Git Repository is empty.")

    def list_branches(self, repo, limit=1):
        return list(self.branches)[:limit]

    def probe_write(self, repo):
        self._empty()
        if not self.writable:
            raise GitHubError("GitHub refused to write to o/r (404 on POST /repos/o/r/git/blobs)", 404)
        self.calls.append(("probe",))

    def create_first_commit(self, repo, branch, path, content, message):
        self.commits["c0"] = {path: content}
        self.branches[branch] = "c0"
        self.calls.append(("first", branch, path, message))
        return "c0"

    def get_repo(self, repo):
        return {"full_name": repo, "default_branch": "main", "permissions": {"push": True}}

    def branch_sha(self, repo, branch):
        self._empty()
        if branch not in self.branches:
            raise GitHubError("Not found on GitHub (404)", 404)
        return self.branches[branch]

    def branch_exists(self, repo, branch):
        return branch in self.branches

    def tree(self, repo, sha):
        return {p: blob_sha(c) for p, c in self.commits[sha].items()}

    def blob_text(self, repo, sha):
        for files in self.commits.values():
            for content in files.values():
                if blob_sha(content) == sha:
                    return content
        raise GitHubError("Not found on GitHub (404)", 404)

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
    assert view["token"] == {"env_var": "PRISM_GITHUB_TOKEN", "set": True, "last4": "wxyz", "source": ".env",
                             "file_last4": None}
    assert "github_pat_" not in json.dumps(view)
    assert "PRISM_GITHUB_TOKEN=github_pat_" in (settings.root / ".env").read_text()
    with pytest.raises(domain_repos.RegistryError):
        domain_repos.set_token(settings, "bad token with spaces")
    assert domain_repos.set_token(settings, None)["token"]["set"] is False


def test_connection_steps(settings, fake):
    result = domain_repos.test_connection(settings, REPO)
    assert result["ok"] and [s["name"] for s in result["steps"]] == ["token", "repository", "branch", "write"]
    assert ("probe",) in fake.calls
    missing = domain_repos.test_connection(settings, {**REPO, "base_branch": "develop"})
    assert not missing["ok"] and "develop not found" in missing["message"]
    bad = domain_repos.test_connection(settings, {"repo": "nope"})
    assert not bad["ok"] and bad["steps"][0]["name"] == "config"


def test_connection_checks_the_token_can_write(settings, monkeypatch):
    # The repository's permissions say push (the person's role) yet the token is refused a write (D89).
    gh = FakeGitHub(writable=False)
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    result = domain_repos.test_connection(settings, REPO)
    assert not result["ok"] and result["steps"][-1]["name"] == "write" and "refused to write" in result["message"]


def test_connection_says_an_empty_repository_is_empty(settings, monkeypatch):
    gh = FakeGitHub(empty=True)
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    result = domain_repos.test_connection(settings, REPO)
    assert not result["ok"] and result["steps"][-1]["name"] == "branch" and "is empty" in result["message"]


def test_connection_names_the_missing_workflow_scope(settings, monkeypatch):
    # A classic token with repo but not workflow, and Publish adds the checks workflow (D89).
    gh = FakeGitHub(scopes={"repo", "admin:org"})
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    result = domain_repos.test_connection(settings, REPO)
    assert not result["ok"] and result["steps"][-1]["name"] == "workflow"
    assert "lacks the workflow scope" in result["message"] and "admin:org, repo" in result["message"]
    assert "prism-checks.yml" in result["message"]
    # No warning once the repository has the workflow, or with the scope, or for a fine-grained token.
    gh.commits["c0"][".github/workflows/prism-checks.yml"] = "name: x\n"
    assert domain_repos.test_connection(settings, REPO)["ok"]
    assert domain_repos.test_connection(settings, {**REPO, "include_checks": False})["ok"]
    gh.scopes = None
    assert domain_repos.test_connection(settings, REPO)["ok"]


def test_preview_warns_when_the_commit_needs_the_workflow_scope(registered, monkeypatch):
    gh = FakeGitHub(scopes={"repo"})
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    preview = domain_publish.preview(registered, DOMAIN, OBJ)
    assert "lacks the workflow scope" in preview["token_warning"]
    gh.scopes = {"repo", "workflow"}
    assert domain_publish.preview(registered, DOMAIN, OBJ)["token_warning"] is None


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
                     "buildspec": "prism/deploy/buildspec.yml",
                     "parameters": "prism/deploy/parameters.json",
                     "check_script": "prism/ci/prism_check.py",
                     "checks": ".github/workflows/prism-checks.yml"}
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
    assert job["Role"] == {"Ref": "JobRoleArn"} and job["GlueVersion"] == "6.1"  # new links default to 6.1 (D135)
    assert "lumen/0.3.1/glue/lumen-0.3.1-py3-none-any.whl" in job["DefaultArguments"]["--additional-python-modules"]["Fn::Sub"]
    assert job["DefaultArguments"]["--job_config_uri"] == {
        "Fn::Sub": "${DomainArtifactUri}/prism/generated/jobs/adyen/adyen_settlement_detail.json"}
    # Every template takes the same parameters, so one parameter file deploys every stack (D87).
    assert list(template["Parameters"]) == job_bundle.PARAMETER_NAMES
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


def test_open_pull_request_then_status_through_merge_and_deploy(settings, fake):
    link(settings, {**REPO, "deploy": "github_actions", "include_checks": False})
    registered = settings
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


def test_second_publish_keeps_the_repos_own_deploy_files(registered, fake):
    fake.commits["c0"]["prism/deploy/parameters.json"] = '{"Parameters": {"Environment": "preprod"}}\n'
    domain_publish.open_pull_request(registered, DOMAIN, OBJ)
    assert "prism/deploy/parameters.json" not in fake.calls[0][2]
    statuses = {f["path"]: f["status"] for f in domain_publish.preview(registered, DOMAIN, OBJ)["files"]}
    assert statuses["prism/deploy/parameters.json"] == "kept"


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
    assert preview["adapter"] == "glue_spark" and len(preview["files"]) == 8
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


def test_github_client_reads_a_blob(monkeypatch):
    import base64

    seen = []

    def fake_urlopen(req, timeout):
        seen.append(req.full_url)
        body = {"content": base64.b64encode('{"a": "é"}'.encode()).decode(), "encoding": "base64"}
        return _Resp(json.dumps(body).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert GitHubClient("secret-token").blob_text("o/r", "abc") == '{"a": "é"}'
    assert seen == ["https://api.github.com/repos/o/r/git/blobs/abc"]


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


def _refuse_with(status, body, headers=None):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, status, "x", headers or {}, io.BytesIO(json.dumps(body).encode()))
    return refuse


def test_write_refused_with_404_says_the_token_cannot_write(monkeypatch):
    # The case from the Publish dialog: reads work, POST git/trees answers 404 (D89).
    monkeypatch.setattr("urllib.request.urlopen", _refuse_with(
        404, {"message": "Not Found"}, {"X-Accepted-GitHub-Permissions": "contents=write"}))
    gh = GitHubClient("secret-token")
    with pytest.raises(GitHubError) as exc:
        gh.commit_files("o/fin", "base", {"a.txt": "a"}, "msg")  # the first GET is refused too, so call POST directly
    assert "Not found on GitHub (404)" in str(exc.value)  # a refused read keeps the read message
    with pytest.raises(GitHubError) as exc:
        gh.create_branch("o/fin", "b", "sha")
    text = str(exc.value)
    assert "cannot write to it" in text and "Contents and Pull requests" in text and "contents=write" in text


def test_tree_404_with_a_workflow_file_names_the_workflow_scope(monkeypatch):
    class Headers(dict):
        def get(self, k, d=None):
            return super().get(k, d)

    def fake_urlopen(req, timeout):
        if req.get_method() == "GET":
            resp = _Resp(json.dumps({"tree": {"sha": "t0"}}).encode())
            resp.headers = Headers({"X-OAuth-Scopes": "repo, write:packages"})
            return resp
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", Headers({"X-OAuth-Scopes": "repo, write:packages"}),
                                     io.BytesIO(b'{"message": "Not Found"}'))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    gh = GitHubClient("secret-token")
    with pytest.raises(GitHubError) as exc:
        gh.commit_files("o/fin", "base", {"prism/x.yaml": "a", ".github/workflows/prism-checks.yml": "b"}, "msg")
    text = str(exc.value)
    assert gh.scopes == {"repo", "write:packages"} and gh.lacks_workflow_scope()
    assert "lacks the workflow scope (its scopes: repo, write:packages)" in text and "prism-checks.yml" in text


def test_empty_repository_409_is_recognised(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", _refuse_with(409, {"message": "Git Repository is empty."}))
    gh = GitHubClient("secret-token")
    with pytest.raises(GitHubError) as exc:
        gh.branch_sha("o/fin", "main")
    assert exc.value.empty_repo and "o/fin is empty" in str(exc.value)


def test_first_commit_goes_through_the_contents_api(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url, json.loads(req.data) if req.data else None))
        if req.get_method() == "GET":
            return _Resp(json.dumps({"default_branch": "main"}).encode())
        if req.get_method() == "PUT":
            return _Resp(json.dumps({"commit": {"sha": "c1"}}).encode())
        return _Resp(b"{}")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    gh = GitHubClient("secret-token")
    assert gh.create_first_commit("o/fin", "develop", "README.md", "# fin\n", "Start") == "c1"
    assert seen[1][0] == "PUT" and seen[1][1].endswith("/repos/o/fin/contents/README.md")
    assert seen[1][2]["message"] == "Start" and "branch" not in seen[1][2]
    assert seen[2][0] == "POST" and seen[2][2] == {"ref": "refs/heads/develop", "sha": "c1"}  # base differs


def test_empty_repository_preview_initialize_then_publish(registered, monkeypatch):
    gh = FakeGitHub(empty=True)
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    preview = domain_publish.preview(registered, DOMAIN, OBJ)
    assert preview["repo_empty"] and "is empty" in preview["repo_error"] and "Create first commit" in preview["repo_error"]
    with pytest.raises(domain_publish.PublishError, match="is empty"):
        domain_publish.open_pull_request(registered, DOMAIN, OBJ)
    out = domain_publish.initialize_repo(registered, DOMAIN, OBJ)
    assert out == {"commit": "c0", "repo": REPO["repo"], "branch": "main"}
    assert "PRISM publishes jobs here" in gh.commits["c0"]["README.md"]
    assert not domain_publish.preview(registered, DOMAIN, OBJ)["repo_empty"]
    with pytest.raises(domain_publish.PublishError, match="already has commits"):
        domain_publish.initialize_repo(registered, DOMAIN, OBJ)
    assert domain_publish.open_pull_request(registered, DOMAIN, OBJ)["publish"]["number"] == 1


def test_missing_base_branch_names_the_branches(registered, monkeypatch):
    gh = FakeGitHub(branches=("trunk",))
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    preview = domain_publish.preview(registered, DOMAIN, OBJ)
    assert not preview["repo_empty"] and "Branch main not found" in preview["repo_error"] and "trunk" in preview["repo_error"]


def test_initialize_endpoint(registered, monkeypatch, tmp_path):
    gh = FakeGitHub(empty=True)
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    client = TestClient(create_app(registered, web_dist=tmp_path / "no-dist"))
    res = client.post(f"/api/objects/{DOMAIN}/{OBJ}/domain-repo/initialize", json={})
    assert res.status_code == 200 and res.json()["branch"] == "main"
    again = client.post(f"/api/objects/{DOMAIN}/{OBJ}/domain-repo/initialize", json={})
    assert again.status_code == 409 and again.json()["request_id"] == again.headers["X-Request-ID"]


def test_blob_sha_matches_git():
    assert blob_sha("hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


@pytest.mark.parametrize("given", ["https://github.com/example-org/fin-aws", "https://ghe.example/example-org/fin-aws.git",
                                   "git@github.com:example-org/fin-aws.git", "example-org/fin-aws"])
def test_repository_url_is_kept_as_owner_name(given):
    assert DomainRepo(repo=given).repo == "example-org/fin-aws"


# Deploy modes and pull request checks (D87) ---------------------------------------------------------------------

def _bundle(settings, **link_values):
    link(settings, {**REPO, **link_values})
    spec = catalog.load_object(settings, DOMAIN, OBJ)
    return job_bundle.render(settings, spec, repo_of(settings))


def _file(bundle, kind):
    return next(f for f in bundle.files if f.kind == kind)


def test_deploy_mode_defaults_to_codepipeline_and_picks_the_deploy_files(settings):
    pipeline = _bundle(settings)
    assert repo_of(settings).deploy == "codepipeline"
    kinds = {f.kind: f.bootstrap for f in pipeline.files}
    assert kinds["buildspec"] and kinds["parameters"] and "workflow" not in kinds
    assert kinds["checks"] and not kinds["check_script"]  # the script is kept current; the workflow is the repo's
    actions = _bundle(settings, deploy="github_actions")
    assert {"workflow", "checks"} <= {f.kind for f in actions.files} and "buildspec" not in {f.kind for f in actions.files}
    bare = _bundle(settings, include_workflow=False, include_checks=False)
    assert {f.kind for f in bare.files} == {"spec", "job", "infra", "lock"}
    with pytest.raises(domain_ops.DomainError):
        link(settings, {**REPO, "deploy": "jenkins"})


def test_parameter_file_is_a_template_configuration_for_every_stack(settings):
    params = json.loads(_file(_bundle(settings), "parameters").content)
    assert set(params) == {"Parameters", "Tags"}  # CodePipeline accepts only these (and StackPolicy)
    assert list(params["Parameters"]) == job_bundle.PARAMETER_NAMES
    assert params["Parameters"]["Environment"] == "dev" and params["Parameters"]["JobRoleArn"] == ""


def test_buildspec_deploys_every_job_from_the_parameter_file(settings, tmp_path):
    text = _file(_bundle(settings), "buildspec").content
    spec = yaml.safe_load(text)
    assert spec["version"] == 0.2 and spec["env"]["shell"] == "bash"
    assert spec["env"]["variables"]["PRISM_PARAMETERS_FILE"] == "prism/deploy/parameters.json"
    script = spec["phases"]["build"]["commands"][0]
    assert 'find "prism/generated/jobs" -name' in script and 'in prism-job/v1|prism-run-group/v1|prism-model/v1)' in script
    assert '"\\(.key)=\\(.value)"' in script and 'aws s3 sync "prism/specs"' in script
    assert "for k in JobRoleArn DomainArtifactUri WarehouseUri" in script
    assert "arn:aws" not in text and "s3://" not in text
    path = tmp_path / "build.sh"
    path.write_text(script)
    import shutil
    import subprocess

    if shutil.which("bash"):
        assert subprocess.run(["bash", "-n", str(path)], capture_output=True).returncode == 0


def test_buildspec_runs_against_a_fake_aws(settings, tmp_path):
    """Run the buildspec's script for real, with aws replaced by a recorder: one deploy per job config."""
    import shutil
    import subprocess

    if not (shutil.which("bash") and shutil.which("jq")):
        pytest.skip("needs bash and jq")
    bundle = _bundle(settings)
    for f in bundle.files:
        target = tmp_path / "repo" / f.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8", newline="\n")  # as GitHub stores it, on Windows too
    params = tmp_path / "repo" / "prism/deploy/parameters.json"
    values = json.loads(params.read_text())
    values["Parameters"].update(Environment="preprod", JobRoleArn="role", DomainArtifactUri="uri", WarehouseUri="wh")
    params.write_text(json.dumps(values))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "aws").write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$AWS_LOG"\n')
    (bin_dir / "aws").chmod(0o755)
    script = yaml.safe_load(_file(bundle, "buildspec").content)["phases"]["build"]["commands"][0]
    log = tmp_path / "aws.log"
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "AWS_LOG": str(log),
           "PRISM_PARAMETERS_FILE": "prism/deploy/parameters.json"}
    proc = subprocess.run(["bash", "-c", script], cwd=tmp_path / "repo", env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    calls = log.read_text().splitlines()
    assert calls[0].startswith("s3 sync prism/specs uri/prism/specs")
    deploy = [c for c in calls if c.startswith("cloudformation deploy")]
    assert len(deploy) == 1
    assert "--stack-name preprod-prism-finance-accounting-adyen-adyen-settlement-detail" in deploy[0]
    assert "JobRoleArn=role" in deploy[0] and "LumenImageUri" not in deploy[0]  # empty values keep the default
    assert "--tags managed-by=prism" in deploy[0]
    # A missing value stops the build before anything is deployed.
    values["Parameters"]["WarehouseUri"] = ""
    params.write_text(json.dumps(values))
    log.unlink()
    proc = subprocess.run(["bash", "-c", script], cwd=tmp_path / "repo", env=env, capture_output=True, text=True)
    assert proc.returncode != 0 and "Set WarehouseUri" in proc.stdout and not log.exists()


def test_checks_workflow_has_no_aws_access(settings):
    text = _file(_bundle(settings), "checks").content
    flow = yaml.safe_load(text)
    assert flow["permissions"] == {"contents": "read"} and "id-token" not in text
    assert flow[True]["pull_request"]["paths"] == ["prism/**", ".github/workflows/prism-checks.yml"]
    steps = flow["jobs"]["check"]["steps"]
    run = next(s["run"] for s in steps if s.get("name") == "Run the PRISM checks")
    assert '"prism/ci/prism_check.py"' in run and '--jobs "prism/generated/jobs"' in run
    assert "--index-url" in text and "--extra-index-url" not in text  # LUMEN only from the organisation's index
    assert "configure-aws-credentials" not in text


def test_codepipeline_publish_body_and_status(registered, fake):
    entry = domain_publish.open_pull_request(registered, DOMAIN, OBJ)["publish"]
    assert entry["deploy_mode"] == "codepipeline"
    assert "prism/deploy/buildspec.yml" in entry["files"] and "prism/ci/prism_check.py" in entry["files"]
    body = fake.pulls[0]["body"]
    assert "CodePipeline on `main`" in body and "Create or update a stack" in body
    assert "SourceArtifact::prism/generated/cloudformation/adyen/adyen_settlement_detail.yaml" in body
    assert "SourceArtifact::prism/deploy/parameters.json" in body
    fake.merge(1)
    fake.checks["m"] = [{"name": "unrelated", "status": "completed", "conclusion": "failure", "url": None}]
    latest = domain_publish.status(registered, DOMAIN, OBJ)["latest"]
    assert latest["deploy"] == {"state": "external", "runs": [], "via": "codepipeline"}


def _write_repo(bundle, root):
    for f in bundle.files:
        target = root / f.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8", newline="\n")  # as GitHub stores it, on Windows too


def _run_checks(repo_dir, tmp_path, extra_path=None):
    import os
    import subprocess
    import sys

    env = {**os.environ, "PYTHONPATH": str(extra_path) if extra_path else ""}
    env.pop("GITHUB_STEP_SUMMARY", None)
    evidence = tmp_path / "evidence.jsonl"
    proc = subprocess.run([sys.executable, "prism/ci/prism_check.py", "--root", "prism", "--jobs",
                           "prism/generated/jobs", "--lock", "prism/prism.lock", "--evidence", str(evidence)],
                          cwd=repo_dir, env=env, capture_output=True, text=True)
    events = [json.loads(line) for line in evidence.read_text().splitlines()]
    return proc, {e["check"]["name"]: e for e in events}


def test_check_script_says_when_only_line_endings_differ(settings, tmp_path):
    """A Windows checkout with CRLF line endings changes the spec's bytes; the digest still fails (LUMEN checks
    the same bytes), but the reason says it is the line endings, not an edit."""
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings), repo_dir)
    spec = repo_dir / "prism/specs/adyen/adyen_settlement_detail.yaml"
    spec.write_bytes(spec.read_bytes().replace(b"\n", b"\r\n"))
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1
    reason = events["spec_digest"]["check"]["reason"]
    assert "CRLF" in reason and "edited outside PRISM" not in reason


def test_check_script_passes_on_a_published_bundle_and_writes_iris_evidence(settings, tmp_path):
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in ("spec_digest", "lumen_pin", "template_matches_job"):
        assert events[name]["check"]["state"] == "passed"
    assert events["cfn_lint"]["check"]["state"] in ("passed", "not_applicable")
    assert events["data_tests"]["check"]["state"] == "not_applicable"
    event = events["spec_digest"]
    assert event["schema"] == "iris-evidence/v1" and event["event_type"] == "check.result"
    assert event["subject"]["digest"].startswith("sha256:") and event["subject"]["object"] == OBJ
    assert "## PRISM checks" in proc.stdout


def test_check_script_fails_on_hand_edits_and_a_moved_lock(settings, tmp_path):
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings), repo_dir)
    spec = repo_dir / "prism/specs/adyen/adyen_settlement_detail.yaml"
    spec.write_text(spec.read_text() + "# edited by hand\n")
    lock = repo_dir / "prism/prism.lock"
    lock.write_text(json.dumps({"contract": "prism-lock/v1", "lumen": {"version": "0.4.0"}}))
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1
    assert events["spec_digest"]["check"]["state"] == "failed"
    assert "edited outside PRISM" in events["spec_digest"]["check"]["actual"]["problems"][0]
    assert events["lumen_pin"]["check"]["state"] == "failed"
    assert events["template_matches_job"]["check"]["state"] == "passed"


def test_check_script_runs_lumen_data_tests_on_fixtures(settings, tmp_path):
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings), repo_dir)
    fixtures = repo_dir / "prism/fixtures/adyen/adyen_settlement_detail"
    fixtures.mkdir(parents=True)
    (fixtures / "settlement.csv").write_text("a,b\n1,2\n")
    proc, events = _run_checks(repo_dir, tmp_path)
    assert events["data_tests"]["check"]["state"] == "deferred"  # LUMEN is not installed here
    assert "0.3.1" in events["data_tests"]["check"]["reason"]

    fake_lumen = tmp_path / "site" / "lumen"
    fake_lumen.mkdir(parents=True)
    (fake_lumen / "__init__.py").write_text("")
    (fake_lumen / "check.py").write_text(
        "import json, sys\n"
        "args = sys.argv[1:]\n"
        "assert '--fixtures' in args and '--job-config' in args and '--spec' in args\n"
        "print(json.dumps({'tests': [{'name': 'key_not_null', 'state': 'passed'},\n"
        "                            {'name': 'row_count', 'state': 'failed', 'expected': 2, 'actual': 1}]}))\n"
        "sys.exit(1)\n")
    proc, events = _run_checks(repo_dir, tmp_path, extra_path=tmp_path / "site")
    assert proc.returncode == 1
    assert events["data_tests.key_not_null"]["check"]["state"] == "passed"
    assert events["data_tests.row_count"]["check"]["actual"] == 1


def test_custom_root_reaches_the_buildspec_and_checks(settings):
    repo = DomainRepo(repo="a/b", root="data/prism", job_path="{system}/jobs/{object}.json")
    assert repo.jobs_root() == "data/prism" and repo.buildspec_path() == "data/prism/deploy/buildspec.yml"
    assert 'find "data/prism" -name' in job_bundle.render_buildspec(repo)
    flow = yaml.safe_load(job_bundle.render_checks_workflow(repo))
    assert flow[True]["pull_request"]["paths"] == ["data/prism/**", ".github/workflows/prism-checks.yml"]
    top = DomainRepo(repo="a/b", root="")
    assert top.jobs_root() == "generated/jobs" and top.parameters_path() == "deploy/parameters.json"
    assert yaml.safe_load(job_bundle.render_checks_workflow(top))[True]["pull_request"]["paths"] == ["**"]
