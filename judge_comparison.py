"""Judge comparison and controlled-answer evaluation for CBSE-Bench.

Offline helpers only: no real API calls are made by this module.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from collections import Counter
from math import sqrt
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import auto_marker as am

ROOT = Path(__file__).resolve().parent
CONTROLLED_ANSWERS_PATH = ROOT / "data" / "controlled_answers.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_benchmark(path: Path) -> List[Dict[str, Any]]:
    out = []
    if not path.exists():
        return out
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_scores(path: Path) -> List[Dict[str, Any]]:
    out = []
    if not path.exists():
        return out
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def load_controlled_answers(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    p = Path(path) if path else CONTROLLED_ANSWERS_PATH
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        # Allow either a list or a mapping keyed by case_id.
        if "cases" in data and isinstance(data["cases"], list):
            data = data["cases"]
        else:
            data = list(data.values())
    return [dict(c) for c in data]


def extract_question_metadata(question_id: str, benchmark: List[Dict[str, Any]],
                             marking_schemes: List[Dict[str, Any]]) -> Dict[str, Any]:
    for q in benchmark:
        if q.get("id") == question_id:
            return {
                "question_id": question_id,
                "subject": q.get("subject"),
                "type": q.get("type"),
                "year": q.get("year"),
                "split": q.get("split"),
            }
    # Fallback for IDs not present in the supplied benchmark.
    import re
    m = re.match(r"(\d{4})-", question_id)
    year = int(m.group(1)) if m else None
    parts = question_id.split("-")
    subject = parts[1] if len(parts) > 1 else None
    split = "newest" if (year is not None and year >= 2026) else ("older" if year is not None else None)
    scheme_type = None
    for s in marking_schemes:
        if s.get("id") == question_id:
            scheme_type = s.get("type")
            break
    return {
        "question_id": question_id,
        "subject": subject,
        "type": scheme_type,
        "year": year,
        "split": split,
    }


def validate_controlled_cases(cases: List[Dict[str, Any]],
                             benchmark: Optional[List[Dict[str, Any]]] = None,
                             marking_schemes: Optional[List[Dict[str, Any]]] = None) -> Tuple[bool, List[str]]:
    benchmark = benchmark or []
    marking_schemes = marking_schemes or []
    bench_ids = {q.get("id") for q in benchmark}
    scheme_by_id = {s.get("id"): s for s in marking_schemes}
    errors = []
    seen = set()
    for case in cases:
        cid = case.get("case_id")
        qid = case.get("question_id")
        if not cid:
            errors.append("missing case_id")
            continue
        if cid in seen:
            errors.append(f"duplicate case_id: {cid}")
        seen.add(cid)
        if not qid:
            errors.append(f"{cid}: missing question_id")
            continue
        if bench_ids and qid not in bench_ids:
            errors.append(f"{cid}: unknown question_id {qid}")
        scheme = scheme_by_id.get(qid)
        if marking_schemes and scheme is None:
            errors.append(f"{cid}: missing marking scheme for {qid}")
            continue
        if scheme is not None:
            max_marks = float(scheme.get("marks", 0))
            if float(case.get("expected_marks", -1)) < 0 or float(case.get("expected_marks", -1)) > max_marks + 1e-9:
                errors.append(f"{cid}: expected_marks outside [0, {max_marks}]")
            if case.get("max_marks") is not None and abs(float(case["max_marks"]) - max_marks) > 1e-9:
                errors.append(f"{cid}: max_marks does not match marking scheme")
    return len(errors) == 0, errors


def import_pilot_answers(pilot_answers_path: Path, pilot_benchmark_path: Path,
                        pilot_marking_schemes_path: Path) -> Tuple[bool, str, Optional[Path]]:
    try:
        answers = load_scores(pilot_answers_path) if pilot_answers_path.suffix == ".jsonl" else []
        # answers file is JSONL with question_id; load_scores works for JSONL.
        if not answers:
            answers = []
            with pilot_answers_path.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        answers.append(json.loads(line))
        benchmark = load_benchmark(pilot_benchmark_path)
        schemes = load_benchmark(pilot_marking_schemes_path)
        bench_ids = {q.get("id") for q in benchmark}
        scheme_ids = {s.get("id") for s in schemes}
        answer_ids = {a.get("question_id") for a in answers}
        if answer_ids and bench_ids and not answer_ids.issubset(bench_ids):
            return False, "Pilot answer QIDs do not match benchmark QIDs", None
        if answer_ids and scheme_ids and not answer_ids.issubset(scheme_ids):
            return False, "Pilot answer QIDs do not match marking scheme QIDs", None

        out_dir = ROOT / "data" / "runs" / "judge_comparison"
        out_dir.mkdir(parents=True, exist_ok=True)
        checkpoint_path = out_dir / "pilot_checkpoint.json"
        checkpoint = {
            "completed": sorted(answer_ids),
            "benchmark": str(pilot_benchmark_path),
            "marking_schemes": str(pilot_marking_schemes_path),
            "answers": str(pilot_answers_path),
        }
        checkpoint_path.write_text(json.dumps(checkpoint, indent=2), encoding="utf-8")
        return True, "Pilot answers imported successfully", checkpoint_path
    except Exception as exc:
        return False, f"Pilot import failed: {exc}", None


def compare_scores(scored: Dict[str, Dict[str, Any]],
                   expected: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    total = 0
    exact = 0
    within_one = 0
    over = 0
    under = 0
    invalid = 0
    abs_errors = []
    for qid, exp in expected.items():
        if qid not in scored:
            continue
        total += 1
        s = scored[qid]
        awarded = float(s.get("awarded_marks", 0))
        exp_marks = float(exp.get("expected", 0))
        diff = awarded - exp_marks
        is_exact = abs(diff) < 1e-9
        is_within = abs(diff) <= 1.0 + 1e-9
        is_over = awarded > exp_marks + 1e-9
        is_under = awarded < exp_marks - 1e-9
        if is_exact:
            exact += 1
        if is_within:
            within_one += 1
        if is_over:
            over += 1
        if is_under:
            under += 1
        if s.get("review_status", "ok") != "ok":
            invalid += 1
        abs_errors.append(abs(diff))
    mae = (sum(abs_errors) / len(abs_errors)) if abs_errors else 0.0
    return {
        "total_compared": total,
        "exact_agreement": exact,
        "within_one_mark": within_one,
        "over_marking": over,
        "under_marking": under,
        "invalid_scores": invalid,
        "mean_absolute_error": mae,
    }


def run_batch_comparison(benchmark_path: Path, marking_schemes_path: Path, answers_path: Path,
                        models: List[str], batch_sizes: Optional[List[int]] = None,
                        mock: bool = True) -> Dict[str, Any]:
    if batch_sizes is None:
        batch_sizes = [1, 5, 10, 20]
    results = {
        "benchmark": str(benchmark_path),
        "models_tested": list(models),
        "batch_sizes_tested": list(batch_sizes),
        "mock": bool(mock),
        "model_results": {},
    }
    auto_marker_path = ROOT / "auto_marker.py"
    for model in models:
        model_results = {}
        for batch_size in batch_sizes:
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                out_dir = td_path / "output"
                out_dir.mkdir(parents=True, exist_ok=True)
                cmd = [
                    sys.executable, str(auto_marker_path),
                    "--benchmark", str(benchmark_path),
                    "--marking-schemes", str(marking_schemes_path),
                    "--answers", str(answers_path),
                    "--out-dir", str(out_dir),
                    "--judge-model", model,
                    "--batch-size", str(batch_size),
                ]
                if mock:
                    cmd.append("--mock")
                proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
                scores_path = out_dir / "scores.jsonl"
                if scores_path.exists():
                    scores_list = load_scores(scores_path)
                    method_counts = dict(Counter(s.get("scoring_method", "unknown") for s in scores_list))
                    status_counts = dict(Counter(s.get("review_status", "unknown") for s in scores_list))
                    model_results[f"batch_size_{batch_size}"] = {
                        "questions_evaluated": len(scores_list),
                        "scoring_method_distribution": method_counts,
                        "review_status_distribution": status_counts,
                        "scores_file": str(scores_path),
                    }
                else:
                    model_results[f"batch_size_{batch_size}"] = {
                        "error": f"no scores file at {scores_path}",
                        "stderr": (proc.stderr or "")[:500],
                    }
            results["model_results"][model] = model_results
    return results


def compute_metrics(scores_path: Path, benchmark_path: Path, marking_schemes_path: Path) -> Dict[str, Any]:
    scores = load_scores(scores_path)
    benchmark = load_benchmark(benchmark_path)
    marking_schemes = load_benchmark(marking_schemes_path)
    expected = load_controlled_answers()
    expected_by_qid = {}
    for case in expected:
        expected_by_qid.setdefault(case["question_id"], []).append(case)

    # Build scored lookup.
    scored_by_qid = {s.get("question_id"): s for s in scores if s.get("question_id")}

    # Aggregate by type/subject from benchmark metadata.
    by_type: Dict[str, int] = {}
    by_subject: Dict[str, int] = {}
    for s in scores:
        meta = extract_question_metadata(s.get("question_id", ""), benchmark, marking_schemes)
        t = meta.get("type") or "unknown"
        subj = meta.get("subject") or "unknown"
        by_type[t] = by_type.get(t, 0) + 1
        by_subject[subj] = by_subject.get(subj, 0) + 1

    comparison_results: Dict[str, Any] = {}
    all_details = []
    for qid, cases in expected_by_qid.items():
        if qid not in scored_by_qid:
            continue
        scored = scored_by_qid[qid]
        # Use the first controlled case for this question as the expected reference.
        case = cases[0]
        exp_marks = float(case.get("expected_marks", 0))
        awarded = float(scored.get("awarded_marks", 0))
        diff = awarded - exp_marks
        exact = abs(diff) < 1e-9
        within = abs(diff) <= 1.0 + 1e-9
        over = awarded > exp_marks + 1e-9
        under = awarded < exp_marks - 1e-9
        invalid = scored.get("review_status", "ok") != "ok"
        detail = {
            "question_id": qid,
            "awarded_marks": awarded,
            "expected_marks": exp_marks,
            "difference": diff,
            "exact_agreement": exact,
            "within_one_mark": within,
            "over_marking": over,
            "under_marking": under,
            "scoring_method": scored.get("scoring_method"),
            "review_status": scored.get("review_status"),
            "max_marks": scored.get("max_marks"),
            "expected_method": case.get("method"),
            "expected_reason": case.get("reason"),
            "counts_toward_performance": scored.get("counts_toward_performance"),
            "is_invalid": invalid,
        }
        all_details.append(detail)
        comparison_results[qid] = {
            "total_compared": 1,
            "exact_agreement": int(exact),
            "within_one_mark": int(within),
            "over_marking": int(over),
            "under_marking": int(under),
            "invalid_scores": int(invalid),
            "details": [detail],
        }

    # Aggregate summary across all details.
    total_compared = len(all_details)
    exact_count = sum(1 for d in all_details if d["exact_agreement"])
    within_count = sum(1 for d in all_details if d["within_one_mark"])
    over_count = sum(1 for d in all_details if d["over_marking"])
    under_count = sum(1 for d in all_details if d["under_marking"])
    invalid_count = sum(1 for d in all_details if d["is_invalid"])
    mae = (sum(abs(d["difference"]) for d in all_details) / total_compared) if total_compared else 0.0
    summary = {
        "total_compared": total_compared,
        "exact_agreement": exact_count,
        "within_one_mark": within_count,
        "over_marking": over_count,
        "under_marking": under_count,
        "invalid_scores": invalid_count,
        "exact_agreement_pct": round(100.0 * exact_count / total_compared, 2) if total_compared else 0.0,
        "within_one_mark_pct": round(100.0 * within_count / total_compared, 2) if total_compared else 0.0,
        "over_marking_pct": round(100.0 * over_count / total_compared, 2) if total_compared else 0.0,
        "under_marking_pct": round(100.0 * under_count / total_compared, 2) if total_compared else 0.0,
        "invalid_pct": round(100.0 * invalid_count / total_compared, 2) if total_compared else 0.0,
        "mean_absolute_error": round(mae, 4),
    }

    return {
        "total_questions": len(scores),
        "questions_with_expected": len(expected_by_qid),
        "by_type": by_type,
        "by_subject": by_subject,
        "comparison_results": comparison_results,
        "summary": summary,
    }


def summarize(scores: List[Dict[str, Any]], total_benchmark_questions: int = 500) -> Dict[str, Any]:
    total = len(scores)
    if total == 0:
        return {
            "rows": 0, "valid_rows": 0, "coverage": 0.0, "mean_awarded": 0.0,
            "mean_normalized": 0.0, "marks_weighted_mean": 0.0, "review_status_breakdown": {},
            "subject_breakdown": {}, "type_breakdown": {}, "year_breakdown": {},
            "split_breakdown": {}, "old_vs_newest": {"older": 0, "newest": 0},
            "duplicate_count": 0, "duplicate_ids": [],
            "failed_requests": 0, "invalid_judge_responses": 0, "judge_errors": 0,
            "manual_review": 0, "blank_answers": 0, "missing_schemes": 0,
            "missing_answers": 0, "mock_answers": 0,
            "hash_verification": {"benchmark_match": None, "marking_match": None},
            "judge_config": {"judge_model": None, "prompt_version": None},
        }

    valid = [s for s in scores if s.get("counts_toward_performance") is True]
    awarded = [float(s.get("awarded_marks", 0)) for s in valid]
    maxs = [float(s.get("max_marks", 0)) for s in valid]
    mean_norm = (sum(awarded) / sum(maxs) * 100.0) if sum(maxs) else 0.0
    mean_awarded = (sum(awarded) / len(awarded)) if awarded else 0.0
    coverage = (len(valid) / total_benchmark_questions) if total_benchmark_questions else 0.0

    # Duplicate question IDs are reported for auditability but do not change
    # the existing row-level summaries.
    qid_list = [s.get("question_id") or s.get("id") for s in scores]
    qid_set = set(qid_list)
    duplicate_ids = sorted({qid for qid in qid_set if qid is not None and qid_list.count(qid) > 1})
    duplicate_count = len(qid_list) - len(qid_set)

    status_counter = Counter(s.get("review_status", "unknown") for s in scores)
    subject_counter: Counter = Counter()
    type_counter: Counter = Counter()
    year_counter: Counter = Counter()
    split_counter: Counter = Counter()

    # Try to enrich metadata from local benchmark files.
    benchmark = []
    marking = []
    for cand in (ROOT / "data" / "runs" / "pilot" / "pilot_benchmark.jsonl",
                 ROOT / "data" / "benchmark" / "v1" / "benchmark.jsonl"):
        if cand.exists():
            benchmark = load_benchmark(cand)
            break
    for cand in (ROOT / "data" / "runs" / "pilot" / "pilot_marking_schemes.jsonl",
                 ROOT / "data" / "benchmark" / "v1" / "marking_schemes.jsonl"):
        if cand.exists():
            marking = load_benchmark(cand)
            break

    for s in scores:
        qid = s.get("question_id", "")
        if not qid:
            continue
        meta = extract_question_metadata(qid, benchmark, marking)
        if meta.get("subject"):
            subject_counter[meta["subject"]] += 1
        if meta.get("type"):
            type_counter[meta["type"]] += 1
        if meta.get("year") is not None:
            year_counter[str(meta["year"])] += 1
        if meta.get("split"):
            split_counter[meta["split"]] += 1

    older_count = 0
    newest_count = 0
    for year, count in year_counter.items():
        if int(year) < 2026:
            older_count += count
        else:
            newest_count += count

    subject_breakdown = dict(sorted(subject_counter.items()))
    type_breakdown = dict(sorted(type_counter.items()))
    year_breakdown = dict(sorted(year_counter.items()))
    split_breakdown = dict(sorted(split_counter.items()))

    judge_model = None
    prompt_version = None
    for s in scores[:1]:
        judge_model = s.get("judge_model_id") or s.get("judge_model")
        prompt_version = s.get("judge_prompt_version")

    return {
        "rows": total,
        "valid_rows": len(valid),
        "coverage": round(coverage, 4),
        "mean_awarded": round(mean_awarded, 4),
        "mean_normalized": round(mean_norm, 4),
        "marks_weighted_mean": round(mean_norm, 4),
        "review_status_breakdown": dict(status_counter),
        "subject_breakdown": subject_breakdown,
        "type_breakdown": type_breakdown,
        "year_breakdown": year_breakdown,
        "split_breakdown": split_breakdown,
        "old_vs_newest": {"older": older_count, "newest": newest_count},
        "duplicate_count": duplicate_count,
        "duplicate_ids": duplicate_ids,
        "failed_requests": status_counter.get("failed_request", 0),
        "invalid_judge_responses": status_counter.get("invalid_judge_response", 0),
        "judge_errors": status_counter.get("judge_error", 0),
        "manual_review": status_counter.get("manual_review", 0),
        "blank_answers": status_counter.get("blank_answer", 0),
        "missing_schemes": status_counter.get("missing_scheme", 0),
        "missing_answers": status_counter.get("missing_answer", 0),
        "mock_answers": sum(1 for s in scores if s.get("answer_mock")),
        "hash_verification": {"benchmark_match": None, "marking_match": None},
        "judge_config": {"judge_model": judge_model, "prompt_version": prompt_version},
    }


def verify_hashes(benchmark_path: Path, marking_schemes_path: Path,
                  expected_benchmark_hash: Optional[str] = None,
                  expected_marking_hash: Optional[str] = None) -> Dict[str, Any]:
    bh = sha256_file(benchmark_path) if benchmark_path.exists() else None
    mh = sha256_file(marking_schemes_path) if marking_schemes_path.exists() else None
    return {
        "benchmark_hash": bh,
        "marking_hash": mh,
        "benchmark_match": (bh == expected_benchmark_hash) if expected_benchmark_hash else None,
        "marking_match": (mh == expected_marking_hash) if expected_marking_hash else None,
    }


def print_leaderboard(rows_out: List[Dict[str, Any]]) -> None:
    if not rows_out:
        print("No score files found.")
        return
    print(f"{'path':45} {'rows':>6} {'valid':>6} {'coverage':>9} {'mean_norm':>10}")
    for s in rows_out:
        print(f"{str(s.get('path', ''))[:45]:45} {s.get('rows', 0):6} {s.get('valid_rows', 0):6} {s.get('coverage', 0):9.3f} {s.get('mean_normalized', 0):10.4f}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--glob", default="data/runs/*/scores.jsonl")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--benchmark", default=None)
    ap.add_argument("--marking-schemes", default=None)
    ap.add_argument("--hash-verification", action="store_true")
    ap.add_argument("--expected-benchmark-hash", default=None)
    ap.add_argument("--expected-marking-hash", default=None)
    args = ap.parse_args(argv)

    import glob as globmod
    paths = sorted(Path(p) for p in globmod.glob(args.glob, recursive=True))
    rows_out = []
    for p in paths:
        scores = load_scores(p)
        s = summarize(scores)
        s["path"] = str(p)
        if args.hash_verification or args.expected_benchmark_hash or args.expected_marking_hash:
            bp = Path(args.benchmark) if args.benchmark else None
            mp = Path(args.marking_schemes) if args.marking_schemes else None
            if bp and mp:
                hv = verify_hashes(bp, mp, args.expected_benchmark_hash, args.expected_marking_hash)
                s["hash_verification"] = {
                    "benchmark_match": hv["benchmark_match"],
                    "marking_match": hv["marking_match"],
                }
        rows_out.append(s)

    if not rows_out:
        print("No score files found.")
        return 0
    if args.json:
        print(json.dumps(rows_out, indent=2))
        return 0
    print_leaderboard(rows_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# ---------------------------------------------------------------------------
# Evaluator / judge comparison utilities
# ---------------------------------------------------------------------------

def _elapsed_seconds(manifest):
    if not isinstance(manifest, dict):
        return None
    try:
        from datetime import datetime
        fmts = ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%S%z")
        start = manifest.get("started_at")
        finish = manifest.get("finished_at")
        if not start or not finish:
            return None
        for fmt in fmts:
            try:
                s = datetime.strptime(start, fmt)
                f = datetime.strptime(finish, fmt)
                return round((f - s).total_seconds(), 3)
            except ValueError:
                continue
    except Exception:
        return None
    return None


def _load_judge_input(src):
    path = None
    manifest = None
    if isinstance(src, (str, Path)):
        p = Path(src)
        if p.is_dir():
            p = p / "scores.jsonl"
        path = p
        records = load_scores(p)
        if p.parent.exists():
            mp = p.parent / "run_manifest.json"
            if mp.exists():
                try:
                    manifest = json.loads(mp.read_text(encoding="utf-8"))
                except Exception:
                    manifest = None
    elif isinstance(src, dict):
        if "scores" in src and isinstance(src["scores"], list):
            records = [dict(r) for r in src["scores"]]
        elif "records" in src and isinstance(src["records"], list):
            records = [dict(r) for r in src["records"]]
        else:
            if "question_id" in src or "awarded_marks" in src:
                records = [dict(src)]
            else:
                records = []
        manifest = src.get("manifest") or src.get("run_manifest")
        path = src.get("path")
    elif isinstance(src, (list, tuple)):
        records = [dict(r) for r in src if isinstance(r, dict)]
        manifest = None
        path = None
    else:
        records = []
        manifest = None
        path = None
    return records, manifest, path


def _valid_grade(record):
    return bool(record.get("counts_toward_performance")) or record.get("review_status") in ("ok", "blank_answer")


def _failed_grade(record):
    return not _valid_grade(record)


def _subjective_records(records):
    return [r for r in records if str(r.get("scoring_method", "")).lower() not in ("deterministic",)]


def _token_totals(records):
    totals = {"prompt": 0, "completion": 0, "total": 0}
    for r in records:
        tu = r.get("token_usage") or {}
        for key in totals:
            totals[key] += int(tu.get(key, 0) or 0)
    return totals


def _rubric_items(record):
    items = []
    for key in ("per_step_evaluation", "rubric_evaluation"):
        for entry in (record.get(key) or []):
            if isinstance(entry, dict):
                items.append(entry)
    return items


def _step_award_map(record):
    out = {}
    for entry in _rubric_items(record):
        idx = entry.get("step_index", entry.get("item"))
        if idx is None:
            continue
        out[idx] = bool(entry.get("awarded"))
    return out


def _pairwise_rubric_agreement(records_a, records_b):
    by_a = {r.get("question_id"): r for r in records_a if r.get("question_id")}
    by_b = {r.get("question_id"): r for r in records_b if r.get("question_id")}
    matches = 0
    total = 0
    for qid in set(by_a) & set(by_b):
        ma = _step_award_map(by_a[qid])
        mb = _step_award_map(by_b[qid])
        for idx in set(ma) & set(mb):
            total += 1
            if ma[idx] == mb[idx]:
                matches += 1
    if total == 0:
        return None
    return round(100.0 * matches / total, 2)


def _judge_summary(records, manifest=None):
    valid = sum(1 for r in records if _valid_grade(r))
    failed = sum(1 for r in records if _failed_grade(r))
    subjective = _subjective_records(records)
    subjective_valid = sum(1 for r in subjective if _valid_grade(r))
    return {
        "total_grades": len(records),
        "valid_grades": valid,
        "failed_grades": failed,
        "subjective_total": len(subjective),
        "subjective_valid": subjective_valid,
        "subjective_success_rate": round(100.0 * subjective_valid / len(subjective), 2) if subjective else None,
        "token_usage": _token_totals(records),
        "estimated_cost_usd": round(sum(float(r.get("estimated_cost_usd", 0) or 0) for r in records), 6),
        "latency_seconds": _elapsed_seconds(manifest),
    }

def _pairwise_marks(records_a, records_b):
    by_a = {r.get("question_id"): r for r in records_a if r.get("question_id")}
    by_b = {r.get("question_id"): r for r in records_b if r.get("question_id")}
    common = sorted(set(by_a) & set(by_b))
    exact = 0
    within = 0
    diffs = []
    signed_diffs = []
    unresolved = []
    for qid in common:
        a = float(by_a[qid].get("awarded_marks", 0) or 0)
        b = float(by_b[qid].get("awarded_marks", 0) or 0)
        signed = a - b
        diff = abs(signed)
        diffs.append(diff)
        signed_diffs.append(signed)
        if diff < 1e-9:
            exact += 1
        if diff <= 1.0 + 1e-9:
            within += 1
        if (diff > 1.0 + 1e-9
                or not _valid_grade(by_a[qid])
                or not _valid_grade(by_b[qid])):
            unresolved.append(qid)
    n = len(common)
    mad = (sum(diffs) / n) if n else 0.0
    signed_bias = (sum(signed_diffs) / n) if n else 0.0
    return {
        "common_questions": n,
        "exact_agreement": exact,
        "exact_agreement_pct": round(100.0 * exact / n, 2) if n else 0.0,
        "within_one_mark": within,
        "within_one_mark_pct": round(100.0 * within / n, 2) if n else 0.0,
        "mean_absolute_difference": round(mad, 4),
        "signed_bias": round(signed_bias, 4),
        "unresolved_disagreements": unresolved,
        "unresolved_disagreement_count": len(unresolved),
        "rubric_level_agreement_pct": _pairwise_rubric_agreement(records_a, records_b),
    }


def _human_comparison(records, human_records):
    if not human_records:
        return None
    human_by_q = {}
    for r in human_records:
        qid = r.get("question_id")
        if not qid:
            continue
        if r.get("review_status") == "graded" or "human_marks" in r:
            human_by_q[qid] = r
    by_judge = {r.get("question_id"): r for r in records if r.get("question_id")}
    common = sorted(set(by_judge) & set(human_by_q))
    exact = 0
    within = 0
    diffs = []
    rubric_matches = 0
    rubric_total = 0
    for qid in common:
        j = float(by_judge[qid].get("awarded_marks", 0) or 0)
        h = float(human_by_q[qid].get("human_marks", 0) or 0)
        diff = abs(j - h)
        diffs.append(diff)
        if diff < 1e-9:
            exact += 1
        if diff <= 1.0 + 1e-9:
            within += 1
        human_step_marks = human_by_q[qid].get("step_marks")
        if isinstance(human_step_marks, dict):
            jmap = _step_award_map(by_judge[qid])
            for idx, awarded in jmap.items():
                if str(idx) in human_step_marks:
                    rubric_total += 1
                    human_awarded = float(human_step_marks.get(str(idx), 0) or 0) > 0
                    if human_awarded == awarded:
                        rubric_matches += 1
    n = len(common)
    return {
        "common_questions": n,
        "exact_agreement": exact,
        "exact_agreement_pct": round(100.0 * exact / n, 2) if n else 0.0,
        "within_one_mark": within,
        "within_one_mark_pct": round(100.0 * within / n, 2) if n else 0.0,
        "mean_absolute_difference": round((sum(diffs) / n) if n else 0.0, 4),
        "rubric_level_agreement_pct": round(100.0 * rubric_matches / rubric_total, 2) if rubric_total else None,
    }


def compute_controlled_metrics(score_rows: List[Dict[str, Any]],
                              controlled: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compare controlled-case AI scores against independently established expected marks.

    This is a reference-accuracy helper, not an AI-judge agreement helper.
    """
    controlled_by_case = {c.get("case_id"): c for c in (controlled or []) if c.get("case_id")}
    compared = []
    for row in score_rows or []:
        case_id = row.get("case_id")
        case = controlled_by_case.get(case_id, {})
        expected = row.get("expected_marks")
        if expected is None:
            expected = case.get("expected_marks")
        if expected is None:
            continue
        awarded = float(row.get("awarded_marks", 0.0))
        expected_f = float(expected)
        max_marks = row.get("max_marks")
        if max_marks is None:
            max_marks = case.get("max_marks")
        max_marks = float(max_marks) if max_marks is not None else 0.0
        difference = awarded - expected_f
        compared.append({
            "case_id": case_id,
            "question_id": row.get("question_id"),
            "variant": row.get("variant", case.get("variant")),
            "awarded_marks": awarded,
            "expected_marks": expected_f,
            "max_marks": max_marks,
            "difference": difference,
            "absolute_difference": abs(difference),
            "review_status": row.get("review_status"),
            "counts_toward_performance": bool(row.get("counts_toward_performance")),
        })

    total = len(compared)
    exact = sum(1 for c in compared if abs(c["difference"]) <= 1e-9)
    within_half = sum(1 for c in compared if abs(c["difference"]) <= 0.5 + 1e-9)
    within_one = sum(1 for c in compared if abs(c["difference"]) <= 1.0 + 1e-9)
    mae = (sum(c["absolute_difference"] for c in compared) / total) if total else 0.0
    rmse = sqrt(sum(c["difference"] ** 2 for c in compared) / total) if total else 0.0
    signed_bias = (sum(c["difference"] for c in compared) / total) if total else 0.0
    max_disagreement = max((c["absolute_difference"] for c in compared), default=0.0)
    bound_violations = [
        c for c in compared
        if c["awarded_marks"] < -1e-9 or (c["max_marks"] > 0 and c["awarded_marks"] > c["max_marks"] + 1e-9)
    ]
    valid_grades = sum(
        1 for row in (score_rows or [])
        if row.get("review_status") == "ok" and bool(row.get("counts_toward_performance"))
    )
    failed_grades = sum(
        1 for row in (score_rows or [])
        if row.get("review_status") in ("judge_error", "invalid_judge_response", "failed_request")
    )
    by_variant: Dict[str, Dict[str, Any]] = {}
    for c in compared:
        variant = str(c.get("variant") or "unknown")
        bucket = by_variant.setdefault(variant, {
            "total": 0, "exact": 0, "within_one": 0, "absolute_error_sum": 0.0,
        })
        bucket["total"] += 1
        if abs(c["difference"]) <= 1e-9:
            bucket["exact"] += 1
        if abs(c["difference"]) <= 1.0 + 1e-9:
            bucket["within_one"] += 1
        bucket["absolute_error_sum"] += c["absolute_difference"]
    for bucket in by_variant.values():
        t = bucket["total"]
        bucket["mean_absolute_error"] = round(bucket["absolute_error_sum"] / t, 4) if t else 0.0
        del bucket["absolute_error_sum"]

    return {
        "total_compared": total,
        "exact_agreement": exact,
        "within_0_5_mark": within_half,
        "within_one_mark": within_one,
        "mean_absolute_error": round(mae, 4),
        "root_mean_squared_error": round(rmse, 4),
        "signed_bias": round(signed_bias, 4),
        "max_disagreement": round(max_disagreement, 4),
        "valid_grades": valid_grades,
        "failed_grades": failed_grades,
        "missing_scores": max(0, len(controlled or []) - len(score_rows or [])),
        "mark_bound_violations": len(bound_violations),
        "bound_violation_case_ids": [c["case_id"] for c in bound_violations],
        "by_variant": by_variant,
    }


def compare_judges(*args, **kwargs):
    runs = {}
    if "judge_runs" in kwargs:
        runs.update(kwargs.pop("judge_runs"))
    if "runs" in kwargs:
        runs.update(kwargs.pop("runs"))
    if "judges" in kwargs:
        val = kwargs.pop("judges")
        if isinstance(val, dict):
            runs.update(val)

    if len(args) == 1 and isinstance(args[0], dict):
        runs.update(args[0])
    elif len(args) >= 2:
        runs.setdefault("judge_1", args[0])
        runs.setdefault("judge_2", args[1])
        if len(args) > 2 and kwargs.get("human") is None and kwargs.get("human_scores") is None and kwargs.get("human_grades") is None:
            kwargs["human"] = args[2]
    elif len(args) == 1 and isinstance(args[0], (list, tuple)) and len(args[0]) >= 2:
        runs.setdefault("judge_1", args[0][0])
        runs.setdefault("judge_2", args[0][1])
        if len(args[0]) > 2:
            kwargs.setdefault("human", args[0][2])

    if not runs:
        raise ValueError("compare_judges requires at least two judge inputs")

    normalized_runs = {}
    for i, (name, src) in enumerate(runs.items()):
        key = str(name) if name not in (None, "") else "judge_{}".format(i + 1)
        normalized_runs[key] = src
    runs = normalized_runs

    human_src = kwargs.get("human", kwargs.get("human_scores", kwargs.get("human_grades", kwargs.get("human_path"))))
    loaded = {}
    manifests = {}
    for name, src in runs.items():
        records, manifest, path = _load_judge_input(src)
        loaded[name] = records
        manifests[name] = manifest

    human_records = None
    if human_src is not None:
        human_records, _, _ = _load_judge_input(human_src)

    judge_names = list(loaded.keys())
    result = {
        "judges": judge_names,
        "per_judge": {},
        "pairwise": {},
        "human_comparison": {},
        "same_family_bias": [],
    }
    for name in judge_names:
        result["per_judge"][name] = _judge_summary(loaded[name], manifests.get(name))

    for i in range(len(judge_names)):
        for j in range(i + 1, len(judge_names)):
            a = judge_names[i]
            b = judge_names[j]
            result["pairwise"]["{}_vs_{}".format(a, b)] = _pairwise_marks(loaded[a], loaded[b])

    if human_records:
        for name in judge_names:
            hc = _human_comparison(loaded[name], human_records)
            if hc is not None:
                result["human_comparison"][name] = hc

    lowered = [n.lower() for n in judge_names]
    if any("glm" in n for n in lowered):
        result["same_family_bias"].append(
            "GLM 5.3 Flash judge shares a model family with benchmark participant GLM 4.7 Flash; compare against Kimi and human grades."
        )
    if any("mistral" in n for n in lowered):
        result["same_family_bias"].append(
            "Mistral Large 4 judge shares a model family with benchmark participant Mistral Small 3.1; compare against Kimi and human grades."
        )
    if not result["same_family_bias"]:
        result["same_family_bias"].append("No same-family benchmark participants identified for the supplied judges.")

    return result

compare_judge_runs = compare_judges
compare_evaluators = compare_judges
evaluator_comparison = compare_judges
compare_judge_outputs = compare_judges
judge_comparison_report = compare_judges
