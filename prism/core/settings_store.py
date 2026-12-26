"""The Settings page's store for the LLM connection (D40) and the standard column names (D182).

Reads each setting with its source (llm.resolve_llm_fields), writes the person's choices to the gitignored
settings.local.yaml, and writes the Anthropic API key, write-only, to .env. Nothing here returns a secret:
the key comes back only as "set, ends in ...a1b2", and AWS account ids are masked.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from prism.core import ai_log, aws_profiles, llm, standard_columns
from prism.core.config import Settings

EDITABLE = ("provider", "model_id", "region", "aws_profile", "effort", "timeout_seconds", "bedrock_api",
            "light_model_id", "light_steps")
REGION = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d{1,2}$")
PROFILE = re.compile(r"^[A-Za-z0-9_.@+=,-]{1,128}$")
MODEL = re.compile(r"^[A-Za-z0-9._:/@-]{1,200}$")
API_KEY = re.compile(r"^[A-Za-z0-9_\-.]{8,400}$")
COMMON_REGIONS = ["us-east-1", "us-east-2", "us-west-2", "eu-west-1", "eu-west-2", "eu-west-3", "eu-central-1",
                  "eu-central-2", "eu-north-1", "eu-south-1", "ap-southeast-1", "ap-southeast-2", "ap-northeast-1",
                  "ap-south-1", "ca-central-1", "sa-east-1"]
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}  # testclient: FastAPI's TestClient


class SettingsError(ValueError):
    """A setting that cannot be saved; the message is safe to show."""


class SettingsLocked(PermissionError):
    """Settings are read-only here (settings.ui_editable: false, or a non-local request)."""


def is_local_client(host: str | None) -> bool:
    return (host or "") in LOCAL_HOSTS


def local_path(settings: Settings) -> Path:
    return settings.root / llm.LOCAL_SETTINGS_FILE


def _read_local(settings: Settings) -> dict[str, Any]:
    path = local_path(settings)
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def _write_local(settings: Settings, data: dict[str, Any]) -> None:
    header = "# Written by the PRISM Settings page. Local to this machine and gitignored: never commit it.\n"
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    local_path(settings).write_text(header + text, encoding="utf-8", newline="\n")


def ui_editable(settings: Settings) -> bool:
    for name in ("config.yaml", "config.example.yaml"):
        path = settings.root / name
        if path.exists():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            return bool(((raw.get("settings") or {}) if isinstance(raw, dict) else {}).get("ui_editable", True))
    return True


def _env_file_value(settings: Settings, key: str) -> str | None:
    path = settings.root / ".env"
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name.strip().removeprefix("export ").strip() == key:
            value = value.strip().strip("\"'")
            return value or None
    return None


def api_key_view(settings: Settings, env_var: str) -> dict[str, Any]:
    in_file = _env_file_value(settings, env_var)
    value = os.environ.get(env_var) or in_file
    source = None
    if value:
        source = ".env" if in_file and in_file == value else f"env:{env_var}"
    shadowed = in_file if source and source.startswith("env:") and in_file and in_file != value else None
    return {"env_var": env_var, "set": bool(value), "last4": value[-4:] if value and len(value) >= 8 else None,
            "source": source,
            # A key in .env that is not used, because a system environment variable of the same name wins
            "file_last4": shadowed[-4:] if shadowed and len(shadowed) >= 8 else None}


def llm_view(settings: Settings) -> dict[str, Any]:
    """The Settings page: each field with value, source and whether an env var locks it; never a secret."""
    llm.load_dotenv(settings.root)
    fields = llm.resolve_llm_fields(settings)
    keys = fields.pop("_keys")["value"]
    current = llm.load_llm_settings(settings)
    effective = {"provider": current.provider, "model_id": current.model_id, "region": current.region,
                 "aws_profile": current.aws_profile, "effort": current.effort,
                 "timeout_seconds": current.timeout_seconds, "bedrock_api": current.bedrock_api,
                 "light_model_id": current.light_model_id or llm.NO_LIGHT_MODEL,
                 "light_steps": ",".join(current.light_steps)}
    out_fields = {}
    for name, f in fields.items():
        out_fields[name] = {
            "value": f["value"], "effective": effective[name], "source": f["source"], "env_var": f["env_var"],
            "locked": f["source"].startswith("env:"),
        }
    return {
        "editable": ui_editable(settings),
        "fields": out_fields,
        "defaults": {"model_id": llm.DEFAULT_MODELS, "effort": "low", "timeout_seconds": 120,
                     "light_model_id": llm.DEFAULT_LIGHT_MODELS, "light_steps": ",".join(llm.DEFAULT_LIGHT_STEPS)},
        "steps": [{"id": k, "label": v} for k, v in llm.STEPS.items()],
        "options": {"provider": sorted(llm.PROVIDERS), "effort": list(llm.EFFORTS),
                    "bedrock_api": list(llm.BEDROCK_APIS), "regions": COMMON_REGIONS},
        "api_key": api_key_view(settings, keys["api_key_env"]),
        "aws_profile_env": keys["aws_profile_env"],
        "aws_cli": aws_profiles.aws_cli() is not None,
        "last_test": _read_local(settings).get("last_test"),
        "status": connection_status(settings),
    }


def _validate(name: str, value: Any) -> Any:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if name == "timeout_seconds":
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise SettingsError("timeout_seconds must be a number of seconds") from exc
        if not 5 <= number <= 900:
            raise SettingsError("timeout_seconds must be between 5 and 900")
        return int(number) if number.is_integer() else number
    if name == "light_steps":
        steps = llm.parse_steps(value)
        if not steps and str(value).strip().lower() != llm.NO_LIGHT_MODEL and value not in ([], ()):
            raise SettingsError(f"light steps must be names from: {', '.join(llm.STEPS)}")
        return ",".join(steps) or llm.NO_LIGHT_MODEL
    text = str(value).strip()
    if name == "light_model_id" and text.lower() == llm.NO_LIGHT_MODEL:
        return llm.NO_LIGHT_MODEL
    checks = {
        "provider": (lambda t: t in llm.PROVIDERS, f"provider must be one of {sorted(llm.PROVIDERS)}"),
        "effort": (lambda t: t in llm.EFFORTS, f"effort must be one of {list(llm.EFFORTS)}"),
        "bedrock_api": (lambda t: t in llm.BEDROCK_APIS, f"bedrock_api must be one of {list(llm.BEDROCK_APIS)}"),
        "region": (REGION.match, "region must look like eu-west-1"),
        "aws_profile": (PROFILE.match, "AWS profile names use letters, digits and _.@+=,- only"),
        "model_id": (MODEL.match, "model id must not contain spaces"),
        "light_model_id": (MODEL.match, "model id must not contain spaces"),
    }
    ok, message = checks[name]
    if not ok(text):
        raise SettingsError(message)
    return text


def save_llm(settings: Settings, values: dict[str, Any]) -> dict[str, Any]:
    """Save fields to settings.local.yaml. A field set by an env var cannot be saved here; None clears it."""
    if not ui_editable(settings):
        raise SettingsLocked("Settings are read-only here (settings.ui_editable is false in config.yaml)")
    unknown = sorted(set(values) - set(EDITABLE))
    if unknown:
        raise SettingsError(f"unknown settings: {unknown}")
    fields = llm.resolve_llm_fields(settings)
    data = _read_local(settings)
    section = dict(data.get("llm") or {})
    for name, value in values.items():
        clean = _validate(name, value)
        if fields[name]["source"].startswith("env:") and clean != fields[name]["value"]:
            raise SettingsError(f"{name} is set by the environment variable {fields[name]['env_var']}; "
                                "change or unset it there")
        if clean is None:
            section.pop(name, None)
        else:
            section[name] = clean
    data.pop("last_test", None)  # a test of other settings says nothing about these
    data["llm"] = {k: section[k] for k in EDITABLE if k in section}
    if not data["llm"]:
        data.pop("llm")
    _write_local(settings, data)
    return llm_view(settings)


def reset_field(settings: Settings, name: str) -> dict[str, Any]:
    if name not in EDITABLE:
        raise SettingsError(f"unknown setting {name!r}")
    return save_llm(settings, {name: None})


def set_api_key(settings: Settings, key: str | None) -> dict[str, Any]:
    """Write the key to .env (other lines kept) and the running process. Empty clears it. Returns the view."""
    if not ui_editable(settings):
        raise SettingsLocked("Settings are read-only here (settings.ui_editable is false in config.yaml)")
    env_var = llm.load_llm_settings(settings).api_key_env
    key = (key or "").strip()
    if key and not API_KEY.match(key):
        raise SettingsError("That does not look like an API key (letters, digits, - _ . only, no spaces)")
    if not key and os.environ.get(env_var) and _env_file_value(settings, env_var) != os.environ.get(env_var):
        raise SettingsError(f"The key comes from a system environment variable named {env_var}. Remove that "
                            "variable first (see the note under the key), then start PRISM again")
    write_env_value(settings, env_var, key or None)
    data = _read_local(settings)
    if data.pop("last_test", None) is not None:
        _write_local(settings, data)
    return llm_view(settings)


def write_env_value(settings: Settings, env_var: str, value: str | None) -> None:
    """Set or clear one KEY=value line in .env (other lines kept) and in the running process. A value that comes
    from the real environment, not .env, cannot be cleared here."""
    if not value and os.environ.get(env_var) and _env_file_value(settings, env_var) != os.environ.get(env_var):
        raise SettingsError(f"The value comes from the environment variable {env_var}; unset it there")
    path = settings.root / ".env"
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    kept, replaced = [], False
    for line in lines:
        name = line.strip().partition("=")[0].strip().removeprefix("export ").strip()
        if name == env_var and "=" in line:
            if value and not replaced:
                kept.append(f"{env_var}={value}")
            replaced = True
            continue
        kept.append(line)
    if value and not replaced:
        kept.append(f"{env_var}={value}")
    path.write_text("\n".join(kept) + "\n", encoding="utf-8", newline="\n")
    if value:
        os.environ[env_var] = value
    else:
        os.environ.pop(env_var, None)


# Standard columns (D182) ---------------------------------------------------------------------------------

def standards_view(settings: Settings) -> dict[str, Any]:
    """The Standards page: every column PRISM adds, and the models and saved queries that name each one."""
    from prism.core import catalog, modelling, query

    texts: list[tuple[dict[str, str], str]] = []
    for domain in [d["domain"] for d in catalog.list_domains(settings)]:
        for m in modelling.list_models(settings, domain):
            try:
                spec, _ = modelling.load_model(settings, domain, m["model"])
            except (modelling.ModelError, catalog.NotFound):
                continue
            texts.append(({"kind": "model", "domain": domain, "name": m["model"]}, spec.model_dump_json()))
        for q in query.list_saved(settings, domain):
            texts.append(({"kind": "query", "domain": domain, "name": q.get("name") or ""}, q.get("sql") or ""))
    columns = standard_columns.view(settings)
    for c in columns:
        c["used_in"] = [where for where, text in texts if standard_columns.mentions(text, [c["name"]])] \
            if c["can_rename"] else []
    return {"editable": ui_editable(settings), "columns": columns}


def save_standards(settings: Settings, names: dict[str, str]) -> dict[str, Any]:
    """Save new names for the load and history columns. Tables get them at their next load (D182)."""
    from prism.core import catalog

    if not ui_editable(settings):
        raise SettingsLocked("Settings are read-only here (settings.ui_editable is false in config.yaml)")
    specs = [s for domain in [d["domain"] for d in catalog.list_domains(settings)] for s in catalog.live_specs(settings, domain)]
    try:
        older = (old for s in specs for old in catalog.older_specs(settings, s))
        changed = standard_columns.check_names(settings, names, specs, older)
    except standard_columns.StandardColumnError as exc:
        raise SettingsError(str(exc)) from exc
    if changed:
        with catalog.no_run(SettingsError("A load is running. Change the names when it ends")):
            standard_columns.apply_names(settings, changed)
            data = _read_local(settings)
            block = data.get(standard_columns.LOCAL_KEY) or {}
            block["names"] = {**(block.get("names") or {}), **changed}
            block["earlier"] = {k: list(v) for k, v in settings.earlier_columns.items()}
            data[standard_columns.LOCAL_KEY] = block
            _write_local(settings, data)
    return standards_view(settings)


# Status and test connection ----------------------------------------------------------------------------

def _settings_with(settings: Settings, overrides: dict[str, Any] | None) -> llm.LLMSettings:
    current = llm.load_llm_settings(settings)
    for name, value in (overrides or {}).items():
        if name not in EDITABLE:
            raise SettingsError(f"unknown setting {name!r}")
        clean = _validate(name, value)
        if name == "aws_profile":
            current.aws_profile_name = clean
            if clean and os.environ.get(current.aws_profile_env) not in (None, "", clean):
                raise SettingsError(f"aws_profile is set by the environment variable {current.aws_profile_env}")
        elif name == "provider" and clean:
            if current.model_id == llm.DEFAULT_MODELS[current.provider] and "model_id" not in (overrides or {}):
                current.model_id = llm.DEFAULT_MODELS[clean]
            current.provider = clean
        elif name == "timeout_seconds":
            current.timeout_seconds = float(clean or 120)
        elif clean is not None:
            setattr(current, name, clean)
        elif name == "region":
            current.region = None
    return current


def _sso_session(cfg: llm.LLMSettings) -> dict[str, Any] | None:
    if cfg.provider != "bedrock" or not cfg.aws_profile:
        return None
    profile = aws_profiles.get_profile(cfg.aws_profile)
    return profile["session"] if profile else None


def connection_status(settings: Settings) -> dict[str, Any]:
    """For the top bar pill: not_set_up, sso_expired, connected, failed or untested. No network call."""
    cfg = llm.load_llm_settings(settings)
    check = llm.status(cfg)
    base = {"provider": cfg.provider, "model": cfg.model_id, "profile": cfg.aws_profile if cfg.provider == "bedrock"
            else None}
    if not check["available"]:
        return {**base, "state": "not_set_up", "message": check["reason"]}
    session = _sso_session(cfg)
    if session and session["state"] != "signed_in":
        what = "expired" if session["state"] == "expired" else "not signed in"
        return {**base, "state": "sso_expired", "session": session,
                "message": f"AWS SSO session {what}. Run: {aws_profiles.login_command(cfg.aws_profile)}"}
    last = _read_local(settings).get("last_test")
    if last and last.get("provider") == cfg.provider and last.get("model") == cfg.model_id:
        state = "connected" if last.get("ok") else "failed"
        return {**base, "state": state, "session": session, "message": last.get("message"), "tested_at": last.get("time")}
    return {**base, "state": "untested", "session": session, "message": "Configured; not tested yet"}


def run_connection_test(settings: Settings, overrides: dict[str, Any] | None = None,
                    record: bool = True) -> dict[str, Any]:
    """SDK installed, credentials found, then one small call. Stops at the first failure."""
    cfg = _settings_with(settings, overrides)
    steps: list[dict[str, Any]] = []

    def step(name: str, ok: bool, detail: str, **extra: Any) -> bool:
        steps.append({"name": name, "ok": ok, "detail": detail, **extra})
        return ok

    def finish(ok: bool, latency_ms: int | None = None) -> dict[str, Any]:
        failed = next((s for s in steps if not s["ok"]), None)
        result = {"ok": ok, "provider": cfg.provider, "model": cfg.model_id, "steps": steps,
                  "latency_ms": latency_ms, "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "message": "Connected" if ok else (failed or {}).get("detail")}
        if record and not overrides:
            data = _read_local(settings)
            data["last_test"] = {k: result[k] for k in ("time", "ok", "provider", "model", "latency_ms", "message")}
            _write_local(settings, data)
        return result

    try:
        import anthropic  # noqa: F401
        sdk_ok = True
    except ImportError:
        sdk_ok = False
    extra = "ai-bedrock" if cfg.provider == "bedrock" else "ai"
    if cfg.provider == "bedrock" and sdk_ok:
        try:
            import boto3  # noqa: F401
        except ImportError:
            sdk_ok = False
    if not step("sdk", sdk_ok, "SDK installed" if sdk_ok else f'Install the SDK: pip install -e ".[{extra}]"'):
        return finish(False)

    if cfg.provider == "anthropic":
        if not step("credentials", bool(os.environ.get(cfg.api_key_env)),
                    "API key is set" if os.environ.get(cfg.api_key_env) else "No API key: enter one above"):
            return finish(False)
    else:
        if not cfg.aws_profile:
            step("credentials", False, "Pick an AWS profile (an SSO profile from aws configure sso)")
            return finish(False)
        profile = aws_profiles.get_profile(cfg.aws_profile)
        if profile is None:
            step("credentials", False, f"AWS profile {cfg.aws_profile!r} is not in your AWS config. "
                 "Create it with: aws configure sso")
            return finish(False)
        session = profile["session"]
        if session and session["state"] != "signed_in":
            step("credentials", False, "Your AWS SSO session has expired or is missing. Sign in with SSO, then "
                 "test again.", action="sso_login", command=aws_profiles.login_command(cfg.aws_profile))
            return finish(False)
        if not llm.bedrock_region(cfg):
            step("credentials", False, "No AWS region: pick a region, or set one on the AWS profile")
            return finish(False)
        try:
            import boto3

            creds = boto3.Session(profile_name=cfg.aws_profile).get_credentials()
            resolved = creds is not None and creds.get_frozen_credentials().access_key is not None
            detail = "AWS credentials resolved" if resolved else "No AWS credentials for this profile"
        except Exception as exc:  # SSO token, network or profile errors; never echo their text (may hold ids)
            resolved = False
            detail = llm._aws_problem(exc, cfg) or f"Could not resolve AWS credentials ({type(exc).__name__})"
        if not step("credentials", resolved, detail):
            return finish(False)

    started = time.monotonic()
    try:
        with ai_log.scope(feature="connection_test"):
            text = llm.complete(cfg, "You are a connection test. Reply with the single word OK.",
                                [{"role": "user", "content": "Reply with OK."}],
                                max_tokens=llm.output_limit(cfg, "connection_test"))
    except llm.LLMUnavailable as exc:
        step("call", False, str(exc))
        return finish(False)
    latency = int((time.monotonic() - started) * 1000)
    step("call", True, f"{cfg.model_id} replied in {latency} ms" + ("" if "OK" in text.upper() else " (unexpected text)"))
    return finish(True, latency)
