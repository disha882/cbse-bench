import json
import tempfile
import unittest
from pathlib import Path

import consistency_comparison as cc


def make_score(qid, score, run_name="r", judge_model="gemini-3.1-flash-lite", prompt="v3", mock=False):
    return {
        "question_id": qid,
        "awarded_marks": score,
        "max_marks": 10.0,
        "review_status": "ok",
        "counts_toward_performance": True,
        "judge_model_id": judge_model,
        "judge_prompt_version": prompt,
        "error_status": None,
        "mock": mock,
        "answer_mock": mock,
    }


class ConsistencyComparisonTests(unittest.TestCase):
    def _make_runs(self, tmp, scores_a, scores_b, scores_batch, ids, benchmark=True):
        base = Path(tmp) / "consistency50_main"
        base.mkdir(parents=True, exist_ok=True)
        for dirname, scores in (
            ("eval_individual_a", scores_a),
            ("eval_individual_b", scores_b),
            ("eval_batch_5", scores_batch),
        ):
            d = base / dirname
            d.mkdir(parents=True, exist_ok=True)
            with (d / "scores.jsonl").open("w", encoding="utf-8") as fh:
                for s in scores:
                    fh.write(json.dumps(s) + "\n")
        if benchmark:
            with (base / "consistency_benchmark.jsonl").open("w", encoding="utf-8") as fh:
                for qid in ids:
                    fh.write(json.dumps({"id": qid}) + "\n")
        return base

    def test_valid_comparison(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 5.0) for q in ids]
        sb = [make_score(q, 5.0) for q in ids]
        sbatch = [make_score(q, 4.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            report = cc.compare_consistency(
                base / "eval_individual_a",
                base / "eval_individual_b",
                base / "eval_batch_5",
                base / "consistency_benchmark.jsonl",
                base / "consistency_comparison.json",
            )
            self.assertTrue(report["threshold_47_of_50"]["passed"])
            ab = report["pairwise_comparisons"]["individual_a_vs_individual_b"]
            self.assertEqual(ab["exact_agreement"], 50)
            self.assertEqual(ab["within_one_mark_agreement"], 50)
            self.assertEqual(ab["mean_absolute_difference"], 0.0)
            self.assertEqual(ab["signed_difference"], 0.0)
            self.assertEqual(ab["maximum_disagreement"], 0.0)
            self.assertEqual(len(report["question_level_disagreements"]), 0)

    def test_detects_disagreement(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 5.0) for q in ids]
        sb = [make_score(q, 5.0) for q in ids]
        sb[0]["awarded_marks"] = 3.0
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            report = cc.compare_consistency(
                base / "eval_individual_a",
                base / "eval_individual_b",
                base / "eval_batch_5",
                base / "consistency_benchmark.jsonl",
            )
            ab = report["pairwise_comparisons"]["individual_a_vs_individual_b"]
            self.assertEqual(ab["exact_agreement"], 49)
            self.assertEqual(len(ab["disagreements"]), 1)
            self.assertTrue(report["threshold_47_of_50"]["passed"])

    def test_threshold_boundary(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 5.0) for q in ids]
        sb = [make_score(q, 5.0) for q in ids]
        for i in range(4):
            sb[i]["awarded_marks"] = 0.0
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            report = cc.compare_consistency(
                base / "eval_individual_a",
                base / "eval_individual_b",
                base / "eval_batch_5",
                base / "consistency_benchmark.jsonl",
            )
            ab = report["pairwise_comparisons"]["individual_a_vs_individual_b"]
            self.assertEqual(ab["exact_agreement"], 46)
            self.assertFalse(report["threshold_47_of_50"]["passed"])

    def test_rejects_duplicate(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score("q0", 5.0)] + [make_score(q, 5.0) for q in ids[1:]]
        sa.append(make_score("q0", 6.0))  # duplicate
        # keep 50 unique? now 51 rows; validation should fail
        sb = [make_score(q, 5.0) for q in ids]
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            with self.assertRaises(ValueError):
                cc.compare_consistency(
                    base / "eval_individual_a",
                    base / "eval_individual_b",
                    base / "eval_batch_5",
                    base / "consistency_benchmark.jsonl",
                )

    def test_rejects_mock(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 5.0) for q in ids]
        sa[0]["mock"] = True
        sa[0]["answer_mock"] = True
        sb = [make_score(q, 5.0) for q in ids]
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            with self.assertRaises(ValueError):
                cc.compare_consistency(
                    base / "eval_individual_a",
                    base / "eval_individual_b",
                    base / "eval_batch_5",
                    base / "consistency_benchmark.jsonl",
                )

    def test_rejects_failed(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 5.0) for q in ids]
        sa[0]["review_status"] = "failed_request"
        sa[0]["counts_toward_performance"] = False
        sb = [make_score(q, 5.0) for q in ids]
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            with self.assertRaises(ValueError):
                cc.compare_consistency(
                    base / "eval_individual_a",
                    base / "eval_individual_b",
                    base / "eval_batch_5",
                    base / "consistency_benchmark.jsonl",
                )

    def test_rejects_missing(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 5.0) for q in ids[:-1]]  # 49
        sb = [make_score(q, 5.0) for q in ids]
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            with self.assertRaises(ValueError):
                cc.compare_consistency(
                    base / "eval_individual_a",
                    base / "eval_individual_b",
                    base / "eval_batch_5",
                    base / "consistency_benchmark.jsonl",
                )

    def test_rejects_judge_config_mismatch(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 5.0, judge_model="model-a") for q in ids]
        sb = [make_score(q, 5.0, judge_model="model-b") for q in ids]
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            with self.assertRaises(ValueError):
                cc.compare_consistency(
                    base / "eval_individual_a",
                    base / "eval_individual_b",
                    base / "eval_batch_5",
                    base / "consistency_benchmark.jsonl",
                )

    def test_rejects_prompt_version_mismatch(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 5.0, prompt="v3a") for q in ids]
        sb = [make_score(q, 5.0, prompt="v3b") for q in ids]
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            with self.assertRaises(ValueError):
                cc.compare_consistency(
                    base / "eval_individual_a",
                    base / "eval_individual_b",
                    base / "eval_batch_5",
                    base / "consistency_benchmark.jsonl",
                )

    def test_signed_and_max_disagreement(self):
        ids = [f"q{i}" for i in range(50)]
        sa = [make_score(q, 8.0) for q in ids]
        sb = [make_score(q, 5.0) for q in ids]
        sbatch = [make_score(q, 5.0) for q in ids]
        with tempfile.TemporaryDirectory() as td:
            base = self._make_runs(td, sa, sb, sbatch, ids)
            report = cc.compare_consistency(
                base / "eval_individual_a",
                base / "eval_individual_b",
                base / "eval_batch_5",
                base / "consistency_benchmark.jsonl",
            )
            ab = report["pairwise_comparisons"]["individual_a_vs_individual_b"]
            self.assertEqual(ab["signed_difference"], 3.0)
            self.assertEqual(ab["mean_absolute_difference"], 3.0)
            self.assertEqual(ab["maximum_disagreement"], 3.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)