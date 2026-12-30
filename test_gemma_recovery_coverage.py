"""Offline regression for Gemma's registered and overlapping recovery sources."""
import logging
import unittest
from pathlib import Path

import cbse_bench_site as site
import progress_aggregation as pa
import terminal_monitor

logging.getLogger("streamlit").setLevel(logging.ERROR)


class GemmaRecoveryCoverageTests(unittest.TestCase):
    def test_gemma_recovery_sets_are_valid_and_deduplicated(self):
        eligible = pa._eligible_ids()
        model = next(m for m in pa._registry_models() if m["key"] == "gemma-4-26b")
        canonical = pa._canonical_merged_answers(model, eligible)
        canonical_ids = {qid for qid, answer in canonical.items() if answer.get("status") == "success"}

        gemini_spec = pa.RECOVERY_SPECS["gemma-4-26b"]
        gemini_ids, _, _, issues, _ = pa._validate_recovery_spec(gemini_spec, eligible)
        self.assertFalse(issues, issues)
        cloudflare_spec = pa.RECOVERY_SPECS["gemma-4-26b-cloudflare"]
        cloudflare_ids, _, _, issues, _ = pa._validate_recovery_spec(cloudflare_spec, eligible)
        self.assertFalse(issues, issues)

        # The previously unregistered Gemini run is now validated via the same registry.
        added_spec = pa.RECOVERY_SPECS["gemma-4-26b-full2000-minimal"]
        added_ids, _, _, issues, active = pa._validate_recovery_spec(added_spec, eligible)
        self.assertFalse(issues, issues)
        self.assertFalse(active)  # stale historical lock is ignored by the shared lock check
        self.assertTrue(added_ids <= gemini_ids)
        self.assertEqual(added_ids & gemini_ids, added_ids)
        self.assertFalse(canonical_ids & cloudflare_ids)
        self.assertTrue(cloudflare_ids <= eligible)

        progress = {r["key"]: r for r in pa.build_progress()}["gemma-4-26b"]
        manifest = pa._read_json(model["canonical_run_dir"] / model["canonical_run"] / "run_manifest.json") or {}
        supplemental, supplemental_issues = pa._supplemental_cross_run_success_ids(
            model["model_id"], pa.ROOT, eligible,
            pa._mu.V3_HASH if pa._mu is not None else None, manifest, False,
        )
        self.assertFalse(supplemental_issues, supplemental_issues)
        expected = canonical_ids | gemini_ids | cloudflare_ids | supplemental
        self.assertEqual(progress["combined_success"], len(expected))
        self.assertEqual(progress["combined_remaining"], len(eligible - expected))

        dashboard = site.load_all()
        site_progress = {r["key"]: r for r in dashboard["progress"]}["gemma-4-26b"]
        self.assertEqual(site_progress["combined_success"], progress["combined_success"])
        self.assertEqual(site_progress["canonical_success"], progress["canonical_success"])
        self.assertEqual(site_progress["combined_remaining"], progress["combined_remaining"])
        terminal_progress = {r["key"]: r for r in terminal_monitor._pa.build_progress()}["gemma-4-26b"]
        self.assertEqual(terminal_progress["combined_success"], site_progress["combined_success"])
        self.assertEqual(terminal_progress["canonical_success"], site_progress["canonical_success"])
        self.assertNotIn(str(added_spec["recovery_dir"].relative_to(pa.ROOT)), pa.unregistered_recovery_dirs())

    def test_cloudflare_failed_question_remains_unanswered(self):
        eligible = pa._eligible_ids()
        cloudflare = pa.RECOVERY_SPECS["gemma-4-26b-cloudflare"]
        successes, _, _, issues, _ = pa._validate_recovery_spec(cloudflare, eligible)
        self.assertFalse(issues, issues)
        failed = [r for r in pa._read_jsonl(Path(cloudflare["recovery_dir"]) / "answers.jsonl")
                  if str(r.get("status") or "").lower() != "success"]
        self.assertEqual(len(failed), 1)
        qid = failed[0].get("question_id") or failed[0].get("id")
        self.assertIn(qid, eligible)
        self.assertNotIn(qid, successes)
        model = next(m for m in pa._registry_models() if m["key"] == "gemma-4-26b")
        canonical = pa._canonical_merged_answers(model, eligible)
        self.assertNotEqual(canonical.get(qid, {}).get("status"), "success")
        for name, spec in pa.RECOVERY_SPECS.items():
            if spec["model_key"] != "gemma-4-26b" or spec is cloudflare:
                continue
            other_ids, _, _, _, _ = pa._validate_recovery_spec(spec, eligible)
            self.assertNotIn(qid, other_ids, name)


if __name__ == "__main__":
    unittest.main()
