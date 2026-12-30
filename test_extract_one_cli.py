"""Subprocess-based offline regression tests for extract_one CLI/dispatch."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class TestExtractOneCliSubprocess(unittest.TestCase):
    def test_help_exits_zero(self):
        r = subprocess.run(
            [sys.executable, "extract_one.py", "--help"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("usage", (r.stdout + r.stderr).lower())

    def test_vercel_dispatch_in_subprocess(self):
        code = r'''
import json, os, sys, tempfile
from pathlib import Path
os.environ["AI_GATEWAY_API_KEY"] = "test-key"
import extract_one as eo

def fake_urlopen(req, timeout=None):
    payload = {
        "id": "chatcmpl-1",
        "model": "google/gemini-3.5-flash-lite",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": '{"questions": []}'}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
                  "completion_tokens_details": {"reasoning_tokens": 2}},
    }

    class R:
        status = 200
        headers = {}
        def read(self):
            return json.dumps(payload).encode("utf-8")
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    return R()

eo._urlopen = fake_urlopen
eo.EXTRACT_PROVIDER = "vercel"
eo.MODELS = ["google/gemini-3.5-flash-lite"]
eo.MAX_MODEL_RETRIES = 1
eo.MAX_BUDGET_USD = 1.00
td = Path(tempfile.mkdtemp())
eo.BUDGET_FILE = td / "budget.json"
eo.reset_extraction_budget(path=eo.BUDGET_FILE, clear_file=True)

text, model = eo.call_vercel_ex(["hello prompt"])
assert model == "google/gemini-3.5-flash-lite", model
print("DISPATCH_OK", model)
'''
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "run_dispatch.py"
            script.write_text(code, encoding="utf-8")
            r = subprocess.run(
                [sys.executable, str(script)],
                capture_output=True,
                text=True,
                cwd=str(Path(__file__).resolve().parent),
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent)},
            )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DISPATCH_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
