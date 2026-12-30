from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import migration_utils as mu


def make_run(tmp: Path, name: str, records: list[dict], benchmark_hash: str) -> Path:
    run = tmp / name
    run.mkdir(parents=True, exist_ok=True)
    (run / "answers.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8",
    )
    (run / "checkpoint.json").write_text(
        json.dumps({"completed": [r["question_id"] for r in records if r.get("status") == "success"],
                    "cumulative_cost_usd": 0.0, "cumulative_tokens": 0,
                    "benchmark_hash": benchmark_hash, "model": "m", "provider": "p",
                    "generation_config": {"temperature": 0.0, "max_output_tokens": 4}}, indent=2),
        encoding="utf-8",
    )
    (run / "run_manifest.json").write_text(
        json.dumps({"model": "m", "provider": "p", "benchmark_hash": benchmark_hash,
                    "stopped_reason": "interrupted", "generation_config": {"temperature": 0.0, "max_output_tokens": 4}},
                   indent=2),
        encoding="utf-8",
    )
    return run


class MigrationUtilsTests(unittest.TestCase):
    def test_safe_merge_preserves_success_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            root = tmp / "root"
            (root / "data" / "benchmark" / "v3_full2000").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "heldout").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl").write_text(
                json.dumps({"id": "q1"}) + "\n" + json.dumps({"id": "q2"}) + "\n",
                encoding="utf-8",
            )
            (root / "data" / "benchmark" / "heldout" / "benchmark.jsonl").write_text(
                json.dumps({"id": "2026-q1"}) + "\n", encoding="utf-8"
            )

            initial = make_run(tmp, "initial", [
                {"question_id": "q1", "status": "success", "answer": "a", "timestamp": "t1"},
                {"question_id": "q2", "status": "failed", "answer": "", "timestamp": "t2"},
            ], mu.V2_HASH)
            expanded = make_run(tmp, "expanded", [
                {"question_id": "q1", "status": "failed", "answer": "", "timestamp": "t3"},
                {"question_id": "q2", "status": "success", "answer": "b", "timestamp": "t4"},
            ], mu.V3_HASH)

            summary = mu.safe_merge_runs(initial, expanded, root, dry_run=False)
            self.assertEqual(summary["merged_success"], 2)
            rows = [json.loads(line) for line in (expanded / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
            by = {r["question_id"]: r for r in rows}
            self.assertEqual(by["q1"]["status"], "success")
            self.assertEqual(by["q1"]["answer"], "a")
            self.assertEqual(by["q2"]["status"], "success")
            self.assertEqual(by["q2"]["answer"], "b")

            summary2 = mu.safe_merge_runs(initial, expanded, root, dry_run=False)
            self.assertEqual(summary2["merged_success"], 2)
            rows2 = [json.loads(line) for line in (expanded / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows2), 2)

    def test_heldout_excluded(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            root = tmp / "root"
            (root / "data" / "benchmark" / "v3_full2000").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "heldout").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl").write_text(
                json.dumps({"id": "q1"}) + "\n", encoding="utf-8"
            )
            (root / "data" / "benchmark" / "heldout" / "benchmark.jsonl").write_text(
                json.dumps({"id": "2026-q1"}) + "\n", encoding="utf-8"
            )
            initial = make_run(tmp, "initial", [
                {"question_id": "2026-q1", "status": "success", "answer": "x", "timestamp": "t1"},
            ], mu.V2_HASH)
            expanded = make_run(tmp, "expanded", [], mu.V3_HASH)
            mu.safe_merge_runs(initial, expanded, root, dry_run=False)
            rows = [json.loads(line) for line in (expanded / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows, [])


class ActiveRunProtectionTests(unittest.TestCase):
    def test_live_lock_marks_active(self):
        with tempfile.TemporaryDirectory() as td:
            run = Path(td) / "run"
            run.mkdir()
            (run / "answers.jsonl").write_text("", encoding="utf-8")
            (run / "run_manifest.json").write_text(json.dumps({"stopped_reason": "interrupted"}), encoding="utf-8")
            (run / "checkpoint.json").write_text(json.dumps({"stopped_reason": "interrupted"}), encoding="utf-8")
            (run / "run.lock").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
            self.assertTrue(mu.is_active_run(run))

    def test_dead_lock_not_active(self):
        with tempfile.TemporaryDirectory() as td:
            run = Path(td) / "run"
            run.mkdir()
            (run / "answers.jsonl").write_text("", encoding="utf-8")
            (run / "run_manifest.json").write_text(json.dumps({"finished_at": "x", "stopped_reason": "interrupted"}), encoding="utf-8")
            (run / "checkpoint.json").write_text(json.dumps({"stopped_reason": "interrupted"}), encoding="utf-8")
            (run / "run.lock").write_text(json.dumps({"pid": 999999}), encoding="utf-8")
            self.assertFalse(mu.is_active_run(run))


class ConfigMismatchTests(unittest.TestCase):
    def test_configs_incompatible(self):
        ok, mismatches = mu.configs_compatible(
            {"model": "a", "generation_config": {"max_output_tokens": 4}},
            {"model": "b", "generation_config": {"max_output_tokens": 8}},
            {}, {},
        )
        self.assertFalse(ok)
        self.assertTrue(mismatches)


class CheckpointSemanticsTests(unittest.TestCase):
    def test_merged_checkpoint_includes_processed_ids(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            root = tmp / "root"
            (root / "data" / "benchmark" / "v3_full2000").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "heldout").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl").write_text(
                json.dumps({"id": "q1"}) + "\n" + json.dumps({"id": "q2"}) + "\n",
                encoding="utf-8",
            )
            (root / "data" / "benchmark" / "heldout" / "benchmark.jsonl").write_text("", encoding="utf-8")
            initial = make_run(tmp, "initial", [
                {"question_id": "q1", "status": "failed", "answer": "", "timestamp": "t1"},
            ], mu.V2_HASH)
            expanded = make_run(tmp, "expanded", [
                {"question_id": "q2", "status": "success", "answer": "b", "timestamp": "t2"},
            ], mu.V3_HASH)
            mu.safe_merge_runs(initial, expanded, root, dry_run=False)
            cp = json.loads((expanded / "checkpoint.json").read_text(encoding="utf-8"))
            self.assertIn("q1", cp["completed"])
            self.assertIn("q2", cp["completed"])


class BackupPreservationTests(unittest.TestCase):
    def test_backup_created(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            root = tmp / "root"
            (root / "data" / "benchmark" / "v3_full2000").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "heldout").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl").write_text(
                json.dumps({"id": "q1"}) + "\n", encoding="utf-8"
            )
            (root / "data" / "benchmark" / "heldout" / "benchmark.jsonl").write_text("", encoding="utf-8")
            initial = make_run(tmp, "initial", [
                {"question_id": "q1", "status": "success", "answer": "a", "timestamp": "t1"},
            ], mu.V2_HASH)
            expanded = make_run(tmp, "expanded", [], mu.V3_HASH)
            (expanded / "answers.jsonl").write_text("", encoding="utf-8")
            mu.safe_merge_runs(initial, expanded, root, dry_run=False)
            backups = list(expanded.glob("backup_before_migration_*"))
            self.assertTrue(backups)
            self.assertTrue((backups[0] / "answers.jsonl").exists())


class PersistedMigrationTests(unittest.TestCase):
    def _setup(self, *, expanded_records, migrated_meta=False, configs_match=True):
        tmp_path = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp_path, ignore_errors=True))
        root = tmp_path / "root"
        (root / "data" / "benchmark" / "v3_full2000").mkdir(parents=True, exist_ok=True)
        (root / "data" / "benchmark" / "heldout").mkdir(parents=True, exist_ok=True)
        (root / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl").write_text(
            json.dumps({"id": "q1"}) + "\n" + json.dumps({"id": "q2"}) + "\n",
            encoding="utf-8",
        )
        (root / "data" / "benchmark" / "heldout" / "benchmark.jsonl").write_text("", encoding="utf-8")
        from typing import Any as _Any  # noqa: F401
        def make(name, records, bh, meta=False):
            run = tmp_path / name
            run.mkdir(parents=True, exist_ok=True)
            (run / "answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
            gen = {"temperature": 0.0, "max_output_tokens": 8 if configs_match else 4}
            cp = {"benchmark_hash": bh, "model": "m1", "provider": "p1", "generation_config": gen,
                  "completed": [r["question_id"] for r in records if r.get("status") == "success"],
                  "cumulative_cost_usd": 0.0, "cumulative_tokens": 0}
            if meta:
                cp["migrated_from"] = "stale"
                cp["migration_timestamp"] = "x"
            (run / "checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")
            man = {"model": "m1", "provider": "p1", "benchmark_hash": bh, "generation_config": gen,
                   "stopped_reason": "interrupted"}
            if meta:
                man["migrated_from"] = "stale"
            (run / "run_manifest.json").write_text(json.dumps(man), encoding="utf-8")
            return run
        init = make("initial", [{"question_id": "q1", "status": "success", "answer": "a", "timestamp": "t1"}], mu.V2_HASH)
        exp = make("expanded", expanded_records, mu.V3_HASH, meta=migrated_meta)
        return root, init, exp

    def test_persisted_satisfies_without_metadata(self):
        root, init, exp = self._setup(expanded_records=[{"question_id": "q1", "status": "success", "answer": "a", "timestamp": "t1"}], migrated_meta=False)
        self.assertTrue(mu.has_migrated_initial_answers(exp, init, root))

    def test_metadata_without_persisted_does_not_satisfy(self):
        root, init, exp = self._setup(expanded_records=[{"question_id": "q2", "status": "success", "answer": "b", "timestamp": "t2"}], migrated_meta=True)
        self.assertFalse(mu.has_migrated_initial_answers(exp, init, root))

    def test_empty_expanded_does_not_satisfy(self):
        root, init, exp = self._setup(expanded_records=[], migrated_meta=True)
        self.assertFalse(mu.has_migrated_initial_answers(exp, init, root))

    def test_empty_initial_succeeds(self):
        tmp_path = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(tmp_path, ignore_errors=True))
        root = tmp_path / "root"
        (root / "data" / "benchmark" / "v3_full2000").mkdir(parents=True, exist_ok=True)
        (root / "data" / "benchmark" / "heldout").mkdir(parents=True, exist_ok=True)
        (root / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl").write_text(json.dumps({"id": "q1"}) + "\n", encoding="utf-8")
        (root / "data" / "benchmark" / "heldout" / "benchmark.jsonl").write_text("", encoding="utf-8")
        init = make_run(tmp_path, "initial", [], mu.V2_HASH)
        exp = make_run(tmp_path, "expanded", [], mu.V3_HASH)
        self.assertTrue(mu.has_migrated_initial_answers(exp, init, root))

    def test_config_mismatch_does_not_satisfy(self):
        # initial 8192 vs expanded 4096
        root, init, exp = self._setup(expanded_records=[{"question_id": "q1", "status": "success", "answer": "a", "timestamp": "t1"}])
        i_cp = json.loads((init / "checkpoint.json").read_text(encoding="utf-8"))
        i_cp["generation_config"] = {"max_output_tokens": 8192}
        (init / "checkpoint.json").write_text(json.dumps(i_cp), encoding="utf-8")
        e_cp = json.loads((exp / "checkpoint.json").read_text(encoding="utf-8"))
        e_cp["generation_config"] = {"max_output_tokens": 4096}
        (exp / "checkpoint.json").write_text(json.dumps(e_cp), encoding="utf-8")
        self.assertFalse(mu.has_migrated_initial_answers(exp, init, root))


if __name__ == "__main__":
    unittest.main()


class UpstreamRouteMigrationTests(unittest.TestCase):
    def test_allow_upstream_route_change_sets_target_and_preserves_answers(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            root = tmp / "root"
            (root / "data" / "benchmark" / "v3_full2000").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "heldout").mkdir(parents=True, exist_ok=True)
            (root / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl").write_text(
                json.dumps({"id": "q1"}) + "\n", encoding="utf-8"
            )
            (root / "data" / "benchmark" / "heldout" / "benchmark.jsonl").write_text("", encoding="utf-8")

            initial = make_run(tmp, "initial", [
                {"question_id": "q1", "status": "success", "answer": "a", "timestamp": "t1",
                 "inference_provider": None, "requested_upstream_provider": None},
            ], mu.V2_HASH)
            # Ensure source config explicitly records the old (Google) route.
            for name in ("checkpoint.json", "run_manifest.json"):
                p = initial / name
                data = json.loads(p.read_text(encoding="utf-8"))
                data["generation_config"] = {
                    "provider": "openrouter", "model": "m", "temperature": 0.0,
                    "max_output_tokens": 4, "reasoning_effort": None,
                    "openrouter_upstream_provider": None,
                }
                p.write_text(json.dumps(data, indent=2), encoding="utf-8")

            expanded = tmp / "expanded"
            expanded.mkdir()
            (expanded / "checkpoint.json").write_text(
                json.dumps({"completed": [], "cumulative_cost_usd": 0.0, "cumulative_tokens": 0,
                            "benchmark_hash": mu.V3_HASH, "model": "m", "provider": "p",
                            "generation_config": {"provider": "openrouter", "model": "m",
                                                  "temperature": 0.0, "max_output_tokens": 4,
                                                  "reasoning_effort": None,
                                                  "openrouter_upstream_provider": None}},
                           indent=2),
                encoding="utf-8",
            )
            (expanded / "run_manifest.json").write_text(
                json.dumps({"model": "m", "provider": "p", "benchmark_hash": mu.V3_HASH,
                            "stopped_reason": None,
                            "generation_config": {"provider": "openrouter", "model": "m",
                                                  "temperature": 0.0, "max_output_tokens": 4,
                                                  "reasoning_effort": None,
                                                  "openrouter_upstream_provider": None}},
                           indent=2),
                encoding="utf-8",
            )

            summary = mu.safe_merge_runs(
                initial, expanded, root, dry_run=False,
                allow_upstream_route_change=True,
                target_upstream_provider="meta",
            )
            self.assertEqual(summary["merged_success"], 1)
            rows = [json.loads(line) for line in (expanded / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows[0]["question_id"], "q1")
            self.assertIsNone(rows[0]["inference_provider"])
            self.assertIsNone(rows[0]["requested_upstream_provider"])
            cp = json.loads((expanded / "checkpoint.json").read_text(encoding="utf-8"))
            self.assertEqual(cp["generation_config"]["openrouter_upstream_provider"], "meta")
            mn = json.loads((expanded / "run_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(mn["generation_config"]["openrouter_upstream_provider"], "meta")

    def test_without_allow_flag_upstream_mismatch_fails(self):
        import run_model as rm
        saved = {"provider": "openrouter", "model": "m", "temperature": 0.0,
                 "max_output_tokens": 4, "reasoning_effort": None, "base_url": None,
                 "openrouter_upstream_provider": None}
        current = dict(saved, openrouter_upstream_provider="meta")
        mismatches = rm.generation_config_mismatches(saved, current, "openrouter")
        self.assertTrue(any("openrouter_upstream_provider" in m for m in mismatches))

    def test_other_config_mismatch_still_fails_with_allow_flag(self):
        import run_model as rm
        saved = {"provider": "openrouter", "model": "m", "temperature": 0.0,
                 "max_output_tokens": 4, "reasoning_effort": None, "base_url": None,
                 "openrouter_upstream_provider": None}
        current = dict(saved, openrouter_upstream_provider="meta", temperature=0.5)
        mismatches = rm.generation_config_mismatches(saved, current, "openrouter")
        other = [m for m in mismatches if not str(m).startswith("openrouter_upstream_provider:")]
        self.assertTrue(other)


class EligibilityTests(unittest.TestCase):
    def test_main_generation_count(self):
        root = Path(".")
        self.assertEqual(len(mu.eligible_question_ids(root)), 1670)

    def test_reserved_count(self):
        root = Path(".")
        self.assertEqual(len(mu.reserved_2026_question_ids(root)), 330)

    def test_zero_overlap(self):
        root = Path(".")
        self.assertFalse(mu.eligible_question_ids(root) & mu.reserved_2026_question_ids(root))

    def test_no_2026_ids_in_main_generation(self):
        root = Path(".")
        self.assertFalse(any(str(qid).startswith("2026") for qid in mu.eligible_question_ids(root)))

    def test_86_unintended_ids_excluded(self):
        root = Path(".")
        heldout_ids = {
            json.loads(line).get("id")
            for line in (root / "data" / "benchmark" / "heldout" / "benchmark.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        }
        reserved = mu.reserved_2026_question_ids(root)
        self.assertEqual(len(reserved - set(heldout_ids)), 86)

    def test_initial_500_remains_separate(self):
        root = Path(".")
        rows = [json.loads(line) for line in (root / "data" / "benchmark" / "v2" / "benchmark.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(rows), 500)
        self.assertFalse(set(r.get("id") for r in rows) == mu.eligible_question_ids(root))

    def test_scoring_eligibility_remains_487(self):
        root = Path(".")
        rows = [json.loads(line) for line in (root / "data" / "benchmark" / "v2_scored" / "benchmark.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(rows), 487)

    def test_truncation_normalization(self):
        self.assertTrue(mu.is_truncated_finish_reason("length"))
        self.assertTrue(mu.is_truncated_finish_reason("MAX_TOKENS"))
        self.assertTrue(mu.is_truncated_finish_reason("max_tokens"))
        self.assertTrue(mu.is_truncated_finish_reason("FinishReason.MAX_TOKENS"))
        self.assertFalse(mu.is_truncated_finish_reason("stop"))
