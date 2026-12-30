from __future__ import annotations

import json
import socket
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from unittest.mock import patch

import auto_marker as am
import os
os.environ.setdefault("NVIDIA_API_KEY", "x")


def scheme(**kw):
    base = {
        "id": "q1",
        "marks": 2,
        "marking_scheme": [{"part": "", "choice": "", "step": "step one", "marks": 1.0},
                           {"part": "", "choice": "", "step": "step two", "marks": 1.0}],
        "rules": [{"part": "", "choice": "", "any_n": None, "cap": 2}],
        "reference_answer": "",
        "scheme_rule": "",
        "accepts_other_relevant": False,
        "has_figure": False,
        "type": "short",
    }
    base.update(kw)
    return base


class NvidiaJudgeTests(unittest.TestCase):
    def _basic(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "answer", "status": "success"}
        return sc, q, cand

    def test_successful_nvidia_response(self):
        sc, q, cand = self._basic()
        payload = {"evaluations": [{"item": 0, "awarded": True, "reason": "ok"},
                                   {"item": 1, "awarded": True, "reason": "ok"}]}
        orig = am.call_nvidia_judge
        am.call_nvidia_judge = lambda prompt, **kw: (json.dumps(payload), {"prompt": 5, "completion": 7, "total": 12})
        try:
            r = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                  judge_provider="nvidia")
        finally:
            am.call_nvidia_judge = orig
        self.assertEqual(r["review_status"], "ok")
        self.assertEqual(r["awarded_marks"], 2.0)
        self.assertEqual(r["judge_provider"], "nvidia")
        self.assertEqual(r["token_usage"]["total"], 12)
        self.assertEqual(r["raw_judge_response"], json.dumps(payload))

    def test_reasoning_separated_from_final_json(self):
        sc, q, cand = self._basic()
        payload = {"evaluations": [{"item": 0, "awarded": True, "reason": "ok"},
                                   {"item": 1, "awarded": False, "reason": "no"}]}
        orig = am.call_nvidia_judge
        am.call_nvidia_judge = lambda prompt, **kw: (json.dumps(payload), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                  judge_provider="nvidia")
        finally:
            am.call_nvidia_judge = orig
        self.assertEqual(r["awarded_marks"], 1.0)

    def test_empty_final_content(self):
        sc, q, cand = self._basic()
        orig = am.call_nvidia_judge
        am.call_nvidia_judge = lambda prompt, **kw: (_ for _ in ()).throw(RuntimeError("empty judge response"))
        try:
            r = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                  judge_provider="nvidia")
        finally:
            am.call_nvidia_judge = orig
        self.assertEqual(r["review_status"], "judge_error")
        self.assertIn("empty", r["error_status"].lower())

    def test_malformed_json(self):
        sc, q, cand = self._basic()
        orig = am.call_nvidia_judge
        am.call_nvidia_judge = lambda prompt, **kw: ("not json", {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                  judge_provider="nvidia", max_retries=1)
        finally:
            am.call_nvidia_judge = orig
        self.assertEqual(r["review_status"], "invalid_judge_response")
        self.assertEqual(r["raw_judge_response"], "not json")

    def test_truncated_response(self):
        sc, q, cand = self._basic()
        orig = am.call_nvidia_judge
        am.call_nvidia_judge = lambda prompt, **kw: ('{"evaluations": [{"step_index": 0', {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                  judge_provider="nvidia", max_retries=1)
        finally:
            am.call_nvidia_judge = orig
        self.assertIn(r["review_status"], ("invalid_judge_response", "judge_error"))

    def test_http_429(self):
        orig_urlopen = urllib.request.urlopen
        def fake(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
        urllib.request.urlopen = fake
        try:
            with self.assertRaises(Exception):
                am.call_nvidia_judge("p", model="moonshotai/kimi-k3.1-pro", max_retries=1)
        finally:
            urllib.request.urlopen = orig_urlopen

    def test_http_503(self):
        orig_urlopen = urllib.request.urlopen
        def fake(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, None)
        urllib.request.urlopen = fake
        try:
            with self.assertRaises(Exception):
                am.call_nvidia_judge("p", model="moonshotai/kimi-k3.1-pro", max_retries=1)
        finally:
            urllib.request.urlopen = orig_urlopen

    def test_request_timeout(self):
        orig_urlopen = urllib.request.urlopen
        def fake(req, timeout=None):
            raise socket.timeout("timed out")
        urllib.request.urlopen = fake
        try:
            with self.assertRaises(Exception):
                am.call_nvidia_judge("p", model="moonshotai/kimi-k3.1-pro", max_retries=1)
        finally:
            urllib.request.urlopen = orig_urlopen

    def test_missing_rubric_item(self):
        sc, q, cand = self._basic()
        payload = {"evaluations": [{"item": 0, "awarded": True, "reason": "ok"}]}
        orig = am.call_nvidia_judge
        am.call_nvidia_judge = lambda prompt, **kw: (json.dumps(payload), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                  judge_provider="nvidia", max_retries=1)
        finally:
            am.call_nvidia_judge = orig
        self.assertIn(r["review_status"], ("invalid_judge_response", "judge_error"))

    def test_invalid_awarded_value(self):
        sc, q, cand = self._basic()
        payload = {"evaluations": [{"item": 0, "awarded": 2, "reason": "ok"},
                                   {"item": 1, "awarded": True, "reason": "ok"}]}
        orig = am.call_nvidia_judge
        am.call_nvidia_judge = lambda prompt, **kw: (json.dumps(payload), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                  judge_provider="nvidia", max_retries=1)
        finally:
            am.call_nvidia_judge = orig
        self.assertIn(r["review_status"], ("invalid_judge_response", "judge_error"))

    def test_free_tier_budget_protection(self):
        self.assertIn("moonshotai/kimi-k3.1-pro", am.FREE_TIER_MODELS)

    def test_resume_compatibility(self):
        sc, q, cand = self._basic()
        payload = {"evaluations": [{"item": 0, "awarded": True, "reason": "ok"},
                                   {"item": 1, "awarded": True, "reason": "ok"}]}
        orig = am.call_nvidia_judge
        am.call_nvidia_judge = lambda prompt, **kw: (json.dumps(payload), {"prompt": 1, "completion": 1, "total": 2})
        try:
            r1 = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                   judge_provider="nvidia")
            r2 = am.score_question(q, sc, cand, judge_model="moonshotai/kimi-k3.1-pro", mock=False,
                                   judge_provider="nvidia")
        finally:
            am.call_nvidia_judge = orig
        self.assertEqual(r1["awarded_marks"], r2["awarded_marks"])
        self.assertEqual(r1["review_status"], r2["review_status"])

    def test_call_nvidia_judge_reasoning_ignored(self):
        # Ensure call_nvidia_judge returns content only; simulate a response with reasoning_content.
        import io
        import os
        os.environ["NVIDIA_API_KEY"] = "x"
        orig_urlopen = urllib.request.urlopen
        body = json.dumps({"choices": [{"message": {"content": '{"evaluations":[]}',
                                                    "reasoning_content": "secret reasoning"}}],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        class FakeResp:
            def read(self):
                return body.encode()
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        urllib.request.urlopen = lambda req, timeout=None: FakeResp()
        try:
            text, usage = am.call_nvidia_judge("p", model="moonshotai/kimi-k3.1-pro", max_retries=1)
        finally:
            urllib.request.urlopen = orig_urlopen
        self.assertEqual(text, '{"evaluations":[]}')
        self.assertNotIn("secret reasoning", text)

    def test_consecutive_failure_stopping_attribute(self):
        # Ensure the main loop defines the counter (static check).
        import inspect
        src = inspect.getsource(am.main)
        self.assertIn("consecutive_failures", src)
        self.assertIn("MAX_CONSECUTIVE_FAILURES", src)

    def _quota_limiter(self, directory):
        from quota_limiter import QuotaLimiter
        return QuotaLimiter(Path(directory) / "quota.json", provider="nvidia", project="default")

    def test_quota_denied_prevents_nvidia_request(self):
        import tempfile
        os.environ["NVIDIA_API_KEY"] = "x"
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(urllib.request, "urlopen",
                             side_effect=AssertionError("request must not execute")):
            limiter = self._quota_limiter(directory)
            limits = {"rpm": 30, "tpm": 6000, "rpd": 0}
            with self.assertRaises(Exception) as ctx:
                am.call_judge("prompt", model="z-ai/glm-5.3-flash", mock=False,
                              judge_provider="nvidia", quota_limiter=limiter,
                              limits=limits, api_key="x", max_retries=1,
                              max_output_tokens=100)
            self.assertIn("daily quota exhausted", str(ctx.exception).lower())
            snap = limiter.snapshot(model="nvidia")
            self.assertEqual(snap["requests_today"], 0)
            self.assertEqual(snap["tokens_today"], 0)

    def test_successful_nvidia_request_reconciles_actual_usage(self):
        import tempfile
        class FakeResp:
            status = 200
            headers = {}
            def __init__(self, body):
                self.body = body
            def read(self):
                return self.body.encode()
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        os.environ["NVIDIA_API_KEY"] = "x"
        body = json.dumps({"choices": [{"message": {"content": '{"evaluations":[]}'}}],
                           "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                     "total_tokens": 15}})
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(urllib.request, "urlopen", return_value=FakeResp(body)):
            limiter = self._quota_limiter(directory)
            limits = {"rpm": 30, "tpm": 6000, "rpd": 100}
            prompt = "p" * 40
            text, usage = am.call_judge(prompt, model="z-ai/glm-5.3-flash", mock=False,
                                        judge_provider="nvidia", quota_limiter=limiter,
                                        limits=limits, api_key="x", max_retries=1,
                                        max_output_tokens=100)
            self.assertEqual(text, '{"evaluations":[]}')
            self.assertEqual(usage["total"], 15)
            snap = limiter.snapshot(model="nvidia")
            self.assertEqual(snap["requests_today"], 1)
            self.assertEqual(snap["tokens_today"], 15)
            self.assertEqual(snap["requests_this_minute"], 1)
            self.assertEqual(snap["tokens_this_minute"], 110)

    def test_timeout_retains_reservation_and_dns_releases_pre_send(self):
        import tempfile
        os.environ["NVIDIA_API_KEY"] = "x"
        limits = {"rpm": 30, "tpm": 6000, "rpd": 100}
        prompt = "p" * 40
        expected_est = len(prompt) // 4 + 100
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(urllib.request, "urlopen",
                             side_effect=socket.timeout("timed out")):
            limiter = self._quota_limiter(directory)
            with self.assertRaises(Exception):
                am.call_nvidia_judge(prompt, model="z-ai/glm-5.3-flash",
                                     quota_limiter=limiter, limits=limits,
                                     api_key="x", max_retries=1, max_output_tokens=100)
            snap = limiter.snapshot(model="nvidia")
            self.assertEqual(snap["requests_today"], 1)
            self.assertEqual(snap["tokens_today"], expected_est)
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(urllib.request, "urlopen",
                             side_effect=urllib.error.URLError(socket.gaierror("getaddrinfo failed"))):
            limiter = self._quota_limiter(directory)
            with self.assertRaises(Exception):
                am.call_nvidia_judge(prompt, model="z-ai/glm-5.3-flash",
                                     quota_limiter=limiter, limits=limits,
                                     api_key="x", max_retries=1, max_output_tokens=100)
            snap = limiter.snapshot(model="nvidia")
            self.assertEqual(snap["requests_today"], 0)
            self.assertEqual(snap["tokens_today"], 0)


if __name__ == "__main__":
    unittest.main()
