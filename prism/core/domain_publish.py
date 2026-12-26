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

import yaml

from prism.core import catalog, code_lists, domain_repos, history_job, job_bundle, lifecycle, lumen_pins, model_history, table_format
from prism.core.config import Settings
from prism.core.github_client import GitHubError, blob_sha, workflow_refusal
from prism.core.repo_link import DomainRepo, DomainRepository
from prism.core.spec import ObjectSpec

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
                                   picked_by=lifecycle.approver_name(),
                                   lumen_version=lumen_pins.override(settings, domain, "objects", obj))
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


def add_archive_parameter(gh, repo: DomainRepo, tree: dict[str, str], bundle) -> None:
    """The repository's own parameter file gains ArchiveUri (D93) when the link sets an archive location and the
    file has no ArchiveUri yet, and an empty LandingBucket (D97) when this publish writes a Lambda staging job and
    the file has none, so the domain team sees where to name the bucket whose new files start the job. Every other
    value, and a value the domain team already set (even an empty one), is left as it is: per environment values
    belong to the repository. It rides along with a publish that writes something else, so it never opens a pull
    request on its own."""
    f = next((f for f in bundle.files if f.kind == "parameters"), None)
    landing = getattr(bundle, "adapter", None) in job_bundle.SPLIT_LIKE
    if f is None or f.path not in tree or not (repo.archive_uri or landing):
        return
    data = _read_json(gh, repo, tree, f.path)
    params = (data or {}).get("Parameters")
    if not isinstance(params, dict):
        return
    added, notes = False, []
    if repo.archive_uri:
        if "ArchiveUri" not in params:
            params["ArchiveUri"] = repo.archive_uri
            added = True
            notes.append(f"adds ArchiveUri = {repo.archive_uri} from the domain's repository link (D93)")
        elif params["ArchiveUri"] != repo.archive_uri:
            notes.append(f"keeps ArchiveUri = {params['ArchiveUri'] or '(empty)'} from the repository; the link's "
                         f"archive location only fills a parameter file that lacks it")
    file_arrival = landing and job_bundle.trigger_start((bundle.job.get("split") or {}).get("trigger")) == "file_arrival"
    if file_arrival and "AlertTopicArn" not in params:
        params["AlertTopicArn"] = ""
        added = True
        notes.append("adds an empty AlertTopicArn for the job that starts when a file lands (D113): name the "
                     "operations team's SNS topic, which gets its failures")
    if landing and "LandingBucket" not in params:
        params["LandingBucket"] = ""
        added = True
        notes.append("adds an empty LandingBucket for the Lambda staging job (D97): name the bucket the landing "
                     "files arrive in")
    if added:
        f.content = json.dumps(data, indent=2) + "\n"
        f.bootstrap, f.rides_along = False, True
        notes.append("every other value stays as the repository has it")
    if notes:
        f.note = "; ".join(notes)


def _compare(bundle, tree: dict[str, str] | None) -> list[dict[str, Any]]:
    """Each file with its status against the base branch: new, changed, unchanged, or unknown (no repo read).
    A bootstrap file the repository already has is kept, unless it is an unedited earlier PRISM copy, which is
    brought up to date (the buildspec from before run groups, D91)."""
    out = []
    for f in bundle.files:
        note = None
        if tree is None:
            status = "unknown"
        elif f.path not in tree:
            status = "new"
        elif f.bootstrap:
            if tree[f.path] != blob_sha(f.content) and tree[f.path] in {blob_sha(old) for old in f.legacy}:
                status, note = "changed", ("PRISM's earlier copy, unedited: brought up to date (it deploys run "
                                           "groups and models and passes ArchiveUri, LandingBucket and "
                                           "AlertTopicArn)")
            else:
                status = "kept"  # the repository already has its own copy; PRISM leaves it alone
                if tree[f.path] != blob_sha(f.content) and f.legacy:
                    note = "edited in the repository, so PRISM leaves it alone"
                note = note or f.note
        else:
            status = "unchanged" if tree[f.path] == blob_sha(f.content) else "changed"
        if note is None and status in ("new", "changed"):
            note = f.note
        out.append({**f.as_dict(), "status": status, "note": note})
    riders = [f for f, o in zip(bundle.files, out) if f.rides_along and o["status"] == "changed"]
    if riders and not any(o["status"] in ("new", "changed") for f, o in zip(bundle.files, out) if not f.rides_along):
        for f, o in zip(bundle.files, out):  # nothing else to publish: it waits for the next publish
            if f in riders:
                o["status"], o["note"] = "kept", f"{o['note']}; written with the next publish"
    return out


def preview(settings: Settings, domain: str, obj: str, adapter: str | None = None,
            repo_name: str | None = None) -> dict[str, Any]:
    """What Publish to domain repo would write, compared with the base branch when GitHub is reachable."""
    spec, repo, bundle = _bundle(settings, domain, obj, adapter, repo_name)
    tree, repo_error, repo_empty, gh, refused = None, None, False, None, []
    try:
        gh = domain_repos.client(settings)
        tree = gh.tree(repo.repo, _base_sha(gh, repo))
        bundle.files.extend(refreshed_groups(gh, repo, tree, bundle, spec))
        keep_lumen_consistent(settings, gh, repo, tree, bundle, {bundle.job_path: _pin(bundle)})
        keep_names_together(settings, gh, repo, tree, bundle)
        refused = standards_refusals(settings, gh, repo, tree, bundle, [spec])
        add_archive_parameter(gh, repo, tree, bundle)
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
        "refusal": bundle.refusal or next(iter(refused), None),
        "adapters": [{"value": k, "label": v["label"], "publishable": v["iac"]} for k, v in job_bundle.ADAPTERS.items()],
        "lumen_version": bundle.lumen_version, "repo": repo.model_dump(), "branch": branch_name(repo, bundle),
        "links": [{"name": r.name, "repo": r.repo, "default": r.default, "systems": r.systems}
                  for r in catalog.load_domain(settings, domain).repositories],
        "lumen_source": bundle.lumen_source, "lumen_default": repo.lumen_version,
        "files": files, "warnings": (bundle.warnings + refused + job_bundle.archive_notes(repo, bundle.adapter, bundle.lumen_version)
                                     + job_bundle.split_notes(repo, bundle.adapter, bundle.job)
                                     + job_bundle.connection_notes(settings, repo, bundle.adapter, [bundle.job],
                                                                   bundle.lumen_version)
                                     + job_bundle.salesforce_notes([bundle.job])
                                     + job_bundle.glue_notes(repo, bundle.adapter, bundle.lumen_version)),
        "repo_error": repo_error, "repo_empty": repo_empty,
        "token_warning": token_warning,
        "publishable": bundle.publishable and not refused and not repo_empty and (tree is None or bool(writes)),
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
| LUMEN release | {_lumen_text(bundle, repo)} |
| Engine | `{bundle.adapter}`: {bundle.reason} |
| Infrastructure | {repo.iac} |

| File | Kind | Status |
| --- | --- | --- |
{rows}
{_format_text(bundle)}{_also_updated(files)}{_deploy_file_notes(files)}{_split_text(bundle, repo)}
{_deploy_text(bundle, repo)}

LUMEN checks the spec digest before it runs, so the spec that runs is the one approved here.

Generated files: do not edit them in this repository. Change the spec in PRISM and publish again.
"""


def _json_text(bundle, repo: DomainRepo) -> str:
    """How a JSON file job runs (D180), for the pull request description."""
    job = bundle.job
    section, on, deploy = job["json"], job["split"]["datalake"]["on_lambda_when"], job["deploy"]
    landing = ("the repository variable `LANDING_BUCKET`" if repo.deploy == "github_actions"
               else f"`LandingBucket` in `{repo.parameters_path()}`")
    later = (f"""Their datalake step stays on the Lambda within {on['max_input_mb']} MB,
{on['max_rows_in']:,} rows and a target of {on['max_target_rows']:,} rows. Bigger ones go to Glue job""" if on["max_input_mb"]
             else """Their datalake step always runs in
Glue, because a Lambda cannot write Iceberg format 3: Glue job""")
    return f"""
How it runs (D180): Control-M, through lumen-launch, starts Lambda `<environment>-{deploy['resource_name']}`. It reads
each JSON file waiting in {landing} once, from start to end, and splits the new and changed records into parts of at
most {section['split']['part_records']:,} records or {section['split']['part_mb']} MB. After {section['save_place_after_seconds'] // 60} minutes it saves its place and ends with exit code
{section['more_exit_code']}: Control-M runs it again and it carries on.

The first load, when every table is still empty, prepares up to {section['first_load']['parts_at_the_same_time']} parts at the same time and then saves each table
once. Later loads take the changed records only. {later}
`<environment>-{deploy['datalake_job_name']}`.
"""


def _split_text(bundle, repo: DomainRepo) -> str:
    """How a Lambda staging job runs and starts (D97, D113, D180), for the pull request description."""
    if bundle.adapter == job_bundle.JSON_ADAPTER:
        return _json_text(bundle, repo)
    split = bundle.job.get("split") if bundle.adapter == job_bundle.SPLIT_ADAPTER else None
    if not split:
        return ""
    deploy = bundle.job["deploy"]
    on = split["datalake"]["on_lambda_when"]
    downstream = " and ".join(split["datalake"]["layers"])
    where = (f"""For
the {downstream} it stays on the Lambda when the batches waiting are within {on['max_input_mb']} MB,
{on['max_rows_in']:,} rows and a target of {on['max_target_rows']:,} rows; bigger batches go to Glue job""" if on["max_input_mb"]
             else f"""The
{downstream} always runs in Glue, because a Lambda cannot write Iceberg format 3: Glue job""")
    trigger = split["trigger"]
    github = repo.deploy == "github_actions"
    landing = "the repository variable `LANDING_BUCKET`" if github else f"`LandingBucket` in `{repo.parameters_path()}`"
    alerts = "the repository variable `ALERT_TOPIC_ARN`" if github else f"`AlertTopicArn` in `{repo.parameters_path()}`"
    if job_bundle.trigger_start(trigger) == "file_arrival":
        key = trigger["file_arrival"]["key"]
        key_text = f"`{next(iter(key.values()))}` ({next(iter(key))})"
        catch_up = (f" Every {trigger['catch_up_minutes']} minutes a schedule asks the Lambda to pick up anything "
                    "still waiting (a lost event, or a batch left while the Glue job was busy)."
                    if trigger.get("catch_up_minutes") else "")
        start = (f"Starts when a file lands (D113): with {landing} set, a new object matching {key_text} starts the "
                 f"Lambda (the bucket must send events to EventBridge).{catch_up} No orchestrator watches these runs, "
                 f"so with {alerts} set, a Lambda run that fails after two retries and a failed or timed-out Glue "
                 "run are published to that SNS topic for the operations team.")
    else:
        start = (f"Started by the orchestrator (D113): Control-M, through lumen-launch, invokes the Lambda, which "
                 f"loads the files waiting in {landing} or exits when there are none; Control-M sees the outcome and "
                 "raises its incident on a failure. To start on file arrival instead, change Starts on the object "
                 "page in PRISM and publish again.")
    return f"""
How it runs (D97): Lambda `<environment>-{deploy['resource_name']}` loads each waiting landing file into staging. {where}
`<environment>-{deploy['datalake_job_name']}` (one run at a time, it applies every waiting batch in order). A file over
{split['whole_run_on_glue_above_mb']} MB is not staged on the Lambda: the Glue job loads it end to end.

{start}
"""


def _format_text(bundle) -> str:
    """The warning of Iceberg format 3 (D198), for the pull request description: a merge is the step that moves tables."""
    names = []
    for f in bundle.files:
        if f.kind in ("spec", "model_spec"):
            spec = yaml.safe_load(f.content)
            part = spec.get("load" if f.kind == "model_spec" else "datalake") or {}
            names += [spec.get("model") or spec.get("object")] if part.get("table_format") == table_format.NEWER else []
    if not names:
        return ""
    return (f"\n**Iceberg table format 3**: {', '.join(f'`{n}`' for n in names)}. The next run moves the tables to format 3, if they are not in it yet. "
            f"{' '.join(table_format.WARNING)}\n")


def _also_updated(files: list[dict[str, Any]]) -> str:
    """Files this pull request writes to keep other jobs consistent with it (D92, D96), with the reason for each."""
    notes = [f"- `{f['path']}`: {f['note']}" for f in files
             if f.get("note") and f["status"] in ("new", "changed") and f["kind"] in ("group_job", "job", "model_job", "infra")]
    if not notes:
        return ""
    return ("\nAlso updated, so every job in the repository names the spec it runs (LUMEN checks each spec digest "
            "before it runs) and the LUMEN release prism.lock gives it, and reads the right rows:\n\n" + "\n".join(notes) + "\n")


def _lumen_text(bundle, repo: DomainRepo) -> str:
    if bundle.lumen_source == "job":
        return (f"`{bundle.lumen_version}`, this job's own pin (the domain's default is `{repo.lumen_version}`)")
    return f"`{bundle.lumen_version}`, the domain's default"


def _pin(bundle) -> str | None:
    """The job's own LUMEN pin as prism.lock records it, or None when it follows the default (D96)."""
    return bundle.lumen_version if bundle.lumen_source == "job" else None


def _deploy_file_notes(files: list[dict[str, Any]]) -> str:
    """The repository's own deploy files this pull request changes, with why (D91, D93)."""
    notes = [f"- `{f['path']}`: {f['note']}" for f in files
             if f.get("note") and f["status"] in ("new", "changed") and f["kind"] in ("parameters", "buildspec", "workflow")]
    return ("\nDeploy files brought up to date:\n\n" + "\n".join(notes) + "\n") if notes else ""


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
        tree = gh.tree(repo.repo, base_sha)
        bundle.files.extend(refreshed_groups(gh, repo, tree, bundle, spec))
        keep_lumen_consistent(settings, gh, repo, tree, bundle, {bundle.job_path: _pin(bundle)})
        keep_names_together(settings, gh, repo, tree, bundle)
        if refused := standards_refusals(settings, gh, repo, tree, bundle, [spec]):
            raise PublishError(" ".join(refused))
        add_archive_parameter(gh, repo, tree, bundle)
        files = _compare(bundle, tree)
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
                   f"Spec digest: {bundle.digest}\nLUMEN: {bundle.lumen_version} ({bundle.adapter})\n"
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
        "adapter": bundle.adapter, "reason": bundle.reason, "lumen_version": bundle.lumen_version,
        "lumen_source": bundle.lumen_source, "files": sorted(writes), "deploy_mode": repo.deploy, "opened_by": published_by, "opened_at": _now(),
    }
    _append(settings, domain, obj, entry)
    return {"publish": entry, "status": status(settings, domain, obj)}


def initialize_repo(settings: Settings, domain: str, obj: str, repo_name: str | None = None) -> dict[str, Any]:
    """Give an empty domain repository its first commit (a README.md on the base branch), so Publish can open a
    pull request into it (D89). Refused when the repository already has commits."""
    spec, repo, _ = _bundle(settings, domain, obj, None, repo_name)
    return _initialize(settings, domain, repo)


def initialize_group_repo(settings: Settings, domain: str, group: str, repo_name: str | None = None) -> dict[str, Any]:
    """The same first commit, from a run group's Publish dialog: the group's repository is the one it publishes to."""
    _, repo, _, _ = _group_bundle(settings, domain, group, repo_name)
    return _initialize(settings, domain, repo)


def _initialize(settings: Settings, domain: str, repo: DomainRepo) -> dict[str, Any]:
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


# Keeping run groups and their members consistent (D92) --------------------------------------------------------
#
# A member's spec file is shared: its own job config (when it has one) and every run group job config that lists it
# name it by digest, and LUMEN refuses to run a job whose digest does not match. So a publish that writes a spec
# also brings every other job config in the repository that names that spec up to date, in the same pull request.

def _read_json(gh, repo: DomainRepo, tree: dict[str, str], path: str) -> dict[str, Any] | None:
    sha = tree.get(path)
    if not sha:
        return None
    try:
        data = json.loads(gh.blob_text(repo.repo, sha))
    except (GitHubError, ValueError) as exc:
        _log.warning("Could not read %s in %s: %s", path, repo.repo, exc)
        return None
    return data if isinstance(data, dict) else None


def _group_job_paths(repo: DomainRepo, tree: dict[str, str]) -> list[str]:
    folder = repo.group_path("job", "_").rsplit("/", 1)[0] + "/"
    return sorted(p for p in tree if p.startswith(folder) and p.endswith(".json") and "/" not in p[len(folder):])


def refreshed_groups(gh, repo: DomainRepo, tree: dict[str, str], bundle: job_bundle.Bundle,
                     spec: ObjectSpec) -> list[job_bundle.BundleFile]:
    """The run group job configs in the repository that list this object, updated to name the spec version this
    publish writes. Everything else in them stays as the group was published."""
    spec_path = next(f.path for f in bundle.files if f.kind == "spec")
    out = []
    for path in _group_job_paths(repo, tree):
        job = _read_json(gh, repo, tree, path)
        if not job or job.get("contract") != job_bundle.GROUP_CONTRACT:
            continue
        before = None
        for m in job.get("members") or []:
            ms = m.get("spec") or {}
            if ms.get("path") != spec_path or ms.get("digest") == bundle.digest:
                continue
            before = ms.get("version")
            m["spec"] = {**ms, "version": bundle.version, "digest": bundle.digest}
            m["connector"], m["freshness_tier"] = spec.source.connector, spec.freshness_tier
        if before is None:
            continue
        group = job.get("group") or path.rsplit("/", 1)[-1].removesuffix(".json")
        out.append(job_bundle.BundleFile(
            path, json.dumps(job, indent=2) + "\n", "group_job",
            note=f"run group {group} lists {bundle.object}: updated from spec version {before} to "
                 f"{bundle.version}, so the group runs the spec this pull request writes"))
    return out


def refreshed_member_jobs(settings: Settings, gh, repo: DomainRepo, tree: dict[str, str],
                          bundle: job_bundle.GroupBundle, members: list[ObjectSpec],
                          pins: dict[str, str | None] | None = None) -> list[job_bundle.BundleFile]:
    """Members that also have their own job in the repository: their job config and template, rendered again for
    the spec the group's pull request writes, on the engine their job already uses and on the member's own LUMEN
    release (D96). `pins` gains every member's own job path with its own pin (None: it follows the default), so
    keep_lumen_consistent checks those jobs too."""
    by_name = {m.object: m for m in members}
    out = []
    for m in bundle.job["members"]:
        spec = by_name[m["object"]]
        job_path = repo.path(repo.job_path, spec.domain, spec.source.system, spec.object)
        own = _read_json(gh, repo, tree, job_path)
        if not own or own.get("contract") != job_bundle.JOB_CONTRACT:
            continue
        pinned = lumen_pins.override(settings, spec.domain, "objects", spec.object)
        if pins is not None:
            pins[job_path] = pinned
        if (own.get("spec") or {}).get("digest") == m["spec"]["digest"]:
            continue
        routing = own.get("routing") or {}
        adapter = routing.get("adapter") if routing.get("adapter") in job_bundle.ADAPTERS else None
        try:
            ob = job_bundle.render(settings, spec, repo, adapter=adapter, reason=routing.get("reason"),
                                   lumen_version=pinned)
        except job_bundle.BundleError as exc:
            _log.warning("Could not render %s's own job for run group %s: %s", spec.object, bundle.group, exc)
            continue
        note = (f"{spec.object} also has its own job here: updated from spec version "
                f"{(own.get('spec') or {}).get('version')} to {m['spec']['version']} with the group, so both run "
                "the same spec")
        out.extend(job_bundle.BundleFile(f.path, f.content, f.kind, note=note)
                   for f in ob.files if f.kind in ("job", "infra"))
    return out


# Keeping every job on the LUMEN release prism.lock gives it (D96) -----------------------------------------------
#
# prism.lock names the domain's default release and the jobs pinned to a release of their own. The check on every
# pull request compares each job config with its pin, so a publish that changes the default (the link moved to
# another release) also moves every job that follows the default, in the same pull request. A job pinned to its own
# release stays where it is.

def _job_config_paths(repo: DomainRepo, tree: dict[str, str]) -> list[str]:
    root = repo.jobs_root().rstrip("/") + "/"
    return sorted(p for p in tree if p.startswith(root) and p.endswith(".json"))


def _put(bundle, path: str, content: str, kind: str, note: str) -> None:
    """Write a file with the pull request: replace the bundle's copy when it has one, else add it."""
    for f in bundle.files:
        if f.path == path:
            if f.content != content:
                f.content = content
                f.note = f"{f.note}; {note}" if f.note and note not in f.note else (f.note or note)
            return
    bundle.files.append(job_bundle.BundleFile(path, content, kind, note=note))


def keep_lumen_consistent(settings: Settings, gh, repo: DomainRepo, tree: dict[str, str], bundle,
                          own_pins: dict[str, str | None]) -> None:
    """Bring prism.lock and the job configs this pull request touches into line (D96).

    `own_pins` are the jobs this publish renders, each with its own pin or None (it follows the default). The lock
    keeps the base branch's other pins, so a job's pin only changes when that job is published. Every job config
    the bundle writes is checked, and, when the default differs from the base branch's lock, every PRISM job config
    in the repository too: a job that follows the default moves with it (job config and template). A job that no
    older release can run (D180) is never moved below the release it needs: the publish is refused instead."""
    lock = next((f for f in bundle.files if f.kind == "lock"), None)
    if lock is None:
        return
    base_text = None
    if lock.path in tree:
        try:
            base_text = gh.blob_text(repo.repo, tree[lock.path])
        except GitHubError as exc:
            _log.warning("Could not read %s in %s: %s", lock.path, repo.repo, exc)
    base_default, pins = job_bundle.lock_pins(base_text)
    for path, version in own_pins.items():
        if version:
            pins[path] = version
        else:
            pins.pop(path, None)
    default = repo.lumen_version
    in_bundle = {f.path: f for f in bundle.files if f.kind in ("job", "group_job", "model_job")}
    candidates = set(in_bundle) | set(own_pins)
    if base_default != default:
        candidates |= set(_job_config_paths(repo, tree))
    for path in sorted(candidates):
        f = in_bundle.get(path)
        try:
            job = json.loads(f.content) if f is not None else _read_json(gh, repo, tree, path)
        except ValueError:
            job = None
        if not isinstance(job, dict) or job.get("contract") not in job_bundle.DEPLOYED_CONTRACTS:
            continue
        want = pins.get(path, default)
        have = (job.get("lumen") or {}).get("version")
        if have == want:
            continue
        contract = job.get("contract")
        adapter = (job.get("lumen") or {}).get("adapter")
        since = job_bundle.lacks_adapter(settings, adapter, want) if adapter in job_bundle.HELD_BACK else None
        if since:
            raise PublishError(f"{job.get('system')}/{job.get('object')} needs LUMEN {since} or later, and this pull "
                               f"request would move it from {have} to {want}. Pin that job to {have} and publish it "
                               "first")
        if model_history.CAPABILITY in (job.get("requires") or []) and history_job.too_old(settings, want):
            raise PublishError(f"The job of {job.get('model')} works with old versions, keys or code lists. LUMEN can do this from release "
                               f"{job_bundle.history_since(settings)}, and this pull request would move the job from {have} to {want}. "
                               f"Pin that job to {have} and publish it first")
        job["lumen"] = {**(job.get("lumen") or {}), "version": want}
        if isinstance(job.get("resources"), dict):  # the link's current Glue version and workers (D135)
            job["resources"] = job_bundle.glue_resources(job["resources"], repo)
        try:
            template_path = job["deploy"].get("template")  # none for an EMR Serverless model (D129)
            if contract != job_bundle.MODEL_CONTRACT or template_path:
                template_path = job["deploy"]["template"]
            template = job_bundle.render_job_template(job, repo, path) if template_path else None
        except (KeyError, TypeError, AttributeError, job_bundle.BundleError) as exc:
            _log.warning("Could not move %s in %s to LUMEN %s: %s", path, repo.repo, want, exc)
            continue
        who, kind = {job_bundle.GROUP_CONTRACT: (f"run group {job.get('group')}", "group_job"),
                     job_bundle.MODEL_CONTRACT: (f"model {job.get('model')}", "model_job")}.get(
            contract, (f"{job.get('system')}/{job.get('object')}", "job"))
        why = (f"prism.lock pins {who} to LUMEN {want}" if path in pins
               else f"{who} follows the domain's default LUMEN release")
        note = f"{why}: moved from {have} to {want} with this pull request"
        _put(bundle, path, json.dumps(job, indent=2) + "\n", kind, note)
        if template_path:
            _put(bundle, template_path, template, "infra", note)
    lock.content = job_bundle.render_lock(repo, pins)


def _member_pin_notes(settings: Settings, bundle: job_bundle.GroupBundle) -> list[str]:
    """Members whose own job is pinned to another release: inside the group they run on the group's (D96)."""
    out = []
    for spec in bundle.member_specs:
        own = lumen_pins.override(settings, spec.domain, "objects", spec.object)
        if own and own != bundle.lumen_version:
            out.append(f"{spec.object}'s own job is pinned to LUMEN {own}; in this run group it runs on "
                       f"{bundle.lumen_version}, the group's release. Pin the group to {own} if it must stay there.")
    return out


# Run groups (D91) ---------------------------------------------------------------------------------------------

def _group_record_path(settings: Settings, domain: str, group: str) -> Path:
    return settings.warehouse / "_prism" / "domain_publish" / domain / "_run_groups" / f"{group}.json"


def group_records(settings: Settings, domain: str, group: str) -> list[dict[str, Any]]:
    path = _group_record_path(settings, domain, group)
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("publishes", [])


def all_group_records(settings: Settings, domain: str) -> list[dict[str, Any]]:
    """The pull requests of every run group of the domain."""
    folder = _group_record_path(settings, domain, "x").parent
    return [r for path in sorted(folder.glob("*.json")) for r in group_records(settings, domain, path.stem)]


def _group_append(settings: Settings, domain: str, group: str, entry: dict[str, Any]) -> None:
    with _lock:
        path = _group_record_path(settings, domain, group)
        path.parent.mkdir(parents=True, exist_ok=True)
        items = group_records(settings, domain, group) + [entry]
        path.write_text(json.dumps({"publishes": items}, indent=2), encoding="utf-8")


def _group_repo(settings: Settings, domain: str, members, name: str | None) -> DomainRepository:
    """The one repository every member goes to (a group runs as one job, so it lives in one repository)."""
    domain_spec = catalog.load_domain(settings, domain)
    if not domain_spec.repositories:
        raise PublishError(f"{domain} links no repository yet: add one with Edit domain on the domain page")
    if name:
        repo = domain_spec.repository_for("", name)
        if repo is None:
            raise PublishError(f"{domain} has no repository link named {name!r}")
        return repo
    links = {}
    for m in members:
        repo = domain_spec.repository_for(m.source.system)
        if repo is not None:
            links.setdefault(repo.name, (repo, []))[1].append(m.object)
    if len(links) > 1:
        detail = "; ".join(f"{r.repo}: {', '.join(objs)}" for r, objs in links.values())
        raise PublishError(f"The members go to different repositories ({detail}). A run group runs as one job, so "
                           "pick one repository link for it")
    if not links:
        raise PublishError(f"{domain} has no repository link for these members' source systems and no default")
    return next(iter(links.values()))[0]


def _group_bundle(settings: Settings, domain: str, group: str, repo_name: str | None = None):
    from prism.core import run_groups

    try:
        spec = run_groups.live_group(settings, domain, group)
    except catalog.NotFound as exc:
        raise PublishError(str(exc)) from exc
    members = []
    for m in spec.members:
        try:
            members.append(catalog.load_object(settings, domain, m.object))
        except catalog.NotFound as exc:
            raise PublishError(f"member {m.object} is not an object in {domain} any more: edit the group") from exc
    repo = _group_repo(settings, domain, members, repo_name)
    meta = next((v for v in reversed(run_groups._versions(settings, domain, group))
                 if v.get("version") == spec.spec_version), {})
    bundle = job_bundle.render_group(settings, spec, run_groups.dump_group(spec), members, repo,
                                     published={"by": meta.get("published_by"), "at": meta.get("published_at")},
                                     lumen_version=lumen_pins.override(settings, domain, "run_groups", group))
    return spec, repo, bundle, meta


def group_branch_name(repo: DomainRepo, bundle: job_bundle.GroupBundle) -> str:
    return f"{repo.branch_prefix}{bundle.domain}/run-groups/{bundle.group}-v{bundle.version}"


def keep_names_together(settings: Settings, gh, repo: DomainRepo, tree: dict[str, str], bundle) -> None:
    """Give every job that loads the same tables the standard column names in use now (D182). An object can have its
    own job and be in run groups; with different names, one of them would not find the columns of the other. So the
    jobs in the repository that share a table with this pull request, directly or through a run group, change with
    it. Models are published again by a person: their SQL has the names in it."""
    current = (dict(settings.landing_columns), dict(settings.scd2_columns))
    jobs = {f.path: json.loads(f.content) for f in bundle.files if f.kind in ("job", "group_job")}
    before = [_read_json(gh, repo, tree, p) for p in jobs]
    if not settings.earlier_columns and all(job_bundle.standard_names(j) == current for j in before if j):
        return
    contracts = (job_bundle.JOB_CONTRACT, job_bundle.GROUP_CONTRACT)

    def loads(job: dict[str, Any]) -> set[str]:
        return {job["object"]} if job.get("object") else {m.get("object") for m in job.get("members") or []}

    others = {p: j for p in _job_config_paths(repo, tree) if p not in jobs
              and isinstance(j := _read_json(gh, repo, tree, p), dict) and j.get("contract") in contracts}
    tables = set().union(*map(loads, jobs.values())) if jobs else set()
    while found := {p for p, j in others.items() if loads(j) & tables}:
        for p in found:
            jobs[p] = others.pop(p)
            tables |= loads(jobs[p])
    for path, job in sorted(jobs.items()):
        if job_bundle.standard_names(job) != current:
            group = job.get("contract") == job_bundle.GROUP_CONTRACT
            _put(bundle, path, json.dumps(job_bundle.with_standard_names(settings, job), indent=2) + "\n",
                 "group_job" if group else "job",
                 "gets the new names of the standard columns, as it loads a table that this pull request loads too")


def standards_refusals(settings: Settings, gh, repo: DomainRepo, tree: dict[str, str], bundle,
                       specs: list[ObjectSpec]) -> list[str]:
    """Why the job configs in this pull request cannot run what their specs ask for (D182), for every job it writes:
    a run group or a member's own job can be on an older LUMEN release than the one being published. `specs` are the
    ones this publish writes; another job's spec is the published one."""
    known, out = {s.object: s for s in specs}, []
    for f in bundle.files:
        if f.kind not in ("job", "group_job"):
            continue
        job = json.loads(f.content)
        found = []
        for name in [job["object"]] if job.get("object") else [m.get("object") for m in job.get("members") or []]:
            try:
                found.append(known.get(name) or catalog.load_object(settings, bundle.domain, name))
            except catalog.NotFound:
                continue
        before = _read_json(gh, repo, tree, f.path)
        lumen = job.get("lumen") or {}
        out += [*job_bundle.spec_reasons(settings, found, lumen.get("version") or "0"),
                *job_bundle.clock_reasons(settings, job),
                *(r for s in found for r in job_bundle.format_3_reasons(settings, s, repo, lumen.get("adapter") or "")),
                job_bundle.renamed_reason(settings, job, before) if before else None]
    return list(dict.fromkeys(r for r in out if r and r not in bundle.warnings))


def _group_warnings(files: list[dict[str, Any]], tree: dict[str, str] | None, bundle) -> list[str]:
    out = []
    for f in files:
        if f["kind"] in ("buildspec", "workflow") and (f.get("note") or "").startswith("edited"):
            out.append(f"{f['path']} was edited in the repository, so PRISM leaves it alone. Check that it deploys "
                       f"{job_bundle.GROUP_CONTRACT} job configs too, or the group's Glue job is not created.")
    return out


def group_preview(settings: Settings, domain: str, group: str, repo_name: str | None = None) -> dict[str, Any]:
    spec, repo, bundle, _ = _group_bundle(settings, domain, group, repo_name)
    tree, repo_error, repo_empty, gh, refused = None, None, False, None, []
    try:
        gh = domain_repos.client(settings)
        tree = gh.tree(repo.repo, _base_sha(gh, repo))
        pins = {bundle.job_path: _pin(bundle)}
        bundle.files.extend(refreshed_member_jobs(settings, gh, repo, tree, bundle, bundle.member_specs, pins))
        keep_lumen_consistent(settings, gh, repo, tree, bundle, pins)
        keep_names_together(settings, gh, repo, tree, bundle)
        refused = standards_refusals(settings, gh, repo, tree, bundle, bundle.member_specs)
        add_archive_parameter(gh, repo, tree, bundle)
    except GitHubError as exc:
        repo_error, repo_empty = str(exc), isinstance(exc, RepoEmpty)
        _log.warning("Publish preview for run group %s.%s could not read %s: %s", domain, group, repo.repo, exc,
                     exc_info=not repo_empty)
    files = _compare(bundle, tree)
    writes = [f for f in files if f["status"] in ("new", "changed", "unknown")]
    token_warning = _workflow_warning(gh, repo.repo, [f["path"] for f in writes])
    latest = group_records(settings, domain, group)
    return {
        "domain": domain, "group": group, "system": None, "version": bundle.version, "digest": bundle.digest,
        "adapter": bundle.adapter, "reason": bundle.reason,
        "adapters": [{"value": job_bundle.GROUP_ADAPTER, "label": job_bundle.ADAPTERS[job_bundle.GROUP_ADAPTER]["label"],
                      "publishable": True}],
        "lumen_version": bundle.lumen_version, "lumen_source": bundle.lumen_source, "lumen_default": repo.lumen_version,
        "repo": repo.model_dump(), "branch": group_branch_name(repo, bundle),
        "links": [{"name": r.name, "repo": r.repo, "default": r.default, "systems": r.systems}
                  for r in catalog.load_domain(settings, domain).repositories],
        "members": [{"object": m["object"], "system": m["system"], "version": m["spec"]["version"]}
                    for m in bundle.job["members"]],
        "refusal": bundle.refusal or next(iter(refused), None),
        "files": files, "warnings": (bundle.warnings + refused + _group_warnings(files, tree, bundle)
                                     + _member_pin_notes(settings, bundle)
                                     + [f"{m.object}: {note}" for m in bundle.member_specs
                                        for note in job_bundle.speed_notes(m)]
                                     + job_bundle.day_check_notes(settings, bundle.member_specs, [
                                         m.get("day_check") for m in bundle.job["members"]], bundle.lumen_version)
                                     + job_bundle.archive_notes(repo, bundle.adapter, bundle.lumen_version)
                                     + job_bundle.connection_notes(settings, repo, bundle.adapter, bundle.job["members"],
                                                                   bundle.lumen_version)
                                     + job_bundle.salesforce_notes(bundle.job["members"])
                                     + job_bundle.glue_notes(repo, bundle.adapter, bundle.lumen_version)),
        "repo_error": repo_error,
        "repo_empty": repo_empty, "token_warning": token_warning,
        "publishable": bundle.publishable and not refused and not repo_empty and (tree is None or bool(writes)),
        "up_to_date": tree is not None and not writes,
        "last": latest[-1] if latest else None,
    }


def group_pr_body(bundle: job_bundle.GroupBundle, repo: DomainRepo, files: list[dict[str, Any]], published_by: str,
                  approved_by: str | None) -> str:
    rows = "\n".join(f"| `{f['path']}` | {f['kind']} | {f['status']} |" for f in files if f["status"] != "kept")
    ex = bundle.job["execution"]
    trig = bundle.job["trigger"]
    trigger = trig["type"] + (f" `{trig['schedule']}`" if trig.get("schedule") else "") + (
        f", wait limit {trig['wait_limit_minutes']} min" if trig.get("wait_limit_minutes") else "")
    members = "\n".join(f"| {m['position']} | `{m['object_key']}` | {m['spec']['version']} | "
                        f"{', '.join(m['after']) or '-'} |" for m in bundle.job["members"])
    stack = bundle.job["deploy"]["stack"]
    return f"""Published from PRISM: run group **{bundle.domain}.{bundle.group}**, version {bundle.version}, \
{len(bundle.job['members'])} members in one Glue execution.

| | |
| --- | --- |
| Approved in PRISM by | {approved_by or "the repository baseline"} |
| Published to this repository by | {published_by} |
| Group spec digest | `{bundle.digest}` |
| LUMEN release | {_lumen_text(bundle, repo)}; every member runs on it in this job |
| Engine | `{bundle.adapter}`: {bundle.reason} |
| Trigger | {trigger} |
| Execution | up to {ex['max_parallel']} members at once, failure policy `{ex['failure_policy']}`, member timeout \
{ex['member_timeout_minutes']} min, job fails on `{ex['job_fails_on']}` |

| # | Member | Spec version | Waits on |
| --- | --- | --- | --- |
{members}

| File | Kind | Status |
| --- | --- | --- |
{rows}
{_format_text(bundle)}{_also_updated(files)}{_deploy_file_notes(files)}
After merge the repository's deploy creates one Glue job, `<environment>-{stack}`, from \
`{bundle.job['deploy']['template']}`. LUMEN checks the group's digest and every member's spec digest before it runs, \
and every member keeps its own run, counts and log.

Generated files: do not edit them in this repository. Change the group in PRISM and publish again.
"""


def open_group_pull_request(settings: Settings, domain: str, group: str, repo_name: str | None = None
                            ) -> dict[str, Any]:
    spec, repo, bundle, meta = _group_bundle(settings, domain, group, repo_name)
    if not bundle.publishable:
        raise PublishError(bundle.refusal or f"run group {group} cannot be published yet")
    try:
        gh = domain_repos.client(settings)
        _log.info("Publishing run group %s.%s v%s to %s (%s)", domain, group, bundle.version, repo.repo,
                  repo.base_branch)
        base_sha = _base_sha(gh, repo)
        tree = gh.tree(repo.repo, base_sha)
        pins = {bundle.job_path: _pin(bundle)}
        bundle.files.extend(refreshed_member_jobs(settings, gh, repo, tree, bundle, bundle.member_specs, pins))
        keep_lumen_consistent(settings, gh, repo, tree, bundle, pins)
        keep_names_together(settings, gh, repo, tree, bundle)
        if refused := standards_refusals(settings, gh, repo, tree, bundle, bundle.member_specs):
            raise PublishError(" ".join(refused))
        add_archive_parameter(gh, repo, tree, bundle)
        files = _compare(bundle, tree)
        writes = {f["path"]: f["content"] for f in files if f["status"] in ("new", "changed")}
        if not writes:
            raise PublishError(f"{repo.repo} already has version {bundle.version} of run group {group}; nothing to publish")
        branch = group_branch_name(repo, bundle)
        existing = gh.find_pull(repo.repo, branch)
        if existing:
            raise PublishError(f"Pull request #{existing['number']} for version {bundle.version} is already open: "
                               f"{existing.get('html_url')}")
        if gh.branch_exists(repo.repo, branch):
            branch = f"{branch}-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"
        published_by = lifecycle.approver_name()
        message = (f"Publish run group {bundle.domain}.{bundle.group} v{bundle.version} from PRISM\n\n"
                   f"Group spec digest: {bundle.digest}\nMembers: {len(bundle.job['members'])}\n"
                   f"LUMEN: {bundle.lumen_version} ({bundle.adapter})\nPublished-by: {published_by}\n")
        commit = gh.commit_files(repo.repo, base_sha, writes, message)
        gh.create_branch(repo.repo, branch, commit)
        pull = gh.create_pull(
            repo.repo, head=branch, base=repo.base_branch,
            title=f"PRISM: publish run group {bundle.domain}.{bundle.group} v{bundle.version}",
            body=group_pr_body(bundle, repo, files, published_by, meta.get("published_by")))
    except GitHubError as exc:
        _log.error("Publish of run group %s.%s to %s failed: %s", domain, group, repo.repo, exc, exc_info=True)
        raise PublishError(str(exc)) from exc
    _log.info("Opened pull request #%s on %s for run group %s.%s v%s: %s", pull["number"], repo.repo, domain, group,
              bundle.version, pull.get("html_url"))
    entry = {
        "version": bundle.version, "digest": bundle.digest, "link": repo.name, "repo": repo.repo,
        "base_branch": repo.base_branch, "branch": branch, "commit": commit, "number": pull["number"],
        "url": pull.get("html_url"), "adapter": bundle.adapter, "reason": bundle.reason,
        "lumen_version": bundle.lumen_version, "lumen_source": bundle.lumen_source, "files": sorted(writes),
        "deploy_mode": repo.deploy, "members": [m["object"] for m in bundle.job["members"]], "opened_by": published_by, "opened_at": _now(),
    }
    _group_append(settings, domain, group, entry)
    return {"publish": entry, "status": group_status(settings, domain, group)}


def group_status(settings: Settings, domain: str, group: str) -> dict[str, Any]:
    from prism.core import run_groups

    history = group_records(settings, domain, group)
    domain_spec = catalog.load_domain(settings, domain)
    out: dict[str, Any] = {"configured": bool(domain_spec.repositories),
                           "repo": (history[-1]["repo"] if history else
                                    next((r.repo for r in domain_spec.repositories if r.default), None)),
                           "history": list(reversed(history)), "latest": None, "error": None}
    if not history:
        return out
    last = _pull_state(settings, dict(history[-1]), out)
    try:
        current = run_groups.live_group(settings, domain, group).spec_version
    except catalog.NotFound:
        current = last["version"]
    last["behind"] = current > last["version"]
    last["current_version"] = current
    out["latest"] = last
    return out


def _pull_state(settings: Settings, last: dict[str, Any], out: dict[str, Any]) -> dict[str, Any]:
    try:
        gh = domain_repos.client(settings)
        pull = gh.get_pull(last["repo"], last["number"])
        merged = bool(pull.get("merged") or pull.get("merged_at"))
        last.update(state="merged" if merged else str(pull.get("state") or "open"), title=pull.get("title"),
                    merged_at=pull.get("merged_at"), merged_by=(pull.get("merged_by") or {}).get("login"),
                    url=pull.get("html_url") or last.get("url"))
        head = (pull.get("head") or {}).get("sha")
        last["checks"] = _summarise_checks(gh.check_runs(last["repo"], head)) if head and not merged else None
        merge_sha = pull.get("merge_commit_sha") if merged else None
        if not merge_sha:
            last["deploy"] = None
        elif last.get("deploy_mode") == "codepipeline":
            last["deploy"] = {"state": "external", "runs": [], "via": "codepipeline"}
        else:
            last["deploy"] = _summarise_checks(gh.check_runs(last["repo"], merge_sha))
    except GitHubError as exc:
        out["error"] = str(exc)
        last.setdefault("state", "unknown")
    return last


# Models (D129) ------------------------------------------------------------------------------------------------

def _model_record_path(settings: Settings, domain: str, model: str) -> Path:
    return settings.warehouse / "_prism" / "domain_publish" / domain / "_models" / f"{model}.json"


def model_records(settings: Settings, domain: str, model: str) -> list[dict[str, Any]]:
    path = _model_record_path(settings, domain, model)
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("publishes", [])


def all_model_records(settings: Settings, domain: str) -> dict[str, list[dict[str, Any]]]:
    """The publishes of every model of the domain, also of one that was deleted since."""
    folder = _model_record_path(settings, domain, "x").parent
    return {path.stem: model_records(settings, domain, path.stem) for path in sorted(folder.glob("*.json"))}


def _link_notes(settings: Settings, domain: str, model: str) -> list[str]:
    """The published jobs that link to this model and look for other numbers than it has now."""
    from prism.core import modelling

    stale = []
    for name, entries in all_model_records(settings, domain).items():
        try:
            spec = modelling.load_model(settings, domain, name, prefer_draft=False)[0]
        except (catalog.NotFound, ValueError):
            continue
        links = {k.column for k in spec.links if k.model == model}
        stale += [name] if links & set(history_job.changed_links(settings, spec, entries[-1].get("keys"))) else []
    return [f"The key of this model has changed, and these models link to it: {', '.join(stale)}. Their jobs look for the old numbers. "
            "Publish them again after this model."] if stale else []


def _model_append(settings: Settings, domain: str, model: str, entry: dict[str, Any]) -> None:
    with _lock:
        path = _model_record_path(settings, domain, model)
        path.parent.mkdir(parents=True, exist_ok=True)
        items = model_records(settings, domain, model) + [entry]
        path.write_text(json.dumps({"publishes": items}, indent=2), encoding="utf-8")


def _model_repo(settings: Settings, domain: str, spec, name: str | None) -> DomainRepository:
    """A model belongs to the domain, not to a source system: it goes to the link named at publish, else the
    domain's default link, else the one link its input objects go to."""
    domain_spec = catalog.load_domain(settings, domain)
    if not domain_spec.repositories:
        raise PublishError(f"{domain} links no repository yet: add one with Edit domain on the domain page")
    if name:
        repo = domain_spec.repository_for("", name)
        if repo is None:
            raise PublishError(f"{domain} has no repository link named {name!r}")
        return repo
    default = next((r for r in domain_spec.repositories if r.default), None)
    if default is not None:
        return default
    links = {}
    for inp in spec.inputs:
        if inp.kind != "object":
            continue
        try:
            system = catalog.load_table_spec(settings, domain, inp.ref).source.system
        except catalog.NotFound:
            continue
        repo = domain_spec.repository_for(system)
        if repo is not None:
            links[repo.name] = repo
    if len(links) != 1:
        raise PublishError(f"{domain} has no default repository link. This model's inputs go to "
                           f"{'several' if links else 'no'} linked repositories, so pick one link for the model")
    return next(iter(links.values()))


def _published_model(settings: Settings, domain: str, ref: str):
    from prism.core import modelling

    try:
        return modelling.load_model(settings, domain, ref, prefer_draft=False)[0]
    except catalog.NotFound as exc:
        raise PublishError(f"Model {ref} has no published version in {domain}. This model reads it, so publish it "
                           "first.") from exc


def _live_mart_notes(settings: Settings, domain: str, model: str) -> list[str]:
    """The live marts whose jobs have a copy of this model's SQL."""
    from prism.core import live_model

    found = live_model.readers(settings, domain, model=model)
    return [f"These live marts have the SQL of this model in their jobs: {', '.join(found)}. Publish them again after this "
            "model, so that they use its new version."] if found else []


def _model_inputs(settings: Settings, domain: str, spec, repo: DomainRepo) -> list[dict[str, Any]]:
    """Each input as the job config names it: the table LUMEN reads, how, and where its spec sits. A live mart names the objects
    behind the model that it follows, because its job works that model out again (D213)."""
    from prism.core import live_job, live_model

    for ref in live_model.models(settings, spec):  # the job has a copy of their SQL, so a draft must not be in it
        _published_model(settings, domain, ref)
    spec = live_model.expanded(settings, spec)
    domain_spec = catalog.load_domain(settings, domain)
    out = []
    for inp in spec.inputs:
        item: dict[str, Any] = {"alias": inp.alias, "ref": inp.ref, "kind": inp.kind,
                                "read": live_job.read_in_aws(settings, domain, inp)}
        if inp.kind == "object":
            try:
                ospec = catalog.load_table_spec(settings, domain, inp.ref)
            except catalog.NotFound as exc:
                raise PublishError(f"input {inp.ref} is not an object in {domain} any more: edit the model") from exc
            link = domain_spec.repository_for(ospec.source.system) or repo
            item.update(table=f"datalake.{ospec.table_name}", system=ospec.source.system,
                        spec_path=link.path(link.spec_path, domain, ospec.source.system,
                                            catalog.table_owner(settings, domain, inp.ref)),
                        repo=link.repo)
        else:
            mspec = _published_model(settings, domain, inp.ref)
            item.update(table=f"{mspec.layer}.{mspec.table_name}", spec_path=repo.model_path("spec", inp.ref),
                        repo=repo.repo, **history_job.rows_of(inp, mspec))
        if inp.filter and inp.filter.strip():
            item["filter"] = True  # the condition itself is in the spec, and as Spark SQL in `compiled`
        out.append(item)
    return out


def _model_bundle(settings: Settings, domain: str, model: str, adapter: str | None = None,
                  repo_name: str | None = None, reason: str | None = None):
    with code_lists.as_now():  # the SQL and the names of the copies must be from the same lists
        return _model_bundle_now(settings, domain, model, adapter, repo_name, reason)


def _model_bundle_now(settings: Settings, domain: str, model: str, adapter: str | None, repo_name: str | None, reason: str | None):
    from prism.core import modelling

    try:
        spec, status = modelling.load_model(settings, domain, model, prefer_draft=False)
    except catalog.NotFound as exc:
        raise PublishError(f"model {model} has no published version yet: publish it in PRISM first") from exc
    repo = _model_repo(settings, domain, spec, repo_name)
    meta = next((v for v in reversed(modelling.model_versions(settings, domain, model))
                 if v.get("version") == spec.spec_version), {})
    try:
        compiled = modelling.spark_compiled(settings, spec)
    except modelling.ModelError as exc:
        raise PublishError(f"The model's SQL could not be turned into Spark SQL for LUMEN: {exc}. Open the model "
                           "and run Verify to see the problem, fix it, then publish again.") from exc
    try:
        bundle = job_bundle.render_model(
            settings, spec, modelling.dump_model(spec), repo, inputs=_model_inputs(settings, domain, spec, repo),
            compiled=compiled, adapter=adapter or None, picked_by=lifecycle.approver_name(), reason=reason,
            published={"by": meta.get("published_by"), "at": meta.get("published_at")},
            lumen_version=lumen_pins.override(settings, domain, "models", model), code_lists=code_lists.stamps(settings, spec))
    except job_bundle.BundleError as exc:
        raise PublishError(str(exc)) from exc
    return spec, repo, bundle, meta


def _model_bundle_on_tree(settings: Settings, gh, repo: DomainRepo, tree: dict[str, str], bundle, domain: str,
                          model: str, adapter: str | None, repo_name: str | None):
    """With no runner picked, a model already in the repository keeps the runner its job config names."""
    if adapter:
        return bundle
    have = _read_json(gh, repo, tree, bundle.job_path) or {}
    kept = (have.get("routing") or {}).get("adapter")
    if have.get("contract") != job_bundle.MODEL_CONTRACT or kept not in job_bundle.MODEL_ADAPTERS or kept == bundle.adapter:
        return bundle
    _, _, again, _ = _model_bundle(settings, domain, model, kept, repo_name,
                                   reason=f"kept from the repository's job config ({kept})")
    return again


def model_branch_name(repo: DomainRepo, bundle: job_bundle.ModelBundle) -> str:
    return f"{repo.branch_prefix}{bundle.domain}/models/{bundle.model}-v{bundle.version}"


def _model_held(settings: Settings, spec, bundle, repo: DomainRepo) -> list[str]:
    """Why a model cannot be published now (D192)."""
    from prism.core import modelling

    out = job_bundle.model_reasons(settings, spec, bundle.lumen_version, repo, bundle.adapter)
    if spec.load is not None and spec.load.rebuild == "changed" and not modelling.may_build_changed(settings, spec):
        out.append("This model builds only its changed rows, and Check changed rows has not passed for this version of "
                   "the model and its inputs. Run the check on the model's page, then publish.")
    return out


def _model_warnings(files: list[dict[str, Any]], tree: dict[str, str] | None, bundle, repo: DomainRepo) -> list[str]:
    out = []
    for f in files:
        if f["kind"] in ("buildspec", "workflow") and (f.get("note") or "").startswith("edited"):
            out.append(f"{f['path']} was edited in the repository, so PRISM leaves it alone. Check that it deploys "
                       f"{job_bundle.MODEL_CONTRACT} job configs too, or the model's Glue job is not created.")
    if tree is not None:
        missing = [i["ref"] for i in bundle.job["inputs"]
                   if i.get("repo") == repo.repo and i.get("spec_path") not in tree
                   and i.get("spec_path") not in {f["path"] for f in files}]
        if missing:
            out.append(f"Not published to this repository yet: {', '.join(missing)}. Publish them too, or the "
                       "model's job finds no input table when it runs.")
    return out


def model_preview(settings: Settings, domain: str, model: str, adapter: str | None = None,
                  repo_name: str | None = None) -> dict[str, Any]:
    spec, repo, bundle, _ = _model_bundle(settings, domain, model, adapter, repo_name)
    tree, repo_error, repo_empty, gh = None, None, False, None
    readers: list[str] = []
    try:
        gh = domain_repos.client(settings)
        tree = gh.tree(repo.repo, _base_sha(gh, repo))
        bundle = _model_bundle_on_tree(settings, gh, repo, tree, bundle, domain, model, adapter, repo_name)
        keep_lumen_consistent(settings, gh, repo, tree, bundle, {bundle.job_path: _pin(bundle)})
        readers = history_job.move_together(settings, gh, repo, tree, bundle, _put, all_model_records(settings, domain))
        add_archive_parameter(gh, repo, tree, bundle)
    except GitHubError as exc:
        repo_error, repo_empty = str(exc), isinstance(exc, RepoEmpty)
        _log.warning("Publish preview for model %s.%s could not read %s: %s", domain, model, repo.repo, exc,
                     exc_info=not repo_empty)
    files = _compare(bundle, tree)
    writes = [f for f in files if f["status"] in ("new", "changed", "unknown")]
    held = _model_held(settings, spec, bundle, repo) + readers
    token_warning = _workflow_warning(gh, repo.repo, [f["path"] for f in writes])
    latest = model_records(settings, domain, model)
    return {
        "domain": domain, "model": model, "layer": bundle.layer, "system": None, "version": bundle.version,
        "digest": bundle.digest, "adapter": bundle.adapter, "reason": bundle.reason,
        "adapters": [{"value": k, "label": v, "publishable": True} for k, v in job_bundle.MODEL_ADAPTERS.items()],
        "lumen_version": bundle.lumen_version, "lumen_source": bundle.lumen_source, "lumen_default": repo.lumen_version,
        "repo": repo.model_dump(), "branch": model_branch_name(repo, bundle),
        "links": [{"name": r.name, "repo": r.repo, "default": r.default, "systems": r.systems}
                  for r in catalog.load_domain(settings, domain).repositories],
        "inputs": [{k: i[k] for k in ("alias", "ref", "kind", "read", "table")} for i in bundle.job["inputs"]],
        "phases": bundle.job.get("phases"),
        "files": files,
        "refusal": next(iter(held), None),
        "warnings": (held + bundle.warnings + history_job.notes(bundle.job) + _model_warnings(files, tree, bundle, repo)
                     + _live_mart_notes(settings, domain, model) + _link_notes(settings, domain, model)
                     + job_bundle.glue_notes(repo, bundle.adapter, bundle.lumen_version)),
        "repo_error": repo_error, "repo_empty": repo_empty, "token_warning": token_warning,
        "publishable": not held and not repo_empty and (tree is None or bool(writes)), "up_to_date": tree is not None and not writes,
        "last": latest[-1] if latest else None,
    }


def model_pr_body(bundle: job_bundle.ModelBundle, repo: DomainRepo, files: list[dict[str, Any]], published_by: str,
                  approved_by: str | None) -> str:
    rows = "\n".join(f"| `{f['path']}` | {f['kind']} | {f['status']} |" for f in files if f["status"] != "kept")
    inputs = "\n".join(f"| `{i['alias']}` | {i['kind']} `{i['ref']}` | `{i['table']}` | {i['read']} |"
                       for i in bundle.job["inputs"])
    load = bundle.job["load"]
    load_text = ("rebuilt in full each run" if load.get("pattern") == "rebuild" else
                 f"`{load.get('pattern')}`, change detection `{load.get('change_detection')}`, publish "
                 f"`{load.get('publish')}`"
                 + (f", only the changed rows, all rows every {load['full_every']}" if load.get("rebuild") == "changed" else ""))
    phases = bundle.job.get("phases")
    phase_text = (f"\n| Phases | Athena: {', '.join(phases[0]['steps'])}; then Spark: "
                  f"{', '.join(phases[1]['steps']) or '-'} |" if phases else "")
    if bundle.adapter == "glue_spark":
        after = (f"After merge the repository's deploy creates one Glue job, "
                 f"`<environment>-{bundle.job['deploy']['stack']}`, from `{bundle.job['deploy']['template']}`.")
    else:
        after = ("EMR Serverless: no stack is created. After merge the deploy uploads the job config, and "
                 "`lumen-launch` starts a job run on the domain's EMR Serverless application (EmrApplicationId, "
                 "EmrJobRoleArn).")
    return f"""Published from PRISM: model **{bundle.domain}.{bundle.model}** ({bundle.layer}), version {bundle.version}.

| | |
| --- | --- |
| Approved in PRISM by | {approved_by or "the repository baseline"} |
| Published to this repository by | {published_by} |
| Spec digest | `{bundle.digest}` |
| Target table | `{bundle.job['target']['table']}`, key {', '.join(f'`{k}`' for k in bundle.job['target']['key'])} |
| Build | {bundle.job['build']['mode']} |
| Load | {load_text} |
| LUMEN release | {_lumen_text(bundle, repo)} |
| Runner | `{bundle.adapter}`: {bundle.reason} |{phase_text}

| Input | Is | Reads table | Read |
| --- | --- | --- | --- |
{inputs}

| File | Kind | Status |
| --- | --- | --- |
{rows}
{_format_text(bundle)}{''.join(f"{chr(10)}{n}{chr(10)}" for n in history_job.notes(bundle.job))}{_also_updated(files)}{_deploy_file_notes(files)}
{after} LUMEN checks the spec digest before it runs.

Generated files: do not edit them in this repository. Change the model in PRISM and publish again.
"""


def open_model_pull_request(settings: Settings, domain: str, model: str, adapter: str | None = None,
                            repo_name: str | None = None, extra_files: dict[str, str] | None = None
                            ) -> dict[str, Any]:
    """extra_files: more files for the same commit, such as a request's design files (D136). Refused while a
    request is changing the model: its Live stage opens this pull request with the request's files."""
    from prism.core import change_requests  # it imports this module

    refusal = change_requests.publish_refusal(settings, domain, model)
    if refusal:
        raise PublishError(refusal)
    spec, repo, bundle, meta = _model_bundle(settings, domain, model, adapter, repo_name)
    held = _model_held(settings, spec, bundle, repo)
    if held:
        raise PublishError(held[0])
    try:
        gh = domain_repos.client(settings)
        _log.info("Publishing model %s.%s v%s to %s (%s)", domain, model, bundle.version, repo.repo, repo.base_branch)
        base_sha = _base_sha(gh, repo)
        tree = gh.tree(repo.repo, base_sha)
        bundle = _model_bundle_on_tree(settings, gh, repo, tree, bundle, domain, model, adapter, repo_name)
        keep_lumen_consistent(settings, gh, repo, tree, bundle, {bundle.job_path: _pin(bundle)})
        if readers := history_job.move_together(settings, gh, repo, tree, bundle, _put, all_model_records(settings, domain)):
            raise PublishError(readers[0])
        add_archive_parameter(gh, repo, tree, bundle)
        files = _compare(bundle, tree)
        writes = {f["path"]: f["content"] for f in files if f["status"] in ("new", "changed")}
        if not writes:
            raise PublishError(f"{repo.repo} already has version {bundle.version} of model {model}; nothing to publish")
        writes.update(extra_files or {})
        branch = model_branch_name(repo, bundle)
        existing = gh.find_pull(repo.repo, branch)
        if existing:
            raise PublishError(f"Pull request #{existing['number']} for version {bundle.version} is already open: "
                               f"{existing.get('html_url')}")
        if gh.branch_exists(repo.repo, branch):
            branch = f"{branch}-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"
        published_by = lifecycle.approver_name()
        message = (f"Publish model {bundle.domain}.{bundle.model} v{bundle.version} from PRISM\n\n"
                   f"Spec digest: {bundle.digest}\nLUMEN: {bundle.lumen_version} ({bundle.adapter})\n"
                   f"Published-by: {published_by}\n")
        commit = gh.commit_files(repo.repo, base_sha, writes, message)
        gh.create_branch(repo.repo, branch, commit)
        pull = gh.create_pull(
            repo.repo, head=branch, base=repo.base_branch,
            title=f"PRISM: publish model {bundle.domain}.{bundle.model} v{bundle.version}",
            body=model_pr_body(bundle, repo, files, published_by, meta.get("published_by")))
    except GitHubError as exc:
        _log.error("Publish of model %s.%s to %s failed: %s", domain, model, repo.repo, exc, exc_info=True)
        raise PublishError(str(exc)) from exc
    _log.info("Opened pull request #%s on %s for model %s.%s v%s: %s", pull["number"], repo.repo, domain, model,
              bundle.version, pull.get("html_url"))
    entry = {
        "version": bundle.version, "digest": bundle.digest, "link": repo.name, "repo": repo.repo,
        "base_branch": repo.base_branch, "branch": branch, "commit": commit, "number": pull["number"],
        "url": pull.get("html_url"), "adapter": bundle.adapter, "reason": bundle.reason,
        "lumen_version": bundle.lumen_version, "lumen_source": bundle.lumen_source, "files": sorted(writes),
        "deploy_mode": repo.deploy, "opened_by": published_by, "opened_at": _now(),
        **({"code_lists": bundle.job["code_lists"]} if bundle.job.get("code_lists") else {}),
        **({"keys": bundle.job["compiled"]["keys"]["value"]} if bundle.job["compiled"].get("keys") else {}),
    }
    _model_append(settings, domain, model, entry)
    return {"publish": entry, "status": model_status(settings, domain, model)}


def initialize_model_repo(settings: Settings, domain: str, model: str, repo_name: str | None = None) -> dict[str, Any]:
    """The first commit of an empty repository (D89), from a model's Publish dialog."""
    _, repo, _, _ = _model_bundle(settings, domain, model, None, repo_name)
    return _initialize(settings, domain, repo)


def model_status(settings: Settings, domain: str, model: str) -> dict[str, Any]:
    from prism.core import modelling

    modelling.load_model(settings, domain, model)  # NotFound for an unknown model
    history = model_records(settings, domain, model)
    domain_spec = catalog.load_domain(settings, domain)
    out: dict[str, Any] = {"configured": bool(domain_spec.repositories),
                           "repo": (history[-1]["repo"] if history else
                                    next((r.repo for r in domain_spec.repositories if r.default), None)),
                           "history": list(reversed(history)), "latest": None, "error": None}
    if not history:
        return out
    last = _pull_state(settings, dict(history[-1]), out)
    try:
        now = modelling.load_model(settings, domain, model, prefer_draft=False)[0]
        current = now.spec_version
        last["changed_lists"] = history_job.changed_lists(settings, now, last.get("code_lists") or [])
        last["changed_links"] = history_job.changed_links(settings, now, last.get("keys"))
    except catalog.NotFound:
        current, last["changed_lists"], last["changed_links"] = last["version"], [], []
    last["behind"] = current > last["version"]
    last["current_version"] = current
    out["latest"] = last
    return out
