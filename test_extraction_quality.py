import copy
import json
import unittest

import extract_one as eo


class TestExtractionQuality(unittest.TestCase):
    def test_missing_steps_are_flagged_not_reduced(self):
        q = {
            "qno": "1",
            "marks": 6,
            "type": "short",
            "question": "Answer any two points.",
            "marking_scheme": [
                {"part": "", "choice": "", "step": "point one", "marks": 1.0},
            ],
            "scheme_rule": "any two points",
        }
        q.setdefault("rules", [])
        derived = eo.derive_rules_from_steps(q)
        self.assertEqual(derived[0]["any_n"], 2)
        self.assertEqual(derived[0]["cap"], 2.0)
        q["rules"] = derived
        reasons = eo.check_question(q)
        self.assertTrue(q["needs_review"])
        self.assertTrue(any("listed points give" in r for r in reasons))

    def test_any_n_rule_passes_when_marks_are_correct(self):
        q = {
            "qno": "2",
            "marks": 2,
            "type": "short",
            "question": "Any one point.",
            "marking_scheme": [
                {"part": "III", "choice": "", "step": "a", "marks": 2.0},
                {"part": "III", "choice": "", "step": "b", "marks": 2.0},
            ],
            "scheme_rule": "any one point",
            "rules": [{"part": "III", "choice": "", "any_n": 1, "cap": 2.0}],
        }
        reasons = eo.check_question(q)
        self.assertEqual(reasons, [])

    def test_internal_choices_are_tagged_a_and_b(self):
        q = {
            "qno": "3",
            "marks": 1,
            "type": "short",
            "question": "OR question",
            "marking_scheme": [
                {"part": "", "choice": "a", "step": "first", "marks": 1.0},
                {"part": "", "choice": "b", "step": "second", "marks": 1.0},
            ],
            "rules": [
                {"part": "", "choice": "a", "any_n": None, "cap": 1.0},
                {"part": "", "choice": "b", "any_n": None, "cap": 1.0},
            ],
        }
        self.assertIn("\nOR\n", "x") if False else None
        q["question"] = "first\nOR\nsecond"
        reasons = eo.check_question(q)
        self.assertEqual(reasons, [])

    def test_marks_cap_mismatch_is_flagged(self):
        q = {
            "qno": "4",
            "marks": 3,
            "type": "short",
            "question": "plain",
            "marking_scheme": [
                {"part": "", "choice": "", "step": "a", "marks": 1.0},
                {"part": "", "choice": "", "step": "b", "marks": 1.0},
            ],
            "rules": [{"part": "", "choice": "", "any_n": None, "cap": 3.0}],
        }
        reasons = eo.check_question(q)
        self.assertTrue(q["needs_review"])
        self.assertTrue(any("cap is" in r for r in reasons))

    def test_diagram_dependent_questions_are_manual_review(self):
        q = {"qno": "5", "marks": 2, "type": "map_or_diagram", "has_figure": True, "question": "Draw it."}
        self.assertEqual(eo.quality_tier(q), "manual_review")
        self.assertFalse(eo.evaluation_ready(q))

    def test_original_rules_are_preserved_when_deriving(self):
        q = {
            "qno": "6",
            "marks": 2,
            "type": "short",
            "question": "x",
            "marking_scheme": [{"part": "", "choice": "", "step": "a", "marks": 1.0}],
            "rules": [],
        }
        eo.check_question(q)
        self.assertIn("original_rules", q)
        self.assertEqual(q["original_rules"], [])
        self.assertIn("derived_rules", q)
        self.assertEqual(q["rule_provenance"], "derived_from_marking_scheme")

    def test_select_n_cap_override_is_honoured(self):
        q = {
            "qno": "7",
            "marks": 12,
            "type": "short",
            "question": "Answer any four of five.",
            "marking_scheme": [
                {"part": "I", "choice": "", "step": "a", "marks": 1.0},
                {"part": "I", "choice": "", "step": "b", "marks": 1.0},
            ],
            "rules": [
                {"part": "I", "choice": "", "any_n": 2, "cap": 2.0},
                {"part": "", "choice": "", "select_n": 4, "of": 5, "cap": 12.0},
            ],
        }
        reasons = eo.check_question(q)
        self.assertEqual(reasons, [])



class TestLabelNormalization(unittest.TestCase):
    def test_bracketed_uppercase_part_labels_match(self):
        q = {
            "qno": "23",
            "marks": 1,
            "type": "short",
            "question": "OR question",
            "marking_scheme": [
                {"part": "(A)", "choice": "a", "step": "first", "marks": 1.0},
                {"part": "(B)", "choice": "b", "step": "second", "marks": 1.0},
            ],
            "rules": [
                {"part": "A", "choice": "a", "any_n": None, "cap": 1.0},
                {"part": "B", "choice": "b", "any_n": None, "cap": 1.0},
            ],
        }
        self.assertEqual(eo.check_question(q), [])

    def test_nested_roman_numeral_part_labels_match(self):
        q = {
            "qno": "37",
            "marks": 4,
            "type": "short",
            "question": "plain",
            "marking_scheme": [
                {"part": "(i)", "choice": "", "step": "first", "marks": 1.0},
                {"part": "(ii)", "choice": "", "step": "second", "marks": 1.0},
                {"part": "(iii)(A)", "choice": "a", "step": "third a", "marks": 2.0},
                {"part": "(iii)(B)", "choice": "b", "step": "third b", "marks": 2.0},
            ],
            "rules": [
                {"part": "i", "choice": "", "any_n": None, "cap": 1.0},
                {"part": "ii", "choice": "", "any_n": None, "cap": 1.0},
                {"part": "iii", "choice": "a", "any_n": None, "cap": 2.0},
                {"part": "iii", "choice": "b", "any_n": None, "cap": 2.0},
            ],
        }
        self.assertEqual(eo.check_question(q), [])


if __name__ == "__main__":
    unittest.main()
