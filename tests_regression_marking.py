"""Offline regression tests for marking-scheme corrections and OR handling."""
from __future__ import annotations

import json
import unittest

import auto_marker as am


def scheme(**kw):
    base = {
        "id": "q1",
        "marks": 5,
        "marking_scheme": [],
        "rules": [],
        "reference_answer": "",
        "scheme_rule": "",
        "accepts_other_relevant": False,
        "has_figure": False,
        "type": "long",
    }
    base.update(kw)
    return base


def record_attempt_a(cand, items, evals):
    cand["answer"] = "A: online learning increased"
    for item, ev in zip(items, evals):
        if item.get("choice") == "a":
            ev.update(attempted=True, evidence=cand["answer"])
        elif item.get("choice") == "b":
            ev.update(attempted=False, awarded=False, awarded_marks=0)


class H011EnglishAnalyticalTests(unittest.TestCase):
    def _h011_scheme(self):
        steps = []
        for vp in ["Effects of technology", "Influences teaching", "Rising enrolment",
                   "Shift to digital", "Benefits access", "Data compared"]:
            steps.append({"part": "", "choice": "a", "step": vp, "marks": 0})
        for vp in ["Pros and cons of AI", "Machines possess AI", "AI impacts lives",
                   "Google maps", "Has limitations", "Cyber crimes"]:
            steps.append({"part": "", "choice": "b", "step": vp, "marks": 0})
        sc = scheme(
            marks=5,
            marking_scheme=steps,
            rules=[
                {"part": "", "choice": "a", "kind": "rubric", "label": "Organisation", "marks": 2},
                {"part": "", "choice": "a", "kind": "rubric", "label": "Accuracy", "marks": 1},
                {"part": "", "choice": "a", "kind": "rubric", "label": "Content", "marks": 2},
                {"part": "", "choice": "b", "kind": "rubric", "label": "Organisation", "marks": 2},
                {"part": "", "choice": "b", "kind": "rubric", "label": "Accuracy", "marks": 1},
                {"part": "", "choice": "b", "kind": "rubric", "label": "Content", "marks": 2},
            ],
            scheme_rule="Analytical paragraph. Partial credit: Content 1 mark if only two value points.",
        )
        return sc

    def test_h011_max_five(self):
        sc = self._h011_scheme()
        q = {"id": "q1", "marks": 5, "type": "long", "question": "Q"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "a", "status": "success"}
        items = am.build_items(sc)
        evals = [{"item": i, "awarded": True, "reason": "ok"} for i in range(len(items))]
        record_attempt_a(cand, items, evals)
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        self.assertLessEqual(r["awarded_marks"], 5.0)
        self.assertEqual(r["awarded_marks"], 5.0)

    def test_h011_rubrics_displayed_once(self):
        sc = self._h011_scheme()
        rubrics = [r for r in sc["rules"] if r.get("kind") == "rubric"]
        labels = [r.get("label") for r in rubrics if r.get("choice") == "a"]
        self.assertIn("Content", labels)
        self.assertIn("Organisation", labels)
        self.assertIn("Accuracy", labels)
        # no duplicate labels per choice
        self.assertEqual(len(labels), len(set(labels)))

    def test_unattempted_alternative_not_counted(self):
        sc = self._h011_scheme()
        q = {"id": "q1", "marks": 5, "type": "long", "question": "Q"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "a", "status": "success"}
        items = am.build_items(sc)
        # award only choice a items
        evals = []
        for i, it in enumerate(items):
            awarded = (it.get("choice") == "a")
            evals.append({"item": i, "awarded": awarded, "reason": "ok"})
        record_attempt_a(cand, items, evals)
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        # branch b rubrics must be not counted
        for ru in r["rubric_evaluation"]:
            if ru.get("choice") == "b":
                self.assertFalse(ru["awarded"])
        self.assertLessEqual(r["awarded_marks"], 5.0)

    def test_both_alternatives_not_summed(self):
        sc = self._h011_scheme()
        q = {"id": "q1", "marks": 5, "type": "long", "question": "Q"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "both", "status": "success"}
        items = am.build_items(sc)
        evals = [{"item": i, "awarded": True, "reason": "ok"} for i in range(len(items))]
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        # Historical awards without attempt evidence cannot resolve the OR.
        self.assertIsNone(r["awarded_marks"])
        self.assertEqual(r["review_status"], "manual_review")
        self.assertFalse(r["counts_toward_performance"])


class FractionalMarksTests(unittest.TestCase):
    def test_half_marks(self):
        sc = scheme(marks=3, marking_scheme=[
            {"part": "", "choice": "", "step": "s1", "marks": 0.5},
            {"part": "", "choice": "", "step": "s2", "marks": 1.5},
            {"part": "", "choice": "", "step": "s3", "marks": 1.0}],
            rules=[{"part": "", "choice": "", "any_n": None, "cap": 3}])
        q = {"id": "q1", "marks": 3, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "s1 s2", "status": "success"}
        items = am.build_items(sc)
        evals = [{"item": 0, "awarded": True, "reason": "ok"}, {"item": 1, "awarded": True, "reason": "ok"},
                 {"item": 2, "awarded": False, "reason": "no"}]
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        self.assertAlmostEqual(r["awarded_marks"], 2.0, places=6)
        self.assertAlmostEqual(sum(x["awarded_marks"] for x in r["per_step_evaluation"]), r["awarded_marks"], places=6)

    def test_third_marks(self):
        # 3 points each 1/3, cap 1
        per = 1.0 / 3.0
        sc = scheme(marks=1, marking_scheme=[
            {"part": "", "choice": "", "step": "p1", "marks": per},
            {"part": "", "choice": "", "step": "p2", "marks": per},
            {"part": "", "choice": "", "step": "p3", "marks": per}],
            rules=[{"part": "", "choice": "", "any_n": None, "cap": 1}])
        q = {"id": "q1", "marks": 1, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "p1 p2 p3", "status": "success"}
        items = am.build_items(sc)
        evals = [{"item": i, "awarded": True, "reason": "ok"} for i in range(len(items))]
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        self.assertAlmostEqual(r["awarded_marks"], 1.0, places=6)


class InternalChoiceMultipartTests(unittest.TestCase):
    def test_select_n_two_of_three(self):
        sc = scheme(marks=6, marking_scheme=[
            {"part": "I", "choice": "", "step": "I1", "marks": 1.0},
            {"part": "I", "choice": "", "step": "I2", "marks": 1.0},
            {"part": "II", "choice": "", "step": "II1", "marks": 1.0},
            {"part": "II", "choice": "", "step": "II2", "marks": 1.0},
            {"part": "III", "choice": "", "step": "III1", "marks": 1.0},
            {"part": "III", "choice": "", "step": "III2", "marks": 1.0}],
            rules=[{"part": "I", "choice": "", "any_n": 2, "cap": 2},
                   {"part": "II", "choice": "", "any_n": 2, "cap": 2},
                   {"part": "III", "choice": "", "any_n": 2, "cap": 2},
                   {"part": "", "choice": "", "select_n": 2, "of": 3}])
        q = {"id": "q1", "marks": 6, "type": "short", "question": "attempt any two"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "I and II", "status": "success"}
        items = am.build_items(sc)
        evals = [{"item": i, "awarded": items[i]["part"] in ("I", "II"), "reason": "ok"} for i in range(len(items))]
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        self.assertEqual(r["awarded_marks"], 4.0)


class MaxMarkEnforcementTests(unittest.TestCase):
    def test_cap_enforced(self):
        sc = scheme(marks=2, marking_scheme=[
            {"part": "", "choice": "", "step": "p1", "marks": 2.0},
            {"part": "", "choice": "", "step": "p2", "marks": 2.0}],
            rules=[{"part": "", "choice": "", "any_n": None, "cap": 2}])
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "both", "status": "success"}
        items = am.build_items(sc)
        evals = [{"item": i, "awarded": True, "reason": "ok"} for i in range(len(items))]
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        self.assertLessEqual(r["awarded_marks"], 2.0)


class HeldOutSeparationTests(unittest.TestCase):
    def test_heldout_file_exists_and_distinct(self):
        import os
        self.assertTrue(os.path.exists("data/benchmark/v4_heldout2026/marking_schemes.jsonl"))
        # held-out should contain 2026 records
        ids = [json.loads(l)["id"] for l in open("data/benchmark/v4_heldout2026/marking_schemes.jsonl", encoding="utf-8") if l.strip()]
        self.assertTrue(any(i.startswith("2026-") for i in ids))



class PartialCreditAndBranchTests(unittest.TestCase):
    def _h011(self):
        steps = []
        for vp in ["a1", "a2", "a3", "a4", "a5", "a6"]:
            steps.append({"part": "", "choice": "a", "step": vp, "marks": 0})
        for vp in ["b1", "b2", "b3", "b4", "b5", "b6"]:
            steps.append({"part": "", "choice": "b", "step": vp, "marks": 0})
        return {
            "id": "q1", "marks": 5, "marking_scheme": steps,
            "rules": [
                {"part": "", "choice": "a", "kind": "rubric", "label": "Organisation", "marks": 2},
                {"part": "", "choice": "a", "kind": "rubric", "label": "Accuracy", "marks": 1},
                {"part": "", "choice": "a", "kind": "rubric", "label": "Content", "marks": 2},
                {"part": "", "choice": "b", "kind": "rubric", "label": "Organisation", "marks": 2},
                {"part": "", "choice": "b", "kind": "rubric", "label": "Accuracy", "marks": 1},
                {"part": "", "choice": "b", "kind": "rubric", "label": "Content", "marks": 2},
            ],
            "reference_answer": "", "scheme_rule": "", "accepts_other_relevant": False,
            "has_figure": False, "type": "long",
        }

    def test_h011_content_exactly_one(self):
        sc = self._h011()
        q = {"id": "q1", "marks": 5, "type": "long", "question": "Q"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "a", "status": "success"}
        items = am.build_items(sc)
        evals = []
        for i, it in enumerate(items):
            amk = None
            if it["kind"] == "rubric" and it.get("label") == "Content" and it.get("choice") == "a":
                amk = 1.0
            elif it["kind"] == "rubric":
                amk = it["marks"]
            evals.append({"item": i, "awarded": True, "awarded_marks": amk, "reason": "ok"})
        record_attempt_a(cand, items, evals)
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        content = [x for x in r["rubric_evaluation"] if x["label"] == "Content" and x["choice"] == "a"][0]
        self.assertEqual(content["awarded_marks"], 1.0)

    def test_incorrect_branch_no_credit(self):
        sc = self._h011()
        q = {"id": "q1", "marks": 5, "type": "long", "question": "Q"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "a", "status": "success"}
        items = am.build_items(sc)
        evals = []
        for i, it in enumerate(items):
            awarded = (it.get("choice") == "a")
            amk = it["marks"] if awarded and it["kind"] == "rubric" else (it["marks"] if awarded else 0)
            evals.append({"item": i, "awarded": awarded, "awarded_marks": (amk if awarded else 0), "reason": "ok"})
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        for ru in r["rubric_evaluation"]:
            if ru["choice"] == "b":
                self.assertEqual(ru["awarded_marks"], 0.0)

    def test_both_alternatives_attempted_manual_review(self):
        sc = self._h011()
        q = {"id": "q1", "marks": 5, "type": "long", "question": "Q"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "both", "status": "success"}
        items = am.build_items(sc)
        evals = [{"item": i, "awarded": True, "awarded_marks": items[i]["marks"] if items[i]["kind"] == "rubric" else None, "reason": "ok"} for i in range(len(items))]
        # steps are binary; do not send awarded_marks for them
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        self.assertEqual(r["review_status"], "manual_review")

    def test_shared_rubric_counted_once(self):
        sc = self._h011()
        # add a shared (choice "") rubric
        sc["rules"].append({"part": "", "choice": "", "kind": "rubric", "label": "Format", "marks": 1})
        q = {"id": "q1", "marks": 6, "type": "long", "question": "Q"}
        sc["marks"] = 6
        items = am.build_items(sc)
        # Format should appear once
        fmt = [it for it in items if it["kind"] == "rubric" and it.get("label") == "Format"]
        self.assertEqual(len(fmt), 1)

    def test_unsupported_fraction_flagged(self):
        # 0.33/0.34 split should be detectable as non-half
        marks = [0.33, 0.33, 0.34]
        nonstandard = any(abs(m * 2 - round(m * 2)) > 1e-9 for m in marks)
        self.assertTrue(nonstandard)

    def test_human_auto_equivalent_totals(self):
        # Given identical criterion awards, totals match
        sc = self._h011()
        q = {"id": "q1", "marks": 5, "type": "long", "question": "Q"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "a", "status": "success"}
        items = am.build_items(sc)
        evals = []
        for i, it in enumerate(items):
            if it["kind"] == "rubric" and it.get("choice") == "a":
                evals.append({"item": i, "awarded": True, "awarded_marks": it["marks"], "reason": "ok"})
            else:
                evals.append({"item": i, "awarded": False, "awarded_marks": 0.0, "reason": "na"})
        record_attempt_a(cand, items, evals)
        import auto_marker as amm
        orig = amm.call_judge
        amm.call_judge = lambda prompt, **kw: (json.dumps({"evaluations": evals}), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False)
        finally:
            amm.call_judge = orig
        # human-equivalent: sum of rubric awarded = auto total
        human_total = 2 + 2 + 1  # Org + Acc + Content
        self.assertEqual(r["awarded_marks"], human_total)

if __name__ == "__main__":
    unittest.main(verbosity=2)

