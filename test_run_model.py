from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import run_model as rm


class PromptSafetyTests(unittest.TestCase):
    def test_prompt_excludes_marking_scheme(self):
        rec = {
            "id": "q1",
            "marks": 3,
            "question": "What is 2+2?",
            "marking_scheme": [{"step": "SECRET SCHEME"}],
            "reference_answer": "SECRET ANSWER",
            "rules": [{"cap": 99}],
            "scheme_rule": "SECRET RULE",
        }
        prompt = rm.build_prompt(rec)
        self.assertIn("What is 2+2?", prompt)
        self.assertIn("Marks: 3", prompt)
        for forbidden in ("SECRET SCHEME", "SECRET ANSWER", "SECRET RULE", "marking_scheme", "reference_answer"):
            self.assertNotIn(forbidden, prompt)

    def test_mock_answer(self):
        ans = rm.mock_answer({"id": "q1"})
        self.assertIn("q1", ans)
        self.assertTrue(ans.startswith("[MOCK ANSWER]"))


class CheckpointTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cp.json"
            data = {"completed": ["a", "b"], "cumulative_cost_usd": 1.25, "cumulative_tokens": 100, "benchmark_hash": "abc"}
            rm.save_checkpoint(p, data)
            loaded = rm.load_checkpoint(p)
            self.assertEqual(loaded["completed"], ["a", "b"])
            self.assertAlmostEqual(loaded["cumulative_cost_usd"], 1.25)
            self.assertEqual(loaded["benchmark_hash"], "abc")

    def test_missing_checkpoint(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "nope.json"
            data = rm.load_checkpoint(p)
            self.assertEqual(data["completed"], [])


class BudgetTests(unittest.TestCase):
    def test_budget_required_for_real_run(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as td:
            bench = Path(td) / "b.jsonl"
            bench.write_text(json.dumps({"id": "q1", "marks": 1, "question": "hi"}) + "\n", encoding="utf-8")
            out = Path(td) / "out"
            # No --budget-usd => should exit non-zero
            r = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out)],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("budget-usd", (r.stderr + r.stdout).lower())

    def test_pricing_required_for_real_run(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as td:
            bench = Path(td) / "b.jsonl"
            bench.write_text(json.dumps({"id": "q1", "marks": 1, "question": "hi"}) + "\n", encoding="utf-8")
            out = Path(td) / "out"
            r = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
                                "--budget-usd", "1"],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("pricing", (r.stderr + r.stdout).lower())


class MockRunTests(unittest.TestCase):
    def test_mock_pilot_end_to_end(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as td:
            bench = Path(td) / "b.jsonl"
            rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(5)]
            bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            out = Path(td) / "out"
            r = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
                                "--mock", "--pilot", "3"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            answers = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
            self.assertEqual(len(answers), 3)
            self.assertTrue(all(a.get("mock") is True for a in answers))
            self.assertTrue(all(a.get("status") == "success" for a in answers))
            # checkpoint exists
            self.assertTrue((out / "checkpoint.json").exists())

    def test_resume_skips_completed(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as td:
            bench = Path(td) / "b.jsonl"
            rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(5)]
            bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            out = Path(td) / "out"
            # First run: 2 questions
            r1 = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
                                 "--mock", "--limit", "2"], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            # Resume run: all 5, should add 3
            r2 = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
                                 "--mock", "--resume"], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            answers = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
            self.assertEqual(len(answers), 5)


class DryRunTests(unittest.TestCase):
    def test_dry_run_no_output(self):
        import subprocess, sys
        with tempfile.TemporaryDirectory() as td:
            bench = Path(td) / "b.jsonl"
            bench.write_text(json.dumps({"id": "q1", "marks": 1, "question": "hi"}) + "\n", encoding="utf-8")
            out = Path(td) / "out"
            r = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
                                "--mock", "--dry-run"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("DRY RUN PROMPT", r.stdout)
            self.assertFalse((out / "answers.jsonl").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)


class ZeroBudgetTests(unittest.TestCase):
    def _run(self, extra):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        bench.write_text(json.dumps({"id": "q1", "marks": 1, "question": "hi"}) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        cmd = [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out), "--zero-budget"] + extra
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_zero_budget_requires_confirmation(self):
        r = self._run(["--model", "gemini-3.5-flash-lite"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("confirm-free-tier", (r.stderr + r.stdout).lower())

    def test_zero_budget_rejects_unapproved_model(self):
        r = self._run(["--model", "gemini-4-argon", "--confirm-free-tier", "--rpm", "10", "--tpm", "1000", "--rpd", "100"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("free-tier", (r.stderr + r.stdout).lower())

    def test_zero_budget_requires_quotas(self):
        r = self._run(["--model", "gemini-3.5-flash-lite", "--confirm-free-tier"])
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rpm", (r.stderr + r.stdout).lower())

    def test_zero_budget_does_not_require_paid_pricing(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        bench.write_text(json.dumps({"id": "q1", "marks": 1, "question": "hi"}) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        r = subprocess.run([sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
                            "--zero-budget", "--confirm-free-tier", "--model", "gemini-3.5-flash-lite",
                            "--rpm", "10", "--tpm", "1000", "--rpd", "100", "--mock"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def test_quota_limiter_persistent_daily_tracking(self):
        import tempfile
        from pathlib import Path
        from quota_limiter import QuotaLimiter, DailyQuotaExhausted
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            q1 = QuotaLimiter(st)
            q1.acquire("m", 5, {"rpm": 10, "tpm": 100, "rpd": 1})
            q2 = QuotaLimiter(st)
            self.assertTrue(q2.is_daily_exhausted("m") is False)
            with self.assertRaises(DailyQuotaExhausted):
                q2.acquire("m", 5, {"rpm": 10, "tpm": 100, "rpd": 1})
            q3 = QuotaLimiter(st)
            self.assertTrue(q3.is_daily_exhausted("m"))

    def test_quota_limiter_rate_limit(self):
        import tempfile, time
        from pathlib import Path
        from quota_limiter import QuotaLimiter
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            q = QuotaLimiter(st)
            # Force minute window exhaustion by tiny RPM
            q.acquire("m", 5, {"rpm": 1, "tpm": 100, "rpd": 10})
            # second immediate request should wait; simulate by setting minute_start future? Instead check state count.
            snap = q.snapshot("m")
            self.assertEqual(snap["requests_today"], 1)


class TrackUsageOnlyTests(unittest.TestCase):
    def _run(self, extra):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        bench.write_text(json.dumps({"id": "q1", "marks": 1, "question": "hi"}) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        cmd = [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
               "--zero-budget", "--track-usage-only", "--confirm-free-tier",
               "--model", "gemini-3.5-flash-lite"] + extra
        return subprocess.run(cmd, capture_output=True, text=True), out

    def test_track_usage_only_runs_without_quota_args(self):
        r, out = self._run(["--mock"])
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertTrue((out / "answers.jsonl").exists())

    def test_track_usage_only_resume_without_quota_args(self):
        r1, out = self._run(["--mock"])
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        r2, out = self._run(["--mock", "--resume"])
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class QuotaProjectIntegrationTests(unittest.TestCase):
    def test_zero_budget_accepts_quota_project_mock(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(3)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        st = Path(td) / "quota_state.json"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--zero-budget", "--confirm-free-tier", "--model", "gemini-3.5-flash-lite",
             "--rpm", "10", "--tpm", "1000", "--rpd", "100", "--quota-project", "test-project",
             "--quota-state", str(st)],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)

    def test_resume_skips_previously_failed_questions(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(3)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        # Seed a failed answer and checkpoint for q0.
        (out / "answers.jsonl").write_text(
            json.dumps({"question_id": "q0", "status": "error", "answer": None}) + "\n",
            encoding="utf-8",
        )
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": ["q0"], "cumulative_cost_usd": 0.0, "cumulative_tokens": 0,
                        "benchmark_hash": None, "model": "gemini-2.5-flash"}),
            encoding="utf-8",
        )
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--resume"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        answers = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
        # q0 remains the original failed record; q1 and q2 were added.
        self.assertEqual(len(answers), 3)
        self.assertEqual(answers[0].get("status"), "error")

    def test_quota_state_preserves_legacy_records_with_project(self):
        import tempfile, json
        from pathlib import Path
        from quota_limiter import QuotaLimiter, _today_pacific
        td = tempfile.mkdtemp()
        st = Path(td) / "q.json"
        legacy = {
            "date": _today_pacific(),
            "models": {"m": {"requests_today": 4, "tokens_today": 40, "minute_start": 0.0,
                             "requests_this_minute": 1, "tokens_this_minute": 10,
                             "daily_exhausted": False}},
        }
        st.write_text(json.dumps(legacy), encoding="utf-8")
        # A project-specific limiter must not absorb legacy usage.
        q = QuotaLimiter(st, provider="gemini", project="new-project")
        self.assertEqual(q.snapshot("m")["requests_today"], 0)
        # Legacy default scope retains the original count.
        default_q = QuotaLimiter(st, provider="gemini", project="default")
        self.assertEqual(default_q.snapshot("m")["requests_today"], 4)


class RetryFailedTests(unittest.TestCase):
    def _seed_run(self, td, failed_ids):
        import json
        from pathlib import Path
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(5)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        answers = []
        for i in range(5):
            qid = f"q{i}"
            answers.append({
                "question_id": qid,
                "status": "error" if qid in failed_ids else "success",
                "answer": None if qid in failed_ids else f"ok-{qid}",
            })
        (out / "answers.jsonl").write_text(
            "\n".join(json.dumps(a) for a in answers) + "\n", encoding="utf-8")
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": [f"q{i}" for i in range(5)], "cumulative_cost_usd": 0.0,
                        "cumulative_tokens": 0, "benchmark_hash": None, "model": "gemini-2.5-flash"}),
            encoding="utf-8")
        (out / "run_manifest.json").write_text(
            json.dumps({"max_output_tokens": 1024}), encoding="utf-8")
        return bench, out

    def test_retry_failed_recovers_and_preserves_audit(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench, out = self._seed_run(td, {"q1", "q3"})
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--retry-failed"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        answers = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
        self.assertEqual(len(answers), 5)
        self.assertEqual(len({a["question_id"] for a in answers}), 5)
        self.assertTrue(all(a.get("status") == "success" for a in answers))
        audit = [json.loads(l) for l in (out / "failed_answers_audit.jsonl").read_text().splitlines()]
        self.assertEqual({a["question_id"] for a in audit}, {"q1", "q3"})

    def test_retry_failed_interrupted_recovery_dedups(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench, out = self._seed_run(td, {"q1", "q3"})
        # Simulate an interrupted prior recovery: q1 already has a successful duplicate.
        lines = (out / "answers.jsonl").read_text().splitlines()
        lines.append(json.dumps({"question_id": "q1", "status": "success", "answer": "recovered-q1"}))
        (out / "answers.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--retry-failed"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        answers = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
        self.assertEqual(len(answers), 5)
        self.assertEqual(len({a["question_id"] for a in answers}), 5)
        self.assertTrue(all(a.get("status") == "success" for a in answers))
        audit = [json.loads(l) for l in (out / "failed_answers_audit.jsonl").read_text().splitlines()]
        self.assertEqual(len(audit), 2)

    def test_retry_failed_no_failed_questions(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench, out = self._seed_run(td, set())
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--retry-failed"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertFalse((out / "failed_answers_audit.jsonl").exists())


class ReasoningEffortTests(unittest.TestCase):
    def _bench(self, td, count=2):
        import json
        from pathlib import Path
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(count)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return bench

    def test_reasoning_effort_recorded_in_mock_run(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--pilot", "1", "--provider", "groq", "--model", "openai/gpt-oss-120b",
             "--zero-budget", "--confirm-free-tier", "--reasoning-effort", "low"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["reasoning_effort"], "low")
        self.assertEqual(manifest["generation_config"]["reasoning_effort"], "low")
        answer = json.loads((out / "answers.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(answer["reasoning_effort"], "low")
        self.assertEqual(answer["model_config"]["reasoning_effort"], "low")
        checkpoint = json.loads((out / "checkpoint.json").read_text(encoding="utf-8"))
        self.assertEqual(checkpoint["generation_config"]["reasoning_effort"], "low")

    def test_reasoning_effort_rejected_for_non_groq_provider(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--provider", "gemini", "--reasoning-effort", "low"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("reasoning-effort", (r.stderr + r.stdout).lower())

    def test_reasoning_effort_rejected_for_non_gpt_oss_model(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--provider", "groq", "--model", "qwen/qwen3.8-27b",
             "--reasoning-effort", "low"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("gpt-oss", (r.stderr + r.stdout).lower())

    def test_resume_rejects_different_max_output_tokens(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        r1 = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--limit", "1", "--max-output-tokens", "1024"],
            capture_output=True, text=True,
        )
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        r2 = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--resume", "--max-output-tokens", "4096"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("generation configuration mismatch", r2.stderr + r2.stdout)
        self.assertIn("max_output_tokens", r2.stderr + r2.stdout)

    def test_resume_rejects_different_reasoning_effort(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        base = [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
                "--mock", "--pilot", "1", "--provider", "groq", "--model", "openai/gpt-oss-120b",
                "--zero-budget", "--confirm-free-tier"]
        r1 = subprocess.run(base + ["--reasoning-effort", "low"], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        r2 = subprocess.run(base + ["--resume", "--reasoning-effort", "high"],
                            capture_output=True, text=True)
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("generation configuration mismatch", r2.stderr + r2.stdout)
        self.assertIn("reasoning_effort", r2.stderr + r2.stdout)

    def test_resume_allows_same_generation_config(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        base = [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
                "--mock", "--provider", "groq", "--model", "openai/gpt-oss-120b",
                "--zero-budget", "--confirm-free-tier", "--reasoning-effort", "low",
                "--max-output-tokens", "1024"]
        r1 = subprocess.run(base + ["--limit", "1"], capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        r2 = subprocess.run(base + ["--resume"], capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
        answers = [json.loads(l) for l in (out / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(answers), 2)

    def test_retry_failed_retries_empty_status(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        (out / "answers.jsonl").write_text(
            json.dumps({"question_id": "q0", "status": "success", "answer": "ok-q0"}) + "\n"
            + json.dumps({"question_id": "q1", "status": "empty", "answer": "",
                          "error": "empty model response", "finish_reason": "length",
                          "token_usage": {"prompt": 233, "completion": 1024, "total": 1257}}) + "\n",
            encoding="utf-8",
        )
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": ["q0", "q1"], "cumulative_cost_usd": 0.0,
                        "cumulative_tokens": 1257, "benchmark_hash": None,
                        "provider": "gemini", "model": "gemini-2.5-flash"}),
            encoding="utf-8",
        )
        (out / "run_manifest.json").write_text(
            json.dumps({"max_output_tokens": 1024}), encoding="utf-8")
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--retry-failed"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        answers = [json.loads(l) for l in (out / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(answers), 2)
        self.assertTrue(all(a.get("status") == "success" for a in answers))
        audit = [json.loads(l) for l in (out / "failed_answers_audit.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["status"], "empty")
        self.assertEqual(audit[0]["token_usage"], {"prompt": 233, "completion": 1024, "total": 1257})
        self.assertEqual(audit[0]["finish_reason"], "length")

    def test_failed_answer_records_includes_empty(self):
        import run_model as rm
        records = [{"question_id": "q1", "status": "empty"}, {"question_id": "q2", "status": "success"}]
        self.assertEqual([r["question_id"] for r in rm.failed_answer_records(records)], ["q1"])

class CloudflareCliTests(unittest.TestCase):
    MODEL = "@cf/zai-org/glm-4.7-flash"

    def _bench(self, td, count=3):
        import json
        from pathlib import Path
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(count)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return bench

    def test_cached_quota_stop_does_not_reuse_previous_question_response(self):
        import json
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        class CachedQuotaFailure(Exception):
            source = "local_cache"

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=2)
        out = Path(td) / "out"
        calls = 0

        def fake_provider(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise CachedQuotaFailure("cached provider quota exhausted")
            return {
                "provider": "cloudflare", "model_id": self.MODEL,
                "returned_model_id": "provider/model-for-q0", "answer": "answer for q0",
                "latency_ms": 1, "token_usage": {"prompt": 2, "completion": 3, "total": 5},
                "status": "success", "error": None, "attempt": 1,
                "finish_reason": "stop", "http_status": 200, "request_id": "req-q0",
                "base_url": "https://example.invalid", "reasoning_effort": None,
            }

        with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acct", "CLOUDFLARE_API_TOKEN": "token"}), \
                patch.object(rm, "run_one_provider", side_effect=fake_provider):
            rc = rm.main([
                "--benchmark", str(bench), "--out-dir", str(out), "--provider", "cloudflare",
                "--model", self.MODEL, "--zero-budget", "--track-usage-only",
                "--confirm-workers-free", "--max-retries", "1", "--sleep", "0",
            ])

        self.assertEqual(rc, 0)
        answers = [json.loads(line) for line in (out / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]["question_id"], "q0")
        self.assertEqual(answers[0]["returned_model_id"], "provider/model-for-q0")
        self.assertEqual(answers[0]["answer"], "answer for q0")
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["stopped_reason"], "cached_provider_quota_exhausted")

    @staticmethod
    def _cf_success(answer="cf cli answer", prompt_tokens=21, completion_tokens=6,
                    request_id="cf-cli-req-1", finish_reason="stop"):
        import json

        class Resp:
            status = 200

            def read(self):
                return json.dumps({
                    "id": request_id,
                    "choices": [{"message": {"content": answer}, "finish_reason": finish_reason}],
                    "usage": {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": prompt_tokens + completion_tokens,
                    },
                }).encode()

            def close(self):
                pass

        return Resp()

    @staticmethod
    def _cf_http_error(status, code, message):
        import json
        import urllib.error

        payload = json.dumps({
            "success": False,
            "result": None,
            "errors": [{"code": code, "message": message}],
            "messages": [],
        }).encode()
        error = urllib.error.HTTPError("https://example.invalid", status, message, {}, None)
        error.read = lambda: payload
        return error

    def _run_cloudflare_http(self, bench, out, transport, *, limit=1, retries=1, resume=False):
        import os
        from unittest.mock import patch

        import provider_adapter as pa
        import run_model as rm

        argv = [
            "--benchmark", str(bench), "--out-dir", str(out),
            "--provider", "cloudflare", "--model", self.MODEL,
            "--zero-budget", "--track-usage-only", "--confirm-workers-free",
            "--limit", str(limit), "--max-retries", str(retries), "--sleep", "0",
        ]
        if resume:
            argv.append("--resume")
        with patch.object(pa, "_urlopen", transport):
            with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acct123",
                                         "CLOUDFLARE_API_TOKEN": "cf-secret-token-value"}):
                return rm.main(argv)

    def test_cloudflare_zero_budget_requires_workers_free_confirmation(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--zero-budget", "--provider", "cloudflare", "--model", self.MODEL,
             "--confirm-free-tier"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("confirm-workers-free", (r.stderr + r.stdout).lower())

    def test_cloudflare_track_usage_only_requires_workers_free_confirmation(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--track-usage-only", "--provider", "cloudflare", "--model", self.MODEL],
            capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("confirm-workers-free", (r.stderr + r.stdout).lower())

    def test_cloudflare_zero_budget_rejects_unapproved_model(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--zero-budget", "--provider", "cloudflare",
             "--model", "@cf/not-a-real-model", "--confirm-workers-free"],
            capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("free-tier", (r.stderr + r.stdout).lower())

    def test_cloudflare_mock_run_records_provider(self):
        import os, subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td, count=2)
        out = Path(td) / "out"
        env = os.environ.copy()
        env["CLOUDFLARE_ACCOUNT_ID"] = "acct123"
        env["CLOUDFLARE_API_TOKEN"] = "tok"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--pilot", "1", "--zero-budget", "--provider", "cloudflare",
             "--model", self.MODEL, "--confirm-workers-free"],
            capture_output=True, text=True, env=env,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        answer = json.loads((out / "answers.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(answer["provider"], "cloudflare")
        self.assertEqual(answer["status"], "success")
        self.assertEqual(answer["model_config"]["provider"], "cloudflare")
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["provider"], "cloudflare")
        self.assertTrue(manifest["zero_budget"])
        self.assertFalse(manifest["track_usage_only"])

    def test_cloudflare_real_run_requires_account_id(self):
        import os, subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        env = os.environ.copy()
        env.pop("CLOUDFLARE_ACCOUNT_ID", None)
        env["CLOUDFLARE_API_TOKEN"] = "tok"
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--limit", "1", "--zero-budget", "--provider", "cloudflare",
             "--model", self.MODEL, "--confirm-workers-free"],
            capture_output=True, text=True, env=env,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("CLOUDFLARE_ACCOUNT_ID", r.stderr + r.stdout)

    def test_cloudflare_real_run_requires_api_token(self):
        import os, subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench = self._bench(td)
        out = Path(td) / "out"
        env = os.environ.copy()
        env["CLOUDFLARE_ACCOUNT_ID"] = "acct123"
        env.pop("CLOUDFLARE_API_TOKEN", None)
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--limit", "1", "--zero-budget", "--provider", "cloudflare",
             "--model", self.MODEL, "--confirm-workers-free"],
            capture_output=True, text=True, env=env,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("CLOUDFLARE_API_TOKEN", r.stderr + r.stdout)

    def test_cloudflare_track_usage_only_calls_provider_without_local_quota(self):
        import os, tempfile, json
        from pathlib import Path
        from unittest.mock import patch
        import run_model as rm

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"
        calls = {}

        def fake_provider(*args, **kwargs):
            calls["args"] = args
            calls.update(kwargs)
            return {
                "provider": "cloudflare",
                "protocol": "openai-compatible",
                "model_id": self.MODEL,
                "answer": "cf answer",
                "latency_ms": 7,
                "token_usage": {"prompt": 11, "completion": 4, "total": 15},
                "status": "success",
                "error": None,
                "attempt": 1,
                "finish_reason": "stop",
                "http_status": 200,
                "request_id": "cf-req-1",
                "base_url": "https://api.cloudflare.com/client/v4/accounts/acct123/ai/v1",
                "reasoning_effort": None,
            }

        with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acct123", "CLOUDFLARE_API_TOKEN": "tok"}):
            with patch.object(rm, "run_one_provider", side_effect=fake_provider):
                rc = rm.main([
                    "--benchmark", str(bench), "--out-dir", str(out),
                    "--provider", "cloudflare", "--model", self.MODEL,
                    "--zero-budget", "--track-usage-only", "--confirm-workers-free",
                    "--limit", "1", "--max-retries", "1", "--sleep", "0",
                ])

        self.assertEqual(rc, 0)
        self.assertEqual(calls["args"][0], "cloudflare")
        self.assertIsNone(calls["quota_limiter"])
        self.assertIsNone(calls["quota_limits"])
        self.assertTrue(calls["zero_budget"])
        self.assertTrue(calls["track_usage_only"])

        answer = json.loads((out / "answers.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(answer["provider"], "cloudflare")
        self.assertEqual(answer["token_usage"], {"prompt": 11, "completion": 4, "total": 15})
        self.assertEqual(answer["http_status"], 200)
        self.assertEqual(answer["request_id"], "cf-req-1")
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["zero_budget"])
        self.assertTrue(manifest["track_usage_only"])
        self.assertIsNone(manifest["quota_limits"])

    def test_cloudflare_cli_uses_mocked_http_transport(self):
        import tempfile
        from pathlib import Path

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"
        seen = {}

        def transport(request, timeout=None):
            seen["url"] = request.full_url
            seen["authorization"] = request.get_header("Authorization")
            seen["body"] = json.loads(request.data.decode("utf-8"))
            return self._cf_success()

        rc = self._run_cloudflare_http(bench, out, transport)

        self.assertEqual(rc, 0)
        self.assertEqual(
            seen["url"],
            "https://api.cloudflare.com/client/v4/accounts/acct123/ai/v1/chat/completions",
        )
        self.assertEqual(seen["authorization"], "Bearer cf-secret-token-value")
        self.assertEqual(seen["body"]["model"], self.MODEL)

        answers_text = (out / "answers.jsonl").read_text(encoding="utf-8")
        answer = json.loads(answers_text.splitlines()[0])
        self.assertEqual(answer["provider"], "cloudflare")
        self.assertEqual(answer["status"], "success")
        self.assertEqual(answer["token_usage"], {"prompt": 21, "completion": 6, "total": 27})
        self.assertEqual(answer["http_status"], 200)
        self.assertEqual(answer["request_id"], "cf-cli-req-1")
        # Estimated neurons use the documented glm-4.7-flash rates:
        # 5,500 input and 36,400 output neurons per million tokens.
        self.assertEqual(answer["estimated_neuron_usage"], {
            "input": 0.1155,
            "output": 0.2184,
            "total": 0.3339,
        })

        manifest_text = (out / "run_manifest.json").read_text(encoding="utf-8")
        manifest = json.loads(manifest_text)
        self.assertEqual(manifest["usage_totals"]["questions"], 1)
        self.assertEqual(manifest["usage_totals"]["requests"], 1)
        self.assertEqual(manifest["usage_totals"]["successes"], 1)
        self.assertEqual(manifest["usage_totals"]["prompt_tokens"], 21)
        self.assertEqual(manifest["usage_totals"]["completion_tokens"], 6)
        self.assertEqual(manifest["usage_totals"]["total_tokens"], 27)
        self.assertEqual(manifest["usage_totals"]["finish_reasons"], {"stop": 1})
        self.assertAlmostEqual(manifest["usage_totals"]["estimated_neurons"]["total"], 0.3339)
        self.assertAlmostEqual(manifest["cumulative_neurons"], 0.3339)
        self.assertIn(self.MODEL, manifest["neuron_rates"])
        # The bearer token must never be written to outputs.
        self.assertNotIn("cf-secret-token-value", answers_text)
        self.assertNotIn("cf-secret-token-value", manifest_text)

    def test_cloudflare_daily_neuron_exhaustion_stops_run(self):
        import tempfile
        from pathlib import Path

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=2)
        out = Path(td) / "out"
        calls = {"n": 0}

        def transport(request, timeout=None):
            calls["n"] += 1
            raise self._cf_http_error(
                429, 3036,
                "You have used up your daily free allocation of 10,000 neurons.",
            )

        rc = self._run_cloudflare_http(bench, out, transport, limit=2)

        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 1)
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["stopped_reason"], "daily_quota_exhausted")
        self.assertEqual(manifest["processed_this_run"], 0)
        self.assertEqual(manifest["usage_totals"]["questions"], 0)
        self.assertEqual(manifest["usage_totals"]["estimated_neurons"]["total"], 0.0)

    def test_cloudflare_cli_resume_skips_completed(self):
        import tempfile
        from pathlib import Path

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=2)
        out = Path(td) / "out"
        calls = {"n": 0}

        def transport(request, timeout=None):
            calls["n"] += 1
            return self._cf_success(answer="answer %d" % calls["n"],
                                    request_id="req-%d" % calls["n"])

        self.assertEqual(self._run_cloudflare_http(bench, out, transport, limit=1), 0)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(self._run_cloudflare_http(bench, out, transport, limit=2, resume=True), 0)
        # Resume must not re-request the already-completed question.
        self.assertEqual(calls["n"], 2)

        answers = [json.loads(line) for line in
                   (out / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([a["question_id"] for a in answers], ["q0", "q1"])
        self.assertTrue(all(a["status"] == "success" for a in answers))
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["usage_totals"]["questions"], 2)
        self.assertEqual(manifest["usage_totals"]["requests"], 2)
        self.assertAlmostEqual(manifest["cumulative_neurons"], 0.6678)

    def test_cloudflare_empty_response_is_recorded(self):
        import tempfile
        from pathlib import Path

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"

        def transport(request, timeout=None):
            return self._cf_success(answer="", prompt_tokens=21, completion_tokens=0)

        rc = self._run_cloudflare_http(bench, out, transport)

        self.assertEqual(rc, 0)
        answer = json.loads((out / "answers.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(answer["status"], "empty")
        self.assertEqual(answer["error"], "empty model response")
        self.assertEqual(answer["answer"], "")
        self.assertEqual(answer["token_usage"], {"prompt": 21, "completion": 0, "total": 21})
        self.assertEqual(answer["estimated_neuron_usage"],
                         {"input": 0.1155, "output": 0.0, "total": 0.1155})
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["usage_totals"]["empties"], 1)
        self.assertEqual(manifest["usage_totals"]["successes"], 0)
        self.assertEqual(manifest["usage_totals"]["errors"], 0)

    def test_cloudflare_429_capacity_is_retried(self):
        import tempfile
        from pathlib import Path

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"
        calls = {"n": 0}

        def transport(request, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise self._cf_http_error(
                    429, 3040, "Capacity temporarily exceeded, please try again."
                )
            return self._cf_success(answer="retry worked", request_id="req-2")

        rc = self._run_cloudflare_http(bench, out, transport, retries=2)

        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 2)
        answer = json.loads((out / "answers.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(answer["status"], "success")
        self.assertEqual(answer["attempt"], 2)
        self.assertEqual(answer["request_id"], "req-2")
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["usage_totals"]["requests"], 2)
        self.assertEqual(manifest["usage_totals"]["successes"], 1)

    def test_cloudflare_503_is_retried(self):
        import tempfile
        from pathlib import Path

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"
        calls = {"n": 0}

        def transport(request, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise self._cf_http_error(503, 3040, "Service temporarily unavailable")
            return self._cf_success(answer="after 503", request_id="req-2")

        rc = self._run_cloudflare_http(bench, out, transport, retries=2)

        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 2)
        answer = json.loads((out / "answers.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(answer["status"], "success")
        self.assertEqual(answer["attempt"], 2)

    def test_cloudflare_503_terminal_error_is_recorded(self):
        import tempfile
        from pathlib import Path

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"
        calls = {"n": 0}

        def transport(request, timeout=None):
            calls["n"] += 1
            raise self._cf_http_error(503, 3040, "Service temporarily unavailable")

        rc = self._run_cloudflare_http(bench, out, transport, retries=2)

        self.assertEqual(rc, 0)
        self.assertEqual(calls["n"], 2)
        answer = json.loads((out / "answers.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(answer["status"], "error")
        self.assertEqual(answer["attempt"], 2)
        self.assertIn("503", answer["error"])
        self.assertEqual(answer["http_status"], 503)
        manifest = json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["usage_totals"]["errors"], 1)
        self.assertEqual(manifest["usage_totals"]["requests"], 2)



class InterruptedRecoveryTests(unittest.TestCase):
    def _seed_interrupted(self, td):
        import json
        from pathlib import Path
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(5)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        answers = [{"question_id": f"q{i}", "status": "success", "answer": f"ok-q{i}"} for i in range(3)]
        (out / "answers.jsonl").write_text(
            "\n".join(json.dumps(a) for a in answers) + "\n", encoding="utf-8")
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": [f"q{i}" for i in range(5)], "cumulative_cost_usd": 0.0,
                        "cumulative_tokens": 0, "benchmark_hash": None, "model": "gemini-2.5-flash"}),
            encoding="utf-8")
        (out / "failed_answers_audit.jsonl").write_text(
            "\n".join(json.dumps({"question_id": f"q{i}", "status": "error", "answer": None})
                      for i in range(3, 5)) + "\n", encoding="utf-8")
        (out / "run_manifest.json").write_text(
            json.dumps({"max_output_tokens": 1024}), encoding="utf-8")
        return bench, out

    def test_retry_failed_schedules_missing_checkpoint_ids(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench, out = self._seed_interrupted(td)
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--retry-failed"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("processed 2 this run", r.stdout)
        answers = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
        self.assertEqual(len(answers), 5)
        self.assertEqual(len({a["question_id"] for a in answers}), 5)
        self.assertTrue(all(a.get("status") == "success" for a in answers))
        audit = [json.loads(l) for l in (out / "failed_answers_audit.jsonl").read_text().splitlines()]
        self.assertEqual(len(audit), 2)

    def test_second_recovery_schedules_nothing(self):
        import subprocess, sys, tempfile, json
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench, out = self._seed_interrupted(td)
        subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--retry-failed"],
            capture_output=True, text=True,
        )
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--retry-failed"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("processed 0 this run", r.stdout)


class PilotScopeRecoveryTests(unittest.TestCase):
    def _seed_pilot(self, td, total=10, successful=8):
        import json
        from pathlib import Path
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(total)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        answers = [{"question_id": f"q{i}", "status": "success", "answer": f"ok-q{i}"} for i in range(successful)]
        (out / "answers.jsonl").write_text(
            "\n".join(json.dumps(a) for a in answers) + "\n", encoding="utf-8")
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": [f"q{i}" for i in range(total)], "cumulative_cost_usd": 0.0,
                        "cumulative_tokens": 0, "benchmark_hash": None, "model": "gemini-2.5-flash"}),
            encoding="utf-8")
        failed = [{"question_id": f"q{i}", "status": "error", "answer": None} for i in range(successful, total)]
        (out / "failed_answers_audit.jsonl").write_text(
            "\n".join(json.dumps(a) for a in failed) + "\n", encoding="utf-8")
        (out / "run_manifest.json").write_text(
            json.dumps({"max_output_tokens": 1024}), encoding="utf-8")
        return bench, out

    def test_pilot_recovery_schedules_only_missing_pilot_questions(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench, out = self._seed_pilot(td, total=10, successful=8)
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--pilot", "10", "--resume", "--retry-failed"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("processed 2 this run", r.stdout)


class CompletedPilotRecoveryTests(unittest.TestCase):
    def _seed_pilot(self, td, total=10, successful=10):
        import json
        from pathlib import Path
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(total)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        answers = [{"question_id": f"q{i}", "status": "success", "answer": f"ok-q{i}"} for i in range(successful)]
        (out / "answers.jsonl").write_text(
            "\n".join(json.dumps(a) for a in answers) + "\n", encoding="utf-8")
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": [f"q{i}" for i in range(total)], "cumulative_cost_usd": 0.0,
                        "cumulative_tokens": 0, "benchmark_hash": None, "model": "gemini-2.5-flash"}),
            encoding="utf-8")
        (out / "run_manifest.json").write_text(
            json.dumps({"max_output_tokens": 1024}), encoding="utf-8")
        return bench, out

    def test_completed_pilot_schedules_zero(self):
        import subprocess, sys, tempfile
        from pathlib import Path
        td = tempfile.mkdtemp()
        bench, out = self._seed_pilot(td, total=10, successful=10)
        r = subprocess.run(
            [sys.executable, "run_model.py", "--benchmark", str(bench), "--out-dir", str(out),
             "--mock", "--pilot", "10", "--resume", "--retry-failed"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("processed 0 this run", r.stdout)


class ConfigOverrideRecoveryTests(unittest.TestCase):
    def _bench(self, td, count=2):
        import json
        from pathlib import Path
        bench = Path(td) / "b.jsonl"
        rows = [{"id": f"q{i}", "marks": 1, "question": f"Q{i}?"} for i in range(count)]
        bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return bench

    def test_retry_failed_does_not_restore_stale_manifest_tokens(self):
        import os, tempfile, json
        from pathlib import Path
        from unittest.mock import patch
        import run_model as rm

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        (out / "answers.jsonl").write_text(
            json.dumps({"question_id": "q0", "status": "error", "answer": None}) + "\n",
            encoding="utf-8",
        )
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": ["q0"], "cumulative_cost_usd": 0.0,
                        "cumulative_tokens": 0, "benchmark_hash": None,
                        "model": "meta-muse-ember", "provider": "openrouter",
                        "generation_config": {"provider": "openrouter", "model": "meta-muse-ember",
                                             "temperature": 0.0, "max_output_tokens": 4096,
                                             "reasoning_effort": None, "base_url": None}}),
            encoding="utf-8",
        )
        (out / "run_manifest.json").write_text(
            json.dumps({"max_output_tokens": 4096, "generation_config":
                        {"provider": "openrouter", "model": "meta-muse-ember",
                         "temperature": 0.0, "max_output_tokens": 4096,
                         "reasoning_effort": None, "base_url": None}}),
            encoding="utf-8",
        )

        calls = {}

        def fake_provider(*args, **kwargs):
            calls["max_output_tokens"] = kwargs.get("max_output_tokens", args[3] if len(args) > 3 else None)
            return {
                "provider": "openrouter",
                "protocol": "openai-compatible",
                "model_id": "meta-muse-ember",
                "answer": "recovered",
                "latency_ms": 7,
                "token_usage": {"prompt": 11, "completion": 4, "total": 15},
                "status": "success",
                "error": None,
                "attempt": 1,
                "finish_reason": "stop",
                "http_status": 200,
                "request_id": "or-req-1",
                "base_url": "https://openrouter.ai/api/v1",
                "reasoning_effort": None,
            }

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            with patch.object(rm, "run_one_provider", side_effect=fake_provider):
                rc = rm.main([
                    "--benchmark", str(bench), "--out-dir", str(out),
                    "--provider", "openrouter", "--model", "meta-muse-ember",
                    "--max-output-tokens", "8192", "--retry-failed", "--force",
                    "--budget-usd", "1", "--price-input-per-1m", "0", "--price-output-per-1m", "0",
                    "--limit", "1", "--max-retries", "1", "--sleep", "0",
                ])

        self.assertEqual(rc, 0)
        self.assertEqual(calls.get("max_output_tokens"), 8192)
        answer = json.loads((out / "answers.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(answer["model_config"]["max_output_tokens"], 8192)

    def test_retry_truncated_recovers_length_exhausted_success(self):
        import os, tempfile, json
        from pathlib import Path
        from unittest.mock import patch
        import run_model as rm

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        (out / "answers.jsonl").write_text(
            json.dumps({"question_id": "q0", "status": "success", "answer": "partial",
                        "finish_reason": "length",
                        "token_usage": {"prompt": 1, "completion": 4096, "total": 4097},
                        "model_config": {"provider": "openrouter", "temperature": 0.0,
                                         "max_output_tokens": 4096, "base_url": None,
                                         "reasoning_effort": None}}) + "\n",
            encoding="utf-8",
        )
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": ["q0"], "cumulative_cost_usd": 0.0,
                        "cumulative_tokens": 4097, "benchmark_hash": None,
                        "model": "meta-muse-ember", "provider": "openrouter",
                        "generation_config": {"provider": "openrouter", "model": "meta-muse-ember",
                                             "temperature": 0.0, "max_output_tokens": 4096,
                                             "reasoning_effort": None, "base_url": None}}),
            encoding="utf-8",
        )
        (out / "run_manifest.json").write_text(
            json.dumps({"max_output_tokens": 4096}), encoding="utf-8",
        )

        def fake_provider(*args, **kwargs):
            return {
                "provider": "openrouter",
                "protocol": "openai-compatible",
                "model_id": "meta-muse-ember",
                "answer": "full answer",
                "latency_ms": 7,
                "token_usage": {"prompt": 1, "completion": 10, "total": 11},
                "status": "success",
                "error": None,
                "attempt": 1,
                "finish_reason": "stop",
                "http_status": 200,
                "request_id": "or-req-2",
                "base_url": "https://openrouter.ai/api/v1",
                "reasoning_effort": None,
            }

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            with patch.object(rm, "run_one_provider", side_effect=fake_provider):
                rc = rm.main([
                    "--benchmark", str(bench), "--out-dir", str(out),
                    "--provider", "openrouter", "--model", "meta-muse-ember",
                    "--max-output-tokens", "8192", "--retry-truncated", "--force",
                    "--budget-usd", "1", "--price-input-per-1m", "0", "--price-output-per-1m", "0",
                    "--limit", "1", "--max-retries", "1", "--sleep", "0",
                ])

        self.assertEqual(rc, 0)
        answers = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]["status"], "success")
        self.assertEqual(answers[0]["finish_reason"], "stop")
        self.assertEqual(answers[0]["answer"], "full answer")
        audit = [json.loads(l) for l in (out / "truncated_answers_audit.jsonl").read_text().splitlines()]
        self.assertEqual(len(audit), 1)
        self.assertTrue(rm.is_truncated_answer(audit[0]))

    def test_empty_answer_recovery_still_works(self):
        import os, tempfile, json
        from pathlib import Path
        from unittest.mock import patch
        import run_model as rm

        td = tempfile.mkdtemp()
        bench = self._bench(td, count=1)
        out = Path(td) / "out"
        out.mkdir(parents=True, exist_ok=True)
        (out / "answers.jsonl").write_text(
            json.dumps({"question_id": "q0", "status": "empty", "answer": "",
                        "finish_reason": "length"}) + "\n",
            encoding="utf-8",
        )
        (out / "checkpoint.json").write_text(
            json.dumps({"completed": ["q0"], "cumulative_cost_usd": 0.0,
                        "cumulative_tokens": 0, "benchmark_hash": None,
                        "model": "meta-muse-ember", "provider": "openrouter",
                        "generation_config": {"provider": "openrouter", "model": "meta-muse-ember",
                                             "temperature": 0.0, "max_output_tokens": 8192,
                                             "reasoning_effort": None, "base_url": None}}),
            encoding="utf-8",
        )
        (out / "run_manifest.json").write_text(
            json.dumps({"max_output_tokens": 8192}), encoding="utf-8",
        )

        def fake_provider(*args, **kwargs):
            return {
                "provider": "openrouter",
                "protocol": "openai-compatible",
                "model_id": "meta-muse-ember",
                "answer": "full answer",
                "latency_ms": 7,
                "token_usage": {"prompt": 1, "completion": 10, "total": 11},
                "status": "success",
                "error": None,
                "attempt": 1,
                "finish_reason": "stop",
                "http_status": 200,
                "request_id": "or-req-3",
                "base_url": "https://openrouter.ai/api/v1",
                "reasoning_effort": None,
            }

        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            with patch.object(rm, "run_one_provider", side_effect=fake_provider):
                rc = rm.main([
                    "--benchmark", str(bench), "--out-dir", str(out),
                    "--provider", "openrouter", "--model", "meta-muse-ember",
                    "--max-output-tokens", "8192", "--retry-failed",
                    "--budget-usd", "1", "--price-input-per-1m", "0", "--price-output-per-1m", "0",
                    "--limit", "1", "--max-retries", "1", "--sleep", "0",
                ])

        self.assertEqual(rc, 0)
        answers = [json.loads(l) for l in (out / "answers.jsonl").read_text().splitlines()]
        self.assertEqual(len(answers), 1)
        self.assertEqual(answers[0]["status"], "success")


class GenerationConfigTests(unittest.TestCase):
    def test_upstream_provider_mismatch_detected(self):
        saved = {"provider": "openrouter", "model": "m", "temperature": 0.0,
                 "max_output_tokens": 8192, "reasoning_effort": None, "base_url": None,
                 "openrouter_upstream_provider": "meta"}
        current = dict(saved, openrouter_upstream_provider="google")
        mismatches = rm.generation_config_mismatches(saved, current, "openrouter")
        self.assertTrue(any("openrouter_upstream_provider" in m for m in mismatches))
