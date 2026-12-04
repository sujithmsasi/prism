"""A small GitHub REST client for publishing to domain repositories (D86).

Standard library only (urllib), so PRISM needs no new dependency. It covers what Publish to domain repo uses:
read a repository and a branch, read a tree, write a tree, commit and branch through the Git Data API, open a
pull request, and read a pull request with its checks. The token comes from an environment variable and is never
returned or logged. `api_url` points at GitHub Enterprise Server when the organisation uses one.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_API_URL = "https://api.github.com"
API_VERSION = "2022-11-28"


class GitHubError(RuntimeError):
    """A GitHub call that failed; the message is safe to show (no token, no response headers)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def blob_sha(content: str) -> str:
    """Git's object id for a file with this text: lets PRISM tell an unchanged file without downloading it."""
    data = content.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class GitHubClient:
    def __init__(self, token: str, api_url: str = DEFAULT_API_URL, timeout: float = 20.0):
        if not token:
            raise GitHubError("No GitHub token is set")
        self._token = token
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout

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
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 (https URL from config)
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            raise GitHubError(_explain(exc.code, path, _message(exc)), exc.code) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise GitHubError(f"Could not reach GitHub at {self.api_url}: {reason}") from None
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

    def tree(self, repo: str, commit_sha: str) -> dict[str, str]:
        """Every file at a commit, path -> blob sha."""
        commit = self._request("GET", f"/repos/{repo}/git/commits/{commit_sha}")
        tree = self._request("GET", f"/repos/{repo}/git/trees/{commit['tree']['sha']}", query={"recursive": "1"})
        return {e["path"]: e["sha"] for e in tree.get("tree", []) if e.get("type") == "blob"}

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
        tree = self._request("POST", f"/repos/{repo}/git/trees", {"base_tree": base["tree"]["sha"], "tree": entries})
        commit = self._request("POST", f"/repos/{repo}/git/commits",
                               {"message": message, "tree": tree["sha"], "parents": [base_sha]})
        return commit["sha"]

    def create_branch(self, repo: str, branch: str, sha: str) -> None:
        self._request("POST", f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})

    def create_pull(self, repo: str, *, head: str, base: str, title: str, body: str) -> dict[str, Any]:
        return self._request("POST", f"/repos/{repo}/pulls",
                             {"head": head, "base": base, "title": title, "body": body, "maintainer_can_modify": True})


def _message(exc: urllib.error.HTTPError) -> str:
    try:
        body = json.loads(exc.read() or b"{}")
    except (ValueError, OSError):
        return ""
    msg = str(body.get("message") or "")
    errors = body.get("errors") or []
    detail = "; ".join(str(e.get("message") or e.get("code") or "") for e in errors if isinstance(e, dict))
    return f"{msg} ({detail})" if detail else msg


def _explain(status: int, path: str, message: str) -> str:
    if status == 401:
        return "GitHub refused the token (401): it is wrong or expired"
    if status == 403 and "workflow" in message.lower():
        return ("GitHub refused to write a workflow file (403): give the token the Workflows permission, or turn "
                "off 'Add the deploy workflow' for this domain")
    if status == 403:
        return f"GitHub refused the request (403): the token lacks permission for {path}. {message}".strip()
    if status == 404:
        return f"Not found on GitHub (404): {path}. Check the repository name and that the token can see it"
    if status == 422:
        return f"GitHub rejected the request (422): {message}"
    return f"GitHub returned {status} for {path}: {message}".strip()
