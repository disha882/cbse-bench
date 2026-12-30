from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import prepare_pilot as pp


class PreparePilotTests(unittest.TestCase):
    def test_selects_ten_and_writes_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bench = td / "benchmark.jsonl"
            ms = td / "marking.jsonl"
            # minimal records for all selected IDs
            rows = []
            marks = []
            for qid in pp.SELECTED_IDS:
                rows.append({"id": qid, "subject": qid.split("-")[1], "split": "older", "type": "mcq", "marks": 1, "question": "Q"})
                marks.append({"id": qid, "marks": 1, "has_figure": False, "marking_scheme": [], "rules": []})
            bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            ms.write_text("\n".join(json.dumps(r) for r in marks) + "\n", encoding="utf-8")
            out = td / "pilot"
            r = subprocess.run([sys.executable, "prepare_pilot.py", "--benchmark", str(bench),
                                "--marking-schemes", str(ms), "--out-dir", str(out)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((out / "pilot_benchmark.jsonl").exists())
            self.assertTrue((out / "pilot_marking_schemes.jsonl").exists())
            manifest = json.loads((out / "pilot_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["selected_count"], 10)
            self.assertEqual(len(manifest["selected_ids"]), 10)
            # no overwrite
            r2 = subprocess.run([sys.executable, "prepare_pilot.py", "--benchmark", str(bench),
                                 "--marking-schemes", str(ms), "--out-dir", str(out)],
                                capture_output=True, text=True)
            self.assertNotEqual(r2.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
