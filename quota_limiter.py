"""Simplified session-aware quota tracking.

Persistent state keeps one canonical daily record per provider/project/model
scope.  Session usage statistics are tracked separately for reporting and
auditing.  API keys are never stored.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore


PACIFIC = "America/Los_Angeles"
UTC = "UTC"


# Local ceilings for NVIDIA NIM free tier.  NVIDIA publishes up to 40 RPM for
# most models and no daily/token cap; 1000 RPD and 6,000,000 TPD are local
# safeguards sized for 1000 requests at up to 6000 tokens each, not verified
# account entitlements.
NVIDIA_LIMITS = {"rpm": 40, "tpm": 6000, "rpd": 1000, "tpd": 6000000}


def nvidia_limits(requested):
    # TPM is not a verified NVIDIA ceiling; allow a run to request a larger
    # local TPM safeguard when its output budget requires it.  Other limits
    # remain clamped to the verified/local NVIDIA ceilings.
    result = dict(requested or {})
    for key, value in NVIDIA_LIMITS.items():
        if key == "tpm":
            if result.get("tpm") is None:
                result["tpm"] = value
            continue
        if result.get(key) is not None:
            result[key] = min(value, result[key])
        else:
            result[key] = value
    if result.get("tpm") is None:
        result["tpm"] = NVIDIA_LIMITS.get("tpm")
    return result


def _today_for_provider(provider: Any = None) -> str:
    """Return the current date string for a provider's daily quota window.

    Cloudflare Workers AI resets at midnight UTC (05:30 IST).  Google/Gemini
    retains the Pacific-time window, including daylight-saving handling.
    """
    normalized = _normalize_provider(provider, "gemini")
    if normalized in ("cloudflare", "workers-ai", "workers_ai"):
        return datetime.now(timezone.utc).date().isoformat()
    if normalized in ("gemini", "google", "google-gemini"):
        tz = ZoneInfo(PACIFIC) if ZoneInfo else timezone.utc
        return datetime.now(tz).date().isoformat()
    return datetime.now(timezone.utc).date().isoformat()

COUNTER_KEYS = (
    "requests_today",
    "tokens_today",
    "minute_start",
    "requests_this_minute",
    "tokens_this_minute",
    "daily_exhausted",
    "provider_daily_exhausted",
)


class DailyQuotaExhausted(Exception):
    """Raised when a model's local daily quota is exhausted."""


class ProviderQuotaExhausted(Exception):
    """Raised when a provider reports daily quota exhaustion."""


class CachedProviderQuotaExhausted(ProviderQuotaExhausted):
    """Raised when local state says the provider quota was already exhausted.

    This is a local/cached preflight block, not proof of a fresh provider HTTP
    rejection. No HTTP request was attempted.
    """


class LocalQuotaExhausted(DailyQuotaExhausted):
    """Alias for local daily quota exhaustion."""


class RateLimitExceeded(Exception):
    """Raised for non-daily rate-limit conditions."""


def _today_for_provider(provider: Any = None) -> str:
    normalized = _normalize_provider(provider, "gemini")
    if normalized in ("cloudflare", "workers-ai", "workers_ai"):
        return datetime.now(timezone.utc).date().isoformat()
    if normalized in ("gemini", "google", "google-gemini"):
        tz = ZoneInfo(PACIFIC) if ZoneInfo else timezone.utc
        return datetime.now(tz).date().isoformat()
    return datetime.now(timezone.utc).date().isoformat()


def _today_pacific() -> str:
    tz = ZoneInfo(PACIFIC) if ZoneInfo else timezone.utc
    return datetime.now(tz).date().isoformat()


def _atomic_write(path: Path, data: Dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Unique temporary filename avoids collisions between concurrent processes.
    tmp = path.with_name(
        path.name + "." + str(os.getpid()) + "." + uuid.uuid4().hex + ".tmp"
    )
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False))
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        # Handle transient Windows file-locking / permission errors.
        last_exc: Optional[BaseException] = None
        for _ in range(20):
            try:
                os.replace(tmp, path)
                last_exc = None
                break
            except (PermissionError, OSError) as exc:
                last_exc = exc
                time.sleep(0.05)
        if last_exc is not None:
            raise last_exc
        # Best-effort directory fsync for durability.
        try:
            dirfd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dirfd)
            finally:
                os.close(dirfd)
        except (OSError, AttributeError, ValueError):
            pass
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


class _FileLock:
    """Cross-process file lock compatible with Windows and POSIX."""

    def __init__(self, path: Path, timeout: float = 30.0) -> None:
        self.path = Path(path)
        self.timeout = float(timeout)
        self._fd: Optional[int] = None

    def __enter__(self) -> "_FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT, 0o644)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (OSError, IOError):
                if time.monotonic() >= deadline:
                    try:
                        os.close(self._fd)
                    except OSError:
                        pass
                    self._fd = None
                    raise TimeoutError("could not acquire file lock: %s" % self.path)
                time.sleep(0.05)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self._fd is not None:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    try:
                        msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                else:
                    import fcntl

                    try:
                        fcntl.flock(self._fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
            except Exception:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        return False


def api_key_fingerprint(api_key: Any) -> Optional[str]:
    """Return a non-reversible SHA-256 fingerprint for an API key."""
    if api_key is None:
        return None
    text = str(api_key)
    if text == "":
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


fingerprint_api_key = api_key_fingerprint


def _normalize_provider(value: Any, default: str = "gemini") -> str:
    if value is None:
        return default
    text = str(value).strip().lower()
    if text == "":
        return default
    aliases = {
        "google": "gemini",
        "google-gemini": "gemini",
        "openai_compatible": "openai-compatible",
        "compatible": "openai-compatible",
    }
    return aliases.get(text, text)


def _normalize_project(value: Any, default: str = "default") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _scope_key(provider: str, project: str, model: str, fingerprint: Any = None,
               account: Any = None, *, env_fallback: bool = True) -> str:
    normalized = str(provider).strip().lower()
    # Cloudflare Workers AI Neurons are an account-level (shared) allocation.
    if normalized == "cloudflare":
        identity = account
        if identity is None and env_fallback:
            identity = os.getenv("CLOUDFLARE_ACCOUNT_ID")
        if identity:
            return f"{provider}::{project}::cloudflare::{identity}"
    # Groq quotas are organization-level.
    if normalized == "groq":
        identity = account
        if identity is None and env_fallback:
            identity = os.getenv("GROQ_ORG") or os.getenv("GROQ_ACCOUNT_ID") or os.getenv("GROQ_ACCOUNT")
        if identity:
            return f"{provider}::{project}::groq::{identity}"
    # NVIDIA NIM quotas are account-level.
    if normalized == "nvidia":
        identity = account
        if identity is None and env_fallback:
            identity = (os.getenv("NVIDIA_ACCOUNT_ID") or os.getenv("NVIDIA_ACCOUNT")
                        or os.getenv("NVIDIA_ORG"))
        if identity:
            return f"{provider}::{project}::nvidia::{identity}"
    # OpenRouter quotas are account-level; upstream shared-pool errors stay separate.
    if normalized == "openrouter":
        identity = account
        if identity is None and env_fallback:
            identity = (os.getenv("OPENROUTER_ACCOUNT_ID") or os.getenv("OPENROUTER_ACCOUNT")
                        or os.getenv("OPENROUTER_ORG"))
        if identity:
            return f"{provider}::{project}::openrouter::{identity}"
    # BeatAPI quotas are account-level.
    if normalized == "beatapi":
        identity = account
        if identity is None and env_fallback:
            identity = (os.getenv("BEATAPI_ACCOUNT_ID") or os.getenv("BEATAPI_ACCOUNT")
                        or os.getenv("BEATAPI_ORG"))
        if identity:
            return f"{provider}::{project}::{model}::account::{identity}"
    return f"{provider}::{project}::{model}"


def mask_scope(scope: Any) -> Optional[str]:
    """Return a masked, non-sensitive representation of a quota scope key."""
    if scope is None:
        return None
    text = str(scope)
    parts = text.split("::")
    if len(parts) >= 2:
        tail = parts[-1]
        if len(tail) > 8:
            parts[-1] = tail[:4] + "..." + tail[-4:]
        else:
            parts[-1] = "***"
    return "::".join(parts)


def _counter_defaults() -> Dict[str, Any]:
    return {
        "requests_today": 0,
        "tokens_today": 0,
        "minute_start": 0.0,
        "requests_this_minute": 0,
        "tokens_this_minute": 0,
        "daily_exhausted": False,
        "provider_daily_exhausted": False,
        "date": None,
    }


def _normalize_record(record: Any, provider: str, project: str, model: str) -> Dict[str, Any]:
    if not isinstance(record, dict):
        record = {}
    state = {k: record.get(k, default) for k, default in _counter_defaults().items()}
    state["provider"] = provider
    state["project"] = project
    state["model"] = model
    if not isinstance(state.get("date"), str):
        state["date"] = None
    # Coerce types.
    for key in ("requests_today", "tokens_today", "requests_this_minute", "tokens_this_minute"):
        try:
            state[key] = int(state[key] or 0)
        except (TypeError, ValueError):
            state[key] = 0
    try:
        state["minute_start"] = float(state["minute_start"] or 0.0)
    except (TypeError, ValueError):
        state["minute_start"] = 0.0
    state["daily_exhausted"] = bool(state.get("daily_exhausted", False))
    state["provider_daily_exhausted"] = bool(state.get("provider_daily_exhausted", False))
    return state


class QuotaLimiter:
    def __init__(self, *args: Any, **kwargs: Any):
        state_path = args[0] if args else kwargs.pop("state_path", None)
        if state_path is None:
            raise TypeError("state_path is required")
        self.state_path = Path(state_path)

        provider = kwargs.pop("provider", None)
        project = kwargs.pop("project", None)
        api_key = kwargs.pop("api_key", None)

        if len(args) >= 2 and provider is None:
            provider = args[1]
        if len(args) >= 3 and project is None:
            project = args[2]
        if len(args) >= 4 and api_key is None:
            api_key = args[3]

        for alias in ("provider_name", "provider_id"):
            if alias in kwargs and provider is None:
                provider = kwargs.pop(alias)
        for alias in ("project_id", "project_name", "tenant", "tenant_id", "project_key"):
            if alias in kwargs and project is None:
                project = kwargs.pop(alias)
        for alias in ("credential", "credentials", "key", "api_token", "token", "secret"):
            if alias in kwargs and api_key is None:
                api_key = kwargs.pop(alias)

        self.default_provider = _normalize_provider(provider, "gemini")
        self.default_project = _normalize_project(project, "default")
        account = kwargs.pop("account", kwargs.pop("account_id", kwargs.pop("accountid", None)))
        self.default_api_key = api_key
        self.default_fingerprint = api_key_fingerprint(api_key)
        self.default_account = account
        self.default_model = kwargs.pop("model", kwargs.pop("model_id", None))

        # Session tracking.
        session_path = kwargs.pop("session_stats_path", kwargs.pop("session_path", None))
        if session_path is None:
            session_path = self.state_path.with_name("session_usage.json")
        self.session_path = Path(session_path)
        self.session_id = uuid.uuid4().hex
        self.session_started_at = datetime.now(timezone.utc).isoformat()
        self.session_usage = {
            "session_id": self.session_id,
            "started_at": self.session_started_at,
            "pid": os.getpid(),
            "requests": 0,
            "tokens": 0,
            "by_scope": {},
        }
        self._session_flushed = {str(self.session_path.resolve()): {"requests": 0, "tokens": 0, "by_scope": {}}}
        self.session_stats = self.session_usage
        self.session = self.session_usage
        self._flush_session()

        # In-memory cache.
        self._cache: Optional[Dict[str, Any]] = None
        self._cache_mtime: Optional[float] = None

    # ------------------------------------------------------------------ #
    # Credential helpers (kept for compatibility)
    # ------------------------------------------------------------------ #
    @staticmethod
    def fingerprint_api_key(api_key: Any) -> Optional[str]:
        return api_key_fingerprint(api_key)

    api_key_fingerprint = staticmethod(api_key_fingerprint)

    # ------------------------------------------------------------------ #
    # State IO
    # ------------------------------------------------------------------ #
    def _load(self) -> Dict[str, Any]:
        if not self.state_path.exists():
            data = {"date": _today_for_provider(self.default_provider), "scopes": {}}
            self._cache = data
            self._cache_mtime = None
            return json.loads(json.dumps(data))

        try:
            mtime = self.state_path.stat().st_mtime
        except OSError:
            mtime = None

        if (self._cache is not None and self._cache_mtime == mtime
                and self._cache.get("date") == _today_for_provider(self.default_provider)):
            return json.loads(json.dumps(self._cache))

        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            raw = {"date": _today_for_provider(self.default_provider), "scopes": {}}

        if not isinstance(raw, dict):
            raw = {"date": _today_for_provider(self.default_provider), "scopes": {}}

        data = self._migrate_to_canonical(raw)
        self._cache = data
        try:
            self._cache_mtime = self.state_path.stat().st_mtime
        except OSError:
            self._cache_mtime = mtime
        return json.loads(json.dumps(data))

    def _migrate_to_canonical(self, data: Dict[str, Any]) -> Dict[str, Any]:
        scopes: Dict[str, Dict[str, Any]] = {}

        def add(provider: str, project: str, model: str, record: Any, original_key: Any = None) -> None:
            provider = _normalize_provider(provider, self.default_provider)
            project = _normalize_project(project, self.default_project)
            model = str(model)
            # Preserve account/org-scoped keys from the stored state so that
            # historical usage/exhaustion is not silently remapped to the currently
            # configured account.  Legacy records without an explicit identity keep
            # an account-neutral scope.
            neutral_key = _scope_key(provider, project, model, env_fallback=False)
            if (original_key is not None
                    and str(original_key) != neutral_key):
                key = str(original_key)
            else:
                key = neutral_key
            # Provider-specific daily reset: a stored record only survives when its
            # own date matches that provider's current daily window.
            rec_in = dict(record) if isinstance(record, dict) else {}
            top_date = data.get("date")
            record_date = rec_in.get("date", top_date)
            provider_today = _today_for_provider(provider)
            if record_date != provider_today:
                rec_in = {}
            rec_in["date"] = provider_today
            rec = _normalize_record(rec_in, provider, project, model)
            # Preserve provider-exhausted flag from various old field names.
            if isinstance(record, dict):
                for old in ("provider_daily_exhausted", "provider_exhausted", "provider_quota_exhausted"):
                    if record.get(old):
                        rec["provider_daily_exhausted"] = True
            if key in scopes:
                existing = scopes[key]
                for field in ("requests_today", "tokens_today", "requests_this_minute", "tokens_this_minute"):
                    existing[field] = max(existing.get(field, 0), rec.get(field, 0))
                existing["daily_exhausted"] = bool(existing.get("daily_exhausted")) or bool(rec.get("daily_exhausted"))
                existing["provider_daily_exhausted"] = bool(existing.get("provider_daily_exhausted")) or bool(rec.get("provider_daily_exhausted"))
                existing["minute_start"] = max(float(existing.get("minute_start", 0.0)), float(rec.get("minute_start", 0.0)))
            else:
                scopes[key] = rec

        # New-format scopes.
        for key, rec in (data.get("scopes") or {}).items():
            if not isinstance(rec, dict):
                continue
            provider = rec.get("provider", self.default_provider)
            project = rec.get("project", self.default_project)
            model = rec.get("model")
            if model is None:
                parts = str(key).split("::")
                if len(parts) == 3:
                    provider, project, model = parts
                else:
                    model = key
            add(provider, project, model, rec, original_key=key)

        # Legacy top-level models.
        for model, rec in (data.get("models") or {}).items():
            if isinstance(rec, dict):
                add("gemini", "default", model, rec)

        # projects container.
        for project, prec in (data.get("projects") or {}).items():
            if not isinstance(prec, dict):
                continue
            provider = prec.get("provider", self.default_provider)
            models = prec.get("models", {})
            if isinstance(models, dict):
                for model, rec in models.items():
                    add(provider, project, model, rec)
            if any(k in prec for k in COUNTER_KEYS):
                add(provider, project, str(project), prec)

        # providers container.
        for provider, pprov in (data.get("providers") or {}).items():
            if not isinstance(pprov, dict):
                continue
            projects = pprov.get("projects", pprov)
            if not isinstance(projects, dict):
                continue
            for project, prec in projects.items():
                if not isinstance(prec, dict):
                    continue
                fingerprints = None
                models = prec.get("models", {})
                if isinstance(models, dict):
                    for model, rec in models.items():
                        add(provider, project, model, rec)
                if any(k in prec for k in COUNTER_KEYS):
                    add(provider, project, str(project), prec)

        # quotas container.
        for key, rec in (data.get("quotas") or {}).items():
            if not isinstance(rec, dict):
                continue
            parts = str(key).split("::")
            if len(parts) == 3:
                provider, project, model = parts
            elif len(parts) == 2:
                provider, model = parts
                project = self.default_project
            else:
                provider = rec.get("provider", self.default_provider)
                project = rec.get("project", self.default_project)
                model = rec.get("model", key)
            add(provider, project, model, rec, original_key=key)

        if not scopes and isinstance(data.get("models"), dict):
            for model, rec in data.get("models", {}).items():
                if isinstance(rec, dict):
                    add("gemini", "default", model, rec)

        return {"date": _today_for_provider(self.default_provider), "scopes": scopes}

    def _save(self, data: Dict[str, Any]) -> None:
        # Canonical only: no mirrors, no fingerprints.
        out = {"date": data.get("date", _today_for_provider(self.default_provider)), "scopes": {}}
        for key, rec in (data.get("scopes") or {}).items():
            if not isinstance(rec, dict):
                continue
            provider = rec.get("provider", self.default_provider)
            project = rec.get("project", self.default_project)
            model = rec.get("model", key)
            norm = _normalize_record(rec, provider, project, model)
            out["scopes"][key] = norm
        _atomic_write(self.state_path, out)
        self._cache = out
        try:
            self._cache_mtime = self.state_path.stat().st_mtime
        except OSError:
            self._cache_mtime = None

    def _resolve(self, args, kwargs):
        # (kept compatible signature resolution)
        provider = kwargs.pop("provider", None)
        project = kwargs.pop("project", None)
        model = kwargs.pop("model", None)
        api_key = kwargs.pop("api_key", None)
        estimated_tokens = kwargs.pop("estimated_tokens", None)
        limits = kwargs.pop("limits", None)
        account = kwargs.pop("account", kwargs.pop("account_id", kwargs.pop("accountid", None)))
        fingerprint = kwargs.pop("api_key_fingerprint", None)
        if fingerprint is None:
            fingerprint = kwargs.pop("credential_fingerprint", None)
        if fingerprint is None:
            fingerprint = kwargs.pop("fingerprint", None)

        for alias in ("provider_name", "provider_id"):
            if alias in kwargs and provider is None:
                provider = kwargs.pop(alias)
        for alias in ("project_id", "project_name", "tenant", "tenant_id", "project_key"):
            if alias in kwargs and project is None:
                project = kwargs.pop(alias)
        for alias in ("model_id", "model_name", "model_key"):
            if alias in kwargs and model is None:
                model = kwargs.pop(alias)
        for alias in ("credential", "credentials", "key", "api_token", "token", "secret"):
            if alias in kwargs and api_key is None:
                api_key = kwargs.pop(alias)
        for alias in ("tokens", "token_count", "est_tokens", "estimated", "token_estimate"):
            if alias in kwargs and estimated_tokens is None:
                estimated_tokens = kwargs.pop(alias)
        for alias in ("quota_limits", "limit", "limits_dict"):
            if alias in kwargs and limits is None:
                limits = kwargs.pop(alias)

        args_list = list(args)

        if len(args_list) == 1:
            a0 = args_list[0]
            if isinstance(a0, str) and model is None and estimated_tokens is None and limits is None:
                model = a0
            elif isinstance(a0, int) and estimated_tokens is None:
                estimated_tokens = a0
            elif isinstance(a0, dict) and limits is None:
                limits = a0
            elif provider is None:
                provider = a0
        elif len(args_list) == 2:
            a0, a1 = args_list
            if isinstance(a0, str) and isinstance(a1, int):
                if model is None:
                    model = a0
                if estimated_tokens is None:
                    estimated_tokens = a1
            elif isinstance(a0, str) and isinstance(a1, str):
                if provider is None:
                    provider = a0
                if model is None:
                    model = a1
            elif isinstance(a0, str) and isinstance(a1, dict):
                if model is None:
                    model = a0
                if limits is None:
                    limits = a1
        elif len(args_list) == 3:
            a0, a1, a2 = args_list
            if isinstance(a2, dict):
                if isinstance(a1, int):
                    if model is None:
                        model = a0
                    if estimated_tokens is None:
                        estimated_tokens = a1
                    if limits is None:
                        limits = a2
                elif isinstance(a1, str):
                    if provider is None:
                        provider = a0
                    if model is None:
                        model = a1
                    if limits is None:
                        limits = a2
            elif isinstance(a1, str) and isinstance(a2, str):
                if provider is None:
                    provider = a0
                if project is None:
                    project = a1
                if model is None:
                    model = a2
            elif isinstance(a0, str) and isinstance(a1, int) and isinstance(a2, str):
                if model is None:
                    model = a0
                if estimated_tokens is None:
                    estimated_tokens = a1
                if api_key is None:
                    api_key = a2
        elif len(args_list) == 4:
            a0, a1, a2, a3 = args_list
            if isinstance(a3, dict):
                if isinstance(a1, int):
                    if provider is None:
                        provider = a0
                    if model is None:
                        model = a1
                    if estimated_tokens is None:
                        estimated_tokens = a2
                    if limits is None:
                        limits = a3
                elif isinstance(a1, str) and isinstance(a2, int):
                    if provider is None:
                        provider = a0
                    if project is None:
                        project = a1
                    if model is None:
                        model = a2
                    if estimated_tokens is None:
                        estimated_tokens = a3
                elif isinstance(a0, str) and isinstance(a1, int) and isinstance(a2, dict):
                    if model is None:
                        model = a0
                    if estimated_tokens is None:
                        estimated_tokens = a1
                    if limits is None:
                        limits = a2
                    if api_key is None:
                        api_key = a3
        elif len(args_list) == 5:
            a0, a1, a2, a3, a4 = args_list
            if isinstance(a4, dict):
                if provider is None:
                    provider = a0
                if project is None:
                    project = a1
                if model is None:
                    model = a2
                if estimated_tokens is None:
                    estimated_tokens = a3
                if limits is None:
                    limits = a4

        if fingerprint is None and api_key is not None:
            fingerprint = api_key_fingerprint(api_key)
        if account is None:
            account = getattr(self, "default_account", None)
        if fingerprint is None:
            fingerprint = getattr(self, "default_fingerprint", None)

        provider = _normalize_provider(provider, self.default_provider)
        project = _normalize_project(project, self.default_project)
        if model is None:
            model = self.default_model
        if model is None:
            raise ValueError("model is required")
        model = str(model)
        if provider == "openrouter":
            scope_model = "openrouter"
        elif provider == "nvidia":
            scope_model = "nvidia"
        elif provider == "cloudflare":
            scope_model = "cloudflare"
        else:
            scope_model = model
        if estimated_tokens is None:
            estimated_tokens = 1
        try:
            estimated_tokens = int(estimated_tokens)
        except (TypeError, ValueError):
            estimated_tokens = 1
        estimated_tokens = max(1, estimated_tokens)
        if limits is None:
            limits = {}
        if not isinstance(limits, dict):
            limits = {}

        if provider == "nvidia":
            limits = nvidia_limits(limits)

        return {
            "provider": provider,
            "project": project,
            "model": model,
            "scope_model": scope_model,
            "estimated_tokens": estimated_tokens,
            "limits": limits,
            "api_key": api_key,
            "fingerprint": fingerprint,
            "account": account,
        }

    def _scope_state(self, data, provider, project, model, fingerprint=None, account=None):
        scopes = data.setdefault("scopes", {})
        key = _scope_key(provider, project, model, fingerprint=fingerprint, account=account)
        state = scopes.get(key)
        if state is None:
            # Carry forward historical usage from an unidentified shared scope
            # when an explicit account scope is first used.
            neutral_key = _scope_key(provider, project, model, env_fallback=False)
            if neutral_key != key and neutral_key in scopes:
                state = json.loads(json.dumps(scopes[neutral_key]))
                state = _normalize_record(state, provider, project, model)
            else:
                state = _normalize_record({}, provider, project, model)
            if not state.get("date"):
                state["date"] = _today_for_provider(provider)
            scopes[key] = state
        else:
            state = _normalize_record(state, provider, project, model)
            if not state.get("date"):
                state["date"] = _today_for_provider(provider)
            scopes[key] = state
        return state

    def _daily_token_limit(self, limits):
        for key in ("tpd", "tokens_per_day", "daily_tokens", "daily_token_limit", "tpd_limit", "rtd"):
            value = limits.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return None
        return None

    def _flush_session(self, path=None) -> None:
        target = Path(path) if path else self.session_path
        target_key = str(target.resolve())
        try:
            with _FileLock(target.with_name(target.name + ".lock")):
                try:
                    existing = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
                except Exception:
                    existing = {}
                aggregate = existing.get("aggregate") if isinstance(existing, dict) else None
                if not isinstance(aggregate, dict):
                    aggregate = {"requests": int(existing.get("requests", 0) or 0),
                                 "tokens": int(existing.get("tokens", 0) or 0),
                                 "by_scope": dict(existing.get("by_scope", {}) or {})}
                previous = self._session_flushed.setdefault(target_key,
                    {"requests": 0, "tokens": 0, "by_scope": {}})
                current = self.session_usage
                aggregate["requests"] = max(0, int(aggregate.get("requests", 0) or 0)
                                            + int(current["requests"]) - int(previous["requests"]))
                aggregate["tokens"] = max(0, int(aggregate.get("tokens", 0) or 0)
                                           + int(current["tokens"]) - int(previous["tokens"]))
                by_scope = aggregate.setdefault("by_scope", {})
                scope_keys = set(previous.get("by_scope", {})) | set(current.get("by_scope", {}))
                for key in scope_keys:
                    old = previous.get("by_scope", {}).get(key, {})
                    now = current.get("by_scope", {}).get(key, {})
                    entry = by_scope.setdefault(key, {"requests": 0, "tokens": 0})
                    for field in ("requests", "tokens"):
                        entry[field] = max(0, int(entry.get(field, 0) or 0)
                                           + int(now.get(field, 0) or 0) - int(old.get(field, 0) or 0))
                payload = dict(current)
                payload["aggregate"] = aggregate
                _atomic_write(target, payload)
                self._session_flushed[target_key] = {
                    "requests": int(current["requests"]), "tokens": int(current["tokens"]),
                    "by_scope": {k: dict(v) for k, v in current.get("by_scope", {}).items()},
                }
        except Exception:
            pass

    def save_session_stats(self, path=None):
        target = Path(path) if path else self.session_path
        self._flush_session(target)
        return target

    def _update_session(self, provider, project, model, tokens, fingerprint=None, account=None):
        scope_key = _scope_key(provider, project, model, fingerprint=fingerprint, account=account, env_fallback=True)
        by_scope = self.session_usage.setdefault("by_scope", {})
        entry = by_scope.setdefault(scope_key, {"requests": 0, "tokens": 0})
        entry["requests"] += 1
        entry["tokens"] += int(tokens or 0)
        self.session_usage["requests"] += 1
        self.session_usage["tokens"] += int(tokens or 0)
        self._flush_session()

    def _lock_path(self) -> Path:
        return self.state_path.with_name(self.state_path.name + ".lock")

    def _locked(self) -> "_FileLock":
        return _FileLock(self._lock_path())

    def mark_daily_exhausted(self, *args, **kwargs):
        provider_flag = kwargs.pop("provider_daily", None)
        if provider_flag is None and isinstance(kwargs.get("provider"), bool):
            provider_flag = kwargs.pop("provider")
        if not isinstance(provider_flag, bool):
            provider_flag = False
        with self._locked():
            scope = self._resolve(args, kwargs)
            data = self._load()
            state = self._scope_state(data, scope["provider"], scope["project"], scope["scope_model"], fingerprint=scope.get("fingerprint"), account=scope.get("account"))
            state["daily_exhausted"] = True
            if provider_flag:
                state["provider_daily_exhausted"] = True
            self._save(data)
        return None

    def mark_provider_daily_exhausted(self, *args, **kwargs):
        evidence = kwargs.pop("evidence", None)
        with self._locked():
            scope = self._resolve(args, kwargs)
            data = self._load()
            state = self._scope_state(data, scope["provider"], scope["project"], scope["scope_model"], fingerprint=scope.get("fingerprint"), account=scope.get("account"))
            state["provider_daily_exhausted"] = True
            state["daily_exhausted"] = True
            if isinstance(evidence, dict):
                # Preserve original evidence if already present; only fill missing fields.
                prev = state.get("provider_daily_exhausted_evidence")
                if not isinstance(prev, dict):
                    prev = {}
                merged = dict(prev)
                for k, v in evidence.items():
                    if v is not None and merged.get(k) is None:
                        merged[k] = v
                # Always record the latest observation timestamp when provided.
                if evidence.get("observed_at") is not None:
                    merged["observed_at"] = evidence.get("observed_at")
                state["provider_daily_exhausted_evidence"] = merged
            self._save(data)
        return None

    def is_daily_exhausted(self, *args, **kwargs):
        with self._locked():
            scope = self._resolve(args, kwargs)
            data = self._load()
            state = self._scope_state(data, scope["provider"], scope["project"], scope["scope_model"], fingerprint=scope.get("fingerprint"), account=scope.get("account"))
            self._save(data)
            return bool(state.get("daily_exhausted")) or bool(state.get("provider_daily_exhausted"))

    def is_provider_daily_exhausted(self, *args, **kwargs):
        with self._locked():
            scope = self._resolve(args, kwargs)
            data = self._load()
            state = self._scope_state(data, scope["provider"], scope["project"], scope["scope_model"], fingerprint=scope.get("fingerprint"), account=scope.get("account"))
            self._save(data)
            return bool(state.get("provider_daily_exhausted"))

    def snapshot(self, *args, **kwargs):
        with self._locked():
            scope = self._resolve(args, kwargs)
            data = self._load()
            state = self._scope_state(data, scope["provider"], scope["project"], scope["scope_model"], fingerprint=scope.get("fingerprint"), account=scope.get("account"))
            self._save(data)
            result = {
            "provider": scope["provider"],
            "project": scope["project"],
            "model": scope["model"],
            "date": data.get("date"),
            "requests_today": state.get("requests_today", 0),
            "tokens_today": state.get("tokens_today", 0),
            "minute_start": state.get("minute_start", 0.0),
            "requests_this_minute": state.get("requests_this_minute", 0),
            "tokens_this_minute": state.get("tokens_this_minute", 0),
            "daily_exhausted": bool(state.get("daily_exhausted")) or bool(state.get("provider_daily_exhausted")),
            "local_daily_exhausted": bool(state.get("daily_exhausted")),
            "provider_daily_exhausted": bool(state.get("provider_daily_exhausted")),
        }
            return result

    def acquire(self, *args, **kwargs):
        scope = self._resolve(args, kwargs)
        provider = scope["provider"]
        project = scope["project"]
        model = scope["model"]
        state_model = scope["scope_model"]
        estimated_tokens = scope["estimated_tokens"]
        limits = scope["limits"]
        timeout_seconds = kwargs.pop("timeout_seconds", 300.0)
        try:
            timeout_seconds = float(timeout_seconds)
        except (TypeError, ValueError):
            timeout_seconds = 300.0

        rpm = limits.get("rpm")
        tpm = limits.get("tpm")
        rpd = limits.get("rpd")
        tpd = self._daily_token_limit(limits)

        if tpm is not None:
            try:
                tpm_int = int(tpm)
            except (TypeError, ValueError):
                tpm_int = None
            if tpm_int is not None and estimated_tokens > tpm_int:
                raise ValueError("estimated tokens exceed TPM capacity for %s: %s>%s" % (model, estimated_tokens, tpm))
        if tpd is not None:
            try:
                if estimated_tokens > int(tpd):
                    with self._locked():
                        data = self._load()
                        state = self._scope_state(data, provider, project, state_model, fingerprint=scope.get("fingerprint"), account=scope.get("account"))
                        state["daily_exhausted"] = True
                        self._save(data)
                    raise DailyQuotaExhausted("estimated tokens exceed daily token capacity for %s: %s>%s" % (model, estimated_tokens, tpd))
            except (TypeError, ValueError):
                pass

        deadline = time.monotonic() + timeout_seconds

        while True:
            limited = False
            sleep_for = 0.0
            with self._locked():
                data = self._load()
                state = self._scope_state(data, provider, project, state_model, fingerprint=scope.get("fingerprint"), account=scope.get("account"))

                # A locally-set daily_exhausted flag may be stale after the
                # configured limit is raised: if usage is still below the current
                # limit and the provider has not reported exhaustion, clear it.
                if state.get("provider_daily_exhausted"):
                    _ev = state.get("provider_daily_exhausted_evidence") or {}
                    err = CachedProviderQuotaExhausted(
                        "cached provider daily quota exhaustion for %s (no HTTP request attempted)" % model
                    )
                    err.source = "local_cache"
                    err.http_request_attempted = False
                    err.quota_scope = mask_scope(
                        _scope_key(provider, project, state_model,
                                   fingerprint=scope.get("fingerprint"),
                                   account=scope.get("account"), env_fallback=True)
                    )
                    err.quota_date = data.get("date")
                    err.provider_error_message = _ev.get("provider_error_message")
                    err.provider_error_code = _ev.get("provider_error_code")
                    err.cached_evidence = _ev
                    self._save(data)
                    raise err
                if state.get("daily_exhausted"):
                    _stale = True
                    if rpd is not None:
                        try:
                            if int(state.get("requests_today", 0)) >= int(rpd):
                                _stale = False
                        except (TypeError, ValueError):
                            pass
                    if tpd is not None:
                        try:
                            if int(state.get("tokens_today", 0)) + estimated_tokens > int(tpd):
                                _stale = False
                        except (TypeError, ValueError):
                            pass
                    if _stale:
                        state["daily_exhausted"] = False
                    else:
                        self._save(data)
                        raise DailyQuotaExhausted("daily quota already exhausted for %s" % model)

                if rpd is not None and state.get("requests_today", 0) >= int(rpd):
                    state["daily_exhausted"] = True
                    self._save(data)
                    raise DailyQuotaExhausted("daily request quota exhausted for %s: %s/%s" % (model, state.get("requests_today", 0), rpd))

                if tpd is not None and state.get("tokens_today", 0) + estimated_tokens > int(tpd):
                    state["daily_exhausted"] = True
                    self._save(data)
                    raise DailyQuotaExhausted("daily token quota exhausted for %s: %s/%s" % (model, state.get("tokens_today", 0), tpd))

                now = time.time()
                if now - float(state.get("minute_start", 0.0)) >= 60.0:
                    state["minute_start"] = now
                    state["requests_this_minute"] = 0
                    state["tokens_this_minute"] = 0

                if (rpm is not None and state.get("requests_this_minute", 0) + 1 > int(rpm)) or \
                   (tpm is not None and state.get("tokens_this_minute", 0) + estimated_tokens > int(tpm)):
                    if time.monotonic() >= deadline:
                        self._save(data)
                        raise TimeoutError("timed out waiting for RPM/TPM capacity for %s" % model)
                    sleep_for = max(0.1, 60.0 - (time.time() - float(state.get("minute_start", 0.0))))
                    self._save(data)
                    limited = True
                else:
                    state["requests_today"] = state.get("requests_today", 0) + 1
                    state["tokens_today"] = state.get("tokens_today", 0) + estimated_tokens
                    state["requests_this_minute"] = state.get("requests_this_minute", 0) + 1
                    state["tokens_this_minute"] = state.get("tokens_this_minute", 0) + estimated_tokens
                    self._save(data)

            if limited:
                time.sleep(min(sleep_for, 5.0))
                continue

            self._update_session(provider, project, state_model, estimated_tokens,
                                 fingerprint=scope.get("fingerprint"), account=scope.get("account"))
            if kwargs.get("return_reservation"):
                return (data["date"], state["minute_start"])
            return None

    def reconcile(self, *args, **kwargs):
        """Adjust accumulated token counters from an estimate to actual usage.

        delta = actual_tokens - estimated_tokens.  Counters are clamped at zero.
        The local daily_exhausted flag is cleared when usage falls below the
        configured TPD limit and the provider has not reported exhaustion.
        """
        # Extract model from positional or keyword form.
        model = kwargs.pop("model", kwargs.pop("model_id", None))
        if model is None and args:
            model = args[0]
            args = args[1:]
        # Extract actual usage; if unavailable, retain the reservation.
        actual_tokens = kwargs.pop("actual_tokens", kwargs.pop("actual", None))
        if actual_tokens is None:
            return None
        try:
            actual_tokens = int(actual_tokens)
        except (TypeError, ValueError):
            return None
        if actual_tokens <= 0:
            return None
        # Resolve scope with model as a keyword (avoids positional ambiguity).
        kwargs["model"] = model
        scope = self._resolve(args, kwargs)
        provider = scope["provider"]
        project = scope["project"]
        model = scope["model"]
        state_model = scope["scope_model"]
        limits = scope["limits"]
        estimated_tokens = int(scope.get("estimated_tokens") or 0)
        delta = actual_tokens - estimated_tokens
        if delta == 0:
            return None
        tpd = self._daily_token_limit(limits)
        with self._locked():
            data = self._load()
            reservation = kwargs.get("reservation")
            if reservation and data["date"] != reservation[0]:
                return
            state = self._scope_state(data, provider, project, state_model,
                                     fingerprint=scope.get("fingerprint"),
                                     account=scope.get("account"))
            # Reconcile only the daily accumulator to avoid distorting the
            # per-minute RPM/TPM window of a possibly different minute.
            cur = int(state.get("tokens_today", 0) or 0)
            state["tokens_today"] = max(0, cur + delta)
            # Clear a stale local daily flag when reconciliation frees capacity.
            if not state.get("provider_daily_exhausted") and state.get("daily_exhausted"):
                if tpd is None or int(state.get("tokens_today", 0)) + 1 <= int(tpd):
                    state["daily_exhausted"] = False
            self._save(data)
        return None

    def release_pre_send(self, *args, **kwargs):
        """Release one reservation only when the caller proved no request was sent."""
        requests = kwargs.pop("requests", 1)
        try:
            requests = max(0, int(requests))
        except (TypeError, ValueError):
            requests = 1
        scope = self._resolve(args, kwargs)
        provider, project = scope["provider"], scope["project"]
        model, state_model = scope["model"], scope["scope_model"]
        reserved = scope["estimated_tokens"]
        fingerprint, account = scope.get("fingerprint"), scope.get("account")
        with self._locked():
            data = self._load()
            reservation = kwargs.get("reservation")
            if reservation and data["date"] != reservation[0]:
                return
            state = self._scope_state(data, provider, project, state_model,
                                      fingerprint=fingerprint, account=account)
            state["tokens_today"] = max(0, int(state.get("tokens_today", 0) or 0) - reserved)
            state["requests_today"] = max(0, int(state.get("requests_today", 0) or 0) - requests)
            # Minute reservations expire naturally; release only if they are
            # still in the active window.
            if ((not reservation or reservation[1] == state["minute_start"])
                    and time.time() - float(state.get("minute_start", 0.0) or 0.0) < 60.0):
                state["tokens_this_minute"] = max(0, int(state.get("tokens_this_minute", 0) or 0) - reserved)
                state["requests_this_minute"] = max(0, int(state.get("requests_this_minute", 0) or 0) - requests)
            limits = scope["limits"]
            tpd = self._daily_token_limit(limits)
            rpd = limits.get("rpd")
            below_limits = ((tpd is None or state["tokens_today"] < int(tpd)) and
                            (rpd is None or state["requests_today"] < int(rpd)))
            if below_limits and not state.get("provider_daily_exhausted"):
                state["daily_exhausted"] = False
            self._save(data)

        scope_key = _scope_key(provider, project, model, fingerprint=fingerprint,
                               account=account, env_fallback=True)
        session_scope = self.session_usage.setdefault("by_scope", {}).setdefault(
            scope_key, {"requests": 0, "tokens": 0})
        session_scope["requests"] = max(0, int(session_scope.get("requests", 0) or 0) - requests)
        session_scope["tokens"] = max(0, int(session_scope.get("tokens", 0) or 0) - reserved)
        self.session_usage["requests"] = max(0, int(self.session_usage.get("requests", 0) or 0) - requests)
        self.session_usage["tokens"] = max(0, int(self.session_usage.get("tokens", 0) or 0) - reserved)
        self._flush_session()
        return None

    def scope_key(self, *args, **kwargs):
        scope = self._resolve(args, kwargs)
        return _scope_key(scope["provider"], scope["project"], scope["scope_model"],
                          fingerprint=scope.get("fingerprint"), account=scope.get("account"),
                          env_fallback=True)

    def quota_scope(self, *args, **kwargs):
        return mask_scope(self.scope_key(*args, **kwargs))

    masked_scope = quota_scope
    masked_quota_scope = quota_scope

    def _model_state(self, data, model, provider=None, project=None, fingerprint=None, account=None):
        provider = _normalize_provider(provider, self.default_provider)
        project = _normalize_project(project, self.default_project)
        if provider == "openrouter":
            scope_model = "openrouter"
        elif provider == "nvidia":
            scope_model = "nvidia"
        elif provider == "cloudflare":
            scope_model = "cloudflare"
        else:
            scope_model = str(model)
        return self._scope_state(data, provider, project, scope_model, fingerprint=fingerprint, account=account)


def is_upstream_shared_pool_error(msg: str) -> bool:
    m = (msg or "").lower()
    return (
        "upstream_provider_shared_pool" in m
        or ("upstream" in m and "shared" in m and "pool" in m)
        or "temporarily rate-limited upstream" in m
        or "temporarily rate limited upstream" in m
    )


def is_local_quota_error(msg: str) -> bool:
    m = (msg or "").lower()
    return (
        "local quota" in m
        or "local rate limit" in m
        or "local_quota" in m
        or "local daily" in m
    )


def is_daily_quota_error(msg: str) -> bool:
    m = (msg or "").lower()
    compact = m.replace(" ", "").replace("_", "").replace("-", "")
    return (
        "perday" in compact
        or "per day" in m
        or "per_day" in m
        or "per-day" in m
        or "daily" in m
        or "requests per day" in m
        or "tokens per day" in m
        or "rpd" in m
        or "tpd" in m
        or "3036" in m
        or "free allocation" in m
        or ("neurons" in m and ("used up" in m or "daily" in m
                               or "free allocation" in m or "3036" in m))
    )


def is_account_daily_quota_error(msg: str) -> bool:
    m = (msg or "").lower()
    if is_local_quota_error(m):
        return False
    return is_daily_quota_error(m) and not is_upstream_shared_pool_error(m)


def is_cached_provider_quota_exhaustion(msg: str) -> bool:
    m = (msg or "").lower()
    return "cached provider daily quota" in m or "cached provider quota" in m


def is_provider_confirmed_daily_quota(msg: str) -> bool:
    m = (msg or "").lower()
    if is_cached_provider_quota_exhaustion(m) or is_local_quota_error(m):
        return False
    return is_account_daily_quota_error(m)


def is_rpm_or_tpm_limit(msg: str) -> bool:
    m = (msg or "").lower()
    return (
        "per minute" in m
        or "per_minute" in m
        or "per-minute" in m
        or "rpm" in m
        or "tpm" in m
        or "requests per minute" in m
        or "tokens per minute" in m
    )


def is_temporary_overload(msg: str = "", status=None) -> bool:
    m = (msg or "").lower()
    if is_account_daily_quota_error(m) or is_upstream_shared_pool_error(m):
        return False
    if status in (500, 502, 503, 504):
        return True
    return any(tok in m for tok in (
        "overload", "overloaded", "over capacity", "unavailable",
        "internal error", "deadline exceeded", "try again later",
        "service unavailable", "gateway timeout",
    ))


def is_reasoning_token_exhaustion(msg: str) -> bool:
    m = (msg or "").lower()
    return (
        "reasoning token" in m
        or "reasoning_tokens" in m
        or ("reasoning" in m and "exhaust" in m)
        or ("reasoning" in m and "limit" in m and "token" in m)
    )


def is_ambiguous_http_429(msg: str = "", status=None) -> bool:
    m = (msg or "").lower()
    if status != 429 and "429" not in m:
        return False
    if is_daily_quota_error(m) or is_upstream_shared_pool_error(m):
        return False
    if is_local_quota_error(m) or is_rpm_or_tpm_limit(m):
        return False
    if is_temporary_overload(m, status):
        return False
    return True


def is_local_rpd_exhaustion(msg: str) -> bool:
    m = (msg or "").lower()
    return ("daily request quota exhausted" in m
            or ("local" in m and "rpd" in m)
            or ("local" in m and "requests per day" in m))


def is_local_tpd_exhaustion(msg: str) -> bool:
    m = (msg or "").lower()
    return ("daily token quota exhausted" in m
            or ("local" in m and "tpd" in m)
            or ("local" in m and "tokens per day" in m))


# Back-compat aliases
fingerprint_api_key = api_key_fingerprint
