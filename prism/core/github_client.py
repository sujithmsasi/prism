"""A small GitHub REST client for publishing to domain repositories (D86).

Standard library only (urllib), so PRISM needs no new dependency. It covers what Publish to domain repo uses:
read a repository and a branch, read a tree, write a tree, commit and branch through the Git Data API, open a
pull request, and read a pull request with its checks. The token comes from an environment variable and is never
returned or logged. `api_url` points at GitHub Enterprise Server when the organisation uses one.

Every call is logged to the app log (D89) as `prism.github`: method, path, status and time at DEBUG, and a failed
call at WARNING with GitHub's own message and the permission headers GitHub sends back
(`X-Accepted-GitHub-Permissions`, the classic token's scopes), never the request headers.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_API_URL = "https://api.github.com"
API_VERSION = "2022-11-28"
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
_HINT_HEADERS = ("X-Accepted-GitHub-Permissions", "X-OAuth-Scopes", "X-Accepted-OAuth-Scopes", "X-GitHub-Request-Id")

_log = logging.getLogger("prism.github")


class GitHubError(RuntimeError):
    """A GitHub call that failed; the message is safe to show (no token, no response headers)."""

    def __init__(self, message: str, status: int | None = None, github_message: str = ""):
        super().__init__(message)
        self.status = status
        self.github_message = github_message

    @property
    def empty_repo(self) -> bool:
        """GitHub answers 409 "Git Repository is empty." to the Git Data API until a repository has a commit."""
        return self.status == 409 and "empty" in f"{self.github_message} {self}".lower()


def blob_sha(content: str) -> str:
    """Git's object id for a file with this text: lets PRISM tell an unchanged file without downloading it."""
    data = content.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class GitHubClient:
    def __init__(self, token: str, api_url: str = DEFAULT_API_URL, timeout: float = 20.0):
        if not token:
            raise GitHubError("No GitHub token is set")
        from prism.core import app_log

        app_log.register_secret(token)
        self._token = token
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        # A classic token's scopes, from the X-OAuth-Scopes header GitHub sends on every answer; None for a
        # fine-grained token or a GitHub App, which have permissions instead (D89).
        self.scopes: set[str] | None = None

    def _note_scopes(self, headers) -> None:
        raw = headers.get("X-OAuth-Scopes") if headers is not None else None
        if raw is not None:
            self.scopes = {s.strip() for s in raw.split(",") if s.strip()}

    def lacks_workflow_scope(self) -> bool:
        """True when this is a classic token whose scopes are known and do not include `workflow`."""
        return self.scopes is not None and "workflow" not in self.scopes

    # Transport ---------------------------------------------------------------------------------------------

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None,
                 query: dict[str, Any] | None = None) -> Any:
        url = f"{self.api_url}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "prism-domain-publish",
            **({"Content-Type": "application/json"} if data is not None else {}),
        })
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 (https URL from config)
                raw = resp.read()
                status = getattr(resp, "status", 200)
                self._note_scopes(getattr(resp, "headers", None))
        except urllib.error.HTTPError as exc:
            self._note_scopes(exc.headers)
            ms = int((time.monotonic() - started) * 1000)
            message = _message(exc)
            hints = {h: exc.headers.get(h) for h in _HINT_HEADERS if exc.headers is not None and exc.headers.get(h)}
            _log.warning("GitHub %s %s -> %s in %d ms: %s%s", method, path, exc.code, ms, message or exc.reason,
                         "".join(f"; {k}: {v}" for k, v in hints.items()))
            accepted = hints.get("X-Accepted-GitHub-Permissions") or hints.get("X-Accepted-OAuth-Scopes")
            raise GitHubError(_explain(exc.code, path, message, method, accepted), exc.code, message) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            _log.warning("GitHub %s %s could not connect to %s: %s", method, path, self.api_url, reason)
            raise GitHubError(f"Could not reach GitHub at {self.api_url}: {reason}") from None
        _log.debug("GitHub %s %s -> %s in %d ms", method, path, status, int((time.monotonic() - started) * 1000))
        return json.loads(raw) if raw else None

    # Reads -------------------------------------------------------------------------------------------------

    def get_repo(self, repo: str) -> dict[str, Any]:
        return self._request("GET", f"/repos/{repo}")

    def branch_sha(self, repo: str, branch: str) -> str:
        ref = self._request("GET", f"/repos/{repo}/git/ref/heads/{urllib.parse.quote(branch, safe='/')}")
        return ref["object"]["sha"]

    def branch_exists(self, repo: str, branch: str) -> bool:
        try:
            self.branch_sha(repo, branch)
            return True
        except GitHubError as exc:
            if exc.status == 404:
                return False
            raise

    def list_branches(self, repo: str, limit: int = 1) -> list[str]:
        """Branch names (an empty repository has none)."""
        data = self._request("GET", f"/repos/{repo}/branches", query={"per_page": limit})
        return [b.get("name") for b in data or []]

    def tree(self, repo: str, commit_sha: str) -> dict[str, str]:
        """Every file at a commit, path -> blob sha."""
        commit = self._request("GET", f"/repos/{repo}/git/commits/{commit_sha}")
        tree = self._request("GET", f"/repos/{repo}/git/trees/{commit['tree']['sha']}", query={"recursive": "1"})
        return {e["path"]: e["sha"] for e in tree.get("tree", []) if e.get("type") == "blob"}

    def blob_text(self, repo: str, sha: str) -> str:
        """A file's text by its blob sha (from tree), for job configs PRISM reads back before it updates them."""
        blob = self._request("GET", f"/repos/{repo}/git/blobs/{sha}")
        raw = blob.get("content") or ""
        if blob.get("encoding") == "base64":
            return base64.b64decode(raw).decode("utf-8")
        return raw

    def releases(self, repo: str) -> list[dict[str, Any]]:
        """The newest 100 releases, with their tag, date and attached files."""
        return self._request("GET", f"/repos/{repo}/releases", query={"per_page": 100}) or []

    def file_bytes(self, repo: str, path: str, ref: str) -> bytes:
        """A file as it is at a branch or tag."""
        found = self._request("GET", f"/repos/{repo}/contents/{urllib.parse.quote(path)}", query={"ref": ref})
        return base64.b64decode(found["content"])

    def find_pull(self, repo: str, head_branch: str, state: str = "open") -> dict[str, Any] | None:
        owner = repo.split("/")[0]
        pulls = self._request("GET", f"/repos/{repo}/pulls", query={"head": f"{owner}:{head_branch}", "state": state})
        return pulls[0] if pulls else None

    def get_pull(self, repo: str, number: int) -> dict[str, Any]:
        return self._request("GET", f"/repos/{repo}/pulls/{int(number)}")

    def check_runs(self, repo: str, sha: str) -> list[dict[str, Any]]:
        data = self._request("GET", f"/repos/{repo}/commits/{sha}/check-runs", query={"per_page": 100})
        return [{"name": r.get("name"), "status": r.get("status"), "conclusion": r.get("conclusion"),
                 "url": r.get("html_url")} for r in (data or {}).get("check_runs", [])]

    # Writes ------------------------------------------------------------------------------------------------

    def commit_files(self, repo: str, base_sha: str, files: dict[str, str], message: str) -> str:
        """One commit on top of base_sha that writes these files (path -> text). Returns the commit sha."""
        base = self._request("GET", f"/repos/{repo}/git/commits/{base_sha}")
        entries = [{"path": p, "mode": "100644", "type": "blob", "content": c} for p, c in sorted(files.items())]
        try:
            tree = self._request("POST", f"/repos/{repo}/git/trees", {"base_tree": base["tree"]["sha"], "tree": entries})
        except GitHubError as exc:
            workflows = [p for p in sorted(files) if p.startswith(".github/workflows/")]
            if exc.status == 404 and workflows:
                raise GitHubError(workflow_refusal(repo, workflows, self.scopes), 404, exc.github_message) from None
            raise
        commit = self._request("POST", f"/repos/{repo}/git/commits",
                               {"message": message, "tree": tree["sha"], "parents": [base_sha]})
        return commit["sha"]

    def probe_write(self, repo: str) -> None:
        """Proves the token can write to the repository without changing any branch: it stores a small blob that
        no commit points to (GitHub cleans those up). Raises GitHubError when writing is refused."""
        self._request("POST", f"/repos/{repo}/git/blobs", {"content": "PRISM write check\n", "encoding": "utf-8"})

    def create_first_commit(self, repo: str, branch: str, path: str, content: str, message: str) -> str:
        """The first commit of an empty repository, through the contents API (the Git Data API refuses an empty
        repository). It lands on the repository's default branch; `branch` is created there too when it differs.
        Returns the commit sha."""
        info = self.get_repo(repo)
        body = {"message": message, "content": base64.b64encode(content.encode("utf-8")).decode("ascii")}
        done = self._request("PUT", f"/repos/{repo}/contents/{urllib.parse.quote(path)}", body)
        sha = done["commit"]["sha"]
        if branch and branch != info.get("default_branch"):
            self.create_branch(repo, branch, sha)
        return sha

    def create_branch(self, repo: str, branch: str, sha: str) -> None:
        self._request("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})

    def create_pull(self, repo: str, *, head: str, base: str, title: str, body: str) -> dict[str, Any]:
        return self._request("POST", f"/repos/{repo}/pulls",
                             {"head": head, "base": base, "title": title, "body": body, "maintainer_can_modify": True})


def workflow_refusal(repo: str, workflows: list[str], scopes: set[str] | None) -> str:
    """Why GitHub answered 404 to a commit that adds a workflow file: GitHub refuses workflow files from a token
    without the workflow scope (classic) or the Workflows permission (fine-grained), and says so only as 404."""
    files = ", ".join(workflows)
    fix = ("turn off the checks and deploy workflow on the domain's repository link (Edit domain) to publish without "
           "them")
    if scopes is not None and "workflow" not in scopes:
        has = ", ".join(sorted(scopes)) or "none"
        return (f"GitHub refused the commit to {repo} because it adds a workflow file ({files}) and the classic token "
                f"lacks the workflow scope (its scopes: {has}). GitHub answers 404 here, not 403. Edit the token on "
                f"GitHub, tick workflow, and publish again; or {fix}")
    return (f"GitHub refused the commit to {repo} (404). It adds a workflow file ({files}), which GitHub refuses from "
            f"a token without the workflow scope (classic token) or the Workflows: Read and write permission "
            f"(fine-grained token); a token that cannot write to {repo} at all gets the same 404. Give the token "
            f"those, or {fix}")


def _message(exc: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(exc.read() or b"{}")
    except (ValueError, OSError):
        return ""
    msg = str(body.get("message") or "")
    errors = body.get("errors") or []
    detail = "; ".join(str(e.get("message") or e.get("code") or "") for e in errors if isinstance(e, dict))
    return f"{msg} ({detail})" if detail else msg


def _repo_of(path: str) -> str:
    parts = path.split("/")
    return "/".join(parts[2:4]) if len(parts) > 3 and parts[1] == "repos" else path


def _explain(status: int, path: str, message: str, method: str = "GET", accepted: str | None = None) -> str:
    needs = f" GitHub says this call needs: {accepted}." if accepted else ""
    repo = _repo_of(path)
    if status == 404 and method in WRITE_METHODS:
        return (f"GitHub refused to write to {repo}: the API call {method} {path} answered 404 (\"/repos/\" is part of "
                f"GitHub's API path, not of the repository name). The token can read {repo} but cannot write to it: "
                f"GitHub answers 404 rather than 403 when a token lacks access. Give the "
                f"token write access to {repo}: a fine-grained token needs the repository under Repository access "
                f"with Contents and Pull requests set to Read and write (Workflows too, for workflow files); a "
                f"classic token needs the repo scope.{needs}")
    if status == 409 and "empty" in message.lower():
        return (f"{repo} is empty: it has no commits yet, so there is no branch to open a pull request into. "
                f"Create the first commit from Publish to domain repo, or push any commit to it")
    if status == 401:
        return "GitHub refused the token (401): it is wrong or expired"
    if status == 403 and "workflow" in message.lower():
        return ("GitHub refused to write a workflow file (403): give the token the Workflows permission, or turn "
                "off 'Add the deploy workflow' for this domain")
    if status == 403:
        return f"GitHub refused the request (403): the token lacks permission for {path}. {message}{needs}".strip()
    if status == 404:
        return (f"Not found on GitHub (404): the API call {method} {path} found nothing. Check that {repo} exists "
                f"and that the token can see it (a fine-grained token must list it under Repository access)")
    if status == 422:
        return f"GitHub rejected the request (422): {message}"
    return f"GitHub returned {status} for {path}: {message}".strip()
