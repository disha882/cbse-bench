"""Regression tests for leaderboard requirements."""
from __future__ import annotations

import json
from pathlib import Path

import judge_comparison as jc
from aggregate_leaderboard import summarize, verify_hashes

SCORES = Path("data/runs/pilot_scores_v2/scores.jsonl")


def _scores():
    with open(SCORES, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def test_coverage_uses_benchmark_size():
    scores = _scores()
    s = summarize(scores, total_benchmark_questions=500)
    assert s["rows"] == len(scores)
    assert 0 <= s["coverage"] <= 1
    # coverage should be valid/500
    assert abs(s["coverage"] - (s["valid_rows"] / 500.0)) < 1e-9


def test_duplicate_detection():
    scores = _scores()
    # inject a duplicate
    dup = json.loads(json.dumps(scores[0]))
    s = summarize(scores + [dup], total_benchmark_questions=500)
    assert s["duplicate_count"] >= 1
    assert s["duplicate_ids"]


def test_hash_verification():
    # Use real files if present
    bench = Path("data/runs/pilot/pilot_benchmark.jsonl")
    mark = Path("data/runs/pilot/pilot_marking_schemes.jsonl")
    if not bench.exists() or not mark.exists():
        return
    hv = verify_hashes(bench, mark)
    assert "benchmark_hash" in hv or "benchmark_hash" in hv or "benchmark_match" in hv


def test_marks_weighted_mean():
    scores = _scores()
    s = summarize(scores, total_benchmark_questions=500)
    valid = [r for r in scores if r.get("counts_toward_performance") is True]
    awarded = sum(float(r.get("awarded_marks", 0)) for r in valid)
    maxs = sum(float(r.get("max_marks", 0)) for r in valid)
    expected = (awarded / maxs * 100.0) if maxs else 0.0
    assert abs(s["marks_weighted_mean"] - round(expected, 4)) < 1e-6
    assert abs(s["mean_normalized"] - round(expected, 4)) < 1e-6


def test_breakdowns_populated():
    scores = _scores()
    s = summarize(scores, total_benchmark_questions=500)
    assert s["subject_breakdown"]
    assert s["type_breakdown"]
    assert s["year_breakdown"]
    assert "split_breakdown" in s
    assert "older" in s["old_vs_newest"]
    assert "newest" in s["old_vs_newest"]


def test_exclusion_of_invalid_failed_mock():
    scores = _scores()
    s = summarize(scores, total_benchmark_questions=500)
    # valid_rows should be <= rows
    assert s["valid_rows"] <= s["rows"]
    # mock_answers counted
    assert "mock_answers" in s
    # coverage denominator is benchmark size not score count
    assert s["coverage"] == round(s["valid_rows"] / 500.0, 4)


def test_jc_summarize_hash_fields():
    scores = _scores()
    s = jc.summarize(scores, total_benchmark_questions=500)
    assert "hash_verification" in s
    assert "judge_config" in s


if __name__ == "__main__":
    tests = [test_coverage_uses_benchmark_size, test_duplicate_detection, test_hash_verification,
             test_marks_weighted_mean, test_breakdowns_populated, test_exclusion_of_invalid_failed_mock,
             test_jc_summarize_hash_fields]
    passed = failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS: {t.__name__}")
            passed += 1
        except Exception as e:
            print(f"FAIL: {t.__name__}: {e}")
            failed += 1
    print(f"\n{passed} passed, {failed} failed")
    if failed:
        raise SystemExit(1)