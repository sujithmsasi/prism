"""GitHub access for Publish to domain repo (D86), and the overview of the repositories domains link.

Each domain links one or more GitHub repositories on the domain itself (DomainSpec.repositories, edited in New
domain and Edit domain). This module holds what is not per domain: the GitHub token, which lives in an
environment variable (PRISM_GITHUB_TOKEN by default, or .env) and is write-only from the UI like the Anthropic API
key (D40), the API URL (GitHub Enterprise Server when needed), the connection test and the client.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

import yaml
from pydantic import ValidationError

from prism.core import app_log, llm, settings_store
from prism.core.config import Settings
from prism.core.github_client import DEFAULT_API_URL, GitHubClient, GitHubError, workflow_refusal
from prism.core.repo_link import IAC_TARGETS, DomainRepository

_log = logging.getLogger("prism.github")

TOKEN = re.compile(r"^[A-Za-z0-9_\-.]{20,400}$")


class RegistryError(settings_store.SettingsError):
    """A setting that cannot be saved; the message is safe to show."""


def _yaml(path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def _config(settings: Settings) -> dict[str, Any]:
    name = "config.yaml" if (settings.root / "config.yaml").exists() else "config.example.yaml"
    return _yaml(settings.root / name)


def github_settings(settings: Settings) -> dict[str, str]:
    raw = _config(settings).get("github") or {}
    return {"api_url": str(raw.get("api_url") or DEFAULT_API_URL).rstrip("/"),
            "token_env": str(raw.get("token_env") or "PRISM_GITHUB_TOKEN")}


def first_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    field = ".".join(str(p) for p in err.get("loc", ()))
    msg = err.get("msg", "").removeprefix("Value error, ")
    return f"{field}: {msg}" if field else msg


def links(settings: Settings, domain: str) -> list[DomainRepository]:
    from prism.core import catalog  # catalog imports a lot; keep this module light

    return list(catalog.load_domain(settings, domain).repositories)


def overview(settings: Settings) -> list[dict[str, Any]]:
    """Every domain with the repositories it links, for Settings > Domain repositories."""
    from prism.core import domain_store

    out = []
    for domain in sorted(domain_store.domain_files(settings)):
        try:
            repos = links(settings, domain)
        except Exception:  # one broken domain file must not hide the others (D72)
            continue
        out.append({"domain": domain, "repositories": [r.model_dump() for r in repos]})
    return out


# Token ---------------------------------------------------------------------------------------------------------

def token(settings: Settings) -> str | None:
    llm.load_dotenv(settings.root)
    return os.environ.get(github_settings(settings)["token_env"]) or None


def set_token(settings: Settings, value: str | None) -> dict[str, Any]:
    if not settings_store.ui_editable(settings):
        raise settings_store.SettingsLocked("Settings are read-only here (settings.ui_editable is false in config.yaml)")
    value = (value or "").strip()
    if value and not TOKEN.match(value):
        raise RegistryError("That does not look like a GitHub token (letters, digits, - _ . only, no spaces)")
    settings_store.write_env_value(settings, github_settings(settings)["token_env"], value or None)
    return view(settings)


def view(settings: Settings) -> dict[str, Any]:
    gh = github_settings(settings)
    llm.load_dotenv(settings.root)
    return {
        "editable": settings_store.ui_editable(settings),
        "domains": overview(settings),
        "defaults": DomainRepository(repo="owner/name").model_dump(exclude={"repo"}),
        "iac_targets": list(IAC_TARGETS),
        "api_url": gh["api_url"],
        "token": settings_store.api_key_view(settings, gh["token_env"]),
    }


def client(settings: Settings) -> GitHubClient:
    """The GitHub client for publishing. Tests replace this function with a fake."""
    value = token(settings)
    if not value:
        raise GitHubError(f"No GitHub token: set {github_settings(settings)['token_env']} in Settings > Domain repositories")
    app_log.register_secret(value)
    return GitHubClient(value, github_settings(settings)["api_url"])


def test_connection(settings: Settings, values: dict[str, Any]) -> dict[str, Any]:
    """Token set, repository reachable with write access, base branch present. Stops at the first failure."""
    steps: list[dict[str, Any]] = []

    def step(name: str, ok: bool, detail: str) -> bool:
        steps.append({"name": name, "ok": ok, "detail": detail})
        return ok

    def finish() -> dict[str, Any]:
        ok = bool(steps) and all(s["ok"] for s in steps)
        failed = next((s for s in steps if not s["ok"]), None)
        return {"ok": ok, "steps": steps, "message": "Ready to publish" if ok else (failed or {}).get("detail")}

    try:
        repo = DomainRepository.model_validate(values or {})
    except ValidationError as exc:
        step("config", False, first_error(exc))
        return finish()
    try:
        gh = client(settings)
    except GitHubError as exc:
        step("token", False, str(exc))
        return finish()
    step("token", True, "GitHub token is set")
    try:
        info = gh.get_repo(repo.repo)
    except GitHubError as exc:
        step("repository", False, str(exc))
        return finish()
    perms = info.get("permissions") or {}
    if not step("repository", bool(perms.get("push", True)),
                f"{repo.repo} is reachable" + ("" if perms.get("push", True) else ", but the token cannot push to it")):
        return finish()
    try:
        exists = gh.branch_exists(repo.repo, repo.base_branch)
        if not exists and not gh.list_branches(repo.repo, 1):
            step("branch", False, f"{repo.repo} is empty: it has no commits yet, so there is no {repo.base_branch} "
                                  f"branch. Create the first commit from Publish to domain repo, or push any commit")
            return finish()
    except GitHubError as exc:
        if exc.empty_repo:
            step("branch", False, f"{repo.repo} is empty: it has no commits yet. Create the first commit from "
                                  f"Publish to domain repo, or push any commit")
        else:
            step("branch", False, str(exc))
        return finish()
    if not step("branch", exists, f"Branch {repo.base_branch} exists" if exists else
                f"Branch {repo.base_branch} not found (the repository default is {info.get('default_branch', '?')})"):
        return finish()
    # The repository's `permissions` describe the person's role, not what the token may do: a fine-grained token
    # that does not include this repository still reads a public one. So try a write that changes no branch (D89).
    try:
        gh.probe_write(repo.repo)
    except GitHubError as exc:
        _log.warning("Write check on %s failed: %s", repo.repo, exc)
        step("write", False, str(exc))
        return finish()
    step("write", True, f"The token can write to {repo.repo}")
    # A classic token without the workflow scope can write files but not workflow files, and GitHub refuses the whole
    # commit with a 404. PRISM adds workflow files until the repository has them (D87), so check the scope now.
    if getattr(gh, "lacks_workflow_scope", lambda: False)():
        wanted = _workflow_paths(repo)
        try:
            present = set(gh.tree(repo.repo, gh.branch_sha(repo.repo, repo.base_branch))) if wanted else set()
        except GitHubError:
            present = set()
        missing = [p for p in wanted if p not in present]
        if missing:
            step("workflow", False, workflow_refusal(repo.repo, missing, gh.scopes))
            return finish()
    return finish()


def _workflow_paths(repo: DomainRepository) -> list[str]:
    """The workflow files Publish adds to this repository when they are missing (D86, D87)."""
    from prism.core import job_bundle

    paths = []
    if repo.include_checks:
        paths.append(job_bundle.CHECKS_WORKFLOW_PATH)
    if repo.include_workflow and repo.deploy == "github_actions":
        paths.append(job_bundle.WORKFLOW_PATH)
    return paths
