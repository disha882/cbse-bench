"""Evidence-gated repair for reservations from the isolated Gonka DNS-failure run."""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "data" / "results" / "attempt_detection_pilot_gonkabroker" / "output" / "glm-5.3-flash"


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_atomic(path: Path, data) -> None:
    temp = path.with_name(path.name + ".reconcile.tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def reconcile(out_dir: Path, *, apply: bool = False) -> dict:
    manifest = _read(out_dir / "run_manifest.json")
    scores = [json.loads(line) for line in (out_dir / "scores.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    quota_path = out_dir / "quota_state.json"
    session_path = out_dir / "session_usage.json"
    quota = _read(quota_path)
    session = _read(session_path)

    if (manifest.get("judge_provider") != "gonkabroker" or
            manifest.get("judge_model") != "zai-org/GLM-5.3-Flash" or
            manifest.get("zero_budget") is not True or
            manifest.get("max_cumulative_tokens") != 10000 or
            manifest.get("processed_this_run") != 3 or
            manifest.get("cumulative_tokens") != 0 or len(scores) != 3):
        raise ValueError("run manifest does not match the expected isolated three-case Gonka pilot")
    for row in scores:
        usage = row.get("token_usage") or {}
        status = str(row.get("error_status") or "").lower()
        if (row.get("judge_provider") != "gonkabroker" or
                row.get("judge_model_id") != "zai-org/GLM-5.3-Flash" or
                row.get("review_status") != "judge_error" or
                int(usage.get("total") or 0) != 0 or
                not ("getaddrinfo failed" in status or "name or service not known" in status)):
            raise ValueError("every score must prove a pre-send DNS failure with zero reported usage")

    scope_key = "gonkabroker::attempt-detection-pilot::zai-org/GLM-5.3-Flash"
    record = (quota.get("scopes") or {}).get(scope_key)
    aggregate = session.get("aggregate") or {}
    session_record = (aggregate.get("by_scope") or {}).get(scope_key)
    if not isinstance(record, dict) or not isinstance(session_record, dict):
        raise ValueError("matching isolated quota and session scopes are required")
    requests = len(scores)
    reserved_tokens = int(record.get("tokens_today", 0) or 0)
    if (record.get("provider_daily_exhausted") is True or
            int(record.get("requests_today", 0) or 0) != requests or
            int(session_record.get("requests", 0) or 0) != requests or
            int(session_record.get("tokens", 0) or 0) != reserved_tokens or
            int(aggregate.get("requests", 0) or 0) != requests or
            int(aggregate.get("tokens", 0) or 0) != reserved_tokens or
            not 0 < reserved_tokens <= 10000):
        raise ValueError("quota and session aggregates do not exactly match the confirmed failed attempts")

    result = {"status": "dry_run" if not apply else "reconciled",
              "scope": scope_key, "released_requests": requests,
              "released_tokens": reserved_tokens, "provider_daily_exhausted": False}
    if not apply:
        return result

    record["requests_today"] = max(0, int(record.get("requests_today", 0) or 0) - requests)
    record["tokens_today"] = max(0, int(record.get("tokens_today", 0) or 0) - reserved_tokens)
    if time.time() - float(record.get("minute_start", 0.0) or 0.0) < 60:
        record["requests_this_minute"] = max(0, int(record.get("requests_this_minute", 0) or 0) - requests)
        record["tokens_this_minute"] = max(0, int(record.get("tokens_this_minute", 0) or 0) - reserved_tokens)
    record["daily_exhausted"] = False
    session_record["requests"] = max(0, int(session_record.get("requests", 0) or 0) - requests)
    session_record["tokens"] = max(0, int(session_record.get("tokens", 0) or 0) - reserved_tokens)
    aggregate["requests"] = max(0, int(aggregate.get("requests", 0) or 0) - requests)
    aggregate["tokens"] = max(0, int(aggregate.get("tokens", 0) or 0) - reserved_tokens)

    _write_atomic(quota_path, quota)
    _write_atomic(session_path, session)
    _write_atomic(out_dir / "quota_reconciliation.json", {
        **result,
        "evidence": "all three score rows show pre-send DNS failure and zero tokens; isolated quota/session counters match exactly",
        "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--apply", action="store_true", help="Apply the evidence-checked reservation release")
    args = parser.parse_args(argv)
    result = reconcile(args.out_dir, apply=args.apply)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
