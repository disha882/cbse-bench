import copy
import json
import unittest

import auto_marker as marker
import or_rule_recovery as recovery


def _scheme():
    return {
        "id": "2024-science-s4-q21",
        "marks": 2.0,
        "marking_scheme": [
            {"part": "", "choice": "a", "step": "a step", "marks": 2.0},
            {"part": "", "choice": "b", "step": "b step", "marks": 2.0},
        ],
        "rules": [
            {"part": "", "choice": "a", "cap": 2.0, "kind": ""},
            {"part": "", "choice": "b", "cap": 2.0, "kind": ""},
        ],
    }


def _grade(qid="2024-science-s4-q21", attempted_order=("a", "b"), scores=(True, True), ambiguous=False):
    items = marker.build_items(_scheme())
    evals = []
    for i, (item, ok) in enumerate(zip(items, scores)):
        evals.append({
            "item": item["item"],
            "awarded": bool(ok),
            "attempted": True,
            "evidence": f"evidence for {item['choice']}",
            "reason": "ok",
        })
    grade = {
        "question_id": qid,
        "evaluated_model_id": "meta/muse-ember-1.1:free",
        "judge_model_id": "meta-muse-ember",
        "max_marks": 2.0,
        "awarded_marks": None,
        "per_step_evaluation": [],
        "rubric_evaluation": [],
        "review_status": "manual_review",
        "error_status": None,
        "counts_toward_performance": False,
        "raw_judge_response": {"evaluations": evals},
        "alternative_status": "ambiguous" if ambiguous else "both_attempted",
        "alternative_states": {"a": "attempted_correctly", "b": "attempted_correctly"},
        "alternative_review_reason": "internal_or_rule_unverified" if not ambiguous else "insufficient_attempt_evidence",
        "attempted_alternatives": list(attempted_order),
        "attempted_alternative": None,
        "alternative_answer_order": list(attempted_order),
        "alternative_evidence": {
            "a": [{"start": 0, "end": 1, "quote": "evidence for a"}],
            "b": [{"start": 2, "end": 3, "quote": "evidence for b"}],
        },
        "ambiguous_alternatives": bool(ambiguous),
        "alternative_scores": {},
        "alternative_rule": {},
    }
    return grade


class TestOrRuleRecovery(unittest.TestCase):
    def test_verified_rule_recovers(self):
        scheme = _scheme()
        grade = _grade()
        out = recovery.replay_or_grade(grade, scheme)
        self.assertIsNotNone(out)
        self.assertEqual(out["review_status"], "ok")
        self.assertTrue(out["counts_toward_performance"])
        self.assertEqual(out["awarded_marks"], 2.0)

    def test_unverified_rule_returns_none(self):
        scheme = _scheme()
        grade = _grade(qid="2024-maths-s5-q999")
        out = recovery.replay_or_grade(grade, scheme)
        self.assertIsNone(out)
        self.assertIsNone(recovery.verified_rule_for("2024-maths-s5-q999"))

    def test_insufficient_evidence_returns_none(self):
        scheme = _scheme()
        grade = _grade(ambiguous=True)
        out = recovery.replay_or_grade(grade, scheme)
        self.assertIsNone(out)

    def test_equal_scores_tie_break(self):
        scheme = _scheme()
        grade = _grade(attempted_order=("b", "a"))
        # both still score full marks, tie -> first in answer order ("b")
        out = recovery.replay_or_grade(grade, scheme)
        self.assertIsNotNone(out)
        self.assertEqual(out["attempted_alternative"], "b")
        self.assertEqual(out["awarded_marks"], 2.0)

    def test_unequal_scores_picks_higher(self):
        scheme = _scheme()
        # a attempted but unawarded, b awarded
        grade = _grade(scores=(False, True))
        out = recovery.replay_or_grade(grade, scheme)
        self.assertIsNotNone(out)
        self.assertEqual(out["attempted_alternative"], "b")
        self.assertEqual(out["awarded_marks"], 2.0)

    def test_duplicate_prevention(self):
        scheme = _scheme()
        g1 = _grade()
        g2 = copy.deepcopy(g1)
        schemes = {g1["question_id"]: scheme}
        recovered, skipped = recovery.recover_all(grades=[g1, g2], schemes=schemes)
        self.assertEqual(len(recovered), 1)
        self.assertTrue(any(s.get("reason") == "duplicate" for s in skipped) or len(skipped) >= 1)

    def test_normalize_zero_mark_formatting(self):
        evals = [{"item": 0, "awarded": True, "awarded_marks": 0.0, "attempted": True,
                  "evidence": "x", "reason": "ok"}]
        items = [{"item": 0, "marks": 1.0}]
        norm = recovery.normalize_evaluations(evals, items)
        self.assertFalse(norm[0]["awarded"])


if __name__ == "__main__":
    unittest.main()
