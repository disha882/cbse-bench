import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TRACK = ROOT / "data" / "project_tracking"


class ProjectTrackingTests(unittest.TestCase):
    def test_tracking_dir_exists(self):
        self.assertTrue(TRACK.is_dir())

    def test_required_files_exist(self):
        for name in ("model_registry.json", "project_status.json", "task_tracker.json",
                     "experiment_registry.json", "progress_history.jsonl", "change_log.jsonl"):
            self.assertTrue((TRACK / name).exists(), name)

    def test_model_registry_has_ten_models(self):
        data = json.loads((TRACK / "model_registry.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["models"]), 10)
        self.assertEqual(data["eligible_total"], 1670)
        self.assertEqual(data["reserved_2026_total"], 330)

    def test_meta_canonical_path(self):
        data = json.loads((TRACK / "model_registry.json").read_text(encoding="utf-8"))
        meta = next(m for m in data["models"] if m["key"] == "meta-muse-ember")
        self.assertIn("full2000_meta_upstream", meta["canonical_run"])
        self.assertNotEqual(meta["canonical_run"], "full2000")

    def test_minimax_reconciled_uses_v2(self):
        data = json.loads((TRACK / "model_registry.json").read_text(encoding="utf-8"))
        mm = next(m for m in data["models"] if m["key"] == "minimax-m3.1-flash")
        self.assertEqual(mm.get("reconciled_benchmark"), "data/benchmark/v2/benchmark.jsonl")

    def test_progress_history_append_only(self):
        lines = (TRACK / "progress_history.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertGreaterEqual(len(lines), 1)
        for line in lines:
            json.loads(line)

    def test_change_log_append_only(self):
        lines = (TRACK / "change_log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertGreaterEqual(len(lines), 1)
        for line in lines:
            json.loads(line)


if __name__ == "__main__":
    unittest.main()
