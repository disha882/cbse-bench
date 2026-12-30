from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

import teacher_validation as tv


def _scheme(qid, marks=2, subject="maths", qtype="short", year=2024):
    return {"id": qid, "marks": marks}


def _bench(qid, subject="maths", qtype="short", year=2024, marks=2, question="Q?"):
    return {"id": qid, "subject": subject, "type": qtype, "year": year, "marks": marks, "question": question}


def _mark(qid, marks=2):
    return {"id": qid, "marks": marks, "has_figure": False, "marking_scheme": [{"part": "", "choice": "", "step": "step", "marks": marks}], "rules": [{"part": "", "choice": "", "any_n": None, "cap": marks}]}


def _answer(qid, status="success", mock=False, answer="ans", model="m"):
    return {"question_id": qid, "model_id": model, "answer": answer, "status": status, "mock": mock}


class SamplingTests(unittest.TestCase):
    def _pool(self):
        bench_by = {}
        mark_by = {}
        answers = []
        # 3 subjects, a few types
        for i in range(20):
            subj = ["maths", "science", "english"][i % 3]
            qtype = ["mcq", "short", "long"][i % 3]
            qid = f"q{i}"
            bench_by[qid] = _bench(qid, subject=subj, qtype=qtype, year=2024 + (i % 3), marks=1 + (i % 4))
            mark_by[qid] = _mark(qid, marks=1 + (i % 4))
            answers.append(_answer(qid))
        bench_list = list(bench_by.values())
        mark_list = list(mark_by.values())
        # write temp files
        td = tempfile.TemporaryDirectory()
        self._td = td
        d = Path(td.name)
        bench_path = d / "bench.jsonl"
        mark_path = d / "mark.jsonl"
        ans_path = d / "ans.jsonl"
        bench_path.write_text("\n".join(json.dumps(r) for r in bench_list) + "\n", encoding="utf-8")
        mark_path.write_text("\n".join(json.dumps(r) for r in mark_list) + "\n", encoding="utf-8")
        ans_path.write_text("\n".join(json.dumps(r) for r in answers) + "\n", encoding="utf-8")
        return bench_path, mark_path, ans_path, bench_by, mark_by

    def test_reproducible_sampling(self):
        bench_path, mark_path, ans_path, bench_by, mark_by = self._pool()
        bench_rows = tv.load_benchmark(bench_path)
        mark_rows = tv.load_marking_schemes(mark_path)
        answers = tv.load_answers(ans_path)
        bbi = tv.index_by_id(bench_rows, "id")
        mbi = tv.index_by_id(mark_rows, "id")
        pool = tv.eligible_candidates(answers, bbi, mbi)
        s1 = tv.select_sample(pool, 8, seed=42)
        s2 = tv.select_sample(pool, 8, seed=42)
        self.assertEqual([x["question_id"] for x in s1], [x["question_id"] for x in s2])
        # different seed may differ (not strictly required)
        self._td.cleanup()

    def test_mock_exclusion(self):
        rows = [_answer("q1", mock=False), _answer("q2", mock=True), _answer("q3", status="error")]
        bench_by = {"q1": _bench("q1"), "q2": _bench("q2"), "q3": _bench("q3")}
        mark_by = {"q1": _mark("q1"), "q2": _mark("q2"), "q3": _mark("q3")}
        pool = tv.eligible_candidates(rows, bench_by, mark_by)
        self.assertEqual([x["question_id"] for x in pool], ["q1"])

    def test_duplicate_question_ids(self):
        rows = [_answer("q1"), _answer("q1")]
        bench_by = {"q1": _bench("q1")}
        mark_by = {"q1": _mark("q1")}
        with self.assertRaises(ValueError):
            tv.eligible_candidates(rows, bench_by, mark_by)


class MetricTests(unittest.TestCase):
    def test_metric_calculations(self):
        items = [
            {"question_id": "a", "subject": "maths", "type": "short", "teacher_marks": 2.0, "auto_marks": 2.0, "max_marks": 2},
            {"question_id": "b", "subject": "maths", "type": "short", "teacher_marks": 1.0, "auto_marks": 2.0, "max_marks": 2},
            {"question_id": "c", "subject": "science", "type": "mcq", "teacher_marks": 1.0, "auto_marks": 1.0, "max_marks": 1},
        ]
        m = tv.calculate_metrics(items)
        self.assertEqual(m["n_compared"], 3)
        self.assertAlmostEqual(m["overall"]["mae"], round((0 + 1 + 0) / 3, 4))
        self.assertEqual(m["overall"]["exact_agreement_pct"], round(100 * 2 / 3, 2))
        self.assertEqual(m["overall"]["within_one_pct"], 100.0)

    def test_missing_teacher_marks(self):
        items = [
            {"question_id": "a", "subject": "maths", "type": "short", "teacher_marks": None, "auto_marks": 2.0, "max_marks": 2},
            {"question_id": "b", "subject": "maths", "type": "short", "teacher_marks": 1.0, "auto_marks": 1.0, "max_marks": 2},
        ]
        m = tv.calculate_metrics(items)
        self.assertEqual(m["n_graded_teacher"], 1)
        self.assertEqual(m["n_compared"], 1)

    def test_invalid_marks_exceeding_max(self):
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        csv_path = d / "marks.csv"
        with open(csv_path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["question_id", "teacher_marks", "max_marks"])
            w.writerow(["q1", "5", "2"])
        with self.assertRaises(ValueError):
            tv.import_teacher_marks(csv_path)
        td.cleanup()


class LeakageTests(unittest.TestCase):
    def test_no_ai_score_leakage_in_review_csv(self):
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        bench_path = d / "bench.jsonl"
        mark_path = d / "mark.jsonl"
        ans_path = d / "ans.jsonl"
        bench_path.write_text(json.dumps(_bench("q1")) + "\n", encoding="utf-8")
        mark_path.write_text(json.dumps(_mark("q1")) + "\n", encoding="utf-8")
        ans_path.write_text(json.dumps(_answer("q1")) + "\n", encoding="utf-8")
        scores_path = d / "scores.jsonl"
        scores_path.write_text(json.dumps({"question_id": "q1", "awarded_marks": 1.5, "evaluated_model_id": "gemini-x", "judge_model_id": "judge-y", "review_status": "ok"}) + "\n", encoding="utf-8")
        out_dir = d / "review"
        tv.prepare_review(
            benchmark_path=bench_path,
            marking_path=mark_path,
            answers_path=ans_path,
            out_dir=out_dir,
            sample_size=10,
            seed=1,
            scores_path=scores_path,
            force=True,
        )
        # read csv header + content
        csv_text = (out_dir / "teacher_review.csv").read_text(encoding="utf-8")
        self.assertNotIn("awarded_marks", csv_text)
        self.assertNotIn("gemini", csv_text)
        self.assertNotIn("judge", csv_text)
        self.assertNotIn("review_status", csv_text)
        self.assertNotIn("1.5", csv_text)
        # key file (hidden) may contain them
        key_text = (out_dir / "validation_key.json").read_text(encoding="utf-8")
        self.assertIn("auto_marker_awarded_marks", key_text)
        td.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)


class NewImprovementTests(unittest.TestCase):
    def test_duplicate_review_ids_rejected(self):
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        csv_path = d / "m.csv"
        with open(csv_path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["question_id", "review_id", "teacher_marks", "max_marks"])
            w.writerow(["q1", "R1", "1", "2"])
            w.writerow(["q2", "R1", "1", "2"])
        maxm = {"q1": 2.0, "q2": 2.0}
        with self.assertRaises(ValueError):
            tv.import_teacher_marks(csv_path, max_marks_by_id=maxm, valid_question_ids={"q1", "q2"}, valid_review_ids={"R1", "R2"})
        td.cleanup()

    def test_unknown_and_mismatched_ids_rejected(self):
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        csv_path = d / "m.csv"
        with open(csv_path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["question_id", "review_id", "teacher_marks", "max_marks"])
            w.writerow(["qX", "R1", "1", "2"])
            w.writerow(["q1", "R9", "1", "2"])
        maxm = {"q1": 2.0}
        with self.assertRaises(ValueError):
            tv.import_teacher_marks(csv_path, max_marks_by_id=maxm, valid_question_ids={"q1"}, valid_review_ids={"R1"}, expected_review_id_by_question={"q1": "R1"})
        td.cleanup()

    def test_auto_score_exclusion(self):
        items = [
            {"question_id": "a", "subject": "maths", "type": "short", "teacher_marks": 1.0, "auto_marks": None, "max_marks": 2, "auto_exclusion_reason": "manual_review"},
            {"question_id": "b", "subject": "maths", "type": "short", "teacher_marks": 1.0, "auto_marks": 1.0, "max_marks": 2, "auto_exclusion_reason": None},
        ]
        m = tv.calculate_metrics(items)
        self.assertEqual(m["n_auto_excluded"], 1)
        self.assertEqual(m["auto_exclusion_reasons"], {"manual_review": 1})
        self.assertEqual(m["n_compared"], 1)

    def test_one_mark_exact_agreement(self):
        items = [
            {"question_id": "a", "subject": "maths", "type": "mcq", "teacher_marks": 1.0, "auto_marks": 1.0, "max_marks": 1, "auto_exclusion_reason": None},
            {"question_id": "b", "subject": "maths", "type": "mcq", "teacher_marks": 0.0, "auto_marks": 1.0, "max_marks": 1, "auto_exclusion_reason": None},
        ]
        m = tv.calculate_metrics(items)
        self.assertEqual(m["one_mark_questions"]["n"], 2)
        self.assertEqual(m["one_mark_questions"]["exact_agreement_pct"], 50.0)

    def test_input_hashes_and_sample_ids(self):
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        bench_path = d / "bench.jsonl"
        mark_path = d / "mark.jsonl"
        ans_path = d / "ans.jsonl"
        bench_path.write_text(json.dumps(_bench("q1")) + "\n", encoding="utf-8")
        mark_path.write_text(json.dumps(_mark("q1")) + "\n", encoding="utf-8")
        ans_path.write_text(json.dumps(_answer("q1")) + "\n", encoding="utf-8")
        out_dir = d / "review"
        tv.prepare_review(benchmark_path=bench_path, marking_path=mark_path, answers_path=ans_path, out_dir=out_dir, sample_size=10, seed=1, force=True)
        summary = json.loads((out_dir / "sample_summary.json").read_text(encoding="utf-8"))
        self.assertIn("input_hashes", summary)
        self.assertIn("sample_question_ids", summary)
        self.assertEqual(summary["sample_question_ids"], ["q1"])
        td.cleanup()

    def test_html_exists_and_no_ai_leak(self):
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        bench_path = d / "bench.jsonl"
        mark_path = d / "mark.jsonl"
        ans_path = d / "ans.jsonl"
        bench_path.write_text(json.dumps(_bench("q1")) + "\n", encoding="utf-8")
        mark_path.write_text(json.dumps(_mark("q1")) + "\n", encoding="utf-8")
        ans_path.write_text(json.dumps(_answer("q1")) + "\n", encoding="utf-8")
        out_dir = d / "review"
        tv.prepare_review(benchmark_path=bench_path, marking_path=mark_path, answers_path=ans_path, out_dir=out_dir, sample_size=10, seed=1, force=True)
        html = (out_dir / "teacher_review.html").read_text(encoding="utf-8")
        self.assertIn("Previous", html)
        self.assertIn("Next", html)
        self.assertIn("Export CSV", html)
        self.assertNotIn("awarded_marks", html)
        td.cleanup()

    def test_marking_rules_in_csv(self):
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        bench_path = d / "bench.jsonl"
        mark_path = d / "mark.jsonl"
        ans_path = d / "ans.jsonl"
        bench_path.write_text(json.dumps(_bench("q1")) + "\n", encoding="utf-8")
        mark_path.write_text(json.dumps(_mark("q1")) + "\n", encoding="utf-8")
        ans_path.write_text(json.dumps(_answer("q1")) + "\n", encoding="utf-8")
        out_dir = d / "review"
        tv.prepare_review(benchmark_path=bench_path, marking_path=mark_path, answers_path=ans_path, out_dir=out_dir, sample_size=10, seed=1, force=True)
        csv_text = (out_dir / "teacher_review.csv").read_text(encoding="utf-8")
        self.assertIn("Maximum marks", csv_text)
        td.cleanup()

    def test_score_identity_ok(self):
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        bench_path = d / "bench.jsonl"
        mark_path = d / "mark.jsonl"
        ans_path = d / "ans.jsonl"
        bench_path.write_text(json.dumps(_bench("q1")) + "\n", encoding="utf-8")
        mark_path.write_text(json.dumps(_mark("q1")) + "\n", encoding="utf-8")
        ans_path.write_text(json.dumps(_answer("q1", model="m1")) + "\n", encoding="utf-8")
        scores_path = d / "scores.jsonl"
        scores_path.write_text(json.dumps({"question_id": "q1", "awarded_marks": 1.0, "evaluated_model_id": "m1", "judge_model_id": "j", "review_status": "ok", "judge_prompt_version": "auto_marker_v3"}) + "\n", encoding="utf-8")
        out_dir = d / "review"
        tv.prepare_review(benchmark_path=bench_path, marking_path=mark_path, answers_path=ans_path, scores_path=scores_path, out_dir=out_dir, sample_size=10, seed=1, force=True)
        key = json.loads((out_dir / "validation_key.json").read_text(encoding="utf-8"))
        self.assertTrue(key[0]["score_identity_ok"])
        td.cleanup()

    def test_coverage_limitations_reported(self):
        # sampling over tiny pool may miss types; summary should include coverage_limitations
        import tempfile
        from pathlib import Path
        td = tempfile.TemporaryDirectory()
        d = Path(td.name)
        # only one subject/type
        bench_path = d / "bench.jsonl"
        mark_path = d / "mark.jsonl"
        ans_path = d / "ans.jsonl"
        bench_path.write_text(json.dumps(_bench("q1", subject="maths", qtype="mcq", year=2024, marks=1)) + "\n", encoding="utf-8")
        mark_path.write_text(json.dumps(_mark("q1", marks=1)) + "\n", encoding="utf-8")
        ans_path.write_text(json.dumps(_answer("q1")) + "\n", encoding="utf-8")
        out_dir = d / "review"
        tv.prepare_review(benchmark_path=bench_path, marking_path=mark_path, answers_path=ans_path, out_dir=out_dir, sample_size=10, seed=1, force=True)
        summary = json.loads((out_dir / "sample_summary.json").read_text(encoding="utf-8"))
        self.assertIn("coverage_limitations", summary)
        td.cleanup()
