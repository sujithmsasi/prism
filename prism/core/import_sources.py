"""Where Import existing job gets a script from (D118): an AWS Glue job, or a file in a domain's linked repository.

Read-only and design-time: PRISM reads a Glue job's definition and script with the person's own AWS profile, or a
file from a repository linked on the domain with the GitHub token it already has for publishing. It never starts,
changes or deletes a job, and it never writes to the repository from here. The script then goes through the same
analysis as a pasted one (`legacy_import`).

boto3 is an optional dependency (`pip install -e ".[aws]"`); without it the Glue source explains how to add it.
"""

from __future__ import annotations

import re
from typing import Any

from prism.core import aws_profiles, domain_repos
from prism.core.config import Settings
from prism.core.github_client import GitHubError
from prism.core.legacy_import import MAX_SCRIPT_CHARS

SCRIPT_SUFFIXES = (".py", ".sql")
MAX_JOBS = 500
MAX_FILES = 2000
# Glue's own job arguments: how Glue runs the job, not what the job computes
GLUE_RESERVED = re.compile(
    r"^--(job-language|job-bookmark-option|TempDir|enable-.*|extra-.*|additional-python-modules|python-modules-installer-"
    r"option|datalake-formats|conf|spark-event-logs-path|class|user-jars-first|use-postgres-driver|"
    r"continuous-log-.*|scriptLocation|auto-scale-.*|executor-cores|customer-driver-env-vars|customer-executor-env-vars)$")
SECRETISH = re.compile(r"(password|secret|token|credential|private[_-]?key|api[_-]?key)", re.I)


class SourceError(ValueError):
    """The source cannot be read; the message says what to do and is safe to show."""


# AWS Glue ------------------------------------------------------------------------------------------

def _session(profile: str | None, region: str | None):
    """A boto3 session for the person's profile. Tests replace this function."""
    try:
        import boto3
    except ImportError as exc:
        raise SourceError('Reading Glue jobs needs boto3: pip install -e ".[aws]" (or ".[ai-bedrock]"), then restart '
                          "PRISM") from exc
    if profile:
        known = aws_profiles.get_profile(profile)
        if known is None:
            raise SourceError(f"AWS profile {profile!r} is not in your AWS config")
        session = known.get("session")
        if session and session.get("state") != "signed_in":
            raise SourceError(f"The SSO session of profile {profile!r} has expired. Sign in with: "
                              f"{aws_profiles.login_command(profile)}")
    session = boto3.Session(profile_name=profile or None, region_name=region or None)
    if not session.region_name:
        raise SourceError("Pick a region (the profile has none)")
    return session


def _aws_message(exc: Exception) -> str:
    """A short, safe explanation of an AWS error: its code, never its full text (which can hold account ids)."""
    code = getattr(exc, "response", {}).get("Error", {}).get("Code") if hasattr(exc, "response") else None
    if code in ("AccessDeniedException", "AccessDenied", "UnauthorizedOperation"):
        return "access denied: the profile needs glue:GetJobs, glue:GetJob and s3:GetObject on the script"
    if code == "EntityNotFoundException":
        return "no such job in this account and region"
    if code in ("ExpiredToken", "ExpiredTokenException", "UnrecognizedClientException"):
        return "the AWS session has expired; sign in again"
    if code in ("NoSuchKey", "NoSuchBucket", "404"):
        return "the job's script is not at its script location"
    name = type(exc).__name__
    if name in ("NoCredentialsError", "ProfileNotFound", "SSOTokenLoadError", "UnauthorizedSSOTokenError"):
        return "no AWS credentials for this profile; sign in with SSO or pick another profile"
    if name in ("EndpointConnectionError", "ConnectTimeoutError", "ReadTimeoutError"):
        return "AWS could not be reached from this machine"
    return f"AWS call failed ({code or name})"


def _job_summary(job: dict[str, Any]) -> dict[str, Any]:
    command = job.get("Command") or {}
    modified = job.get("LastModifiedOn")
    return {
        "name": job.get("Name"),
        "description": job.get("Description") or "",
        "kind": command.get("Name"),
        "script_location": command.get("ScriptLocation"),
        "glue_version": job.get("GlueVersion"),
        "worker_type": job.get("WorkerType"),
        "workers": job.get("NumberOfWorkers"),
        "last_modified": modified.isoformat() if hasattr(modified, "isoformat") else modified,
    }


def list_glue_jobs(profile: str | None, region: str | None, search: str = "") -> dict[str, Any]:
    """Spark and Python shell jobs in the account and region, by name. Streaming and Ray jobs are left out."""
    session = _session(profile, region)
    try:
        glue = session.client("glue")
        jobs: list[dict[str, Any]] = []
        token = None
        while len(jobs) < MAX_JOBS:
            page = glue.get_jobs(**({"NextToken": token} if token else {}))
            jobs += page.get("Jobs", [])
            token = page.get("NextToken")
            if not token:
                break
    except SourceError:
        raise
    except Exception as exc:  # noqa: BLE001 - every AWS failure becomes a short, safe message
        raise SourceError(_aws_message(exc)) from exc
    needle = search.strip().lower()
    out = [_job_summary(j) for j in jobs if (j.get("Command") or {}).get("Name") in ("glueetl", "pythonshell")
           and (not needle or needle in (j.get("Name") or "").lower())]
    out.sort(key=lambda j: j["name"] or "")
    return {"region": session.region_name, "profile": profile, "jobs": out[:MAX_JOBS],
            "truncated": len(jobs) >= MAX_JOBS}


def _split_s3(uri: str) -> tuple[str, str]:
    m = re.match(r"^s3a?://([^/]+)/(.+)$", uri or "")
    if not m:
        raise SourceError(f"the job's script location is not an S3 path: {uri!r}")
    return m.group(1), m.group(2)


def job_arguments(default_arguments: dict[str, str]) -> list[dict[str, Any]]:
    """The job's own arguments (Glue's are left out), with secret-looking values masked."""
    out = []
    for name, value in sorted((default_arguments or {}).items()):
        if GLUE_RESERVED.match(name):
            continue
        masked = bool(SECRETISH.search(name))
        out.append({"name": name.lstrip("-"), "value": "****" if masked else str(value), "masked": masked})
    return out


def fetch_glue_job(profile: str | None, region: str | None, name: str) -> dict[str, Any]:
    """A Glue job's script (read from its S3 script location) and its own default arguments."""
    if not name or not re.match(r"^[\w.\-]{1,255}$", name):
        raise SourceError("pick a Glue job")
    session = _session(profile, region)
    try:
        job = session.client("glue").get_job(JobName=name)["Job"]
        summary = _job_summary(job)
        bucket, key = _split_s3(summary["script_location"] or "")
        if not key.endswith(SCRIPT_SUFFIXES):
            raise SourceError(f"the job's script is not a .py or .sql file: {key.rsplit('/', 1)[-1]}")
        body = session.client("s3").get_object(Bucket=bucket, Key=key)["Body"].read(MAX_SCRIPT_CHARS + 1)
    except SourceError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SourceError(_aws_message(exc)) from exc
    if len(body) > MAX_SCRIPT_CHARS:
        raise SourceError(f"the script is longer than {MAX_SCRIPT_CHARS} characters")
    return {
        "script": body.decode("utf-8", errors="replace"),
        "filename": key.rsplit("/", 1)[-1],
        "source": {"kind": "glue_job", "name": name, "region": session.region_name, "profile": profile,
                   **{k: summary[k] for k in ("script_location", "glue_version", "worker_type", "workers",
                                              "last_modified")}},
        "arguments": job_arguments(job.get("DefaultArguments") or {}),
    }


# Linked repository -----------------------------------------------------------------------------------

def _link(settings: Settings, domain: str, repo: str):
    for link in domain_repos.links(settings, domain):
        if link.repo == repo:
            return link
    raise SourceError(f"{repo} is not linked to domain {domain}; link it on the domain first")


def repo_files(settings: Settings, domain: str, repo: str, search: str = "") -> dict[str, Any]:
    """The .py and .sql files on the linked repository's base branch."""
    link = _link(settings, domain, repo)
    try:
        client = domain_repos.client(settings)
        sha = client.branch_sha(link.repo, link.base_branch)
        tree = client.tree(link.repo, sha)
    except GitHubError as exc:
        raise SourceError(str(exc)) from exc
    needle = search.strip().lower()
    files = sorted(p for p in tree if p.endswith(SCRIPT_SUFFIXES) and (not needle or needle in p.lower()))
    return {"repo": link.repo, "branch": link.base_branch, "commit": sha, "files": files[:MAX_FILES],
            "truncated": len(files) > MAX_FILES}


def fetch_repo_file(settings: Settings, domain: str, repo: str, path: str) -> dict[str, Any]:
    """One script from the linked repository's base branch."""
    link = _link(settings, domain, repo)
    if not path.endswith(SCRIPT_SUFFIXES) or ".." in path.split("/"):
        raise SourceError("pick a .py or .sql file")
    try:
        client = domain_repos.client(settings)
        sha = client.branch_sha(link.repo, link.base_branch)
        tree = client.tree(link.repo, sha)
        if path not in tree:
            raise SourceError(f"{path} is not on {link.base_branch}")
        text = client.blob_text(link.repo, tree[path])
    except GitHubError as exc:
        raise SourceError(str(exc)) from exc
    if len(text) > MAX_SCRIPT_CHARS:
        raise SourceError(f"the script is longer than {MAX_SCRIPT_CHARS} characters")
    return {"script": text, "filename": path.rsplit("/", 1)[-1],
            "source": {"kind": "repo_file", "repo": link.repo, "branch": link.base_branch, "path": path,
                       "commit": sha},
            "arguments": []}
