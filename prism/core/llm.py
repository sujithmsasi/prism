"""LLM provider access from config: the Anthropic API or Amazon Bedrock, chosen in config.yaml (D29).

Nothing else in PRISM imports a provider SDK. Callers get text back or an LLMUnavailable with a reason
they can show to a person, so a missing key or a failed call never breaks the flow that asked.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from prism.core.config import Settings

DEFAULT_MODELS = {"anthropic": "claude-opus-5-5", "bedrock": "anthropic.claude-opus-5-5"}
PROVIDERS = set(DEFAULT_MODELS)


class LLMUnavailable(RuntimeError):
    """The model could not be reached; the message is safe to show in the UI (never contains a secret)."""


@dataclass
class LLMSettings:
    provider: str = "anthropic"
    model_id: str = DEFAULT_MODELS["anthropic"]
    region: str | None = None
    api_key_env: str = "ANTHROPIC_API_KEY"
    aws_profile_env: str = "PRISM_AWS_PROFILE"
    effort: str = "low"
    timeout_seconds: float = 120.0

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


def load_llm_settings(settings: Settings) -> LLMSettings:
    load_dotenv(settings.root)
    raw: dict[str, Any] = {}
    for candidate in (settings.root / "config.yaml", settings.root / "config.example.yaml"):
        if candidate.exists():
            raw = (yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}).get("llm", {}) or {}
            break
    provider = (_set(os.environ.get("PRISM_LLM_PROVIDER")) or _set(raw.get("provider")) or "anthropic").lower()
    if provider not in PROVIDERS:
        provider = "anthropic"
    return LLMSettings(
        provider=provider,
        model_id=_set(os.environ.get("PRISM_LLM_MODEL")) or _set(raw.get("model_id")) or DEFAULT_MODELS[provider],
        region=_set(os.environ.get("PRISM_LLM_REGION")) or _set(raw.get("region")),
        api_key_env=_set(raw.get("api_key_env")) or "ANTHROPIC_API_KEY",
        aws_profile_env=_set(raw.get("aws_profile_env")) or "PRISM_AWS_PROFILE",
        effort=_set(raw.get("effort")) or "low",
        timeout_seconds=float(raw.get("timeout_seconds") or 120),
    )


def status(llm: LLMSettings) -> dict[str, Any]:
    """Whether a call can be attempted, and if not, why (for the UI)."""
    out = {**llm.public(), "available": False, "reason": None}
    try:
        import anthropic  # noqa: F401
    except ImportError:
        out["reason"] = 'The Anthropic SDK is not installed. Run: pip install -e ".[ai]"'
        return out
    if llm.provider == "anthropic" and not os.environ.get(llm.api_key_env):
        out["reason"] = f"No API key: set {llm.api_key_env} in .env and restart PRISM."
        return out
    if llm.provider == "bedrock" and not llm.region:
        out["reason"] = "Bedrock needs llm.region in config.yaml (or PRISM_LLM_REGION)."
        return out
    out["available"] = True
    return out


def _client(llm: LLMSettings):
    import anthropic

    if llm.provider == "bedrock":
        profile = os.environ.get(llm.aws_profile_env) or None
        return anthropic.AnthropicBedrockMantle(aws_region=llm.region, aws_profile=profile,
                                                timeout=llm.timeout_seconds, max_retries=1)
    return anthropic.Anthropic(api_key=os.environ.get(llm.api_key_env), timeout=llm.timeout_seconds,
                               max_retries=1)


def complete(llm: LLMSettings, system: str, messages: list[dict[str, Any]], max_tokens: int = 16000) -> str:
    """One Messages API call; returns the text of the reply or raises LLMUnavailable."""
    check = status(llm)
    if not check["available"]:
        raise LLMUnavailable(check["reason"])
    import anthropic

    try:
        response = _client(llm).messages.create(
            model=llm.model_id,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
            output_config={"effort": llm.effort},
        )
    except anthropic.AuthenticationError as exc:
        raise LLMUnavailable("The provider rejected the credentials (check the API key or AWS profile).") from exc
    except anthropic.NotFoundError as exc:
        raise LLMUnavailable(f"Model {llm.model_id!r} was not found for provider {llm.provider}.") from exc
    except anthropic.RateLimitError as exc:
        raise LLMUnavailable("The provider is rate limiting requests; try again in a minute.") from exc
    except anthropic.APIStatusError as exc:
        raise LLMUnavailable(f"The provider returned an error ({exc.status_code}).") from exc
    except anthropic.APIConnectionError as exc:
        raise LLMUnavailable("Could not reach the provider (network error or timeout).") from exc
    except Exception as exc:  # credentials lookup for Bedrock and similar setup errors
        raise LLMUnavailable(f"The AI call failed: {type(exc).__name__}.") from exc
    if response.stop_reason == "refusal":
        raise LLMUnavailable("The model declined this request.")
    text = "".join(b.text for b in response.content if getattr(b, "type", None) == "text")
    if not text.strip():
        raise LLMUnavailable("The model returned no text.")
    return text
