#!/usr/bin/env python3
"""Production CLI for the pinned EA-465 V7 snapshot."""
from __future__ import annotations

import json
import subprocess
import sys
import production_v6 as prod
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# (model_key, answers_path) -- first five complete models first.
MODELS = [
    ("gemini-3.5-flash-lite", "data/runs/gemini-3.5-flash-lite/main500_v2/answers.jsonl"),
    ("gpt-oss-120b", "data/runs/groq-openai-gpt-oss-120b/main500/answers.jsonl"),
    ("gpt-oss-20b", "data/runs/groq-openai-gpt-oss-20b/main500/answers.jsonl"),
    ("mistral-small-3.1", "data/runs/cloudflare/mistral-small-3.1/main500/answers.jsonl"),
    ("llama-4-scout", "data/runs/cloudflare/llama-4-scout/main500/answers.jsonl"),
    ("meta-muse-ember", "data/runs/meta-muse-ember-1.1-free/main500/answers.jsonl"),
    ("gemma-4-26b", "data/runs/gemma-4-26b/main500/answers.jsonl"),
    ("glm-4.7-flash", "data/runs/cloudflare/glm-4.7-flash/main500/answers.jsonl"),
    ("nemotron-lightning", "data/runs/nvidia/nemotron-3.5-lightning/main500/answers.jsonl"),
    ("minimax-m3.1-flash", "data/runs/nvidia/minimax-m3.1-flash/main500_reconciled/answers.jsonl"),
]

# Expanded V3 (1,670 eligible questions) production evaluation inputs.
MODELS_V3 = [
    ("gemini-3.5-flash-lite", "data/runs/gemini-3.5-flash-lite/full2000/answers.jsonl"),
    ("gpt-oss-120b", "data/runs/groq-openai-gpt-oss-120b/full2000/answers.jsonl"),
    ("gpt-oss-20b", "data/runs/groq-openai-gpt-oss-20b/full2000/answers.jsonl"),
    ("mistral-small-3.1", "data/runs/cloudflare/mistral-small-3.1/full2000/answers.jsonl"),
    ("llama-4-scout", "data/runs/cloudflare/llama-4-scout/full2000/answers.jsonl"),
    ("meta-muse-ember", "data/runs/meta-muse-ember-1.1-free/full2000_meta_upstream/answers.jsonl"),
    ("gemma-4-26b", "data/runs/gemini-gemma-4-26b-a4b-it/full2000/answers.jsonl"),
    ("glm-4.7-flash", "data/runs/cloudflare/glm-4.7-flash/full2000/answers.jsonl"),
    ("nemotron-lightning", "data/runs/nvidia/nemotron-3.5-lightning/full2000/answers.jsonl"),
    ("minimax-m3.1-flash", "data/runs/nvidia/minimax-m3.1-flash/full2000/answers.jsonl"),
]

# 2026 held-out evaluation inputs (330 questions per model).
MODELS_HELDOUT = [
    ("gemini-3.5-flash-lite", "data/runs/gemini-3.5-flash-lite/heldout2026/answers.jsonl"),
    ("gpt-oss-120b", "data/runs/groq-openai-gpt-oss-120b/heldout2026/answers.jsonl"),
    ("gpt-oss-20b", "data/runs/groq-openai-gpt-oss-20b/heldout2026/answers.jsonl"),
    ("mistral-small-3.1", "data/runs/cloudflare/mistral-small-3.1/heldout2026/answers.jsonl"),
    ("llama-4-scout", "data/runs/cloudflare/llama-4-scout/heldout2026/answers.jsonl"),
    ("meta-muse-ember", "data/runs/meta-muse-ember-1.1-free/heldout2026/answers.jsonl"),
    ("gemma-4-26b", "data/runs/gemini-gemma-4-26b-a4b-it/heldout2026/answers.jsonl"),
    ("glm-4.7-flash", "data/runs/cloudflare/glm-4.7-flash/heldout2026/answers.jsonl"),
    ("nemotron-lightning", "data/runs/nvidia/nemotron-3.5-lightning/heldout2026/answers.jsonl"),
    ("minimax-m3.1-flash", "data/runs/nvidia/minimax-m3.1-flash/heldout2026/answers.jsonl"),
]

BENCHMARK = "data/benchmark/v6_verified_1/v6_scored/benchmark.jsonl"
MARKING = "data/benchmark/v6_verified_1/v6_scored/marking_schemes.jsonl"
JUDGE_MODEL = "z-ai/glm-5.3-flash"

# Full eligible 2022-2025 benchmark (non-2026) evaluation inputs.
BENCHMARK_V3 = "data/benchmark/v6_verified_1/v6_full2000/benchmark.jsonl"
MARKING_V3 = "data/benchmark/v6_verified_1/v6_full2000/marking_schemes.jsonl"

# 2026 held-out benchmark evaluation inputs.
BENCHMARK_HELDOUT = "data/benchmark/v6_verified_1/v6_heldout2026/benchmark.jsonl"
MARKING_HELDOUT = "data/benchmark/v6_verified_1/v6_heldout2026/marking_schemes.jsonl"

FATAL_STOPPED_REASONS = {
    "budget_exceeded",
    "daily_quota_exhausted",
    "local_quota_exhausted",
    "consecutive_provider_failures",
    "permanent_judge_error",
    "interrupted",
    "upstream_rate_limited",
    "upstream_shared_pool",
}


def run_manifest_stopped_reason(out_dir: Path) -> str | None:
    manifest = out_dir / "run_manifest.json"
    if not manifest.exists():
        return None
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return data.get("stopped_reason")
    except Exception:
        return None


def verify_production_inputs(benchmark=BENCHMARK, marking=MARKING, models=MODELS) -> dict:
    """Use release hashes instead of the old half-mark migration list.

    Some V6 deductions live in rubric guidance rather than individual steps.
    """
    phase = next((phase for phase, folder in prod.SPLITS.items()
                  if ROOT / benchmark == prod.RELEASE / folder / "benchmark.jsonl"
                  and ROOT / marking == prod.RELEASE / folder / "marking_schemes.jsonl"), None)
    if phase is None:
        raise SystemExit("Expected paired V6 production inputs")
    ids, _, hashes = prod.dataset(phase)
    for key, answers in models:
        if not (ROOT / answers).is_file():
            raise SystemExit(f"Missing answers for {key}: {answers}")
    print(f"Preflight OK: {len(models)} model paths, {len(ids)} eligible IDs, {phase} hashes verified.")
    return hashes


def main() -> int:
    from ea465_live import main as v7
    args = sys.argv[1:]
    if "--workload-report" in args and set(args) <= {"--workload-report", "--heldout", "--queue-only", "--expanded"}:
        return v7(["progress"])
    return v7(args)


if __name__ == "__main__":
    raise SystemExit(main())
