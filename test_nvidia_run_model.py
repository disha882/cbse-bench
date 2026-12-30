"""Offline CLI regression tests for NVIDIA provider model dispatch."""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

NVIDIA_MODELS = [
    "nvidia/nemotron-3.5-lightning-30b-a3b",
    "google/gemma-3-12b-it",
    "z-ai/glm-5.3-flash",
    "minimaxai/minimax-m3.1-flash",
    "mistralai/mistral-large-4-1t-a52b",
    "nvidia/nemotron-3-ultra-550b-a55b",
    "google/gemma-3-4b-it",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
]


class TestNvidiaRunModelCli(unittest.TestCase):
    def test_mock_run_for_each_model(self):
        root = Path(__file__).resolve().parent
        for model in NVIDIA_MODELS:
            slug = model.replace("/", "_")
            r = subprocess.run(
                [sys.executable, "run_model.py", "--mock", "--provider", "nvidia",
                 "--model", model, "--pilot", "2", "--max-output-tokens", "64"],
                capture_output=True,
                text=True,
                cwd=str(root),
            )
            self.assertEqual(r.returncode, 0, f"{model}: {r.stderr}\n{r.stdout}")
            self.assertIn("successful 2", r.stdout, model)


if __name__ == "__main__":
    unittest.main()
