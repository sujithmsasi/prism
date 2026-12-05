"""Publish to domain repo (D86): open a pull request with an object's spec, job config and template.

PRISM never deploys or runs anything in AWS. It renders the bundle (job_bundle), compares it with the domain
repository's base branch, and opens a pull request on a new branch. The domain repository's own review, merge and
deploy (an AWS CodePipeline or a GitHub Actions workflow, D87) take it from there. PRISM keeps a record of each pull request it opened under
warehouse/_prism/domain_publish/<domain>/<object>.json and reads its state back from GitHub for the object page.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from prism.core import catalog, domain_repos, job_bundle, lifecycle
from prism.core.config import Settings
from prism.core.github_client import GitHubError, blob_sha, workflow_refusal
from prism.core.repo_link import DomainRepo, DomainRepository

_lock = threading.Lock()
_log = logging.getLogger("prism.publish")


class PublishError(ValueError):
    """Publish to domain repo is not possible as asked; the message is safe to show."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _record_path(settings: Settings, domain: str, obj: str) -> Path:
    return settings.warehouse / "_prism" / "domain_publish" / domain / f"{obj}.json"


def records(settings: Settings, domain: str, obj: str) -> list[dict[str, Any]]:
    path = _record_path(settings, domain, obj)
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("publishes", [])


def _append(settings: Settings, domain: str, obj: str, entry: dict[str, Any]) -> None:
    with _lock:
        path = _record_path(settings, domain, obj)
        path.parent.mkdir(parents=True, exist_ok=True)
        items = records(settings, domain, obj) + [entry]
        path.write_text(json.dumps({"publishes": items}, indent=2), encoding="utf-8")


def _repo_for(settings: Settings, domain: str, system: str, name: str | None) -> DomainRepository:
    domain_spec = catalog.load_domain(settings, domain)
    if not domain_spec.repositories:
        raise PublishError(f"{domain} links no repository yet: add one with Edit domain on the domain page")
    repo = domain_spec.repository_for(system, name)
    if repo is None:
        raise PublishError(f"{domain} has no repository link named {name!r}")
    return repo


def _bundle(settings: Settings, domain: str, obj: str, adapter: str | None, repo_name: str | None = None):
    spec = catalog.load_object(settings, domain, obj)
    repo = _repo_for(settings, domain, spec.source.system, repo_name)
    try:
        bundle = job_bundle.render(settings, spec, repo, adapter=adapter or None,
                                   picked_by=lifecycle.approver_name())
    except job_bundle.BundleError as exc:
        raise PublishError(str(exc)) from exc
    return spec, repo, bundle


def _workflow_warning(gh, repo: str, paths: list[str]) -> str | None:
    """Says before Publish that GitHub will refuse the commit: it adds a workflow file and the classic token has no
    workflow scope (D89). Unknown scopes (a fine-grained token) give no warning."""
    workflows = sorted(p for p in paths if p.startswith(".github/workflows/"))
    if not workflows or gh is None or not getattr(gh, "lacks_workflow_scope", lambda: False)():
        return None
    return workflow_refusal(repo, workflows, gh.scopes)


class RepoEmpty(GitHubError):
    """The repository has no commits, so it has no base branch yet (D89)."""


def _base_sha(gh, repo: DomainRepo) -> str:
    """The base branch's head commit. An empty repository and a missing branch each get a message of their own,
    because GitHub answers both with a bare 404 or 409."""
    try:
        return gh.branch_sha(repo.repo, repo.base_branch)
    except GitHubError as exc:
        if exc.status not in (404, 409):
            raise
        try:
            branches = gh.list_branches(repo.repo, 5)
        except GitHubError as again:
            if again.empty_repo or exc.empty_repo:
                branches = []
            else:
                raise exc from None
        if not branches:
            _log.info("%s has no commits yet (GitHub: %s)", repo.repo, exc.github_message or exc)
            raise RepoEmpty(
                f"{repo.repo} is empty: it has no commits yet, so there is no {repo.base_branch} branch to open a "
                f"pull request into. Use Create first commit (it adds a README.md to {repo.base_branch}), or push "
                f"any commit to it", 409, "Git Repository is empty.") from None
        raise GitHubError(
            f"Branch {repo.base_branch} not found in {repo.repo} (it has {', '.join(branches)}). Change the base "
            f"branch on the domain's repository link with Edit domain", 404) from None


def branch_name(repo: DomainRepo, bundle: job_bundle.Bundle) -> str:
    return f"{repo.branch_prefix}{bundle.domain}/{bundle.system}/{bundle.object}-v{bundle.version}"


def _compare(bundle: job_bundle.Bundle, tree: dict[str, str] | None) -> list[dict[str, Any]]:
    """Each file with its status against the base branch: new, changed, unchanged, or unknown (no repo read)."""
    out = []
    for f in bundle.files:
        if tree is None:
            status = "unknown"
        elif f.path not in tree:
            status = "new"
        elif f.bootstrap:
            status = "kept"  # the repository already has its own copy; PRISM leaves it alone
        else:
            status = "unchanged" if tree[f.path] == blob_sha(f.content) else "changed"
        out.append({**f.as_dict(), "status": status})
    return out


def preview(settings: Settings, domain: str, obj: str, adapter: str | None = None,
            repo_name: str | None = None) -> dict[str, Any]:
    """What Publish to domain repo would write, compared with the base branch when GitHub is reachable."""
    spec, repo, bundle = _bundle(settings, domain, obj, adapter, repo_name)
    tree, repo_error, repo_empty, gh = None, None, False, None
    try:
        gh = domain_repos.client(settings)
        tree = gh.tree(repo.repo, _base_sha(gh, repo))
    except GitHubError as exc:
        repo_error, repo_empty = str(exc), isinstance(exc, RepoEmpty)
        _log.warning("Publish preview for %s.%s could not read %s: %s", domain, obj, repo.repo, exc,
                     exc_info=not repo_empty)
    files = _compare(bundle, tree)
    writes = [f for f in files if f["status"] in ("new", "changed", "unknown")]
    token_warning = _workflow_warning(gh, repo.repo, [f["path"] for f in writes])
    latest = records(settings, domain, obj)
    return {
        "domain": domain, "object": obj, "system": bundle.system, "version": bundle.version,
        "digest": bundle.digest, "adapter": bundle.adapter, "reason": bundle.reason,
        "adapters": [{"value": k, "label": v["label"], "publishable": v["iac"]} for k, v in job_bundle.ADAPTERS.items()],
        "lumen_version": bundle.lumen_version, "repo": repo.model_dump(), "branch": branch_name(repo, bundle),
        "links": [{"name": r.name, "repo": r.repo, "default": r.default, "systems": r.systems}
                  for r in catalog.load_domain(settings, domain).repositories],
        "files": files, "warnings": bundle.warnings, "repo_error": repo_error, "repo_empty": repo_empty,
        "token_warning": token_warning,
        "publishable": bundle.publishable and not repo_empty and (tree is None or bool(writes)),
        "up_to_date": tree is not None and not writes,
        "last": latest[-1] if latest else None,
    }


def pr_body(bundle: job_bundle.Bundle, repo: DomainRepo, files: list[dict[str, Any]],
            published_by: str, approved_by: str | None, change: dict[str, Any] | None) -> str:
    rows = "\n".join(f"| `{f['path']}` | {f['kind']} | {f['status']} |" for f in files if f["status"] != "kept")
    change_text = (change or {}).get("kind") or "new"
    return f"""Published from PRISM: **{bundle.domain}.{bundle.system}.{bundle.object}**, spec version {bundle.version}.

| | |
| --- | --- |
| Change | {change_text} |
| Approved in PRISM by | {approved_by or "the repository baseline"} |
| Published to this repository by | {published_by} |
| Spec digest | `{bundle.digest}` |
| LUMEN release | `{repo.lumen_version}` |
| Engine | `{bundle.adapter}`: {bundle.reason} |
| Infrastructure | {repo.iac} |

| File | Kind | Status |
| --- | --- | --- |
{rows}

{_deploy_text(bundle, repo)}

LUMEN checks the spec digest before it runs, so the spec that runs is the one approved here.

Generated files: do not edit them in this repository. Change the spec in PRISM and publish again.
"""


def _deploy_text(bundle: job_bundle.Bundle, repo: DomainRepo) -> str:
    checks = (" The PRISM checks on this pull request compare the spec, job config, template and `prism.lock`, "
              "lint the template and run the spec's data tests with the pinned LUMEN release."
              if repo.include_checks else "")
    if repo.deploy == "github_actions":
        return ("After merge, the deploy workflow (GitHub Actions) uploads the spec and job config and deploys the "
                "stack." + checks)
    action = job_bundle.codepipeline_action(bundle, repo)
    return f"""After merge, the CodePipeline on `{repo.base_branch}` deploys it: its CodeBuild step
(`{repo.buildspec_path()}`) uploads the spec and job config and deploys one stack per job config.{checks}

If the pipeline deploys one stack per CloudFormation action instead, add an action for this object:

| CloudFormation deploy action | |
| --- | --- |
| Action mode | Create or update a stack |
| Stack name | `{action['stack']}` |
| Template | `{action['template']}` |
| Template configuration | `{action['template_configuration']}` |
| Capabilities | none (the template creates no IAM resources) |"""


def open_pull_request(settings: Settings, domain: str, obj: str, adapter: str | None = None,
                      repo_name: str | None = None) -> dict[str, Any]:
    spec, repo, bundle = _bundle(settings, domain, obj, adapter, repo_name)
    if not bundle.publishable:
        raise PublishError(" ".join(bundle.warnings) or f"{bundle.adapter} cannot be published yet")
    try:
        gh = domain_repos.client(settings)
        _log.info("Publishing %s.%s v%s to %s (%s) with %s", domain, obj, bundle.version, repo.repo,
                  repo.base_branch, bundle.adapter)
        base_sha = _base_sha(gh, repo)
        files = _compare(bundle, gh.tree(repo.repo, base_sha))
        writes = {f["path"]: f["content"] for f in files if f["status"] in ("new", "changed")}
        if not writes:
            raise PublishError(f"{repo.repo} already has version {bundle.version} of {obj}; nothing to publish")
        branch = branch_name(repo, bundle)
        existing = gh.find_pull(repo.repo, branch)
        if existing:
            raise PublishError(f"Pull request #{existing['number']} for version {bundle.version} is already open: "
                               f"{existing.get('html_url')}")
        if gh.branch_exists(repo.repo, branch):
            branch = f"{branch}-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"
        published_by = lifecycle.approver_name()
        meta = job_bundle._version_meta(settings, spec)
        draft = next((d for d in lifecycle.list_drafts(settings, domain, obj)
                      if d.get("published_version") == bundle.version), None)
        message = (f"Publish {bundle.domain}.{bundle.system}.{bundle.object} v{bundle.version} from PRISM\n\n"
                   f"Spec digest: {bundle.digest}\nLUMEN: {repo.lumen_version} ({bundle.adapter})\n"
                   f"Published-by: {published_by}\n")
        commit = gh.commit_files(repo.repo, base_sha, writes, message)
        gh.create_branch(repo.repo, branch, commit)
        pull = gh.create_pull(
            repo.repo, head=branch, base=repo.base_branch,
            title=f"PRISM: publish {bundle.domain}.{bundle.system}.{bundle.object} v{bundle.version}",
            body=pr_body(bundle, repo, files, published_by, meta.get("by"), (draft or {}).get("change")))
    except GitHubError as exc:
        _log.error("Publish of %s.%s to %s failed: %s", domain, obj, repo.repo, exc, exc_info=True)
        raise PublishError(str(exc)) from exc
    _log.info("Opened pull request #%s on %s for %s.%s v%s: %s", pull["number"], repo.repo, domain, obj,
              bundle.version, pull.get("html_url"))
    entry = {
        "version": bundle.version, "digest": bundle.digest, "link": repo.name, "repo": repo.repo, "base_branch": repo.base_branch,
        "branch": branch, "commit": commit, "number": pull["number"], "url": pull.get("html_url"),
        "adapter": bundle.adapter, "reason": bundle.reason, "lumen_version": repo.lumen_version,
        "files": sorted(writes), "deploy_mode": repo.deploy, "opened_by": published_by, "opened_at": _now(),
    }
    _append(settings, domain, obj, entry)
    return {"publish": entry, "status": status(settings, domain, obj)}


def initialize_repo(settings: Settings, domain: str, obj: str, repo_name: str | None = None) -> dict[str, Any]:
    """Give an empty domain repository its first commit (a README.md on the base branch), so Publish can open a
    pull request into it (D89). Refused when the repository already has commits."""
    spec, repo, _ = _bundle(settings, domain, obj, None, repo_name)
    try:
        gh = domain_repos.client(settings)
        try:
            _base_sha(gh, repo)
        except RepoEmpty:
            pass
        else:
            raise PublishError(f"{repo.repo} already has commits; nothing to create")
        where = f", under `{repo.root}/`" if repo.root else ""
        text = (f"# {repo.repo.split('/')[-1]}\n\nDomain repository for `{domain}`. PRISM publishes jobs here through "
                f"pull requests{where}.\n")
        sha = gh.create_first_commit(repo.repo, repo.base_branch, "README.md", text,
                                     f"Start the repository\n\nCreated-by: {lifecycle.approver_name()} from PRISM\n")
    except GitHubError as exc:
        _log.error("Creating the first commit in %s failed: %s", repo.repo, exc, exc_info=True)
        raise PublishError(str(exc)) from exc
    _log.info("Created the first commit %s in %s on %s (README.md)", sha[:12], repo.repo, repo.base_branch)
    return {"commit": sha, "repo": repo.repo, "branch": repo.base_branch}


def _summarise_checks(runs: list[dict[str, Any]]) -> dict[str, Any]:
    if not runs:
        return {"state": "none", "runs": []}
    if any(r["status"] != "completed" for r in runs):
        state = "running"
    elif any(r["conclusion"] in ("failure", "timed_out", "cancelled", "action_required", "startup_failure")
             for r in runs):
        state = "failed"
    else:
        state = "passed"
    return {"state": state, "runs": runs}


def status(settings: Settings, domain: str, obj: str) -> dict[str, Any]:
    """The latest pull request for this object with its state, checks and, once merged, the deploy run."""
    history = records(settings, domain, obj)
    spec = catalog.load_object(settings, domain, obj)
    repo = catalog.load_domain(settings, domain).repository_for(spec.source.system)
    out: dict[str, Any] = {"configured": repo is not None, "repo": repo.repo if repo else None,
                           "history": list(reversed(history)), "latest": None, "error": None}
    if not history:
        return out
    last = dict(history[-1])
    try:
        gh = domain_repos.client(settings)
        pull = gh.get_pull(last["repo"], last["number"])
        merged = bool(pull.get("merged") or pull.get("merged_at"))
        state = "merged" if merged else str(pull.get("state") or "open")
        last.update(state=state, title=pull.get("title"), merged_at=pull.get("merged_at"),
                    merged_by=(pull.get("merged_by") or {}).get("login"), url=pull.get("html_url") or last.get("url"))
        head = (pull.get("head") or {}).get("sha")
        last["checks"] = _summarise_checks(gh.check_runs(last["repo"], head)) if head and not merged else None
        merge_sha = pull.get("merge_commit_sha") if merged else None
        if not merge_sha:
            last["deploy"] = None
        elif last.get("deploy_mode") == "codepipeline":
            # CodePipeline reports nothing back to GitHub, and PRISM reads nothing from AWS (D83): the deploy is
            # followed in the pipeline itself.
            last["deploy"] = {"state": "external", "runs": [], "via": "codepipeline"}
        else:
            last["deploy"] = _summarise_checks(gh.check_runs(last["repo"], merge_sha))
    except GitHubError as exc:
        _log.warning("Could not read pull request #%s on %s: %s", last.get("number"), last.get("repo"), exc)
        out["error"] = str(exc)
        last.setdefault("state", "unknown")
    current = spec.spec_version
    last["behind"] = current > last["version"]
    last["current_version"] = current
    out["latest"] = last
    return out
