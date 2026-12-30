"""One-shot, isolated compact BeatAPI diagnostic; no automatic retry/resume."""
import argparse
import json
import os
import urllib.error
from pathlib import Path

import ea465_beatapi as beat
import ea465_compact_retry_preview as compact
import ea465_live as live
from quota_limiter import (DailyQuotaExhausted, ProviderQuotaExhausted,
                           _FileLock)

CONFIG_VERSION = compact.CONFIG_VERSION
ROOT = live.LIVE / "beatapi" / CONFIG_VERSION
SHARED_QUOTA_ROOT = live.LIVE / "beatapi" / beat.CONFIG_VERSION
NAME = compact.CASE


def prepared_request(release):
    job, candidate, _v2_body, _v2_tokens = release.prepare("pilot", NAME)
    body = compact.compact_body(release, NAME)
    estimate = max(1, len(body["messages"][0]["content"]) // 4) + body["max_tokens"]
    return (job, candidate, body, estimate)


def usage_total(response):
    usage = response.get("usage") if isinstance(response, dict) else None
    if not isinstance(usage, dict):
        return None
    total = usage.get("total_tokens")
    if type(total) is int and total > 0:
        return total
    prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if type(prompt) is int and type(completion) is int and prompt >= 0 and completion >= 0:
        return prompt + completion
    return None


def run_once(release, adapter, root=ROOT, send=None, confirmed=False):
    """Send exactly one call after explicit CLI confirmation; save every outcome."""
    if not confirmed:
        raise PermissionError("one-request confirmation required")
    root = Path(root)
    result_path = root / "result.json"
    inflight_path = root / "inflight.json"
    if result_path.exists() or inflight_path.exists():
        raise ValueError("diagnostic already attempted or unresolved; do not retry")
    prepared = prepared_request(release)
    job, candidate, body, estimated = prepared
    if body["model"] != beat.MODEL or body["max_tokens"] != 4096:
        raise ValueError("compact diagnostic request identity/cap mismatch")
    prompt_hash = live.prod.sha(body["messages"][0]["content"].encode())
    binding = dict(config_version=CONFIG_VERSION, snapshot=live.PIN, case=NAME,
                   job_sha256=live.prod.digest(job),
                   candidate_sha256=live.prod.digest(candidate),
                   rubric_sha256=job["rubric_sha256"], prompt_sha256=prompt_hash,
                   request_sha256=live.prod.digest(body), output_cap=4096)
    atomic = live.atomic
    # Match the benchmark's shared writer lock, shared BeatAPI quota ledger and
    # shared cooldown. This prevents the diagnostic bypassing V2 account limits.
    with _FileLock(live.LIVE / "writer.lock", timeout=0):
        if result_path.exists() or inflight_path.exists():
            raise ValueError("diagnostic already attempted or unresolved; do not retry")
        adapter.acquire(beat.MODEL, estimated, beat.LIMITS)
        atomic(inflight_path, {"binding": binding, "reserved_tokens": estimated})
        raw = None
        reason = None
        grade_status = None
        grade = None
        error = None
        try:
            raw = (send or adapter.send)(body)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError,
                ValueError, UnicodeError) as exc:
            reason = "transport_or_decode_failure"
            error = {"type": type(exc).__name__, "message": str(exc)[:500]}
        else:
            actual = usage_total(raw)
            if actual is not None:
                adapter.reconcile(beat.MODEL, estimated_tokens=estimated,
                                  actual_tokens=actual, limits=beat.LIMITS)
            try:
                grade_status, grade = live.evaluate(release, "pilot", prepared, raw)
            except (ValueError, KeyError, IndexError, TypeError, AttributeError,
                    StopIteration) as exc:
                reason = "strict_v7_validation_failed"
                error = {"type": type(exc).__name__, "message": str(exc)[:500]}
        choices = raw.get("choices") if isinstance(raw, dict) else None
        finish = choices[0].get("finish_reason") if choices and isinstance(choices[0], dict) else None
        record = dict(binding=binding, status=(grade_status if reason is None else "rejected"),
                      rejection_reason=reason, error=error, raw_response=raw,
                      usage=(raw.get("usage") if isinstance(raw, dict) else None),
                      finish_reason=finish, grade=grade, reserved_tokens=estimated)
        atomic(result_path, record)
        inflight_path.unlink()
        return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-one-request", action="store_true")
    args = parser.parse_args(argv)
    if not (args.live and args.confirm_one_request):
        parser.error("requires --live --confirm-one-request; this command sends one request")
    key = os.environ.get("BEATAPI_API_KEY")
    if not key:
        parser.error("BEATAPI_API_KEY is required")
    release = live.Release().routed("beatapi")
    adapter = beat.FreeTransport(key, SHARED_QUOTA_ROOT)
    try:
        record = run_once(release, adapter, confirmed=True)
    except (DailyQuotaExhausted, ProviderQuotaExhausted, TimeoutError) as exc:
        parser.exit(2, f"No request sent: {type(exc).__name__}: {exc}\n")
    print(json.dumps({"status": record["status"], "finish_reason": record["finish_reason"],
                      "prompt_sha256": record["binding"]["prompt_sha256"],
                      "result_path": str(ROOT / "result.json")}, ensure_ascii=False))
    return 0 if record["status"] in ("valid", "manual_review") else 2


if __name__ == "__main__":
    raise SystemExit(main())
