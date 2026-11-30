"""Read AWS profiles and SSO session status from the local AWS files, with the standard library only (D40).

PRISM never reads or returns secrets from here: only profile names, kinds, regions, and the expiry time of
an SSO token. Account ids are masked. The AWS CLI is optional; without it, the person gets the command.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import shutil
import subprocess
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

AWS_CLI_INSTALL = "https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html"


def _home() -> Path:
    # The same home the AWS CLI and botocore use: HOME on macOS and Linux, USERPROFILE on Windows.
    return Path(os.path.expanduser("~"))


def config_path() -> Path:
    return Path(os.environ.get("AWS_CONFIG_FILE") or _home() / ".aws" / "config")


def credentials_path() -> Path:
    return Path(os.environ.get("AWS_SHARED_CREDENTIALS_FILE") or _home() / ".aws" / "credentials")


def sso_cache_dir() -> Path:
    return _home() / ".aws" / "sso" / "cache"


def _read(path: Path) -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(default_section="__none__")
    if path.exists():
        try:
            parser.read(path, encoding="utf-8")
        except (configparser.Error, UnicodeDecodeError):
            pass  # a broken AWS file should not break the Settings page; status explains missing profiles
    return parser


def mask_account(account: str | None) -> str | None:
    if not account:
        return None
    return f"••••••••{account[-4:]}" if len(account) > 4 else "••••"


def list_profiles(now: datetime | None = None) -> list[dict[str, Any]]:
    """Profiles from the AWS config and credentials files: name, kind (sso or static), region, SSO status."""
    config = _read(config_path())
    creds = _read(credentials_path())
    sessions = {s.removeprefix("sso-session ").strip(): dict(config.items(s))
                for s in config.sections() if s.startswith("sso-session ")}
    out: dict[str, dict[str, Any]] = {}
    for section in config.sections():
        if section.startswith("sso-session "):
            continue
        name = section.removeprefix("profile ").strip() if section != "default" else "default"
        values = dict(config.items(section))
        session_name = values.get("sso_session")
        session = sessions.get(session_name or "", {})
        start_url = values.get("sso_start_url") or session.get("sso_start_url")
        sso = bool(start_url or session_name)
        profile = {
            "name": name,
            "kind": "sso" if sso else ("static" if creds.has_section(name) else "other"),
            "region": values.get("region"),
            "sso_session": session_name,
            "sso_region": values.get("sso_region") or session.get("sso_region"),
            "account": mask_account(values.get("sso_account_id")),
            "role_name": values.get("sso_role_name"),
            "has_start_url": bool(start_url),
        }
        profile["session"] = sso_status(session_name, start_url, now) if sso else None
        out[name] = profile
    for name in creds.sections():
        out.setdefault(name, {"name": name, "kind": "static", "region": None, "sso_session": None,
                              "sso_region": None, "account": None, "role_name": None, "has_start_url": False,
                              "session": None})
    return sorted(out.values(), key=lambda p: (p["name"] != "default", p["name"].lower()))


def get_profile(name: str, now: datetime | None = None) -> dict[str, Any] | None:
    return next((p for p in list_profiles(now) if p["name"] == name), None)


def _cache_names(session_name: str | None, start_url: str | None) -> list[str]:
    """The AWS CLI names the token cache file by the SHA-1 of the session name (or the start URL, legacy)."""
    names = []
    for key in (session_name, start_url):
        if key:
            names.append(hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")
    return names


def _parse_time(value: str) -> datetime | None:
    text = value.strip().replace("UTC", "+00:00")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        t = datetime.fromisoformat(text)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def sso_status(session_name: str | None, start_url: str | None, now: datetime | None = None) -> dict[str, Any]:
    """signed_in, expired or not_signed_in, with the expiry time. Reads only expiresAt, never the token."""
    now = now or datetime.now(timezone.utc)
    for name in _cache_names(session_name, start_url):
        path = sso_cache_dir() / name
        if not path.exists():
            continue
        try:
            expires = _parse_time(str(json.loads(path.read_text(encoding="utf-8")).get("expiresAt", "")))
        except (OSError, ValueError):
            expires = None
        if expires is None:
            continue
        seconds = int((expires - now).total_seconds())
        return {"state": "signed_in" if seconds > 0 else "expired", "expires_at": expires.isoformat(),
                "seconds_left": max(seconds, 0)}
    return {"state": "not_signed_in", "expires_at": None, "seconds_left": 0}


def aws_cli() -> str | None:
    return shutil.which("aws")


def login_command(profile: str) -> str:
    return f"aws sso login --profile {profile}"


# SSO sign-in as a background job: runs the AWS CLI, which opens the browser for the device code. -------------

_jobs: dict[str, dict[str, Any]] = {}
_jobs_lock = threading.Lock()


def start_sso_login(profile: str, runner=None) -> dict[str, Any]:
    """Start `aws sso login --profile <name>` and return a job; poll it with sso_login_job(id)."""
    job_id = uuid.uuid4().hex[:12]
    job: dict[str, Any] = {"id": job_id, "profile": profile, "state": "running", "output": [], "code": None,
                           "url": None, "command": login_command(profile), "message": None}
    cli = aws_cli()
    if cli is None and runner is None:
        job.update(state="cli_missing", message="The AWS CLI is not installed or not on PATH. Run the command "
                   "yourself in a terminal where it is installed, or install it first.", install_url=AWS_CLI_INSTALL)
        with _jobs_lock:
            _jobs[job_id] = job
        return dict(job)
    with _jobs_lock:
        _jobs[job_id] = job
    thread = threading.Thread(target=_run_login, args=(job, cli, runner), daemon=True)
    thread.start()
    return dict(job)


def _run_login(job: dict[str, Any], cli: str | None, runner) -> None:
    try:
        if runner is not None:
            lines, code = runner(job["profile"])
        else:
            proc = subprocess.Popen([cli, "sso", "login", "--profile", job["profile"]], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            lines = []
            assert proc.stdout is not None
            for line in proc.stdout:
                lines.append(line.rstrip())
                _note_line(job, line)
            code = proc.wait(timeout=900)
        for line in lines:
            _note_line(job, line)
        job["state"] = "succeeded" if code == 0 else "failed"
        job["message"] = "Signed in." if code == 0 else "The sign-in did not complete (cancelled or timed out)."
    except Exception as exc:  # never leave the job running
        job["state"] = "failed"
        job["message"] = f"The sign-in could not run: {type(exc).__name__}."


def _note_line(job: dict[str, Any], line: str) -> None:
    import re

    text = line.strip()
    if not text or text in job["output"]:
        return
    job["output"] = (job["output"] + [text])[-20:]
    code = re.search(r"\b([A-Z0-9]{4}-[A-Z0-9]{4})\b", text)
    if code:
        job["code"] = code.group(1)
    url = re.search(r"https://\S+", text)
    if url and not job["url"]:
        job["url"] = url.group(0)


def sso_login_job(job_id: str) -> dict[str, Any]:
    with _jobs_lock:
        job = _jobs.get(job_id)
    if job is None:
        raise LookupError(f"sign-in job {job_id!r} not found")
    return dict(job)
