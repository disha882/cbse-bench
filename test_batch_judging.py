import json
import tempfile
import unittest
from pathlib import Path

import auto_marker as am


def scheme():
    return {
        "id": "q1",
        "marks": 2,
        "type": "short",
        "marking_scheme": [
            {"part": "", "choice": "", "step": "step one", "marks": 1.0},
            {"part": "", "choice": "", "step": "step two", "marks": 1.0},
        ],
        "rules": [{"part": "", "choice": "", "any_n": None, "cap": 2}],
        "reference_answer": "",
        "scheme_rule": "",
        "accepts_other_relevant": False,
        "has_figure": False,
    }


class BatchJudgingTests(unittest.TestCase):
    def test_parse_batch_valid(self):
        sc = scheme()
        items = am.build_items(sc)
        text = json.dumps({"results": [{"question_id": "q1",
                                       "evaluations": [{"item": 0, "awarded": True, "reason": "ok"},
                                                       {"item": 1, "awarded": False, "reason": "no"}]}]})
        out = am.parse_batch_judge_response(text, ["q1"], {"q1": items})
        self.assertEqual(len(out["q1"]), 2)

    def test_parse_batch_missing(self):
        sc = scheme()
        items = am.build_items(sc)
        text = json.dumps({"results": []})
        with self.assertRaises(ValueError):
            am.parse_batch_judge_response(text, ["q1"], {"q1": items})

    def test_score_batch_mock(self):
        sc = scheme()
        q = {"id": "q1", "marks": 2, "type": "short", "question": "Q?"}
        cand = {"question_id": "q1", "model_id": "m", "answer": "step one", "status": "success"}
        res = am.score_batch([q], {"q1": sc}, {"q1": cand}, judge_model="judge", mock=True)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["scoring_method"], "ai_judge")

    def test_batch_cli(self):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bench = td / "benchmark.jsonl"
            ms = td / "marking.jsonl"
            ans = td / "answers.jsonl"
            out = td / "out"
            rows = [{"id": f"q{i}", "marks": 1, "type": "mcq", "question": "Q?"} for i in range(4)]
            bench.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            schemes = []
            for r in rows:
                s = scheme()
                s["id"] = r["id"]
                s["marks"] = 1
                s["type"] = "mcq"
                s["marking_scheme"] = [{"part": "", "choice": "", "step": "(A) x", "marks": 1.0}]
                s["rules"] = [{"part": "", "choice": "", "any_n": None, "cap": 1}]
                schemes.append(s)
            ms.write_text("\n".join(json.dumps(s) for s in schemes) + "\n", encoding="utf-8")
            ans.write_text("\n".join(json.dumps({"question_id": f"q{i}", "model_id": "m",
                                                  "answer": "(A) x", "status": "success"}) for i in range(4)) + "\n",
                           encoding="utf-8")
            r = subprocess.run([sys.executable, "auto_marker.py", "--benchmark", str(bench),
                                "--marking-schemes", str(ms), "--answers", str(ans),
                                "--out-dir", str(out), "--mock", "--batch-size", "2"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            scores = [json.loads(l) for l in (out / "scores.jsonl").read_text().splitlines()]
            self.assertEqual(len(scores), 4)


if __name__ == "__main__":
    unittest.main()
