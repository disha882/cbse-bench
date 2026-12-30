"""Offline regression tests for CBSE-Bench generation recovery fixes."""
import json
import os
import tempfile
import unittest
from pathlib import Path

import migration_utils as mu
import run_model


class TestTemporary503(unittest.TestCase):
    def test_503_classified_temporary(self):
        self.assertTrue(run_model.is_temporary_rate_limit("503 UNAVAILABLE high demand", 503))
        self.assertEqual(run_model.classify_generation_error("503 UNAVAILABLE high demand", 503), "temporary_rate_limit")

    def test_daily_quota_not_temporary(self):
        self.assertFalse(run_model.is_temporary_rate_limit("daily quota exhausted", 429))
        self.assertEqual(run_model.classify_generation_error("daily quota exhausted", 429), "account_daily_quota")

    def test_auth_permanent(self):
        self.assertFalse(run_model.is_temporary_rate_limit("401 unauthorized", 401))


class TestQuestionAccounting(unittest.TestCase):
    def test_sums(self):
        records = [
            {"question_id": "a", "status": "success"},
            {"question_id": "b", "status": "error"},
        ]
        acct = mu.question_accounting(records, {"a", "b", "c"})
        self.assertEqual(acct["successful"], 1)
        self.assertEqual(acct["failed"], 1)
        self.assertEqual(acct["missing"], 1)
        self.assertEqual(acct["successful"] + acct["failed"] + acct["missing"], 3)

    def test_dedup_prefers_success(self):
        records = [
            {"question_id": "a", "status": "error", "timestamp": "1"},
            {"question_id": "a", "status": "success", "timestamp": "2"},
        ]
        by = mu.deduplicate_answers(records)
        self.assertEqual(by["a"]["status"], "success")

    def test_truncated_not_double_counted(self):
        records = [
            {"question_id": "a", "status": "success", "finish_reason": "length"},
        ]
        acct = mu.question_accounting(records, {"a"})
        self.assertEqual(acct["successful"], 1)
        self.assertEqual(acct["failed"], 0)
        self.assertEqual(acct["missing"], 0)
        self.assertEqual(acct["truncated"], 1)


class TestGemmaCoverage(unittest.TestCase):
    def test_subset_and_combined(self):
        root = Path(".")
        eligible = mu.eligible_question_ids(root)
        self.assertEqual(len(eligible), 1670)
        canon = [json.loads(l) for l in open("data/runs/gemini-gemma-4-26b-a4b-it/full2000/answers.jsonl", encoding="utf-8")]
        canon_succ = {r["question_id"] for r in canon if r.get("status") == "success"}
        self.assertEqual(len(canon_succ), 897)
        bench = {json.loads(l)["id"] for l in open("scratchpad/recovery_gemma.jsonl", encoding="utf-8")}
        self.assertEqual(len(bench), 769)
        self.assertTrue(bench.isdisjoint(canon_succ))
        remaining = eligible - canon_succ
        self.assertEqual(len(remaining), 773)
        diag = [json.loads(l) for l in open("scratchpad/diag_gemma_minimal/answers.jsonl", encoding="utf-8")]
        diag_succ = {r["question_id"] for r in diag if r.get("status") == "success"}
        self.assertEqual(len(diag_succ), 4)
        self.assertTrue((bench | diag_succ) == remaining)

    def test_no_2026(self):
        for p in ["scratchpad/recovery_gemma.jsonl"]:
            for line in open(p, encoding="utf-8"):
                rid = json.loads(line)["id"]
                self.assertFalse(str(rid).startswith("2026"))


class TestAtomicWrite(unittest.TestCase):
    def test_atomic_write_text(self):
        d = Path(tempfile.mkdtemp())
        p = d / "x.json"
        run_model._atomic_write_text(p, '{"a":1}')
        self.assertEqual(json.loads(p.read_text()), {"a": 1})


class TestHeldout2026Benchmark(unittest.TestCase):
    def test_heldout_counts(self):
        import json
        from pathlib import Path
        main = {json.loads(l)["id"] for l in open("data/benchmark/v3_full2000/benchmark.jsonl", encoding="utf-8")
               if not (json.loads(l).get("year") == 2026 or str(json.loads(l).get("id", "")).startswith("2026"))}
        held = [json.loads(l) for l in open("data/benchmark/v3_heldout2026/benchmark.jsonl", encoding="utf-8")]
        held_ids = {r["id"] for r in held}
        self.assertEqual(len(held_ids), 330)
        self.assertEqual(len(held), 330)
        self.assertTrue(held_ids.isdisjoint(main))
        ms = {json.loads(l)["id"] for l in open("data/benchmark/v3_heldout2026/marking_schemes.jsonl", encoding="utf-8")}
        self.assertEqual(ms, held_ids)


if __name__ == "__main__":
    unittest.main()


class TestDuplicateWriterLock(unittest.TestCase):
    def test_second_writer_rejected(self):
        import migration_utils as mu
        import subprocess, sys, time
        d = Path(tempfile.mkdtemp())
        run_dir = d / "run"
        run_dir.mkdir()
        script = d / "lockholder.py"
        script.write_text(
            "import sys, time\n"
            "import migration_utils as mu\n"
            "from pathlib import Path\n"
            "run_dir = Path(sys.argv[1])\n"
            "token = mu.acquire_run_lock(run_dir, owner='holder')\n"
            "print('LOCKED', flush=True)\n"
            "time.sleep(5)\n"
            "mu.release_run_lock(run_dir, token)\n",
            encoding="utf-8",
        )
        import os
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path.cwd()) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        proc = subprocess.Popen([sys.executable, str(script), str(run_dir)], stdout=subprocess.PIPE, text=True, cwd=str(Path.cwd()), env=env)
        self.assertEqual(proc.stdout.readline().strip(), "LOCKED")
        try:
            with self.assertRaises(RuntimeError):
                mu.acquire_run_lock(run_dir, owner="second", timeout_seconds=0.1)
        finally:
            proc.terminate()
            proc.wait(timeout=5)


class Test503Backoff(unittest.TestCase):
    def test_503_temporary(self):
        self.assertTrue(run_model.is_temporary_rate_limit("503 service unavailable", 503))
        self.assertEqual(run_model.classify_generation_error("503 high demand", 503), "temporary_rate_limit")

    def test_backoff_includes_jitter_and_retry_after(self):
        args = type("A", (), {
            "recovery_backoff_base": 2.0,
            "recovery_backoff_cap": 60.0,
            "recovery_jitter": 0.5,
        })()
        w1 = run_model.recovery_wait_seconds("503 high demand", 503, "temporary_rate_limit", 0, args, retry_after=None)
        w2 = run_model.recovery_wait_seconds("503 high demand", 503, "temporary_rate_limit", 0, args, retry_after=10)
        self.assertGreaterEqual(w1, 2.0)
        self.assertLessEqual(w1, 60.0 * 1.5 + 1)
        self.assertGreaterEqual(w2, 10.0)


class TestInterruptionRecoveryTempDir(unittest.TestCase):
    def test_interrupted_recovery(self):
        import subprocess, sys, json, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(5)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        answers = [{"question_id": f"q{i}", "status": "success", "answer": f"ok-q{i}"} for i in range(3)]
        (out / "answers.jsonl").write_text("\n".join(json.dumps(a) for a in answers) + "\n", encoding="utf-8")
        (out / "checkpoint.json").write_text(json.dumps({"completed": [f"q{i}" for i in range(5)], "cumulative_cost_usd": 0.0, "cumulative_tokens": 0, "benchmark_hash": None, "model": "gemini-2.5-flash"}), encoding="utf-8")
        (out / "failed_answers_audit.jsonl").write_text("\n".join(json.dumps({"question_id": f"q{i}", "status": "error", "answer": None}) for i in range(3, 5)) + "\n", encoding="utf-8")
        (out / "run_manifest.json").write_text(json.dumps({"max_output_tokens": 1024}), encoding="utf-8")
        r = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out), "--mock", "--retry-failed"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        answers2 = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
        self.assertEqual(len(answers2), 5)
        self.assertTrue(all(a.get("status") == "success" for a in answers2))
        cp = json.loads((out / "checkpoint.json").read_text())
        self.assertEqual(len(cp.get("completed", [])), 5)


class TestSuccessfulAnswersNotOverwritten(unittest.TestCase):
    def test_success_preserved(self):
        import subprocess, sys, json, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(3)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        answers = [
            {"question_id": "q0", "status": "success", "answer": "keep-me"},
            {"question_id": "q1", "status": "error", "answer": None},
        ]
        (out / "answers.jsonl").write_text("\n".join(json.dumps(a) for a in answers) + "\n", encoding="utf-8")
        (out / "checkpoint.json").write_text(json.dumps({"completed": ["q0", "q1"], "cumulative_cost_usd": 0.0, "cumulative_tokens": 0, "benchmark_hash": None, "model": "gemini-2.5-flash"}), encoding="utf-8")
        (out / "run_manifest.json").write_text(json.dumps({"max_output_tokens": 1024}), encoding="utf-8")
        (out / "failed_answers_audit.jsonl").write_text(json.dumps({"question_id": "q1", "status": "error", "answer": None}) + "\n", encoding="utf-8")
        r = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out), "--mock", "--retry-failed"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        by_id = {}
        for line in (out / "answers.jsonl").read_text().splitlines():
            rec = json.loads(line)
            by_id[rec["question_id"]] = rec
        self.assertEqual(by_id["q0"]["answer"], "keep-me")
        self.assertEqual(by_id["q0"]["status"], "success")
