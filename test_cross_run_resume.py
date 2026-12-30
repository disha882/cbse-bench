from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import migration_utils as mu
import progress_aggregation as pa


class CrossRunResumeTests(unittest.TestCase):
    def test_cross_run_union_and_missing(self):
        summary = pa.cross_run_resume_summary(
            "meta/muse-ember-1.1:free", root=Path("."),
            eligible_ids=mu.eligible_question_ids(Path(".")),
            benchmark_hash=mu.V3_HASH,
        )
        canonical = set(summary["canonical_success_ids"])
        recovery = set(summary["recovery_success_ids"])
        combined = set(summary["combined_success_ids"])
        missing = set(summary["genuinely_missing_ids"])
        eligible = set(summary["eligible_ids"])
        self.assertEqual(combined, canonical | recovery)
        self.assertEqual(missing, eligible - combined)
        self.assertEqual(summary["overlap"], len(canonical & recovery))
        self.assertEqual(summary["genuinely_missing"], len(missing))

    def test_dataset_excludes_reserved_2026(self):
        eligible = mu.eligible_question_ids(Path("."))
        reserved = mu.reserved_2026_question_ids(Path("."))
        self.assertEqual(len(reserved), 330)
        self.assertFalse(eligible & reserved)
        summary = pa.cross_run_resume_summary(
            "meta/muse-ember-1.1:free", root=Path("."),
            eligible_ids=eligible, benchmark_hash=mu.V3_HASH,
        )
        for qid in summary["canonical_success_ids"] + summary["recovery_success_ids"] + summary["genuinely_missing_ids"]:
            self.assertIn(qid, eligible)
            self.assertNotIn(qid, reserved)

    def test_successful_answer_preservation(self):
        eligible = mu.eligible_question_ids(Path("."))
        summary = pa.cross_run_resume_summary(
            "meta/muse-ember-1.1:free", root=Path("."),
            eligible_ids=eligible, benchmark_hash=mu.V3_HASH,
        )
        # All eligible questions are now covered, so there are no genuinely missing IDs.
        self.assertEqual(summary["genuinely_missing"], 0)
        # A question already successful in the current run must not be retried.
        success_ids = list(summary["canonical_success_ids"])
        self.assertTrue(success_ids)
        pending = pa.cross_run_pending_ids(
            "meta/muse-ember-1.1:free", root=Path("."),
            eligible_ids=eligible, benchmark_hash=mu.V3_HASH,
            current_success_ids={success_ids[0]},
        )
        self.assertNotIn(success_ids[0], pending)

    def test_recovery_provenance_skips_bad_records(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run = root / "recovery"
            run.mkdir()
            (run / "answers.jsonl").write_text(
                json.dumps({"question_id": "q1", "status": "success", "model_id": "m",
                            "model_config": {"reasoning_effort": None, "thinking_level": None}}) + "\n"
                + json.dumps({"question_id": "q2", "status": "success", "model_id": "other",
                              "model_config": {"reasoning_effort": None, "thinking_level": None}}) + "\n",
                encoding="utf-8",
            )
            (run / "run_manifest.json").write_text(
                json.dumps({"model": "m", "reasoning_effort": None, "thinking_level": None}), encoding="utf-8"
            )
            spec = {
                "model_id": "m",
                "recovery_dir": run,
                "diagnostic_dir": None,
                "expected_manifest": {"model": "m", "reasoning_effort": None, "thinking_level": None},
            }
            ids, _failed, _truncated, issues, _active = pa._validate_recovery_spec(spec, {"q1", "q2"})
            self.assertEqual(ids, {"q1"})
            self.assertTrue(any("model identity mismatch" in i for i in issues))

    def test_recovery_provenance_global_manifest_rejects_all(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run = root / "recovery"
            run.mkdir()
            (run / "answers.jsonl").write_text(
                json.dumps({"question_id": "q1", "status": "success", "model_id": "m",
                            "model_config": {"reasoning_effort": None, "thinking_level": None}}) + "\n",
                encoding="utf-8",
            )
            (run / "run_manifest.json").write_text(
                json.dumps({"model": "wrong-model", "reasoning_effort": None, "thinking_level": None}), encoding="utf-8"
            )
            spec = {
                "model_id": "m",
                "recovery_dir": run,
                "diagnostic_dir": None,
                "expected_manifest": {"model": "m", "reasoning_effort": None, "thinking_level": None},
            }
            # Patch RECOVERY_SPECS lookup by monkeypatching the helper.
            original = pa._find_recovery_spec
            pa._find_recovery_spec = lambda model_id, root=Path("."): spec
            try:
                summary = pa.cross_run_resume_summary(
                    "m", root=Path("."), eligible_ids={"q1"}, benchmark_hash=None,
                )
            finally:
                pa._find_recovery_spec = original
            self.assertEqual(summary["recovery_success_ids"], [])
            self.assertTrue(any("manifest" in i.lower() for i in summary["recovery_issues"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class LegacyAndImmutabilityTests(unittest.TestCase):
    def test_legacy_dry_run_does_not_crash(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(3)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--dry-run"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_dry_run_does_not_create_output_files(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(3)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--dry-run"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((out / "answers.jsonl").exists())
        self.assertFalse((out / "checkpoint.json").exists())
        self.assertFalse((out / "run_manifest.json").exists())

    def test_supplemental_recognition_and_contamination_guards(self):
        import tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        root = Path(td)
        (root / "data" / "runs" / "cross").mkdir(parents=True, exist_ok=True)
        run = root / "data" / "runs" / "cross"
        (run / "answers.jsonl").write_text(
            json.dumps({"question_id": "q1", "status": "success", "model_id": "m"}) + "\n",
            encoding="utf-8",
        )
        (run / "run_manifest.json").write_text(
            json.dumps({"model": "m", "cross_run_resume": True, "benchmark_hash": "HASH",
                        "generation_config": {"openrouter_upstream_provider": "meta"},
                        "mock": False}),
            encoding="utf-8",
        )
        # Non-cross-run or wrong-hash run must not be recognized.
        (root / "data" / "runs" / "legacy").mkdir(parents=True, exist_ok=True)
        legacy = root / "data" / "runs" / "legacy"
        (legacy / "answers.jsonl").write_text(
            json.dumps({"question_id": "q2", "status": "success", "model_id": "m"}) + "\n",
            encoding="utf-8",
        )
        (legacy / "run_manifest.json").write_text(
            json.dumps({"model": "m", "cross_run_resume": False, "benchmark_hash": "HASH", "mock": False}),
            encoding="utf-8",
        )
        ids, issues = pa._supplemental_cross_run_success_ids(
            "m", root, {"q1", "q2"}, "HASH",
            {"openrouter_upstream_provider": "meta"}, False,
        )
        self.assertEqual(ids, {"q1"})

    def test_repeated_resume_excludes_generated_success(self):
        import tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        root = Path(td)
        (root / "data" / "runs" / "cross").mkdir(parents=True, exist_ok=True)
        run = root / "data" / "runs" / "cross"
        (run / "answers.jsonl").write_text(
            json.dumps({"question_id": "q1", "status": "success", "model_id": "m"}) + "\n",
            encoding="utf-8",
        )
        (run / "run_manifest.json").write_text(
            json.dumps({"model": "m", "cross_run_resume": True, "benchmark_hash": "HASH", "mock": False}),
            encoding="utf-8",
        )
        ids, _ = pa._supplemental_cross_run_success_ids("m", root, {"q1", "q2"}, "HASH", None, False)
        self.assertEqual(ids, {"q1"})
        pending = pa.cross_run_pending_ids("m", root=root, eligible_ids={"q1", "q2"}, benchmark_hash="HASH")
        self.assertNotIn("q1", pending)
        self.assertIn("q2", pending)


class HashAndConcurrencyTests(unittest.TestCase):
    def test_supplemental_rejects_missing_or_wrong_hash(self):
        import tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        root = Path(td)
        for name, h in (("missing", None), ("wrong", "NOPE")):
            d = root / "data" / "runs" / name
            d.mkdir(parents=True, exist_ok=True)
            (d / "answers.jsonl").write_text(
                json.dumps({"question_id": "q1", "status": "success", "model_id": "m"}) + "\n",
                encoding="utf-8",
            )
            manifest = {"model": "m", "cross_run_resume": True, "mock": False}
            if h is not None:
                manifest["benchmark_hash"] = h
            (d / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        ids, issues = pa._supplemental_cross_run_success_ids(
            "m", root, {"q1"}, "HASH", None, False,
        )
        self.assertEqual(ids, set())
        self.assertTrue(any("benchmark hash mismatch" in i for i in issues))

    def test_exact_supplemental_count_once(self):
        import tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        root = Path(td)
        d = root / "data" / "runs" / "cross"
        d.mkdir(parents=True, exist_ok=True)
        (d / "answers.jsonl").write_text(
            "\n".join(json.dumps({"question_id": f"q{i}", "status": "success", "model_id": "m"}) for i in (1, 2)) + "\n",
            encoding="utf-8",
        )
        (d / "run_manifest.json").write_text(
            json.dumps({"model": "m", "cross_run_resume": True, "benchmark_hash": "HASH", "mock": False}),
            encoding="utf-8",
        )
        ids, issues = pa._supplemental_cross_run_success_ids("m", root, {"q1", "q2", "q3"}, "HASH", None, False)
        self.assertEqual(len(ids), 2)
        self.assertEqual(ids, {"q1", "q2"})
        self.assertEqual(issues, [])

def _hold_lock(run_dir, owner, ready, release):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import migration_utils as mu
    token = mu.acquire_run_lock(run_dir, owner=owner, timeout_seconds=0.0)
    ready.set()
    release.wait(timeout=10)
    mu.release_run_lock(run_dir, token)

    def _run_concurrency(self, holder_owner, acquirer_owner):
        import multiprocessing, tempfile
        from pathlib import Path
        import migration_utils as mu
        td = tempfile.mkdtemp()
        rd = Path(td) / "run"
        rd.mkdir(parents=True, exist_ok=True)
        ctx = multiprocessing.get_context("spawn")
        ready = ctx.Event()
        release = ctx.Event()
        p = ctx.Process(target=_hold_lock, args=(str(rd), holder_owner, ready, release))
        p.start()
        self.assertTrue(ready.wait(timeout=10))
        with self.assertRaises(RuntimeError):
            mu.acquire_run_lock(rd, owner=acquirer_owner, timeout_seconds=0.0)
        release.set()
        p.join(timeout=10)
        self.assertFalse(p.is_alive())

    def test_concurrency_cross_run_vs_cross_run(self):
        self._run_concurrency("cross_run_resume", "cross_run_resume")

    def test_concurrency_cross_run_vs_legacy(self):
        self._run_concurrency("cross_run_resume", "generation")

    def test_concurrency_legacy_active_vs_cross_run(self):
        self._run_concurrency("generation", "cross_run_resume")
