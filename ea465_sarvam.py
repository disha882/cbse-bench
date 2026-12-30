"""Sarvam AI GLM 5.3 Flash provider adapter for EA-465 V3 span-based evaluation.

Design invariants:
- Reuses the frozen V3 source-span prompt (`auto_marker_v8_source_spans_v1`),
  V7 validator, deterministic scoring engine, and OR-attempt handling.
- Does NOT modify frozen benchmarks, marking schemes, existing answers,
  checkpoints, raw responses, or Vercel/NVIDIA provider configurations.
- Tracks spending in a separate INR-based ledger using exact integer nano-INR
  (1 INR = 1_000_000_000 nINR) with in-flight reservations and hard caps.
- Bills reasoning tokens at the output rate WITHOUT double-counting when
  `completion_tokens` already includes `reasoning_tokens`.
- Never reads, logs, prints, or stores API credentials on disk.
- Never promotes provisional or local grades to validated grades.
"""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal, ROUND_CEILING
import http.client
import json
import math
import os
from pathlib import Path
import random
import time
import urllib.parse

import auto_marker as marker
import ea465_source_spans as source_spans
import production_v6 as prod
from quota_limiter import _FileLock

PROVIDER = "sarvam"
MODEL = "glm5.3-flash"
BASE_URL = "https://api.sarvam.ai/v2"
URL = f"{BASE_URL}/chat/completions"
CONFIG_VERSION = "sarvam_reasoning_low_v3_spans_v1"
PROMPT_VERSION = "auto_marker_v8_source_spans_v1"

# Verified Sarvam AI Token Factory pricing for glm5.3-flash (INR per 1M tokens, excl. GST).
# Source: https://docs.sarvam.ai (checked 2026-12-29).
NINR_PER_INR = 1_000_000_000
INPUT_RATE_NINR_PER_TOKEN = 13_500          # ₹13.50 / 1M input tokens
CACHED_INPUT_RATE_NINR_PER_TOKEN = 2_500    # ₹2.50  / 1M cached input tokens
OUTPUT_RATE_NINR_PER_TOKEN = 45_000         # ₹45.00 / 1M output tokens (includes reasoning)
GST_RATE = Decimal("0.18")

# Default hard budget caps in exact integer nano-INR.
PILOT_CAP_NINR = 5_000_000_000              # ₹5.00 hard pilot cap
DEFAULT_CAP_NINR = 50_000_000_000           # ₹50.00 default lifetime cap (excl. GST)
DEFAULT_STOP_AT_NINR = 45_000_000_000       # ₹45.00 soft stop threshold

BUDGET = prod.ROOT / "data/ea465_sarvam_lifetime_budget.json"
LOCAL_GRADES_ROOT = prod.ROOT / "data/grades/local_phase2_sarvam"
LOCAL_ANSWERS_DEFAULTS = {
    "main": prod.ROOT / "data/runs/local-gemma4-26b/full1670_main/answers.jsonl",
    "det126": prod.ROOT / "data/runs/local-gemma4-26b/det126_default/answers.jsonl",
    "rubric40": prod.ROOT / "data/runs/local-gemma4-26b/rubric40_default/answers.jsonl",
    "heldout": prod.ROOT / "data/runs/local-gemma4-26b/heldout330_default/answers.jsonl",
}

CONFIG_SPEC = {"reasoning_effort": "low"}
CONFIG_SHA = prod.digest([
    CONFIG_VERSION,
    MODEL,
    URL,
    CONFIG_SPEC,
    source_spans.VERSION,
    prod.sha(Path(source_spans.__file__).read_bytes()),
    "grouped_step_credit_policy_v1_scoring_engine_partial_steps",
])

# Budget ledger states.
BILLED_FAILED = "billed_failed"
REJECTED_UNBILLED = "rejected_unbilled"
UNCERTAIN_TERMINAL = "uncertain_terminal"
SPENT_STATES = ("settled", "billed_pending_validation", BILLED_FAILED)
TERMINAL_STATES = ("settled", BILLED_FAILED, REJECTED_UNBILLED, UNCERTAIN_TERMINAL)

# Conservative client-side rate limiting & retry defaults.
DEFAULT_RPM = 20
DEFAULT_MAX_RETRIES = 3
DEFAULT_TIMEOUT_S = 180
DEFAULT_BACKOFF_BASE_S = 2.0
DEFAULT_BACKOFF_MAX_S = 60.0
CONSECUTIVE_REJECTION_LIMIT = 3
IDENTICAL_FAILURE_LIMIT = 3

# Permanent HTTP error codes that must halt immediately without retrying.
PERMANENT_HTTP_ERRORS = frozenset({400, 401, 402, 403, 404, 422})
TRANSIENT_HTTP_ERRORS = frozenset({429, 500, 502, 503, 504})

ALLOWED_PAYLOAD_KEYS = frozenset({
    "model",
    "messages",
    "temperature",
    "max_tokens",
    "response_format",
    "reasoning_effort",
})


class SarvamPermanentError(ValueError):
    """Raised on 401/402/403/4xx or invalid config; must never be retried."""

    def __init__(self, message, status_code=None, unbilled=False):
        super().__init__(message)
        self.status_code = status_code
        self.unbilled = unbilled


class SarvamTransientError(RuntimeError):
    """Raised on 429/5xx after retries or temporary transport failures."""


def payload(body):
    """Build a minimal, verified-supported Sarvam /v2/chat/completions payload.

    Deliberately omits NVIDIA-specific `chat_template_kwargs` and Vercel-specific
    `providerOptions`. Only forwards parameters verified against Sarvam docs.
    """
    return {
        "model": MODEL,
        "messages": body["messages"],
        "temperature": 0,
        "max_tokens": body["max_tokens"],
        "response_format": {"type": "json_object"},
        "reasoning_effort": CONFIG_SPEC["reasoning_effort"],
    }


def reserve_cost_ninr(body, include_gst_buffer=True):
    """Conservative upper-bound reservation in exact integer nano-INR.

    Assumes 1 token per UTF-8 byte + framing overhead for input (worst-case
    uncached rate) and full `max_tokens` at output rate (which covers reasoning).
    """
    raw_bytes = len(json.dumps(body["messages"], ensure_ascii=False).encode("utf-8"))
    prompt_upper = raw_bytes + 512
    output_upper = int(body["max_tokens"])
    base = (prompt_upper * INPUT_RATE_NINR_PER_TOKEN
            + output_upper * OUTPUT_RATE_NINR_PER_TOKEN)
    if include_gst_buffer:
        return int((Decimal(base) * (Decimal("1") + GST_RATE))
                   .to_integral_value(rounding=ROUND_CEILING))
    return base


def extract_token_usage(response, max_tokens=None):
    """Validate token usage without double-counting reasoning tokens.

    Returns a dict with prompt_tokens, cached_tokens, uncached_input_tokens,
    completion_tokens, reasoning_tokens, and total_tokens.
    """
    if not isinstance(response, dict):
        raise ValueError("malformed Sarvam response")
    usage = response.get("usage")
    if not isinstance(usage, dict):
        raise ValueError("missing Sarvam usage object")
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    total = usage.get("total_tokens")
    if not all(type(v) is int and v >= 0 for v in (prompt, completion)):
        raise ValueError("invalid Sarvam prompt/completion token counts")
    if max_tokens is not None and completion > max_tokens:
        raise ValueError("completion_tokens exceeded requested max_tokens")

    prompt_details = usage.get("prompt_tokens_details") or {}
    if not isinstance(prompt_details, dict):
        raise ValueError("malformed prompt_tokens_details")
    cached = prompt_details.get("cached_tokens", 0)
    if type(cached) is not int or cached < 0 or cached > prompt:
        raise ValueError("invalid cached_tokens count")

    comp_details = usage.get("completion_tokens_details") or {}
    if not isinstance(comp_details, dict):
        raise ValueError("malformed completion_tokens_details")
    reasoning = comp_details.get("reasoning_tokens", 0)
    if type(reasoning) is not int or reasoning < 0:
        raise ValueError("invalid reasoning_tokens count")

    # Guard against double-counting or ambiguous accounting.
    if total is not None:
        if type(total) is not int:
            raise ValueError("invalid total_tokens count")
        if total == prompt + completion + reasoning and reasoning > 0:
            raise ValueError(
                "ambiguous reasoning token accounting: total_tokens adds reasoning "
                "on top of completion_tokens"
            )
        if total != prompt + completion:
            raise ValueError("total_tokens != prompt_tokens + completion_tokens")
    if reasoning > completion:
        raise ValueError("reasoning_tokens exceeds completion_tokens")

    return {
        "prompt_tokens": prompt,
        "cached_tokens": cached,
        "uncached_input_tokens": prompt - cached,
        "completion_tokens": completion,
        "reasoning_tokens": reasoning,
        "total_tokens": prompt + completion,
    }


def usage_cost_ninr(response, body=None, include_gst=False):
    """Compute exact cost in integer nano-INR without double-counting reasoning."""
    max_tokens = body.get("max_tokens") if isinstance(body, dict) else None
    u = extract_token_usage(response, max_tokens=max_tokens)
    base = (
        u["uncached_input_tokens"] * INPUT_RATE_NINR_PER_TOKEN
        + u["cached_tokens"] * CACHED_INPUT_RATE_NINR_PER_TOKEN
        + u["completion_tokens"] * OUTPUT_RATE_NINR_PER_TOKEN
    )
    if include_gst:
        return int((Decimal(base) * (Decimal("1") + GST_RATE))
                   .to_integral_value(rounding=ROUND_CEILING))
    return base


def ninr_to_inr(amount_ninr):
    return round(amount_ninr / NINR_PER_INR, 6)


def verify(response, body):
    """Verify a saved Sarvam response against the bound v3 config and budget."""
    expected = payload(body)
    if body != expected:
        raise ValueError("Sarvam request payload mismatch")
    if not isinstance(response, dict) or response.get("model") != MODEL:
        raise ValueError("Sarvam response model mismatch")
    cost = usage_cost_ninr(response, body=body, include_gst=True)
    if cost > reserve_cost_ninr(body, include_gst_buffer=True):
        raise ValueError("Sarvam usage cost exceeded reservation")
    return CONFIG_VERSION


# ---------------------------------------------------------------------------
# Separate INR-based Budget Ledger with Hard Limits & In-Flight Reservations
# ---------------------------------------------------------------------------

def load_budget(path=None):
    target = BUDGET if path is None else Path(path)
    return json.loads(target.read_bytes()) if target.exists() else {}


def budget_lock(path=None, timeout=0):
    target = BUDGET if path is None else Path(path)
    return _FileLock(str(target.with_name(target.name + ".lock")), timeout=timeout)


def budget_totals(ledger):
    entries = ledger.values()
    spent = sum(x["amount_ninr"] for x in entries if x["state"] in SPENT_STATES)
    held = sum(x["amount_ninr"] for x in entries if x["state"] in ("reserved", UNCERTAIN_TERMINAL))
    return spent, held


def _reserve_unlocked(ledger, ticket, amount_ninr, cap_ninr=DEFAULT_CAP_NINR,
                      stop_at_ninr=DEFAULT_STOP_AT_NINR, allow_parallel=False):
    if ticket in ledger:
        raise ValueError(f"duplicate Sarvam budget ticket: {ticket}")
    if type(amount_ninr) is not int or amount_ninr <= 0:
        raise ValueError("reservation amount_ninr must be a positive integer")
    if not allow_parallel and any(x["state"] == "reserved" for x in ledger.values()):
        raise ValueError("unresolved in-flight Sarvam reservation exists")
    spent, held = budget_totals(ledger)
    projected = spent + held + amount_ninr
    if projected > cap_ninr:
        raise ValueError(
            f"Sarvam hard budget cap reached: projected ₹{ninr_to_inr(projected):.4f} "
            f"> cap ₹{ninr_to_inr(cap_ninr):.4f}"
        )
    if projected > stop_at_ninr:
        raise ValueError(
            f"Sarvam stop threshold reached: projected ₹{ninr_to_inr(projected):.4f} "
            f"> stop ₹{ninr_to_inr(stop_at_ninr):.4f}"
        )
    ledger[ticket] = {"state": "reserved", "amount_ninr": amount_ninr}


def _ticket_base(ticket_or_entry_key):
    return ticket_or_entry_key.split("#attempt-", 1)[0]


def next_attempt_ticket(ledger, base_ticket):
    """Return a unique attempt-level ticket ID while preserving prior attempt history."""
    matching = [
        k for k in ledger
        if k == base_ticket or k.startswith(base_ticket + "#attempt-")
    ]
    for k in matching:
        if ledger[k].get("state") == "settled":
            raise ValueError(f"case already settled in budget ledger: {base_ticket}")
    attempt = len(matching) + 1
    candidate = f"{base_ticket}#attempt-{attempt}"
    while candidate in ledger:
        attempt += 1
        candidate = f"{base_ticket}#attempt-{attempt}"
    return candidate, attempt


def reserve_next_attempt(base_ticket, amount_ninr, path=None, cap_ninr=DEFAULT_CAP_NINR,
                         stop_at_ninr=DEFAULT_STOP_AT_NINR, **updates):
    """Atomically allocate a unique attempt-level ticket and reserve budget."""
    import ea465_live as live
    target = BUDGET if path is None else Path(path)
    with budget_lock(target):
        ledger = load_budget(target)
        ticket, attempt = next_attempt_ticket(ledger, base_ticket)
        _reserve_unlocked(ledger, ticket, amount_ninr,
                          cap_ninr=cap_ninr, stop_at_ninr=stop_at_ninr)
        ledger[ticket].update(base_ticket=base_ticket, attempt=attempt, **updates)
        live.atomic(target, ledger)
        return ticket, attempt, ledger


def reconcile_ledger(path=None, live_root=None, local_root=None,
                     cap_ninr=PILOT_CAP_NINR, stop_at_ninr=PILOT_CAP_NINR):
    """Safely reconcile failed/unbilled tickets and interrupted inflight reservations.

    Never deletes or removes tickets:
    - Transitions `billed_failed` -> `rejected_unbilled` (amount_ninr=0) ONLY when
      a matching failure artifact proves an unbilled HTTP 4xx rejection with no
      HTTP 200 response and matching request digest.
    - Transitions stale `reserved` entries (e.g. from KeyboardInterrupt) ->
      `uncertain_terminal`, RETAINING the full reserved `amount_ninr` in `held_inr`.
    """
    import ea465_live as live

    target = BUDGET if path is None else Path(path)
    v7_root = live.LIVE if live_root is None else Path(live_root)
    loc_root = LOCAL_GRADES_ROOT if local_root is None else Path(local_root)

    with budget_lock(target):
        ledger = load_budget(target)
        reconciled = []
        interrupted_held = []
        kept = []
        changed = False
        for ticket, entry in sorted(ledger.items()):
            if entry.get("state") == "reserved":
                entry["state"] = UNCERTAIN_TERMINAL
                if not entry.get("error"):
                    entry["error"] = "interrupted_inflight_reservation_held"
                interrupted_held.append({
                    "ticket": ticket,
                    "held_ninr": entry.get("amount_ninr", 0),
                    "held_inr": ninr_to_inr(entry.get("amount_ninr", 0)),
                })
                changed = True
                continue
            if entry.get("state") != BILLED_FAILED:
                continue
            err = str(entry.get("error") or "")
            # Check whether error matches an unbilled permanent HTTP 4xx rejection.
            matched_code = None
            for code in PERMANENT_HTTP_ERRORS:
                if f"HTTP {code}" in err:
                    matched_code = code
                    break
            if matched_code is None:
                kept.append({"ticket": ticket, "reason": "not an unbilled 4xx rejection"})
                continue

            # Locate corresponding failure artifact to corroborate no HTTP 200 response.
            phase = entry.get("phase")
            name = entry.get("name")
            req_digest = entry.get("request")
            evidence_ok = False
            evidence_file = None
            candidate_dirs = []
            if phase and name:
                if str(phase).startswith("local_"):
                    split = str(phase).split("local_", 1)[1]
                    candidate_dirs.append(loc_root / "gemma4-26b" / split / "failures")
                else:
                    candidate_dirs.append(v7_root / PROVIDER / CONFIG_VERSION / phase / "failures")
            for fdir in candidate_dirs:
                if not fdir.exists():
                    continue
                for fpath in sorted(fdir.glob(f"{name}*.json")):
                    try:
                        fobj = json.loads(fpath.read_bytes())
                    except (OSError, ValueError):
                        continue
                    binding = fobj.get("binding") or {}
                    reason = str(fobj.get("reason") or "")
                    has_response = fobj.get("response") is not None
                    req_match = (not req_digest) or (binding.get("request") in (None, req_digest))
                    if (not has_response and req_match and f"HTTP {matched_code}" in reason):
                        evidence_ok = True
                        evidence_file = str(fpath)
                        break
                if evidence_ok:
                    break

            if not evidence_ok:
                kept.append({"ticket": ticket, "reason": "missing corroborating unbilled failure artifact"})
                continue

            prev_amount = entry.get("amount_ninr", 0)
            entry["state"] = REJECTED_UNBILLED
            entry["reconciled_from"] = BILLED_FAILED
            entry["original_reserved_ninr"] = prev_amount
            entry["amount_ninr"] = 0
            entry["reconcile_reason"] = f"verified_unbilled_http_{matched_code}"
            entry["reconcile_evidence"] = evidence_file
            reconciled.append({
                "ticket": ticket,
                "http_status": matched_code,
                "released_ninr": prev_amount,
                "released_inr": ninr_to_inr(prev_amount),
                "evidence": evidence_file,
            })
            changed = True

        if changed:
            live.atomic(target, ledger)
        return {
            "reconciled_count": len(reconciled),
            "reconciled": reconciled,
            "interrupted_held_count": len(interrupted_held),
            "interrupted_held": interrupted_held,
            "kept_billed_count": len(kept),
            "kept_billed": kept,
            "summary": budget_summary(target, cap_ninr=cap_ninr, stop_at_ninr=stop_at_ninr),
        }


def recover_pilot_failures(budget_path=None, live_root=None,
                           cap_ninr=PILOT_CAP_NINR, stop_at_ninr=PILOT_CAP_NINR):
    """Replay saved complete Sarvam pilot responses offline without new API calls.

    Preserves all failure files and ledger history. Only promotes records that
    pass full source-span resolution, V7 validation, and binding checks.
    """
    import copy
    import ea465_live as live

    release = live.Release().routed(PROVIDER, CONFIG_VERSION)
    v7_root = live.LIVE if live_root is None else Path(live_root)
    root = live.route_root(release, v7_root)
    folder = root / "pilot"
    failures_dir = folder / "failures"
    target_budget = BUDGET if budget_path is None else Path(budget_path)

    done = live.completed(release, "pilot", root) if (folder / "completed").exists() else {}
    recovered = []
    skipped = []
    still_failed = []

    if not failures_dir.exists():
        return {"recovered_count": 0, "skipped_count": 0, "still_failed_count": 0,
                "recovered": [], "skipped": [], "still_failed": []}

    for fpath in sorted(failures_dir.glob("*.json")):
        try:
            fobj = json.loads(fpath.read_bytes())
        except (OSError, ValueError) as exc:
            still_failed.append({"file": str(fpath), "reason": str(exc)})
            continue
        response = fobj.get("response")
        binding = fobj.get("binding") or {}
        name = binding.get("name")
        if not isinstance(response, dict) or not name or name not in release.jobs["pilot"]:
            skipped.append({"file": str(fpath), "reason": "no_saved_response_or_unknown_case"})
            continue
        if name in done:
            skipped.append({"file": str(fpath), "name": name, "reason": "already_completed"})
            continue

        prepared = release.prepare("pilot", name)
        expected_binding = live.receipt("pilot", name, prepared, release=release, config=CONFIG_VERSION)
        if binding != expected_binding:
            still_failed.append({"file": str(fpath), "name": name, "reason": "binding_mismatch"})
            continue

        _, _, body, _ = prepared
        try:
            actual_ninr = usage_cost_ninr(response, body=body, include_gst=True)
            status, grade = live.evaluate(release, "pilot", prepared, copy.deepcopy(response),
                                          config=CONFIG_VERSION)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            still_failed.append({"file": str(fpath), "name": name, "reason": str(exc)[:150]})
            continue

        record = {
            "binding": binding,
            "status": status,
            "grade": grade,
            "response": response,
            "cost_inr_incl_gst": ninr_to_inr(actual_ninr),
            "recovered_from_failure": str(fpath),
        }
        live.atomic(folder / "completed" / f"{name}.json", record)
        done[name] = record

        attempt = fobj.get("attempt")
        base_ticket = f"{live.PIN}/{CONFIG_VERSION}/pilot/{name}"
        with budget_lock(target_budget):
            ledger = load_budget(target_budget)
            matched_ticket = None
            if attempt is not None and f"{base_ticket}#attempt-{attempt}" in ledger:
                matched_ticket = f"{base_ticket}#attempt-{attempt}"
            else:
                for k, v in sorted(ledger.items()):
                    if (k == base_ticket or k.startswith(base_ticket + "#attempt-")) and v.get("state") == BILLED_FAILED:
                        matched_ticket = k
            if matched_ticket:
                ledger[matched_ticket].update(
                    state="settled",
                    amount_ninr=actual_ninr,
                    status=status,
                    recovered_offline=True,
                )
                ledger[matched_ticket].pop("error", None)
                live.atomic(target_budget, ledger)

        recovered.append({
            "name": name,
            "status": status,
            "awarded_marks": grade.get("awarded_marks"),
            "cost_inr_incl_gst": ninr_to_inr(actual_ninr),
            "ticket": matched_ticket,
        })

    return {
        "recovered_count": len(recovered),
        "skipped_count": len(skipped),
        "still_failed_count": len(still_failed),
        "recovered": recovered,
        "skipped": skipped,
        "still_failed": still_failed,
        "summary": budget_summary(target_budget, cap_ninr=cap_ninr, stop_at_ninr=stop_at_ninr),
    }
def reserve_persisted(ticket, amount_ninr, path=None, cap_ninr=DEFAULT_CAP_NINR,
                      stop_at_ninr=DEFAULT_STOP_AT_NINR, **updates):
    import ea465_live as live
    target = BUDGET if path is None else Path(path)
    with budget_lock(target):
        ledger = load_budget(target)
        _reserve_unlocked(ledger, ticket, amount_ninr,
                          cap_ninr=cap_ninr, stop_at_ninr=stop_at_ninr)
        ledger[ticket].update(updates)
        live.atomic(target, ledger)
        return ledger


def update_ledger(ticket, path=None, **updates):
    import ea465_live as live
    target = BUDGET if path is None else Path(path)
    with budget_lock(target):
        ledger = load_budget(target)
        if ticket not in ledger:
            raise ValueError(f"Sarvam budget ticket missing: {ticket}")
        ledger[ticket].update(updates)
        live.atomic(target, ledger)
        return ledger


def budget_summary(path=None, cap_ninr=DEFAULT_CAP_NINR, stop_at_ninr=DEFAULT_STOP_AT_NINR):
    ledger = load_budget(path)
    spent, held = budget_totals(ledger)
    remaining = max(0, cap_ninr - spent - held)
    stop_remaining = max(0, stop_at_ninr - spent - held)
    settled = [x for x in ledger.values() if x["state"] == "settled"]
    return {
        "currency": "INR",
        "spent_inr": ninr_to_inr(spent),
        "held_inr": ninr_to_inr(held),
        "remaining_inr": ninr_to_inr(remaining),
        "stop_remaining_inr": ninr_to_inr(stop_remaining),
        "cap_inr": ninr_to_inr(cap_ninr),
        "stop_at_inr": ninr_to_inr(stop_at_ninr),
        "total_tickets": len(ledger),
        "settled_count": len(settled),
        "mean_settled_inr": ninr_to_inr(sum(x["amount_ninr"] for x in settled) / len(settled))
        if settled else None,
    }


# ---------------------------------------------------------------------------
# Rate Limiter & HTTP Transport with Retries and Permanent Error Halt
# ---------------------------------------------------------------------------

class RateLimiter:
    """Simple monotonic RPM pacing (thread/single-writer safe)."""

    def __init__(self, rpm=DEFAULT_RPM, clock=time.monotonic, sleeper=time.sleep):
        if rpm <= 0:
            raise ValueError("rpm must be > 0")
        self.min_interval = 60.0 / float(rpm)
        self._clock = clock
        self._sleep = sleeper
        self._last_ts = None

    def wait(self):
        now = self._clock()
        if self._last_ts is not None:
            elapsed = now - self._last_ts
            if elapsed < self.min_interval:
                self._sleep(self.min_interval - elapsed)
        self._last_ts = self._clock()


def _parse_retry_after(header_value):
    if not header_value:
        return None
    try:
        return max(0.0, float(str(header_value).strip()))
    except ValueError:
        return None


def send(body, key, timeout=DEFAULT_TIMEOUT_S, max_retries=DEFAULT_MAX_RETRIES,
         limiter=None, sleeper=time.sleep, connection_factory=None):
    """Send a single verified Sarvam /v2/chat/completions request with retries.

    Never logs or returns `key`. Halts permanently on 401/402/403/4xx.
    """
    if not key or not isinstance(key, str):
        raise SarvamPermanentError("SARVAM_API_KEY is missing or empty")
    expected = payload(body)
    if body != expected:
        raise SarvamPermanentError("request body does not match verified Sarvam payload")

    parsed = urllib.parse.urlparse(URL)
    host = parsed.hostname
    path = parsed.path
    factory = connection_factory or (lambda: http.client.HTTPSConnection(host, timeout=timeout))
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {key}",
        "api-subscription-key": key,
        "Content-Type": "application/json",
    }

    last_error = None
    for attempt in range(max_retries + 1):
        if limiter is not None:
            limiter.wait()
        conn = factory()
        try:
            conn.request("POST", path, body=encoded, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            status = resp.status
            retry_after = _parse_retry_after(resp.getheader("Retry-After"))
        except (TimeoutError, OSError, http.client.HTTPException) as exc:
            last_error = exc
            if attempt >= max_retries:
                raise SarvamTransientError(
                    f"Sarvam transport error after {attempt + 1} attempts: {type(exc).__name__}"
                ) from exc
            delay = min(DEFAULT_BACKOFF_MAX_S, DEFAULT_BACKOFF_BASE_S * (2 ** attempt))
            sleeper(delay)
            continue
        finally:
            try:
                conn.close()
            except Exception:
                pass

        if status == 200:
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise SarvamPermanentError(f"invalid JSON from Sarvam: {type(exc).__name__}") from exc

        if status in PERMANENT_HTTP_ERRORS:
            # Never leak response body if it could echo headers; keep status code only.
            # 400/401/402/403/404/422 are rejected before inference and are unbilled.
            raise SarvamPermanentError(
                f"Sarvam permanent HTTP {status}",
                status_code=status,
                unbilled=True,
            )

        if status in TRANSIENT_HTTP_ERRORS:
            last_error = f"HTTP {status}"
            if attempt >= max_retries:
                raise SarvamTransientError(
                    f"Sarvam transient HTTP {status} after {attempt + 1} attempts"
                )
            delay = (
                retry_after
                if retry_after is not None
                else min(DEFAULT_BACKOFF_MAX_S, DEFAULT_BACKOFF_BASE_S * (2 ** attempt))
                     + random.uniform(0.0, 0.5)
            )
            sleeper(delay)
            continue

        raise SarvamPermanentError(f"Sarvam unexpected HTTP {status}")

    raise SarvamTransientError(f"Sarvam request failed: {last_error}")


# ---------------------------------------------------------------------------
# Pilot Comparison Metrics & Local Gemma 4 26B Answer Support (Read-Only)
# ---------------------------------------------------------------------------

def compare_pilot(sarvam_done, reference_jobs, glm_done=None):
    """Compare Sarvam pilot results against reference labels and prior GLM results.

    Returns exact agreement, within-one agreement, MAE, evidence validity,
    latency stats, cost in INR, and per-case diff rows.
    """
    rows = []
    exact = 0
    within_one = 0
    abs_errors = []
    ev_total = 0
    ev_valid = 0
    latencies = []
    total_cost_ninr = 0

    for name, job in reference_jobs.items():
        s_row = sarvam_done.get(name)
        if s_row is None:
            rows.append({"case": name, "status": "missing", "expected": job["expected"]})
            continue
        grade = s_row.get("grade") or {}
        awarded = grade.get("awarded_marks")
        expected = job["expected"]
        err = abs(float(awarded) - float(expected)) if awarded is not None else None
        is_exact = (err is not None and err == 0.0)
        is_w1 = (err is not None and err <= 1.0)
        if is_exact:
            exact += 1
        if is_w1:
            within_one += 1
        if err is not None:
            abs_errors.append(err)

        answer = job.get("answer", "")
        raw_ev_items = []
        raw_str = grade.get("raw_judge_response")
        if isinstance(raw_str, str) and raw_str.strip():
            try:
                parsed_raw = json.loads(raw_str)
                if isinstance(parsed_raw, dict):
                    if isinstance(parsed_raw.get("results"), list) and parsed_raw["results"]:
                        raw_ev_items = parsed_raw["results"][0].get("evaluations") or []
                    elif isinstance(parsed_raw.get("evaluations"), list):
                        raw_ev_items = parsed_raw["evaluations"]
            except ValueError:
                pass
        ev_source = raw_ev_items or (grade.get("per_step_evaluation") or [])
        for step in ev_source:
            quote = step.get("evidence") if isinstance(step, dict) else None
            if quote:
                ev_total += 1
                if isinstance(quote, str) and quote.strip() and (not answer or quote in answer):
                    ev_valid += 1

        lat = s_row.get("latency_s")
        if isinstance(lat, (int, float)) and math.isfinite(lat) and lat >= 0:
            latencies.append(float(lat))

        resp = s_row.get("response")
        if isinstance(resp, dict) and isinstance(resp.get("usage"), dict):
            try:
                total_cost_ninr += usage_cost_ninr(resp, include_gst=False)
            except ValueError:
                pass

        glm_awarded = None
        if glm_done and name in glm_done:
            glm_awarded = (glm_done[name].get("grade") or {}).get("awarded_marks")

        rows.append({
            "case": name,
            "status": s_row.get("status"),
            "expected": expected,
            "sarvam_awarded": awarded,
            "glm_vercel_awarded": glm_awarded,
            "abs_error": err,
            "exact_match": is_exact,
            "within_one": is_w1,
            "latency_s": lat,
        })

    n = len(abs_errors)
    sorted_lat = sorted(latencies)
    p95_idx = int(math.ceil(0.95 * len(sorted_lat))) - 1 if sorted_lat else 0
    return {
        "completed": len(sarvam_done),
        "expected": len(reference_jobs),
        "scored_count": n,
        "exact_agreement": round(exact / n, 4) if n else None,
        "within_one_agreement": round(within_one / n, 4) if n else None,
        "mae": round(sum(abs_errors) / n, 4) if n else None,
        "evidence_validity": round(ev_valid / ev_total, 4) if ev_total else None,
        "evidence_checked": ev_total,
        "latency_mean_s": round(sum(sorted_lat) / len(sorted_lat), 3) if sorted_lat else None,
        "latency_p95_s": round(sorted_lat[p95_idx], 3) if sorted_lat else None,
        "total_cost_inr_excl_gst": ninr_to_inr(total_cost_ninr),
        "cost_per_case_inr_excl_gst": ninr_to_inr(total_cost_ninr / len(sarvam_done))
        if sarvam_done else None,
        "cases": rows,
    }


def load_local_answers(answers_path, deduplicate_latest_success=True):
    """Read-only loader for locally generated answer JSONL files (e.g. gemma4:26b).

    Safely ignores incomplete/corrupted trailing lines when the background
    generator is still writing. Never regenerates or modifies the input file.
    Returns a dict keyed by question_id.
    """
    path = Path(answers_path)
    if not path.is_file():
        raise FileNotFoundError(f"local answers file not found: {path}")
    by_qid = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            row = json.loads(s)
        except json.JSONDecodeError:
            # Safe handling of a partially flushed line during concurrent writes.
            continue
        if not isinstance(row, dict):
            continue
        qid = row.get("question_id")
        if not qid:
            continue
        if deduplicate_latest_success:
            prev = by_qid.get(qid)
            if prev is None or row.get("status") == "success":
                by_qid[qid] = row
        else:
            by_qid[qid] = row
    return by_qid


def local_eval_root(split, model_slug="gemma4-26b", base=None):
    """Isolated directory for local model grades (strictly separate from API grades)."""
    root = LOCAL_GRADES_ROOT if base is None else Path(base)
    return root / model_slug / split


def _local_binding(qid, answer, scheme, split):
    return {
        "question_id": qid,
        "split": split,
        "config_version": CONFIG_VERSION,
        "config_sha256": CONFIG_SHA,
        "prompt_version": PROMPT_VERSION,
        "source_span_version": source_spans.VERSION,
        "answer_sha256": prod.sha(answer.encode("utf-8")),
        "rubric_sha256": prod.digest(scheme),
        "origin": "provisional_local",
    }


def _compatible_local_grade(path, binding):
    if not path.is_file():
        return None
    try:
        row = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    if isinstance(row, dict) and row.get("binding") == binding:
        return row
    return None


def inspect_local_answers(answers_path, audit, split="main", model_slug="gemma4-26b", base=None):
    """Inspect local answers and partition into deterministic, rubric, failed, and pending."""
    from ea465_objective import objective

    phase = "heldout" if split == "heldout" else "expanded"
    allowed_ids = audit.ids[phase]
    answers = load_local_answers(answers_path)
    out_root = local_eval_root(split, model_slug=model_slug, base=base)

    det_total = rub_total = 0
    det_ready = det_done = 0
    rub_ready = rub_done = 0
    failed = blank = missing = 0
    rub_pending = []
    det_pending = []
    in_tokens = []

    for qid in sorted(allowed_ids):
        scheme = audit.schemes[qid]
        question = audit.questions[qid]
        is_obj = bool(objective(question, scheme))
        if is_obj:
            det_total += 1
        else:
            rub_total += 1
        row = answers.get(qid)
        if row is None:
            missing += 1
            continue
        if row.get("status") != "success":
            failed += 1
            continue
        ans = row.get("answer") or ""
        if marker.is_blank_answer(ans):
            blank += 1
            continue
        binding = _local_binding(qid, ans, scheme, split)
        if is_obj:
            det_ready += 1
            if _compatible_local_grade(out_root / "deterministic" / f"{qid}.json", binding):
                det_done += 1
            else:
                det_pending.append((qid, row, binding))
        else:
            rub_ready += 1
            if _compatible_local_grade(out_root / "completed" / f"{qid}.json", binding):
                rub_done += 1
            else:
                rub_pending.append((qid, row, binding))
                in_tokens.append(max(1, (len(ans) // 4) + 1300))

    avg_in = sum(in_tokens) / len(in_tokens) if in_tokens else 1700
    est_pending_low = ninr_to_inr(int(len(rub_pending) * (avg_in * INPUT_RATE_NINR_PER_TOKEN + 400 * OUTPUT_RATE_NINR_PER_TOKEN)))
    est_pending_high = ninr_to_inr(int(len(rub_pending) * (avg_in * INPUT_RATE_NINR_PER_TOKEN + 800 * OUTPUT_RATE_NINR_PER_TOKEN)))
    return {
        "split": split,
        "answers_path": str(answers_path),
        "out_root": str(out_root),
        "totals": {"questions": len(allowed_ids), "deterministic": det_total, "rubric": rub_total},
        "available": {
            "deterministic_success": det_ready,
            "rubric_success": rub_ready,
            "failed": failed,
            "blank": blank,
            "not_generated_yet": missing,
        },
        "completed": {"deterministic": det_done, "rubric": rub_done},
        "pending": {"deterministic": len(det_pending), "rubric": len(rub_pending)},
        "estimated_pending_sarvam_inr_excl_gst": {"low": est_pending_low, "high": est_pending_high},
        "_det_pending": det_pending,
        "_rub_pending": rub_pending,
    }


def grade_local_deterministic(answers_path, audit, split="main", model_slug="gemma4-26b", base=None):
    """Run conservative deterministic objective grading locally at ₹0.00 API cost."""
    import ea465_live as live
    from ea465_objective import decision

    info = inspect_local_answers(answers_path, audit, split=split, model_slug=model_slug, base=base)
    out_root = Path(info["out_root"]) / "deterministic"
    out_root.mkdir(parents=True, exist_ok=True)
    graded = 0
    valid = 0
    manual_review = 0
    for qid, row, binding in info["_det_pending"]:
        scheme = audit.schemes[qid]
        res = decision(row["answer"], scheme)
        if res is None:
            status = "manual_review"
            awarded = None
            reason = "deterministic_abstain"
            manual_review += 1
        else:
            awarded, reason = res
            status = "valid"
            valid += 1
        max_marks = scheme.get("marks", 0)
        record = {
            "binding": binding,
            "origin": "provisional_local",
            "scoring_method": "deterministic",
            "status": status,
            "awarded_marks": awarded,
            "max_marks": max_marks,
            "reason": reason,
        }
        live.atomic(out_root / f"{qid}.json", record)
        graded += 1
    return {
        "split": split,
        "graded_this_run": graded,
        "valid": valid,
        "manual_review": manual_review,
        "already_done": info["completed"]["deterministic"],
        "out_dir": str(out_root),
    }


def local_progress_report(answers_path, audit, split="main", model_slug="gemma4-26b", base=None):
    """Read-only progress summary for local Gemma 4 26B evaluation."""
    info = inspect_local_answers(answers_path, audit, split=split, model_slug=model_slug, base=base)
    out_root = Path(info["out_root"])
    det_valid = det_mr = 0
    if (out_root / "deterministic").exists():
        for p in (out_root / "deterministic").glob("*.json"):
            try:
                r = json.loads(p.read_bytes())
                if r.get("status") == "valid":
                    det_valid += 1
                else:
                    det_mr += 1
            except (OSError, ValueError):
                pass
    rub_valid = rub_mr = 0
    latencies = []
    cost_ninr = 0
    if (out_root / "completed").exists():
        for p in (out_root / "completed").glob("*.json"):
            try:
                r = json.loads(p.read_bytes())
                if r.get("status") == "valid":
                    rub_valid += 1
                else:
                    rub_mr += 1
                lat = r.get("latency_s")
                if isinstance(lat, (int, float)) and math.isfinite(lat) and lat >= 0:
                    latencies.append(float(lat))
                c = r.get("cost_ninr_excl_gst")
                if type(c) is int:
                    cost_ninr += c
            except (OSError, ValueError):
                pass
    failed_files = len(list((out_root / "failures").glob("*.json"))) if (out_root / "failures").exists() else 0
    mean_lat = sum(latencies) / len(latencies) if latencies else None
    eta_min = round((info["pending"]["rubric"] * mean_lat) / 60.0, 1) if mean_lat else None
    return {
        "split": split,
        "origin": "provisional_local",
        "totals": info["totals"],
        "available": info["available"],
        "deterministic": {"done": info["completed"]["deterministic"], "pending": info["pending"]["deterministic"], "valid": det_valid, "manual_review": det_mr},
        "rubric_sarvam": {
            "done": info["completed"]["rubric"],
            "pending": info["pending"]["rubric"],
            "valid": rub_valid,
            "manual_review": rub_mr,
            "failed_attempts": failed_files,
            "cost_inr_excl_gst": ninr_to_inr(cost_ninr),
            "cost_inr_incl_gst": ninr_to_inr(int(cost_ninr * 1.18)),
            "latency_mean_s": round(mean_lat, 2) if mean_lat else None,
            "eta_min_for_available_pending": eta_min,
        },
        "estimated_pending_sarvam_inr_excl_gst": info["estimated_pending_sarvam_inr_excl_gst"],
    }


def compare_local_vs_api_gemma(audit, split="main", model_slug="gemma4-26b", base=None):
    """Compare local gemma4:26b grades against API gemma-4-26b on their common set."""
    import ea465_live as live

    out_root = local_eval_root(split, model_slug=model_slug, base=base)
    local_scores = {}
    for sub in ("deterministic", "completed"):
        d = out_root / sub
        if not d.exists():
            continue
        for p in d.glob("*.json"):
            try:
                r = json.loads(p.read_bytes())
                if r.get("status") != "valid":
                    continue
                marks = r.get("awarded_marks") if sub == "deterministic" else (r.get("grade") or {}).get("awarded_marks")
                if marks is not None:
                    local_scores[p.stem] = (float(marks), float(audit.schemes[p.stem]["marks"]), sub)
            except (OSError, ValueError, KeyError):
                pass

    # API gemma-4-26b V3 completed grades.
    api_scores = {}
    v3_root = live.LIVE / "vercel" / "boundless_reasoning_low_v3_spans_v1"
    if v3_root.exists():
        for p in v3_root.rglob(f"{split}/completed/gemma-4-26b__*.json"):
            qid = p.stem.split("__", 1)[1]
            try:
                r = json.loads(p.read_bytes())
                if r.get("status") == "valid":
                    marks = (r.get("grade") or {}).get("awarded_marks")
                    if marks is not None:
                        api_scores[qid] = (float(marks), float(audit.schemes[qid]["marks"]))
            except (OSError, ValueError, KeyError):
                pass

    common = sorted(set(local_scores) & set(api_scores))
    loc_earned = sum(local_scores[q][0] for q in common)
    api_earned = sum(api_scores[q][0] for q in common)
    possible = sum(local_scores[q][1] for q in common)
    by_subj = {}
    for q in common:
        subj = audit.questions[q].get("subject", "unknown")
        b = by_subj.setdefault(subj, {"n": 0, "local": 0.0, "api": 0.0, "possible": 0.0})
        b["n"] += 1
        b["local"] += local_scores[q][0]
        b["api"] += api_scores[q][0]
        b["possible"] += local_scores[q][1]
    for subj, b in by_subj.items():
        b["local_pct"] = round(100.0 * b["local"] / b["possible"], 2) if b["possible"] else None
        b["api_pct"] = round(100.0 * b["api"] / b["possible"], 2) if b["possible"] else None
    return {
        "split": split,
        "local_valid_count": len(local_scores),
        "api_valid_count": len(api_scores),
        "common_count": len(common),
        "local_common_pct": round(100.0 * loc_earned / possible, 2) if possible else None,
        "api_common_pct": round(100.0 * api_earned / possible, 2) if possible else None,
        "possible_marks_common": possible,
        "by_subject": by_subj,
    }


def eligible_local_rubric_cases(answers_path, audit, split="main"):
    """Return local answer cases that require rubric AI-judging (non-objective).

    Keeps Main (`expanded`) and 2026 Held-out (`heldout`) strictly separate.
    """
    from ea465_objective import objective
    phase = "heldout" if split == "heldout" else "expanded"
    allowed_ids = audit.ids[phase]
    answers = load_local_answers(answers_path)
    eligible = []
    skipped_objective = 0
    skipped_failed = 0
    skipped_wrong_split = 0
    for qid, row in sorted(answers.items()):
        if qid not in allowed_ids:
            skipped_wrong_split += 1
            continue
        if row.get("status") != "success" or marker.is_blank_answer(row.get("answer") or ""):
            skipped_failed += 1
            continue
        scheme = audit.schemes[qid]
        if objective({}, scheme):
            skipped_objective += 1
            continue
        eligible.append({
            "question_id": qid,
            "model": row.get("model_id", "gemma4:26b"),
            "split": split,
            "answer": row["answer"],
            "answer_sha256": prod.sha(row["answer"].encode("utf-8")),
            "rubric_sha256": prod.digest(scheme),
            "max_marks": scheme["marks"],
        })
    return {
        "split": split,
        "eligible": eligible,
        "counts": {
            "eligible_rubric": len(eligible),
            "skipped_objective": skipped_objective,
            "skipped_failed_or_blank": skipped_failed,
            "skipped_other_split": skipped_wrong_split,
        },
    }


def remaining_api_eligible(release, base=None):
    """Count remaining eligible API evaluations by model and split (read-only).

    Skips previously accepted compatible V3/V2/NVIDIA completed grades.
    """
    import ea465_live as live
    root = live.LIVE if base is None else Path(base)
    out = {}
    for split in ("main", "heldout"):
        queue = release.jobs[split]
        done_ids = set()
        for sub in (
            root / "vercel" / "boundless_reasoning_low_v3_spans_v1",
            root / "vercel" / "boundless_reasoning_low_v2_grouped_v2",
            root / "sarvam" / CONFIG_VERSION,
        ):
            if sub.exists():
                for p in sub.rglob(f"{split}/completed/*.json"):
                    done_ids.add(p.stem)
        nv_dir = root / split / "completed"
        if nv_dir.exists():
            for p in nv_dir.glob("*.json"):
                done_ids.add(p.stem)
        rem = [x for name, x in queue.items() if name not in done_ids]
        by_model = Counter(x["model"] for x in rem)
        total_by_model = Counter(x["model"] for x in queue.values())
        out[split] = {
            "queue_total": len(queue),
            "already_completed": len(queue) - len(rem),
            "remaining": len(rem),
            "by_model": {
                m: {"remaining": by_model.get(m, 0), "total": total_by_model[m]}
                for m in sorted(total_by_model)
            },
        }
    return out


# ---------------------------------------------------------------------------
# CLI (Default read-only: prepare / status / remaining / pilot-compare)
# ---------------------------------------------------------------------------

def main(argv=None):
    import ea465_live as live

    parser = argparse.ArgumentParser(description="Sarvam AI GLM 5.3 Flash V3 evaluator")
    parser.add_argument(
        "action",
        choices=(
            "prepare", "status", "reconcile", "replay-pilot", "remaining",
            "pilot", "pilot-compare",
            "local-status", "local-eval", "local-progress", "compare-gemma",
        ),
    )
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--budget-inr", type=float, default=5.0,
                        help="Hard cap in INR (default ₹5.00 for pilot)")
    parser.add_argument("--rpm", type=int, default=DEFAULT_RPM)
    parser.add_argument("--split", choices=("main", "heldout"), default="main")
    parser.add_argument("--answers", help="Path to local gemma4:26b answers.jsonl")
    parser.add_argument("--model-slug", default="gemma4-26b")
    parser.add_argument("--deterministic-only", action="store_true")
    parser.add_argument("--max-output-tokens", type=int, default=4096)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)

    release = live.Release().routed(PROVIDER, CONFIG_VERSION)
    root = live.route_root(release, live.LIVE)

    if args.action in ("local-status", "local-eval", "local-progress"):
        ans_path = Path(args.answers) if args.answers else LOCAL_ANSWERS_DEFAULTS[args.split]
        if args.action == "local-status":
            info = inspect_local_answers(ans_path, release.audit, split=args.split, model_slug=args.model_slug)
            info.pop("_det_pending", None)
            info.pop("_rub_pending", None)
            print(json.dumps(info, indent=2))
            return 0
        if args.action == "local-progress":
            print(json.dumps(local_progress_report(ans_path, release.audit, split=args.split, model_slug=args.model_slug), indent=2))
            return 0
        # local-eval: always run deterministic grading first (₹0.00 cost).
        det_summary = grade_local_deterministic(ans_path, release.audit, split=args.split, model_slug=args.model_slug)
        print("deterministic:", json.dumps(det_summary), flush=True)
        if args.deterministic_only:
            return 0
        if not args.live:
            parser.error("Live Sarvam evaluation requires --live (explicit approval required)")
        key = os.environ.get("SARVAM_API_KEY")
        if not key:
            parser.error("SARVAM_API_KEY environment variable is required")
        cap_ninr = int(Decimal(str(args.budget_inr)) * NINR_PER_INR)
        info = inspect_local_answers(ans_path, release.audit, split=args.split, model_slug=args.model_slug)
        pending_rub = info["_rub_pending"][:args.limit] if args.limit > 0 else info["_rub_pending"]
        out_root = Path(info["out_root"])
        limiter = RateLimiter(rpm=args.rpm)
        with _FileLock(out_root / "writer.lock", timeout=0):
            done_n = 0
            consecutive_rejections = 0
            rejection_counts = Counter()
            for qid, row, binding in pending_rub:
                scheme = release.audit.schemes[qid]
                q = release.audit.questions[qid]
                ans = row["answer"]
                cand = dict(question_id=qid, model_id=row.get("model_id", "gemma4:26b"),
                            answer=ans, status="success")
                items = marker.build_items(scheme)
                base_prompt = marker.build_batch_judge_prompt(
                    [dict(question=q, scheme=scheme, candidate=cand, items=items)], revised=True
                )
                prompt_text = source_spans.prompt(base_prompt, ans)
                body = payload({
                    "messages": [{"role": "user", "content": prompt_text}],
                    "max_tokens": args.max_output_tokens,
                })
                est_ninr = reserve_cost_ninr(body, include_gst_buffer=True)
                base_ticket = f"local/{args.model_slug}/{CONFIG_VERSION}/{args.split}/{qid}"
                ticket, attempt, _ = reserve_next_attempt(
                    base_ticket, est_ninr, cap_ninr=cap_ninr, stop_at_ninr=cap_ninr,
                    phase=f"local_{args.split}", name=qid, request=prod.digest(body),
                )
                pending_file = out_root / "inflight" / f"{qid}.json"
                live.atomic(pending_file, binding)
                t0 = time.monotonic()
                try:
                    response = send(body, key, limiter=limiter)
                except KeyboardInterrupt:
                    update_ledger(ticket, state=UNCERTAIN_TERMINAL, error="KeyboardInterrupt during HTTP request")
                    print("Interrupted safely; in-flight reservation held:", qid, flush=True)
                    return 130
                except SarvamPermanentError as exc:
                    if exc.unbilled:
                        update_ledger(ticket, state=REJECTED_UNBILLED, amount_ninr=0,
                                      reserved_amount_ninr=est_ninr, error=str(exc)[:150])
                    else:
                        update_ledger(ticket, state=BILLED_FAILED, error=str(exc)[:150])
                    live.atomic(out_root / "failures" / f"{qid}.attempt{attempt}.json",
                                {"binding": binding, "attempt": attempt, "reason": str(exc)[:150]})
                    pending_file.unlink(missing_ok=True)
                    print("Stopped permanently:", qid, str(exc), flush=True)
                    return 2
                except SarvamTransientError as exc:
                    update_ledger(ticket, state=UNCERTAIN_TERMINAL, error=str(exc)[:150])
                    live.atomic(out_root / "failures" / f"{qid}.attempt{attempt}.json",
                                {"binding": binding, "attempt": attempt, "reason": str(exc)[:150]})
                    print("Stopped on transient error (reservation held):", qid, str(exc), flush=True)
                    return 2
                latency_s = round(time.monotonic() - t0, 3)
                try:
                    cost_ex_ninr = usage_cost_ninr(response, body=body, include_gst=False)
                    cost_inc_ninr = usage_cost_ninr(response, body=body, include_gst=True)
                    source_span_raw = response["choices"][0]["message"]["content"]
                    resolved = source_spans.resolve(response, ans, items)
                    raw_content = resolved["choices"][0]["message"]["content"]
                    ev = marker.parse_batch_judge_response(
                        raw_content, ["CASE_1"], {"CASE_1": items}, grouped_credit=True
                    )["CASE_1"]
                    for item in ev:
                        quote = item.get("evidence")
                        if quote and (not isinstance(quote, str) or not quote.strip() or quote not in ans):
                            raise ValueError("unmatched evidence quote")
                    g = marker._ai_base_result(q, scheme, cand, MODEL, False, PROVIDER)
                    g["judge_prompt_version"] = PROMPT_VERSION
                    g = marker._apply_ai_evaluation(g, scheme, ev, resolved.get("usage", {}), grouped_credit=True)
                    g.update(batch_case_id="CASE_1", batch_question_ids=[qid],
                             raw_judge_response=raw_content, finish_reason="stop",
                             source_span_version=source_spans.VERSION,
                             source_span_raw_sha256=prod.sha(source_span_raw.encode("utf-8")),
                             origin="provisional_local")
                    status = "manual_review" if g["review_status"] == "manual_review" else "valid"
                    if status == "valid":
                        live.verify_grouped_credit_response(g, scheme, ans)
                except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                    reason_str = str(exc)[:150]
                    billed_ninr = est_ninr
                    try:
                        billed_ninr = usage_cost_ninr(response, body=body, include_gst=True)
                    except ValueError:
                        pass
                    update_ledger(ticket, state=BILLED_FAILED, amount_ninr=billed_ninr, error=reason_str)
                    live.atomic(out_root / "failures" / f"{qid}.attempt{attempt}.json",
                                {"binding": binding, "attempt": attempt, "reason": reason_str, "response": response})
                    pending_file.unlink(missing_ok=True)
                    consecutive_rejections += 1
                    rejection_counts[reason_str] += 1
                    print("Rejected:", qid, reason_str[:120], flush=True)
                    if (consecutive_rejections >= CONSECUTIVE_REJECTION_LIMIT
                            or rejection_counts[reason_str] >= IDENTICAL_FAILURE_LIMIT):
                        print("Quality circuit breaker tripped:", reason_str, flush=True)
                        return 2
                    continue

                consecutive_rejections = 0

                update_ledger(ticket, state="settled", amount_ninr=cost_inc_ninr,
                              latency_s=latency_s, status=status)
                record = {
                    "binding": binding,
                    "origin": "provisional_local",
                    "scoring_method": "ai_judge",
                    "status": status,
                    "grade": g,
                    "response": response,
                    "latency_s": latency_s,
                    "cost_ninr_excl_gst": cost_ex_ninr,
                    "cost_inr_incl_gst": ninr_to_inr(cost_inc_ninr),
                }
                live.atomic(out_root / "completed" / f"{qid}.json", record)
                pending_file.unlink(missing_ok=True)
                done_n += 1
                print(f"local-{args.split} {done_n}/{len(pending_rub)} {qid} {status} "
                      f"₹{ninr_to_inr(cost_inc_ninr):.5f} {latency_s:.2f}s", flush=True)
        print(json.dumps(local_progress_report(ans_path, release.audit, split=args.split, model_slug=args.model_slug), indent=2))
        return 0

    if args.action == "compare-gemma":
        print(json.dumps(compare_local_vs_api_gemma(release.audit, split=args.split, model_slug=args.model_slug), indent=2))
        return 0

    if args.action == "status":
        cap_ninr = int(Decimal(str(args.budget_inr)) * NINR_PER_INR)
        print(json.dumps({
            "provider": PROVIDER,
            "model": MODEL,
            "config_version": CONFIG_VERSION,
            "config_sha256": CONFIG_SHA,
            "endpoint": URL,
            "pricing_inr_per_1m_excl_gst": {
                "input": 13.50,
                "cached_input": 2.50,
                "output_incl_reasoning": 45.00,
            },
            "budget": budget_summary(cap_ninr=cap_ninr, stop_at_ninr=cap_ninr),
        }, indent=2))
        return 0

    if args.action == "reconcile":
        cap_ninr = int(Decimal(str(args.budget_inr)) * NINR_PER_INR)
        print(json.dumps(reconcile_ledger(cap_ninr=cap_ninr, stop_at_ninr=cap_ninr), indent=2))
        return 0

    if args.action == "replay-pilot":
        cap_ninr = int(Decimal(str(args.budget_inr)) * NINR_PER_INR)
        print(json.dumps(recover_pilot_failures(cap_ninr=cap_ninr, stop_at_ninr=cap_ninr), indent=2))
        return 0

    if args.action == "remaining":
        print(json.dumps(remaining_api_eligible(release), indent=2))
        return 0

    if args.action == "prepare":
        pilot = list(release.jobs["pilot"].values())
        pilot_path = root / ("pilot20-" + prod.digest(pilot) + ".json")
        live.freeze(pilot_path, json.dumps(pilot, indent=2).encode("utf-8"))
        # Estimate pilot cost conservatively (upper-bound reservation per case).
        est_ninr = sum(
            reserve_cost_ninr(release.prepare("pilot", name)[2], include_gst_buffer=True)
            for name in release.jobs["pilot"]
        )
        print(json.dumps({
            "pilot_manifest": str(pilot_path),
            "pilot_cases": len(pilot),
            "config_version": CONFIG_VERSION,
            "config_sha256": CONFIG_SHA,
            "worst_case_reservation_inr_incl_gst": ninr_to_inr(est_ninr),
            "hard_pilot_cap_inr": ninr_to_inr(PILOT_CAP_NINR),
        }, indent=2))
        return 0

    if args.action == "pilot-compare":
        sarvam_done = live.completed(release, "pilot", root)
        glm_release = live.Release().routed("vercel", "boundless_reasoning_low_v3_spans_v1")
        glm_root = live.route_root(glm_release, live.LIVE)
        glm_done = live.completed(glm_release, "pilot", glm_root) if (glm_root / "pilot/completed").exists() else None
        report = compare_pilot(sarvam_done, release.jobs["pilot"], glm_done=glm_done)
        print(json.dumps(report, indent=2))
        return 0

    if args.action == "pilot":
        if not args.live:
            parser.error("Live pilot requires --live (explicit approval required)")
        key = os.environ.get("SARVAM_API_KEY")
        if not key:
            parser.error("SARVAM_API_KEY environment variable is required")
        cap_ninr = int(Decimal(str(args.budget_inr)) * NINR_PER_INR)
        if cap_ninr > PILOT_CAP_NINR:
            parser.error(f"Pilot cap cannot exceed ₹{ninr_to_inr(PILOT_CAP_NINR):.2f}")

        limiter = RateLimiter(rpm=args.rpm)
        folder = root / "pilot"
        with _FileLock(root / "writer.lock", timeout=0):
            done = live.completed(release, "pilot", root)
            consecutive_rejections = 0
            rejection_counts = Counter()
            for name in release.jobs["pilot"]:
                if name in done:
                    continue
                prepared = release.prepare("pilot", name)
                _, _, body, _ = prepared
                binding = live.receipt("pilot", name, prepared, release=release,
                                       config=CONFIG_VERSION)
                est_ninr = reserve_cost_ninr(body, include_gst_buffer=True)
                base_ticket = f"{live.PIN}/{CONFIG_VERSION}/pilot/{name}"
                ticket, attempt, _ = reserve_next_attempt(
                    base_ticket, est_ninr,
                    cap_ninr=cap_ninr, stop_at_ninr=cap_ninr,
                    phase="pilot", name=name, request=binding["request"],
                )
                pending = folder / "inflight" / (name + ".json")
                live.atomic(pending, binding)
                t0 = time.monotonic()
                try:
                    response = send(body, key, limiter=limiter)
                except KeyboardInterrupt:
                    update_ledger(ticket, state=UNCERTAIN_TERMINAL, error="KeyboardInterrupt during HTTP request")
                    print("Interrupted safely; in-flight reservation held:", name, flush=True)
                    return 130
                except SarvamPermanentError as exc:
                    if exc.unbilled:
                        update_ledger(ticket, state=REJECTED_UNBILLED, amount_ninr=0,
                                      reserved_amount_ninr=est_ninr, error=str(exc)[:150])
                    else:
                        update_ledger(ticket, state=BILLED_FAILED, error=str(exc)[:150])
                    live.atomic(folder / "failures" / f"{name}.attempt{attempt}.json",
                                {"binding": binding, "attempt": attempt, "reason": str(exc)[:150]})
                    pending.unlink(missing_ok=True)
                    print("Stopped permanently:", name, str(exc), flush=True)
                    return 2
                except SarvamTransientError as exc:
                    update_ledger(ticket, state=UNCERTAIN_TERMINAL, error=str(exc)[:150])
                    live.atomic(folder / "failures" / f"{name}.attempt{attempt}.json",
                                {"binding": binding, "attempt": attempt, "reason": str(exc)[:150]})
                    print("Stopped on transient error (reservation held):", name, str(exc), flush=True)
                    return 2
                latency_s = round(time.monotonic() - t0, 3)
                try:
                    actual_ninr = usage_cost_ninr(response, body=body, include_gst=True)
                    status, grade = live.evaluate(release, "pilot", prepared, response,
                                                  config=CONFIG_VERSION)
                except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                    reason_str = str(exc)[:150]
                    billed_ninr = est_ninr
                    try:
                        billed_ninr = usage_cost_ninr(response, body=body, include_gst=True)
                    except ValueError:
                        pass
                    update_ledger(ticket, state=BILLED_FAILED, amount_ninr=billed_ninr, error=reason_str)
                    live.atomic(folder / "failures" / f"{name}.attempt{attempt}.json",
                                {"binding": binding, "attempt": attempt, "reason": reason_str, "response": response})
                    pending.unlink(missing_ok=True)
                    consecutive_rejections += 1
                    rejection_counts[reason_str] += 1
                    print("Rejected:", name, reason_str[:120], flush=True)
                    if (consecutive_rejections >= CONSECUTIVE_REJECTION_LIMIT
                            or rejection_counts[reason_str] >= IDENTICAL_FAILURE_LIMIT):
                        print("Quality circuit breaker tripped:", reason_str, flush=True)
                        return 2
                    continue

                consecutive_rejections = 0

                update_ledger(ticket, state="settled", amount_ninr=actual_ninr,
                              latency_s=latency_s, status=status)
                record = {
                    "binding": binding,
                    "status": status,
                    "grade": grade,
                    "response": response,
                    "latency_s": latency_s,
                    "cost_inr_incl_gst": ninr_to_inr(actual_ninr),
                }
                live.atomic(folder / "completed" / (name + ".json"), record)
                pending.unlink(missing_ok=True)
                done[name] = record
                print(f"pilot {len(done)}/{len(release.jobs['pilot'])} {name} {status} "
                      f"₹{ninr_to_inr(actual_ninr):.5f} {latency_s:.2f}s", flush=True)

        glm_release = live.Release().routed("vercel", "boundless_reasoning_low_v3_spans_v1")
        glm_root = live.route_root(glm_release, live.LIVE)
        glm_done = live.completed(glm_release, "pilot", glm_root) if (glm_root / "pilot/completed").exists() else None
        report = compare_pilot(done, release.jobs["pilot"], glm_done=glm_done)
        print(json.dumps(report, indent=2))
        return 0 if report["completed"] == len(release.jobs["pilot"]) else 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
