#!/usr/bin/env python3
"""Offline validation for the CBSE-Bench production evaluation pipeline.

Does not make API calls or modify data.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import progress_aggregation as pa


def main() -> int:
    errors = []
    # Benchmark files
    for p in ("data/benchmark/v3_full2000/benchmark.jsonl",
              "data/benchmark/v3_full2000/marking_schemes.jsonl",
              "data/benchmark/v3_heldout2026/benchmark.jsonl",
              "data/benchmark/v3_heldout2026/marking_schemes.jsonl"):
        if not (ROOT / p).exists():
            errors.append(f"missing: {p}")

    # Eligible counts
    try:
        import migration_utils as mu
        eligible = mu.eligible_question_ids(ROOT)
        heldout = mu.reserved_2026_question_ids(ROOT)
        if len(eligible) != 1670:
            errors.append(f"eligible count {len(eligible)} != 1670")
        if len(heldout) != 330:
            errors.append(f"heldout count {len(heldout)} != 330")
    except Exception as e:
        errors.append(f"migration_utils error: {e}")

    # Workload
    try:
        wl = pa.production_eval_workload()
        if wl["total_scorable_questions"] != 10 * (1670 + 330):
            errors.append(f"workload {wl['total_scorable_questions']} unexpected")
        if wl["judge_model"] != "z-ai/glm-5.3-flash":
            errors.append("judge model mismatch")
    except Exception as e:
        errors.append(f"workload error: {e}")

    # Free-tier check
    try:
        import auto_marker as am
        if "z-ai/glm-5.3-flash" not in am.FREE_TIER_MODELS:
            errors.append("GLM 5.3 Flash not in free-tier set")
    except Exception as e:
        errors.append(f"auto_marker import error: {e}")

    # Pipeline summary
    try:
        pipe = pa.production_eval_pipeline()
        if pipe["heldout_phase"]["per_model_target"] != 330:
            errors.append("heldout per-model target mismatch")
    except Exception as e:
        errors.append(f"pipeline error: {e}")

    if errors:
        for e in errors:
            print("FAIL:", e)
        return 1
    print("PASS: production evaluation pipeline validation")
    print(f"  eligible={len(eligible)} heldout={len(heldout)} workload={wl['total_scorable_questions']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
