from __future__ import annotations

import json
import unittest
from pathlib import Path

import auto_marker as am
import cbse_bench_site as site
import judge_comparison as jc


class ScoringMethodRegressionTests(unittest.TestCase):
    def _run_judge(self, sc, q, cand, evals):
        orig = am.call_judge
        am.call_judge = lambda prompt, **kw: (
            json.dumps({"evaluations": evals}),
            {"prompt": 1, "completion": 1, "total": 2},
        )
        try:
            return am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            am.call_judge = orig

    def test_ai_judge_success_sets_scoring_method(self):
        sc = {
            "id": "q1",
            "marks": 2,
            "marking_scheme": [
                {"part": "", "choice": "", "step": "step one", "marks": 1.0},
                {"part": "", "choice": "", "step": "step two", "marks": 1.0},
            ],
            "rules": [{"part": "", "choice": "", "any_n": None, "cap": 2}],
            "reference_answer": "",
            "scheme_rule": "",
            "accepts_other_relevant": False,
            "has_figure": False,
            "type": "short",
        }
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "x", "status": "success"}
        evals = [
            {"item": 0, "awarded": True, "reason": "ok"},
            {"item": 1, "awarded": False, "reason": "no"},
        ]
        r = self._run_judge(sc, q, cand, evals)
        self.assertEqual(r["review_status"], "ok")
        self.assertEqual(r["scoring_method"], "ai_judge")


class ControlledMetricsRegressionTests(unittest.TestCase):
    def test_compute_controlled_metrics_basic(self):
        score_rows = [
            {
                "case_id": "c1",
                "question_id": "q1",
                "awarded_marks": 1.0,
                "expected_marks": 1.0,
                "max_marks": 1.0,
                "review_status": "ok",
                "counts_toward_performance": True,
            },
            {
                "case_id": "c2",
                "question_id": "q1",
                "awarded_marks": 0.5,
                "expected_marks": 1.0,
                "max_marks": 1.0,
                "review_status": "ok",
                "counts_toward_performance": True,
            },
        ]
        controlled = [
            {"case_id": "c1", "question_id": "q1", "expected_marks": 1.0, "max_marks": 1.0},
            {"case_id": "c2", "question_id": "q1", "expected_marks": 1.0, "max_marks": 1.0},
        ]
        metrics = jc.compute_controlled_metrics(score_rows, controlled)
        self.assertEqual(metrics["total_compared"], 2)
        self.assertEqual(metrics["exact_agreement"], 1)
        self.assertEqual(metrics["within_one_mark"], 2)
        self.assertEqual(metrics["mean_absolute_error"], 0.25)
        self.assertEqual(metrics["mark_bound_violations"], 0)

    def test_compute_controlled_metrics_bound_violation(self):
        score_rows = [
            {
                "case_id": "c1",
                "question_id": "q1",
                "awarded_marks": 2.0,
                "expected_marks": 1.0,
                "max_marks": 1.0,
                "review_status": "ok",
                "counts_toward_performance": True,
            },
        ]
        controlled = [{"case_id": "c1", "question_id": "q1", "expected_marks": 1.0, "max_marks": 1.0}]
        metrics = jc.compute_controlled_metrics(score_rows, controlled)
        self.assertEqual(metrics["mark_bound_violations"], 1)
        self.assertIn("c1", metrics["bound_violation_case_ids"])


class DashboardMergeRegressionTests(unittest.TestCase):
    def test_merged_success_not_less_than_initial_success(self):
        data = site.load_all()
        for key, g in data["gen"].items():
            init_success = sum(1 for a in g["initial"].values() if a.get("status") == "success")
            merged_success = sum(1 for a in g["merged"].values() if a.get("status") == "success")
            self.assertGreaterEqual(
                merged_success,
                init_success,
                msg=f"{key}: merged success {merged_success} < initial success {init_success}",
            )

    def test_merged_excludes_heldout_ids(self):
        data = site.load_all()
        for key, g in data["gen"].items():
            for qid in g["merged"]:
                self.assertFalse(str(qid).startswith("2026"), msg=f"{key}: held-out id in merged: {qid}")


if __name__ == "__main__":
    unittest.main()
