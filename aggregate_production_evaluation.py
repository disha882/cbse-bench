#!/usr/bin/env python3
"""Aggregate CBSE-Bench production evaluation results (GLM 5.3 Flash primary judge).

Offline, read-only: reads scores.jsonl grade files and writes
data/results/production_evaluation_summary.json. Does not modify run data.
"""
from __future__ import annotations

import json
import hashlib
from collections import defaultdict, Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "results" / "production_evaluation_summary.json"

MODEL_KEYS = [
    "gemini-3.5-flash-lite",
    "gpt-oss-120b",
    "gpt-oss-20b",
    "mistral-small-3.1",
    "llama-4-scout",
    "meta-muse-ember",
    "gemma-4-26b",
    "glm-4.7-flash",
    "nemotron-lightning",
    "minimax-m3.1-flash",
]

JUDGE_MODEL = "z-ai/glm-5.3-flash"


def load_jsonl(p):
    if not p or not Path(p).exists():
        return []
    out = []
    for line in Path(p).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except Exception:
                pass
    return out


def is_valid(r):
    return bool(r.get("counts_toward_performance"))


def aggregate_phase(phase_suffix, benchmark_path):
    bench_rows = load_jsonl(benchmark_path)
    meta = {r.get("id"): r for r in bench_rows if r.get("id")}
    models_out = {}
    failure_counter = Counter()
    for key in MODEL_KEYS:
        run_dir = DATA / "grades" / "glm-5.3-flash" / f"{key}_{phase_suffix}"
        scores = load_jsonl(run_dir / "scores.jsonl")
        # dedup by question_id, prefer valid
        by_q = {}
        for r in scores:
            if r.get("mock") or r.get("answer_mock"):
                continue
            qid = r.get("question_id")
            if not qid:
                continue
            existing = by_q.get(qid)
            if existing is None or (is_valid(r) and not is_valid(existing)):
                by_q[qid] = r
        valid = [r for r in by_q.values() if is_valid(r)]
        marks = sum(float(r.get("awarded_marks", 0)) for r in valid)
        maxm = sum(float(r.get("max_marks", 0)) for r in valid)
        # subject-wise
        subj = defaultdict(lambda: {"questions": 0, "valid": 0, "marks": 0.0, "max": 0.0})
        qtype = defaultdict(lambda: {"questions": 0, "valid": 0, "marks": 0.0, "max": 0.0})
        for r in by_q.values():
            qid = r.get("question_id")
            m = meta.get(qid, {})
            subject = m.get("subject") or "unknown"
            t = m.get("type") or r.get("type") or "unknown"
            v = is_valid(r)
            awarded = float(r.get("awarded_marks", 0)) if v else 0.0
            mx = float(r.get("max_marks", 0)) if v else 0.0
            for bucket, keyname in ((subj, subject), (qtype, t)):
                bucket[keyname]["questions"] += 1
                if v:
                    bucket[keyname]["valid"] += 1
                    bucket[keyname]["marks"] += awarded
                    bucket[keyname]["max"] += mx
            if not v:
                failure_counter[str(r.get("review_status") or "unknown")] += 1

        def finalize(b):
            out = {}
            for k, v in b.items():
                mm = v["max"]
                out[k] = {
                    "questions": v["questions"],
                    "valid": v["valid"],
                    "marks_earned": round(v["marks"], 2),
                    "max_marks": round(mm, 2),
                    "score_pct": round(v["marks"] / mm * 100.0, 2) if mm else None,
                }
            return dict(sorted(out.items()))

        models_out[key] = {
            "grades_total": len(by_q),
            "valid_grades": len(valid),
            "marks_earned": round(marks, 2),
            "max_marks": round(maxm, 2),
            "score_pct": round(marks / maxm * 100.0, 2) if maxm else None,
            "failed_unresolved": len(by_q) - len(valid),
            "manual_review": sum(1 for r in by_q.values() if r.get("review_status") == "manual_review"),
            "subject_breakdown": finalize(subj),
            "type_breakdown": finalize(qtype),
        }
    return {
        "models": models_out,
        "failure_categories": dict(sorted(failure_counter.items())),
        "benchmark": str(benchmark_path),
        "question_count": len(bench_rows),
    }


def main():
    DATA.joinpath("results").mkdir(parents=True, exist_ok=True)
    main_phase = aggregate_phase("v3", ROOT / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl")
    # fallback: if no _v3 grades, try _initial (2435 phase) not needed for full benchmark
    heldout_phase = aggregate_phase("heldout", ROOT / "data" / "benchmark" / "v3_heldout2026" / "benchmark.jsonl")

    # Held-out comparison: per-model score_pct main vs heldout
    comparison = {}
    for key in MODEL_KEYS:
        m_main = main_phase["models"].get(key, {}).get("score_pct")
        m_hold = heldout_phase["models"].get(key, {}).get("score_pct")
        comparison[key] = {
            "main_score_pct": m_main,
            "heldout_score_pct": m_hold,
            "delta": (round(m_hold - m_main, 2) if (m_main is not None and m_hold is not None) else None),
        }

    summary = {
        "judge_model": JUDGE_MODEL,
        "judge_provider": "nvidia",
        "platform": "NVIDIA NIM",
        "main_phase": main_phase,
        "heldout_phase": heldout_phase,
        "heldout_comparison": comparison,
        "reuse_rules": ["question_id", "candidate answer", "marking scheme", "evaluator config"],
        "exclusions": ["invalid", "mock", "duplicate", "unresolved"],
    }
    OUT.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print("written", OUT)


if __name__ == "__main__":
    raise SystemExit(main())
