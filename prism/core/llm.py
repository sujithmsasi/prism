"""LLM provider access from config: the Anthropic API or Amazon Bedrock, chosen in config.yaml (D29).

Nothing else in PRISM imports a provider SDK. Callers get text back or an LLMUnavailable with a reason
they can show to a person, so a missing key or a failed call never breaks the flow that asked.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from prism.core import ai_log
from prism.core.config import Settings
from prism.core.plain_language import WRITING_RULES

DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "bedrock": "anthropic.claude-opus-5-5"}
PROVIDERS = set(DEFAULT_MODELS)


class LLMUnavailable(RuntimeError):
    """The model could not be reached; the message is safe to show in the UI (never contains a secret)."""


EFFORTS = ("low", "medium", "high", "max")
BEDROCK_APIS = ("mantle", "invoke")
LOCAL_SETTINGS_FILE = "settings.local.yaml"  # written only by the Settings page (D40), gitignored


@dataclass
class LLMSettings:
    provider: str = "anthropic"
    model_id: str = DEFAULT_MODELS["anthropic"]
    region: str | None = None
    api_key_env: str = "ANTHROPIC_API_KEY"
    aws_profile_env: str = "PRISM_AWS_PROFILE"
    effort: str = "low"
    timeout_seconds: float = 120.0
    bedrock_api: str = "mantle"  # mantle (Messages API endpoint) | invoke (bedrock-runtime InvokeModel)
    aws_profile_name: str | None = None  # saved on the Settings page; the env var named by aws_profile_env wins
    prompt_cache: bool = True  # mark the fixed part of each prompt for the provider's prompt cache (D145)
    prices: dict[str, Any] = field(default_factory=dict)  # llm.prices in config.yaml: $ per million tokens (D145)
    log_dir: Path | None = None  # where the AI action log goes (the app log's folder); None keeps it in memory

    @property
    def aws_profile(self) -> str | None:
        return os.environ.get(self.aws_profile_env) or self.aws_profile_name or None

    def public(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model_id}


def load_dotenv(root: Path) -> None:
    """Read KEY=VALUE lines from <root>/.env into the environment without overriding variables already set."""
    path = root / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and value and not os.environ.get(key):
            os.environ[key] = value


def _set(value: Any) -> str | None:
    """Config values like "<model id>" are placeholders from config.example.yaml, not settings."""
    if value is None:
        return None
    text = str(value).strip()
    return None if not text or text.startswith("<") else text


def _yaml_llm(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return (data.get("llm") or {}) if isinstance(data, dict) else {}


# Fields a person can set, with the env var that overrides each (aws_profile's var comes from aws_profile_env).
FIELD_ENV = {"provider": "PRISM_LLM_PROVIDER", "model_id": "PRISM_LLM_MODEL", "region": "PRISM_LLM_REGION",
             "aws_profile": None, "effort": None, "timeout_seconds": None, "bedrock_api": None}


def resolve_llm_fields(settings: Settings) -> dict[str, dict[str, Any]]:
    """Each setting with its value and where it came from, lowest to highest precedence (D40):
    built-in default, config.example.yaml, config.yaml, settings.local.yaml, environment variable."""
    load_dotenv(settings.root)
    config_name = "config.yaml" if (settings.root / "config.yaml").exists() else "config.example.yaml"
    layers = [(config_name, _yaml_llm(settings.root / config_name)),
              (LOCAL_SETTINGS_FILE, _yaml_llm(settings.root / LOCAL_SETTINGS_FILE))]
    merged: dict[str, Any] = {}
    for _, raw in layers:
        merged.update({k: v for k, v in raw.items() if _set(v) is not None})
    profile_env = _set(merged.get("aws_profile_env")) or "PRISM_AWS_PROFILE"
    out: dict[str, dict[str, Any]] = {}
    for name, env in FIELD_ENV.items():
        env = env or (profile_env if name == "aws_profile" else None)
        value, source = None, "default"
        for layer_name, raw in layers:
            if _set(raw.get(name)) is not None:
                value, source = _set(raw.get(name)), layer_name
        if env and _set(os.environ.get(env)) is not None:
            value, source = _set(os.environ.get(env)), f"env:{env}"
        out[name] = {"value": value, "source": source, "env_var": env}
    out["_keys"] = {"value": {"api_key_env": _set(merged.get("api_key_env")) or "ANTHROPIC_API_KEY",
                              "aws_profile_env": profile_env}, "source": "config", "env_var": None}
    return out


def load_llm_settings(settings: Settings) -> LLMSettings:
    fields = resolve_llm_fields(settings)
    v = {k: f["value"] for k, f in fields.items()}
    provider = (v["provider"] or "anthropic").lower()
    if provider not in PROVIDERS:
        provider = "anthropic"
    try:
        timeout = float(v["timeout_seconds"] or 120)
    except ValueError:
        timeout = 120.0
    extra: dict[str, Any] = {}
    for name in ("config.yaml" if (settings.root / "config.yaml").exists() else "config.example.yaml",
                 LOCAL_SETTINGS_FILE):
        extra.update({k: v for k, v in _yaml_llm(settings.root / name).items() if k in ("prompt_cache", "prices")})
    return LLMSettings(
        prompt_cache=str(extra.get("prompt_cache", True)).strip().lower() not in ("false", "no", "off", "0"),
        prices=extra.get("prices") if isinstance(extra.get("prices"), dict) else {},
        log_dir=ai_log.log_dir(settings),
        provider=provider,
        model_id=v["model_id"] or DEFAULT_MODELS[provider],
        region=v["region"],
        api_key_env=v["_keys"]["api_key_env"],
        aws_profile_env=v["_keys"]["aws_profile_env"],
        effort=v["effort"] if v["effort"] in EFFORTS else "low",
        timeout_seconds=timeout,
        bedrock_api="invoke" if (v["bedrock_api"] or "").lower() == "invoke" else "mantle",
        aws_profile_name=None if fields["aws_profile"]["source"].startswith("env:") else v["aws_profile"],
    )


def bedrock_region(llm: LLMSettings) -> str | None:
    """llm.region, else the region of the AWS profile (an SSO profile from `aws configure sso` has one)."""
    if llm.region:
        return llm.region
    try:
        import boto3

        return boto3.Session(profile_name=llm.aws_profile).region_name
    except Exception:  # profile missing or boto3 absent: status() explains
        return None


def status(llm: LLMSettings) -> dict[str, Any]:
    """Whether a call can be attempted, and if not, why (for the UI). Makes no network call."""
    out = {**llm.public(), "available": False, "reason": None}
    try:
        import anthropic  # noqa: F401
    except ImportError:
        extra = "ai-bedrock" if llm.provider == "bedrock" else "ai"
        out["reason"] = f'The Anthropic SDK is not installed. Run: pip install -e ".[{extra}]"'
        return out
    if llm.provider == "anthropic" and not os.environ.get(llm.api_key_env):
        out["reason"] = f"No API key: add one in Settings > LLM connection (or set {llm.api_key_env} in .env)."
        return out
    if llm.provider == "bedrock":
        try:
            import boto3
        except ImportError:
            out["reason"] = 'Bedrock needs boto3. Run: pip install -e ".[ai-bedrock]"'
            return out
        profile = llm.aws_profile
        if profile and profile not in boto3.Session().available_profiles:
            out["reason"] = (f"AWS profile {profile!r} (from {llm.aws_profile_env}) is not in your AWS config. "
                             "Create it with: aws configure sso")
            return out
        if not bedrock_region(llm):
            out["reason"] = "No AWS region: pick one in Settings > LLM connection, or set a region on the AWS profile."
            return out
    out["available"] = True
    return out


def _client(llm: LLMSettings):
    import anthropic

    if llm.provider == "bedrock":
        # Credentials come from the AWS profile through boto3, so SSO profiles work after `aws sso login`.
        cls = anthropic.AnthropicBedrock if llm.bedrock_api == "invoke" else anthropic.AnthropicBedrockMantle
        return cls(aws_region=bedrock_region(llm), aws_profile=llm.aws_profile,
                   timeout=llm.timeout_seconds, max_retries=1)
    return anthropic.Anthropic(api_key=os.environ.get(llm.api_key_env), timeout=llm.timeout_seconds,
                               max_retries=1)


SSO_EXPIRED = {"TokenRetrievalError", "SSOTokenLoadError", "UnauthorizedSSOTokenError", "SSOError",
               "PendingAuthorizationExpiredError"}
NO_CREDENTIALS = {"NoCredentialsError", "ProfileNotFound", "PartialCredentialsError"}


def _aws_problem(exc: BaseException, llm: LLMSettings) -> str | None:
    """A readable message for AWS credential errors anywhere in the exception chain (no botocore import)."""
    profile = llm.aws_profile
    login = f"aws sso login --profile {profile}" if profile else "aws sso login"
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        name = type(current).__name__
        if name in SSO_EXPIRED or "sso" in str(current).lower() and "token" in str(current).lower():
            return f"Your AWS SSO session has expired or is missing. Run: {login}, then try again."
        if name in NO_CREDENTIALS or "could not resolve aws credentials" in str(current).lower():
            return (f"No AWS credentials found for profile {profile or '(default)'}. Set {llm.aws_profile_env} "
                    f"in .env to your SSO profile name and run: {login}")
        current = current.__cause__ or current.__context__
    return None


CACHE = {"type": "ephemeral"}  # five minutes; works on the Anthropic API and on Bedrock (Mantle and InvokeModel)


def prepared_system(system: str | list[dict[str, Any]] | None, cache: bool = True) -> list[dict[str, Any]]:
    """The system prompt as blocks, with the plain-English rules (D142) and one cache mark (D145).

    The fixed part of a prompt (role, skill, template, writing rules) comes first and carries the mark, so the
    provider reads it from its cache on the next call instead of billing it again in full. A block that changes
    per call (today's date, the page the person is on) stays after the mark. When the caller marked a block
    already, the rules go right after that block and take the mark over; else they go last and carry it.
    A prompt shorter than the model's minimum (about 512 tokens on current models) is simply not cached."""
    if system is None or system == "":
        blocks: list[dict[str, Any]] = []
    elif isinstance(system, str):
        blocks = [{"type": "text", "text": system}]
    else:
        blocks = [dict(b) for b in system]
    if any(isinstance(b, dict) and WRITING_RULES in str(b.get("text", "")) for b in blocks):
        rules_at = None
    else:
        rules_at = len(blocks)
        marked = [i for i, b in enumerate(blocks) if b.get("cache_control")]
        if marked:
            rules_at = marked[-1] + 1
        blocks.insert(rules_at, {"type": "text", "text": WRITING_RULES})
    for b in blocks:
        b.pop("cache_control", None)
    if cache and blocks:
        at = rules_at if rules_at is not None else len(blocks) - 1
        blocks[at] = {**blocks[at], "cache_control": dict(CACHE)}
    return blocks


def _cache_tail(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A copy of the conversation with a cache mark on its last block, so the next round of a tool loop reads the
    whole conversation so far from the cache. Earlier marks are taken off (at most four are allowed)."""
    out: list[dict[str, Any]] = []
    for m in messages:
        content = m.get("content")
        if isinstance(content, list):
            content = [({k: v for k, v in b.items() if k != "cache_control"} if isinstance(b, dict) else b)
                       for b in content]
        out.append({**m, "content": content})
    if not out:
        return out
    last = out[-1]
    content = last["content"]
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    if isinstance(content, list):
        # Thinking blocks cannot carry a mark: put it on the last block that can.
        at = next((i for i in range(len(content) - 1, -1, -1) if isinstance(content[i], dict)
                   and content[i].get("type") not in ("thinking", "redacted_thinking")), None)
        if at is not None:
            content = [*content[:at], {**content[at], "cache_control": dict(CACHE)}, *content[at + 1:]]
            out[-1] = {**last, "content": content}
    return out


# The last time the provider refused PRISM's key or role, by provider and model: what to tell a person until a call
# works again. Held in memory only; a restart or a working call clears it.
_REJECTED: dict[tuple[str, str], str] = {}


def last_rejection(llm: LLMSettings) -> str | None:
    """Why the provider refused the last call with these settings, or None if it has not (or a later call worked)."""
    return _REJECTED.get((llm.provider, llm.model_id))


def _create(llm: LLMSettings, **params: Any):
    """One Messages API call with PRISM's error mapping; returns the SDK response or raises LLMUnavailable.
    Every attempt that reaches the provider is written to the AI action log (D145), worked or not."""
    check = status(llm)
    if not check["available"]:
        raise LLMUnavailable(check["reason"])
    started = time.monotonic()
    try:
        response = _send(llm, **params)
    except LLMUnavailable as exc:
        ai_log.record_call(llm.log_dir, provider=llm.provider, model=llm.model_id, started=started, usage=None,
                           status="error", error=str(exc), prices=llm.prices)
        raise
    ai_log.record_call(llm.log_dir, provider=llm.provider, model=llm.model_id, started=started,
                       usage=ai_log.usage_of(response), status="ok", prices=llm.prices,
                       stop_reason=getattr(response, "stop_reason", None))
    return response


def _send(llm: LLMSettings, **params: Any):
    if "system" in params:  # every agent writes in the same plain English as the screens (D142)
        params["system"] = prepared_system(params["system"], llm.prompt_cache)
    extra: dict[str, Any] = {"output_config": {"effort": llm.effort}}
    for _ in range(3):  # at most two parts dropped: the cache marks and the effort setting
        try:
            out = _client(llm).messages.create(model=llm.model_id, **extra, **params)
            break
        except Exception as exc:  # noqa: BLE001 - mapped to a plain LLMUnavailable below
            dropped = _without_refused_part(exc, params, extra)
            if dropped is None:
                raise _plain_error(llm, exc) from exc
            params, extra = dropped
    else:  # pragma: no cover - the loop always breaks or raises
        raise LLMUnavailable("The AI call failed.")
    _REJECTED.pop((llm.provider, llm.model_id), None)
    return out


def provider_reason(exc: BaseException) -> str | None:
    """The provider's own words from an error response (Anthropic API or Bedrock), on one line."""
    body = getattr(exc, "body", None)
    msg = None
    if isinstance(body, dict):
        err = body.get("error")
        msg = err.get("message") if isinstance(err, dict) else None
        msg = msg or body.get("message") or body.get("Message")
    if not msg:
        return None
    return " ".join(str(msg).split())[:300]


def _no_cache_marks(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _no_cache_marks(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [_no_cache_marks(v) for v in value]
    return value


def _without_refused_part(exc: BaseException, params: dict[str, Any],
                          extra: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """When the provider refuses a part some models or endpoints do not take (prompt-cache marks, the effort
    setting), the same call without that part. None when the refusal is about anything else."""
    if getattr(exc, "status_code", None) != 400:
        return None
    reason = (provider_reason(exc) or "").lower()
    if "cache_control" in reason and "cache_control" in str(params):
        return _no_cache_marks(params), extra
    if ("effort" in reason or "output_config" in reason) and extra:
        return params, {}
    return None


NO_CREDIT = ("Your Anthropic account has no credit left, so the AI service refused the call. Add credit in the "
             "Anthropic Console (Plans and Billing), or use a key from an account that has credit.")


def _plain_error(llm: LLMSettings, exc: Exception) -> LLMUnavailable:
    """The provider's error as a sentence a person can act on. The SDK is only needed to tell its errors apart."""
    try:
        import anthropic
    except ImportError:  # a client that is not the SDK (tests, a stand-in) failed
        return LLMUnavailable(f"The AI call failed: {type(exc).__name__}.")
    reason = provider_reason(exc)
    if isinstance(exc, anthropic.PermissionDeniedError) and reason and llm.provider != "bedrock":
        why = f"The AI service did not allow this call. It said: {reason}"
        _REJECTED[(llm.provider, llm.model_id)] = why
        return LLMUnavailable(why)
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        if llm.provider == "bedrock":
            why = ("AWS did not let PRISM use the AI model. Check that your AWS role may call Bedrock for this "
                   f"model, or sign in again: aws sso login --profile {llm.aws_profile or '<profile>'}.")
        else:
            why = "The AI service did not accept the key. Check the API key in Settings > LLM connection."
        _REJECTED[(llm.provider, llm.model_id)] = why
        return LLMUnavailable(why)
    if isinstance(exc, anthropic.NotFoundError):
        hint = (" Check the model id for your region, or set llm.bedrock_api: invoke in config.yaml."
                if llm.provider == "bedrock" else "")
        return LLMUnavailable(f"Model {llm.model_id!r} was not found for provider {llm.provider}.{hint}")
    if isinstance(exc, anthropic.RateLimitError):
        return LLMUnavailable("The provider is rate limiting requests; try again in a minute.")
    if isinstance(exc, anthropic.APIStatusError):
        if reason and "credit balance" in reason.lower():
            _REJECTED[(llm.provider, llm.model_id)] = NO_CREDIT
            return LLMUnavailable(NO_CREDIT)
        said = f" It said: {reason}" if reason else ""
        return LLMUnavailable(f"The AI service refused the call (error {exc.status_code}).{said}")
    aws = _aws_problem(exc, llm) if llm.provider == "bedrock" else None
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMUnavailable(aws or "Could not reach the provider (network error or timeout).")
    # AWS credential lookup (SSO) and similar setup errors
    return LLMUnavailable(aws or f"The AI call failed: {type(exc).__name__}.")


def complete(llm: LLMSettings, system: str, messages: list[dict[str, Any]], max_tokens: int = 16000) -> str:
    """One Messages API call; returns the text of the reply or raises LLMUnavailable."""
    response = _create(llm, max_tokens=max_tokens, system=system, messages=messages)
    if response.stop_reason == "refusal":
        raise LLMUnavailable("The model declined this request.")
    text = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
    if not text.strip():
        raise LLMUnavailable("The model returned no text.")
    return text


def converse(llm: LLMSettings, system: str | list[dict[str, Any]], messages: list[dict[str, Any]],
             tools: list[dict[str, Any]], max_tokens: int = 16000):
    """One turn of a tool-using conversation (the assistant, D100). Returns the SDK response unchanged, so the
    caller can pass its content blocks (thinking blocks included) back on the next call, as the API expects.
    Read-only tools run in core; the model never gets a tool that changes anything."""
    convo = _cache_tail(messages) if llm.prompt_cache else messages
    return _create(llm, max_tokens=max_tokens, system=system, messages=convo, tools=tools,
                   tool_choice={"type": "auto"})
