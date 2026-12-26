"""Which LUMEN releases exist, and what each one can do (D90, D186).

LUMEN publishes a file, lumen-release.json, with every release. PRISM reads those files from one place, set in
Settings > LUMEN releases (settings.local.yaml, else `lumen.releases_from` in config.yaml):

- `owner/name`: the releases of LUMEN's GitHub repository, read with the GitHub token PRISM publishes with
- `s3://bucket/lumen`: the bucket LUMEN's own pipeline fills (index.json, <version>/lumen-release.json)
- a folder with the same files as the bucket, for a machine that can reach neither

The last list read is kept in warehouse/_prism/lumen/releases.json, so PRISM works offline. Before the first read,
the list that came with PRISM (lumen_releases.json beside this file) answers. PRISM looks again by itself every few
hours, in the background. A new release is only shown: nothing here changes the release a domain or a job uses (D96).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from typing import Any

import yaml

from prism.core import aws_profiles, llm, settings_store
from prism.core.config import Settings
from prism.core.github_client import GitHubError
from prism.core.repo_link import REPO, lumen_release

_log = logging.getLogger("prism.lumen")

BUILT_IN = Path(__file__).with_name("lumen_releases.json")
LOCAL_KEY = "lumen"
CONTRACT = "lumen-release/v1"
CASES_CONTRACT = "prism-shared-cases/v1"  # the pack of shared test cases a release may list (D221)
FILE_NAME = "lumen-release.json"
FILE_IN_REPO = f"src/lumen/_release/{FILE_NAME}"  # the same bytes as the file attached to the GitHub release
RELEASE = re.compile(r"^v?(\d+\.\d+\.\d+)$")
REPO_URL = re.compile(r"^(?:https?://[^/\s]+/|git@[^:\s]+:)([^/\s]+/[^/\s]+?)(?:\.git)?/?$")
S3 = re.compile(r"^s3://([a-z0-9][a-z0-9.-]{1,61}[a-z0-9])(?:/([A-Za-z0-9!_.'()=/-]*))?$")
LOOK_EVERY = timedelta(hours=6)
RETRY_AFTER = timedelta(minutes=30)  # after a look that failed
KEEP_TEXT = 500  # characters of a release note shown
_file_lock = threading.Lock()
_looking: set[Path] = set()


class ReleasesError(settings_store.SettingsError):
    """The releases cannot be read, or the place cannot be saved; the message is safe to show."""


# Where to look ---------------------------------------------------------------------------------------------------

def parse_location(value: str) -> tuple[str, str]:
    """(kind, location) of what a person typed: github, s3 or folder."""
    value = value.strip()
    if value.startswith("s3://"):
        m = S3.match(value)
        if not m or ".." in value:
            raise ReleasesError("The S3 location looks like s3://bucket/lumen")
        return "s3", f"s3://{m.group(1)}/{(m.group(2) or 'lumen').strip('/')}"
    if Path(value).is_absolute() or PureWindowsPath(value).is_absolute():
        return "folder", value
    m = REPO_URL.match(value)
    repo = m.group(1) if m else value
    if REPO.match(repo):
        return "github", repo
    raise ReleasesError("Enter a GitHub repository (owner/name), an S3 location (s3://bucket/lumen) or a full folder path")


def location(settings: Settings) -> str:
    """The place saved on the Settings page, else the one in config.yaml, else blank."""
    saved = (settings_store._read_local(settings).get(LOCAL_KEY) or {}).get("releases_from")
    if saved is None:
        for name in ("config.yaml", "config.example.yaml"):
            path = settings.root / name
            if path.exists():
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                saved = (raw.get(LOCAL_KEY) or {}).get("releases_from")
                break
    return str(saved or "").strip()


# One release -----------------------------------------------------------------------------------------------------

def capabilities(manifest: dict[str, Any]) -> list[str]:
    """What a release can do, as capability ids (D90): runner:<name>, source_type:<name>, load_pattern:<name>,
    model_runner, and every id its notes say it added."""
    out = set()
    for block, prefix in (("runners", "runner"), ("source_types", "source_type"), ("load_patterns", "load_pattern")):
        out |= {f"{prefix}:{e['name']}" for e in manifest.get(block) or [] if e.get("name")}
    if manifest.get("models"):
        out.add("model_runner")
    changes = (manifest.get("release_notes") or {}).get("changes") or []
    return sorted(out | {str(c["capability"]) for c in changes if c.get("kind") == "added" and c.get("capability")})


def passed_cases(manifest: dict[str, Any]) -> dict[str, str] | None:
    """The shared test cases a release says it passed, each with the digest of the version it ran (D222). None when
    the release file has no such list, or one of another contract."""
    block = manifest.get("shared_cases")
    if not isinstance(block, dict) or block.get("contract") != CASES_CONTRACT or not isinstance(block.get("passed"), dict):
        return None
    return {str(name): str(digest) for name, digest in block["passed"].items()}


def _entry(version: str, status: str = "supported", released_at: str | None = None) -> dict[str, Any]:
    return {"version": version, "status": status, "released_at": released_at, "summary": "", "changes": [],
            "breaking": False, "capabilities": [], "cases": None, "sha256": None}


def describe(version: str, raw: bytes, sha256: str | None) -> dict[str, Any]:
    """The part of a release's file that PRISM uses. Raises ValueError when the file is not this release's."""
    digest = hashlib.sha256(raw).hexdigest()
    if sha256 and digest != sha256:
        raise ValueError(f"The release file of LUMEN {version} is not the one LUMEN published (the checksum differs)")
    try:
        manifest = json.loads(raw)
        if manifest["contract"] != CONTRACT or manifest["version"] != version:
            raise ValueError
        notes = manifest.get("release_notes") or {}
        return {"summary": str(notes.get("summary") or "")[:KEEP_TEXT], "breaking": bool(notes.get("breaking")),
                "changes": [{"kind": str(c.get("kind") or ""), "text": str(c.get("text") or "")[:KEEP_TEXT]}
                            for c in notes.get("changes") or []],
                "capabilities": capabilities(manifest), "cases": passed_cases(manifest), "sha256": digest}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError(f"PRISM cannot read the release file of LUMEN {version}") from None


# Reading the releases --------------------------------------------------------------------------------------------

def _from_github(settings: Settings, repo: str) -> list[tuple[dict[str, Any], Any]]:
    from prism.core import domain_repos

    try:
        gh = domain_repos.client(settings)
        found = gh.releases(repo)
    except GitHubError as exc:
        raise ReleasesError(str(exc)) from exc
    out = []
    for r in found:
        m = RELEASE.match(r.get("tag_name") or "")
        if not m or r.get("draft") or r.get("prerelease"):
            continue
        asset = next((a for a in r.get("assets") or [] if a.get("name") == FILE_NAME), None)
        entry = _entry(m.group(1), released_at=r.get("published_at"))
        entry["sha256"] = str((asset or {}).get("digest") or "").removeprefix("sha256:") or None
        tag = r["tag_name"]
        # Read at the tag, not from the attached file: that needs a second host, which many networks block.
        out.append((entry, (lambda tag=tag: gh.file_bytes(repo, FILE_IN_REPO, tag)) if asset else None))
    return out


def _from_index(read, where: str) -> list[tuple[dict[str, Any], Any]]:
    """The releases of a bucket or a folder: index.json lists them, newest first."""
    index = read("index.json")
    try:
        out = []
        for e in json.loads(index):
            if not RELEASE.match(e["version"]):
                continue
            entry = _entry(e["version"], str(e.get("status") or "supported"), e.get("released_at"))
            entry["sha256"] = e.get("manifest_sha256")
            out.append((entry, lambda v=e["version"]: read(f"{v}/{FILE_NAME}")))
        return out
    except (ValueError, KeyError, TypeError):
        raise ReleasesError(f"PRISM cannot read index.json in {where}") from None


def _s3_client(settings: Settings):
    """An S3 client for the AWS profile set in PRISM. Tests replace this function."""
    try:
        import boto3
    except ImportError as exc:
        raise ReleasesError('Reading from S3 needs boto3. Run: pip install -e ".[aws]", then restart PRISM') from exc
    from botocore.config import Config

    cfg = llm.load_llm_settings(settings)
    profile = aws_profiles.get_profile(cfg.aws_profile) if cfg.aws_profile else None
    session = (profile or {}).get("session")
    if session and session.get("state") != "signed_in":
        raise ReleasesError(f"Your AWS sign-in has expired. Run: {aws_profiles.login_command(cfg.aws_profile)}")
    return boto3.Session(profile_name=cfg.aws_profile or None, region_name=cfg.region or None).client(
        "s3", config=Config(connect_timeout=10, read_timeout=20, retries={"max_attempts": 2}))


def _from_s3(settings: Settings, where: str) -> list[tuple[dict[str, Any], Any]]:
    from prism.core import import_sources

    bucket, prefix = where.removeprefix("s3://").split("/", 1)

    def read(name: str) -> bytes:
        try:
            return client.get_object(Bucket=bucket, Key=f"{prefix}/{name}")["Body"].read()
        except Exception as exc:  # boto3's own errors; their text can hold account ids, so only the kind is shown
            code = getattr(exc, "response", {}).get("Error", {}).get("Code")
            if code in ("NoSuchKey", "NoSuchBucket", "404"):
                raise ReleasesError(f"There is no {name} in {where}") from exc
            if code in ("AccessDenied", "403"):
                raise ReleasesError(f"AWS refused to read {where}. Your AWS profile needs s3:GetObject there") from exc
            raise ReleasesError(f"PRISM could not read {where}: {import_sources._aws_message(exc)}") from exc

    try:
        client = _s3_client(settings)
    except ReleasesError:
        raise
    except Exception as exc:  # an unknown profile, for example
        raise ReleasesError(f"PRISM could not read {where}: {import_sources._aws_message(exc)}") from exc
    return _from_index(read, where)


def _from_folder(folder: str) -> list[tuple[dict[str, Any], Any]]:
    def read(name: str) -> bytes:
        try:
            return (Path(folder) / name).read_bytes()
        except OSError as exc:
            raise ReleasesError(f"PRISM cannot open {name} in {folder}") from exc

    return _from_index(read, folder)


def look(settings: Settings) -> dict[str, Any]:
    """Read the releases now and keep them. When that fails, the list from before stays and the reason is kept."""
    where = location(settings)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    before = _kept(settings)
    if not where:
        return before
    try:
        kind, place = parse_location(where)
        found = {"github": lambda: _from_github(settings, place), "s3": lambda: _from_s3(settings, place),
                 "folder": lambda: _from_folder(place)}[kind]()
        if not found:
            raise ReleasesError(f"There are no LUMEN releases in {place}")
    except ReleasesError as exc:
        _log.warning("Could not read the LUMEN releases from %s: %s", where, exc)
        return _keep(settings, {**before, "tried_at": now, "error": str(exc)})
    # A published release never changes, so a file that was read once is not read again.
    # An entry kept before D222 has no list of cases, so its file is read once more.
    have = {(r["version"], r["sha256"]): r for r in before["releases"] if r["capabilities"] and "cases" in r}
    releases, problems = [], []
    for entry, read in found:
        known = have.get((entry["version"], entry["sha256"]))
        if known:
            entry = {**known, "status": entry["status"], "released_at": entry["released_at"]}
        elif read:
            try:
                entry |= describe(entry["version"], read(), entry["sha256"])
            except (ValueError, GitHubError) as exc:  # the release is still listed, without what it can do
                problems.append(str(exc))
        releases.append(entry)
    releases.sort(key=lambda r: lumen_release(r["version"]), reverse=True)
    for problem in problems:
        _log.warning("%s", problem)
    return _keep(settings, {"from": place, "kind": kind, "checked_at": now, "tried_at": now,
                            "error": problems[0] if problems else None, "releases": releases})


# The list PRISM keeps --------------------------------------------------------------------------------------------

def _path(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "lumen" / "releases.json"


def _built_in() -> dict[str, Any]:
    return {"from": None, "kind": "built_in", "checked_at": None, "tried_at": None, "error": None,
            "releases": json.loads(BUILT_IN.read_text(encoding="utf-8"))}


def _kept(settings: Settings) -> dict[str, Any]:
    try:
        with _file_lock:
            data = json.loads(_path(settings).read_text(encoding="utf-8"))
        if data["releases"]:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return _built_in()


def _keep(settings: Settings, data: dict[str, Any]) -> dict[str, Any]:
    path = _path(settings)
    with _file_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def _look_if_due(settings: Settings, kept: dict[str, Any]) -> bool:
    """Start a look in the background when the list is old. True while one runs."""
    key = _path(settings)
    with _file_lock:
        if key in _looking:
            return True
        if not location(settings):
            return False
        tried = kept.get("tried_at")
        wait = RETRY_AFTER if kept.get("error") else LOOK_EVERY
        if tried and datetime.now(timezone.utc) - datetime.fromisoformat(tried) < wait:
            return False
        _looking.add(key)

    def run() -> None:
        try:
            look(settings)
        except Exception:
            _log.exception("Looking for LUMEN releases failed")
        finally:
            _looking.discard(key)

    threading.Thread(target=run, name="prism-lumen-releases", daemon=True).start()
    return True


# What the rest of PRISM asks -------------------------------------------------------------------------------------

def _usable(kept: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in kept["releases"] if r["status"] != "yanked"]


def releases(settings: Settings) -> list[dict[str, Any]]:
    """Every release that can be used, newest first. Reads the kept list only, so it is quick and works offline."""
    return _usable(_kept(settings))


def latest(settings: Settings) -> str | None:
    return next((r["version"] for r in releases(settings)), None)


def first_with(settings: Settings, capability: str) -> str | None:
    """The oldest release that can do this, or None when no release says so. `source_type:cdc` also finds
    `source_type:cdc/qlik`."""
    found = [r["version"] for r in releases(settings)
             if any(c == capability or c.startswith(f"{capability}/") for c in r["capabilities"])]
    return min(found, key=lumen_release, default=None)


def since(settings: Settings, capability: str, planned: str) -> str:
    """The release to wait for. What the releases say wins over `planned`, the number LUMEN had in mind. When that
    number came out without it, the answer is the next one after the newest release."""
    found = first_with(settings, capability)
    if found:
        return found
    newest = next((r["version"] for r in releases(settings) if r["capabilities"]), None)
    if newest and lumen_release(newest) >= lumen_release(planned):
        major, minor, patch = lumen_release(newest)
        return f"{major}.{minor}.{patch + 1}"
    return planned


# The Settings page -----------------------------------------------------------------------------------------------

def view(settings: Settings, looking: bool | None = None) -> dict[str, Any]:
    """The releases, where they come from, and the repository links that use an older one."""
    from prism.core import domain_repos

    kept, where = _kept(settings), location(settings)
    looking = _look_if_due(settings, kept) if looking is None else looking
    newest = next((r["version"] for r in _usable(kept)), None)
    behind = [{"domain": d["domain"], "link": r["name"], "version": r["lumen_version"]}
              for d in domain_repos.overview(settings) for r in d["repositories"]
              if newest and lumen_release(r["lumen_version"]) < lumen_release(newest)]
    return {"editable": settings_store.ui_editable(settings), "location": where, "looking": looking,
            "from": kept["from"], "kind": kept["kind"], "checked_at": kept["checked_at"],
            "error": kept["error"] if where else None,
            "latest": newest, "releases": kept["releases"], "behind": behind}


def look_now(settings: Settings) -> dict[str, Any]:
    if not location(settings):
        raise ReleasesError("First say where LUMEN is published")
    look(settings)
    return view(settings, looking=False)


def save_location(settings: Settings, values: dict[str, Any]) -> dict[str, Any]:
    """Save where LUMEN is published and look there now. Blank stops the looking; the last list stays."""
    if not settings_store.ui_editable(settings):
        raise settings_store.SettingsLocked("Settings are read-only here (settings.ui_editable is false in config.yaml)")
    where = str(values.get("location") or "").strip()
    if where:
        where = parse_location(where)[1]
    data = settings_store._read_local(settings)
    data[LOCAL_KEY] = {**(data.get(LOCAL_KEY) or {}), "releases_from": where}
    settings_store._write_local(settings, data)
    if where:
        look(settings)
    return view(settings, looking=False)
