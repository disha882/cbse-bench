"""Targeted offline tests for overlay integration and fresh GLM 5.3 Flash queues."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aggregate_production_v6 as agg
import auto_marker as marker
import prepare_fresh_v6 as prep
import production_v6 as prod
import run_production_evaluation as launcher


class FreshProductionPhaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out_root = Path(cls.tmp.name)
        with patch("urllib.request.urlopen", side_effect=AssertionError("network call forbidden")):
            cls.summary = prep.run(execute=True, out_root=cls.out_root)
        cls.ids, cls.schemes, cls.questions, cls.hashes, cls.heldout = prep.od.load_dataset()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exact_accounting_and_queue_files(self):
        counts = self.summary["counts"]
        self.assertEqual(counts["previously_valid"], 1675)
        self.assertEqual(counts["deterministic_overlay"], 457)
        self.assertEqual(counts["valid_after_overlay"], 2132)
        self.assertEqual(counts["manual_review_excluded"], 1388)
        self.assertEqual(counts["fresh_queued"], 1350)
        self.assertEqual(counts["heldout_excluded"], 330)
        self.assertEqual(self.summary["network_calls"], 0)
        self.assertFalse(self.summary["historical_files_changed"])
        expected = {
            "meta-muse-ember": 112,
            "gemma-4-26b": 313,
            "glm-4.7-flash": 293,
            "nemotron-lightning": 348,
            "minimax-m3.1-flash": 284,
        }
        self.assertEqual({k: self.summary["by_model"][k]["fresh"] for k in expected}, expected)
        for model in expected:
            path = self.out_root / "queues" / (model + ".json")
            self.assertTrue(path.is_file(), path)
            queue = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(queue["count"], expected[model])
            self.assertEqual(queue["judge_model"], prod.JUDGE)
            self.assertEqual(queue["judge_provider"], "nvidia")
            qids = [row["question_id"] for row in queue["records"]]
            self.assertEqual(len(qids), len(set(qids)))
            self.assertFalse(any(qid.startswith("2026-") or qid in self.heldout for qid in qids))
        manual = json.loads((self.out_root / "manual_review_excluded.json").read_text(encoding="utf8"))
        self.assertEqual(manual["count"], 1388)
        heldout = json.loads((self.out_root / "heldout_excluded.json").read_text(encoding="utf8"))
        self.assertEqual(heldout["queued_heldout_count"], 0)
        self.assertEqual(heldout["manual_heldout_count"], 0)

    def test_overlay_resume_skips_457_valid_grades_and_fresh_queue_is_separate(self):
        answers_by_model, model_ids = prep.od.load_candidate_answers()
        overlay = prod.load_overlay_grades(
            "scored", set(self.ids), self.schemes, self.hashes,
            prod.primary_index(prod.recovery()), prep.MODEL_ORDER,
            {k: answers_by_model[k] for k in prep.MODEL_ORDER},
        )
        self.assertEqual(sum(len(v) for v in overlay.values()), 457)
        for key in prep.MODEL_ORDER:
            overlay_ids = set(overlay[key])
            qids = prod.production_ids(
                "scored", key, False, self.hashes, answers_by_model[key], fresh_queue=False
            )
            self.assertTrue(set(qids).isdisjoint(overlay_ids), key)
        or_overlay = prod.load_or_recovery_overlay(
            "scored", set(self.ids), self.schemes, self.hashes,
            prod.primary_index(prod.recovery()), ["meta-muse-ember"],
            {"meta-muse-ember": answers_by_model["meta-muse-ember"]},
        )
        or_overlay_ids = set(or_overlay.get("meta-muse-ember", {}))
        with patch.object(prod, "FRESH_GRADES", self.out_root / "no_fresh_grades"):
            meta_fresh = prod.production_ids(
                "scored", "meta-muse-ember", False, self.hashes,
                answers_by_model["meta-muse-ember"], fresh_queue=True
            )
        queue = json.loads(
            (self.out_root / "queues" / "meta-muse-ember.json").read_text(encoding="utf8")
        )
        queue_ids = {row["question_id"] for row in queue["records"]}
        self.assertEqual(set(meta_fresh), queue_ids - or_overlay_ids)
        self.assertEqual(len(meta_fresh), 108)
        self.assertTrue(queue_ids.isdisjoint(set(overlay["meta-muse-ember"])))
        self.assertTrue(set(meta_fresh).isdisjoint(or_overlay_ids))
        self.assertFalse(any(q.startswith("2026-") or q in self.heldout for q in meta_fresh))

    def test_tampered_fresh_queue_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            qroot = Path(directory)
            original = Path("data/results/production_v6_1_fresh_glm/scored/queues/meta-muse-ember.json")
            if not original.is_file():
                original = self.out_root / "queues" / "meta-muse-ember.json"
            queue = json.loads(original.read_text(encoding="utf8"))
            queue["records"][0]["answer_sha256"] = "0" * 64
            (qroot / "meta-muse-ember.json").write_text(
                json.dumps(queue), encoding="utf8"
            )
            answers = marker.load_answers(Path(prep.ROOT / dict(prep.MODELS)["meta-muse-ember"]))
            with patch.object(prod, "FRESH_QUEUE_ROOT", qroot):
                with self.assertRaises(ValueError):
                    prod.load_fresh_queue(
                        "meta-muse-ember", self.ids, self.schemes, self.hashes, answers
                    )

    def test_aggregation_uses_overlay_and_reaches_2132_valid(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            with patch.object(prod, "OUTPUT", output), patch.object(prep.agg, "MODELS_BY_KEY", agg.MODELS_BY_KEY):
                report = agg.aggregate("scored")
            total_valid = sum(v["valid"] for v in report.values())
            total_processed = sum(v["processed"] for v in report.values())
            total_excluded = sum(v["excluded"] for v in report.values())
            self.assertEqual(total_valid, 2176)
            self.assertEqual(total_processed, 3366)
            self.assertEqual(total_excluded, 1190)
            snapshots = sorted((output / "scored").glob("leaderboard*.json"))
            self.assertTrue(snapshots)
            newest = max(snapshots, key=lambda p: p.stat().st_mtime_ns)
            leaderboard = json.loads(newest.read_text(encoding="utf8"))
            self.assertEqual(leaderboard["deterministic_overlay"]["total"], 457)
            self.assertEqual(sum(m["valid"] for m in leaderboard["models"].values()), 2176)

    def test_diagnostic_and_commands(self):
        diag = Path(self.summary["diagnostic"]["directory"])
        if not diag.is_dir():
            diag = self.out_root / "diagnostic"
        for name in ("benchmark.jsonl", "marking_schemes.jsonl", "answers.jsonl"):
            lines = [line for line in (diag / name).read_text(encoding="utf8").splitlines() if line.strip()]
            self.assertEqual(len(lines), 1, name)
        case = json.loads((diag / "case.json").read_text(encoding="utf8"))
        self.assertEqual(case["judge_model"], prod.JUDGE)
        self.assertEqual(case["judge_provider"], "nvidia")
        self.assertEqual(case["question_id"], "2023-sst-s5-q34")
        commands = (self.out_root / "COMMANDS.ps1")
        if not commands.is_file():
            commands = Path(self.summary["commands_file"])
        text = commands.read_text(encoding="utf8")
        self.assertIn("--judge-model z-ai/glm-5.3-flash", text)
        self.assertIn("--zero-budget --confirm-free-tier", text)
        self.assertIn("--quota-state data/quota_state_nvidia.json", text)
        self.assertIn("--pilot 1", text)
        for model in prep.EXPECTED_FRESH:
            self.assertIn(f"--model {model}", text)
        self.assertNotIn("ORCAROUTER", text)

    def test_fresh_launcher_forwards_flag_and_isolated_output(self):
        hashes = {"benchmark.jsonl": "b", "marking_schemes.jsonl": "m"}
        with patch.object(launcher, "verify_production_inputs", return_value=hashes), patch.object(
                launcher.subprocess, "run") as stub, patch.object(
                launcher, "run_manifest_stopped_reason", return_value=None), patch(
                "sys.argv", ["launcher", "--fresh-queue", "--model", "meta-muse-ember",
                             "--batch-size", "1", "--request-timeout", "180"]):
            stub.return_value.returncode = 0
            self.assertEqual(launcher.main(), 0)
        cmd = stub.call_args.args[0]
        self.assertIn("--fresh-queue", cmd)
        self.assertEqual(cmd[cmd.index("--out-dir") + 1],
                         str((prod.FRESH_GRADES / "scored" / "meta-muse-ember").relative_to(launcher.ROOT)))
        self.assertIn("--resume", cmd)
        self.assertIn("--zero-budget", cmd)
        self.assertIn("--fresh-compatible-only", cmd)
        self.assertEqual(cmd[cmd.index("--max-output-tokens") + 1], "4096")
        self.assertEqual(cmd[cmd.index("--quota-state") + 1], "data/quota_state_nvidia.json")

    def test_compatible_counts_use_exact_batch_size_one_prompt(self):
        answers_by_model, _ = prep.od.load_candidate_answers()
        expected = {
            "meta-muse-ember": (46, 66),
            "gemma-4-26b": (163, 150),
            "glm-4.7-flash": (180, 113),
            "nemotron-lightning": (183, 165),
            "minimax-m3.1-flash": (175, 109),
        }
        total_compatible = total_deferred = total_queue = 0
        for model in prep.EXPECTED_FRESH:
            queue_path = Path("data/results/production_v6_1_fresh_glm/scored/queues") / (model + ".json")
            queue = json.loads(queue_path.read_text(encoding="utf8"))
            qids = [row["question_id"] for row in queue["records"]]
            compatible, deferred, estimates = prod.fresh_compatibility(
                qids, self.questions, self.schemes, answers_by_model[model], 4096, 6000
            )
            self.assertEqual((len(compatible), len(deferred)), expected[model])
            self.assertTrue(all(estimates[qid] <= 6000 for qid in compatible))
            self.assertTrue(all(estimates[qid] > 6000 for qid in deferred))
            self.assertEqual(len(queue["records"]), len(qids))
            total_compatible += len(compatible)
            total_deferred += len(deferred)
            total_queue += len(qids)
        self.assertEqual(total_compatible, 747)
        self.assertEqual(total_deferred, 603)
        self.assertEqual(total_queue, 1350)

    def test_resumable_five_case_pilot_only_selects_compatible_cases(self):
        answers_by_model, _ = prep.od.load_candidate_answers()
        answers = answers_by_model["meta-muse-ember"]
        queue_path = Path("data/results/production_v6_1_fresh_glm/scored/queues/meta-muse-ember.json")
        queue = json.loads(queue_path.read_text(encoding="utf8"))
        qids = [row["question_id"] for row in queue["records"]]
        compatible, deferred, _ = prod.fresh_compatibility(
            qids, self.questions, self.schemes, answers, 4096, 6000
        )
        pilot_ids = compatible[:5]
        with tempfile.TemporaryDirectory() as directory:
            empty = Path(directory) / "empty"
            empty.mkdir()
            with patch.object(prod, "FRESH_GRADES", empty):
                selected = prod.production_ids(
                    "scored", "meta-muse-ember", False, self.hashes, answers,
                    fresh_queue=True, fresh_compatible_only=True, fresh_pilot=5,
                    max_output_tokens=4096, tpm=6000, questions_by_id=self.questions,
                )
                self.assertEqual(set(selected), set(pilot_ids))
                self.assertTrue(set(selected).isdisjoint(set(deferred)))
            grades_root = Path(directory) / "grades"
            record = next(row for row in queue["records"]
                          if row["question_id"] == pilot_ids[0])
            grade = self._fresh_grade(record, answers[pilot_ids[0]], max_output_tokens=4096)
            self._write_fresh_grades(grades_root, [grade])
            with patch.object(prod, "FRESH_GRADES", grades_root):
                resumed = prod.production_ids(
                    "scored", "meta-muse-ember", False, self.hashes, answers,
                    fresh_queue=True, fresh_compatible_only=True, fresh_pilot=5,
                    max_output_tokens=4096, tpm=6000, questions_by_id=self.questions,
                )
                self.assertEqual(set(resumed), set(pilot_ids[1:]))

    def test_4096_fresh_grade_is_accepted_but_historical_4096_is_not(self):
        records, answers = self._fresh_fixture_records()
        record = records[0]
        qid = record["question_id"]
        grade = self._fresh_grade(record, answers[qid], max_output_tokens=4096)
        self.assertTrue(prod.resume_stamp_compatible(
            grade, self.schemes[qid], "scored", "meta-muse-ember", self.hashes,
            answer=answers[qid], allowed_max_output_tokens=prod.FRESH_MAX_OUTPUT_TOKENS,
        ))
        self.assertFalse(prod.resume_stamp_compatible(
            grade, self.schemes[qid], "scored", "meta-muse-ember", self.hashes,
            answer=answers[qid],
        ))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            grades_root = root / "grades"
            self._write_fresh_grades(grades_root, [grade])
            with patch.object(prod, "FRESH_GRADES", grades_root), \
                    patch.object(prod, "OUTPUT", root / "out"):
                result = agg.aggregate("scored")
            self.assertEqual(sum(v["valid"] for v in result.values()), 2158)
            self.assertEqual(result["meta-muse-ember"]["valid"], 280)

    def test_fresh_launcher_supports_fixed_pilot_and_all_compatible_models(self):
        hashes = {"benchmark.jsonl": "b", "marking_schemes.jsonl": "m"}
        with patch.object(launcher, "verify_production_inputs", return_value=hashes), \
                patch.object(launcher.subprocess, "run") as stub, \
                patch.object(launcher, "run_manifest_stopped_reason", return_value=None), \
                patch("sys.argv", [
                    "launcher", "--fresh-queue", "--model", "meta-muse-ember",
                    "--fresh-pilot", "5", "--max-output-tokens", "4096",
                    "--batch-size", "1", "--request-timeout", "180",
                ]):
            stub.return_value.returncode = 0
            self.assertEqual(launcher.main(), 0)
        cmd = stub.call_args.args[0]
        self.assertIn("--fresh-compatible-only", cmd)
        self.assertEqual(cmd[cmd.index("--fresh-pilot") + 1], "5")
        self.assertEqual(cmd[cmd.index("--max-output-tokens") + 1], "4096")
        self.assertNotIn("--pilot", cmd)
        with patch.object(launcher, "verify_production_inputs", return_value=hashes), \
                patch.object(launcher.subprocess, "run") as stub, \
                patch.object(launcher, "run_manifest_stopped_reason", return_value=None), \
                patch("sys.argv", [
                    "launcher", "--fresh-queue", "--max-output-tokens", "4096",
                    "--batch-size", "1", "--request-timeout", "180",
                ]):
            stub.return_value.returncode = 0
            self.assertEqual(launcher.main(), 0)
        self.assertEqual(stub.call_count, 5)
        for call in stub.call_args_list:
            cmd = call.args[0]
            self.assertIn("--fresh-compatible-only", cmd)
            self.assertEqual(cmd[cmd.index("--max-output-tokens") + 1], "4096")

    def _fresh_fixture_records(self):
        queue_path = Path("data/results/production_v6_1_fresh_glm/scored/queues/meta-muse-ember.json")
        queue = json.loads(queue_path.read_text(encoding="utf8"))
        answers_by_model, _ = prep.od.load_candidate_answers()
        return queue["records"], answers_by_model["meta-muse-ember"]

    def _fresh_grade(self, record, answer, max_output_tokens=8192):
        model = "meta-muse-ember"
        qid = record["question_id"]
        scheme = self.schemes[qid]
        config = {
            "judge_provider": "nvidia",
            "judge_model": prod.JUDGE,
            "temperature": 0.0,
            "batch_size": 1,
            "max_output_tokens": max_output_tokens,
            "schema": marker.JUDGE_SCHEMA_VERSION,
        }
        stamp = prod.provenance(
            "scored", model, self.hashes, scheme, answer, config,
            marker.SCORING_ENGINE_VERSION, marker.PROMPT_VERSION,
        )
        return {
            "question_id": qid,
            "evaluated_model_id": record["model_id"],
            "judge_model_id": prod.JUDGE,
            "max_marks": scheme["marks"],
            "awarded_marks": 1.0 if scheme["marks"] >= 1 else 0.0,
            "counts_toward_performance": True,
            "review_status": "ok",
            "mock": False,
            "answer_mock": False,
            "ambiguous_alternatives": False,
            "error": None,
            "alternative_status": "unattempted",
            "alternative_states": {"a": "unattempted", "b": "unattempted"},
            "provisional_marks": None,
            "production": stamp,
            "judge_schema_version": marker.JUDGE_SCHEMA_VERSION,
            "scoring_engine_version": marker.SCORING_ENGINE_VERSION,
            "judge_prompt_version": marker.PROMPT_VERSION,
        }

    @staticmethod
    def _write_fresh_grades(root, rows):
        model_dir = root / "scored" / "meta-muse-ember"
        model_dir.mkdir(parents=True, exist_ok=True)
        (model_dir / "scores.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf8"
        )

    def test_valid_fresh_grade_increases_aggregation_2132_to_2133(self):
        records, answers = self._fresh_fixture_records()
        grade = self._fresh_grade(records[0], answers[records[0]["question_id"]])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            empty = root / "empty"
            empty.mkdir()
            with patch.object(prod, "FRESH_GRADES", empty), \
                    patch.object(prod, "OUTPUT", root / "out_base"):
                base = agg.aggregate("scored")
            self.assertEqual(sum(v["valid"] for v in base.values()), 2157)
            grades_root = root / "grades"
            self._write_fresh_grades(grades_root, [grade])
            with patch.object(prod, "FRESH_GRADES", grades_root), \
                    patch.object(prod, "OUTPUT", root / "out_fresh"):
                result = agg.aggregate("scored")
            self.assertEqual(sum(v["valid"] for v in result.values()), 2158)
            self.assertEqual(result["meta-muse-ember"]["valid"], base["meta-muse-ember"]["valid"] + 1)

    def test_same_fresh_grade_is_skipped_during_resume(self):
        records, answers = self._fresh_fixture_records()
        record = records[0]
        qid = record["question_id"]
        grade = self._fresh_grade(record, answers[qid])
        with tempfile.TemporaryDirectory() as directory:
            grades_root = Path(directory)
            self._write_fresh_grades(grades_root, [grade])
            with patch.object(prod, "FRESH_GRADES", grades_root):
                pending = prod.production_ids(
                    "scored", "meta-muse-ember", False, self.hashes, answers, fresh_queue=True
                )
                self.assertNotIn(qid, pending)
                self.assertEqual(len(pending), 107)
                index = prod.primary_index(prod.recovery())
                state = prod.queue_state(
                    index, self.ids, self.schemes, self.hashes, "meta-muse-ember"
                )
                self.assertIn(("meta-muse-ember", qid), state["reused"])
                completed = prod.production_resume_completed(
                    set(), [grade], set(self.ids), self.schemes, self.hashes,
                    "scored", "meta-muse-ember", answers, index, set(), False,
                )
                self.assertIn(qid, completed)

    def test_invalid_and_duplicate_fresh_grades_are_not_counted(self):
        records, answers = self._fresh_fixture_records()
        valid = self._fresh_grade(records[0], answers[records[0]["question_id"]])
        invalid = self._fresh_grade(records[1], answers[records[1]["question_id"]])
        invalid["judge_model_id"] = "wrong/judge"
        duplicate = self._fresh_grade(records[2], answers[records[2]["question_id"]])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            grades_root = root / "grades"
            self._write_fresh_grades(grades_root, [valid, invalid, duplicate, duplicate])
            with patch.object(prod, "FRESH_GRADES", grades_root), \
                    patch.object(prod, "OUTPUT", root / "out"):
                result = agg.aggregate("scored")
            self.assertEqual(sum(v["valid"] for v in result.values()), 2158)
            self.assertEqual(result["meta-muse-ember"]["valid"], 280)


if __name__ == "__main__":
    unittest.main()
