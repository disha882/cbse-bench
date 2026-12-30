"""Targeted offline tests for the isolated deterministic production pass."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import auto_marker as marker
import offline_deterministic_v6 as od
import production_v6 as prod
from run_production_evaluation import MODELS


class OfflineDeterministicRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out_root = Path(cls.tmp.name)
        with patch("urllib.request.urlopen", side_effect=AssertionError("network call forbidden")):
            cls.summary = od.run(execute=True, out_root=cls.out_root)
        cls.ids, cls.schemes, cls.questions, cls.hashes, cls.heldout = od.load_dataset()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exact_completed_and_rejected_counts(self):
        completed = self.summary["completed"]
        self.assertEqual(completed["total"], 457)
        self.assertEqual(completed["blank"], 15)
        self.assertEqual(completed["mcq"], 442)
        self.assertEqual(completed["by_model"], {
            "meta-muse-ember": 28,
            "gemma-4-26b": 117,
            "glm-4.7-flash": 112,
            "nemotron-lightning": 101,
            "minimax-m3.1-flash": 99,
        })
        self.assertEqual(self.summary["network_calls"], 0)
        self.assertFalse(self.summary["historical_files_changed"])
        self.assertEqual(self.summary["rejected"]["total"], 2738)
        self.assertEqual(self.summary["rejected"]["by_reason"]["ambiguous_mcq"], 311)
        self.assertEqual(self.summary["rejected"]["by_reason"]["candidate_status_error"], 83)
        self.assertEqual(self.summary["rejected"]["by_reason"]["missing_candidate_answer"], 15)

    def test_proposed_aggregation_and_isolated_files(self):
        self.assertEqual(self.summary["current_totals"]["valid"], 1675)
        self.assertEqual(self.summary["proposed_totals"]["valid"], 2132)
        self.assertEqual(self.summary["proposed_totals"]["pending"], 2738)
        self.assertEqual(self.summary["proposed_totals"]["unprocessed"], 1552)
        proposed = self.out_root / "results" / "proposed"
        for name in ("proposed_leaderboard.json", "newly_validated.json",
                     "rejected.json", "summary.json", "superseded_invalid_grades.json"):
            self.assertTrue((proposed / name).is_file(), name)
        leaderboard = json.loads((proposed / "proposed_leaderboard.json").read_text(encoding="utf8"))
        self.assertEqual(leaderboard["newly_validated_total"], 457)
        self.assertEqual(leaderboard["models"]["gemma-4-26b"]["newly_validated"], 117)
        self.assertEqual(leaderboard["models"]["minimax-m3.1-flash"]["newly_validated"], 99)

    def test_every_written_grade_revalidates_with_unique_ids(self):
        seen_global = set()
        files = sorted((self.out_root / "grades" / "scored").glob("*/scores.jsonl"))
        self.assertEqual(len(files), 5)
        for path in files:
            model = path.parent.name
            rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]
            qids = [row["question_id"] for row in rows]
            self.assertEqual(len(qids), len(set(qids)), f"duplicate qid in {model}")
            for qid in qids:
                self.assertNotIn(qid, self.heldout)
                self.assertFalse(qid.startswith("2026-"))
                self.assertNotIn((model, qid), seen_global)
                seen_global.add((model, qid))
            for row in rows:
                qid = row["question_id"]
                self.assertEqual(row["judge_model_id"], prod.JUDGE)
                self.assertEqual(row["scoring_method"], "deterministic")
                self.assertTrue(prod.valid(row, self.schemes[qid]))
                self.assertTrue(prod.current_allowed(
                    row, self.schemes[qid], "scored", model, self.hashes, None))
                self.assertEqual(row["production"]["dataset_sha256"], self.hashes["benchmark.jsonl"])
                self.assertEqual(row["production"]["marking_sha256"], self.hashes["marking_schemes.jsonl"])
                self.assertEqual(row["production"]["rubric_sha256"], prod.digest(self.schemes[qid]))

    def test_old_failed_request_rows_are_superseded_only_in_proposed_view(self):
        superseded = json.loads((
            self.out_root / "results" / "proposed" / "superseded_invalid_grades.json"
        ).read_text(encoding="utf8"))
        self.assertEqual(superseded["count"], 2)
        pairs = {(r["model"], r["question_id"]) for r in superseded["records"]}
        self.assertEqual(pairs, {
            ("gemma-4-26b", "2022-maths-s1-q2"),
            ("glm-4.7-flash", "2022-maths-s2-q12"),
        })
        for row in superseded["records"]:
            self.assertEqual(row["old_review_status"], "failed_request")
            self.assertEqual(row["new_review_status"], "blank_answer")
        # Historical production files remain failed_request and untouched.
        for model, qid in pairs:
            path = prod.GRADES / "scored" / model / "scores.jsonl"
            rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]
            old = next(r for r in rows if r["question_id"] == qid)
            self.assertEqual(old["review_status"], "failed_request")

    def test_tampered_grade_validation_is_rejected(self):
        path = self.out_root / "grades" / "scored" / "meta-muse-ember" / "scores.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]
        mcq = next(r for r in rows if r["review_status"] == "ok")
        qid = mcq["question_id"]
        model = "meta-muse-ember"
        answer_row = next(
            r for r in (prod.rows((od.ROOT / dict(MODELS)[model]).read_bytes()))
            if (r.get("question_id") or r.get("id")) == qid
        )
        scheme = self.schemes[qid]
        benchmark_ids = set(self.ids)

        def check(mutate, expect):
            bad = json.loads(json.dumps(mcq))
            mutate(bad)
            with self.assertRaises(ValueError):
                od.validate_grade(bad, scheme, model, self.hashes, None, "mcq",
                                  answer_row, self.heldout, benchmark_ids)

        check(lambda g: g["production"].__setitem__("marking_sha256", "f" * 64),
              "marking hash")
        check(lambda g: g.__setitem__("evaluated_model_id", "other-model"),
              "candidate identity")
        check(lambda g: g.__setitem__("awarded_marks", 0.5),
              "awarded marks")
        check(lambda g: g.__setitem__("judge_model_id", "other-judge"),
              "judge identity")

        # Held-out leakage is rejected even if the ID is added to the supplied set.
        bad = json.loads(json.dumps(mcq))
        bad["question_id"] = "2026-test-q1"
        with self.assertRaises(ValueError):
            od.validate_grade(bad, scheme, model, self.hashes, None, "mcq",
                              answer_row, {"2026-test-q1"}, benchmark_ids | {"2026-test-q1"})

    def test_classification_rejects_heldout_mismatch_and_ambiguous_answers(self):
        qid = "2024-maths-s1-q1"
        scheme = {"id": qid, "marks": 1, "type": "mcq", "reference_answer": "A",
                  "marking_scheme": [{"step": "(A) correct", "marks": 1}], "rules": []}
        question = {"id": qid, "type": "mcq", "marks": 1}
        answers = {"m": {qid: {"question_id": qid, "model_id": "m",
                               "status": "success", "answer": "A"}}}
        base = dict(
            ids=[qid], schemes={qid: scheme}, questions={qid: question},
            hashes={"benchmark.jsonl": "a" * 64, "marking_schemes.jsonl": "b" * 64},
            heldout_set=set(), index={}, accepted_by_model={"m": set()},
            pending_by_model={"m": {qid}}, answers_by_model=answers,
            model_ids={"m": "m"},
        )
        with patch.object(od, "MODELS", [("m", "unused")]):
            candidates, rejected, _ = od.classify_pending(**base)
            self.assertEqual(candidates["m"], [(qid, "mcq")])
            self.assertEqual(rejected, [])

            held = dict(base, heldout_set={qid})
            candidates, rejected, _ = od.classify_pending(**held)
            self.assertEqual(candidates["m"], [])
            self.assertEqual(rejected[0]["reason"], "heldout_record")

            mismatch = dict(base, model_ids={"m": "other-model"})
            candidates, rejected, _ = od.classify_pending(**mismatch)
            self.assertEqual(rejected[0]["reason"], "candidate_model_mismatch")

            ambiguous = dict(base, answers_by_model={
                "m": {qid: {"question_id": qid, "model_id": "m",
                            "status": "success", "answer": "Option A or Option B"}}
            })
            candidates, rejected, _ = od.classify_pending(**ambiguous)
            self.assertEqual(candidates["m"], [])
            self.assertEqual(rejected[0]["reason"], "ambiguous_mcq")


if __name__ == "__main__":
    unittest.main()
