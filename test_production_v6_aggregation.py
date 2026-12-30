"""Offline end-to-end regression for production v6 grade aggregation."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import aggregate_production_v6 as aggregation
import auto_marker
import production_v6 as prod


class ProductionV6AggregationCompatibilityTests(unittest.TestCase):
    def test_historical_successful_grade_counts_but_invalid_schema_stays_excluded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            grades = root / "grades"
            output = root / "results"
            model = "offline-model"
            model_dir = grades / "expanded" / model
            model_dir.mkdir(parents=True)
            ids = ["2024-math-q1", "2024-math-q2"]
            schemes = {
                qid: {"id": qid, "marks": 1, "marking_scheme": [], "rules": []}
                for qid in ids
            }
            hashes = {"benchmark.jsonl": "a" * 64, "marking_schemes.jsonl": "b" * 64}

            def grade(qid, schema):
                cfg = {
                    "judge_provider": "nvidia",
                    "judge_model": prod.JUDGE,
                    "temperature": 0.0,
                    "batch_size": 1,
                    "max_output_tokens": 8192,
                    "schema": schema,
                }
                prompt = "auto_marker_v6_evidence"
                return {
                    "question_id": qid,
                    "evaluated_model_id": model,
                    "judge_model_id": prod.JUDGE,
                    "max_marks": 1,
                    "awarded_marks": 1,
                    "counts_toward_performance": True,
                    "review_status": "ok",
                    "mock": False,
                    "answer_mock": False,
                    "ambiguous_alternatives": False,
                    "error": None,
                    "alternative_status": None,
                    "provisional_marks": None,
                    "production": prod.provenance(
                        "expanded", model, hashes, schemes[qid], {"answer": "offline"},
                        cfg, auto_marker.SCORING_ENGINE_VERSION, prompt,
                    ),
                    "judge_schema_version": auto_marker.JUDGE_SCHEMA_VERSION,
                    "scoring_engine_version": auto_marker.SCORING_ENGINE_VERSION,
                    "judge_prompt_version": prompt,
                }

            saved_grades = [
                grade(ids[0], auto_marker.JUDGE_SCHEMA_VERSION),
                grade(ids[1], "unrecognized_schema"),
            ]
            (model_dir / "scores.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in saved_grades),
                encoding="utf8",
            )

            completed = prod.production_resume_completed(
                set(), saved_grades[:1], set(ids), schemes, hashes, "expanded", model,
                {ids[0]: {"model_id": model, "status": "success", "answer": "offline"}},
                {}, set(),
            )
            self.assertEqual(completed, {ids[0]})

            with (
                patch.object(aggregation, "MODELS_BY_KEY", {model: {}}),
                patch.object(prod, "GRADES", grades),
                patch.object(prod, "LEGACY", root / "legacy"),
                patch.object(prod, "OUTPUT", output),
                patch.object(prod, "dataset", return_value=(ids, schemes, hashes)),
                patch.object(prod, "recovery", return_value=[]),
                patch.object(prod, "load_overlay_grades", return_value={}),
                patch.object(prod, "load_or_recovery_overlay", return_value={}),
            ):
                report = aggregation.aggregate("expanded")

            self.assertEqual(report[model]["processed"], 2)
            self.assertEqual(report[model]["valid"], 1)
            self.assertEqual(report[model]["excluded"], 1)
            excluded_path = next((output / "expanded").glob("excluded*.json"))
            excluded = json.loads(excluded_path.read_text(encoding="utf8"))
            self.assertEqual(excluded[0]["question_id"], ids[1])


class ProductionResumeCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.model = "offline-model"
        self.qid = "2024-math-q1"
        self.scheme = {"id": self.qid, "marks": 1, "marking_scheme": [], "rules": []}
        self.hashes = {"benchmark.jsonl": "a" * 64, "marking_schemes.jsonl": "b" * 64}
        self.answer = {"question_id": self.qid, "model_id": self.model,
                       "status": "success", "answer": "offline"}

    def grade(self, prompt="auto_marker_v6_evidence", batch_size=1):
        config = {"judge_provider": "nvidia", "judge_model": prod.JUDGE,
                  "temperature": 0.0, "batch_size": batch_size,
                  "max_output_tokens": 8192, "schema": auto_marker.JUDGE_SCHEMA_VERSION}
        return {
            "question_id": self.qid, "evaluated_model_id": self.model,
            "judge_model_id": prod.JUDGE, "max_marks": 1, "awarded_marks": 1,
            "counts_toward_performance": True, "review_status": "ok",
            "mock": False, "answer_mock": False, "ambiguous_alternatives": False,
            "error": None, "alternative_status": None, "provisional_marks": None,
            "production": prod.provenance(
                "expanded", self.model, self.hashes, self.scheme, self.answer,
                config, auto_marker.SCORING_ENGINE_VERSION, prompt),
            "judge_schema_version": auto_marker.JUDGE_SCHEMA_VERSION,
            "scoring_engine_version": auto_marker.SCORING_ENGINE_VERSION,
            "judge_prompt_version": prompt,
        }

    def compatible(self, grade, answer=None):
        return prod.resume_stamp_compatible(
            grade, self.scheme, "expanded", self.model, self.hashes,
            answer=self.answer if answer is None else answer)

    def test_historical_prompt_versions_and_supported_batch_sizes_resume(self):
        for prompt in prod.COMPATIBLE_PROMPT_VERSIONS:
            for batch_size in prod.COMPATIBLE_BATCH_SIZES:
                with self.subTest(prompt=prompt, batch_size=batch_size):
                    grade = self.grade(prompt, batch_size)
                    original_stamp = json.loads(json.dumps(grade["production"]))
                    self.assertTrue(self.compatible(grade))
                    completed = prod.production_resume_completed(
                        set(), [grade], {self.qid}, {self.qid: self.scheme}, self.hashes,
                        "expanded", self.model, {self.qid: self.answer}, {}, set())
                    self.assertEqual(completed, {self.qid})
                    self.assertEqual(grade["production"], original_stamp)

    def test_incompatible_identity_schema_engine_and_prompt_are_rejected(self):
        mutations = [
            ("answer", lambda g: g["production"].__setitem__("answer_sha256", "f" * 64)),
            ("dataset", lambda g: g["production"].__setitem__("dataset_sha256", "f" * 64)),
            ("rubric", lambda g: g["production"].__setitem__("rubric_sha256", "f" * 64)),
            ("judge", lambda g: g.__setitem__("judge_model_id", "other-judge")),
            ("schema", lambda g: g.__setitem__("judge_schema_version", "old-schema")),
            ("judge-config", lambda g: g["production"]["judge_config"].__setitem__("judge_model", "other-judge")),
            ("unsupported-batch", lambda g: g["production"]["judge_config"].__setitem__("batch_size", 2)),
            ("engine", lambda g: g.__setitem__("scoring_engine_version", "old-engine")),
            ("prompt", lambda g: g.__setitem__("judge_prompt_version", "unknown-prompt")),
        ]
        for name, mutate in mutations:
            with self.subTest(field=name):
                grade = self.grade()
                mutate(grade)
                self.assertFalse(self.compatible(grade))

    def test_only_saved_success_and_explicitly_retryable_ids_are_scheduled(self):
        completed_grade = self.grade()
        failed_qid = "2024-math-q2"
        failed_scheme = dict(self.scheme, id=failed_qid)
        failed_grade = self.grade()
        failed_grade["question_id"] = failed_qid
        failed_grade["production"] = prod.provenance(
            "expanded", self.model, self.hashes, failed_scheme, self.answer,
            failed_grade["production"]["judge_config"],
            auto_marker.SCORING_ENGINE_VERSION, failed_grade["judge_prompt_version"])
        failed_grade.update(review_status="judge_error", counts_toward_performance=False,
                            awarded_marks=None)
        completed = prod.production_resume_completed(
            {self.qid, failed_qid, "checkpoint-only"}, [completed_grade, failed_grade],
            {self.qid, failed_qid}, {self.qid: self.scheme, failed_qid: failed_scheme},
            self.hashes, "expanded", self.model,
            {self.qid: self.answer, failed_qid: self.answer}, {},
            {"judge_error", "failed_request"})
        self.assertEqual(completed, {self.qid})
        self.assertEqual({self.qid, failed_qid} - completed, {failed_qid})

        # Checkpoint-only IDs without a saved score do not suppress pending work.
        self.assertEqual(prod.production_resume_completed(
            {self.qid}, [], {self.qid}, {self.qid: self.scheme}, self.hashes, "expanded",
            self.model, {self.qid: self.answer}, {}, set()), set())

    def test_changed_current_answer_identity_is_rejected(self):
        grade = self.grade()
        replacement = dict(self.answer, answer="changed")
        self.assertFalse(self.compatible(grade, replacement))

    def test_failed_judge_for_empty_answer_is_retryable(self):
        answer = dict(self.answer, status="empty", answer="")
        grade = self.grade()
        grade["production"] = prod.provenance(
            "expanded", self.model, self.hashes, self.scheme, answer,
            grade["production"]["judge_config"],
            auto_marker.SCORING_ENGINE_VERSION, grade["judge_prompt_version"])
        grade.update(review_status="failed_request", counts_toward_performance=False,
                     awarded_marks=None)
        self.assertTrue(prod.resume_stamp_compatible(
            grade, self.scheme, "expanded", self.model, self.hashes, answer=answer))
        self.assertEqual(prod.production_resume_completed(
            set(), [grade], {self.qid}, {self.qid: self.scheme}, self.hashes,
            "expanded", self.model, {self.qid: answer}, {},
            auto_marker.FAILED_JUDGE_REVIEW_STATUSES), set())


if __name__ == "__main__":
    unittest.main()
