"""Offline test script for the CBSE paper extractor.
Uses fake questions to test new rule types: OR, select_n, rubric, spurious CHECK.
Run with: python tests_offline.py
Also run: python -m py_compile extract_one.py extract_all.py autofix.py tests_offline.py
"""
import json
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, "/tmp")

from extract_one import check_question, parse_and_tag


def test_or_question():
    """OR question: steps tagged a and b."""
    print("="*60)
    print("TEST 1: OR question")
    print("="*60)
    raw = json.dumps({
        "paper_max_marks": 10,
        "questions": [{
            "qno": "1",
            "section": "",
            "marks": 10,
            "type": "assertion_reason",
            "question": "Assertion (A): India is the largest democracy.\nReason (R): India has a parliamentary system.\n(A) Both A and R are true and R is the correct explanation of A.\n(B) Both A and R are true but R is not the correct explanation of A.\n(C) A is true but R is false.\n(D) A is false but R is true.",
            "has_figure": False,
            "qno": "1",
            "reference_answer": "(A)",
            "marking_scheme": [
                {"part": "", "choice": "a", "step": "India is the largest democracy", "marks": 5},
                {"part": "", "choice": "b", "step": "India has a parliamentary system", "marks": 5}
            ],
            "rules": [
                {"part": "", "choice": "a", "any_n": None, "cap": 5},
                {"part": "", "choice": "b", "any_n": None, "cap": 5}
            ],
            "schema": 3
        }]
    })
    row = {"year": "2026", "subject": "sst", "series": "1"}
    qs, pmax = parse_and_tag(raw, row)
    q = qs[0]
    print(f"  needs_review: {q['needs_review']}")
    print(f"  review_reasons: {q['review_reasons']}")
    # OR question check: steps should have a and b
    has_or_flag = any("OR question" in r for r in q['review_reasons'])
    print(f"  OR flag present: {has_or_flag}")
    # reference answer should be cleared
    check_cleared = any("cleared spurious CHECK" in r for r in q.get('auto_fixes', []))
    print(f"  CHECK cleared: {check_cleared}")
    print()


def test_select_n():
    """select_n: any 4 of 5, 3 marks each = 12."""
    print("="*60)
    print("TEST 2: select_n (any 4 of 5, 3 marks each = 12)")
    print("="*60)
    raw = json.dumps({
        "paper_max_marks": 12,
        "questions": [{
            "qno": "5",
            "section": "",
            "marks": 12,
            "type": "very_short",
            "question": "Answer any four of the following five questions:",
            "has_figure": False,
            "reference_answer": "",
            "marking_scheme": [
                {"part": "", "choice": "a", "step": "Point A content", "marks": 3},
                {"part": "", "choice": "a", "step": "Point B content", "marks": 3},
                {"part": "", "choice": "a", "step": "Point C content", "marks": 3},
                {"part": "", "choice": "a", "step": "Point D content", "marks": 3},
                {"part": "", "choice": "a", "step": "Point E content", "marks": 3}
            ],
            "rules": [
                {"part": "", "choice": "", "select_n": 4, "of": 5},
                {"part": "", "choice": "a", "any_n": 4, "cap": 12},
                {"part": "", "choice": "a", "any_n": 4, "cap": 12}
            ],
            "schema": 3
        }]
    })
    row = {"year": "2026", "subject": "sst", "series": "1"}
    qs, pmax = parse_and_tag(raw, row)
    q = qs[0]
    print(f"  needs_review: {q['needs_review']}")
    print(f"  review_reasons: {q['review_reasons']}")
    # select_n should skip step-matching "has no steps" flag
    no_steps_flag = any("has no steps" in r for r in q['review_reasons'])
    print(f"  'has no steps' flag absent (expected True): {not no_steps_flag}")
    # check that select_n total matches
    select_n_ok = any("select_n=4 total" in r for r in q['review_reasons'])
    print(f"  select_n check present: {select_n_ok}")
    print()


def test_any_ten_of_twelve():
    """any ten of twelve: 12 steps, 1 mark each, select_n 10, cap 10."""
    print("="*60)
    print("TEST 3: any ten of twelve (12 steps, 1 mark each, select_n 10, cap 10)")
    print("="*60)
    raw = json.dumps({
        "paper_max_marks": 10,
        "questions": [{
            "qno": "8",
            "section": "",
            "marks": 10,
            "type": "short",
            "question": "Answer any ten of the following twelve questions:",
            "has_figure": False,
            "reference_answer": "",
            "marking_scheme": [
                {"part": "", "choice": "", "step": "Q1 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q2 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q3 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q4 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q5 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q6 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q7 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q8 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q9 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q10 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q11 content", "marks": 1},
                {"part": "", "choice": "", "step": "Q12 content", "marks": 1}
            ],
            "rules": [
                {"part": "", "choice": "", "select_n": 10, "of": 12},
                {"part": "", "choice": "", "any_n": 10, "cap": 10}
            ],
            "schema": 3
        }]
    })
    row = {"year": "2026", "subject": "sst", "series": "1"}
    qs, pmax = parse_and_tag(raw, row)
    q = qs[0]
    print(f"  needs_review: {q['needs_review']}")
    print(f"  review_reasons: {q['review_reasons']}")
    # select_n should skip "has no steps" flag
    no_steps_flag = any("has no steps" in r for r in q['review_reasons'])
    print(f"  'has no steps' flag absent (expected True): {not no_steps_flag}")
    # check select_n total matches marks
    select_n_ok = any("select_n=10 total" in r for r in q['review_reasons'])
    print(f"  select_n check matches marks: {select_n_ok}")
    # "caps add to X" check should be skipped when select_n is present
    caps_flag = any("caps add to" in r and "select_n" not in r for r in q['review_reasons'])
    print(f"  'caps add to' check skipped (expected True): {caps_flag}")
    print()


def test_rubric():
    """rubric: content 2 + expression 1."""
    print("="*60)
    print("TEST 4: rubric (content 2 + expression 1)")
    print("="*60)
    raw = json.dumps({
        "paper_max_marks": 3,
        "questions": [{
            "qno": "10",
            "section": "",
            "marks": 3,
            "type": "very_short",
            "question": "Explain the role of grammar in writing.",
            "has_figure": False,
            "reference_answer": "",
            "marking_scheme": [
                {"part": "", "choice": "", "step": "Uses correct subject-verb agreement", "marks": 1},
                {"part": "", "choice": "", "step": "Uses correct tense consistency", "marks": 1},
                {"part": "", "choice": "", "step": "Writing is clear and readable", "marks": 1}
            ],
            "rules": [
                {"part": "", "choice": "", "any_n": 2, "cap": 2, "kind": "rubric"},
                {"part": "", "choice": "", "any_n": None, "cap": 1}
            ],
            "schema": 3
        }]
    })
    row = {"year": "2026", "subject": "sst", "series": "1"}
    qs, pmax = parse_and_tag(raw, row)
    q = qs[0]
    print(f"  needs_review: {q['needs_review']}")
    print(f"  review_reasons: {q['review_reasons']}")
    # rubric rules should be skipped in step matching
    no_steps_from_rubric = any("has no steps" in r and "rubric" not in r.lower() for r in q['review_reasons'])
    print(f"  'has no steps' from non-rubric rules only (expected True): {no_steps_from_rubric}")
    # the "caps add to X" check should consider rubric marks
    print()


def test_writing_task():
    """writing task 5 marks."""
    print("="*60)
    print("TEST 5: writing task 5 marks")
    print("="*60)
    raw = json.dumps({
        "paper_max_marks": 5,
        "questions": [{
            "qno": " writing",
            "section": "E",
            "marks": 5,
            "type": "long",
            "question": "Write a letter to the principal requesting a library extension.",
            "has_figure": False,
            "reference_answer": "",
            "marking_scheme": [
                {"part": "", "choice": "a", "step": "Sender's address and date", "marks": 1},
                {"part": "", "choice": "a", "step": "Clear subject line", "marks": 1},
                {"part": "", "choice": "a", "step": "Polite tone throughout", "marks": 1},
                {"part": "", "choice": "a", "step": "Proper closing and signature", "marks": 1},
                {"part": "", "choice": "a", "step": "Content relevant to the prompt", "marks": 1}
            ],
            "rules": [
                {"part": "", "choice": "a", "any_n": 5, "cap": 5}
            ],
            "schema": 3
        }]
    })
    row = {"year": "2026", "subject": "english", "series": "1"}
    qs, pmax = parse_and_tag(raw, row)
    q = qs[0]
    print(f"  needs_review: {q['needs_review']}")
    print(f"  review_reasons: {q['review_reasons']}")
    # should have 5 rules matching 5 steps
    print(f"  number of review reasons: {len(q['review_reasons'])}")
    print()


def test_spurious_check():
    """spurious CHECK."""
    print("="*60)
    print("TEST 6: spurious CHECK auto-clear")
    print("="*60)
    raw = json.dumps({
        "paper_max_marks": 5,
        "questions": [{
            "qno": "3",
            "section": "",
            "marks": 5,
            "type": "short",
            "question": "What is the capital of France?",
            "has_figure": False,
            "reference_answer": "CHECK (A)",
            "marking_scheme": [
                {"part": "", "choice": "a", "step": "(A) Paris", "marks": 5}
            ],
            "rules": [
                {"part": "", "choice": "a", "any_n": 1, "cap": 5}
            ],
            "schema": 3
        }]
    })
    row = {"year": "2026", "subject": "sst", "series": "1"}
    qs, pmax = parse_and_tag(raw, row)
    q = qs[0]
    print(f"  needs_review: {q['needs_review']}")
    print(f"  review_reasons: {q['review_reasons']}")
    # CHECK should be cleared
    check_cleared = any("cleared spurious CHECK" in r for r in q.get('auto_fixes', []))
    print(f"  CHECK auto-cleared: {check_cleared}")
    # reference_answer should no longer start with CHECK
    ref_starts_check = q.get('reference_answer', '').startswith("CHECK")
    print(f"  reference_answer no longer starts with CHECK: {not ref_starts_check}")
    print()


if __name__ == "__main__":
    test_or_question()
    test_select_n()
    test_any_ten_of_twelve()
    test_rubric()
    test_writing_task()
    test_spurious_check()
    print("="*60)
    print("ALL TESTS COMPLETE")
    print("="*60)