#!/usr/bin/env python3
"""Controlled-case evaluation runner for CBSE-Bench.

Evaluates every controlled answer in data/controlled_answers.json independently,
preserving case_id and original question_id. Supports individual judging and
batch sizes 5/10/20, mock and dry-run modes, checkpointing and resume.

Offline by default (mock). No real API calls unless explicitly configured.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import auto_marker as am
import judge_comparison as jc

ROOT = Path(__file__).resolve().parent


def load_benchmark_map(path: Path) -> Dict[str, Dict[str, Any]]:
    out = {}
    for row in am.load_jsonl(path):
        out[row.get("id") or row.get("question_id")] = row
    return out


def build_cases(controlled: List[Dict[str, Any]],
               benchmark_map: Dict[str, Dict[str, Any]],
               marking_map: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    cases = []
    for c in controlled:
        cid = c["case_id"]
        qid = c["question_id"]
        q = dict(benchmark_map[qid])  # copy
        q["id"] = cid
        q["_original_question_id"] = qid
        scheme = dict(marking_map[qid])  # copy
        scheme["id"] = cid
        candidate = {
            "question_id": cid,
            "model_id": f"controlled_{c.get('variant', 'variant')}",
            "answer": c.get("model_answer", ""),
            "status": "success",
        }
        cases.append({
            "case_id": cid,
            "question_id": qid,
            "variant": c.get("variant"),
            "question": q,
            "scheme": scheme,
            "candidate": candidate,
            "expected_marks": float(c.get("expected_marks", 0)),
            "expected_method": c.get("method"),
            "controlled": c,
        })
    return cases


def write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def postprocess(result: Dict[str, Any], case: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(result)
    result["case_id"] = case["case_id"]
    result["question_id"] = case["question_id"]
    result["variant"] = case["variant"]
    result["expected_marks"] = case["expected_marks"]
    result["expected_method"] = case["expected_method"]
    # keep original auto-marker question_id (case_id) as scored_question_id for traceability
    result["scored_question_id"] = case["case_id"]
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Controlled-case evaluation runner")
    ap.add_argument("--controlled-answers", default="data/controlled_answers_v2.json")
    ap.add_argument("--benchmark", default="data/runs/pilot/pilot_benchmark.jsonl")
    ap.add_argument("--marking-schemes", default="data/runs/pilot/pilot_marking_schemes.jsonl")
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--judge-model", default="gemini-3.1-flash-lite")
    ap.add_argument("--judge-provider", default="gemini")
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--batch-size", type=int, default=1)
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--zero-budget", action="store_true")
    ap.add_argument("--confirm-free-tier", action="store_true")
    ap.add_argument("--rpm", type=int, default=None)
    ap.add_argument("--tpm", type=int, default=None)
    ap.add_argument("--rpd", type=int, default=None)
    ap.add_argument("--quota-state", default="data/quota_state.json")
    ap.add_argument("--max-retries", type=int, default=3)
    ap.add_argument("--request-timeout", type=float, default=None,
                    help="HTTP request timeout in seconds (default 180 for NVIDIA, 120 otherwise)")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-output-tokens", type=int, default=2048)
    ap.add_argument("--expected-benchmark-hash", default=None)
    ap.add_argument("--expected-marking-hash", default=None)
    args = ap.parse_args(argv)

    controlled_path = Path(args.controlled_answers)
    bench_path = Path(args.benchmark)
    mark_path = Path(args.marking_schemes)
    controlled = jc.load_controlled_answers(controlled_path)
    benchmark_map = load_benchmark_map(bench_path)
    marking_map = {r["id"]: r for r in am.load_jsonl(mark_path)}

    cases = build_cases(controlled, benchmark_map, marking_map)
    if args.limit and args.limit > 0:
        cases = cases[:args.limit]

    # hash verification (uses manifest if present)
    manifest_path = bench_path.parent / "selection_manifest.json"
    hashes = am.verify_hashes(bench_path, mark_path, args.expected_benchmark_hash,
                              args.expected_marking_hash, manifest_path)

    # out dir
    if args.out_dir:
        out_dir = Path(args.out_dir)
    else:
        out_dir = Path("data/runs/controlled_evaluation") / args.judge_model
        ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        out_dir = out_dir / ts
    out_dir.mkdir(parents=True, exist_ok=True)
    scores_path = out_dir / "scores.jsonl"
    checkpoint_path = out_dir / "checkpoint.json"
    run_manifest_path = out_dir / "run_manifest.json"

    judge_provider = str(args.judge_provider or "gemini").strip().lower()
    if judge_provider == "nvidia" and not args.mock and not args.dry_run:
        import os
        if not os.getenv("NVIDIA_API_KEY"):
            print("error: NVIDIA_API_KEY is not set")
            return 2

    # zero-budget validation
    zero_budget = bool(args.zero_budget)
    if zero_budget:
        if not args.confirm_free_tier:
            print("error: --zero-budget requires --confirm-free-tier")
            return 2
        if args.judge_model not in am.FREE_TIER_MODELS:
            print(f"error: judge model not verified as free-tier: {args.judge_model}")
            return 2
        if not args.mock and not args.dry_run:
            if args.rpm is None or args.tpm is None or args.rpd is None:
                print("error: --zero-budget real runs require --rpm, --tpm and --rpd")
                return 2

    # resume
    completed: set[str] = set()
    cumulative_tokens = 0
    if args.resume and checkpoint_path.exists():
        cp = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        completed = set(cp.get("completed", []))
    existing_scores: List[Dict[str, Any]] = []
    if scores_path.exists():
        existing_scores = am.load_jsonl(scores_path)
        existing_scores = am.deduplicate_scores(existing_scores)
        for r in existing_scores:
            qid = r.get("case_id") or r.get("question_id")
            if not qid:
                continue
            if r.get("review_status") in am.FAILED_JUDGE_REVIEW_STATUSES:
                completed.discard(qid)
            else:
                completed.add(qid)
    if scores_path.exists() and not args.resume and not args.force and not args.dry_run:
        print(f"error: output exists: {scores_path} (use --resume or --force)")
        return 2

    quota_limiter = None
    quota_limits = None
    if zero_budget and not args.mock:
        from quota_limiter import QuotaLimiter
        import os as _os
        if judge_provider == "nvidia":
            _api_key = _os.getenv("NVIDIA_API_KEY")
            quota_limiter = QuotaLimiter(args.quota_state, provider="nvidia", project="default", api_key=_api_key)
        else:
            quota_limiter = QuotaLimiter(args.quota_state)
        quota_limits = {"rpm": args.rpm, "tpm": args.tpm, "rpd": args.rpd}

    if args.request_timeout is None:
        args.request_timeout = 180.0 if judge_provider == "nvidia" else 120.0
    judge_kwargs = dict(max_retries=args.max_retries, temperature=args.temperature,
                       max_output_tokens=args.max_output_tokens,
                       quota_limiter=quota_limiter, limits=quota_limits,
                       judge_provider=judge_provider,
                       request_timeout=args.request_timeout,
                       base_url=(args.base_url or ("https://integrate.api.nvidia.com/v1" if judge_provider == "nvidia" else None)))

    pending = [c for c in cases if c["case_id"] not in completed]

    all_score_records: List[Dict[str, Any]] = list(existing_scores)
    processed = 0
    stopped_reason = None
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    processing_batches = 0
    estimated_api_requests = 0
    actual_api_requests = 0
    request_count = 0
    timeout_errors_this_run = 0
    retry_attempts_this_run = 0
    request_durations_this_run = []
    consecutive_failures = 0
    MAX_CONSECUTIVE_FAILURES = 5
    try:
        for start in range(0, len(pending), args.batch_size):
            chunk = pending[start:start + args.batch_size]
            questions = [c["question"] for c in chunk]
            marking_by_id = {c["case_id"]: c["scheme"] for c in chunk}
            answers_by_id = {c["case_id"]: c["candidate"] for c in chunk}

            batch_kwargs = dict(judge_kwargs)
            batch_kwargs.pop("max_output_tokens", None)
            processing_batches += 1
            has_ai = any(am.question_requires_ai_judge(c["question"], c["scheme"], c["candidate"]) for c in chunk)
            if has_ai:
                estimated_api_requests += 1
            if has_ai and not args.mock and not args.dry_run:
                actual_api_requests += 1
            batch_results = am.score_batch(
                questions, marking_by_id, answers_by_id, judge_model=args.judge_model,
                mock=args.mock, dry_run=args.dry_run, max_output_tokens=args.max_output_tokens,
                **batch_kwargs)
            for q, case, result in zip(questions, chunk, batch_results):
                r = postprocess(result, case)
                cumulative_tokens += int(r.get("token_usage", {}).get("total", 0))
                retry_attempts_this_run += int(r.get("request_attempts", 0) or 0)
                duration = r.get("request_duration_seconds")
                if duration is not None:
                    request_durations_this_run.append(duration)
                if r.get("review_status") == "judge_error" and "timeout" in str(r.get("error_status", "")).lower():
                    timeout_errors_this_run += 1
                if r.get("review_status") == "judge_error":
                    consecutive_failures += 1
                else:
                    consecutive_failures = 0
                if not args.dry_run:
                    qid = case["case_id"]
                    all_score_records = [x for x in all_score_records
                                         if (x.get("case_id") or x.get("question_id")) != qid]
                    all_score_records.append(r)
                    am.write_scores(scores_path, all_score_records)
                    if r.get("review_status") not in am.FAILED_JUDGE_REVIEW_STATUSES:
                        completed.add(qid)
                    else:
                        completed.discard(qid)
                    cp = {"completed": sorted(completed), "cumulative_tokens": cumulative_tokens,
                          "benchmark_hash": hashes["benchmark.jsonl"], "marking_hash": hashes["marking_schemes.jsonl"],
                          "judge_model": args.judge_model}
                    am.write_checkpoint(checkpoint_path, cp)
                processed += 1
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    stopped_reason = "consecutive_provider_failures"
                if r.get("review_status") == "judge_error":
                    err = str(r.get("error_status", "")).lower()
                    if (any(k in err for k in ("auth", "401", "403", "invalid request", "400", "404", "422"))
                            and "json_validate_failed" not in err
                            and "failed to validate json" not in err):
                        stopped_reason = "permanent_judge_error"
                if stopped_reason:
                    break
            if stopped_reason:
                break
            if not args.dry_run and getattr(args, "sleep", 0) and args.sleep > 0:
                time.sleep(args.sleep)
    except KeyboardInterrupt:
        stopped_reason = "interrupted"
        if not args.dry_run:
            am.write_scores(scores_path, all_score_records)
            cp = {"completed": sorted(completed), "cumulative_tokens": cumulative_tokens,
                  "benchmark_hash": hashes["benchmark.jsonl"], "marking_hash": hashes["marking_schemes.jsonl"],
                  "judge_model": args.judge_model}
            am.write_checkpoint(checkpoint_path, cp)

    # metrics
    if not args.dry_run and scores_path.exists():
        score_rows = am.load_jsonl(scores_path)
        metrics = jc.compute_controlled_metrics(score_rows, controlled)
        (out_dir / "controlled_metrics.json").write_text(
            json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"controlled comparison: total={metrics['total_compared']} "
              f"exact={metrics['exact_agreement']} within1={metrics['within_one_mark']} "
              f"mae={metrics['mean_absolute_error']}")
    else:
        metrics = None

    manifest = {
        "judge_model": args.judge_model,
        "judge_provider": judge_provider,
        "mock": args.mock,
        "dry_run": args.dry_run,
        "batch_size": args.batch_size,
        "zero_budget": zero_budget,
        "controlled_answers": str(controlled_path),
        "benchmark": str(bench_path),
        "marking_schemes": str(mark_path),
        "benchmark_hash": hashes["benchmark.jsonl"],
        "marking_hash": hashes["marking_schemes.jsonl"],
        "started_at": started_at,
        "finished_at": time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime()),
        "processed_this_run": processed,
        "completed_total": len(completed),
        "total_cases": len(cases),
        "cumulative_tokens": cumulative_tokens,
        "processing_batches": processing_batches,
        "estimated_api_requests": estimated_api_requests,
        "actual_api_requests": actual_api_requests,
        "request_count": estimated_api_requests,
        "prompt_version": am.PROMPT_VERSION,
        "scoring_engine_version": am.SCORING_ENGINE_VERSION,
        "stopped_reason": stopped_reason,
        "recovery_state": "interrupted" if stopped_reason == "interrupted" else ("stopped" if stopped_reason else "completed"),
        "timeout_errors": timeout_errors_this_run,
        "retry_attempts": retry_attempts_this_run,
        "request_durations": request_durations_this_run,
    }
    run_manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print(f"processed {processed} this run; completed total {len(completed)}/{len(cases)}")
    print(f"processing_batches: {processing_batches}; estimated_api_requests: {estimated_api_requests}; actual_api_requests: {actual_api_requests}; tokens: {cumulative_tokens}")
    print(f"outputs: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())