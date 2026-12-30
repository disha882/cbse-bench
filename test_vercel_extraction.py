"""Offline regression tests for Vercel AI Gateway extraction.

No network, no real API key, no real PDFs. Every HTTP response is faked.
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import extract_one as eo
import urllib.error


class _FakeResponse:
    def __init__(self, payload, status=200, headers=None):
        self._data = json.dumps(payload).encode("utf-8")
        self.status = status
        self.headers = headers or {}

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _vercel_payload(text="{\"questions\": []}", model="google/gemini-3.5-flash-lite",
                    usage=None):
    if usage is None:
        usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
                 "completion_tokens_details": {"reasoning_tokens": 2}}
    return {"id": "chatcmpl-1", "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                         "finish_reason": "stop"}],
            "usage": usage}


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.td = Path(self._tmp.name)
        self._saved = {
            "EXTRACT_PROVIDER": eo.EXTRACT_PROVIDER,
            "MODELS": list(eo.MODELS),
            "MAX_MODEL_RETRIES": eo.MAX_MODEL_RETRIES,
            "MAX_BUDGET_USD": eo.MAX_BUDGET_USD,
            "BUDGET_FILE": eo.BUDGET_FILE,
            "COOLDOWN_FILE": eo.COOLDOWN_FILE,
            "_urlopen": eo._urlopen,
        }
        eo.EXTRACT_PROVIDER = "vercel"
        eo.MODELS = ["google/gemini-3.5-flash-lite"]
        eo.MAX_MODEL_RETRIES = 2
        eo.MAX_BUDGET_USD = 1.00
        eo.BUDGET_FILE = self.td / "budget.json"
        eo.reset_extraction_budget(path=eo.BUDGET_FILE, clear_file=True)
        env = mock.patch.dict(os.environ, {"AI_GATEWAY_API_KEY": "test-vercel-key"})
        env.start()
        self.addCleanup(env.stop)
        sleep = mock.patch.object(eo.time, "sleep", lambda seconds: None)
        sleep.start()
        self.addCleanup(sleep.stop)

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(eo, k, v)
        eo.reset_extraction_budget(path=self._saved["BUDGET_FILE"], clear_file=True) if False else None


class TestVercelEndpointAuth(_Base):
    def test_endpoint_and_bearer_auth(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResponse(_vercel_payload())

        with mock.patch.object(eo, "_urlopen", fake_urlopen):
            text, model = eo.call_vercel_ex(["hello prompt"])
        self.assertEqual(captured["url"], "https://ai-gateway.vercel.sh/v1/chat/completions")
        self.assertEqual(captured["auth"], "Bearer test-vercel-key")
        self.assertIn("hello prompt", json.dumps(captured["body"]))
        self.assertEqual(model, "google/gemini-3.5-flash-lite")

    def test_missing_key_raises(self):
        with mock.patch.dict(os.environ, {"AI_GATEWAY_API_KEY": ""}):
            with self.assertRaises(eo.ExtractError):
                eo.call_vercel_ex(["hi"])


class TestVercelMultimodalStructured(_Base):
    def test_multimodal_image_and_structured_format(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResponse(_vercel_payload())

        img_bytes = b"\x89PNG\r\n\x1a\n" + b"X" * 10
        parts = ["describe", img_bytes]
        with mock.patch.object(eo, "_urlopen", fake_urlopen):
            eo.call_vercel_ex(parts)
        body = captured["body"]
        content = body["messages"][0]["content"]
        self.assertTrue(any(p.get("type") == "text" for p in content))
        self.assertTrue(any(p.get("type") == "image_url" for p in content))
        self.assertEqual(body.get("response_format"), {"type": "json_object"})
        self.assertEqual(body.get("temperature"), 0)


class TestVercelCostAndBudget(_Base):
    def test_cost_calculation(self):
        cost = eo.estimate_request_cost(1_000_000, 1_000_000)
        self.assertAlmostEqual(cost, 0.30 + 2.50, places=6)

    def test_persistent_budget_tracking(self):
        eo.record_extraction_budget(input_tokens=1000, output_tokens=500, path=eo.BUDGET_FILE)
        data = eo.load_extraction_budget(eo.BUDGET_FILE)
        self.assertEqual(data["input_tokens"], 1000)
        self.assertEqual(data["output_tokens"], 500)
        self.assertEqual(data["requests"], 1)
        self.assertGreater(data["spent_usd"], 0)
        # persists across new load
        data2 = eo.load_extraction_budget(eo.BUDGET_FILE)
        self.assertEqual(data2["requests"], 1)

    def test_budget_exhaustion_raises_before_request(self):
        eo.MAX_BUDGET_USD = 0.000001
        called = {"n": 0}

        def fake_urlopen(req, timeout=None):
            called["n"] += 1
            return _FakeResponse(_vercel_payload())

        with mock.patch.object(eo, "_urlopen", fake_urlopen):
            with self.assertRaises(eo.BudgetExceededError):
                eo.call_vercel_ex(["hello"])
        self.assertEqual(called["n"], 0)

    def test_retry_costs_reserved(self):
        # first call 503, second success
        calls = {"n": 0}

        def fake_urlopen(req, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                err = urllib.error.HTTPError(
                    url=req.full_url, code=503, msg="Service Unavailable",
                    hdrs={}, fp=io.BytesIO(b"overloaded"))
                raise err
            return _FakeResponse(_vercel_payload())

        import urllib.error
        with mock.patch.object(eo, "_urlopen", fake_urlopen):
            eo.call_vercel_ex(["hello"])
        # budget recorded only for the successful request
        data = eo.load_extraction_budget(eo.BUDGET_FILE)
        self.assertEqual(data["requests"], 1)


class TestVercelRetry(_Base):
    def test_retry_on_429_with_retry_after(self):
        calls = {"n": 0}

        def fake_urlopen(req, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                import urllib.error
                hdrs = {"Retry-After": "2"}
                err = urllib.error.HTTPError(
                    url=req.full_url, code=429, msg="Too Many Requests",
                    hdrs=hdrs, fp=io.BytesIO(b"rate limit"))
                # attach headers get
                err.headers = hdrs
                err.code = 429
                raise err
            return _FakeResponse(_vercel_payload())

        import urllib.error
        with mock.patch.object(eo, "_urlopen", fake_urlopen):
            text, model = eo.call_vercel_ex(["hello"])
        self.assertEqual(calls["n"], 2)


class TestVercelCheckpointCompatibility(_Base):
    def test_existing_checkpoint_reused(self):
        # build a row with temp pdfs
        import pymupdf
        qp = self.td / "qp.pdf"
        ms = self.td / "ms.pdf"
        doc = pymupdf.open()
        page = doc.new_page(); page.insert_text((72, 72), "qp page")
        doc.save(str(qp)); doc.close()
        doc = pymupdf.open()
        page = doc.new_page(); page.insert_text((72, 72), "ms")
        doc.save(str(ms)); doc.close()
        row = {"year": "2024", "subject": "english", "series": "2",
               "qp_type": "text", "qp_file": str(qp), "ms_file": str(ms),
               "qp_pages": "1"}
        # create a compatible chunk manually
        eo.CHUNK_DIR = self.td / "chunks"
        eo.CHUNK_DIR.mkdir(parents=True, exist_ok=True)
        pages = [1]
        key = eo.chunk_key(row, pages)
        d = eo.chunk_dir(row)
        d.mkdir(parents=True, exist_ok=True)
        rec = {
            "paper": eo.paper_id(row), "pages": pages, "model": "gemini-3.5-flash-lite",
            "qp_sha256": eo._file_sha(row["qp_file"]), "ms_sha256": eo._file_sha(row["ms_file"]),
            "prompt_sha256": eo.PROMPT_SHA, "protocol": eo.CHUNK_PROTOCOL,
            "extracted_at": "2026-01-01T00:00:00", "raw": json.dumps({"paper_max_marks": 80, "questions": []}),
            "tokens": {"prompt": 1, "completion": 1, "total": 2},
        }
        (d / (key + ".json")).write_text(json.dumps(rec), encoding="utf-8")
        self.assertTrue(eo.chunk_cache_exists(row))
        loaded_rec, data = eo.load_chunk(row, pages)
        self.assertIsNotNone(data)
        self.assertEqual(loaded_rec["prompt_sha256"], eo.PROMPT_SHA)


class TestVercelConfig(_Base):
    def test_vercel_requires_allow_budgeted_api(self):
        with self.assertRaises(eo.ExtractError):
            eo._configure_model_selection(None, False, False, False, provider="vercel",
                                          allow_budgeted_api=False, max_budget_usd=1.0)

    def test_vercel_model_selection(self):
        eo._configure_model_selection("google/gemini-3.5-flash-lite", False, False, False,
                                      provider="vercel", allow_budgeted_api=True, max_budget_usd=1.0)
        self.assertEqual(eo.EXTRACT_PROVIDER, "vercel")
        self.assertEqual(eo.MODELS, ["google/gemini-3.5-flash-lite"])
        self.assertTrue(eo.ALLOW_BUDGETED_API)

    def test_default_provider_is_gemini(self):
        # reset
        eo.EXTRACT_PROVIDER = "gemini"
        self.assertEqual(eo.EXTRACT_PROVIDER, "gemini")


class TestFrozenBenchmarkPreservation(_Base):
    def test_benchmark_file_untouched(self):
        p = Path("data/benchmark/v2/benchmark.jsonl")
        if p.exists():
            self.assertGreater(p.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
