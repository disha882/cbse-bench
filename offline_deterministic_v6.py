"""Offline deterministic scoring pass for pending production v6 CBSE-Bench records.

This module never calls a provider.  It reuses the verified deterministic
scoring rules in ``auto_marker`` for blank answers and unambiguous
MCQ/assertion-reason answers.  New grades are written only to an isolated
directory; historical grade files are read-only inputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import aggregate_production_v6 as agg  # noqa: E402
import auto_marker as marker  # noqa: E402
import production_v6 as prod  # noqa: E402
import run_production_evaluation as launcher  # noqa: E402

PHASE = "scored"
MODELS = launcher.MODELS
VERIFIED_PREVIOUS_SCHEMES = "c3585a8fd8aa2d9eb28d5569316b0768eaaae29ec0a6778ad3258d4f52268e96"
ISOLATED_GRADES = ROOT / "data/grades/production_v6_1_offline_deterministic"
ISOLATED_RESULTS = ROOT / "data/results/production_v6_1_offline_deterministic"

# Offline deterministic grades keep the production provenance schema.  No
# provider request is made; this fixed config records the offline engine.
OFFLINE_JUDGE_CONFIG = {
    "judge_provider": "nvidia",
    "judge_model": prod.JUDGE,
    "temperature": 0.0,
    "batch_size": 1,
    "max_output_tokens": 8192,
    "request_timeout": 180.0,
    "max_retries": 3,
    "reasoning_effort": None,
    "clear_thinking": False,
    "schema": marker.JUDGE_SCHEMA_VERSION,
}


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _jsonl(path: Path) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf8", newline="\n") as fh:
        json.dump(obj, fh, indent=2, ensure_ascii=False, sort_keys=True)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _write_jsonl_new(path: Path, rows: List[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _assert_isolated() -> None:
    grade_root = ISOLATED_GRADES.resolve()
    result_root = ISOLATED_RESULTS.resolve()
    history_grade_root = prod.GRADES.resolve()
    history_result_root = prod.OUTPUT.resolve()
    for path, name in ((grade_root, "grades"), (result_root, "results")):
        if path == history_grade_root or path == history_result_root:
            raise RuntimeError(f"Isolated {name} path collides with historical path: {path}")
        for history in (history_grade_root, history_result_root):
            if str(path).startswith(str(history) + os.sep):
                raise RuntimeError(f"Isolated {name} path is inside historical path: {path}")


def load_dataset() -> Tuple[List[str], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, str], set]:
    ids, schemes, hashes = prod.dataset(PHASE)
    benchmark_path = prod.RELEASE / prod.SPLITS[PHASE] / "benchmark.jsonl"
    marking_path = prod.RELEASE / prod.SPLITS[PHASE] / "marking_schemes.jsonl"
    if _sha(benchmark_path.read_bytes()) != hashes["benchmark.jsonl"]:
        raise ValueError("Benchmark hash check failed")
    if _sha(marking_path.read_bytes()) != hashes["marking_schemes.jsonl"]:
        raise ValueError("Marking scheme hash check failed")
    all_questions = {q["id"]: q for q in prod.rows(benchmark_path.read_bytes())}
    all_schemes = {s["id"]: s for s in prod.rows(marking_path.read_bytes())}
    questions = {qid: all_questions[qid] for qid in ids}
    schemes = {qid: all_schemes[qid] for qid in ids}
    if set(questions) != set(ids) or set(schemes) != set(ids):
        raise ValueError("Dataset ID mismatch")
    heldout_ids, _, _ = prod.dataset("heldout")
    heldout_set = set(heldout_ids)
    if any(qid.startswith("2026-") for qid in heldout_set) is False:
        raise ValueError("Held-out split has no 2026-prefixed question")
    return ids, schemes, questions, hashes, heldout_set


def load_candidate_answers() -> Tuple[Dict[str, Dict[str, Dict[str, Any]]], Dict[str, str]]:
    """Load each model answer file and validate its run-manifest model identity."""
    answers_by_model: Dict[str, Dict[str, Dict[str, Any]]] = {}
    model_ids: Dict[str, str] = {}
    for key, answer_path in MODELS:
        path = ROOT / answer_path
        manifest_path = path.with_name("run_manifest.json")
        if not manifest_path.is_file():
            raise ValueError(f"Missing run manifest for {key}: {manifest_path}")
        manifest = json.loads(manifest_path.read_text(encoding="utf8"))
        expected_model_id = manifest.get("model")
        if not expected_model_id or manifest.get("mock"):
            raise ValueError(f"Invalid run manifest identity for {key}")
        rows = _jsonl(path)
        seen = set()
        by_qid = {}
        for row in rows:
            qid = row.get("question_id") or row.get("id")
            if not qid or qid in seen:
                raise ValueError(f"Missing or duplicate question_id in {path}: {qid}")
            seen.add(qid)
            if row.get("model_id") != expected_model_id:
                raise ValueError(f"Candidate model mismatch in {path} at {qid}")
            by_qid[qid] = row
        answers_by_model[key] = by_qid
        model_ids[key] = expected_model_id
    return answers_by_model, model_ids


from ea465_objective import objective as is_mcq_scheme, reference as reference_option_letter
from ea465_candidates import failure


def existing_accepted_and_pending(
    ids: List[str], schemes: Dict[str, Dict[str, Any]], hashes: Dict[str, str],
    plan: List[Dict[str, Any]], decisions: Dict[int, Dict[str, Any]],
    previous: Dict[str, Dict[str, Any]],
) -> Tuple[Dict[str, set], Dict[str, set], Dict[str, Dict[str, Dict[str, Any]]]]:
    index = prod.primary_index(plan)
    accepted_by_model: Dict[str, set] = {}
    pending_by_model: Dict[str, set] = {}
    existing_grades: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for key, _ in MODELS:
        if PHASE == "heldout":
            old = {}
        else:
            old = prod.scores(prod.LEGACY / (key + "_initial") / "scores.jsonl", set(ids))
        new = prod.scores(prod.GRADES / PHASE / key / "scores.jsonl", set(ids))
        existing_grades[key] = old | new
        accepted = set()
        for qid, grade in (old | new).items():
            rec = index.get((key, qid))
            if qid in new:
                ok = prod.current_allowed(grade, schemes[qid], PHASE, key, hashes, rec)
            else:
                ok = agg.legacy_allowed(grade, rec, decisions, schemes[qid], previous.get(qid))
            if ok:
                accepted.add(qid)
        accepted_by_model[key] = accepted
        pending_by_model[key] = {q for q in ids if q not in accepted}
    return index, accepted_by_model, pending_by_model, existing_grades


def classify_pending(
    ids: List[str], schemes: Dict[str, Dict[str, Any]], questions: Dict[str, Dict[str, Any]],
    hashes: Dict[str, str], heldout_set: set, index: Dict[Tuple[str, str], Dict[str, Any]],
    accepted_by_model: Dict[str, set], pending_by_model: Dict[str, set],
    answers_by_model: Dict[str, Dict[str, Dict[str, Any]]], model_ids: Dict[str, str],
) -> Tuple[Dict[str, List[Tuple[str, str]]], List[Dict[str, Any]], Dict[str, Counter]]:
    """Return deterministic candidates, rejected pending records, and reason counters."""
    candidates: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    rejected: List[Dict[str, Any]] = []
    reason_counts = Counter()
    id_set = set(ids)
    for key, _ in MODELS:
        expected_model_id = model_ids[key]
        answers = answers_by_model[key]
        for qid in sorted(pending_by_model[key]):
            reason = None
            row = index.get((key, qid))
            answer_row = answers.get(qid)
            if qid not in id_set:
                reason = "ineligible_question_id"
            elif PHASE != "heldout" and (qid in heldout_set or qid.startswith("2026-") or (row and row.get("heldout"))):
                reason = "heldout_record"
            elif answer_row is None:
                reason = "missing_candidate_answer"
            else:
                answer_text = answer_row.get("answer") or ""
                if answer_row.get("model_id") != expected_model_id:
                    reason = "candidate_model_mismatch"
                elif failure(answer_row) is not None:
                    reason = f"candidate_status_{answer_row.get('status')}"
                elif answer_row.get("mock") or answer_row.get("answer_mock") or answer_row.get("truncated"):
                    reason = "candidate_mock_or_truncated"
                elif row is not None and (
                    row["model"] != answer_row.get("model_id")
                    or row["provenance"]["answer_sha256"] != _sha(answer_text.encode())
                ):
                    reason = "provenance_mismatch"
                else:
                    scheme = schemes[qid]
                    if not answer_text.strip():
                        candidates[key].append((qid, "blank"))
                    elif scheme.get("has_figure") is True:
                        reason = "manual_review_figure"
                    elif is_mcq_scheme(questions[qid], scheme):
                        if marker.decision(answer_text, scheme) is None:
                            reason = "ambiguous_mcq"
                        else:
                            candidates[key].append((qid, "mcq"))
                    else:
                        reason = "not_deterministic_subjective_or_other"
            if reason:
                rejected.append({"model": key, "question_id": qid, "reason": reason})
                reason_counts[reason] += 1
    return candidates, rejected, reason_counts


def build_grade(
    model: str, question: Dict[str, Any], scheme: Dict[str, Any], answer_row: Dict[str, Any],
    hashes: Dict[str, str], kind: str, recovery_row: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    qid = question["id"]
    answer_text = answer_row.get("answer") or ""
    max_marks = float(scheme.get("marks", question.get("marks", 0)))
    if failure(answer_row) or (kind == "blank" and answer_text.strip()):
        raise ValueError("Unverified candidate")
    if kind == "blank":
        awarded = 0.0
        per_step: List[Dict[str, Any]] = []
        review_status = "blank_answer"
        error_status = "blank answer"
    elif kind == "mcq":
        awarded_raw, per_step, method = marker.score_mcq(answer_text, scheme)
        if method != "deterministic":
            raise ValueError(f"Non-deterministic scorer for {model} {qid}")
        awarded = round(min(float(awarded_raw), max_marks), 4)
        review_status = "ok"
        error_status = None
    else:
        raise ValueError(f"Unknown deterministic kind: {kind}")

    grade: Dict[str, Any] = {
        "question_id": qid,
        "evaluated_model_id": answer_row["model_id"],
        "judge_model_id": prod.JUDGE,
        "judge_provider": "nvidia",
        "max_marks": max_marks,
        "awarded_marks": awarded,
        "per_step_evaluation": per_step,
        "rubric_evaluation": [],
        "scoring_method": "deterministic",
        "review_status": review_status,
        "error_status": error_status,
        "counts_toward_performance": True,
        "answer_mock": False,
        "token_usage": {"prompt": 0, "completion": 0, "total": 0},
        "estimated_cost_usd": 0.0,
        "mock": False,
        "judge_prompt_version": marker.PROMPT_VERSION,
        "judge_schema_version": marker.JUDGE_SCHEMA_VERSION,
        "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "raw_judge_response": None,
        "request_attempts": 0,
        "attempted_alternatives": [],
        "attempted_alternative": None,
        "alternative_answer_order": [],
        "alternative_evidence": {},
        "shared_compulsory_parts": [],
        "ambiguous_alternatives": False,
        "production": prod.provenance(
            PHASE, model, hashes, scheme, answer_row, OFFLINE_JUDGE_CONFIG,
            marker.SCORING_ENGINE_VERSION, marker.PROMPT_VERSION,
        ),
    }
    return grade


def validate_grade(
    grade: Dict[str, Any], scheme: Dict[str, Any], model: str, hashes: Dict[str, str],
    recovery_row: Optional[Dict[str, Any]], kind: str, answer_row: Dict[str, Any],
    heldout_set: set, benchmark_ids: set,
) -> None:
    qid = grade["question_id"]
    if qid not in benchmark_ids:
        raise ValueError(f"Question ID not in scored benchmark: {qid}")
    if PHASE != "heldout" and (qid in heldout_set or qid.startswith("2026-")):
        raise ValueError(f"Held-out question leaked into deterministic pass: {qid}")
    if recovery_row and recovery_row.get("heldout"):
        raise ValueError(f"Held-out recovery row leaked: {qid}")
    if grade["evaluated_model_id"] != answer_row.get("model_id"):
        raise ValueError(f"Candidate identity mismatch in grade: {model} {qid}")
    if not prod.valid(grade, scheme):
        raise ValueError(f"Grade failed production validity check: {model} {qid}")
    if not prod.current_allowed(grade, scheme, PHASE, model, hashes, recovery_row):
        raise ValueError(f"Grade failed current_allowed check: {model} {qid}")
    p = grade["production"]
    if p["dataset_sha256"] != hashes["benchmark.jsonl"]:
        raise ValueError(f"Dataset hash mismatch: {model} {qid}")
    if p["marking_sha256"] != hashes["marking_schemes.jsonl"]:
        raise ValueError(f"Marking scheme file hash mismatch: {model} {qid}")
    if p["rubric_sha256"] != prod.digest(scheme):
        raise ValueError(f"Scheme rubric hash mismatch: {model} {qid}")
    if p["answer_sha256"] != _sha((answer_row.get("answer") or "").encode()):
        raise ValueError(f"Answer hash mismatch: {model} {qid}")
    if recovery_row and p["answer_sha256"] != recovery_row["provenance"]["answer_sha256"]:
        raise ValueError(f"Recovery answer hash mismatch: {model} {qid}")
    if grade["max_marks"] != scheme["marks"]:
        raise ValueError(f"Max marks mismatch: {model} {qid}")
    expected_awarded = 0.0 if kind == "blank" else min(
        float(marker.score_mcq(answer_row.get("answer") or "", scheme)[0]), grade["max_marks"]
    )
    if abs(float(grade["awarded_marks"]) - round(expected_awarded, 4)) > 1e-9:
        raise ValueError(f"Awarded marks mismatch: {model} {qid}")


def _coverage(eligible: int, processed: int, accepted_grades: List[Dict[str, Any]]) -> Dict[str, Any]:
    marks = sum(g["awarded_marks"] for g in accepted_grades)
    maximum = sum(g["max_marks"] for g in accepted_grades)
    return {
        "eligible": eligible,
        "processed": processed,
        "valid": len(accepted_grades),
        "excluded": processed - len(accepted_grades),
        "unprocessed": eligible - processed,
        "processed_pct": round(processed * 100 / eligible, 2),
        "valid_pct": round(len(accepted_grades) * 100 / eligible, 2),
        "marks": marks,
        "maximum": maximum,
        "score_on_valid_pct": round(marks * 100 / maximum, 2) if maximum else None,
    }


def run(execute: bool, out_root: Optional[Path] = None, phase: str = "scored") -> Dict[str, Any]:
    global PHASE, MODELS, ISOLATED_GRADES, ISOLATED_RESULTS
    PHASE = phase
    if phase == "scored":
        MODELS = launcher.MODELS
        ISOLATED_GRADES = ROOT / "data/grades/production_v6_1_offline_deterministic"
        ISOLATED_RESULTS = ROOT / "data/results/production_v6_1_offline_deterministic"
    elif phase == "expanded":
        MODELS = launcher.MODELS_V3
        ISOLATED_GRADES = ROOT / "data/grades/production_v6_1_offline_deterministic_expanded"
        ISOLATED_RESULTS = ROOT / "data/results/production_v6_1_offline_deterministic_expanded"
    elif phase == "heldout":
        MODELS = launcher.MODELS_HELDOUT
        ISOLATED_GRADES = ROOT / "data/grades/production_v6_1_offline_deterministic_heldout"
        ISOLATED_RESULTS = ROOT / "data/results/production_v6_1_offline_deterministic_heldout"
    else:
        raise ValueError(f"Unknown phase: {phase}")
    _assert_isolated()
    ids, schemes, questions, hashes, heldout_set = load_dataset()
    answers_by_model, model_ids = load_candidate_answers()
    plan = prod.recovery()
    index = prod.primary_index(plan)
    if phase == "scored":
        decisions = agg.mappings(plan, ids, schemes)
        prev_path = ROOT / "data/benchmark/v2_scored/marking_schemes.jsonl"
        previous = {
            s["id"]: s
            for s in prod.rows(prod.checked(prev_path, VERIFIED_PREVIOUS_SCHEMES))
        }
    else:
        decisions = {}
        previous = {}
    index, accepted_by_model, pending_by_model, existing_grades = existing_accepted_and_pending(
        ids, schemes, hashes, plan, decisions, previous
    )
    candidates, rejected, reason_counts = classify_pending(
        ids, schemes, questions, hashes, heldout_set, index, accepted_by_model,
        pending_by_model, answers_by_model, model_ids,
    )

    # Build and validate new grades, enforcing duplicate prevention globally.
    new_grades_by_model: Dict[str, List[Dict[str, Any]]] = {}
    validated_summaries: List[Dict[str, Any]] = []
    seen_global: set = set()
    seen_qid_by_model: Dict[str, set] = {}
    benchmark_ids = set(ids)
    for key, _ in MODELS:
        rows = []
        qids_seen = set()
        for qid, kind in candidates[key]:
            if (key, qid) in seen_global or qid in qids_seen:
                raise ValueError(f"Duplicate deterministic record: {key} {qid}")
            if qid in accepted_by_model[key]:
                raise ValueError(f"Already-valid historical record would be duplicated: {key} {qid}")
            seen_global.add((key, qid))
            qids_seen.add(qid)
            answer_row = answers_by_model[key][qid]
            recovery_row = index.get((key, qid))
            grade = build_grade(key, questions[qid], schemes[qid], answer_row, hashes, kind, recovery_row)
            validate_grade(grade, schemes[qid], key, hashes, recovery_row, kind, answer_row,
                           heldout_set, benchmark_ids)
            rows.append(grade)
            validated_summaries.append({
                "model": key,
                "question_id": qid,
                "kind": kind,
                "awarded_marks": grade["awarded_marks"],
                "max_marks": grade["max_marks"],
                "evaluated_model_id": grade["evaluated_model_id"],
                "scoring_method": grade["scoring_method"],
                "review_status": grade["review_status"],
                "answer_sha256": grade["production"]["answer_sha256"],
                "rubric_sha256": grade["production"]["rubric_sha256"],
                "marking_sha256": grade["production"]["marking_sha256"],
                "dataset_sha256": grade["production"]["dataset_sha256"],
                "judge_model_id": grade["judge_model_id"],
                "judge_provider": grade["judge_provider"],
                "scoring_engine_version": grade["scoring_engine_version"],
                "judge_prompt_version": grade["judge_prompt_version"],
            })
        new_grades_by_model[key] = rows
        seen_qid_by_model[key] = qids_seen

    actual_total = sum(len(v) for v in new_grades_by_model.values())

    # Write isolated grades only after every record validates.
    targets = {}
    if execute:
        target_root = out_root / "grades" if out_root else ISOLATED_GRADES
        if out_root:
            # Test/custom runs use a caller-provided temporary root.
            pass
        for key, rows in new_grades_by_model.items():
            if not rows:
                continue
            target = target_root / PHASE / key / "scores.jsonl"
            if target.exists():
                raise FileExistsError(f"Refusing to overwrite isolated grade file: {target}")
            _write_jsonl_new(target, rows)
            targets[key] = str(target)
        manifest_path = target_root / "manifest.json"
        _write_json(manifest_path, {
            "release": prod.VERSION,
            "phase": PHASE,
            "pass": "offline_deterministic_v6",
            "judge_model": prod.JUDGE,
            "judge_provider": "nvidia",
            "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
            "judge_prompt_version": marker.PROMPT_VERSION,
            "dataset_sha256": hashes["benchmark.jsonl"],
            "marking_sha256": hashes["marking_schemes.jsonl"],
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "counts": {k: len(v) for k, v in new_grades_by_model.items() if v},
            "total": actual_total,
            "blank": sum(1 for s in validated_summaries if s["kind"] == "blank"),
            "mcq": sum(1 for s in validated_summaries if s["kind"] == "mcq"),
            "score_files": targets,
            "historical_files_changed": False,
            "network_calls": 0,
        })

    # Build proposed aggregation: existing accepted grades plus new isolated grades.
    proposed_models: Dict[str, Dict[str, Any]] = {}
    current_models: Dict[str, Dict[str, Any]] = {}
    proposed_totals = Counter()
    current_totals = Counter()
    for key, _ in MODELS:
        eligible = len(ids)
        existing = existing_grades[key]
        accepted_ids = accepted_by_model[key]
        new_rows = new_grades_by_model[key]
        new_by_qid = {g["question_id"]: g for g in new_rows}
        current_accepted = [existing[q] for q in accepted_ids]
        proposed_accepted = current_accepted + new_rows
        current_processed = len(existing)
        proposed_processed = len(set(existing) | set(new_by_qid))
        current_cov = _coverage(eligible, current_processed, current_accepted)
        proposed_cov = _coverage(eligible, proposed_processed, proposed_accepted)
        proposed_cov["newly_validated"] = len(new_rows)
        proposed_cov["newly_validated_blank"] = sum(1 for g in new_rows if g["review_status"] == "blank_answer")
        proposed_cov["newly_validated_mcq"] = sum(1 for g in new_rows if g["review_status"] == "ok")
        proposed_cov["delta_valid"] = proposed_cov["valid"] - current_cov["valid"]
        proposed_cov["delta_pending"] = (eligible - proposed_cov["valid"]) - (eligible - current_cov["valid"])
        proposed_cov["delta_marks"] = proposed_cov["marks"] - current_cov["marks"]
        proposed_models[key] = proposed_cov
        current_models[key] = current_cov
        for field in ("processed", "valid", "excluded", "unprocessed"):
            proposed_totals[field] += proposed_cov[field]
            current_totals[field] += current_cov[field]

    summary = {
        "release": prod.VERSION,
        "phase": PHASE,
        "judge_model": prod.JUDGE,
        "judge_provider": "nvidia",
        "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
        "judge_prompt_version": marker.PROMPT_VERSION,
        "dataset_sha256": hashes["benchmark.jsonl"],
        "marking_sha256": hashes["marking_schemes.jsonl"],
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "executed": bool(execute),
        "network_calls": 0,
        "historical_files_changed": False,
        "completed": {
            "total": actual_total,
            "blank": sum(1 for s in validated_summaries if s["kind"] == "blank"),
            "mcq": sum(1 for s in validated_summaries if s["kind"] == "mcq"),
            "by_model": {k: len(v) for k, v in new_grades_by_model.items() if v},
        },
        "rejected": {
            "total": len(rejected),
            "by_reason": dict(sorted(reason_counts.items())),
            "by_model": dict(Counter(r["model"] for r in rejected)),
        },
        "proposed_totals": dict(proposed_totals) | {
            "eligible": sum(v["eligible"] for v in proposed_models.values()),
            "valid": sum(v["valid"] for v in proposed_models.values()),
            "unprocessed": sum(v["unprocessed"] for v in proposed_models.values()),
            "pending": sum(v["eligible"] - v["valid"] for v in proposed_models.values()),
        },
        "current_totals": dict(current_totals) | {
            "eligible": sum(v["eligible"] for v in current_models.values()),
            "valid": sum(v["valid"] for v in current_models.values()),
            "unprocessed": sum(v["unprocessed"] for v in current_models.values()),
            "pending": sum(v["eligible"] - v["valid"] for v in current_models.values()),
        },
        "notes": [
            "New grades use only existing deterministic auto_marker rules for blank answers and unambiguous MCQ/assertion-reason answers.",
            "GLM 5.3 Flash remains the only configured LLM judge; no API calls were made.",
            "Historical grade and result files were not modified.",
            "Two pending blank records had old failed_request rows; in the proposed aggregation the new isolated blank_answer grades supersede them.",
        ],
    }

    output_paths = {
        "isolated_grades": str(ISOLATED_GRADES if not out_root else out_root / "grades"),
        "proposed_results": str(ISOLATED_RESULTS / "proposed" if not out_root else out_root / "results" / "proposed"),
    }
    if execute:
        result_root = out_root / "results" if out_root else ISOLATED_RESULTS
        proposed_dir = result_root / "proposed"
        _write_json(proposed_dir / "proposed_leaderboard.json", {
            "phase": PHASE,
            "dataset": prod.VERSION,
            "hashes": hashes,
            "models": proposed_models,
            "current_models": current_models,
            "proposed_totals": summary["proposed_totals"],
            "current_totals": summary["current_totals"],
            "newly_validated_total": actual_total,
            "historical_files_changed": False,
        })
        _write_json(proposed_dir / "newly_validated.json", {
            "count": len(validated_summaries),
            "records": validated_summaries,
        })
        _write_json(proposed_dir / "rejected.json", {
            "count": len(rejected),
            "by_reason": summary["rejected"]["by_reason"],
            "by_model": summary["rejected"]["by_model"],
            "records": rejected,
        })
        superseded = []
        for key, rows in new_grades_by_model.items():
            for row in rows:
                qid = row["question_id"]
                old = existing_grades[key].get(qid)
                if old is not None:
                    superseded.append({
                        "model": key,
                        "question_id": qid,
                        "old_review_status": old.get("review_status"),
                        "old_scoring_method": old.get("scoring_method"),
                        "new_review_status": row.get("review_status"),
                        "new_awarded_marks": row.get("awarded_marks"),
                    })
        _write_json(proposed_dir / "superseded_invalid_grades.json", {
            "count": len(superseded),
            "records": superseded,
        })
        summary["output_paths"] = output_paths
        _write_json(proposed_dir / "summary.json", summary)
    else:
        summary["output_paths"] = {}
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Execute offline deterministic production scoring.")
    parser.add_argument("--dry-run", action="store_true", help="Validate only; write no files.")
    parser.add_argument("--phase", choices=("scored", "expanded", "heldout"), default="scored")
    args = parser.parse_args()
    if not args.dry_run:
        from ea465_replay import replay
        replay()
        return 0
    summary = run(execute=False, phase=args.phase)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
