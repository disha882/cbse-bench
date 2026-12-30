import json
import io
from contextlib import redirect_stdout
from collections import Counter
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import aggregate_production_v6 as agg
import auto_marker as marker
import production_v6 as prod
import run_production_evaluation as launcher


class ProductionV6(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = prod.recovery()
        cls.index = prod.primary_index(cls.plan)
        cls.ids, cls.schemes, cls.hashes = prod.dataset("scored")

    def test_isolation(self):
        expanded, _, _ = prod.dataset("expanded")
        held, _, hashes = prod.dataset("heldout")
        self.assertEqual((len(self.ids), len(expanded), len(held)), (487, 1670, 330))
        self.assertTrue(set(self.ids) <= set(expanded))
        self.assertTrue(set(expanded).isdisjoint(held))
        historical = [r for r in self.plan if r["heldout"]]
        self.assertEqual(len(historical), 35)
        self.assertTrue(all(r["question_id"] in held for r in historical))
        self.assertFalse(any(r["heldout"] for r in self.index.values()))
        with self.assertRaises(ValueError):
            prod.production_ids("heldout", "dummy", True, hashes, {})
        with self.assertRaises(ValueError):
            prod.production_ids("scored", "dummy", False, hashes, {})
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "scores.jsonl"
            path.write_text(json.dumps(dict(question_id=held[0])))
            with self.assertRaises(ValueError):
                agg.scores(path, self.ids)

    @patch.object(prod, "scores", return_value={})
    def test_queue(self, _scores):
        queued = prod.queue(self.index)
        self.assertEqual(Counter(k for k, q in queued), Counter({k: 3 for k, _ in launcher.MODELS[:5]}))
        self.assertEqual(len({(r["model"], r["question_id"], r["provenance"]["answer_sha256"])
                              for r in queued.values()}), 15)
        for key, path in launcher.MODELS[:5]:
            wanted = {q for k, q in queued if k == key}
            or_overlay_ids = set(prod.load_or_recovery_overlay(
                "scored", set(self.ids), self.schemes, self.hashes, self.index, [key]
            ).get(key, {}))
            selected = agg.selected_answers(prod.ROOT / path, wanted | or_overlay_ids)
            answers = {q: r for q, (r,) in selected.items()}
            wanted = wanted - or_overlay_ids
            self.assertEqual(set(prod.production_ids("scored", key, True, self.hashes, answers)), wanted)
            if wanted:
                answers[next(iter(wanted))]["answer"] = "changed"
                with self.assertRaises(ValueError):
                    prod.production_ids("scored", key, True, self.hashes, answers)

    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as d, patch.object(prod, "OUTPUT", Path(d)), patch.object(
                prod, "GRADES", Path(d) / "empty"):
            report = agg.aggregate("scored")
            out = Path(d) / "scored"
            decisions = json.loads((out / "batch_decisions.json").read_bytes())
            self.assertEqual(len(decisions), 115)
            self.assertEqual(Counter(x["result"] for x in decisions.values()),
                             {"verified": 113, "incomplete_batch": 2})
            excluded = json.loads((out / "excluded.json").read_bytes())
            blocked = {e["audit_row"] for e in excluded}
            or_overlay_rows = set()
            for m, _ in launcher.MODELS:
                for q in prod.load_or_recovery_overlay(
                        "scored", set(self.ids), self.schemes, self.hashes, self.index, [m]
                ).get(m, {}):
                    or_overlay_rows.add((m, q))
            for r in self.index.values():
                if (decisions.get(str(r["audit_row"]), {}).get("result") != "verified"
                        and (prod.model_key(r), r["question_id"]) not in or_overlay_rows):
                    self.assertIn(r["audit_row"], blocked)
            self.assertEqual(sum(r["processed"]-r["valid"] for r in report.values()), len(excluded))
            self.assertTrue(all(r["eligible"] == 487 for r in report.values()))
            heldout_report = agg.aggregate("heldout")
            self.assertEqual(sum(x["processed"] for x in heldout_report.values()), 754)
            self.assertEqual(sum(x["valid"] for x in heldout_report.values()), 754)
            self.assertFalse((Path(d) / "heldout/queue.json").exists())

    def test_provenance_and_exclusions(self):
        (key, qid), rec = next(iter(prod.queue(self.index).items()))
        scheme = self.schemes[qid]
        cfg = dict(judge_provider="nvidia", judge_model=prod.JUDGE, schema=marker.JUDGE_SCHEMA_VERSION,
                   temperature=0, batch_size=5, max_output_tokens=8192)
        stamp = prod.provenance("scored", key, self.hashes, scheme, {"answer": "fixture"}, cfg,
                                marker.SCORING_ENGINE_VERSION, marker.PROMPT_VERSION)
        rec = dict(rec, provenance=dict(rec["provenance"], answer_sha256=stamp["answer_sha256"]))
        g = dict(question_id=qid, evaluated_model_id=rec["model"], max_marks=scheme["marks"],
                 review_status="ok", awarded_marks=1, counts_toward_performance=True,
                 judge_model_id=prod.JUDGE, judge_schema_version=marker.JUDGE_SCHEMA_VERSION,
                 judge_prompt_version=marker.PROMPT_VERSION, scoring_engine_version=marker.SCORING_ENGINE_VERSION,
                 production=stamp, alternative_status="attempted_correctly", attempted_alternative="a",
                 alternative_answer_order=["a"], alternative_evidence={"a": [{"quote": "fixture"}]})
        def accepts(row):
            return agg.current_allowed(row, scheme, "scored", key, self.hashes, rec)
        self.assertTrue(accepts(g))
        for field in ("dataset_sha256", "rubric_sha256", "answer_sha256", "phase", "judge_config_sha256"):
            self.assertFalse(accepts(dict(g, production=dict(stamp, **{field: "bad"}))))
        for change in (dict(review_status="manual_review"), dict(awarded_marks=float("nan")),
                       dict(alternative_status="ambiguous"), dict(mock=True), dict(provisional_marks=1)):
            self.assertFalse(accepts(dict(g, **change)))
        historical = dict(rec, provenance=dict(rec["provenance"], grade_sha256=prod.digest(g)))
        self.assertFalse(agg.legacy_allowed(g, historical, {}, scheme, scheme))
        self.assertEqual(agg.coverage(4, 3, [g])["valid_pct"], 25)
        self.assertEqual(agg.coverage(4, 3, [g])["processed_pct"], 75)

    def test_saved_grades_partition_and_resume(self):
        key = "gemini-3.5-flash-lite"
        targets = {q: r for (m, q), r in prod.queue(self.index).items() if m == key}
        qid = next(iter(targets))
        row = targets[qid]
        config = dict(judge_provider="nvidia", judge_model=prod.JUDGE, temperature=0,
                      schema=marker.JUDGE_SCHEMA_VERSION, batch_size=5, max_output_tokens=8192)
        stamp = prod.provenance("scored", key, self.hashes, self.schemes[qid], None,
                                config, marker.SCORING_ENGINE_VERSION, marker.PROMPT_VERSION)
        stamp["answer_sha256"] = row["provenance"]["answer_sha256"]
        accepted = dict(question_id=qid, evaluated_model_id=row["model"], production=stamp,
                        max_marks=self.schemes[qid]["marks"], awarded_marks=5, review_status="ok",
                        counts_toward_performance=True, judge_model_id=prod.JUDGE,
                        scoring_engine_version=marker.SCORING_ENGINE_VERSION,
                        judge_prompt_version=marker.PROMPT_VERSION, judge_schema_version=marker.JUDGE_SCHEMA_VERSION,
                        alternative_status="attempted_correctly", attempted_alternative="a",
                        alternative_answer_order=["a"], alternative_evidence={"a": [{"quote": "fixture"}]})
        grades = {q: dict(question_id=q, review_status="manual_review",
                          counts_toward_performance=True) for q in targets}
        grades[qid] = accepted
        with patch.object(prod, "scores", return_value=grades), patch.object(
                launcher.subprocess, "run", side_effect=AssertionError("unexpected judge launch")):
            state = prod.queue_state(self.index, self.ids, self.schemes, self.hashes, key)
            self.assertEqual(set(state["reused"]), {(key, qid)})
            self.assertEqual(len(state["blocked"]), 2)
            self.assertFalse(state["runnable"])
            for flag in (True, False):
                ids = prod.production_ids("scored", key, flag, self.hashes, {})
                self.assertTrue(set(ids).isdisjoint(targets))
            for flags in ([], ["--workload-report"]):
                output = io.StringIO()
                with patch("sys.argv", ["launcher", "--queue-only", "--model", key, *flags]), redirect_stdout(output):
                    self.assertEqual(launcher.main(), 0)
                self.assertIn("2 queued, 2 blocked, 0 runnable, 1 reused", output.getvalue())
            accepted["production"]["answer_sha256"] = "bad"
            state = prod.queue_state(self.index, self.ids, self.schemes, self.hashes, key)
            self.assertEqual(len(state["blocked"]), 3)
            self.assertFalse(state["runnable"])

    def test_report_only_never_launches(self):
        with patch.object(launcher.subprocess, "run", side_effect=AssertionError), patch(
                "sys.argv", ["launcher", "--queue-only", "--workload-report"]):
            self.assertEqual(launcher.main(), 0)

    def test_launcher_forwards_batch_size_and_request_timeout(self):
        hashes = {"benchmark.jsonl": "benchmark-hash", "marking_schemes.jsonl": "scheme-hash"}
        cases = [([], "5", "300"), (["--batch-size", "1", "--request-timeout", "720"], "1", "720")]
        for flags, batch_size, timeout in cases:
            with patch.object(launcher, "verify_production_inputs", return_value=hashes), patch.object(
                    launcher.subprocess, "run") as stub, patch.object(
                    launcher, "run_manifest_stopped_reason", return_value=None), patch(
                    "sys.argv", ["launcher", "--model", "gpt-oss-20b", *flags]):
                stub.return_value.returncode = 0
                self.assertEqual(launcher.main(), 0)
            cmd = stub.call_args.args[0]
            self.assertEqual(cmd[cmd.index("--batch-size") + 1], batch_size)
            self.assertEqual(cmd[cmd.index("--request-timeout") + 1], timeout)
            for flag in ("--zero-budget", "--confirm-free-tier", "--resume", "--track-usage-only"):
                self.assertIn(flag, cmd)
            self.assertEqual(cmd[cmd.index("--out-dir") + 1],
                             str((prod.GRADES / "scored" / "gpt-oss-20b").relative_to(launcher.ROOT)))

    @patch.object(prod, "scores", return_value={})
    def test_launcher_arguments_without_execution(self, _scores):
        for flag, phase in [("--queue-only", "scored"), ("--expanded", "expanded"),
                            ("--heldout", "heldout")]:
            with patch.object(launcher.subprocess, "run") as stub, patch(
                    "sys.argv", ["launcher", flag, "--model", "gpt-oss-20b"]), patch.object(
                    launcher, "run_manifest_stopped_reason", return_value=None):
                stub.return_value.returncode = 0
                self.assertEqual(launcher.main(), 0)
                cmd = stub.call_args.args[0]
                self.assertEqual(cmd[cmd.index("--production-phase")+1], phase)
                self.assertEqual("--allow-heldout" in cmd, phase == "heldout")
                self.assertEqual("--queue-only" in cmd, phase == "scored")
                self.assertIn("--resume", cmd)
                self.assertEqual(prod.ROOT / cmd[cmd.index("--out-dir")+1],
                                 prod.GRADES / phase / "gpt-oss-20b")
                self.assertEqual(prod.ROOT / cmd[cmd.index("--marking-schemes")+1],
                                 prod.RELEASE / prod.SPLITS[phase] / "marking_schemes.jsonl")
