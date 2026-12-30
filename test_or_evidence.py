import json
import unittest
from unittest.mock import patch

import auto_marker as marker
from test_marking_v6 import FULL, PARAGRAPH, ROOT


with (ROOT / "v6_full2000/marking_schemes.jsonl").open(encoding="utf8") as stream:
    MATH = next(json.loads(line) for line in stream if '"2023-maths-s2-q38"' in line)


def evaluations(row, quotes, credit):
    result = []
    for it in marker.build_items(row):
        ch = it["choice"]
        marks = it["marks"] if ch in credit else 0
        if marks and it.get("label") == "Content":
            marks = 1
        result.append(dict(item=it["item"], attempted=ch in quotes if ch else None,
                           evidence=quotes.get(ch), awarded=marks > 0, awarded_marks=marks))
    return result[::-1]


class AlternativeTests(unittest.TestCase):
    def grade(self, row, answer, rows):
        qid = row["id"]
        question = dict(id=qid, question="Question", marks=row["marks"], type=row["type"])
        candidate = dict(question_id=qid, model_id="fixture", status="success", answer=answer)
        single = json.dumps(dict(evaluations=rows))
        batch = json.dumps(dict(results=[dict(question_id="CASE_1", evaluations=rows)]))
        kwargs = dict(judge_model="fixture", mock=False, max_retries=1)
        with patch.object(marker, "call_judge", side_effect=[(single, {}), (batch, {})]) as judge:
            one = marker.score_question(question, row, candidate, **kwargs)
            many, = marker.score_batch([question], {qid: row}, {qid: candidate}, **kwargs)
        for call in judge.call_args_list:
            self.assertIn(marker._ATTEMPT_GUIDANCE, call.args[0])
            self.assertIn(marker._EVALUATION_FORMAT, call.args[0])
        for key in ("awarded_marks", "review_status", "counts_toward_performance",
                    "alternative_status", "alternative_scores", "alternative_evidence",
                    "alternative_answer_order", "provisional_marks", "rubric_evaluation",
                    "per_step_evaluation"):
            self.assertEqual(one.get(key), many.get(key), key)
        return one

    def test_zero_and_absent(self):
        row = FULL[PARAGRAPH]
        for quotes, status in [({}, "unattempted"), ({"a": "A: wrong"}, "attempted_incorrectly")]:
            r = self.grade(row, "A: wrong" if quotes else "Skipped", evaluations(row, quotes, []))
            self.assertEqual(r["alternative_status"], status)
            self.assertEqual(r["awarded_marks"], 0)
            self.assertEqual(r["review_status"], "ok")

    def test_both_orders_and_compulsory(self):
        quotes = {"a": "A: 0.99", "b": "B: 0.45"}
        for order in ("ab", "ba"):
            answer = "0.08 " + " then ".join(quotes[c] for c in order) + " 0.25"
            r = self.grade(MATH, answer, evaluations(MATH, quotes, ["", "b"]))
            self.assertEqual(r["alternative_answer_order"], list(order))
            self.assertEqual(r["alternative_scores"], {"a": 0, "b": 2})
            self.assertEqual(r["alternative_status"], "both_attempted")
            self.assertIsNone(r["attempted_alternative"])
            self.assertIsNone(r["awarded_marks"])
            self.assertEqual(r["provisional_marks"], 2)
            self.assertEqual(r["review_status"], "manual_review")
            self.assertFalse(r["counts_toward_performance"])
            self.assertIn("30/2/1", r["alternative_rule"]["source"])
            self.assertEqual(sum(x["awarded_marks"] for x in r["per_step_evaluation"]), 2)
            for ch in order:
                span, = r["alternative_evidence"][ch]
                self.assertEqual(answer[span["start"]:span["end"]], quotes[ch])

    def test_compulsory_and_single_attempt(self):
        for credit, marks in [([""], 2), (["", "a"], 4)]:
            rows = evaluations(MATH, {"a": "A: 0.74"}, credit)
            r = self.grade(MATH, "0.08 A: 0.74 0.25", rows)
            self.assertEqual(r["awarded_marks"], marks)
            self.assertEqual(r["shared_compulsory_parts"], [0, 5])

    def test_two_wrong_attempts_preserve_compulsory(self):
        rows = evaluations(MATH, {"a": "A: 0.9", "b": "B: 0.6"}, [""])
        r = self.grade(MATH, "0.08 A: 0.9 B: 0.6 0.25", rows)
        self.assertEqual(r["alternative_scores"], {"a": 0, "b": 0})
        self.assertEqual(r["provisional_marks"], 2)
        self.assertIsNone(r["awarded_marks"])
        self.assertFalse(r["counts_toward_performance"])

    def test_short_answer_batch_parity(self):
        for number, n in [(8, 4), (9, 2)]:
            row = FULL[f"2023-english-s4-q{number}"]
            items = marker.build_items(row)
            rows = evaluations(row, {}, [""])
            for ev in rows:
                if items[ev["item"]].get("label") == "Expression":
                    ev["awarded_marks"] = 0.5
            r = self.grade(row, "Short responses", rows)
            self.assertEqual(r["awarded_marks"], 1.5 * n)
            self.assertEqual(sum(x["awarded_marks"] for x in r["rubric_evaluation"]), 1.5 * n)

    def test_partial_and_both_scored(self):
        row = FULL[PARAGRAPH]
        r = self.grade(row, "B: AI risks", evaluations(row, {"b": "AI risks"}, ["b"]))
        self.assertEqual(r["awarded_marks"], 4)
        self.assertEqual(r["alternative_status"], "attempted_correctly")
        self.assertEqual(r["attempted_alternative"], "b")
        rows = evaluations(row, {"a": "online courses", "b": "AI risks"}, ["a", "b"])
        r = self.grade(row, "AI risks and online courses", rows)
        self.assertEqual(r["alternative_scores"], {"a": 4, "b": 4})
        self.assertEqual(r["provisional_marks"], 0)
        self.assertEqual(sum(x["awarded_marks"] for x in r["rubric_evaluation"]), 0)

    def test_uncertain(self):
        row = FULL[PARAGRAPH]
        for quote in (None, "fabricated", "repeated", "A", "historical"):
            rows = evaluations(row, {"a": quote}, ["a"])
            if quote == "historical":
                for e in rows:
                    del e["attempted"], e["evidence"]
            r = self.grade(row, "A repeated repeated", rows)
            self.assertEqual(r["alternative_status"], "ambiguous")
            self.assertFalse(r["counts_toward_performance"])
            self.assertIsNone(r["awarded_marks"])
            self.assertEqual(r["alternative_answer_order"], [])
        rows = evaluations(row, {"a": "B: unrelated"}, ["a"])
        self.assertEqual(self.grade(row, "B: unrelated", rows)["alternative_status"], "ambiguous")
        rows = evaluations(row, {"a": "same", "b": "same"}, [])
        self.assertEqual(self.grade(row, "same", rows)["alternative_status"], "ambiguous")

    def test_contradictions(self):
        items = marker.build_items(MATH)
        for change in [dict(attempted=False, awarded=True, awarded_marks=1),
                       dict(attempted=False, evidence="wrong"), dict(attempted=True)]:
            rows = evaluations(MATH, {}, [])
            next(e for e in rows if e["item"] == 1).update(change)
            with self.assertRaises(ValueError):
                marker.parse_judge_response(json.dumps(dict(evaluations=rows)), items)
            with self.assertRaises(ValueError):
                marker.parse_batch_judge_response(json.dumps(dict(results=[
                    dict(question_id="q", evaluations=rows)])), ["q"], {"q": items})
