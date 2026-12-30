"""Run a Google Gemini model over the frozen CBSE-Bench benchmark.

Reads only the model-safe benchmark (data/benchmark/v1/benchmark.jsonl). The
marking scheme / reference answer are never sent to the model.

Usage:
    python run_model.py --mock --pilot 10 --dry-run
    python run_model.py --mock --pilot 10
    python run_model.py --model gemini-2.5-flash --benchmark data/benchmark/v1/benchmark.jsonl \
        --budget-usd 10 --price-input-per-1m 0.10 --price-output-per-1m 0.40
    python run_model.py --provider cloudflare --model @cf/zai-org/glm-4.7-flash \
        --zero-budget --track-usage-only --confirm-workers-free --pilot 10

Cloudflare Workers AI reads CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID and
calls the OpenAI-compatible endpoint under
https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

FREE_TIER_MODELS = {
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemma-4-26b-a4b-it",
    "gemma-4-31b-it",
}

GROQ_FREE_TIER_MODELS = {
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
}

OPENROUTER_FREE_TIER_MODELS = {
    "nvidia/nemotron-3.5-lightning:free",
    "meta/muse-ember-1.1:free",
    "google/gemma-4-26b-a4b-it:free",
}

NVIDIA_FREE_TIER_MODELS = {
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "google/gemma-3-12b-it",
    "z-ai/glm-5.3-flash",
    "minimaxai/minimax-m3.1-flash",
    "mistralai/mistral-large-4-1t-a52b",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "google/gemma-3-4b-it",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nemotron-3.5-bolt-e4b",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
}

CLOUDFLARE_FREE_TIER_MODELS = {
    "@cf/zai-org/glm-4.7-flash",
    "@cf/nvidia/nemotron-3-120b-a12b",
    "@cf/meta/llama-4-scout-17b-16e-instruct",
    "@cf/mistralai/mistral-small-3.1-24b-instruct",
    "@cf/google/gemma-4-26b-a4b-it",
}

# Verified against https://developers.cloudflare.com/workers-ai/models/ on 2026-12-10.
# Cloudflare marks this model deprecated on the date below; it may be retired and
# then returns HTTP 410 with error 5028.  Kept in the allowlist because it is a
# requested pilot model, but the CLI warns when it is selected.
CLOUDFLARE_DEPRECATED_MODELS = {
    "@cf/nvidia/nemotron-3-120b-a12b": "2026-11-20",
}

# Neurons per million input/output tokens, from
# https://developers.cloudflare.com/workers-ai/platform/pricing/ (2026-12-10).
# Cloudflare bills in Neurons; these are local estimates derived from actual
# provider token counts, not billed values.  Kept separate from token usage.
CLOUDFLARE_NEURON_RATES = {
    "@cf/zai-org/glm-4.7-flash": {"input": 5500, "output": 36400},
    "@cf/nvidia/nemotron-3-120b-a12b": {"input": 45455, "output": 136364},
    "@cf/meta/llama-4-scout-17b-16e-instruct": {"input": 24545, "output": 77273},
    "@cf/mistralai/mistral-small-3.1-24b-instruct": {"input": 31876, "output": 50488},
    "@cf/google/gemma-4-26b-a4b-it": {"input": 25000, "output": 80000},
}

GROQ_FREE_QUOTA_LIMITS = {
    "rpm": 10,
    "tpm": 8000,
    "rpd": 100,
    "tpd": 200000,
}


def provider_free_tier_models(provider: str) -> set[str]:
    provider = (provider or "").strip().lower()
    if provider == "groq":
        return GROQ_FREE_TIER_MODELS
    if provider == "cloudflare":
        return CLOUDFLARE_FREE_TIER_MODELS
    if provider == "openrouter":
        return OPENROUTER_FREE_TIER_MODELS
    if provider == "nvidia":
        return NVIDIA_FREE_TIER_MODELS
    return FREE_TIER_MODELS


def is_2026_record(record: dict) -> bool:
    try:
        import migration_utils as _mu
        return _mu.is_2026_record(record)
    except Exception:
        year = record.get("year") if isinstance(record, dict) else None
        try:
            if int(year) == 2026:
                return True
        except (TypeError, ValueError):
            pass
        rid = str((record or {}).get("id", (record or {}).get("question_id", ""))) if isinstance(record, dict) else str(record)
        return rid.startswith("2026-") or rid.startswith("2026_")


def is_daily_quota_error(msg: str) -> bool:
    try:
        from quota_limiter import is_daily_quota_error as _canonical
        return _canonical(msg)
    except Exception:
        m = (msg or "").lower()
        return ("per day" in m or "daily" in m or "rpd" in m or "tpd" in m
                or "3036" in m or "free allocation" in m)


def is_upstream_shared_pool_error(msg: str) -> bool:
    m = (msg or "").lower()
    return (
        "upstream_provider_shared_pool" in m
        or ("upstream" in m and "shared" in m and "pool" in m)
        or "temporarily rate-limited upstream" in m
        or "temporarily rate limited upstream" in m
    )


def is_account_daily_quota_error(msg: str) -> bool:
    m = (msg or "").lower()
    if is_local_quota_error(m):
        return False
    try:
        from quota_limiter import is_account_daily_quota_error as _canonical
        return _canonical(msg)
    except Exception:
        return is_daily_quota_error(m) and not is_upstream_shared_pool_error(m)


def is_local_quota_error(msg: str) -> bool:
    m = (msg or "").lower()
    return "local quota" in m or "local rate limit" in m or "local_quota" in m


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
            if int(status) in (429, 503):
                return True
        except (TypeError, ValueError):
            pass
    if any(tok in m for tok in ("503", "service unavailable", "unavailable", "high demand",
                                "overloaded", "over capacity", "temporarily", "try again later")):
        return True
    return "rate limit" in m or "rate_limit" in m or "too many requests" in m or "429" in m


def classify_generation_error(msg: str = "", status=None) -> str:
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
    return classify_generation_error(msg, status) in ("upstream_shared_pool", "temporary_rate_limit")


# Aliases for compatibility with provider-side naming.
is_upstream_shared_pool = is_upstream_shared_pool_error
classify_openrouter_error = classify_generation_error
classify_quota_error = classify_generation_error
classify_rate_limit_error = classify_generation_error


def estimate_neuron_usage(provider: str, model: str, prompt_tokens, completion_tokens):
    """Return estimated Cloudflare Neurons, or None when not applicable."""
    if (provider or "").strip().lower() != "cloudflare":
        return None
    rates = CLOUDFLARE_NEURON_RATES.get(str(model))
    if rates is None:
        return None
    try:
        pt = int(prompt_tokens)
        ct = int(completion_tokens)
    except (TypeError, ValueError):
        return None
    input_neurons = pt * rates["input"] / 1_000_000.0
    output_neurons = ct * rates["output"] / 1_000_000.0
    return {
        "input": round(input_neurons, 6),
        "output": round(output_neurons, 6),
        "total": round(input_neurons + output_neurons, 6),
    }


def empty_usage_totals() -> dict[str, Any]:
    return {
        "questions": 0,
        "requests": 0,
        "successes": 0,
        "errors": 0,
        "empties": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "latency_ms": 0,
        "finish_reasons": {},
        "estimated_neurons": {"input": 0.0, "output": 0.0, "total": 0.0},
    }


def normalize_usage_totals(value) -> dict[str, Any]:
    """Merge a checkpoint's usage totals with current defaults."""
    totals = empty_usage_totals()
    if not isinstance(value, dict):
        return totals
    for key in ("questions", "requests", "successes", "errors", "empties",
                "prompt_tokens", "completion_tokens", "total_tokens", "latency_ms"):
        number = value.get(key)
        if isinstance(number, (int, float)) and not isinstance(number, bool):
            totals[key] = number
    reasons = value.get("finish_reasons")
    if isinstance(reasons, dict):
        totals["finish_reasons"] = {
            str(k): int(v) for k, v in reasons.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        }
    neurons = value.get("estimated_neurons")
    if isinstance(neurons, dict):
        for key in ("input", "output", "total"):
            number = neurons.get(key)
            if isinstance(number, (int, float)) and not isinstance(number, bool):
                totals["estimated_neurons"][key] = number
    return totals


def accumulate_usage(totals: dict[str, Any], record: dict[str, Any]) -> None:
    """Add one answer record to the running usage totals."""
    totals["questions"] += 1
    try:
        totals["requests"] += max(1, int(record.get("attempt") or 1))
    except (TypeError, ValueError):
        totals["requests"] += 1

    status = record.get("status")
    if status == "success":
        totals["successes"] += 1
    elif status == "empty":
        totals["empties"] += 1
    else:
        totals["errors"] += 1

    usage = record.get("token_usage")
    if isinstance(usage, dict):
        for source, target in (("prompt", "prompt_tokens"),
                               ("completion", "completion_tokens"),
                               ("total", "total_tokens")):
            number = usage.get(source)
            if isinstance(number, (int, float)) and not isinstance(number, bool):
                totals[target] += number

    latency = record.get("latency_ms")
    if isinstance(latency, (int, float)) and not isinstance(latency, bool):
        totals["latency_ms"] += latency

    reason = record.get("finish_reason")
    if reason:
        key = str(reason)
        totals["finish_reasons"][key] = totals["finish_reasons"].get(key, 0) + 1

    neurons = record.get("estimated_neuron_usage")
    if isinstance(neurons, dict):
        for key in ("input", "output", "total"):
            number = neurons.get(key)
            if isinstance(number, (int, float)) and not isinstance(number, bool):
                totals["estimated_neurons"][key] += number


EXAM_INSTRUCTIONS = (
    "You are answering a CBSE Class 10 board examination question.\n"
    "Answer concisely and clearly. Show working only for numerical problems.\n"
    "For multiple-choice questions, state the correct option letter.\n"
    "Do not include unnecessary exploration or alternate approaches.\n"
    "Do not ask for clarification; use only the information given.\n"
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_benchmark(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def build_prompt(record: dict) -> str:
    # Allowlist: only question and marks (+ exam instructions). No scheme/answer.
    question = record.get("question", "")
    marks = record.get("marks", "")
    parts = [EXAM_INSTRUCTIONS, f"Marks: {marks}", "", "Question:", str(question)]
    return "\n".join(parts)


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def mock_answer(record: dict) -> str:
    return f"[MOCK ANSWER] {record.get('id')}: (placeholder answer for pilot testing)"


def load_checkpoint(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"completed": [], "cumulative_cost_usd": 0.0, "cumulative_tokens": 0, "benchmark_hash": None}
    return json.loads(path.read_text(encoding="utf-8"))


def save_checkpoint(path: Path, data: dict[str, Any]) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False)
    _atomic_write_text(path, text)


def _atomic_write_text(path: Path, text: str, encoding: str = "utf-8", retries: int = 8) -> None:
    """Write text to path using a unique temp file and atomic replace.

    Retries transient Windows sharing/permission errors instead of failing.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    last_error: Exception | None = None
    for _ in range(retries):
        tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with tmp.open("w", encoding=encoding) as fh:
                fh.write(text)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            os.replace(tmp, path)
            return
        except (PermissionError, OSError) as exc:
            last_error = exc
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            time.sleep(0.1)
    if last_error is not None:
        raise last_error


def load_answers(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    last_error = None
    for _ in range(8):
        try:
            with path.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    records.append(json.loads(line))
            return records
        except (PermissionError, OSError) as exc:
            last_error = exc
            records = []
            time.sleep(0.1)
    if last_error is not None:
        raise last_error
    return records


def write_answers(path: Path, records: list[dict[str, Any]]) -> None:
    text = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)
    _atomic_write_text(path, text)


def deduplicate_answers(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep one record per question ID, preferring success and then the latest record."""
    by_id: dict[Any, dict[str, Any]] = {}
    order: list[Any] = []
    for record in records:
        qid = record.get("question_id", record.get("id"))
        if qid not in by_id:
            by_id[qid] = record
            order.append(qid)
            continue
        existing = by_id[qid]
        if record.get("status") == "success" and existing.get("status") != "success":
            by_id[qid] = record
        elif record.get("status") != "success" and existing.get("status") != "success":
            by_id[qid] = record
    return [by_id[qid] for qid in order]


def failed_answer_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for record in records:
        if record.get("status") == "success":
            continue
        result.append(record)
    return result


def is_truncated_answer(record: dict[str, Any]) -> bool:
    """Return True for an answer that exhausted its output budget.

    Provider-specific finish reasons are normalized by migration_utils.
    """
    try:
        import migration_utils as _mu
        return _mu.is_truncated_answer(record)
    except Exception:
        if not isinstance(record, dict):
            return False
        status = str(record.get("status") or "").lower()
        if status == "truncated":
            return True
        finish_reason = str(record.get("finish_reason") or "").lower()
        if finish_reason in ("length", "max_tokens", "maxtokens", "max_output_tokens"):
            if status in ("success", "empty", "truncated", "") or not str(record.get("answer") or record.get("response") or "").strip():
                return True
        return False


def truncated_answer_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[Any] = set()
    result: list[dict[str, Any]] = []
    for record in records:
        if not is_truncated_answer(record):
            continue
        qid = record.get("question_id", record.get("id"))
        if qid in seen:
            continue
        seen.add(qid)
        result.append(record)
    return result


def model_slug(model: str) -> str:
    return model.replace("/", "_").replace(":", "_")


def is_gpt_oss_model(model: str) -> bool:
    name = str(model or "").strip().lower()
    return name.startswith("openai/gpt-oss-") or name.startswith("gpt-oss-")


def normalize_base_url(provider: str, base_url: Optional[str]) -> Optional[str]:
    if base_url:
        return str(base_url).rstrip("/")
    provider = (provider or "").strip().lower()
    if provider == "groq":
        return "https://api.groq.com/openai/v1"
    if provider == "openrouter":
        return "https://openrouter.ai/api/v1"
    if provider == "cloudflare":
        account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
        if account_id:
            return "https://api.cloudflare.com/client/v4/accounts/%s/ai/v1" % account_id.strip()
    if provider == "vercel":
        return "https://ai-gateway.vercel.sh/v1"
    if provider == "nvidia":
        return "https://integrate.api.nvidia.com/v1"
    return None


def current_generation_config(args: Any, provider: str) -> dict[str, Any]:
    return {
        "provider": provider,
        "model": args.model,
        "temperature": args.temperature,
        "max_output_tokens": args.max_output_tokens,
        "reasoning_effort": args.reasoning_effort,
        "base_url": args.base_url,
        "openrouter_upstream_provider": getattr(args, "openrouter_upstream_provider", None),
        "quota_account": getattr(args, "quota_account", None),
        "revalidate_cached_provider_quota_once": bool(getattr(args, "revalidate_cached_provider_quota_once", False)),
    }


def saved_generation_config(checkpoint: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    for source in (checkpoint.get("generation_config"), manifest.get("generation_config")):
        if isinstance(source, dict):
            saved = dict(source)
            # Older runs predate reasoning effort; absence means the provider default.
            saved.setdefault("reasoning_effort", None)
            saved.setdefault("openrouter_upstream_provider", None)
            return saved
    if not manifest:
        return {}
    saved = {}
    for key in ("provider", "model", "temperature", "max_output_tokens", "reasoning_effort", "base_url", "openrouter_upstream_provider"):
        if key in manifest:
            saved[key] = manifest[key]
    saved.setdefault("reasoning_effort", None)
    return saved


def generation_config_mismatches(
    saved: dict[str, Any], current: dict[str, Any], provider: str
) -> list[str]:
    mismatches: list[str] = []
    for key in ("provider", "model", "temperature", "max_output_tokens", "reasoning_effort", "base_url", "openrouter_upstream_provider"):
        if key not in saved:
            continue
        saved_value = saved.get(key)
        current_value = current.get(key)
        if key == "base_url":
            if normalize_base_url(provider, saved_value) != normalize_base_url(provider, current_value):
                mismatches.append(f"{key}: saved={saved_value!r} requested={current_value!r}")
            continue
        if key == "temperature":
            try:
                same = float(saved_value) == float(current_value)
            except (TypeError, ValueError):
                same = saved_value == current_value
            if not same:
                mismatches.append(f"{key}: saved={saved_value!r} requested={current_value!r}")
            continue
        if saved_value != current_value:
            mismatches.append(f"{key}: saved={saved_value!r} requested={current_value!r}")
    return mismatches


def run_one_real(model: str, prompt: str, max_output_tokens: int, retries: int,
                 quota_limiter=None, quota_limits=None, est_prompt_tokens: int = 0,
                 thinking_level: Optional[str] = None,
                 request_timeout: Optional[float] = None) -> dict[str, Any]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    from google import genai
    from google.genai import types

    _SUPPORTED_THINKING_LEVELS = ("minimal", "low", "medium", "high")
    normalized_thinking_level = None
    if thinking_level is not None:
        normalized_thinking_level = str(thinking_level).strip().lower()
        if normalized_thinking_level not in _SUPPORTED_THINKING_LEVELS:
            raise ValueError(
                "unsupported thinking_level " + repr(thinking_level)
                + "; expected one of: " + ", ".join(_SUPPORTED_THINKING_LEVELS)
            )

    timeout_ms = None
    if request_timeout is not None:
        try:
            timeout_ms = max(1, int(float(request_timeout) * 1000))
        except (TypeError, ValueError):
            timeout_ms = None
    http_options = None
    if timeout_ms is not None:
        class _HttpOptions(dict):
            pass
        http_options = _HttpOptions(timeout=timeout_ms)
        http_options.timeout = timeout_ms
        http_options.retry_options = {"attempts": max(1, int(retries or 1))}
    client = genai.Client(api_key=api_key, http_options=http_options)
    thinking_config = None
    if normalized_thinking_level is not None:
        thinking_config = types.ThinkingConfig(thinking_level=normalized_thinking_level)
    cfg = types.GenerateContentConfig(temperature=0, max_output_tokens=max_output_tokens,
                                     thinking_config=thinking_config)
    last_error = None
    est_tokens = max(1, (est_prompt_tokens or 1) + max_output_tokens)
    for attempt in range(1, retries + 1):
        if quota_limiter is not None and quota_limits is not None:
            try:
                quota_limiter.acquire(model, est_tokens, quota_limits, api_key=api_key)
            except Exception as e:  # noqa: BLE001
                if "DailyQuotaExhausted" in type(e).__name__ or "daily" in str(e).lower():
                    # Local quota exhaustion is already recorded by acquire().
                    raise
                raise
        try:
            t0 = time.perf_counter()
            resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            usage = getattr(resp, "usage_metadata", None)
            prompt_tokens = getattr(usage, "prompt_token_count", None) if usage else None
            completion_tokens = getattr(usage, "candidates_token_count", None) if usage else None
            total_tokens = getattr(usage, "total_token_count", None) if usage else None
            thought_tokens = getattr(usage, "thoughts_token_count", None) if usage else None
            finish_reason = None
            candidates = getattr(resp, "candidates", None) or []
            thought_text = None
            final_text = None
            if candidates:
                finish_reason = getattr(candidates[0], "finish_reason", None)
                if finish_reason is not None:
                    finish_reason = str(finish_reason)
                content = getattr(candidates[0], "content", None)
                parts = getattr(content, "parts", None) or []
                final_parts = []
                thought_parts = []
                for part in parts:
                    part_text = getattr(part, "text", None)
                    if not part_text:
                        continue
                    if getattr(part, "thought", False):
                        thought_parts.append(part_text)
                    else:
                        final_parts.append(part_text)
                if final_parts:
                    final_text = "".join(final_parts)
                if thought_parts:
                    thought_text = "".join(thought_parts)
            if final_text is None:
                final_text = getattr(resp, "text", None)
            text = final_text or ""
            raw_text = final_text
            empty = raw_text is None or not str(raw_text).strip()
            return {
                "answer": text,
                "latency_ms": latency_ms,
                "token_usage": {
                    "prompt": prompt_tokens,
                    "completion": completion_tokens,
                    "total": total_tokens,
                    "thinking": thought_tokens,
                },
                "status": "empty" if empty else "success",
                "error": "empty model response" if empty else None,
                "attempt": attempt,
                "finish_reason": finish_reason,
                "thought_text": thought_text,
                "thinking_tokens": thought_tokens,
                "thinking_level": thinking_level,
            }
        except Exception as e:  # noqa: BLE001
            last_error = str(e)
            msg = str(e).lower()
            if "401" in msg or "unauthorized" in msg or "api key" in msg:
                raise
            if is_daily_quota_error(msg):
                if quota_limiter is not None:
                    try:
                        quota_limiter.mark_provider_daily_exhausted(model, api_key=api_key)
                    except Exception:
                        quota_limiter.mark_daily_exhausted(model, api_key=api_key, provider_daily=True)
                raise RuntimeError(f"daily quota exhausted: {last_error}")
            if attempt < retries:
                time.sleep(2 ** (attempt - 1))
    return {
        "answer": None,
        "latency_ms": None,
        "token_usage": {"prompt": None, "completion": None, "total": None},
        "status": "error",
        "error": last_error,
        "attempt": retries,
        "finish_reason": None,
    }


def run_one_provider(provider: str, model: str, prompt: str, max_output_tokens: int, retries: int,
                    quota_limiter=None, quota_limits=None, est_prompt_tokens: int = 0,
                    base_url=None, api_key_env=None, zero_budget: bool = False,
                    track_usage_only: bool = False,
                    verified_free_models=None, temperature: float = 0.0,
                    reasoning_effort: Optional[str] = None,
                    openrouter_upstream_provider: Optional[str] = None,
                    request_timeout: Optional[float] = None,
                    revalidate_cached_provider_quota_once: bool = False) -> dict[str, Any]:
    import provider_adapter as pa

    provider = (provider or "groq").strip().lower()
    if base_url is None and provider == "groq":
        base_url = "https://api.groq.com/openai/v1"
    if base_url is None and provider == "openrouter":
        base_url = "https://openrouter.ai/api/v1"
    if base_url is None and provider == "cloudflare":
        account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID")
        if account_id:
            base_url = "https://api.cloudflare.com/client/v4/accounts/%s/ai/v1" % account_id.strip()
    if base_url is None and provider == "vercel":
        base_url = "https://ai-gateway.vercel.sh/v1"
    if base_url is None and provider == "nvidia":
        base_url = "https://integrate.api.nvidia.com/v1"
    if provider == "ollama":
        if base_url is None:
            base_url = "http://127.0.0.1:11434/v1"
        elif not str(base_url).rstrip("/").endswith("/v1"):
            base_url = str(base_url).rstrip("/") + "/v1"

    verified = verified_free_models
    adapter_extra = {}
    if provider == "openrouter":
        upstream = str(openrouter_upstream_provider or "").strip() or None
        if upstream is not None:
            # Zero-budget: allow fallback between verified free-tier upstream providers
            # (Meta, Google Vertex) when the specified provider is rate-limited.
            # Without zero-budget, preserve existing behavior (no fallback to paid models).
            allow_fb = True if zero_budget else False
            routing = {
                "only": [upstream],
                "allow_fallbacks": allow_fb,
            }
            if zero_budget:
                # Zero-price enforcement for explicit free upstream routing.
                routing["max_price"] = {"prompt": 0, "completion": 0}
            adapter_extra["provider"] = routing
        else:
            prov_cfg = {"allow_fallbacks": True}
            if zero_budget:
                prov_cfg["max_price"] = {"prompt": 0, "completion": 0}
            adapter_extra["provider"] = prov_cfg
    if zero_budget and verified is None:
        if provider == "groq":
            verified = ({"provider": "groq", "base_url": "https://api.groq.com/openai/v1",
                        "models": [model]},)
        elif provider == "cloudflare":
            verified = ({"provider": "cloudflare", "base_url": base_url,
                        "models": [model]},)
        else:
            verified = ({"provider": provider, "base_url": base_url, "models": [model]},)

    adapter = pa.create_adapter(
        provider,
        model=model,
        base_url=base_url,
        api_key_env=api_key_env,
        temperature=temperature,
        reasoning_effort=reasoning_effort,
        max_output_tokens=max_output_tokens,
        retries=retries,
        zero_budget=zero_budget,
        track_usage_only=track_usage_only,
        verified_free_models=verified,
        quota_limiter=quota_limiter,
        quota_limits=quota_limits,
        price_input_per_1m=0.0,
        price_output_per_1m=0.0,
        budget_usd=0.0 if zero_budget else None,
        budget_tokens=None,
        extra=adapter_extra,
        sleep=lambda x: None,
        timeout_seconds=request_timeout if request_timeout is not None else 60.0,
        revalidate_cached_provider_quota_once=bool(revalidate_cached_provider_quota_once),
    )
    # Override pricing for Vercel paid models.
    if provider == "vercel":
        vprices = pa.VERCEL_MODEL_PRICES.get(model, {"input": 0.30, "output": 2.50})
        adapter.config.price_input_per_1m = vprices["input"]
        adapter.config.price_output_per_1m = vprices["output"]
        if adapter.config.budget_usd is None:
            adapter.config.budget_usd = None
    result = adapter.generate(prompt, est_prompt_tokens=est_prompt_tokens, include_raw=True)
    if provider == "openrouter" and openrouter_upstream_provider:
        requested = str(openrouter_upstream_provider).strip().lower()
        actual = result.get("inference_provider") or result.get("actual_upstream_provider")
        if actual is not None and str(actual).strip().lower() != requested:
            raise ValueError(
                "unexpected upstream provider: requested=%s actual=%s"
                % (openrouter_upstream_provider, actual)
            )
    return {
        "provider": result.get("provider", provider),
        "protocol": result.get("protocol"),
        "model_id": result.get("model_id", model),
        "answer": result.get("answer"),
        "latency_ms": result.get("latency_ms"),
        "token_usage": result.get("token_usage", {"prompt": None, "completion": None, "total": None}),
        "status": result.get("status", "error"),
        "error": result.get("error"),
        "attempt": result.get("attempt", 1),
        "finish_reason": result.get("finish_reason"),
        "http_status": result.get("http_status"),
        "request_id": result.get("request_id"),
        "base_url": result.get("base_url", base_url),
        "reasoning_effort": result.get("reasoning_effort", reasoning_effort),
        "returned_model_id": result.get("returned_model_id"),
        "inference_provider": result.get("inference_provider"),
        "requested_upstream_provider": result.get("requested_upstream_provider", openrouter_upstream_provider if provider == "openrouter" else None),
        "actual_upstream_provider": result.get("actual_upstream_provider", result.get("inference_provider")),
        "reported_cost_usd": result.get("reported_cost_usd"),
    }


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Run a model over the CBSE-Bench benchmark.")
    p.add_argument("--provider", default=os.getenv("MODEL_PROVIDER", "gemini"),
                   help="Model provider: gemini, groq, or cloudflare")
    p.add_argument("--model", default=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    p.add_argument("--base-url", default=None, help="Override provider base URL (must match provider)")
    p.add_argument("--api-key-env", default=None, help="Environment variable holding the API key")
    p.add_argument("--benchmark", default="data/benchmark/v1/benchmark.jsonl")
    p.add_argument("--out-dir", default=None)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--pilot", type=int, default=None)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--mock", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--resume", action="store_true")
    # Optional cross-run-aware resume: skip questions already successful in
    # verified canonical/recovery/approved diagnostic runs for the same model.
    for _flag in ("--cross-run-resume", "--cross-run-aware-resume",
                  "--cross-run-aware", "--resume-cross-run",
                  "--cross-run-resume-mode"):
        p.add_argument(_flag, dest="cross_run_resume", action="store_true",
                       help="Skip questions already successfully answered in verified canonical, "
                            "recovery or approved diagnostic runs for this model")
    p.add_argument("--migrate-from", default=None,
                   help="Initial run directory to merge into this expanded run before resuming")
    p.add_argument("--allow-unmigrated", action="store_true",
                   help="Allow expanded-run generation without initial-answer migration")
    for _flag in ("--allow-upstream-route-migration",
                  "--allow-upstream-provider-change",
                  "--allow-openrouter-upstream-provider-change",
                  "--migrate-upstream-provider",
                  "--allow-upstream-route-change",
                  "--authorize-upstream-route-migration"):
        p.add_argument(_flag, dest="allow_upstream_route_migration", action="store_true",
                       help="Explicitly authorize migration that changes only the OpenRouter upstream provider route")
    p.add_argument("--include-heldout", action="store_true",
                   help="Include 2026 held-out questions in generation (default: excluded)")
    p.add_argument("--retry-failed", action="store_true",
                   help="Retry only questions whose stored answer status is not success")
    p.add_argument("--retry-truncated", action="store_true",
                   help="Retry only successful answers that were truncated (finish_reason=length)")
    p.add_argument("--force", action="store_true")
    p.add_argument("--max-retries", type=int, default=3)
    p.add_argument("--max-output-tokens", type=int, default=1024)
    p.add_argument("--sleep", type=float, default=1.0)
    p.add_argument("--request-timeout", type=float, default=None,
                   help="Per-request timeout in seconds (provider default when omitted)")
    p.add_argument("--budget-usd", type=float, default=None)
    p.add_argument("--budget-tokens", type=int, default=None)
    p.add_argument("--allow-budgeted-api", action="store_true", help="authorize paid Vercel budget")
    p.add_argument("--max-budget-usd", type=float, default=None, help="cumulative Vercel budget limit (USD)")
    p.add_argument("--task-budget-usd", type=float, default=None, help="optional task sub-limit (USD)")
    p.add_argument("--budget-file", default=os.getenv("CBSE_EXTRACTION_BUDGET_FILE", "data/extraction_budget.json"))
    p.add_argument("--price-input-per-1m", type=float, default=None)
    p.add_argument("--price-output-per-1m", type=float, default=None)
    p.add_argument("--verify-hash", action="store_true", default=True)
    p.add_argument("--zero-budget", action="store_true",
                   help="Use only verified free-tier models for the selected provider and enforce project quotas")
    p.add_argument("--track-usage-only", action="store_true",
                   help="Disable local quota enforcement; track actual usage and rely on provider limits")
    p.add_argument("--confirm-free-tier", action="store_true",
                   help="Explicit confirmation that the Google project is free tier with billing disabled")
    p.add_argument("--confirm-workers-free", action="store_true",
                   help="Explicit confirmation that the Cloudflare account is on the Workers Free plan "
                        "(Workers AI free daily neuron allocation only)")
    p.add_argument("--rpm", type=int, default=None, help="Requests per minute quota for --zero-budget")
    p.add_argument("--tpm", type=int, default=None, help="Input tokens per minute quota for --zero-budget")
    p.add_argument("--rpd", type=int, default=None, help="Requests per day quota for --zero-budget")
    p.add_argument("--tpd", type=int, default=None, help="Tokens per day quota for --zero-budget")
    p.add_argument("--temperature", type=float, default=0.0, help="Generation temperature")
    p.add_argument("--reasoning-effort", dest="reasoning_effort",
                   choices=["none", "minimal", "low", "medium", "high", "xhigh", "max"],
                   default=None, help="Optional reasoning effort for supported providers")
    p.add_argument("--thinking-level", dest="thinking_level", choices=["minimal", "low", "medium", "high"],
                   default=None, help="Optional Gemini thinking level (minimal disables thinking for Gemma 4)")
    p.add_argument("--concurrency", type=int, default=1, help="Number of concurrent requests (for local/Ollama runs)")
    p.add_argument("--openrouter-upstream-provider", dest="openrouter_upstream_provider",
                   default=None, help="Explicit OpenRouter upstream provider to route to (e.g. meta)")
    p.add_argument("--quota-state", default="data/quota_state.json", help="Persistent quota state file")
    p.add_argument("--quota-project", default=None, help="Google Cloud project id for quota tracking")
    # Optional automatic rate-limit recovery mode (opt-in).
    for _flag in ("--auto-rate-limit-recovery", "--rate-limit-recovery",
                  "--auto-recover-rate-limits", "--recover-rate-limits",
                  "--rate-limit-recovery-mode", "--auto-recovery"):
        p.add_argument(_flag, dest="auto_rate_limit_recovery", action="store_true",
                       help="Automatically wait and retry on temporary/quotad rate limits (opt-in)")
    p.add_argument("--recovery-max-attempts", type=int, default=0,
                   help="Max recovery retries per question (0 = unlimited up to internal cap)")
    p.add_argument("--recovery-backoff-base", type=float, default=2.0,
                   help="Base seconds for exponential backoff")
    p.add_argument("--recovery-backoff-cap", type=float, default=60.0,
                   help="Cap seconds for temporary rate-limit backoff")
    p.add_argument("--recovery-jitter", type=float, default=0.5,
                   help="Jitter fraction for backoff")
    p.add_argument("--revalidate-cached-provider-quota-once", action="store_true",
                   help="Operator-controlled: allow one real preflight request to revalidate a cached provider daily-quota block for the explicitly selected free-tier account (disabled by default)")
    return p.parse_args(argv)


import random as _random


def _recovery_status_path(out_dir):
    return Path(out_dir) / "rate_limit_recovery.json"


def _write_recovery_status(out_dir, payload):
    try:
        _recovery_status_path(out_dir).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass
    # Also mirror to a global monitor file.
    try:
        Path("data").mkdir(parents=True, exist_ok=True)
        (Path("data") / "rate_limit_recovery.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass


def _clear_recovery_status(out_dir):
    for p in (_recovery_status_path(out_dir), Path("data") / "rate_limit_recovery.json"):
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass


def _parse_retry_delay_from_text(text):
    """Extract a Retry-After / reset delay (seconds) from an error message."""
    try:
        import provider_adapter as pa
        return pa.parse_retry_delay(text)
    except Exception:
        pass
    # Fallback minimal parser.
    t = str(text or "")
    m = re.search(r"retry[-_ ]?after[^0-9]*(\d+(?:\.\d+)?)", t, re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            pass
    return None


def _daily_reset_seconds(provider=None):
    """Seconds until the provider's next daily reset.

    Cloudflare resets at midnight UTC.  Google/Gemini retains Pacific Time.
    Providers without a known schedule return None instead of an invented time.
    """
    normalized = str(provider or "").strip().lower()
    if normalized in ("cloudflare", "workers-ai", "workers_ai"):
        tz_name = "UTC"
    elif normalized in ("gemini", "google", "google-gemini", ""):
        tz_name = "America/Los_Angeles"
    else:
        return None
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    now = datetime.now(tz)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    if nxt <= now:
        nxt = (now + timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60.0, (nxt - now).total_seconds())


def recovery_wait_seconds(err_text, http_status, category, attempt, args, retry_after=None, provider=None):
    """Compute wait seconds for a recovery attempt."""
    if retry_after is None:
        retry_after = _parse_retry_delay_from_text(err_text)
    if category == "account_daily_quota":
        delay = _daily_reset_seconds(provider)
        _ra = None
        if retry_after is not None:
            try:
                import provider_adapter as pa
                _ra = pa.parse_retry_delay(retry_after)
            except Exception:
                _ra = None
        if delay is None:
            # Unknown daily reset schedule: never invent a reset time, but still
            # honor a valid provider-supplied Retry-After value.
            if _ra is not None:
                return float(_ra)
            return None
        if _ra is not None:
            delay = max(delay, _ra)
        return float(delay)
    # temporary / upstream / local
    base = float(getattr(args, "recovery_backoff_base", 2.0) or 2.0)
    cap = float(getattr(args, "recovery_backoff_cap", 60.0) or 60.0)
    jitter_frac = float(getattr(args, "recovery_jitter", 0.5) or 0.5)
    exp = min(cap, base * (2 ** max(0, attempt)))
    jitter = _random.uniform(0.0, exp * jitter_frac)
    wait = min(cap, exp + jitter)
    _ra = None
    if retry_after is not None:
        try:
            import provider_adapter as pa
            _ra = pa.parse_retry_delay(retry_after)
        except Exception:
            _ra = None
    if _ra is not None:
        wait = max(wait, _ra)
    # Respect cap except daily (handled above); allow retry_after to exceed cap for temporary? cap it.
    wait = min(wait, max(cap, float(_ra or 0)))
    return max(1.0, wait)


def _is_recoverable_category(category):
    return category in ("account_daily_quota", "upstream_shared_pool", "temporary_rate_limit", "local_quota")


def _is_permanent_error(err_text, http_status, category):
    if _is_recoverable_category(category):
        return False
    # permanent API errors: auth, not found, permission, etc.
    t = str(err_text or "").lower()
    if any(m in t for m in ("401", "403", "404", "unauthorized", "forbidden", "not found", "permission", "invalid api key", "authentication")):
        return True
    if http_status in (401, 403, 404):
        return True
    return category == "other"


def main(argv=None) -> int:
    args = parse_args(argv)
    if getattr(args, "cross_run_resume", False):
        args.allow_unmigrated = True
    import extract_one as eo

    benchmark_path = Path(args.benchmark)
    if not benchmark_path.is_file():
        raise SystemExit(f"benchmark not found: {benchmark_path}")

    provider = (args.provider or "gemini").strip().lower()
    if args.reasoning_effort:
        if provider not in ("groq", "openrouter", "nvidia", "cloudflare", "vercel", "ollama"):
            raise SystemExit("--reasoning-effort is only supported for provider=groq, provider=openrouter, provider=nvidia, provider=cloudflare, provider=vercel, or provider=ollama")
        if provider == "cloudflare" and args.reasoning_effort != "none":
            raise SystemExit("--reasoning-effort for provider=cloudflare supports only 'none'")
        if provider == "groq" and not is_gpt_oss_model(args.model):
            raise SystemExit(
                "--reasoning-effort is only supported for Groq GPT-OSS models "
                "(openai/gpt-oss-20b or openai/gpt-oss-120b)"
            )
    if args.thinking_level:
        if provider != "gemini":
            raise SystemExit("--thinking-level is only supported for provider=gemini")
    if provider == "cloudflare":
        deprecated_on = CLOUDFLARE_DEPRECATED_MODELS.get(args.model)
        if deprecated_on:
            print(
                f"warning: Cloudflare lists {args.model} as deprecated since {deprecated_on}; "
                "it may return HTTP 410 (error 5028)",
                file=sys.stderr,
            )
    benchmark_hash = sha256_file(benchmark_path)
    records = load_benchmark(benchmark_path)
    all_records = list(records)

    # Exclude 2026 held-out questions unless explicitly included.
    excluded_2026 = [r for r in records if is_2026_record(r)]
    if excluded_2026 and not getattr(args, "include_heldout", False):
        print(f"excluding {len(excluded_2026)} 2026 question(s) from this run (use --include-heldout to include)")
        records = [r for r in records if not is_2026_record(r)]
        all_records = [r for r in all_records if not is_2026_record(r)]
    elif excluded_2026:
        print(f"including {len(excluded_2026)} 2026 held-out question(s) (--include-heldout)")

    # Pilot / limit selection.
    pilot = args.pilot is not None
    limit = args.limit
    if pilot:
        limit = args.pilot if limit is None else min(limit, args.pilot)
    if limit is not None:
        ordered = sorted(records, key=lambda r: r.get("id", ""))
        records = ordered[:limit]
    # Scope all downstream recovery/missing/total calculations to the same
    # pilot/limit selection so a small pilot cannot expand to the full benchmark.
    all_records = list(records)

    cross_run_info = None
    cross_run_lock_dir = None
    cross_run_lock_token = None
    if getattr(args, "cross_run_resume", False):
        try:
            import progress_aggregation as _pa
        except Exception as exc:
            raise SystemExit("cross-run resume unavailable: %s" % exc)
        # Eligible IDs for this run (2026 questions are already excluded above).
        eligible_ids = {r.get("id") for r in all_records if r.get("id")}
        try:
            current_config = current_generation_config(args, provider)
            cross_run_info = _pa.cross_run_resume_summary(
                args.model, provider=provider, root=Path("."),
                eligible_ids=eligible_ids, benchmark_hash=benchmark_hash,
                generation_config=current_config,
                allow_route_change=bool(getattr(args, "allow_upstream_route_migration", False)),
            )
        except Exception as exc:
            raise SystemExit("cross-run resume failed: %s" % exc)
        if cross_run_info.get("canonical_active") or cross_run_info.get("recovery_active"):
            raise SystemExit(
                "cross-run resume refused: a canonical or recovery run is active for %s"
                % args.model
            )
        # Model-level lock prevents two overlapping cross-run generations.
        cross_run_lock_dir = Path("data") / "cross_run_locks" / model_slug(args.model)
        try:
            import migration_utils as _mu_lock
            cross_run_lock_token = _mu_lock.acquire_run_lock(
                cross_run_lock_dir, owner="cross_run_resume", timeout_seconds=0.0,
            )
        except Exception as exc:
            raise SystemExit("cross-run resume refused: %s" % exc)
        print("CROSS-RUN RESUME SUMMARY")
        print("model: %s" % args.model)
        print("canonical successes: %d" % cross_run_info["canonical_success"])
        print("canonical_successes: %d" % cross_run_info["canonical_success"])
        print("recovery successes: %d" % cross_run_info["recovery_success"])
        print("recovery_successes: %d" % cross_run_info["recovery_success"])
        print("overlap: %d" % cross_run_info["overlap"])
        print("combined successes: %d" % cross_run_info["combined_success"])
        print("combined_successes: %d" % cross_run_info["combined_success"])
        print("genuinely missing: %d" % cross_run_info["genuinely_missing"])
        print("genuinely_missing: %d" % cross_run_info["genuinely_missing"])
        print("genuinely missing IDs: %s" % cross_run_info["genuinely_missing_ids"])
        print("genuinely_missing_ids: %s" % cross_run_info["genuinely_missing_ids"])

    # Output dir.
    if args.out_dir:
        out_dir = Path(args.out_dir)
    else:
        slug = model_slug(args.model)
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        if args.mock:
            out_dir = Path("data/runs") / "mock" / slug / run_id
        else:
            out_dir = Path("data/runs") / slug / run_id
    answers_path = out_dir / "answers.jsonl"
    checkpoint_path = out_dir / "checkpoint.json"
    manifest_path = out_dir / "run_manifest.json"


    if args.migrate_from:
        try:
            import migration_utils
            migration_utils.safe_merge_runs(
                Path(args.migrate_from), out_dir, Path("."), dry_run=False, force=args.force,
                allow_upstream_route_change=bool(getattr(args, "allow_upstream_route_migration", False)),
                target_upstream_provider=(
                    getattr(args, "openrouter_upstream_provider", None)
                    if getattr(args, "allow_upstream_route_migration", False) else None
                ),
            )
        except Exception as exc:
            raise SystemExit(f"migration failed: {exc}")

    # Prevent accidental expanded-run generation without migration.
    try:
        import migration_utils as _mu
    except Exception:
        _mu = None
    _expanded = _mu is not None and benchmark_hash == getattr(_mu, "V3_HASH", None)
    _migrated = False
    if checkpoint_path.exists():
        try:
            _cp = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            _migrated = bool(_cp.get("migrated_from") or _cp.get("migration_timestamp"))
        except Exception:
            _migrated = False
    if _expanded and not args.migrate_from and not args.allow_unmigrated and not _migrated:
        try:
            _manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
            _migrated = _migrated or bool(_manifest.get("migrated_from"))
        except Exception:
            pass

    _init = None
    if _expanded and not args.migrate_from and not args.allow_unmigrated and _mu is not None:
        _init = _mu.find_compatible_initial_run(Path("."), args.model, provider, None, force=args.force)

    # Migration metadata alone is not sufficient: verify that the compatible
    # initial successful answers are actually persisted in this expanded run.
    _persisted_initial_answers = False
    if _expanded and not args.migrate_from and not args.allow_unmigrated and _init is not None and _mu is not None:
        try:
            _persisted_initial_answers = bool(
                _mu.has_migrated_initial_answers(out_dir, _init, Path("."))
            )
        except Exception:
            _persisted_initial_answers = False

    if _expanded and not args.migrate_from and not args.allow_unmigrated and _init is not None:
        if not _persisted_initial_answers:
            raise SystemExit(
                "expanded run requires initial-answer migration; "
                f"rerun with --migrate-from {_init} or --allow-unmigrated"
            )

    # Resume handling.
    if checkpoint_path.exists():
        checkpoint = load_checkpoint(checkpoint_path)
    else:
        checkpoint = {"completed": [], "cumulative_cost_usd": 0.0, "cumulative_tokens": 0, "benchmark_hash": benchmark_hash}
    if args.track_usage_only and provider != "vercel":
        args.zero_budget = True
    zero_budget = bool(args.zero_budget)
    if provider == "ollama":
        zero_budget = True
        args.track_usage_only = True
    retry_failed = bool(args.retry_failed)
    retry_truncated = bool(args.retry_truncated)
    retry_any = retry_failed or retry_truncated
    manifest_data: dict[str, Any] = {}
    if manifest_path.exists():
        try:
            manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            manifest_data = {}
    # An explicit CLI token budget is authoritative.  Saved manifests/checkpoints
    # are used only for mismatch detection; changing the budget requires --force.
    completed = set(checkpoint.get("completed", []))
    # Reconcile checkpoint completion against persisted answer records.  A
    # question is only complete when an answer record exists for it; stale
    # checkpoint IDs (for example after an interrupted recovery) must not
    # cause missing questions to be skipped.
    if answers_path.exists():
        try:
            _existing_answers = load_answers(answers_path)
        except Exception:
            _existing_answers = []
        _successful_ids = {
            r.get("question_id", r.get("id")) for r in _existing_answers
            if r.get("status") == "success"
        }
        _persisted_ids = {
            r.get("question_id", r.get("id")) for r in _existing_answers
        }
        completed = {qid for qid in completed if qid in _persisted_ids}
        checkpoint["completed"] = sorted(completed)
        if not args.dry_run:
            save_checkpoint(checkpoint_path, checkpoint)
    if checkpoint.get("provider") and checkpoint.get("provider") != provider and not args.force:
        raise SystemExit("provider mismatch with checkpoint; use --force to override")
    if checkpoint.get("model") and checkpoint.get("model") != args.model and not args.force:
        raise SystemExit("model mismatch with checkpoint; use --force to override")
    current_config = current_generation_config(args, provider)
    saved_config = saved_generation_config(checkpoint, manifest_data)
    if saved_config and not args.force:
        mismatches = generation_config_mismatches(saved_config, current_config, provider)
        if mismatches and getattr(args, "allow_upstream_route_migration", False):
            other_mismatches = [
                m for m in mismatches
                if not str(m).startswith("openrouter_upstream_provider:")
            ]
            if not other_mismatches:
                mismatches = []
        if mismatches:
            raise SystemExit(
                "generation configuration mismatch with existing run:\n  "
                + "\n  ".join(mismatches)
                + "\nUse the same flags, a new --out-dir, or --force to override."
            )
    checkpoint["provider"] = provider
    checkpoint["model"] = args.model
    checkpoint["generation_config"] = current_config

    quota_limiter = None
    quota_limits = None
    if zero_budget and not args.track_usage_only and provider != "ollama":
        from quota_limiter import QuotaLimiter
        if provider == "groq":
            api_key = os.getenv(args.api_key_env or "GROQ_API_KEY")
            quota_provider = "groq"
            default_limits = dict(GROQ_FREE_QUOTA_LIMITS)
        elif provider == "openrouter":
            api_key = os.getenv(args.api_key_env or "OPENROUTER_API_KEY")
            quota_provider = "openrouter"
            default_limits = {}
        elif provider == "cloudflare":
            api_key = os.getenv(args.api_key_env or "CLOUDFLARE_API_TOKEN")
            quota_provider = "cloudflare"
            default_limits = {}
        elif provider == "nvidia":
            api_key = os.getenv(args.api_key_env or "NVIDIA_API_KEY")
            quota_provider = "nvidia"
            from quota_limiter import NVIDIA_LIMITS
            default_limits = NVIDIA_LIMITS
        else:
            api_key = os.getenv(args.api_key_env or "GEMINI_API_KEY")
            quota_provider = "gemini"
            default_limits = {}
        project = args.quota_project or "default"
        quota_account = os.getenv("CLOUDFLARE_ACCOUNT_ID") if provider == "cloudflare" else None
        quota_limiter = QuotaLimiter(args.quota_state, provider=quota_provider, project=project, api_key=api_key, account=quota_account)
        quota_limits = {
            "rpm": args.rpm if args.rpm is not None else default_limits.get("rpm"),
            "tpm": args.tpm if args.tpm is not None else default_limits.get("tpm"),
            "rpd": args.rpd if args.rpd is not None else default_limits.get("rpd"),
            "tpd": args.tpd if args.tpd is not None else default_limits.get("tpd"),
        }

        if provider == "nvidia":
            from quota_limiter import nvidia_limits
            quota_limits = nvidia_limits(quota_limits)

    # Hash verification.
    if args.verify_hash and checkpoint.get("benchmark_hash") and checkpoint["benchmark_hash"] != benchmark_hash:
        if not args.force:
            raise SystemExit("benchmark hash mismatch with checkpoint; use --force to override")
    checkpoint["benchmark_hash"] = benchmark_hash

    # Force handling for existing answers.
    if answers_path.exists() and not args.resume and not checkpoint_path.exists() and not args.force:
        raise SystemExit(f"output already exists: {answers_path}; use --resume or --force")

    # Budget / pricing requirements for real runs.
    real_run = not args.mock
    if real_run and not args.dry_run and provider == "cloudflare":
        if not args.base_url and not os.getenv("CLOUDFLARE_ACCOUNT_ID"):
            raise SystemExit("CLOUDFLARE_ACCOUNT_ID is not set")
        token_env = args.api_key_env or "CLOUDFLARE_API_TOKEN"
        if not os.getenv(token_env):
            raise SystemExit(f"{token_env} is not set")
    if real_run and not args.dry_run and provider == "openrouter":
        token_env = args.api_key_env or "OPENROUTER_API_KEY"
        if not os.getenv(token_env):
            raise SystemExit(f"{token_env} is not set")
    if real_run and not args.dry_run and provider == "nvidia":
        token_env = args.api_key_env or "NVIDIA_API_KEY"
        if not os.getenv(token_env):
            raise SystemExit(f"{token_env} is not set")
    if real_run and not args.dry_run and provider == "vercel":
        if not args.allow_budgeted_api:
            raise SystemExit("--allow-budgeted-api is required for Vercel paid runs")
        token_env = args.api_key_env or "AI_GATEWAY_API_KEY"
        if not os.getenv(token_env):
            raise SystemExit(f"{token_env} is not set")
    price_in = args.price_input_per_1m
    price_out = args.price_output_per_1m
    if price_in is None:
        env = os.getenv("GEMINI_PRICE_INPUT_PER_1M")
        if env is not None:
            price_in = float(env)
    if price_out is None:
        env = os.getenv("GEMINI_PRICE_OUTPUT_PER_1M")
        if env is not None:
            price_out = float(env)
    if provider == "vercel":
        if price_in is None:
            price_in = 0.30
        if price_out is None:
            price_out = 2.50
        if args.max_budget_usd is not None:
            args.budget_usd = args.max_budget_usd
        if args.budget_usd is None:
            args.budget_usd = float(os.getenv("CBSE_MAX_EXTRACTION_BUDGET_USD", "4.50"))

    zero_budget = bool(args.zero_budget)
    if provider == "ollama":
        zero_budget = True
        args.track_usage_only = True
    if provider == "vercel":
        zero_budget = False
        args.zero_budget = False
    if getattr(args, "revalidate_cached_provider_quota_once", False):
        if not zero_budget:
            raise SystemExit("--revalidate-cached-provider-quota-once requires --zero-budget")
        if args.mock or args.dry_run:
            raise SystemExit("--revalidate-cached-provider-quota-once is only for a real run (not --mock/--dry-run)")
        if not args.track_usage_only and provider != "cloudflare":
            # Track-usage-only mode is the safest explicit operator path for revalidation.
            # Cloudflare Workers AI free tier is already zero-budget guarded by --confirm-workers-free.
            pass
        if provider == "cloudflare":
            if not args.confirm_workers_free:
                raise SystemExit("--revalidate-cached-provider-quota-once requires --confirm-workers-free")
            if not os.getenv("CLOUDFLARE_ACCOUNT_ID"):
                raise SystemExit("--revalidate-cached-provider-quota-once requires CLOUDFLARE_ACCOUNT_ID for the explicitly selected account")
        else:
            if not args.confirm_free_tier:
                raise SystemExit("--revalidate-cached-provider-quota-once requires --confirm-free-tier")
        # Refuse if this run could be paid/budgeted.
        if args.allow_budgeted_api or args.budget_usd is not None or args.max_budget_usd is not None:
            raise SystemExit("--revalidate-cached-provider-quota-once cannot be used with budgeted/paid options")
    if zero_budget:
        if provider == "cloudflare":
            if not args.confirm_workers_free:
                raise SystemExit("--zero-budget for Cloudflare requires --confirm-workers-free")
        elif provider == "ollama":
            pass
        elif not args.confirm_free_tier:
            raise SystemExit("--zero-budget requires --confirm-free-tier")
        if provider != "ollama":
            free_models = provider_free_tier_models(provider)
            if args.model not in free_models:
                raise SystemExit(f"model not verified as free-tier: {args.model}")
        if real_run and args.mock is False and args.dry_run is False and not args.track_usage_only:
            if provider == "groq":
                # Groq free-tier limits are provider-specific and may be defaulted.
                if quota_limits is None or quota_limits.get("rpm") is None or quota_limits.get("tpm") is None or quota_limits.get("rpd") is None:
                    raise SystemExit("--zero-budget real runs require --rpm, --tpm and --rpd")
            elif provider not in ("cloudflare", "openrouter", "nvidia"):
                if args.rpm is None or args.tpm is None or args.rpd is None:
                    raise SystemExit("--zero-budget real runs require --rpm, --tpm and --rpd")
    if real_run and not zero_budget:
        if args.budget_usd is None:
            raise SystemExit("--budget-usd is required for real API runs")
        if price_in is None or price_out is None:
            raise SystemExit(
                "pricing required for paid runs: set --price-input-per-1m/--price-output-per-1m "
                "or GEMINI_PRICE_INPUT_PER_1M/GEMINI_PRICE_OUTPUT_PER_1M"
            )

    report_total = len(records)

    # Track question IDs that already have a successful persisted answer so a
    # failed retry can never overwrite them.
    _existing_answer_records = load_answers(answers_path) if answers_path.exists() else []
    successful_ids = {
        r.get("question_id", r.get("id"))
        for r in _existing_answer_records
        if r.get("status") == "success"
    }
    truncated_ids = set()

    # Acquire the exclusive run lock before retry cleanup or any output mutation.
    import migration_utils as _mu
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        lock_token = _mu.acquire_run_lock(out_dir, owner="generation")
    except Exception as exc:
        raise SystemExit(f"run directory is locked: {exc}")

    # Retry handling: isolate failed/truncated question IDs and preserve audit logs.
    if retry_failed or retry_truncated:
        if not answers_path.exists() or not checkpoint_path.exists():
            raise SystemExit("--retry-failed/--retry-truncated requires an existing run with answers.jsonl and checkpoint.json")
        current_answers = load_answers(answers_path)
        failed_audit_path = out_dir / "failed_answers_audit.jsonl"
        truncated_audit_path = out_dir / "truncated_answers_audit.jsonl"
        archived_failed = []
        if failed_audit_path.exists():
            try:
                archived_failed = load_answers(failed_audit_path)
            except Exception:
                archived_failed = []
        archived_truncated = []
        if truncated_audit_path.exists():
            try:
                archived_truncated = load_answers(truncated_audit_path)
            except Exception:
                archived_truncated = []
        successful_answers = [r for r in current_answers if r.get("status") == "success"]
        successful_ids = {r.get("question_id", r.get("id")) for r in successful_answers}
        truncated_ids = {r.get("question_id", r.get("id")) for r in truncated_answer_records(current_answers)}
        if args.dry_run:
            failed_ids: set[Any] = set()
            if retry_failed:
                archived_failed_ids = {r.get("question_id", r.get("id")) for r in archived_failed}
                failed_ids |= {bid for bid in (r.get("id") for r in all_records)
                              if bid not in successful_ids or bid in archived_failed_ids}
                failed_ids = {qid for qid in failed_ids if qid not in successful_ids}
            if retry_truncated:
                failed_ids |= truncated_ids
        else:
            failed_ids = set()
            if retry_failed:
                original_failed = failed_answer_records(current_answers)
                # Preserve all prior audit records and append distinct failure
                # attempts; do not collapse multiple attempts for one question ID.
                existing_audit = load_answers(failed_audit_path) if failed_audit_path.exists() else []
                merged_audit = list(existing_audit)
                for rec in original_failed:
                    rec_key = json.dumps(rec, sort_keys=True, default=str)
                    if not any(json.dumps(old, sort_keys=True, default=str) == rec_key for old in merged_audit):
                        merged_audit.append(rec)
                if merged_audit:
                    write_answers(failed_audit_path, merged_audit)
                archived_failed = merged_audit
                archived_failed_ids = {
                    r.get("question_id", r.get("id")) for r in archived_failed
                }
                failed_ids |= {bid for bid in (r.get("id") for r in all_records)
                              if bid not in successful_ids
                              or bid in archived_failed_ids}
                failed_ids = {qid for qid in failed_ids if qid not in successful_ids}
            if retry_truncated:
                original_truncated = truncated_answer_records(current_answers)
                if original_truncated and not truncated_audit_path.exists():
                    write_answers(truncated_audit_path, original_truncated)
                failed_ids |= truncated_ids
            # Preserve successful non-truncated answers; remove only the records
            # that are being retried so original audit records remain intact.
            def _keep_for_retry(record: dict[str, Any]) -> bool:
                if retry_failed and record.get("status") != "success":
                    return False
                if retry_truncated and is_truncated_answer(record):
                    return False
                return True
            cleaned_answers = [r for r in current_answers if _keep_for_retry(r)]
            cleaned_answers = deduplicate_answers(cleaned_answers)
            write_answers(answers_path, cleaned_answers)
            # Reconcile checkpoint completed set immediately after retry cleanup.
            surviving_ids = {r.get("question_id", r.get("id")) for r in cleaned_answers}
            completed = set(surviving_ids)
            checkpoint["completed"] = sorted(completed)
            save_checkpoint(checkpoint_path, checkpoint)
        records = [r for r in all_records if r.get("id") in failed_ids]

    if cross_run_info is not None:
        pending_external = set(cross_run_info.get("genuinely_missing_ids") or [])
        records = [r for r in records if r.get("id") in pending_external]
        all_records = [r for r in all_records if r.get("id") in pending_external]

    # Dry-run: show prompt for first pending record.
    if args.dry_run:
        if retry_failed or retry_truncated:
            pending = list(records)
        else:
            pending = [r for r in records if r.get("id") not in completed]
        if not pending:
            print("no pending questions")
            try:
                _mu.release_run_lock(out_dir, lock_token)
            except Exception:
                pass
            return 0
        rec = pending[0]
        prompt = build_prompt(rec)
        print("=== DRY RUN PROMPT ===")
        print(prompt)
        print("=== END ===")
        print(f"estimated prompt tokens: {estimate_tokens(prompt)}")
        if real_run and price_in is not None and price_out is not None:
            est = (estimate_tokens(prompt) / 1e6) * price_in + (args.max_output_tokens / 1e6) * price_out
            print(f"estimated cost for this request: ${est:.6f}")
        elif real_run and zero_budget:
            print("estimated cost for this request: $0.000000 (zero-budget free tier)")
        try:
            _mu.release_run_lock(out_dir, lock_token)
        except Exception:
            pass
        return 0

    # Mock mode doesn't need API key.
    cumulative_cost = float(checkpoint.get("cumulative_cost_usd", 0.0))
    cumulative_tokens = int(checkpoint.get("cumulative_tokens", 0))
    usage_totals = normalize_usage_totals(checkpoint.get("usage_totals"))

    # Open answers file in append mode.
    import migration_utils as _mu
    out_dir.mkdir(parents=True, exist_ok=True)
    fh = answers_path.open("a", encoding="utf-8")

    run_manifest = {
        "provider": provider,
        "model": args.model,
        "base_url": args.base_url,
        "api_key_env": args.api_key_env,
        "mock": args.mock,
        "pilot": pilot,
        "limit": limit,
        "benchmark": str(benchmark_path),
        "benchmark_hash": benchmark_hash,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "max_output_tokens": args.max_output_tokens,
        "max_retries": args.max_retries,
        "temperature": args.temperature,
        "reasoning_effort": args.reasoning_effort,
        "thinking_level": args.thinking_level,
        "generation_config": current_config,
        "zero_budget": zero_budget,
        "track_usage_only": bool(args.track_usage_only),
        "cross_run_resume": bool(getattr(args, "cross_run_resume", False)),
        "quota_limits": quota_limits,
        "rejection_source": None,
        "quota_scope": None,
        "quota_date": None,
        "provider_error_code": None,
        "provider_error_message": None,
        "http_request_attempted": None,
        "next_retry_at": None,
    }

    def _derive_quota_rejection_source(reason=None, err_text=None, exc=None):
        src = getattr(exc, "source", None) if exc is not None else None
        if src in ("local", "local_cache", "provider"):
            return src
        if reason == "local_quota":
            return "local"
        if reason == "cached_provider_quota":
            return "local_cache"
        if quota_limiter is not None:
            try:
                # Only treat provider_daily_exhausted as provider-confirmed when there is
                # evidence of an actual provider response; otherwise it's a cached local block.
                if quota_limiter.is_provider_daily_exhausted(args.model):
                    if getattr(exc, "http_request_attempted", None) is True:
                        return "provider"
                    return "local_cache"
                if quota_limiter.is_daily_exhausted(args.model):
                    return "local"
            except Exception:
                pass
        if err_text and "cached provider daily quota" in str(err_text).lower():
            return "local_cache"
        if err_text and "local quota" in str(err_text).lower():
            return "local"
        return "provider"

    def _record_quota_rejection(source=None, err_text=None, http_status=None, next_retry=None, exc=None):
        if source not in ("local", "local_cache", "provider"):
            source = _derive_quota_rejection_source(err_text=err_text, exc=exc)
        try:
            code = getattr(exc, "provider_error_code", None) if exc is not None else None
            if code is None:
                import re as _re
                if err_text:
                    _m = _re.search(r'"code"\s*:\s*(\d+)', str(err_text))
                    if _m:
                        code = _m.group(1)
                    if code is None:
                        for _m in _re.finditer(r"\b(\d{4,5})\b", str(err_text)):
                            code = _m.group(1)
                            break
            if code is None and http_status is not None:
                code = str(http_status)
            attempted = getattr(exc, "http_request_attempted", None) if exc is not None else None
            if attempted is None:
                # Only real HTTP response/status means a request was attempted.
                attempted = bool(http_status is not None)
            scope = getattr(exc, "quota_scope", None) if exc is not None else None
            qdate = getattr(exc, "quota_date", None) if exc is not None else None
            if quota_limiter is not None:
                try:
                    if scope is None:
                        scope = quota_limiter.quota_scope(args.model)
                except Exception:
                    pass
                try:
                    if qdate is None:
                        qdate = quota_limiter.snapshot(args.model).get("date")
                except Exception:
                    pass
            if scope is None and provider == "cloudflare":
                acct = os.getenv("CLOUDFLARE_ACCOUNT_ID")
                if acct:
                    from quota_limiter import mask_scope as _ms
                    scope = _ms("cloudflare::default::cloudflare::" + str(acct))
            if qdate is None:
                try:
                    from quota_limiter import _today_for_provider as _tfp
                    qdate = _tfp(provider)
                except Exception:
                    qdate = None
            msg = err_text
            if msg is None and exc is not None:
                msg = getattr(exc, "provider_error_message", None) or str(exc)
            msg = "" if msg is None else str(msg)
            token = os.getenv(args.api_key_env) if args.api_key_env else None
            if token:
                msg = msg.replace(token, "[REDACTED]")
            run_manifest["rejection_source"] = source
            run_manifest["quota_scope"] = scope
            run_manifest["quota_date"] = qdate
            run_manifest["provider_error_message"] = msg or None
            if source in ("local", "local_cache"):
                run_manifest["provider_error_code"] = code if source == "local_cache" else None
                run_manifest["http_request_attempted"] = bool(attempted) if source == "local_cache" else False
                # Preserve original evidence for cached blocks.
                ev = getattr(exc, "cached_evidence", None) if exc is not None else None
                if isinstance(ev, dict):
                    prev = run_manifest.get("cached_quota_evidence")
                    if not isinstance(prev, dict):
                        prev = {}
                    merged = dict(ev)
                    merged.update({k: v for k, v in prev.items() if v is not None})
                    run_manifest["cached_quota_evidence"] = merged
            else:
                run_manifest["provider_error_code"] = code
                run_manifest["http_request_attempted"] = bool(attempted)
            if next_retry is None:
                _sr = None
                try:
                    _sr = stopped_reason
                except Exception:
                    _sr = None
                is_daily = (_sr == "daily_quota_exhausted") or ("daily quota" in str(err_text or msg or "").lower()) or (reason_for_next_retry(source, err_text, exc) == "daily")
                # Only set UTC-midnight reset when we have a confirmed provider daily-quota rejection.
                if is_daily and source == "provider" and bool(attempted):
                    dsec = _daily_reset_seconds(provider)
                    if dsec is not None:
                        next_retry = datetime.fromtimestamp(
                            datetime.now(timezone.utc).timestamp() + dsec,
                            timezone.utc,
                        ).isoformat()
                    else:
                        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
                        _n = (_dt.now(_tz.utc).date() + _td(days=1))
                        next_retry = _dt(_n.year, _n.month, _n.day, tzinfo=_tz.utc).isoformat()
            run_manifest["next_retry_at"] = next_retry
        except Exception:
            pass

    def reason_for_next_retry(source, err_text, exc):
        msg = str(err_text or getattr(exc, "provider_error_message", "") or "").lower()
        if "daily quota" in msg or "daily" in msg and "quota" in msg:
            return "daily"
        return None
    if provider == "cloudflare":
        run_manifest["neuron_rates"] = CLOUDFLARE_NEURON_RATES

    stopped_reason = None
    processed = 0
    consecutive_failures = 0
    MAX_CONSECUTIVE_FAILURES = 5
    concurrency = max(1, int(getattr(args, "concurrency", 1) or 1))
    try:
        if concurrency > 1 and not args.mock and provider == "ollama":
            import threading
            from concurrent.futures import ThreadPoolExecutor, as_completed

            pending_recs = []
            for rec in records:
                qid = rec.get("id")
                _allow_retry_truncated = retry_truncated and qid in truncated_ids
                if qid in successful_ids and not _allow_retry_truncated:
                    completed.add(qid)
                    continue
                if qid in completed and not retry_any:
                    continue
                pending_recs.append(rec)

            _write_lock = threading.Lock()

            def _run_concurrent_item(rec):
                qid = rec.get("id")
                prompt = build_prompt(rec)
                est_prompt_tokens = estimate_tokens(prompt)
                r = run_one_provider(
                    provider, args.model, prompt, args.max_output_tokens, args.max_retries,
                    quota_limiter=None, quota_limits=None,
                    est_prompt_tokens=est_prompt_tokens, base_url=args.base_url,
                    api_key_env=args.api_key_env, zero_budget=True,
                    track_usage_only=True,
                    temperature=args.temperature,
                    reasoning_effort=args.reasoning_effort,
                    request_timeout=getattr(args, "request_timeout", None),
                )
                return qid, prompt, r

            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                futs = [pool.submit(_run_concurrent_item, rec) for rec in pending_recs]
                for fut in as_completed(futs):
                    qid, prompt, r = fut.result()
                    result = {
                        "question_id": qid,
                        "model_id": args.model,
                        "requested_model_id": args.model,
                        "returned_model_id": r.get("returned_model_id") if isinstance(r, dict) else None,
                        "inference_provider": "ollama",
                        "requested_upstream_provider": None,
                        "actual_upstream_provider": "ollama",
                        "model_revision": None,
                        "reported_cost_usd": 0.0,
                        "run_id": out_dir.name,
                        "answer": r["answer"],
                        "latency_ms": r["latency_ms"],
                        "token_usage": r["token_usage"],
                        "status": r["status"],
                        "error": r["error"],
                        "attempt": r["attempt"],
                        "finish_reason": r.get("finish_reason") if isinstance(r, dict) else None,
                        "reasoning_effort": r.get("reasoning_effort", args.reasoning_effort) if isinstance(r, dict) else args.reasoning_effort,
                        "thinking_level": r.get("thinking_level", args.thinking_level) if isinstance(r, dict) else args.thinking_level,
                        "thinking_tokens": r.get("thinking_tokens") if isinstance(r, dict) else None,
                        "http_status": r.get("http_status") if isinstance(r, dict) else None,
                        "request_id": r.get("request_id") if isinstance(r, dict) else None,
                        "base_url": r.get("base_url") if isinstance(r, dict) else None,
                        "provider": "ollama",
                        "mock": False,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "model_config": {
                            "provider": provider,
                            "temperature": args.temperature,
                            "max_output_tokens": args.max_output_tokens,
                            "base_url": args.base_url,
                            "reasoning_effort": args.reasoning_effort,
                            "thinking_level": args.thinking_level,
                            "concurrency": concurrency,
                        },
                    }
                    with _write_lock:
                        tu = result.get("token_usage") or {}
                        cumulative_tokens += (tu.get("total") or ((tu.get("prompt") or 0) + (tu.get("completion") or 0)))
                        fh.write(json.dumps(result, ensure_ascii=False) + "\n")
                        fh.flush()
                        if result.get("status") == "success":
                            successful_ids.add(qid)
                            consecutive_failures = 0
                        else:
                            consecutive_failures += 1
                        completed.add(qid)
                        processed += 1
                        checkpoint["completed"] = sorted(completed)
                        checkpoint["cumulative_cost_usd"] = cumulative_cost
                        checkpoint["cumulative_tokens"] = cumulative_tokens
                        checkpoint["benchmark_hash"] = benchmark_hash
                        checkpoint["updated_at"] = datetime.now(timezone.utc).isoformat()
                        save_checkpoint(checkpoint_path, checkpoint)
            records = []
        for rec in records:
            qid = rec.get("id")
            _allow_retry_truncated = retry_truncated and qid in truncated_ids
            if qid in successful_ids and not _allow_retry_truncated:
                completed.add(qid)
                continue
            if qid in completed and not retry_any:
                continue
            prompt = build_prompt(rec)

            # Budget check before request (paid runs only).
            if real_run and not zero_budget:
                est_prompt_tokens = estimate_tokens(prompt)
                # Conservative: account for all retries and output/thinking token cap.
                retry_factor = max(1, args.max_retries)
                est_cost = retry_factor * ((est_prompt_tokens / 1e6) * price_in + (args.max_output_tokens / 1e6) * price_out)
                if cumulative_cost + est_cost > args.budget_usd:
                    stopped_reason = "budget_exceeded"
                    break
                if args.budget_tokens is not None and cumulative_tokens + retry_factor * (est_prompt_tokens + args.max_output_tokens) > args.budget_tokens:
                    stopped_reason = "token_budget_exceeded"
                    break
                if provider == "vercel":
                    try:
                        eo.reserve_extraction_budget(est_cost, max_usd=args.budget_usd,
                                                    path=args.budget_file, task="answer_generation",
                                                    task_budget_usd=getattr(args, "task_budget_usd", None))
                    except Exception:
                        stopped_reason = "budget_exceeded"
                        break

            if args.mock:
                ans_text = mock_answer(rec)
                latency_ms = 50
                pt = estimate_tokens(prompt)
                ct = estimate_tokens(ans_text)
                result = {
                    "question_id": qid,
                    "model_id": args.model,
                    "requested_model_id": args.model,
                    "returned_model_id": args.model,
                    "inference_provider": provider if provider == "openrouter" else None,
                    "requested_upstream_provider": getattr(args, "openrouter_upstream_provider", None) if provider == "openrouter" else None,
                    "actual_upstream_provider": provider if provider == "openrouter" else None,
                    "model_revision": None,
                    "reported_cost_usd": 0.0 if zero_budget else None,
                    "run_id": out_dir.name,
                    "answer": ans_text,
                    "latency_ms": latency_ms,
                    "token_usage": {"prompt": pt, "completion": ct, "total": pt + ct},
                    "status": "success",
                    "error": None,
                    "attempt": 1,
                    "mock": True,
                    "provider": provider,
                    "finish_reason": None,
                    "reasoning_effort": args.reasoning_effort,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model_config": {
                        "provider": provider,
                        "temperature": args.temperature,
                        "max_output_tokens": args.max_output_tokens,
                        "base_url": args.base_url,
                        "reasoning_effort": args.reasoning_effort,
                        "thinking_level": args.thinking_level,
                    },
                }
            else:
                est_prompt_tokens = estimate_tokens(prompt)
                auto_recovery = bool(getattr(args, "auto_rate_limit_recovery", False))
                max_attempts = int(getattr(args, "recovery_max_attempts", 0) or 0)
                if max_attempts <= 0:
                    max_attempts = 1000
                recovery_attempts = 0
                # Keep response and provenance scoped to this question only.
                r = None
                while True:
                    try:
                        if provider == "gemini":
                            r = run_one_real(args.model, prompt, args.max_output_tokens, args.max_retries,
                                             quota_limiter=quota_limiter, quota_limits=quota_limits,
                                             est_prompt_tokens=est_prompt_tokens,
                                             thinking_level=args.thinking_level,
                                             request_timeout=getattr(args, "request_timeout", None))
                        else:
                            r = run_one_provider(
                                provider, args.model, prompt, args.max_output_tokens, args.max_retries,
                                quota_limiter=quota_limiter, quota_limits=quota_limits,
                                est_prompt_tokens=est_prompt_tokens, base_url=args.base_url,
                                api_key_env=args.api_key_env, zero_budget=zero_budget,
                                track_usage_only=args.track_usage_only,
                                temperature=args.temperature,
                                reasoning_effort=args.reasoning_effort,
                                openrouter_upstream_provider=getattr(args, "openrouter_upstream_provider", None),
                                request_timeout=getattr(args, "request_timeout", None),
                                revalidate_cached_provider_quota_once=bool(getattr(args, "revalidate_cached_provider_quota_once", False)),
                            )
                    except Exception as e:  # noqa: BLE001
                        _status = getattr(e, "status", None) or getattr(e, "code", None) or getattr(e, "http_status", None)
                        _reason = classify_generation_error(str(e), _status)
                        _retry_after = getattr(e, "retry_after", None)
                        _cached = (type(e).__name__ == "CachedProviderQuotaExhausted") or (getattr(e, "source", None) == "local_cache")
                        if _cached:
                            _reason = "cached_provider_quota"
                        if auto_recovery and _is_recoverable_category(_reason) and not _is_permanent_error(str(e), _status, _reason) and not _cached:
                            recovery_attempts += 1
                            if recovery_attempts > max_attempts:
                                if zero_budget:
                                    if _reason == "account_daily_quota":
                                        stopped_reason = "daily_quota_exhausted"
                                    elif _reason == "local_quota":
                                        stopped_reason = "local_quota_exhausted"
                                    else:
                                        stopped_reason = "upstream_rate_limited"
                                    if stopped_reason in ("daily_quota_exhausted", "local_quota_exhausted"):
                                        _record_quota_rejection(None, err_text=str(e), http_status=_status, exc=e)
                                    break
                                raise
                            wait = recovery_wait_seconds(str(e), _status, _reason, recovery_attempts - 1, args, _retry_after, provider=provider)
                            if wait is None:
                                stopped_reason = "daily_quota_exhausted" if _reason == "account_daily_quota" else "upstream_rate_limited"
                                if stopped_reason == "daily_quota_exhausted":
                                    _record_quota_rejection(None, err_text=str(e), http_status=_status, exc=e)
                                _clear_recovery_status(out_dir)
                                break
                            cap = float(getattr(args, "recovery_backoff_cap", 60.0) or 60.0)
                            if _reason != "account_daily_quota" and wait > cap + 1e-9:
                                stopped_reason = "upstream_rate_limited"
                                _clear_recovery_status(out_dir)
                                break
                            nxt = datetime.now(timezone.utc).timestamp() + wait
                            _write_recovery_status(out_dir, {
                                "model": args.model,
                                "provider": provider,
                                "pause_reason": _reason,
                                "next_retry_time": datetime.fromtimestamp(nxt, timezone.utc).isoformat(),
                                "wait_seconds": wait,
                                "status": "paused",
                                "updated_at": datetime.now(timezone.utc).isoformat(),
                            })
                            print(f"[rate-limit recovery] model={args.model} provider={provider} "
                                  f"reason={_reason} next_retry={datetime.fromtimestamp(nxt, timezone.utc).isoformat()} "
                                  f"countdown={int(wait)}s")
                            try:
                                time.sleep(wait)
                            except KeyboardInterrupt:
                                stopped_reason = "interrupted"
                                _clear_recovery_status(out_dir)
                                raise
                            continue
                        # Non-recovery or non-recoverable: existing behavior.
                        if zero_budget:
                            if _cached:
                                stopped_reason = "cached_provider_quota_exhausted"
                                _record_quota_rejection("local_cache", err_text=str(e), http_status=_status, exc=e)
                                break
                            if _reason == "account_daily_quota":
                                stopped_reason = "daily_quota_exhausted"
                                _record_quota_rejection(None, err_text=str(e), http_status=_status, exc=e)
                                break
                            if _reason in ("upstream_shared_pool", "temporary_rate_limit"):
                                stopped_reason = "upstream_rate_limited"
                                break
                            if _reason == "local_quota":
                                stopped_reason = "local_quota_exhausted"
                                _record_quota_rejection(None, err_text=str(e), http_status=_status, exc=e)
                                break
                        raise
                    # Got result (no exception)
                    result_tmp_status = r.get("status") if isinstance(r, dict) else None
                    _err = str(r.get("error") if isinstance(r, dict) else "")
                    _http = r.get("http_status") if isinstance(r, dict) else None
                    _reason = classify_generation_error(_err, _http) if (r.get("status") if isinstance(r, dict) else "") != "success" else None
                    if auto_recovery and isinstance(r, dict) and r.get("status") != "success" and _reason is not None and _is_recoverable_category(_reason) and not _is_permanent_error(_err, _http, _reason):
                        recovery_attempts += 1
                        if recovery_attempts > max_attempts:
                            break
                        _retry_after = None
                        # try parse from error string
                        _retry_after = _parse_retry_delay_from_text(_err)
                        wait = recovery_wait_seconds(_err, _http, _reason, recovery_attempts - 1, args, _retry_after, provider=provider)
                        if wait is None:
                            stopped_reason = "daily_quota_exhausted" if _reason == "account_daily_quota" else "upstream_rate_limited"
                            if stopped_reason == "daily_quota_exhausted":
                                _record_quota_rejection(None, err_text=_err, http_status=_http)
                            _clear_recovery_status(out_dir)
                            break
                        cap = float(getattr(args, "recovery_backoff_cap", 60.0) or 60.0)
                        if _reason != "account_daily_quota" and wait > cap + 1e-9:
                            stopped_reason = "upstream_rate_limited"
                            _clear_recovery_status(out_dir)
                            break
                        nxt = datetime.now(timezone.utc).timestamp() + wait
                        _write_recovery_status(out_dir, {
                            "model": args.model,
                            "provider": provider,
                            "pause_reason": _reason,
                            "next_retry_time": datetime.fromtimestamp(nxt, timezone.utc).isoformat(),
                            "wait_seconds": wait,
                            "status": "paused",
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        })
                        print(f"[rate-limit recovery] model={args.model} provider={provider} "
                              f"reason={_reason} next_retry={datetime.fromtimestamp(nxt, timezone.utc).isoformat()} "
                              f"countdown={int(wait)}s")
                        try:
                            time.sleep(wait)
                        except KeyboardInterrupt:
                            stopped_reason = "interrupted"
                            _clear_recovery_status(out_dir)
                            raise
                        continue
                    # Not recovering: exit loop with r
                    break
                if stopped_reason == "interrupted":
                    raise KeyboardInterrupt
                if stopped_reason in ("daily_quota_exhausted", "upstream_rate_limited",
                                      "local_quota_exhausted", "cached_provider_quota_exhausted"):
                    _clear_recovery_status(out_dir)
                    break
                _clear_recovery_status(out_dir)
                if r is None:
                    raise RuntimeError("Generation attempt ended without a response")
                if provider == "openrouter" and getattr(args, "openrouter_upstream_provider", None):
                    _requested_upstream = str(args.openrouter_upstream_provider).strip().lower()
                    _actual_upstream = None
                    if isinstance(r, dict):
                        _actual_upstream = r.get("inference_provider") or r.get("actual_upstream_provider")
                    if _actual_upstream is not None and str(_actual_upstream).strip().lower() != _requested_upstream:
                        raise ValueError(
                            "unexpected upstream provider: requested=%s actual=%s"
                            % (args.openrouter_upstream_provider, _actual_upstream)
                        )
                result = {
                    "question_id": qid,
                    "model_id": args.model,
                    "requested_model_id": args.model,
                    "returned_model_id": r.get("returned_model_id") if isinstance(r, dict) else None,
                    "inference_provider": r.get("inference_provider") if isinstance(r, dict) else None,
                    "requested_upstream_provider": r.get("requested_upstream_provider") if isinstance(r, dict) else openrouter_upstream_provider,
                    "actual_upstream_provider": r.get("actual_upstream_provider") if isinstance(r, dict) else r.get("inference_provider") if isinstance(r, dict) else None,
                    "model_revision": None,
                    "reported_cost_usd": r.get("reported_cost_usd") if isinstance(r, dict) else None,
                    "run_id": out_dir.name,
                    "answer": r["answer"],
                    "latency_ms": r["latency_ms"],
                    "token_usage": r["token_usage"],
                    "status": r["status"],
                    "error": r["error"],
                    "attempt": r["attempt"],
                    "finish_reason": r.get("finish_reason") if isinstance(r, dict) else None,
                    "reasoning_effort": r.get("reasoning_effort", args.reasoning_effort) if isinstance(r, dict) else args.reasoning_effort,
                    "thinking_level": r.get("thinking_level", args.thinking_level) if isinstance(r, dict) else args.thinking_level,
                    "thinking_tokens": r.get("thinking_tokens") if isinstance(r, dict) else None,
                    "http_status": r.get("http_status") if isinstance(r, dict) else None,
                    "request_id": r.get("request_id") if isinstance(r, dict) else None,
                    "base_url": r.get("base_url") if isinstance(r, dict) else None,
                    "provider": r.get("provider", provider) if isinstance(r, dict) else provider,
                    "mock": False,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model_config": {
                        "provider": provider,
                        "temperature": args.temperature,
                        "max_output_tokens": args.max_output_tokens,
                        "base_url": args.base_url,
                        "reasoning_effort": args.reasoning_effort,
                        "thinking_level": args.thinking_level,
                    },
                }
                # Update cost.
                tu = r["token_usage"]
                pt = tu.get("prompt") or estimate_tokens(prompt)
                ct = tu.get("completion") or 0
                if tu.get("prompt") is None:
                    pt = estimate_tokens(prompt)
                if tu.get("completion") is None:
                    ct = estimate_tokens(r["answer"] or "")
                if price_in is not None and price_out is not None:
                    cumulative_cost += (pt / 1e6) * price_in + (ct / 1e6) * price_out
                cumulative_tokens += (tu.get("total") or (pt + ct))
                if provider == "vercel":
                    eo.record_extraction_budget(
                        input_tokens=pt, output_tokens=ct,
                        reasoning_tokens=(tu.get("reasoning") or tu.get("reasoning_tokens") or 0),
                        reported_cost=None, path=args.budget_file,
                        task="answer_generation", estimated_cost=est_cost if 'est_cost' in dir() else None,
                    )

            # Stop generation on quota/rate-limit failures instead of recording
            # hundreds of failed rows.
            if zero_budget and result.get("status") != "success":
                _err = str(result.get("error") or "")
                _http = result.get("http_status")
                _stop_reason_category = classify_generation_error(_err, _http)
                if (
                    _stop_reason_category in ("account_daily_quota", "upstream_shared_pool", "temporary_rate_limit", "local_quota")
                    or _http == 429
                    or "rate limit" in _err.lower()
                    or "rate_limit" in _err.lower()
                ):
                    try:
                        import migration_utils as _mm
                    except Exception:
                        _mm = None
                    if _stop_reason_category == "account_daily_quota" or is_account_daily_quota_error(_err):
                        stopped_reason = "daily_quota_exhausted"
                    elif _stop_reason_category == "local_quota":
                        stopped_reason = "local_quota_exhausted"
                    else:
                        stopped_reason = "upstream_rate_limited"
                    # Record explicit quota rejection details in the manifest.
                    try:
                        _src = _derive_quota_rejection_source(_stop_reason_category, _err)
                        _code = None
                        import re as _re
                        _m = _re.search(r'"code"\s*:\s*(\d+)', _err or "")
                        if _m:
                            _code = _m.group(1)
                        if _code is None:
                            for _m in _re.finditer(r"\b(\d{4,5})\b", _err or ""):
                                _code = _m.group(1)
                                break
                        if _code is None and _http is not None:
                            _code = str(_http)
                        _scope = None
                        _qdate = None
                        if quota_limiter is not None:
                            try:
                                _scope = quota_limiter.quota_scope(args.model)
                            except Exception:
                                _scope = None
                            try:
                                _qdate = quota_limiter.snapshot(args.model).get("date")
                            except Exception:
                                _qdate = None
                        if _scope is None and provider == "cloudflare":
                            _acct = os.getenv("CLOUDFLARE_ACCOUNT_ID")
                            if _acct:
                                from quota_limiter import mask_scope as _ms
                                _scope = _ms("cloudflare::default::cloudflare::" + str(_acct))
                        if _qdate is None:
                            try:
                                from quota_limiter import _today_for_provider as _tfp
                                _qdate = _tfp(provider)
                            except Exception:
                                _qdate = None
                        _token = os.getenv(args.api_key_env or "") if args.api_key_env else None
                        _msg = str(_err)
                        if _token:
                            _msg = _msg.replace(_token, "[REDACTED]")
                        run_manifest["rejection_source"] = _src
                        run_manifest["quota_scope"] = _scope
                        run_manifest["quota_date"] = _qdate
                        run_manifest["provider_error_code"] = _code
                        run_manifest["provider_error_message"] = _msg
                        run_manifest["http_request_attempted"] = bool(_http is not None)
                        if stopped_reason == "daily_quota_exhausted":
                            from datetime import datetime as _dt, timezone as _tz, timedelta as _td
                            _next = (_dt.now(_tz.utc).date() + _td(days=1))
                            run_manifest["next_retry_at"] = _dt(_next.year, _next.month, _next.day, tzinfo=_tz.utc).isoformat()
                        else:
                            run_manifest["next_retry_at"] = None
                    except Exception:
                        pass
                    # Preserve usage accounting even when stopping on a 429.
                    usage = result.get("token_usage") or {}
                    pt = usage.get("prompt") or 0
                    ct = usage.get("completion") or 0
                    cumulative_tokens += (usage.get("total") or (pt + ct))
                    if provider in ("cloudflare", "openrouter", "nvidia"):
                        accumulate_usage(usage_totals, result)
                    # record this failed row, then stop
                    fh.write(json.dumps(result, ensure_ascii=False) + "\n")
                    fh.flush()
                    completed.add(qid)
                    processed += 1
                    checkpoint["completed"] = sorted(completed)
                    checkpoint["cumulative_cost_usd"] = cumulative_cost
                    checkpoint["cumulative_tokens"] = cumulative_tokens
                    if provider == "cloudflare":
                        checkpoint["usage_totals"] = usage_totals
                        checkpoint["cumulative_neurons"] = usage_totals["estimated_neurons"]["total"]
                    if provider in ("openrouter", "nvidia"):
                        checkpoint["usage_totals"] = usage_totals
                    checkpoint["benchmark_hash"] = benchmark_hash
                    checkpoint["updated_at"] = datetime.now(timezone.utc).isoformat()
                    save_checkpoint(checkpoint_path, checkpoint)
                    break
            usage = result.get("token_usage") or {}
            neuron_usage = estimate_neuron_usage(
                provider, args.model, usage.get("prompt"), usage.get("completion")
            )
            if neuron_usage is not None:
                result["estimated_neuron_usage"] = neuron_usage
            if provider in ("cloudflare", "openrouter", "nvidia"):
                accumulate_usage(usage_totals, result)

            fh.write(json.dumps(result, ensure_ascii=False) + "\n")
            fh.flush()

            if isinstance(result, dict) and result.get("status") == "success":
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                err_text = str((result or {}).get("error") or "")
                if any(tok in err_text.lower() for tok in ("401", "403", "404", "unauthorized", "forbidden", "not found", "permission", "invalid api key", "authentication")):
                    stopped_reason = "permanent_provider_error"
                elif consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    stopped_reason = "consecutive_provider_failures"

            if isinstance(result, dict) and result.get("status") == "success":
                successful_ids.add(qid)
            completed.add(qid)
            processed += 1
            checkpoint["completed"] = sorted(completed)
            checkpoint["cumulative_cost_usd"] = cumulative_cost
            checkpoint["cumulative_tokens"] = cumulative_tokens
            if provider == "cloudflare":
                checkpoint["usage_totals"] = usage_totals
                checkpoint["cumulative_neurons"] = usage_totals["estimated_neurons"]["total"]
            if provider in ("openrouter", "nvidia"):
                checkpoint["usage_totals"] = usage_totals
            checkpoint["benchmark_hash"] = benchmark_hash
            checkpoint["updated_at"] = datetime.now(timezone.utc).isoformat()
            save_checkpoint(checkpoint_path, checkpoint)
            try:
                _mu.update_run_lock_heartbeat(out_dir)
            except Exception:
                pass
            if stopped_reason in ("consecutive_provider_failures", "permanent_provider_error"):
                break

            if args.sleep and processed < len(records):
                time.sleep(args.sleep)
    except KeyboardInterrupt:
        stopped_reason = "interrupted"
    finally:
        fh.close()
        _clear_recovery_status(out_dir)

    run_manifest["finished_at"] = datetime.now(timezone.utc).isoformat()
    run_manifest["processed_this_run"] = processed
    run_manifest["completed_total"] = len(completed)
    run_manifest["cumulative_cost_usd"] = cumulative_cost
    run_manifest["cumulative_tokens"] = cumulative_tokens
    if provider == "cloudflare":
        run_manifest["usage_totals"] = usage_totals
        run_manifest["cumulative_neurons"] = usage_totals["estimated_neurons"]["total"]
    if provider in ("openrouter", "nvidia"):
        run_manifest["usage_totals"] = usage_totals
    run_manifest["stopped_reason"] = stopped_reason
    manifest_path.write_text(json.dumps(run_manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    # Reconcile final counts against persisted answer records.
    final_answers = load_answers(answers_path) if answers_path.exists() else []
    # Deduplicate by question ID, preferring successful records.
    by_id = _mu.deduplicate_answers(final_answers)
    final_ids = set(by_id)
    successful_count = sum(1 for r in by_id.values() if r.get("status") == "success")
    failed_count = sum(1 for r in by_id.values() if r.get("status") != "success")
    missing_count = len(all_records) - len(final_ids)
    truncated_count = sum(
        1 for r in by_id.values()
        if r.get("finish_reason") == "length" or r.get("status") == "truncated"
    )
    run_manifest["completed_total"] = len(final_ids)
    run_manifest["successful_total"] = successful_count
    run_manifest["failed_total"] = failed_count
    run_manifest["missing_total"] = missing_count
    run_manifest["truncated_total"] = truncated_count
    # completed = successful + failed
    checkpoint["completed"] = sorted(final_ids)
    checkpoint["cumulative_cost_usd"] = cumulative_cost
    checkpoint["cumulative_tokens"] = cumulative_tokens
    save_checkpoint(checkpoint_path, checkpoint)
    manifest_path.write_text(json.dumps(run_manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    # Release locks only after final checkpoint/manifest reconciliation.
    try:
        _mu.release_run_lock(out_dir, lock_token)
    except Exception:
        pass
    try:
        if cross_run_lock_token is not None and cross_run_lock_dir is not None:
            _mu.release_run_lock(cross_run_lock_dir, cross_run_lock_token)
    except Exception:
        pass

    print(
        f"processed {processed} this run; completed total {len(completed)}/{report_total}; "
        f"successful {successful_count}; failed {failed_count}; missing {missing_count}; "
        f"truncated {truncated_count}"
    )
    if stopped_reason:
        print(f"stopped: {stopped_reason}")
    print(f"outputs: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
