"""Prepare a reproducible 50-answer subset for judge consistency experiments.

Selects 50 unique, successful, AI-gradable answers from the first-500 run using a
seeded, stratified rule. Writes subset benchmark/marking/answers and a manifest
under data/runs/consistency50 (or --out-dir). Never modifies frozen inputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

import auto_marker as am

DEFAULT_BENCHMARK = "data/benchmark/v1/benchmark.jsonl"
DEFAULT_MARKING = "data/benchmark/v1/marking_schemes.jsonl"
DEFAULT_ANSWERS = "data/runs/gemini-3.5-flash-lite/full500_fresh/answers.jsonl"
DEFAULT_OUT_DIR = "data/runs/consistency50"
SEED = 42
TARGET = 50


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path: Path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def band(marks: int) -> str:
    if marks <= 2:
        return "low"
    if marks <= 4:
        return "mid"
    return "high"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Prepare 50-answer consistency experiment subset.")
    ap.add_argument("--benchmark", default=DEFAULT_BENCHMARK)
    ap.add_argument("--marking-schemes", default=DEFAULT_MARKING)
    ap.add_argument("--answers", default=DEFAULT_ANSWERS)
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--target", type=int, default=TARGET)
    ap.add_argument("--main-only", action="store_true", help="Use only older-year (non-2026) questions")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    bench_path = Path(args.benchmark)
    mark_path = Path(args.marking_schemes)
    answers_path = Path(args.answers)
    out_dir = Path(args.out_dir)

    bench_rows = load_jsonl(bench_path)
    mark_rows = load_jsonl(mark_path)
    answer_rows = load_jsonl(answers_path)

    if args.main_only:
        bench_rows = [r for r in bench_rows if str(r.get("split")) == "older" and int(r.get("year", 0)) != 2026]

    bench_by_id = {r["id"]: r for r in bench_rows}
    mark_by_id = {r["id"]: r for r in mark_rows}
    answers_by_id = {r["question_id"]: r for r in answer_rows}

    # Candidate pool: successful, non-mock, non-blank, AI-gradable.
    pool = []
    for b in bench_rows:
        qid = b["id"]
        cand = answers_by_id.get(qid)
        sch = mark_by_id.get(qid)
        if cand is None or sch is None:
            continue
        if cand.get("status") != "success":
            continue
        if cand.get("mock"):
            continue
        if not (cand.get("answer") or "").strip():
            continue
        if not am.question_requires_ai_judge(b, sch, cand):
            continue
        pool.append(qid)

    if len(pool) < args.target:
        raise SystemExit(f"candidate pool too small: {len(pool)} < {args.target}")

    # Group into stratification cells (subject x mark band x question type).
    cells = defaultdict(list)
    for qid in pool:
        b = bench_by_id[qid]
        cells[(b["subject"], band(int(b["marks"])), b["type"])].append(qid)

    rng = random.Random(args.seed)
    selected = set()

    # Pass 1: one from each non-empty cell (seeded shuffle within cell).
    for cell in sorted(cells):
        cands = sorted(cells[cell])
        rng.shuffle(cands)
        selected.add(cands[0])

    # Pass 2: fill remaining slots by cycling cells, taking next candidate.
    # Build per-cell queues (shuffled) and round-robin.
    queues = {}
    for cell in cells:
        cands = sorted(cells[cell])
        rng.shuffle(cands)
        queues[cell] = cands
    # Remove already selected from queues
    for cell in queues:
        queues[cell] = [q for q in queues[cell] if q not in selected]

    # Round-robin fill
    cell_order = sorted(cells)
    progressed = True
    while len(selected) < args.target and progressed:
        progressed = False
        for cell in cell_order:
            if len(selected) >= args.target:
                break
            if queues[cell]:
                selected.add(queues[cell].pop(0))
                progressed = True

    # Fallback: if still short, take from remaining pool.
    if len(selected) < args.target:
        remaining = sorted(q for q in pool if q not in selected)
        rng.shuffle(remaining)
        for q in remaining:
            if len(selected) >= args.target:
                break
            selected.add(q)

    if len(selected) != args.target:
        raise SystemExit(f"could not select {args.target}: got {len(selected)}")

    selected_sorted = sorted(selected)

    # Validate uniqueness and success.
    assert len(set(selected_sorted)) == args.target

    # Build subset files preserving benchmark order.
    selected_set = set(selected_sorted)
    pilot_bench = [r for r in bench_rows if r["id"] in selected_set]
    pilot_marks = [r for r in mark_rows if r["id"] in selected_set]
    pilot_answers = [r for r in answer_rows if r["question_id"] in selected_set]

    counts = {
        "total": len(selected_sorted),
        "by_subject": dict(sorted(Counter(bench_by_id[q]["subject"] for q in selected_sorted).items())),
        "by_mark_band": dict(sorted(Counter(band(int(bench_by_id[q]["marks"])) for q in selected_sorted).items())),
        "by_type": dict(sorted(Counter(bench_by_id[q]["type"] for q in selected_sorted).items())),
    }

    source_bench_hash = sha256_file(bench_path)
    source_mark_hash = sha256_file(mark_path)
    source_answers_hash = sha256_file(answers_path)

    manifest = {
        "experiment_name": "cbse-bench-judge-consistency-50",
        "seed": args.seed,
        "target": args.target,
        "selected_count": len(selected_sorted),
        "selected_ids": selected_sorted,
        "selection_rule": "stratified cell (subject x mark band x type): one per non-empty cell (seeded shuffle), then round-robin fill, then seeded random fallback; all candidates successful/AI-gradable/non-mock/non-blank.",
        "selection_criteria": {
            "successful_answers_only": True,
            "ai_gradable_only": True,
            "exclude_mock": True,
            "exclude_blank": True,
            "stratify_subjects": True,
            "stratify_mark_bands": True,
            "stratify_question_types": True,
            "include_multi_part": True,
            "include_mathematical": True,
            "no_difficult_exclusion": True,
        },
        "counts": counts,
        "source_benchmark": str(bench_path),
        "source_benchmark_hash": source_bench_hash,
        "source_marking_schemes": str(mark_path),
        "source_marking_schemes_hash": source_mark_hash,
        "source_answers": str(answers_path),
        "source_answers_hash": source_answers_hash,
        "judge_model": "gemini-3.1-flash-lite",
        "prompt_version": "auto_marker_v3",
        "auto_marker_source_sha256": "07d9f117eabbeee93a2eb5177d570a6842ae46c451f8c125e62071fafe5d238c",
        "v3_individual_prompt_sha256": "80352808e63a0fccf1424b9dab8434c95675104590e91c8c0039297a57cdc628",
        "v3_batch_prompt_sha256": "05d8b3a8ae7e42c57f054686b374cc49b5066398bc620608225b541d002f50b0",
        "generation_settings": {"temperature": 0.0, "max_output_tokens": 2048},
        "batch_sizes": {"individual_a": 1, "individual_b": 1, "batch": 5},
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    if args.dry_run:
        print(json.dumps(manifest, indent=2, ensure_ascii=False)[:2000])
        print("dry-run: no files written")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "consistency_benchmark.jsonl": out_dir / "consistency_benchmark.jsonl",
        "consistency_marking_schemes.jsonl": out_dir / "consistency_marking_schemes.jsonl",
        "consistency_answers.jsonl": out_dir / "consistency_answers.jsonl",
        "consistency_manifest.json": out_dir / "consistency_manifest.json",
    }
    if not args.force and any(p.exists() for p in files.values()):
        raise SystemExit(f"output files already exist; use --force: {', '.join(str(p) for p in files.values() if p.exists())}")

    files["consistency_benchmark.jsonl"].write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in pilot_bench), encoding="utf-8", newline="\n")
    files["consistency_marking_schemes.jsonl"].write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in pilot_marks), encoding="utf-8", newline="\n")
    files["consistency_answers.jsonl"].write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in pilot_answers), encoding="utf-8", newline="\n")
    files["consistency_manifest.json"].write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    print(f"wrote {len(selected_sorted)} questions to {out_dir}")
    print(json.dumps(counts, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
PY