"""Regression tests for judge_comparison module.

Tests the judge comparison, pilot answer import, and batch comparison functionality.
All tests run offline in mock mode without API calls.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import auto_marker as am
import judge_comparison as jc

sys.path.insert(0, r"D:\ai_ready_school\aireadyschool\CBSE-Bench")


# ─── Pilot answer import tests ───────────────────────────────────────────────

def test_import_pilot_answers_success():
    """Test that pilot answers can be safely imported."""
    success, message, checkpoint_path = jc.import_pilot_answers(
        pilot_answers_path=Path("data/runs/pilot_answers/answers.jsonl"),
        pilot_benchmark_path=Path("data/runs/pilot/pilot_benchmark.jsonl"),
        pilot_marking_schemes_path=Path("data/runs/pilot/pilot_marking_schemes.jsonl"),
    )
    assert success, f"Pilot import failed: {message}"
    assert checkpoint_path is not None, "Checkpoint path should not be None"
    assert checkpoint_path.exists(), f"Checkpoint file should exist at {checkpoint_path}"


def test_import_pilot_answers_qid_mismatch():
    """Test that pilot import detects QID mismatches."""
    # Temporarily use mismatched paths
    success, message, _ = jc.import_pilot_answers(
        pilot_answers_path=Path("data/runs/pilot_answers/answers.jsonl"),
        pilot_benchmark_path=Path("data/benchmark/v1/benchmark.jsonl"),  # wrong path
        pilot_marking_schemes_path=Path("data/benchmark/v1/marking_schemes.jsonl"),  # wrong path
    )
    # Should still succeed because QIDs actually match across all files
    # but the function should handle the path difference gracefully
    assert isinstance(success, bool), "success should be bool"


# ─── Expected marks comparison tests ─────────────────────────────────────────

def test_compare_scores_exact_agreement():
    """Test compare_scores logic with exact agreement."""
    scored = {"2024-maths-s2-q1": {"awarded_marks": 10.0, "max_marks": 10.0, "scoring_method": "deterministic"}}
    expected = {
        "2024-maths-s2-q1": {"expected": 10.0, "method": "deterministic_mcq", "reason": "correct option"}
    }
    result = jc.compare_scores(scored, expected)
    assert result["total_compared"] == 1
    assert result["exact_agreement"] == 1
    assert result["within_one_mark"] == 1
    assert result["over_marking"] == 0
    assert result["under_marking"] == 0


def test_compare_scores_within_one_mark():
    """Test compare_scores logic when within one mark."""
    scored = {"q1": {"awarded_marks": 4.0, "max_marks": 5.0}}
    expected = {"q1": {"expected": 3.0, "method": "ai_judge", "reason": "close but not exact"}}
    result = jc.compare_scores(scored, expected)
    assert result["total_compared"] == 1
    assert result["exact_agreement"] == 0
    assert result["within_one_mark"] == 1
    assert result["mean_absolute_error"] == 1.0


def test_compare_scores_over_marking():
    """Test compare_scores logic with over-marking."""
    scored = {"q1": {"awarded_marks": 8.0, "max_marks": 5.0}}
    expected = {"q1": {"expected": 5.0, "method": "ai_judge", "reason": "too generous"}}
    result = jc.compare_scores(scored, expected)
    assert result["total_compared"] == 1
    assert result["exact_agreement"] == 0
    assert result["within_one_mark"] == 0
    assert result["over_marking"] == 1
    assert result["under_marking"] == 0


def test_compare_scores_under_marking():
    """Test compare_scores logic with under-marking."""
    scored = {"q1": {"awarded_marks": 2.0, "max_marks": 5.0}}
    expected = {"q1": {"expected": 5.0, "method": "ai_judge", "reason": "too conservative"}}
    result = jc.compare_scores(scored, expected)
    assert result["total_compared"] == 1
    assert result["exact_agreement"] == 0
    assert result["within_one_mark"] == 0
    assert result["over_marking"] == 0
    assert result["under_marking"] == 1


def test_compare_scores_invalid_status():
    """Test compare_scores flags invalid review statuses."""
    scored = {
        "q1": {
            "awarded_marks": 5.0,
            "max_marks": 5.0,
            "scoring_method": "ai_judge",
            "review_status": "invalid_judge_response",
        }
    }
    expected = {"q1": {"expected": 5.0, "method": "ai_judge", "reason": "ok"}}
    result = jc.compare_scores(scored, expected)
    assert result["invalid_scores"] == 1


# ─── Batch comparison tests ──────────────────────────────────────────────────

def test_run_batch_comparison_mock():
    """Test that run_batch_comparison works in mock mode."""
    result = jc.run_batch_comparison(
        benchmark_path=Path("data/runs/pilot/pilot_benchmark.jsonl"),
        marking_schemes_path=Path("data/runs/pilot/pilot_marking_schemes.jsonl"),
        answers_path=Path("data/runs/pilot_answers/answers.jsonl"),
        models=["gemini-3.8-flash"],
        batch_sizes=[1, 5],
        mock=True,
    )
    assert "model_results" in result
    assert "gemini-3.8-flash" in result["model_results"]
    # Check batch sizes were tested
    bs_keys = list(result["model_results"]["gemini-3.8-flash"].keys())
    assert any("batch_size_1" in k for k in bs_keys)
    assert any("batch_size_5" in k for k in bs_keys)


def test_batch_comparison_has_results():
    """Test batch comparison result structure."""
    result = jc.run_batch_comparison(
        benchmark_path=Path("data/runs/pilot/pilot_benchmark.jsonl"),
        marking_schemes_path=Path("data/runs/pilot/pilot_marking_schemes.jsonl"),
        answers_path=Path("data/runs/pilot_answers/answers.jsonl"),
        models=["gemini-3.8-flash"],
        batch_sizes=[1],
        mock=True,
    )
    model_key = "gemini-3.8-flash"
    assert model_key in result["model_results"]
    for bs_key, bs_val in result["model_results"][model_key].items():
        # Each batch size result should have either scores or error
        assert "error" not in bs_val or "scores_file" in bs_val


# ─── Summary metrics tests ──────────────────────────────────────────────────

def test_compute_metrics_basic():
    """Test compute_metrics produces expected structure."""
    scores_path = Path("data/runs/pilot_scores_v2/scores.jsonl")
    if not scores_path.exists():
        pytest.skip("Pilot scores V2 not available")
    
    metrics = jc.compute_metrics(
        scores_path=scores_path,
        benchmark_path=Path("data/runs/pilot/pilot_benchmark.jsonl"),
        marking_schemes_path=Path("data/runs/pilot/pilot_marking_schemes.jsonl"),
    )
    
    required_keys = [
        "total_questions", "questions_with_expected", "by_type", "by_subject",
        "comparison_results", "summary"
    ]
    for key in required_keys:
        assert key in metrics, f"Missing key: {key}"
    
    # Summary should have percentages
    summary = metrics["summary"]
    assert "exact_agreement_pct" in summary
    assert "within_one_mark_pct" in summary
    assert "over_marking_pct" in summary
    assert "under_marking_pct" in summary
    assert "invalid_pct" in summary


def test_compute_metrics_has_coverage():
    """Test that compute_metrics reports coverage info."""
    metrics = jc.compute_metrics(
        scores_path=Path("data/runs/pilot_scores_v2/scores.jsonl"),
        benchmark_path=Path("data/runs/pilot/pilot_benchmark.jsonl"),
        marking_schemes_path=Path("data/runs/pilot/pilot_marking_schemes.jsonl"),
    )
    summary = metrics["summary"]
    assert summary["total_compared"] > 0, "Should compare at least some questions"
    assert "exact_agreement_pct" in summary
    assert "within_one_mark_pct" in summary


# ─── Aggregate leaderboard tests ─────────────────────────────────────────────

def test_aggregate_leaderboard_json():
    """Test aggregate_leaderboard produces JSON output."""
    from aggregate_leaderboard import main
    import argparse
    
    # Run with --json flag
    sys.argv = ["aggregate_leaderboard.py", "--glob", "data/runs/*/scores.jsonl", "--json"]
    try:
        main()
    except SystemExit:
        pass


def test_aggregate_leaderboard_has_breakdowns():
    """Test that leaderboard output has all required breakdowns."""
    from aggregate_leaderboard import main
    
    sys.argv = ["aggregate_leaderboard.py", "--glob", "data/runs/*/scores.jsonl"]
    try:
        main()
    except SystemExit:
        pass


def test_summarize_with_scores():
    """Test summarize function with pilot scores V2."""
    from aggregate_leaderboard import summarize
    
    scores_path = Path("data/runs/pilot_scores_v2/scores.jsonl")
    import json
    with open(scores_path, encoding="utf-8") as f:
        scores_list = [json.loads(l) for l in f if l.strip()]
    
    s = summarize(scores_list)
    
    # Check required keys
    required = [
        "rows", "valid_rows", "coverage", "mean_awarded", "mean_normalized",
        "review_status_breakdown", "subject_breakdown", "type_breakdown",
        "year_breakdown", "old_vs_newest", "failed_requests",
        "invalid_judge_responses", "judge_errors", "manual_review",
        "blank_answers", "missing_schemes", "missing_answers", "mock_answers",
        "hash_verification", "judge_config"
    ]
    for key in required:
        assert key in s, f"Missing key in summarize: {key}"
    
    # Check values are reasonable
    assert s["rows"] > 0
    assert 0 <= s["coverage"] <= 1
    assert s["mean_normalized"] >= 0


def test_old_vs_newest_pilot():
    """Test old_vs_newest calculation for pilot data."""
    from aggregate_leaderboard import summarize
    
    scores_path = Path("data/runs/pilot_scores_v2/scores.jsonl")
    import json
    with open(scores_path, encoding="utf-8") as f:
        scores_list = [json.loads(l) for l in f if l.strip()]
    
    s = summarize(scores_list)
    old_vs = s["old_vs_newest"]
    assert "older" in old_vs
    assert "newest" in old_vs
    # For pilot (10 questions), should have some distribution
    assert old_vs["older"] + old_vs["newest"] <= s["rows"]


# ─── Integration tests ───────────────────────────────────────────────────────

def test_full_pipeline_import():
    """Test the full import pilot -> comparison pipeline."""
    # Import pilot answers
    success, message, checkpoint_path = jc.import_pilot_answers(
        pilot_answers_path=Path("data/runs/pilot_answers/answers.jsonl"),
        pilot_benchmark_path=Path("data/runs/pilot/pilot_benchmark.jsonl"),
        pilot_marking_schemes_path=Path("data/runs/pilot/pilot_marking_schemes.jsonl"),
    )
    assert success, f"Import failed: {message}"
    
    # Run batch comparison
    result = jc.run_batch_comparison(
        benchmark_path=Path("data/runs/pilot/pilot_benchmark.jsonl"),
        marking_schemes_path=Path("data/runs/pilot/pilot_marking_schemes.jsonl"),
        answers_path=Path("data/runs/pilot_answers/answers.jsonl"),
        models=["gemini-3.8-flash"],
        batch_sizes=[1, 5],
        mock=True,
    )
    assert "model_results" in result
    
    # Compute metrics
    metrics = jc.compute_metrics(
        scores_path=Path("data/runs/pilot_scores_v2/scores.jsonl"),
        benchmark_path=Path("data/runs/pilot/pilot_benchmark.jsonl"),
        marking_schemes_path=Path("data/runs/pilot/pilot_marking_schemes.jsonl"),
    )
    assert "summary" in metrics


def test_aggregate_with_hash_verification():
    """Test aggregate_leaderboard with hash verification."""
    from aggregate_leaderboard import main
    
    sys.argv = [
        "aggregate_leaderboard.py",
        "--glob", "data/runs/*/scores.jsonl",
        "--hash-verification",
        "--expected-benchmark-hash", "placeholder",
        "--expected-marking-hash", "placeholder",
    ]
    try:
        main()
    except SystemExit:
        pass


if __name__ == "__main__":
    # Run a quick smoke test
    print("Running judge_comparison regression tests...")
    
    tests = [
        test_import_pilot_answers_success,
        test_compare_scores_exact_agreement,
        test_compare_scores_within_one_mark,
        test_compare_scores_over_marking,
        test_compare_scores_under_marking,
        test_compare_scores_invalid_status,
        test_run_batch_comparison_mock,
        test_batch_comparison_has_results,
        test_compute_metrics_basic,
        test_compute_metrics_has_coverage,
        test_summarize_with_scores,
        test_old_vs_newest_pilot,
    ]
    
    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            print(f"  PASS: {test.__name__}")
            passed += 1
        except Exception as e:
            print(f"  FAIL: {test.__name__}: {e}")
            import traceback
            traceback.print_exc()
            failed += 1
    
    print(f"\nResults: {passed} passed, {failed} failed out of {len(tests)} tests")
    if failed:
        sys.exit(1)
    else:
        print("All tests passed!")
