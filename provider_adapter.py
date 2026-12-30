"""Provider adapter for CBSE-Bench model calls.

This module is intentionally independent of ``run_model.py``.  It normalizes
Google Gemini and OpenAI-compatible chat-completion endpoints into one response
shape while preserving the caller's benchmark prompt and response schema.

No network request is made unless a caller explicitly invokes ``generate`` with
``mock=False``.  Mock mode is fully offline and deterministic.

Free-tier verification is local configuration only.  It is not a billing
guarantee and cannot by itself prove that a provider will not charge.
"""

from __future__ import annotations

import json
import os
import random
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Union
from urllib.parse import urlsplit

PROVIDER_GEMINI = "gemini"
PROVIDER_OPENAI = "openai"
PROVIDER_OPENAI_COMPATIBLE = "openai-compatible"

PROTOCOL_GEMINI_REST = "gemini-rest"
PROTOCOL_OPENAI_COMPATIBLE = "openai-compatible"

# Values accepted by the installed Groq SDK (1.7.0) for `reasoning_effort`.
# OpenAI-compatible GPT-OSS models on Groq support only low/medium/high.
SUPPORTED_REASONING_EFFORTS = ("none", "default", "low", "medium", "high")
GPT_OSS_REASONING_EFFORTS = ("low", "medium", "high")
# OpenRouter reasoning effort values (OpenAI-style, passed via reasoning.effort).
OPENROUTER_REASONING_EFFORTS = ("max", "xhigh", "high", "medium", "low", "minimal", "none")

# Vercel AI Gateway model pricing registry (USD per 1M tokens). Unknown models
# must be blocked (fail closed). Keep in sync with official Vercel pricing.
VERCEL_MODEL_PRICES = {
    "google/gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50},
    "google/gemini-3.1-flash-lite": {"input": 0.30, "output": 2.50},
    "minimax/minimax-m3.1-flash": {"input": 0.15, "output": 0.60},
}

_PROVIDER_ALIASES = {
    "gemini": "gemini",
    "google": "gemini",
    "google-gemini": "gemini",
    "openai": "openai",
    "openai-compatible": "openai-compatible",
    "openai_compatible": "openai-compatible",
    "compatible": "openai-compatible",
    "groq": "groq",
    "cloudflare": "cloudflare",
    "openrouter": "openrouter",
    "cerebras": "cerebras",
    "mistral": "mistral",
    "together": "together",
    "fireworks": "fireworks",
    "deepinfra": "deepinfra",
    "vercel": "vercel",
    "nvidia": "nvidia",
}

_PROVIDER_PROTOCOLS = {
    "gemini": PROTOCOL_GEMINI_REST,
    "openai": PROTOCOL_OPENAI_COMPATIBLE,
    "openai-compatible": PROTOCOL_OPENAI_COMPATIBLE,
    "groq": PROTOCOL_OPENAI_COMPATIBLE,
    "cloudflare": PROTOCOL_OPENAI_COMPATIBLE,
    "openrouter": PROTOCOL_OPENAI_COMPATIBLE,
    "cerebras": PROTOCOL_OPENAI_COMPATIBLE,
    "mistral": PROTOCOL_OPENAI_COMPATIBLE,
    "together": PROTOCOL_OPENAI_COMPATIBLE,
    "fireworks": PROTOCOL_OPENAI_COMPATIBLE,
    "deepinfra": PROTOCOL_OPENAI_COMPATIBLE,
    "vercel": PROTOCOL_OPENAI_COMPATIBLE,
    "nvidia": PROTOCOL_OPENAI_COMPATIBLE,
}

VERIFIED_PROVIDER_BASE_URLS = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "openai": "https://api.openai.com/v1",
    "openai-compatible": "https://api.openai.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "cerebras": "https://api.cerebras.ai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "together": "https://api.together.xyz/v1",
    "fireworks": "https://api.fireworks.ai/inference/v1",
    "deepinfra": "https://api.deepinfra.com/v1/openai",
    "vercel": "https://ai-gateway.vercel.sh/v1",
    "nvidia": "https://integrate.api.nvidia.com/v1",
}

DEFAULT_BASE_URLS = VERIFIED_PROVIDER_BASE_URLS

DEFAULT_API_KEY_ENVS = {
    "gemini": "GEMINI_API_KEY",
    "google": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openai-compatible": "OPENAI_API_KEY",
    "groq": "GROQ_API_KEY",
    "cloudflare": "CLOUDFLARE_API_TOKEN",
    "openrouter": "OPENROUTER_API_KEY",
    "cerebras": "CEREBRAS_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "together": "TOGETHER_API_KEY",
    "fireworks": "FIREWORKS_API_KEY",
    "deepinfra": "DEEPINFRA_API_KEY",
    "vercel": "AI_GATEWAY_API_KEY",
    "nvidia": "NVIDIA_API_KEY",
}

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class PreSendFailure(RuntimeError):
    """The first connection failed before the HTTP request could be sent."""


_urlopen = urllib.request.urlopen
_nvidia_open = urllib.request.build_opener(_NoRedirect()).open

try:
    from groq import Groq as _GroqSDK
except Exception:  # pragma: no cover - optional dependency
    _GroqSDK = None

Groq = _GroqSDK


def estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 4)


def is_daily_quota_error(msg: str) -> bool:
    # Canonical implementation lives in quota_limiter; keep a local fallback.
    try:
        from quota_limiter import is_daily_quota_error as _canonical
        return _canonical(msg)
    except Exception:
        m = (msg or "").lower()
        return ("per day" in m or "daily" in m or "rpd" in m or "tpd" in m
                or "3036" in m or "free allocation" in m)


def is_upstream_shared_pool_error(msg: str) -> bool:
    try:
        from quota_limiter import is_upstream_shared_pool_error as _canonical
        return _canonical(msg)
    except Exception:
        m = (msg or "").lower()
        return ("upstream_provider_shared_pool" in m or ("upstream" in m and "shared" in m and "pool" in m))


def is_account_daily_quota_error(msg: str) -> bool:
    try:
        from quota_limiter import is_account_daily_quota_error as _canonical
        return _canonical(msg)
    except Exception:
        return is_daily_quota_error(msg) and not is_upstream_shared_pool_error(msg)


def is_local_quota_error(msg: str) -> bool:
    try:
        from quota_limiter import is_local_quota_error as _canonical
        return _canonical(msg)
    except Exception:
        m = (msg or "").lower()
        return ("local quota" in m or "local rate limit" in m or "local_quota" in m)


def is_temporary_rate_limit(msg: str = "", status=None) -> bool:
    m = (msg or "").lower()
    if is_account_daily_quota_error(m):
        return False
    if is_upstream_shared_pool_error(m):
        return True
    if is_local_quota_error(m):
        return False
    if status is not None:
        try:
            if int(status) == 429:
                return True
        except (TypeError, ValueError):
            pass
    return (
        "rate limit" in m
        or "rate_limit" in m
        or "too many requests" in m
        or "429" in m
    )


def classify_openrouter_error(msg: str = "", status=None) -> str:
    m = (msg or "").lower()
    if is_upstream_shared_pool_error(m):
        return "upstream_shared_pool"
    if is_account_daily_quota_error(m):
        return "account_daily_quota"
    if is_local_quota_error(m):
        return "local_quota"
    if is_temporary_rate_limit(m, status):
        return "temporary_rate_limit"
    return "other"


def is_upstream_rate_limited(msg: str = "", status=None) -> bool:
    category = classify_openrouter_error(msg, status)
    return category in ("upstream_shared_pool", "temporary_rate_limit")


# Backwards/alternative names used by callers and tests.
is_upstream_shared_pool = is_upstream_shared_pool_error
is_rate_limited = is_temporary_rate_limit

for _name in ("is_cached_provider_quota_exhaustion", "is_provider_confirmed_daily_quota",
              "is_rpm_or_tpm_limit", "is_temporary_overload", "is_reasoning_token_exhaustion",
              "is_ambiguous_http_429", "is_local_rpd_exhaustion", "is_local_tpd_exhaustion"):
    try:
        import quota_limiter as _ql
        globals()[_name] = getattr(_ql, _name)
    except Exception:
        pass
classify_quota_error = classify_openrouter_error
classify_rate_limit_error = classify_openrouter_error
classify_generation_error = classify_openrouter_error


def is_gpt_oss_model(model: str) -> bool:
    name = str(model or "").strip().lower()
    return name.startswith("openai/gpt-oss-") or name.startswith("gpt-oss-")


def normalize_reasoning_effort(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


class ProviderError(RuntimeError):
    pass


class AuthenticationError(ProviderError):
    pass


class PermissionDeniedError(ProviderError):
    pass


class AccessDeniedError(PermissionDeniedError):
    pass


class RateLimitError(ProviderError):
    pass


class ServerError(ProviderError):
    pass


class ProviderServerError(ServerError):
    pass


class BudgetExceededError(ProviderError):
    pass


class DailyQuotaExhausted(ProviderError):
    pass


class CachedProviderQuotaExhausted(ProviderError):
    """Local cached provider-quota exhaustion (no HTTP request attempted).

    This is a preflight block read from persisted quota state. It must not be
    reported as a fresh provider rejection or carry a synthetic HTTP status.
    """
    pass


class UpstreamRateLimited(ProviderError):
    pass


class UpstreamProviderMismatchError(ProviderError):
    pass


@dataclass
class TokenUsage:
    prompt: Optional[int] = None
    completion: Optional[int] = None
    total: Optional[int] = None

    def to_dict(self) -> Dict[str, Optional[int]]:
        return {
            "prompt": self.prompt,
            "completion": self.completion,
            "total": self.total,
        }


@dataclass
class ProviderConfig:
    provider: str = PROVIDER_OPENAI
    model: str = ""
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    api_key_env: Optional[str] = None
    timeout_seconds: float = 60.0
    temperature: float = 0.0
    max_output_tokens: int = 1024
    retries: int = 3
    reasoning_effort: Optional[str] = None
    thinking_level: Optional[str] = None
    retry_backoff_base: float = 2.0
    retry_backoff_cap: float = 30.0
    mock: bool = False

    zero_budget: bool = False
    track_usage_only: bool = False
    budget_usd: Optional[float] = None
    budget_tokens: Optional[int] = None
    price_input_per_1m: Optional[float] = None
    price_output_per_1m: Optional[float] = None
    verified_free_models: Any = field(default_factory=tuple)
    verified_free_configs: Any = None
    verified_free_model_configs: Any = None
    free_tier_models: Any = None
    free_model_configs: Any = None

    quota_limiter: Any = None
    quota_limits: Optional[Dict[str, Any]] = None
    revalidate_cached_provider_quota_once: bool = False

    transport: Optional[Callable[[Any], Any]] = None
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], float] = time.perf_counter

    extra: Dict[str, Any] = field(default_factory=dict)
    raise_on_fatal_errors: bool = True

    def canonical_provider(self) -> str:
        raw = (self.provider or "").strip().lower()
        return _PROVIDER_ALIASES.get(raw, raw or PROVIDER_OPENAI)

    def resolved_protocol(self) -> str:
        provider = self.canonical_provider()
        if provider in _PROVIDER_PROTOCOLS:
            return _PROVIDER_PROTOCOLS[provider]
        return PROTOCOL_OPENAI_COMPATIBLE

    def normalized_provider(self) -> str:
        return self.canonical_provider()

    def resolved_base_url(self) -> str:
        provider = self.canonical_provider()
        base = self.base_url
        if base is None and provider == "cloudflare":
            account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
            if account_id:
                base = "https://api.cloudflare.com/client/v4/accounts/%s/ai/v1" % account_id.strip()
        if base is None and provider == "ollama":
            base = "http://127.0.0.1:11434/v1"
        if base is None:
            base = VERIFIED_PROVIDER_BASE_URLS.get(provider)
        if base is None:
            raise ValueError("base URL is required for provider: " + str(provider))
        parsed = urlsplit(str(base))
        if not parsed.scheme or not parsed.netloc:
            raise ValueError("invalid base URL: " + str(base))
        expected = VERIFIED_PROVIDER_BASE_URLS.get(provider)
        if expected is not None and provider != "cloudflare":
            expected_parsed = urlsplit(expected)
            if parsed.netloc != expected_parsed.netloc:
                raise ValueError(
                    "base URL does not match provider " + str(provider) + ": " + str(base)
                )
        return str(base).rstrip("/")

    def resolved_api_key_env(self) -> str:
        if self.api_key_env:
            return self.api_key_env
        provider_name = (self.provider or "").strip().lower()
        if provider_name in DEFAULT_API_KEY_ENVS:
            return DEFAULT_API_KEY_ENVS[provider_name]
        canonical = self.canonical_provider()
        if canonical in DEFAULT_API_KEY_ENVS:
            return DEFAULT_API_KEY_ENVS[canonical]
        return f"{canonical.upper().replace('-', '_')}_API_KEY"

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        for key in ("transport", "sleep", "now", "quota_limiter", "api_key"):
            data.pop(key, None)
        data["api_key"] = None
        return data


@dataclass
class ModelResponse:
    provider: str
    model_id: str
    answer: Optional[str]
    latency_ms: Optional[int]
    token_usage: Dict[str, Optional[int]]
    status: str
    error: Optional[str]
    attempt: int
    protocol: Optional[str] = None
    http_status: Optional[int] = None
    base_url: Optional[str] = None
    request_id: Optional[str] = None
    raw: Optional[Dict[str, Any]] = None
    finish_reason: Optional[str] = None
    timestamp: Optional[str] = None
    returned_model_id: Optional[str] = None
    inference_provider: Optional[str] = None
    reported_cost_usd: Optional[float] = None
    requested_upstream_provider: Optional[str] = None
    actual_upstream_provider: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "protocol": self.protocol,
            "model_id": self.model_id,
            "answer": self.answer,
            "latency_ms": self.latency_ms,
            "token_usage": dict(self.token_usage or {}),
            "status": self.status,
            "error": self.error,
            "attempt": self.attempt,
            "http_status": self.http_status,
            "base_url": self.base_url,
            "request_id": self.request_id,
            "raw": self.raw,
            "finish_reason": self.finish_reason,
            "timestamp": self.timestamp,
            "returned_model_id": self.returned_model_id,
            "inference_provider": self.inference_provider,
            "reported_cost_usd": self.reported_cost_usd,
            "requested_upstream_provider": getattr(self, "requested_upstream_provider", None),
            "actual_upstream_provider": self.inference_provider,
        }


AdapterConfig = ProviderConfig
ProviderResponse = ModelResponse
NormalizedResponse = ModelResponse


MAX_PLAUSIBLE_RESET_SECONDS = 30 * 24 * 60 * 60


def _coerce_now(now=None):
    if now is None:
        return time.time()
    try:
        return float(now)
    except (TypeError, ValueError):
        try:
            return float(now.timestamp())
        except Exception:
            return time.time()


def parse_retry_delay(value, now=None):
    """Parse a retry/reset value into a relative delay in seconds.

    Handles Retry-After durations, HTTP dates, Unix epoch seconds/ms, and ISO
    8601 timestamps.  Returns None for unknown/malformed/implausible values.
    """
    import math
    current = _coerce_now(now)
    if isinstance(value, bool) or value is None:
        return None

    # Numeric: relative seconds, Unix epoch seconds, or Unix epoch ms.
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number) or number < 0:
            return None
        if number >= 1e12:
            number = number / 1000.0
        if number >= 1e9:
            relative = number - current
        else:
            relative = number
        if relative < 0:
            relative = 0.0
        if relative > MAX_PLAUSIBLE_RESET_SECONDS:
            return None
        return float(relative)

    text = str(value).strip()
    if not text:
        return None

    import math
    import re
    from datetime import datetime, timezone

    # Direct numeric string.
    try:
        number = float(text)
        if math.isfinite(number) and number >= 0:
            if number >= 1e12:
                number = number / 1000.0
            if number >= 1e9:
                relative = number - current
            else:
                relative = number
            if relative < 0:
                relative = 0.0
            if relative <= MAX_PLAUSIBLE_RESET_SECONDS:
                return float(relative)
            return None
    except ValueError:
        pass

    # HTTP-date form of Retry-After.
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            relative = dt.timestamp() - current
            if relative < 0:
                relative = 0.0
            if relative <= MAX_PLAUSIBLE_RESET_SECONDS:
                return float(relative)
            return None
    except Exception:
        pass

    # ISO 8601 reset timestamp.
    iso_match = re.search(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)", text)
    if iso_match:
        txt = iso_match.group(1).replace(" ", "T").replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(txt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            relative = dt.timestamp() - current
            if relative < 0:
                relative = 0.0
            if relative <= MAX_PLAUSIBLE_RESET_SECONDS:
                return float(relative)
            return None
        except Exception:
            pass

    # Embedded Unix epoch in text (seconds or ms).
    for m in re.finditer(r"(?<!\d)(\d{10,13})(?!\d)", text):
        number = float(m.group(1))
        if number >= 1e12:
            number = number / 1000.0
        relative = number - current
        if relative < 0:
            relative = 0.0
        if relative <= MAX_PLAUSIBLE_RESET_SECONDS:
            return float(relative)

    # Groq-style durations and explicit units.
    patterns = (
        r"retry[- ]?after[^0-9]*([0-9]+(?:\.[0-9]+)?)\s*(ms|milliseconds|s|sec|seconds)?",
        r"try again in[^0-9]*([0-9]+(?:\.[0-9]+)?)\s*(ms|milliseconds|s|sec|seconds)?",
        r"retry in[^0-9]*([0-9]+(?:\.[0-9]+)?)\s*(ms|milliseconds|s|sec|seconds)?",
        r"(?:^|\s)([0-9]+(?:\.[0-9]+)?)\s*(ms|milliseconds)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                number = float(match.group(1))
            except ValueError:
                continue
            unit = (match.group(2) or "").lower() if match.lastindex and match.lastindex >= 2 else ""
            if unit.startswith("ms") or unit.startswith("milli"):
                number = number / 1000.0
            if number < 0 or not math.isfinite(number):
                return None
            if number > MAX_PLAUSIBLE_RESET_SECONDS:
                return None
            return float(number)

    return None


class ProviderAdapter:
    def __init__(self, config=None, **kwargs):
        if config is None:
            config = ProviderConfig(**kwargs)
        elif isinstance(config, Mapping):
            config = ProviderConfig(**dict(config), **kwargs)
        elif kwargs:
            merged = config.to_dict()
            merged.update(kwargs)
            config = ProviderConfig(**merged)
        self.config = config
        self.provider = self.config.canonical_provider()
        self.protocol = self.config.resolved_protocol()
        self.model = self.config.model
        self.base_url = self.config.resolved_base_url()
        self._cumulative_cost_usd = 0.0
        self._cumulative_tokens = 0
        self._metrics = {
            "requests": 0,
            "successes": 0,
            "errors": 0,
            "empties": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "latency_ms": 0,
            "retries": 0,
        }

    @property
    def requested_upstream_provider(self) -> Optional[str]:
        """Upstream provider explicitly requested through OpenRouter routing."""
        cfg = getattr(self.config, "extra", None) or {}
        if not isinstance(cfg, dict):
            return None
        routing = cfg.get("provider")
        if not isinstance(routing, dict):
            return None
        only = routing.get("only")
        if isinstance(only, (list, tuple)) and only:
            value = str(only[0]).strip()
            return value or None
        return None

    def generate(
        self,
        prompt,
        *,
        model=None,
        max_output_tokens=None,
        temperature=None,
        retries=None,
        reasoning_effort=None,
        thinking_level=None,
        mock=None,
        est_prompt_tokens=None,
        quota_limiter=None,
        quota_limits=None,
        timeout_seconds=None,
        base_url=None,
        api_key=None,
        include_raw=False,
    ):
        effective_model = model or self.config.model
        effective_max_tokens = int(max_output_tokens if max_output_tokens is not None else self.config.max_output_tokens)
        effective_temperature = self.config.temperature if temperature is None else temperature
        effective_reasoning_effort = self._validate_reasoning_effort(
            self.config.reasoning_effort if reasoning_effort is None else reasoning_effort,
            effective_model,
        )
        effective_thinking_level = self.config.thinking_level if thinking_level is None else thinking_level
        effective_retries = int(retries if retries is not None else self.config.retries)
        effective_mock = self.config.mock if mock is None else bool(mock)
        effective_timeout = float(timeout_seconds if timeout_seconds is not None else self.config.timeout_seconds)
        effective_base_url = (base_url or self.base_url).rstrip("/")
        effective_quota_limiter = quota_limiter if quota_limiter is not None else self.config.quota_limiter
        effective_quota_limits = quota_limits if quota_limits is not None else self.config.quota_limits

        if effective_retries < 1:
            effective_retries = 1

        if effective_mock:
            return self._mock_response(
                prompt=prompt,
                model=effective_model,
                base_url=effective_base_url,
                max_output_tokens=effective_max_tokens,
                reasoning_effort=effective_reasoning_effort,
            )

        if self.config.zero_budget and not self.config.track_usage_only and (
            effective_quota_limiter is None or effective_quota_limits is None
        ):
            raise ValueError("zero-budget mode requires quota_limiter and quota_limits")

        self._enforce_budget(
            model=effective_model,
            prompt=prompt,
            max_output_tokens=effective_max_tokens,
            retries=effective_retries,
            est_prompt_tokens=est_prompt_tokens,
            base_url=effective_base_url,
            provider=self.provider,
        )

        api_key_value = api_key if api_key is not None else self._resolve_api_key()

        self._metrics["requests"] += 1
        last_error = None
        last_status = None
        attempt = 0

        for attempt in range(1, effective_retries + 1):
            if attempt > 1:
                self._metrics["retries"] += 1

            if effective_quota_limiter is not None and effective_quota_limits is not None:
                est_tokens = max(1, (est_prompt_tokens or estimate_tokens(prompt)) + effective_max_tokens)
                try:
                    if self.provider in ("nvidia", "vercel"):
                        reservation = effective_quota_limiter.acquire(effective_model, est_tokens, effective_quota_limits,
                                                                      api_key=api_key_value, return_reservation=True)
                    else:
                        effective_quota_limiter.acquire(effective_model, est_tokens, effective_quota_limits, api_key=api_key_value)
                except Exception as exc:
                    exc_name = type(exc).__name__
                    msg = self._redact(str(exc), api_key_value)
                    if "CachedProviderQuotaExhausted" in exc_name:
                        allow_reval = bool(getattr(self.config, "revalidate_cached_provider_quota_once", False))
                        if not allow_reval:
                            err = CachedProviderQuotaExhausted(msg)
                            err.source = getattr(exc, "source", "local_cache")
                            err.http_request_attempted = False
                            err.status = None
                            err.http_status = None
                            err.quota_scope = getattr(exc, "quota_scope", None)
                            err.quota_date = getattr(exc, "quota_date", None)
                            err.provider_error_message = self._redact(getattr(exc, "provider_error_message", None), api_key_value)
                            err.provider_error_code = getattr(exc, "provider_error_code", None)
                            err.cached_evidence = getattr(exc, "cached_evidence", None)
                            if self.config.raise_on_fatal_errors:
                                raise err from exc
                            return self._error_response(
                                provider=self.provider,
                                protocol=self.protocol,
                                model=effective_model,
                                base_url=effective_base_url,
                                error=msg,
                                attempt=attempt,
                                http_status=None,
                            )
                        # Operator explicitly requested one revalidation attempt.
                        # Safety: only for zero-budget/track-usage-only flows that are already
                        # guarded by caller; never auto-clear flags. The single real request
                        # below will confirm/refresh evidence.
                    elif "DailyQuotaExhausted" in exc_name:
                        # Local quota exhaustion (RPD/TPD/local guard). No HTTP request attempted.
                        err = DailyQuotaExhausted(msg)
                        err.source = "local"
                        err.http_request_attempted = False
                        err.status = None
                        err.http_status = None
                        if self.config.raise_on_fatal_errors:
                            raise err from exc
                        return self._error_response(
                            provider=self.provider,
                            protocol=self.protocol,
                            model=effective_model,
                            base_url=effective_base_url,
                            error=msg,
                            attempt=attempt,
                            http_status=None,
                        )
                    elif is_daily_quota_error(msg) and not is_upstream_shared_pool_error(msg):
                        # Provider-reported daily quota from a real response path should be
                        # marked by the HTTP handling below; if it surfaces here, preserve
                        # it as provider-reported but do not fabricate HTTP metadata.
                        err = DailyQuotaExhausted(msg)
                        err.source = "provider"
                        err.http_request_attempted = bool(getattr(exc, "http_status", None) is not None or getattr(exc, "status", None) is not None)
                        err.status = getattr(exc, "status", None)
                        err.http_status = getattr(exc, "http_status", None)
                        if self.config.raise_on_fatal_errors:
                            raise err from exc
                        return self._error_response(
                            provider=self.provider,
                            protocol=self.protocol,
                            model=effective_model,
                            base_url=effective_base_url,
                            error=msg,
                            attempt=attempt,
                            http_status=err.http_status,
                        )
                    else:
                        raise

            try:
                t0 = self.config.now()
                raw_text, usage, http_status, request_id, raw_payload, finish_reason, returned_model_id, inference_provider, reported_cost_usd = self._do_request(
                    prompt=prompt,
                    model=effective_model,
                    base_url=effective_base_url,
                    api_key=api_key_value,
                    max_output_tokens=effective_max_tokens,
                    temperature=effective_temperature,
                    timeout_seconds=effective_timeout,
                    include_raw=include_raw,
                    reasoning_effort=effective_reasoning_effort,
                    thinking_level=effective_thinking_level,
                )
                if self.provider == "openrouter" and self.requested_upstream_provider is not None and inference_provider is not None:
                    if str(self.requested_upstream_provider).strip().lower() != str(inference_provider).strip().lower():
                        raise UpstreamProviderMismatchError(
                            "unexpected upstream provider: requested=%s actual=%s"
                            % (self.requested_upstream_provider, inference_provider)
                        )
                latency_ms = int((self.config.now() - t0) * 1000)

                prompt_tokens = usage.get("prompt")
                completion_tokens = usage.get("completion")
                total_tokens = usage.get("total")
                if self.provider == "nvidia" and effective_quota_limiter is not None and effective_quota_limits is not None:
                    actual = total_tokens
                    parts_valid = all(type(n) is int and n >= 0 for n in (prompt_tokens, completion_tokens))
                    if actual is None and parts_valid:
                        actual = prompt_tokens + completion_tokens
                    if (type(actual) is int and actual > 0 and 200 <= http_status < 300
                            and (not parts_valid or actual >= prompt_tokens + completion_tokens)):
                        effective_quota_limiter.reconcile(effective_model, estimated_tokens=est_tokens,
                            actual_tokens=actual, limits=effective_quota_limits, api_key=api_key_value,
                            reservation=reservation)
                if total_tokens is None and (prompt_tokens is not None or completion_tokens is not None):
                    total_tokens = (prompt_tokens or 0) + (completion_tokens or 0)

                self._cumulative_tokens += int(total_tokens or 0)
                if self.config.price_input_per_1m is not None and self.config.price_output_per_1m is not None:
                    pt = prompt_tokens if prompt_tokens is not None else estimate_tokens(prompt)
                    ct = completion_tokens if completion_tokens is not None else estimate_tokens(raw_text or "")
                    self._cumulative_cost_usd += (pt / 1e6) * self.config.price_input_per_1m + (ct / 1e6) * self.config.price_output_per_1m

                self._metrics["prompt_tokens"] += int(prompt_tokens or 0)
                self._metrics["completion_tokens"] += int(completion_tokens or 0)
                self._metrics["total_tokens"] += int(total_tokens or 0)
                self._metrics["latency_ms"] += int(latency_ms or 0)

                if raw_text is None or not str(raw_text).strip():
                    # An empty completion is a failed answer, but the request still
                    # consumed tokens and may have a meaningful finish_reason (for
                    # example "length" when reasoning exhausted max_tokens).
                    self._metrics["errors"] += 1
                    self._metrics["empties"] += 1
                    empty_usage = {
                        "prompt": prompt_tokens,
                        "completion": completion_tokens,
                        "total": total_tokens,
                    }
                    if "reasoning" in (usage or {}):
                        empty_usage["reasoning"] = usage.get("reasoning")
                        empty_usage["reasoning_tokens"] = usage.get("reasoning")
                    return {
                        "provider": self.provider,
                        "protocol": self.protocol,
                        "model_id": effective_model,
                        "answer": raw_text if raw_text is not None else "",
                        "latency_ms": latency_ms,
                        "token_usage": empty_usage,
                        "status": "empty",
                        "error": "empty model response",
                        "attempt": attempt,
                        "http_status": http_status,
                        "base_url": effective_base_url,
                        "request_id": request_id,
                        "raw": raw_payload if include_raw else None,
                        "finish_reason": finish_reason,
                        "reasoning_effort": effective_reasoning_effort,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "returned_model_id": returned_model_id,
                        "inference_provider": inference_provider,
                        "reported_cost_usd": reported_cost_usd,
                    }

                self._metrics["successes"] += 1

                success_usage = {
                    "prompt": prompt_tokens,
                    "completion": completion_tokens,
                    "total": total_tokens,
                }
                if "reasoning" in (usage or {}):
                    success_usage["reasoning"] = usage.get("reasoning")
                    success_usage["reasoning_tokens"] = usage.get("reasoning")

                return {
                    "provider": self.provider,
                    "protocol": self.protocol,
                    "model_id": effective_model,
                    "answer": raw_text,
                    "latency_ms": latency_ms,
                    "token_usage": success_usage,
                    "status": "success",
                    "error": None,
                    "attempt": attempt,
                    "http_status": http_status,
                    "base_url": effective_base_url,
                    "request_id": request_id,
                    "raw": raw_payload if include_raw else None,
                    "finish_reason": finish_reason,
                    "reasoning_effort": effective_reasoning_effort,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "returned_model_id": returned_model_id,
                    "inference_provider": inference_provider,
                    "reported_cost_usd": reported_cost_usd,
                    "requested_upstream_provider": self.requested_upstream_provider,
                    "actual_upstream_provider": inference_provider,
                }

            except Exception as exc:
                if (isinstance(exc, PreSendFailure) and self.provider == "nvidia"
                        and effective_quota_limiter is not None and effective_quota_limits is not None):
                    effective_quota_limiter.release_pre_send(effective_model, est_tokens, effective_quota_limits,
                                                             api_key=api_key_value, reservation=reservation)
                last_error = self._redact(str(exc), api_key_value)
                last_status = getattr(exc, "status", None) or getattr(exc, "code", None)
                msg = last_error.lower()

                if isinstance(exc, (AuthenticationError, PermissionDeniedError, DailyQuotaExhausted, UpstreamProviderMismatchError)):
                    self._metrics["errors"] += 1
                    raise exc

                # Structured HTTP status codes take precedence over any text in
                # metadata, timestamps, headers, or request IDs.
                try:
                    status_code = int(last_status) if last_status is not None else None
                except (TypeError, ValueError):
                    status_code = None

                if status_code == 401 or (
                    status_code is None
                    and ("unauthorized" in msg or "invalid api key" in msg or "api key" in msg)
                ):
                    if self.config.raise_on_fatal_errors:
                        raise AuthenticationError(self._redact(last_error, api_key_value)) from exc
                    return self._error_response(
                        provider=self.provider,
                        protocol=self.protocol,
                        model=effective_model,
                        base_url=effective_base_url,
                        error=self._redact(last_error, api_key_value),
                        attempt=attempt,
                        http_status=last_status,
                    )

                if status_code == 403 or (
                    status_code is None
                    and (
                        "forbidden" in msg
                        or "access denied" in msg
                        or "permission denied" in msg
                        or "1010" in msg
                    )
                ):
                    if self.config.raise_on_fatal_errors:
                        raise PermissionDeniedError(self._redact(last_error, api_key_value)) from exc
                    return self._error_response(
                        provider=self.provider,
                        protocol=self.protocol,
                        model=effective_model,
                        base_url=effective_base_url,
                        error=self._redact(last_error, api_key_value),
                        attempt=attempt,
                        http_status=last_status,
                    )

                # Daily quota exhaustion is terminal; a 429 without daily/per-day
                # indicators is an ordinary temporary upstream rate limit.
                if is_daily_quota_error(msg) and not is_upstream_shared_pool_error(msg):
                    if effective_quota_limiter is not None:
                        evidence = {
                            "provider_error_message": self._redact(last_error, api_key_value),
                            "provider_error_code": str(status_code) if status_code is not None else (str(last_status) if last_status is not None else None),
                            "http_status": status_code if status_code is not None else last_status,
                            "observed_at": datetime.now(timezone.utc).isoformat(),
                            "source": "provider_http",
                        }
                        try:
                            effective_quota_limiter.mark_provider_daily_exhausted(effective_model, api_key=api_key_value, evidence=evidence)
                        except TypeError:
                            try:
                                effective_quota_limiter.mark_provider_daily_exhausted(effective_model, api_key=api_key_value)
                            except Exception:
                                try:
                                    effective_quota_limiter.mark_daily_exhausted(effective_model, provider_daily=True, api_key=api_key_value)
                                except Exception:
                                    pass
                        except Exception:
                            try:
                                effective_quota_limiter.mark_daily_exhausted(effective_model, provider_daily=True, api_key=api_key_value)
                            except Exception:
                                pass
                    if self.config.raise_on_fatal_errors:
                        _daily_exc = DailyQuotaExhausted(self._redact(last_error, api_key_value))
                        _daily_exc.status = status_code if status_code is not None else last_status
                        _daily_exc.http_status = status_code if status_code is not None else last_status
                        _daily_exc.source = "provider"
                        _daily_exc.http_request_attempted = True
                        _daily_exc.provider_error_message = self._redact(last_error, api_key_value)
                        _daily_exc.provider_error_code = str(_daily_exc.http_status) if _daily_exc.http_status is not None else None
                        raise _daily_exc from exc
                    return self._error_response(
                        provider=self.provider,
                        protocol=self.protocol,
                        model=effective_model,
                        base_url=effective_base_url,
                        error=self._redact(last_error, api_key_value),
                        attempt=attempt,
                        http_status=status_code if status_code is not None else last_status,
                    )

                retryable = self._is_retryable(last_status, msg)
                if attempt < effective_retries and retryable:
                    # Provider-requested delays take precedence and are never
                    # shortened. They may be carried on the exception, in its
                    # headers, or embedded in the (redacted) error message.
                    retry_after = getattr(exc, "retry_after", None)
                    if retry_after is None:
                        headers = getattr(exc, "headers", None)
                        if headers is None:
                            resp = getattr(exc, "response", None)
                            headers = getattr(resp, "headers", None) if resp is not None else None
                        if headers is not None and hasattr(headers, "get"):
                            retry_after = headers.get("Retry-After") or headers.get("retry-after")
                    parsed_delay = self._parse_retry_delay(retry_after)
                    header_retry_after_present = retry_after is not None
                    if parsed_delay is None:
                        parsed_delay = self._parse_retry_delay(msg)
                    if parsed_delay is not None and header_retry_after_present:
                        # Respect an actually present Retry-After value.
                        delay = max(0.0, parsed_delay)
                    elif parsed_delay is not None:
                        delay = max(0.0, parsed_delay)
                    else:
                        delay = min(
                            self.config.retry_backoff_cap,
                            self.config.retry_backoff_base ** max(0, attempt - 1),
                        )
                        # Bounded exponential backoff with jitter.
                        delay = delay * (1.0 + random.uniform(0.0, 0.25))
                    self.config.sleep(delay)
                    continue

                self._metrics["errors"] += 1
                return self._error_response(
                    provider=self.provider,
                    protocol=self.protocol,
                    model=effective_model,
                    base_url=effective_base_url,
                    error=self._redact(last_error, api_key_value),
                    attempt=attempt,
                    http_status=last_status,
                )

        self._metrics["errors"] += 1
        return self._error_response(
            provider=self.provider,
            protocol=self.protocol,
            model=effective_model,
            base_url=effective_base_url,
            error=self._redact(last_error or "unknown error", api_key_value),
            attempt=attempt or effective_retries,
            http_status=last_status,
        )

    def generate_many(self, prompts, **kwargs):
        return [self.generate(prompt, **kwargs) for prompt in prompts]

    generate_one = generate
    generate_batch = generate_many
    __call__ = generate

    def usage_snapshot(self):
        return {
            "provider": self.provider,
            "protocol": self.protocol,
            "model": self.config.model,
            "base_url": self.base_url,
            "cumulative_cost_usd": self._cumulative_cost_usd,
            "cumulative_tokens": self._cumulative_tokens,
            "metrics": dict(self._metrics),
        }

    def mock_answer(self, prompt, model=None):
        effective_model = model or self.config.model
        return "[MOCK ANSWER] provider=" + self.provider + " model=" + str(effective_model) + ": " + str(prompt)[:120]

    def _resolve_api_key(self):
        if self.config.api_key:
            return self.config.api_key
        env_name = self.config.resolved_api_key_env()
        value = os.getenv(env_name)
        if not value:
            if self.provider == "ollama":
                return "ollama"
            raise AuthenticationError(env_name + " is not set")
        return value

    def _redact(self, text, api_key=None):
        result = str(text)
        keys = []
        if api_key:
            keys.append(api_key)
        if self.config.api_key:
            keys.append(self.config.api_key)
        for key in keys:
            if key:
                result = result.replace(key, "[REDACTED]")
        return result

    def _validate_reasoning_effort(self, value, model):
        effort = normalize_reasoning_effort(value)
        if effort is None:
            return None
        if self.provider == "groq":
            if effort not in SUPPORTED_REASONING_EFFORTS:
                allowed = ", ".join(SUPPORTED_REASONING_EFFORTS)
                raise ValueError(
                    "unsupported reasoning_effort " + repr(effort) + "; expected one of: " + allowed
                )
            if is_gpt_oss_model(model) and effort not in GPT_OSS_REASONING_EFFORTS:
                allowed = ", ".join(GPT_OSS_REASONING_EFFORTS)
                raise ValueError(
                    "reasoning_effort " + repr(effort) + " is not supported for " + str(model)
                    + "; expected one of: " + allowed
                )
            return effort
        if self.provider == "openrouter":
            if effort not in OPENROUTER_REASONING_EFFORTS:
                allowed = ", ".join(OPENROUTER_REASONING_EFFORTS)
                raise ValueError(
                    "unsupported reasoning_effort " + repr(effort) + "; expected one of: " + allowed
                )
            return effort
        if self.provider in ("nvidia", "vercel"):
            if effort not in OPENROUTER_REASONING_EFFORTS:
                allowed = ", ".join(OPENROUTER_REASONING_EFFORTS)
                raise ValueError(
                    "unsupported reasoning_effort " + repr(effort) + "; expected one of: " + allowed
                )
            return effort
        if self.provider == "cloudflare":
            # Cloudflare GLM 4.7 Flash has no reasoning effort levels; reasoning is
            # controlled by chat_template_kwargs.enable_thinking (boolean).
            if effort != "none":
                raise ValueError(
                    "reasoning_effort " + repr(effort) + " is not supported for cloudflare; "
                    "use 'none' to disable reasoning via chat_template_kwargs.enable_thinking=false"
                )
            return effort
        if self.provider == "ollama":
            return effort
        raise ValueError("reasoning_effort is only supported for the groq, openrouter, nvidia, cloudflare, and vercel providers")

    def _verified_config_sources(self):
        sources = []
        for attr in (
            "verified_free_models",
            "verified_free_configs",
            "verified_free_model_configs",
            "free_tier_models",
            "free_model_configs",
        ):
            value = getattr(self.config, attr, None)
            if value is not None:
                sources.append(value)
        return sources

    def _normalize_url(self, value):
        return str(value).strip().rstrip("/")

    def _is_paid_config(self, config):
        if not isinstance(config, Mapping):
            return False
        keys = (
            "price_input_per_1m",
            "price_output_per_1m",
            "input_price",
            "output_price",
            "input_price_per_1m",
            "output_price_per_1m",
        )
        for key in keys:
            value = config.get(key)
            if value not in (None, 0):
                try:
                    if float(value) != 0.0:
                        return True
                except (TypeError, ValueError):
                    return True
        prices = config.get("prices")
        if isinstance(prices, Mapping):
            for value in prices.values():
                if value not in (None, 0):
                    try:
                        if float(value) != 0.0:
                            return True
                    except (TypeError, ValueError):
                        return True
        return False

    def _config_models(self, config):
        models = []
        for key in ("model", "models", "model_id", "model_ids", "free_models", "free_model"):
            if key in config:
                value = config[key]
                if isinstance(value, (list, tuple, set)):
                    models.extend(str(v) for v in value)
                else:
                    models.append(str(value))
        return models

    def _match_verified_config(self, config, provider, base_url, model):
        if isinstance(config, str):
            return config == str(model)

        if isinstance(config, (list, tuple, set)):
            return any(self._match_verified_config(item, provider, base_url, model) for item in config)

        if isinstance(config, Mapping):
            # A single verification record.
            if any(
                key in config
                for key in (
                    "provider",
                    "provider_name",
                    "base_url",
                    "endpoint",
                    "url",
                    "model",
                    "models",
                    "model_id",
                    "model_ids",
                    "verified",
                    "free_models",
                )
            ):
                cfg_provider = config.get("provider", config.get("provider_name"))
                if cfg_provider is not None and str(cfg_provider).strip().lower() not in (provider, "*"):
                    alias = _PROVIDER_ALIASES.get(str(cfg_provider).strip().lower(), str(cfg_provider).strip().lower())
                    if alias != provider:
                        return False

                cfg_endpoint = config.get("base_url", config.get("endpoint", config.get("url")))
                if cfg_endpoint is not None and self._normalize_url(cfg_endpoint) != base_url:
                    return False

                models = self._config_models(config)
                if models and str(model) not in models:
                    return False

                if config.get("verified") is False:
                    return False

                if self._is_paid_config(config):
                    raise ValueError("paid configuration is not allowed in zero-budget mode")

                if models:
                    return True

                # Nested mapping without explicit model list.
                for value in config.values():
                    if isinstance(value, (Mapping, list, tuple, set, str)):
                        if self._match_verified_config(value, provider, base_url, model):
                            return True
                return False

            # Provider/endpoint keyed mapping.
            for key, value in config.items():
                key_text = str(key).strip().lower()
                key_alias = _PROVIDER_ALIASES.get(key_text, key_text)
                if key_alias == provider or self._normalize_url(key) == base_url:
                    if self._match_verified_config(value, provider, base_url, model):
                        return True
            return any(
                self._match_verified_config(value, provider, base_url, model)
                for value in config.values()
                if isinstance(value, (Mapping, list, tuple, set, str))
            )

        # Support simple objects exposing verification attributes.
        for attr in ("provider", "provider_name", "base_url", "endpoint", "url", "model", "models"):
            if hasattr(config, attr):
                data = {}
                for source_attr, target in (
                    ("provider", "provider"),
                    ("provider_name", "provider"),
                    ("base_url", "base_url"),
                    ("endpoint", "base_url"),
                    ("url", "base_url"),
                    ("model", "model"),
                    ("models", "models"),
                ):
                    if hasattr(config, source_attr):
                        data[target] = getattr(config, source_attr)
                if data:
                    return self._match_verified_config(data, provider, base_url, model)
        return False

    def _is_verified_free_model(self, provider, base_url, model):
        for source in self._verified_config_sources():
            try:
                if self._match_verified_config(source, provider, base_url, model):
                    return True
            except ValueError:
                raise
        return False

    def _enforce_budget(self, *, model, prompt, max_output_tokens, retries, est_prompt_tokens=None, base_url=None, provider=None):
        provider = provider or self.provider
        base_url = (base_url or self.base_url).rstrip("/")

        retry_factor = max(1, int(retries or 1))

        if self.config.zero_budget:
            if provider == "openrouter":
                if model == "openrouter/free" or not str(model).endswith(":free"):
                    raise ValueError("openrouter zero-budget mode accepts only :free model IDs: " + str(model))
            if not self._is_verified_free_model(provider, base_url, model):
                raise ValueError("model not verified as free-tier for zero-budget mode: " + str(model))
            if self.config.price_input_per_1m not in (None, 0):
                raise ValueError("zero-budget mode requires zero input price")
            if self.config.price_output_per_1m not in (None, 0):
                raise ValueError("zero-budget mode requires zero output price")
            if self.config.budget_usd not in (None, 0):
                raise ValueError("zero-budget mode does not accept a paid USD budget")
            if self.config.budget_tokens not in (None, 0):
                raise ValueError("zero-budget mode does not accept a paid token budget")
            return

        est_prompt = est_prompt_tokens if est_prompt_tokens is not None else estimate_tokens(prompt)
        price_in = self.config.price_input_per_1m
        price_out = self.config.price_output_per_1m

        if self.config.budget_usd is not None:
            if price_in is None or price_out is None:
                raise ValueError("paid budget requires price_input_per_1m and price_output_per_1m")
            est_cost = retry_factor * (
                (est_prompt / 1e6) * float(price_in)
                + (max_output_tokens / 1e6) * float(price_out)
            )
            if self._cumulative_cost_usd + est_cost > float(self.config.budget_usd):
                raise BudgetExceededError("estimated cost would exceed remaining budget")

        if self.config.budget_tokens is not None:
            est_tokens = retry_factor * (est_prompt + max_output_tokens)
            if self._cumulative_tokens + est_tokens > int(self.config.budget_tokens):
                raise BudgetExceededError("estimated tokens would exceed token budget")

    def _is_retryable(self, status, msg):
        if status in (408, 409, 425, 429, 500, 502, 503, 504):
            return True
        retryable_phrases = (
            "timeout",
            "timed out",
            "connection",
            "temporarily",
            "rate limit",
            "too many requests",
            "service unavailable",
            "internal server error",
        )
        return any(phrase in msg for phrase in retryable_phrases)

    @staticmethod
    def _parse_retry_delay(value) -> Optional[float]:
        """Parse a provider retry delay into seconds."""
        return parse_retry_delay(value)

    def _mock_response(self, *, prompt, model, base_url, max_output_tokens, reasoning_effort=None):
        answer = self.mock_answer(prompt, model)
        pt = estimate_tokens(prompt)
        ct = estimate_tokens(answer)
        return {
            "provider": self.provider,
            "protocol": self.protocol,
            "model_id": model,
            "answer": answer,
            "latency_ms": 50,
            "token_usage": {"prompt": pt, "completion": ct, "total": pt + ct},
            "status": "success",
            "error": None,
            "attempt": 1,
            "http_status": None,
            "base_url": base_url,
            "request_id": None,
            "raw": None,
            "finish_reason": "stop",
            "reasoning_effort": reasoning_effort if reasoning_effort is not None else self.config.reasoning_effort,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "mock": True,
        }

    def _error_response(self, *, provider, model, base_url, error, attempt, http_status, protocol=None,
                       returned_model_id=None, inference_provider=None, reported_cost_usd=None):
        return {
            "provider": provider,
            "protocol": protocol if protocol is not None else self.protocol,
            "model_id": model,
            "answer": None,
            "latency_ms": None,
            "token_usage": {"prompt": None, "completion": None, "total": None},
            "status": "error",
            "error": error,
            "attempt": attempt,
            "http_status": http_status,
            "base_url": base_url,
            "request_id": None,
            "raw": None,
            "finish_reason": None,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "returned_model_id": returned_model_id,
            "inference_provider": inference_provider,
            "reported_cost_usd": reported_cost_usd,
            "requested_upstream_provider": self.requested_upstream_provider,
            "actual_upstream_provider": inference_provider,
        }

    def _do_request(self, *, prompt, model, base_url, api_key, max_output_tokens, temperature, timeout_seconds, include_raw, reasoning_effort=None, thinking_level=None):
        if self.provider == "groq":
            if Groq is None:
                raise RuntimeError("groq SDK is not installed; run: python -m pip install groq")
            return self._groq_sdk_request(
                prompt=prompt,
                model=model,
                base_url=base_url,
                api_key=api_key,
                max_output_tokens=max_output_tokens,
                temperature=temperature,
                timeout_seconds=timeout_seconds,
                include_raw=include_raw,
                reasoning_effort=reasoning_effort,
            )
        if self.protocol == PROTOCOL_GEMINI_REST:
            return self._gemini_request(
                prompt=prompt,
                model=model,
                base_url=base_url,
                api_key=api_key,
                max_output_tokens=max_output_tokens,
                temperature=temperature,
                timeout_seconds=timeout_seconds,
                include_raw=include_raw,
                thinking_level=thinking_level,
            )
        return self._openai_compatible_request(
            prompt=prompt,
            model=model,
            base_url=base_url,
            api_key=api_key,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            timeout_seconds=timeout_seconds,
            include_raw=include_raw,
            reasoning_effort=reasoning_effort,
            thinking_level=thinking_level,
        )

    def _gemini_request(self, *, prompt, model, base_url, api_key, max_output_tokens, temperature, timeout_seconds, include_raw, thinking_level=None):
        encoded_model = urllib.parse.quote(str(model), safe="")
        query = urllib.parse.urlencode({"key": api_key})
        url = base_url + "/models/" + encoded_model + ":generateContent?" + query
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_output_tokens,
            },
        }
        if thinking_level is not None:
            normalized = str(thinking_level).strip().lower()
            if normalized in ("minimal", "low", "medium", "high"):
                body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": normalized.upper()}
        body.update(self.config.extra or {})

        status, payload, request_id = self._http_post(
            url=url,
            body=body,
            headers={"Content-Type": "application/json"},
            timeout_seconds=timeout_seconds,
        )

        text = None
        finish_reason = None
        candidates = payload.get("candidates") or []
        if candidates:
            content = candidates[0].get("content") or {}
            parts = content.get("parts") or []
            final_parts = [str(part.get("text", "")) for part in parts if isinstance(part, Mapping) and not part.get("thought") and part.get("text") is not None]
            text = "".join(final_parts)
            finish_reason = candidates[0].get("finishReason")

        usage_meta = payload.get("usageMetadata") or {}
        usage = {
            "prompt": usage_meta.get("promptTokenCount"),
            "completion": usage_meta.get("candidatesTokenCount"),
            "total": usage_meta.get("totalTokenCount"),
        }
        thoughts = usage_meta.get("thoughtsTokenCount")
        if thoughts is not None:
            try:
                thoughts = int(thoughts)
            except (TypeError, ValueError):
                pass
            usage["reasoning"] = thoughts
            usage["reasoning_tokens"] = thoughts
        raw_payload = payload if include_raw else None
        return text, usage, status, request_id, raw_payload, finish_reason, None, None, None

    def _openai_compatible_request(self, *, prompt, model, base_url, api_key, max_output_tokens, temperature, timeout_seconds, include_raw, reasoning_effort=None, thinking_level=None):
        url = base_url + "/chat/completions"
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "max_tokens": max_output_tokens,
        }
        if self.provider == "openrouter":
            if self.config.zero_budget:
                body.setdefault("provider", {"allow_fallbacks": True,
                    "max_price": {"prompt": 0, "completion": 0}})
            else:
                body.setdefault("provider", {"allow_fallbacks": False})
            if reasoning_effort is not None:
                # Correct OpenRouter mapping: reasoning.effort (low by default for
                # the new Nemotron pilot).  Do not fall back to reasoning text.
                body["reasoning"] = {"effort": reasoning_effort}
                body["reasoning_effort"] = reasoning_effort
        if self.provider in ("nvidia", "vercel", "ollama") and reasoning_effort is not None:
            # Forward explicitly requested reasoning effort to NVIDIA NIM / Vercel Gateway / Ollama payloads.
            # Preserve the provider default when the parameter is unspecified.
            body["reasoning_effort"] = reasoning_effort
        if self.provider == "cloudflare" and reasoning_effort == "none":
            # Cloudflare GLM 4.7 Flash has no reasoning effort levels; disable the
            # thinking template via chat_template_kwargs.
            ctk = dict(body.get("chat_template_kwargs") or {})
            ctk["enable_thinking"] = False
            body["chat_template_kwargs"] = ctk
        body.update(self.config.extra or {})

        status, payload, request_id = self._http_post(
            url=url,
            body=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + api_key,
            },
            timeout_seconds=timeout_seconds,
        )

        text = None
        finish_reason = None
        choices = payload.get("choices") or []
        if choices:
            message = choices[0].get("message") or {}
            content = message.get("content")
            if content is None:
                content = message.get("text")
            if isinstance(content, list):
                parts = []
                for part in content:
                    if isinstance(part, Mapping):
                        part_type = str(part.get("type") or "").lower()
                        if part_type in ("reasoning", "reasoning_details", "reasoning_content",
                                         "thinking", "encrypted"):
                            continue
                        if "text" in part and part.get("text") is not None:
                            parts.append(str(part.get("text")))
                        elif "content" in part and part.get("content") is not None:
                            parts.append(str(part.get("content")))
                    else:
                        parts.append(str(part))
                text = "".join(parts)
            elif isinstance(content, dict):
                text = content.get("text")
                if text is None:
                    text = content.get("content")
            else:
                text = content
            # Never fall back to encrypted reasoning_details or reasoning text.
            if text is None and isinstance(message.get("reasoning_details"), (list, tuple, dict)):
                text = None
            finish_reason = choices[0].get("finish_reason")

        returned_model_id = payload.get("model")
        inference_provider = payload.get("provider")
        if inference_provider is None and choices:
            inference_provider = choices[0].get("provider")
        if returned_model_id is None and choices:
            returned_model_id = choices[0].get("model")

        usage_raw = payload.get("usage") or {}
        usage = {
            "prompt": usage_raw.get("prompt_tokens", usage_raw.get("input_tokens")),
            "completion": usage_raw.get("completion_tokens", usage_raw.get("output_tokens")),
            "total": usage_raw.get("total_tokens"),
        }
        # OpenRouter (and OpenAI-compatible) reasoning token counts.
        completion_details = usage_raw.get("completion_tokens_details")
        reasoning_tokens = None
        if isinstance(completion_details, Mapping):
            reasoning_tokens = completion_details.get("reasoning_tokens")
        if reasoning_tokens is None:
            reasoning_tokens = usage_raw.get("reasoning_tokens")
        if reasoning_tokens is not None:
            try:
                reasoning_tokens = int(reasoning_tokens)
            except (TypeError, ValueError):
                pass
            usage["reasoning"] = reasoning_tokens
            usage["reasoning_tokens"] = reasoning_tokens
        reported_cost_usd = None
        for key in ("cost", "total_cost", "cost_usd"):
            value = usage_raw.get(key)
            if value is None and key == "cost":
                value = payload.get("cost")
            if value is not None:
                try:
                    reported_cost_usd = float(value)
                    break
                except (TypeError, ValueError):
                    reported_cost_usd = None
        raw_payload = payload if include_raw else None
        return text, usage, status, request_id, raw_payload, finish_reason, returned_model_id, inference_provider, reported_cost_usd

    def _create_groq_client(self, api_key, base_url, timeout_seconds):
        groq_cls = Groq
        if groq_cls is None:
            raise RuntimeError("groq SDK is not installed")
        kwargs = {
            "api_key": api_key,
            "timeout": timeout_seconds,
            "max_retries": 0,
        }
        if base_url:
            sdk_base_url = base_url.rstrip("/")
            # The Groq SDK appends /openai/v1 to its base URL, so strip that
            # segment when callers pass the conventional OpenAI-compatible URL.
            if sdk_base_url.endswith("/openai/v1"):
                sdk_base_url = sdk_base_url[: -len("/openai/v1")]
            kwargs["base_url"] = sdk_base_url
        return groq_cls(**kwargs)

    @staticmethod
    def _sdk_get(obj, key, default=None):
        if isinstance(obj, Mapping):
            return obj.get(key, default)
        if obj is None:
            return default
        return getattr(obj, key, default)

    def _groq_sdk_request(self, *, prompt, model, base_url, api_key, max_output_tokens, temperature, timeout_seconds, include_raw, reasoning_effort=None, thinking_level=None):
        client = self._create_groq_client(api_key, base_url, timeout_seconds)
        request_body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "max_tokens": max_output_tokens,
        }
        request_body.update(self.config.extra or {})
        if reasoning_effort is not None:
            request_body["reasoning_effort"] = reasoning_effort

        try:
            completion = client.chat.completions.create(**request_body)
        except Exception as exc:
            status = (
                getattr(exc, "status_code", None)
                or getattr(exc, "status", None)
                or getattr(exc, "code", None)
            )
            if status is None:
                response = getattr(exc, "response", None)
                status = getattr(response, "status_code", None) or getattr(response, "status", None)
            message = str(exc)
            redacted = self._redact(message, api_key)
            lowered = redacted.lower()
            # Normalize status code before any message-based classification so
            # a 429 rate-limit response can never be misclassified as 403.
            if status is not None:
                try:
                    status = int(status)
                except (TypeError, ValueError):
                    status = None

            if status is not None:
                # Classify exclusively by the actual HTTP status code.
                if status == 401:
                    raise AuthenticationError(redacted) from exc
                if status == 403:
                    raise PermissionDeniedError(redacted) from exc
                if status == 429 or "rate limit" in lowered or "too many requests" in lowered:
                    pass
                else:
                    if status >= 500:
                        err = RuntimeError("HTTP " + str(status) + ": " + redacted)
                        setattr(err, "status", status)
                        setattr(err, "code", status)
                        retry_after = getattr(exc, "retry_after", None)
                        if retry_after is None:
                            resp = getattr(exc, "response", None)
                            headers = getattr(exc, "headers", None)
                            if headers is None and resp is not None:
                                headers = getattr(resp, "headers", None)
                            if headers is not None and hasattr(headers, "get"):
                                retry_after = headers.get("Retry-After") or headers.get("retry-after")
                        if retry_after is None:
                            retry_after = self._parse_retry_delay(redacted)
                        setattr(err, "retry_after", retry_after)
                        raise err from exc
                    # Fall through to generic handling below.
            else:
                # No valid HTTP status: classify by message, but never by
                # arbitrary numeric HTTP status substrings.
                if "unauthorized" in lowered or "invalid api key" in lowered or "api key" in lowered:
                    raise AuthenticationError(redacted) from exc
                if "forbidden" in lowered or "access denied" in lowered or "permission denied" in lowered or "1010" in lowered:
                    raise PermissionDeniedError(redacted) from exc

            if status == 429 or "rate limit" in lowered or "too many requests" in lowered:
                err = RuntimeError("HTTP 429: " + redacted)
                setattr(err, "status", 429)
                setattr(err, "code", 429)
                # Preserve provider retry delay from headers or message.
                retry_after = getattr(exc, "retry_after", None)
                if retry_after is None:
                    resp = getattr(exc, "response", None)
                    headers = getattr(exc, "headers", None)
                    if headers is None and resp is not None:
                        headers = getattr(resp, "headers", None)
                    if headers is not None and hasattr(headers, "get"):
                        retry_after = headers.get("Retry-After") or headers.get("retry-after")
                if retry_after is None:
                    retry_after = self._parse_retry_delay(redacted)
                setattr(err, "retry_after", retry_after)
                raise err from exc
            if status is not None and status >= 500:
                err = RuntimeError("HTTP " + str(status) + ": " + redacted)
                setattr(err, "status", status)
                setattr(err, "code", status)
                retry_after = getattr(exc, "retry_after", None)
                if retry_after is None:
                    resp = getattr(exc, "response", None)
                    headers = getattr(exc, "headers", None)
                    if headers is None and resp is not None:
                        headers = getattr(resp, "headers", None)
                    if headers is not None and hasattr(headers, "get"):
                        retry_after = headers.get("Retry-After") or headers.get("retry-after")
                if retry_after is None:
                    retry_after = self._parse_retry_delay(redacted)
                setattr(err, "retry_after", retry_after)
                raise err from exc
            err = RuntimeError(("HTTP " + str(status) + ": " if status is not None else "") + redacted)
            if status is not None:
                setattr(err, "status", status)
                setattr(err, "code", status)
            raise err from exc

        choices = self._sdk_get(completion, "choices", []) or []
        choice = choices[0] if choices else {}
        message_obj = self._sdk_get(choice, "message", {}) or {}
        content = self._sdk_get(message_obj, "content")
        if isinstance(content, list):
            text = "".join(
                str(self._sdk_get(part, "text", part) if isinstance(part, (Mapping, object)) else part)
                for part in content
            )
        else:
            text = content

        finish_reason = self._sdk_get(choice, "finish_reason")
        usage_raw = self._sdk_get(completion, "usage", {}) or {}
        usage = {
            "prompt": self._sdk_get(usage_raw, "prompt_tokens", self._sdk_get(usage_raw, "input_tokens")),
            "completion": self._sdk_get(usage_raw, "completion_tokens", self._sdk_get(usage_raw, "output_tokens")),
            "total": self._sdk_get(usage_raw, "total_tokens"),
        }
        total = usage.get("total")
        if total is None and (usage.get("prompt") is not None or usage.get("completion") is not None):
            usage["total"] = (usage.get("prompt") or 0) + (usage.get("completion") or 0)

        request_id = self._sdk_get(completion, "id", self._sdk_get(completion, "request_id"))
        raw_payload = None
        if include_raw:
            for method_name in ("model_dump", "to_dict", "dict"):
                method = getattr(completion, method_name, None)
                if callable(method):
                    try:
                        raw_payload = method()
                        break
                    except Exception:
                        raw_payload = None
            if raw_payload is None:
                try:
                    raw_payload = dict(completion)
                except Exception:
                    raw_payload = {"response": str(completion)}
        if not isinstance(raw_payload, Mapping) and raw_payload is not None:
            raw_payload = {"response": str(raw_payload)}

        returned_model_id = self._sdk_get(completion, "model", model)
        return text, usage, 200, (str(request_id) if request_id is not None else None), raw_payload, finish_reason, returned_model_id, None, None

    def _http_post(self, *, url, body, headers, timeout_seconds):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url, data=data, headers=dict(headers), method="POST")
        transport = self.config.transport or (_nvidia_open if self.provider == "nvidia" else _urlopen)

        try:
            response = transport(request, timeout=timeout_seconds)
        except (TimeoutError, socket.timeout) as exc:
            network_error = RuntimeError("request timed out: " + str(exc))
            setattr(network_error, "status", 408)
            setattr(network_error, "code", 408)
            setattr(network_error, "headers", None)
            setattr(network_error, "retry_after", None)
            raise network_error from exc
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                raw_body = exc.read()
            except Exception:
                raw_body = b""
            headers = getattr(exc, "headers", None)
            message = self._decode_error(raw_body, status, headers)
            http_error = RuntimeError("HTTP " + str(status) + ": " + message)
            setattr(http_error, "status", status)
            setattr(http_error, "code", status)
            setattr(http_error, "headers", headers)
            retry_after = None
            try:
                if headers is not None:
                    retry_after = headers.get("Retry-After") if hasattr(headers, "get") else None
            except Exception:
                retry_after = None
            if retry_after is not None:
                try:
                    import provider_adapter as _pa
                    parsed = _pa.parse_retry_delay(retry_after)
                    retry_after = parsed if parsed is not None else None
                except Exception:
                    retry_after = None
            setattr(http_error, "retry_after", retry_after)
            raise http_error from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if self.provider == "nvidia" and isinstance(reason, (socket.gaierror, ConnectionRefusedError)):
                raise PreSendFailure("initial connection failed before dispatch") from exc
            message = str(reason)
            if isinstance(reason, (TimeoutError, socket.timeout)) or "timeout" in message.lower() or "timed out" in message.lower():
                message = "request timed out: " + message
            network_error = RuntimeError("network error: " + message)
            setattr(network_error, "status", 408 if "timed out" in message.lower() or "timeout" in message.lower() else None)
            raise network_error from exc
        except Exception as exc:
            request_error = RuntimeError("request failed: " + str(exc))
            setattr(request_error, "status", None)
            raise request_error from exc

        try:
            status = getattr(response, "status", None)
            if status is None:
                status = getattr(response, "code", None)
            if status is None:
                getcode = getattr(response, "getcode", None)
                status = getcode() if callable(getcode) else 200
            raw_body = response.read()
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except json.JSONDecodeError as exc:
            raise RuntimeError("invalid JSON response: " + str(exc)) from exc

        if not isinstance(payload, Mapping):
            raise RuntimeError("provider response was not a JSON object")
        request_id = None
        if isinstance(payload, Mapping):
            request_id = payload.get("id") or payload.get("request_id")
        return int(status or 200), dict(payload), (str(request_id) if request_id is not None else None)

    @staticmethod
    def _decode_error(raw_body, status, headers=None):
        text = ""
        try:
            text = raw_body.decode("utf-8", errors="replace")
        except Exception:
            text = repr(raw_body)
        parts = []
        payload = None
        try:
            payload = json.loads(text)
        except Exception:
            payload = None
        if isinstance(payload, Mapping):
            err = payload.get("error")
            if isinstance(err, Mapping):
                msg = err.get("message") or err.get("status") or err.get("code")
                if msg is not None:
                    parts.append(str(msg))
                # Preserve all nested error metadata.
                for key, value in err.items():
                    if key == "message":
                        continue
                    try:
                        parts.append(str(key) + "=" + json.dumps(value, ensure_ascii=False, default=str))
                    except Exception:
                        parts.append(str(key) + "=" + str(value))
            elif err is not None:
                parts.append(str(err))
            # Cloudflare API v4 envelope.
            errors = payload.get("errors") if isinstance(payload, Mapping) else None
            if isinstance(errors, list) and errors:
                first = errors[0]
                if isinstance(first, Mapping):
                    message = first.get("message") or first.get("error")
                    code = first.get("code")
                    if message:
                        parts.append(str(message) + (" (code " + str(code) + ")" if code is not None else ""))
                    elif code is not None:
                        parts.append("error code " + str(code))
                elif first is not None:
                    parts.append(str(first))
            if not parts:
                top_message = payload.get("message") if isinstance(payload, Mapping) else None
                if top_message is not None:
                    parts.append(str(top_message))
            # Preserve the full payload as nested metadata when present.
            if isinstance(payload, Mapping):
                try:
                    parts.append("payload=" + json.dumps(payload, ensure_ascii=False, default=str))
                except Exception:
                    parts.append("payload=" + str(payload))
        if not parts:
            parts.append(text or ("HTTP " + str(status)))
        # Preserve retry headers.
        if headers is not None:
            try:
                header_map = dict(headers) if hasattr(headers, "items") else {"headers": str(headers)}
            except Exception:
                header_map = {"headers": str(headers)}
            # Redact sensitive headers while preserving useful provider metadata.
            sensitive_headers = {"set-cookie", "authorization", "cookie", "x-api-key"}
            redacted_headers = {}
            for key, value in (header_map.items() if isinstance(header_map, Mapping) else {}.items()):
                if str(key).lower() in sensitive_headers:
                    redacted_headers[key] = "[REDACTED]"
                else:
                    redacted_headers[key] = value
            if not isinstance(header_map, Mapping):
                redacted_headers = header_map
            try:
                parts.append("headers=" + json.dumps(redacted_headers, ensure_ascii=False, default=str))
            except Exception:
                parts.append("headers=" + str(header_map))
        return " | ".join(parts)


class GeminiAdapter(ProviderAdapter):
    def __init__(self, config=None, **kwargs):
        if config is None:
            kwargs.setdefault("provider", "gemini")
            config = ProviderConfig(**kwargs)
        elif isinstance(config, Mapping):
            config = ProviderConfig(**{**dict(config), "provider": dict(config).get("provider", "gemini")}, **kwargs)
        super().__init__(config, **kwargs)


class OpenAICompatibleAdapter(ProviderAdapter):
    def __init__(self, config=None, **kwargs):
        if config is None:
            kwargs.setdefault("provider", kwargs.get("provider", "openai"))
            config = ProviderConfig(**kwargs)
        elif isinstance(config, Mapping):
            config = ProviderConfig(**dict(config), **kwargs)
        super().__init__(config, **kwargs)


OpenAIAdapter = OpenAICompatibleAdapter
OpenAICompatibleProvider = OpenAICompatibleAdapter


class MockProviderAdapter(ProviderAdapter):
    def __init__(self, config=None, **kwargs):
        if config is None:
            config = ProviderConfig(mock=True, **kwargs)
        elif isinstance(config, Mapping):
            config = ProviderConfig(**{**dict(config), "mock": True}, **kwargs)
        else:
            config.mock = True
        super().__init__(config, **kwargs)

    def generate(self, prompt, **kwargs):
        kwargs.setdefault("mock", True)
        return super().generate(prompt, **kwargs)


MockAdapter = MockProviderAdapter
MockProvider = MockProviderAdapter


def create_adapter(provider, **kwargs):
    if isinstance(provider, ProviderConfig):
        config = provider
        if kwargs:
            merged = config.to_dict()
            merged.update(kwargs)
            config = ProviderConfig(**merged)
    elif isinstance(provider, Mapping):
        config = ProviderConfig(**{**dict(provider), **kwargs})
    else:
        name = str(provider).strip().lower()
        kwargs.setdefault("provider", name)
        if "model" not in kwargs and "model_id" in kwargs:
            kwargs["model"] = kwargs.pop("model_id")
        config = ProviderConfig(**kwargs)

    if config.resolved_protocol() == PROTOCOL_GEMINI_REST:
        return GeminiAdapter(config)
    return OpenAICompatibleAdapter(config)


def generate(prompt, *, provider="openai", **kwargs):
    adapter = create_adapter(provider, **kwargs)
    return adapter.generate(prompt)


def mock_generate(prompt, *, provider="openai", **kwargs):
    kwargs["mock"] = True
    return generate(prompt, provider=provider, **kwargs)


__all__ = [
    "PROVIDER_GEMINI",
    "PROVIDER_OPENAI",
    "PROVIDER_OPENAI_COMPATIBLE",
    "PROTOCOL_GEMINI_REST",
    "PROTOCOL_OPENAI_COMPATIBLE",
    "VERIFIED_PROVIDER_BASE_URLS",
    "DEFAULT_BASE_URLS",
    "DEFAULT_API_KEY_ENVS",
    "ProviderConfig",
    "AdapterConfig",
    "TokenUsage",
    "ModelResponse",
    "ProviderResponse",
    "NormalizedResponse",
    "ProviderAdapter",
    "GeminiAdapter",
    "OpenAICompatibleAdapter",
    "OpenAIAdapter",
    "MockProviderAdapter",
    "MockAdapter",
    "MockProvider",
    "create_adapter",
    "generate",
    "mock_generate",
    "estimate_tokens",
    "is_daily_quota_error",
    "is_upstream_shared_pool_error",
    "is_account_daily_quota_error",
    "is_local_quota_error",
    "is_temporary_rate_limit",
    "classify_openrouter_error",
    "is_upstream_rate_limited",
    "UpstreamRateLimited",
    "ProviderError",
    "AuthenticationError",
    "PermissionDeniedError",
    "AccessDeniedError",
    "RateLimitError",
    "ServerError",
    "ProviderServerError",
    "BudgetExceededError",
    "DailyQuotaExhausted",
]
