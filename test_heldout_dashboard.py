"""Offline regression for held-out answer discovery and dashboard accounting."""
import unittest
import logging

import cbse_bench_site as site
import terminal_monitor

logging.getLogger("streamlit").setLevel(logging.ERROR)


class HeldoutDashboardTests(unittest.TestCase):
    def test_all_existing_models_match_terminal_monitor(self):
        data = site.load_all()
        self.assertEqual(len(data["heldout_ids"]), len(set(data["heldout_ids"])))
        self.assertTrue(data["heldout_ids"].isdisjoint(data["v3_ids"] - data["heldout_ids"]))
        seen = set()
        for answers_path in (site.DATA / "runs").glob("**/heldout2026/answers.jsonl"):
            manifest = site.load_json(answers_path.parent / "run_manifest.json") or {}
            model_id = manifest.get("model")
            key = site.MODEL_ID_TO_KEY.get(model_id)
            if not key:
                continue
            seen.add(key)
            dashboard = site._heldout_generation_counts(data["gen"][key]["heldout"], data["heldout_ids"])
            monitor = terminal_monitor._heldout_gen_progress({"model_id": model_id})
            self.assertEqual(dashboard["target"], monitor["target"], key)
            self.assertEqual(dashboard["successful"], monitor["success"], key)
            self.assertEqual(dashboard["failed"], monitor["failed"], key)
            self.assertEqual(dashboard["truncated"], monitor["truncated"], key)
            self.assertEqual(dashboard["remaining"], monitor["target"] - monitor["success"], key)
            self.assertLessEqual(dashboard["processed"], dashboard["target"], key)
            self.assertTrue(set(data["gen"][key]["heldout"]).isdisjoint(data["gen"][key]["full"]), key)
        self.assertEqual(seen, set(site.MODEL_NAME))
        gemma_run = next(r for r in data["gen"]["gemma-4-26b"]["runs"] if r["bucket"] == "heldout")
        self.assertEqual(gemma_run["provider"], "cloudflare")
        self.assertEqual(gemma_run["model_id"], "@cf/google/gemma-4-26b-a4b-it")

    def test_unique_success_failed_truncated_and_remaining_counts(self):
        records = {
            "q1": {"question_id": "q1", "status": "success"},
            "q2": {"question_id": "q2", "status": "truncated", "finish_reason": "length"},
        }
        counts = site._heldout_generation_counts(records, {"q1", "q2", "q3"})
        self.assertEqual(counts, {"target": 3, "processed": 2, "successful": 1,
                                  "failed": 1, "truncated": 1, "remaining": 2})


if __name__ == "__main__":
    unittest.main()
