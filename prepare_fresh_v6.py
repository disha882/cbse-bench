"""Prepare isolated queues for the 1,350 fresh GLM 5.3 Flash evaluations.

No provider is called.  Historical grades, checkpoints and results are read-only.
Queues and diagnostic files are written once and never overwritten with
different content.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import aggregate_production_v6 as agg  # noqa: E402
import auto_marker as marker  # noqa: E402
import offline_deterministic_v6 as od  # noqa: E402
import production_v6 as prod  # noqa: E402
from run_production_evaluation import MODELS  # noqa: E402

EXPECTED_FRESH = {
    "meta-muse-ember": 112,
    "gemma-4-26b": 313,
    "glm-4.7-flash": 293,
    "nemotron-lightning": 348,
    "minimax-m3.1-flash": 284,
}
MODEL_ORDER = [key for key, _ in MODELS]
MANUAL_STATUSES = {"manual_review", "ok", "truncated_answer"}


def _write_once_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_text(encoding="utf8") != text:
            raise FileExistsError(f"Refusing to overwrite with different content: {path}")
        return
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite: {path}")
    os.replace(tmp, path)


def _write_once_json(path: Path, obj: Any) -> None:
    text = json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    _write_once_text(path, text)


def _write_once_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    _write_once_text(path, text)


def _queue_records(records: List[Dict[str, Any]]) -> str:
    return prod.sha(json.dumps(records, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")).encode())


def _commands_text(diagnostic_dir: Path, queue_counts: Dict[str, int]) -> str:
    try:
        rel_diag = diagnostic_dir.relative_to(ROOT).as_posix()
    except ValueError:
        rel_diag = diagnostic_dir.as_posix()
    lines = [
        "# CBSE-Bench production v6.1 fresh GLM 5.3 Flash commands",
        "# Run from the repository root in PowerShell.",
        "# Set the NVIDIA API key in this session only. Never commit the key.",
        '$env:NVIDIA_API_KEY = "<your-nvidia-api-key>"',
        "",
        "# 0. Offline preflight (no API call).",
        "python prepare_fresh_v6.py --verify-only",
        "",
        "# 1. One-case NVIDIA GLM 5.3 Flash connectivity and scoring diagnostic.",
        "# This uses the shared zero-budget quota state and an isolated output folder.",
        "python auto_marker.py `",
        f"  --benchmark {rel_diag}/benchmark.jsonl `",
        f"  --marking-schemes {rel_diag}/marking_schemes.jsonl `",
        f"  --answers {rel_diag}/answers.jsonl `",
        f"  --out-dir {rel_diag}/run `",
        "  --judge-provider nvidia `",
        "  --judge-model z-ai/glm-5.3-flash `",
        "  --pilot 1 --resume --zero-budget --confirm-free-tier --track-usage-only `",
        "  --rpm 30 --tpm 6000 --rpd 1000 `",
        "  --quota-state data/quota_state_nvidia.json `",
        "  --batch-size 1 --max-retries 3 --request-timeout 180 `",
        "  --max-output-tokens 8192 --temperature 0",
        "",
        "# 2. Resumable fresh production evaluation for each model.",
        "# Each command reuses the same NVIDIA quota state and skips completed cases.",
    ]
    for model in EXPECTED_FRESH:
        lines.extend([
            "",
            f"# {model}: {queue_counts[model]} fresh cases",
            "python run_production_evaluation.py --fresh-queue `",
            f"  --model {model} --batch-size 1 --request-timeout 180",
        ])
    lines.append("")
    return "\n".join(lines)


def run(execute: bool = True, out_root: Optional[Path] = None) -> Dict[str, Any]:
    ids, schemes, questions, hashes, heldout_set = od.load_dataset()
    answers_by_model, model_ids = od.load_candidate_answers()
    plan = prod.recovery()
    index = prod.primary_index(plan)
    decisions = agg.mappings(plan, ids, schemes)
    previous = {
        s["id"]: s
        for s in prod.rows(prod.checked(
            ROOT / "data/benchmark/v2_scored/marking_schemes.jsonl",
            od.VERIFIED_PREVIOUS_SCHEMES,
        ))
    }
    _, accepted_by_model, pending_by_model, existing_grades = od.existing_accepted_and_pending(
        ids, schemes, hashes, plan, decisions, previous
    )
    _, rejected, _ = od.classify_pending(
        ids, schemes, questions, hashes, heldout_set, index,
        accepted_by_model, pending_by_model, answers_by_model, model_ids,
    )
    reason_by = {(r["model"], r["question_id"]): r["reason"] for r in rejected}

    overlay = prod.load_overlay_grades(
        "scored", set(ids), schemes, hashes, index, MODEL_ORDER,
        {key: answers_by_model[key] for key in MODEL_ORDER},
    )
    overlay_qids_by_model = {key: set(overlay.get(key, {})) for key in MODEL_ORDER}

    fresh_by_model: Dict[str, List[str]] = defaultdict(list)
    manual_records: List[Dict[str, Any]] = []
    heldout_records: List[Dict[str, Any]] = []
    stats: Dict[str, Dict[str, int]] = {}
    for key in MODEL_ORDER:
        accepted = accepted_by_model[key]
        overlay_qids = overlay_qids_by_model[key]
        if not overlay_qids.issubset(pending_by_model[key]):
            raise ValueError(f"Overlay is not a subset of pending records: {key}")
        pending_after = pending_by_model[key] - overlay_qids
        manual_count = 0
        for qid in sorted(pending_after):
            reason = reason_by.get((key, qid))
            if reason is None:
                raise ValueError(f"Unclassified pending record: {key} {qid}")
            recovery_row = index.get((key, qid))
            if (qid in heldout_set or qid.startswith("2026-")
                    or (recovery_row and recovery_row.get("heldout"))):
                heldout_records.append({"model": key, "question_id": qid})
                continue
            existing = existing_grades[key].get(qid)
            status = existing.get("review_status") if existing else None
            is_manual = (
                reason != "not_deterministic_subjective_or_other"
                or status in MANUAL_STATUSES
                or (recovery_row is not None
                    and recovery_row.get("category") != prod.FRESH)
            )
            if is_manual:
                manual_count += 1
                manual_records.append({
                    "model": key,
                    "question_id": qid,
                    "reason": reason,
                    "existing_review_status": status,
                    "recovery_category": recovery_row.get("category") if recovery_row else None,
                })
                continue
            question = questions[qid]
            scheme = schemes[qid]
            answer = answers_by_model[key].get(qid)
            if (not isinstance(answer, dict)
                    or answer.get("model_id") != model_ids[key]
                    or answer.get("status") != "success"
                    or answer.get("mock") or answer.get("truncated")):
                raise ValueError(f"Fresh candidate is not usable: {key} {qid}")
            if question.get("has_figure") or scheme.get("has_figure"):
                raise ValueError(f"Fresh candidate has a figure: {key} {qid}")
            answer_sha = prod.sha((answer.get("answer") or "").encode())
            if recovery_row:
                if recovery_row["provenance"]["answer_sha256"] != answer_sha:
                    raise ValueError(f"Fresh recovery answer mismatch: {key} {qid}")
            fresh_by_model[key].append(qid)
        stats[key] = {
            "eligible": len(ids),
            "previously_valid": len(accepted),
            "deterministic_overlay": len(overlay_qids),
            "valid_after_overlay": len(accepted) + len(overlay_qids),
            "pending_after_overlay": len(pending_after),
            "manual_review_excluded": manual_count,
            "fresh": len(fresh_by_model[key]),
            "heldout_excluded": sum(1 for r in heldout_records if r["model"] == key),
        }

    # Strict accounting and exclusion checks.
    total_previously_valid = sum(len(accepted_by_model[k]) for k in MODEL_ORDER)
    total_overlay = sum(len(overlay_qids_by_model[k]) for k in MODEL_ORDER)
    total_fresh = sum(len(fresh_by_model[k]) for k in MODEL_ORDER)
    if total_previously_valid != 1675:
        raise ValueError(f"Expected 1675 previously valid grades, got {total_previously_valid}")
    if total_overlay != 457:
        raise ValueError(f"Expected 457 overlay grades, got {total_overlay}")
    if total_previously_valid + total_overlay != 2132:
        raise ValueError("Expected 2132 valid grades after overlay")
    if total_fresh != 1350:
        raise ValueError(f"Expected 1350 fresh cases, got {total_fresh}")
    if len(manual_records) != 1388:
        raise ValueError(f"Expected 1388 manual-review records, got {len(manual_records)}")
    if heldout_records:
        raise ValueError(f"Held-out records leaked into scored phase: {len(heldout_records)}")
    if set(questions).intersection(heldout_set) or any(q.startswith("2026-") for q in ids):
        raise ValueError("Held-out question found in scored benchmark")
    for key in MODEL_ORDER:
        expected = EXPECTED_FRESH.get(key, 0)
        if len(fresh_by_model[key]) != expected:
            raise ValueError(
                f"Fresh count mismatch for {key}: expected {expected}, got {len(fresh_by_model[key])}"
            )
    if any(r["question_id"].startswith("2026-") or r["question_id"] in heldout_set
           for r in manual_records):
        raise ValueError("Held-out question found in manual-review exclusion")

    # Validate duplicate prevention globally per model.
    all_queued: set = set()
    for key in MODEL_ORDER:
        fresh = fresh_by_model[key]
        if len(fresh) != len(set(fresh)):
            raise ValueError(f"Duplicate fresh question for {key}")
        accepted = accepted_by_model[key]
        overlay_qids = overlay_qids_by_model[key]
        if set(fresh) & accepted:
            raise ValueError(f"Fresh queue overlaps previously valid grades for {key}")
        if set(fresh) & overlay_qids:
            raise ValueError(f"Fresh queue overlaps deterministic overlay for {key}")
        if any(qid.startswith("2026-") or qid in heldout_set for qid in fresh):
            raise ValueError(f"Held-out question in fresh queue for {key}")
        for qid in fresh:
            if (key, qid) in all_queued:
                raise ValueError(f"Duplicate queue record: {key} {qid}")
            all_queued.add((key, qid))
    manual_pairs = {(r["model"], r["question_id"]) for r in manual_records}
    if all_queued & manual_pairs:
        raise ValueError("Fresh queue overlaps manual-review exclusion")
    for key in MODEL_ORDER:
        if set(fresh_by_model[key]) & {q for m, q in manual_pairs if m == key}:
            raise ValueError(f"Fresh queue overlaps manual review for {key}")
        if set(fresh_by_model[key]) & {q for m, q in all_queued if m == key and q in overlay_qids_by_model[key]}:
            raise ValueError(f"Fresh queue overlaps overlay for {key}")

    queue_root = Path(out_root) / "queues" if out_root else prod.FRESH_QUEUE_ROOT
    results_root = Path(out_root) if out_root else prod.FRESH_RESULTS / "scored"
    created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    queue_meta: Dict[str, Any] = {}
    for key in MODEL_ORDER:
        fresh = sorted(fresh_by_model[key])
        if not fresh:
            continue
        records = []
        for qid in fresh:
            answer = answers_by_model[key][qid]
            scheme = schemes[qid]
            records.append({
                "question_id": qid,
                "model_id": model_ids[key],
                "answer_sha256": prod.sha((answer.get("answer") or "").encode()),
                "rubric_sha256": prod.digest(scheme),
                "question_type": questions[qid].get("type") or scheme.get("type"),
                "marks": scheme["marks"],
            })
        queue = {
            "release": prod.VERSION,
            "phase": "scored",
            "model": key,
            "model_id": model_ids[key],
            "judge_model": prod.JUDGE,
            "judge_provider": "nvidia",
            "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
            "judge_prompt_version": marker.PROMPT_VERSION,
            "dataset_sha256": hashes["benchmark.jsonl"],
            "marking_sha256": hashes["marking_schemes.jsonl"],
            "answer_source": dict(MODELS)[key],
            "count": len(records),
            "records_sha256": _queue_records(records),
            "records": records,
            "exclusions": {
                "heldout_in_queue": 0,
                "manual_review_overlap": 0,
                "deterministic_overlay_overlap": 0,
                "previously_valid_overlap": 0,
            },
            "created_at": created_at,
        }
        queue_path = queue_root / (key + ".json")
        if execute:
            _write_once_json(queue_path, queue)
        queue_meta[key] = {
            "path": str(queue_path),
            "count": len(records),
            "records_sha256": queue["records_sha256"],
        }

    # One-case diagnostic inputs from the first fresh Meta Muse Ember case.
    diagnostic_qid = sorted(fresh_by_model["meta-muse-ember"])[0]
    diagnostic_model = "meta-muse-ember"
    diagnostic_dir = results_root / "diagnostic"
    diagnostic_answer = answers_by_model[diagnostic_model][diagnostic_qid]
    diagnostic_case = {
        "release": prod.VERSION,
        "phase": "scored",
        "model": diagnostic_model,
        "model_id": model_ids[diagnostic_model],
        "question_id": diagnostic_qid,
        "answer_sha256": prod.sha((diagnostic_answer.get("answer") or "").encode()),
        "rubric_sha256": prod.digest(schemes[diagnostic_qid]),
        "dataset_sha256": hashes["benchmark.jsonl"],
        "marking_sha256": hashes["marking_schemes.jsonl"],
        "source_answer_file": dict(MODELS)[diagnostic_model],
        "judge_model": prod.JUDGE,
        "judge_provider": "nvidia",
        "judge_prompt_version": marker.PROMPT_VERSION,
        "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
    }
    commands_path = results_root / "COMMANDS.ps1"
    queue_counts = {k: len(fresh_by_model[k]) for k in EXPECTED_FRESH}
    summary = {
        "release": prod.VERSION,
        "phase": "scored",
        "judge_model": prod.JUDGE,
        "judge_provider": "nvidia",
        "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
        "judge_prompt_version": marker.PROMPT_VERSION,
        "dataset_sha256": hashes["benchmark.jsonl"],
        "marking_sha256": hashes["marking_schemes.jsonl"],
        "generated_at": created_at,
        "executed": bool(execute),
        "network_calls": 0,
        "historical_files_changed": False,
        "counts": {
            "eligible": sum(s["eligible"] for s in stats.values()),
            "previously_valid": total_previously_valid,
            "deterministic_overlay": total_overlay,
            "valid_after_overlay": total_previously_valid + total_overlay,
            "pending_after_overlay": total_fresh + len(manual_records),
            "manual_review_excluded": len(manual_records),
            "heldout_excluded": len(heldout_set),
            "fresh_queued": total_fresh,
        },
        "by_model": stats,
        "manual_review_by_model": dict(Counter(r["model"] for r in manual_records)),
        "manual_review_by_reason": dict(sorted(Counter(r["reason"] for r in manual_records).items())),
        "queues": queue_meta,
        "diagnostic": {
            "model": diagnostic_model,
            "question_id": diagnostic_qid,
            "directory": str(diagnostic_dir),
            "input_files": ["benchmark.jsonl", "marking_schemes.jsonl", "answers.jsonl"],
            "case_file": "case.json",
        },
        "commands_file": str(commands_path),
        "quotas": {
            "quota_state": "data/quota_state_nvidia.json",
            "shared_across_models": True,
            "rpm": 30,
            "tpm": 6000,
            "rpd": 1000,
            "zero_budget": True,
            "quota_reset": False,
        },
        "notes": [
            "GLM 5.3 Flash via NVIDIA is the only judge.",
            "Queues are isolated and contain no held-out or manual-review records.",
            "The validated 457 deterministic overlay grades are skipped by resume.",
            "No API calls were made during preparation.",
        ],
    }

    if execute:
        _write_once_jsonl(diagnostic_dir / "benchmark.jsonl", [questions[diagnostic_qid]])
        _write_once_jsonl(diagnostic_dir / "marking_schemes.jsonl", [schemes[diagnostic_qid]])
        _write_once_jsonl(diagnostic_dir / "answers.jsonl", [diagnostic_answer])
        _write_once_json(diagnostic_dir / "case.json", diagnostic_case)
        _write_once_text(commands_path, _commands_text(diagnostic_dir, queue_counts))
        _write_once_json(results_root / "summary.json", summary)
        _write_once_json(results_root / "manual_review_excluded.json", {
            "count": len(manual_records),
            "by_model": summary["manual_review_by_model"],
            "by_reason": summary["manual_review_by_reason"],
            "records": manual_records,
        })
        _write_once_json(results_root / "heldout_excluded.json", {
            "scored_phase_heldout_count": 0,
            "heldout_split_count": len(heldout_set),
            "queued_heldout_count": 0,
            "manual_heldout_count": 0,
            "heldout_ids": sorted(heldout_set),
        })
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare isolated fresh GLM 5.3 Flash queues.")
    parser.add_argument("--verify-only", action="store_true",
                        help="Validate and classify; write no files.")
    args = parser.parse_args()
    summary = run(execute=not args.verify_only)
    print(json.dumps({
        "executed": summary["executed"],
        "network_calls": summary["network_calls"],
        "historical_files_changed": summary["historical_files_changed"],
        "counts": summary["counts"],
        "fresh_by_model": {k: summary["by_model"][k]["fresh"] for k in EXPECTED_FRESH},
        "queues": summary["queues"],
        "commands_file": summary["commands_file"],
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
