from __future__ import annotations

import unittest
from pathlib import Path

import cbse_bench_site as site
import progress_aggregation as pa


class ProgressAggregationTests(unittest.TestCase):
    def test_ten_models_and_denominator(self):
        rows = pa.build_progress()
        self.assertEqual(len(rows), 10)
        for r in rows:
            self.assertLessEqual(r["combined_success"], 1670)
            self.assertEqual(r["combined_remaining"], 1670 - r["combined_success"])

    def test_meta_canonical_count_is_bounded(self):
        rows = {r["key"]: r for r in pa.build_progress()}
        count = rows["meta-muse-ember"]["canonical_success"]
        self.assertGreaterEqual(count, 0)
        self.assertLessEqual(count, 1670)

    def test_no_reserved_2026_in_recovery(self):
        import migration_utils as mu
        eligible = mu.eligible_question_ids(Path("."))
        for spec in pa.RECOVERY_SPECS.values():
            for label in ("recovery_dir", "diagnostic_dir"):
                d = spec.get(label)
                if not d or not Path(d).exists():
                    continue
                for rec in pa._read_jsonl(Path(d) / "answers.jsonl"):
                    qid = rec.get("question_id") or rec.get("id")
                    if qid is not None:
                        self.assertIn(qid, eligible, msg=f"reserved or unknown id: {qid}")

    def test_recovery_not_double_counted(self):
        rows = {r["key"]: r for r in pa.build_progress()}
        for key in ("glm-4.7-flash", "gemma-4-26b"):
            r = rows[key]
            self.assertLessEqual(r["canonical_success"] + r["recovery_new_success"], 1670)
            self.assertEqual(r["combined_success"], r["canonical_success"] + r["recovery_new_success"])

    def test_failed_retry_does_not_override_success(self):
        # A later failed record must not replace an earlier successful record.
        allowed = {"q1"}
        records = [
            {"question_id": "q1", "status": "success", "timestamp": "2026-01-01T00:00:00"},
            {"question_id": "q1", "status": "failed", "timestamp": "2026-01-02T00:00:00"},
        ]
        merged = pa._dedup(records, allowed)
        self.assertEqual(merged["q1"]["status"], "success")

    def test_dashboard_and_shared_agree(self):
        D = site.load_all()
        shared = {r["key"]: r for r in pa.build_progress()}
        self.assertEqual(set(shared), {r["key"] for r in D.get("progress", [])})
        for r in D.get("progress", []):
            self.assertEqual(r["canonical_success"], shared[r["key"]]["canonical_success"])
            self.assertEqual(r["status"], shared[r["key"]]["status"])

    def test_status_values(self):
        allowed = {"COMPLETE", "ACTIVE", "RECOVERING", "PARTIAL", "BLOCKED"}
        for r in pa.build_progress():
            self.assertIn(r["status"], allowed)

    def test_recovery_active_detection_is_boolean(self):
        rows = {r["key"]: r for r in pa.build_progress()}
        self.assertIsInstance(rows["glm-4.7-flash"]["recovery_active"], bool)
        self.assertIsInstance(rows["gemma-4-26b"]["recovery_active"], bool)

    def test_provenance_ok(self):
        for r in pa.build_progress():
            if r["key"] in ("glm-4.7-flash", "gemma-4-26b"):
                self.assertTrue(r["provenance_ok"], msg=r.get("provenance_issues"))

    def test_separate_failures_and_truncation(self):
        for r in pa.build_progress():
            self.assertIn("canonical_failed", r)
            self.assertIn("recovery_failed", r)
            self.assertIn("canonical_truncated", r)
            self.assertIn("recovery_truncated", r)

    def test_platform_present(self):
        for r in pa.build_progress():
            self.assertTrue(r.get("platform"))

    def test_production_eval_coverage_target(self):
        cov = pa.production_eval_coverage()
        self.assertEqual(cov["target"], 2435)
        self.assertLessEqual(cov["records"], cov["target"])

    def test_eval_progress_judge_platform(self):
        for r in pa.eval_progress():
            self.assertTrue(r.get("judge_platform"))

    def test_overall_denominator(self):
        rows = pa.build_progress()
        total = sum(r["combined_success"] for r in rows)
        self.assertEqual(10 * 1670, 16700)
        self.assertLessEqual(total, 16700)


if __name__ == "__main__":
    unittest.main()