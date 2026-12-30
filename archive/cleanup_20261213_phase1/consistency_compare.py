"""Consistency comparison for the corrected older-year-only judge experiment.

This module only reads existing score files. It never calls an API, modifies
benchmark data, prompts, or active grader outputs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parent


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_benchmark(path: Optional[Path]) -> List[Dict[str, Any]]:
    if path is None or not Path(path).exists():
        return []
    return load_jsonl(Path(path))


def discover_score_file(path: Optional[str | Path]) -> Optional[Path]:
    if path is None:
        return None
    p = Path(path)
    if p.is_dir():
        p = p / "scores.jsonl"
    return p


def _candidate_paths(base: Path, names: Sequence[str]) -> List[Path]:
    out: List[Path] = []
    for name in names:
        out.append(base / name / "scores.jsonl")
        out.append(base / name)
    return out


def resolve_default_path(base_dir: Path, names: Sequence[str]) -> Optional[Path]:
    for p in _candidate_paths(base_dir, names):
        if p.is_file():
            return p
        if p.is_dir() and (p / "scores.jsonl").is_file():
            return p / "scores.jsonl"
    # Fall back to the first conventional path even if absent.
    return base_dir / names[0] / "scores.jsonl"


def valid_score(record: Dict[str, Any]) -> Tuple[bool, List[str]]:
    """Return (is_valid, reasons)."""
    reasons: List[str] = []
    qid = record.get("question_id")
    if not qid:
        reasons.append("missing question_id")
    if record.get("mock") is True or record.get("answer_mock") is True:
        reasons.append("mock score")
    err = record.get("error_status")
    if err not in (None, "", "ok", "none"):
        reasons.append(f"failed/error status: {err}")
    review = record.get("review_status")
    if review not in ("ok", "blank_answer"):
        reasons.append(f"invalid review_status: {review}")
    if record.get("counts_toward_performance") is not True:
        reasons.append("does not count toward performance")
    if record.get("awarded_marks") is None:
        reasons.append("missing awarded_marks")
    if record.get("max_marks") is None:
        reasons.append("missing max_marks")
    if not record.get("judge_model_id"):
        reasons.append("missing judge_model_id")
    if not record.get("judge_prompt_version"):
        reasons.append("missing judge_prompt_version")
    try:
        float(record.get("awarded_marks"))
        float(record.get("max_marks"))
    except (TypeError, ValueError):
        reasons.append("non-numeric marks")
    return (len(reasons) == 0, reasons)


def validate_run(
    scores: List[Dict[str, Any]],
    run_name: str,
    expected_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    errors: List[str] = []
    ids = [s.get("question_id") for s in scores]
    if any(not i for i in ids):
        errors.append(f"{run_name}: missing question_id in one or more scores")
    counts = Counter(ids)
    duplicate_ids = sorted(qid for qid, c in counts.items() if qid and c > 1)
    if duplicate_ids:
        errors.append(f"{run_name}: duplicate question IDs: {duplicate_ids}")
    unique_ids = {qid for qid in ids if qid}

    # Reject missing/failed/mock/invalid scores.
    invalid_rows: List[Dict[str, Any]] = []
    for s in scores:
        ok, reasons = valid_score(s)
        if not ok:
            invalid_rows.append({"question_id": s.get("question_id"), "reasons": reasons})
    if invalid_rows:
        errors.append(f"{run_name}: {len(invalid_rows)} invalid score(s): {invalid_rows[:5]}")

    # Exactly 50 unique valid scores.
    if len(unique_ids) != 50:
        errors.append(f"{run_name}: expected 50 unique question IDs, found {len(unique_ids)}")

    # Judge configuration and prompt version consistency.
    judge_models = {s.get("judge_model_id") for s in scores if s.get("judge_model_id")}
    prompt_versions = {s.get("judge_prompt_version") for s in scores if s.get("judge_prompt_version")}
    if len(judge_models) > 1:
        errors.append(f"{run_name}: inconsistent judge_model_id values: {sorted(judge_models)}")
    if len(prompt_versions) > 1:
        errors.append(f"{run_name}: inconsistent judge_prompt_version values: {sorted(prompt_versions)}")

    if expected_ids is not None:
        expected_set = set(expected_ids)
        if unique_ids != expected_set:
            missing = sorted(expected_set - unique_ids)
            extra = sorted(unique_ids - expected_set)
            if missing:
                errors.append(f"{run_name}: missing expected question IDs: {missing[:10]}")
            if extra:
                errors.append(f"{run_name}: unexpected question IDs: {extra[:10]}")

    return {
        "run_name": run_name,
        "valid": len(errors) == 0,
        "errors": errors,
        "score_count": len(scores),
        "unique_count": len(unique_ids),
        "duplicate_ids": duplicate_ids,
        "invalid_rows": invalid_rows,
        "question_ids": sorted(unique_ids),
        "judge_model_id": next(iter(judge_models)) if len(judge_models) == 1 else sorted(judge_models),
        "judge_prompt_version": next(iter(prompt_versions)) if len(prompt_versions) == 1 else sorted(prompt_versions),
    }


def compare_two_runs(
    scores_a: List[Dict[str, Any]],
    scores_b: List[Dict[str, Any]],
    name_a: str,
    name_b: str,
) -> Dict[str, Any]:
    map_a = {s["question_id"]: s for s in scores_a}
    map_b = {s["question_id"]: s for s in scores_b}
    common_ids = sorted(set(map_a) & set(map_b))

    exact = 0
    within_one = 0
    abs_sum = 0.0
    signed_sum = 0.0
    max_diff = 0.0
    max_qid: Optional[str] = None
    disagreements: List[Dict[str, Any]] = []

    for qid in common_ids:
        a = float(map_a[qid]["awarded_marks"])
        b = float(map_b[qid]["awarded_marks"])
        diff = a - b
        is_exact = abs(diff) < 1e-9
        is_within = abs(diff) <= 1.0 + 1e-9
        if is_exact:
            exact += 1
        if is_within:
            within_one += 1
        abs_sum += abs(diff)
        signed_sum += diff
        if abs(diff) > max_diff + 1e-12:
            max_diff = abs(diff)
            max_qid = qid
        if not is_exact:
            disagreements.append(
                {
                    "question_id": qid,
                    name_a: a,
                    name_b: b,
                    "difference_a_minus_b": diff,
                    "exact_agreement": False,
                    "within_one_mark": is_within,
                }
            )

    n = len(common_ids)
    return {
        "run_a": name_a,
        "run_b": name_b,
        "total_compared": n,
        "exact_agreement": exact,
        "within_one_mark_agreement": within_one,
        "mean_absolute_difference": (abs_sum / n) if n else 0.0,
        "signed_difference": (signed_sum / n) if n else 0.0,
        "signed_difference_sum": signed_sum,
        "maximum_disagreement": max_diff,
        "maximum_disagreement_question": max_qid,
        "disagreements": disagreements,
    }


def compare_consistency(
    individual_a_path: Path,
    individual_b_path: Path,
    batch_path: Path,
    benchmark_path: Optional[Path] = None,
    out_path: Optional[Path] = None,
) -> Dict[str, Any]:
    ind_a_path = discover_score_file(individual_a_path)
    ind_b_path = discover_score_file(individual_b_path)
    batch_score_path = discover_score_file(batch_path)

    scores_a = load_jsonl(ind_a_path) if ind_a_path else []
    scores_b = load_jsonl(ind_b_path) if ind_b_path else []
    scores_batch = load_jsonl(batch_score_path) if batch_score_path else []

    benchmark = load_benchmark(benchmark_path)
    expected_ids = [r.get("id") for r in benchmark if r.get("id")] if benchmark else None

    validations = {
        "individual_a": validate_run(scores_a, "individual_a", expected_ids),
        "individual_b": validate_run(scores_b, "individual_b", expected_ids),
        "batch_5": validate_run(scores_batch, "batch_5", expected_ids),
    }

    all_errors: List[str] = []
    for v in validations.values():
        all_errors.extend(v["errors"])
    if all_errors:
        raise ValueError("Consistency run validation failed:\n" + "\n".join(all_errors))

    # Cross-run judge configuration/prompt version consistency.
    models = {validations[r]["judge_model_id"] for r in validations}
    prompts = {validations[r]["judge_prompt_version"] for r in validations}
    if len(models) > 1:
        raise ValueError(f"Inconsistent judge_model_id across runs: {sorted(models)}")
    if len(prompts) > 1:
        raise ValueError(f"Inconsistent judge_prompt_version across runs: {sorted(prompts)}")

    pairs = {
        "individual_a_vs_individual_b": compare_two_runs(scores_a, scores_b, "individual_a", "individual_b"),
        "individual_a_vs_batch_5": compare_two_runs(scores_a, scores_batch, "individual_a", "batch_5"),
        "individual_b_vs_batch_5": compare_two_runs(scores_b, scores_batch, "individual_b", "batch_5"),
    }

    ab = pairs["individual_a_vs_individual_b"]
    threshold = {
        "required_exact_agreement": 47,
        "total": 50,
        "actual_exact_agreement": ab["exact_agreement"],
        "passed": ab["exact_agreement"] >= 47,
    }

    report = {
        "experiment": "cbse-bench-judge-consistency-50-main",
        "benchmark_path": str(benchmark_path) if benchmark_path else None,
        "benchmark_hash": sha256_file(Path(benchmark_path)) if benchmark_path and Path(benchmark_path).exists() else None,
        "runs": {
            "individual_a": str(ind_a_path),
            "individual_b": str(ind_b_path),
            "batch_5": str(batch_score_path),
        },
        "validation": validations,
        "judge_model_id": next(iter(models)),
        "judge_prompt_version": next(iter(prompts)),
        "pairwise_comparisons": pairs,
        "question_level_disagreements": pairs["individual_a_vs_individual_b"]["disagreements"],
        "threshold_47_of_50": threshold,
    }

    if out_path is not None:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return report


def _default_paths(base_dir: Path) -> Tuple[Path, Path, Path]:
    a = resolve_default_path(base_dir, ["eval_individual_a"])
    b = resolve_default_path(base_dir, ["eval_individual_b"])
    batch = resolve_default_path(base_dir, ["eval_batch_5", "eval_batch5", "eval_batch"])
    return a, b, batch


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compare consistency judge runs (offline).")
    ap.add_argument("--consistency-dir", default="data/runs/consistency50_main")
    ap.add_argument("--individual-a", default=None)
    ap.add_argument("--individual-b", default=None)
    ap.add_argument("--batch", default=None)
    ap.add_argument("--benchmark", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    base_dir = Path(args.consistency_dir)
    if args.individual_a:
        ind_a = Path(args.individual_a)
    else:
        ind_a = _default_paths(base_dir)[0]
    if args.individual_b:
        ind_b = Path(args.individual_b)
    else:
        ind_b = _default_paths(base_dir)[1]
    if args.batch:
        batch = Path(args.batch)
    else:
        batch = _default_paths(base_dir)[2]
    benchmark = Path(args.benchmark) if args.benchmark else base_dir / "consistency_benchmark.jsonl"
    out = Path(args.out) if args.out else base_dir / "consistency_comparison.json"

    try:
        report = compare_consistency(ind_a, ind_b, batch, benchmark, out)
    except (ValueError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}")
        return 1

    ab = report["pairwise_comparisons"]["individual_a_vs_individual_b"]
    print(f"Individual A vs Individual B: exact={ab['exact_agreement']}/50, within1={ab['within_one_mark_agreement']}/50")
    print(f"Mean absolute difference: {ab['mean_absolute_difference']:.4f}")
    print(f"Signed difference: {ab['signed_difference']:.4f}")
    print(f"Maximum disagreement: {ab['maximum_disagreement']:.4f} ({ab['maximum_disagreement_question']})")
    print(f"47/50 threshold: {'PASS' if report['threshold_47_of_50']['passed'] else 'FAIL'}")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
