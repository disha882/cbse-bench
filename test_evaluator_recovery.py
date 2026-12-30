import json
import socket
import time
import unittest
from pathlib import Path
import tempfile

import auto_marker as am


def scheme():
    return {
        "id": "q1",
        "marks": 2,
        "type": "short",
        "marking_scheme": [{"part": "", "choice": "", "step": "step one", "marks": 1.0},
                           {"part": "", "choice": "", "step": "step two", "marks": 1.0}],
        "rules": [{"part": "", "choice": "", "any_n": None, "cap": 2}],
        "reference_answer": "",
        "scheme_rule": "",
        "accepts_other_relevant": False,
        "has_figure": False,
    }


class EvaluatorRecoveryTests(unittest.TestCase):
    def test_batch_timeout_does_not_fallback(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "x", "status": "success"}
        calls = {"n": 0}

        def fake_call(prompt, **kw):
            calls["n"] += 1
            raise socket.timeout("timed out")

        orig_call = am.call_judge
        orig_score_question = am.score_question
        am.call_judge = fake_call
        am.score_question = lambda *a, **k: (_ for _ in ()).throw(AssertionError("individual fallback called"))
        try:
            res = am.score_batch([q], {"q1": sc}, {"q1": cand}, judge_model="judge",
                                 mock=False, max_retries=2, max_output_tokens=10)
        finally:
            am.call_judge = orig_call
            am.score_question = orig_score_question
        self.assertEqual(calls["n"], 2)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["review_status"], "judge_error")
        self.assertIn("timeout", res[0]["error_status"].lower())

    def test_individual_timeout(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "x", "status": "success"}

        orig = am.call_judge
        am.call_judge = lambda prompt, **kw: (_ for _ in ()).throw(socket.timeout("timed out"))
        try:
            r = am.score_question(q, sc, cand, judge_model="judge", mock=False, max_retries=1)
        finally:
            am.call_judge = orig
        self.assertEqual(r["review_status"], "judge_error")
        self.assertIn("timeout", r["error_status"].lower())

    def test_http_429_does_not_fallback(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "x", "status": "success"}
        calls = {"n": 0}

        def fake_call(prompt, **kw):
            calls["n"] += 1
            raise RuntimeError("429 Too Many Requests")

        orig_call = am.call_judge
        orig_score_question = am.score_question
        am.call_judge = fake_call
        am.score_question = lambda *a, **k: (_ for _ in ()).throw(AssertionError("individual fallback called"))
        try:
            res = am.score_batch([q], {"q1": sc}, {"q1": cand}, judge_model="judge",
                                 mock=False, max_retries=2, max_output_tokens=10)
        finally:
            am.call_judge = orig_call
            am.score_question = orig_score_question
        self.assertEqual(calls["n"], 2)
        self.assertEqual(res[0]["review_status"], "judge_error")
        self.assertIn("rate_limit", res[0]["error_status"].lower())

    def test_permanent_error_stops_without_retry(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "x", "status": "success"}
        calls = {"n": 0}

        def fake_call(prompt, **kw):
            calls["n"] += 1
            raise RuntimeError("401 unauthorized")

        orig_call = am.call_judge
        am.call_judge = fake_call
        try:
            res = am.score_batch([q], {"q1": sc}, {"q1": cand}, judge_model="judge",
                                 mock=False, max_retries=3, max_output_tokens=10)
        finally:
            am.call_judge = orig_call
        self.assertEqual(calls["n"], 1)
        self.assertEqual(res[0]["review_status"], "judge_error")

    def test_retry_exhaustion(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "x", "status": "success"}
        calls = {"n": 0}

        def fake_call(prompt, **kw):
            calls["n"] += 1
            raise RuntimeError("timeout")

        orig_call = am.call_judge
        am.call_judge = fake_call
        try:
            res = am.score_batch([q], {"q1": sc}, {"q1": cand}, judge_model="judge",
                                 mock=False, max_retries=2, max_output_tokens=10)
        finally:
            am.call_judge = orig_call
        self.assertEqual(calls["n"], 2)
        self.assertEqual(res[0]["review_status"], "judge_error")

    def test_partial_batch_success_via_fallback(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "x", "status": "success"}
        calls = {"n": 0}

        def fake_call(prompt, **kw):
            calls["n"] += 1
            raise ValueError("malformed")

        orig_call = am.call_judge
        am.call_judge = fake_call
        orig_sq = am.score_question

        def fake_score_question(*a, **k):
            return {
                "question_id": "q1",
                "review_status": "ok",
                "awarded_marks": 1.0,
                "counts_toward_performance": True,
                "token_usage": {"prompt": 0, "completion": 0, "total": 0},
                "request_attempts": 1,
            }

        am.score_question = fake_score_question
        try:
            res = am.score_batch([q], {"q1": sc}, {"q1": cand}, judge_model="judge",
                                 mock=False, max_retries=1, max_output_tokens=10)
        finally:
            am.call_judge = orig_call
            am.score_question = orig_sq
        self.assertEqual(res[0]["review_status"], "ok")

    def test_keyboard_interrupt_propagates(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "x", "status": "success"}

        orig = am.call_judge
        am.call_judge = lambda prompt, **kw: (_ for _ in ()).throw(KeyboardInterrupt())
        try:
            with self.assertRaises(KeyboardInterrupt):
                am.score_batch([q], {"q1": sc}, {"q1": cand}, judge_model="judge",
                               mock=False, max_retries=1, max_output_tokens=10)
        finally:
            am.call_judge = orig

    def test_resume_deduplication(self):
        records = [
            {"question_id": "q1", "review_status": "judge_error", "awarded_marks": 0.0},
            {"question_id": "q1", "review_status": "ok", "awarded_marks": 2.0},
        ]
        out = am.deduplicate_scores(records)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["review_status"], "ok")


if __name__ == "__main__":
    unittest.main()
