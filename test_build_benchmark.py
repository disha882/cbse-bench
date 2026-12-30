from __future__ import annotations

import json
import random
import tempfile
import unittest
from pathlib import Path

import build_benchmark as bb


def make_candidate(cid, subject, split, qtype, eligible=True, has_figure=False):
    return {
        "id": cid,
        "eligible": eligible,
        "year": 2026 if split == "newest" else 2024,
        "subject": subject,
        "series": 1,
        "split": split,
        "qno": cid.split("-q")[-1],
        "section": "A",
        "marks": 1,
        "type": qtype,
        "question": f"Question {cid}",
        "has_figure": has_figure,
        "record": {
            "id": cid,
            "year": 2026 if split == "newest" else 2024,
            "subject": subject,
            "series": 1,
            "split": split,
            "qno": cid.split("-q")[-1],
            "section": "A",
            "marks": 1,
            "type": qtype,
            "question": f"Question {cid}",
            "has_figure": has_figure,
        },
    }


def big_pool():
    subjects = ["english", "maths", "science", "sst"]
    splits = ["older", "newest"]
    types = ["mcq", "short", "long", "case_based", "very_short", "assertion_reason"]
    pool = []
    i = 0
    for split in splits:
        for subject in subjects:
            for t in types:
                for _ in range(8):
                    pool.append(make_candidate(f"{2024 if split=='older' else 2026}-{subject}-s1-q{i}", subject, split, t))
                    i += 1
    # Add a few visual and ineligible to ensure filtering.
    pool.append(make_candidate("x-visual", "maths", "older", "mcq", has_figure=True))
    pool.append(make_candidate("x-inelig", "science", "newest", "mcq", eligible=False))
    return pool


class SelectionTests(unittest.TestCase):
    def test_deterministic(self):
        pool = big_pool()
        a = bb.select_benchmark(pool, total=40, target_hist=20, target_newest=20, seed=7)
        b = bb.select_benchmark(pool, total=40, target_hist=20, target_newest=20, seed=7)
        self.assertEqual([c["id"] for c in a], [c["id"] for c in b])

    def test_eligibility_enforced(self):
        pool = big_pool()
        sel = bb.select_benchmark(pool, total=40, target_hist=20, target_newest=20, seed=1)
        for c in sel:
            self.assertTrue(c["eligible"])
            self.assertFalse(c.get("has_figure") is True)
        ids = [c["id"] for c in sel]
        self.assertNotIn("x-inelig", ids)
        self.assertNotIn("x-visual", ids)

    def test_balance_subjects(self):
        pool = big_pool()
        sel = bb.select_benchmark(pool, total=40, target_hist=20, target_newest=20, seed=2)
        counts = {}
        for c in sel:
            counts[c["subject"]] = counts.get(c["subject"], 0) + 1
        # All four subjects represented.
        for s in ["english", "maths", "science", "sst"]:
            self.assertGreater(counts.get(s, 0), 0)
        # No subject dominates excessively (max-min <= 4 for this pool).
        vals = list(counts.values())
        self.assertLessEqual(max(vals) - min(vals), 4)

    def test_split_balance(self):
        pool = big_pool()
        sel = bb.select_benchmark(pool, total=40, target_hist=20, target_newest=20, seed=3)
        splits = {}
        for c in sel:
            splits[c["split"]] = splits.get(c["split"], 0) + 1
        self.assertEqual(splits.get("older"), 20)
        self.assertEqual(splits.get("newest"), 20)

    def test_type_diversity(self):
        pool = big_pool()
        sel = bb.select_benchmark(pool, total=40, target_hist=20, target_newest=20, seed=4)
        types = {c["type"] for c in sel}
        self.assertIn("mcq", types)
        self.assertIn("short", types)

    def test_no_duplicates(self):
        pool = big_pool()
        sel = bb.select_benchmark(pool, total=40, target_hist=20, target_newest=20, seed=5)
        ids = [c["id"] for c in sel]
        self.assertEqual(len(ids), len(set(ids)))

    def test_insufficient_candidates_raises(self):
        pool = [make_candidate(f"c{i}", "maths", "older", "mcq") for i in range(5)]
        with self.assertRaises(ValueError):
            bb.select_benchmark(pool, total=10, target_hist=5, target_newest=5, seed=1)

    def test_split_leak_ids_excluded_by_eligibility(self):
        # Ineligible (simulating leak) excluded.
        pool = big_pool()
        pool.append(make_candidate("leak-id", "maths", "newest", "mcq", eligible=False))
        sel = bb.select_benchmark(pool, total=40, target_hist=20, target_newest=20, seed=6)
        self.assertNotIn("leak-id", [c["id"] for c in sel])


class OutputTests(unittest.TestCase):
    def test_matching_ids(self):
        pool = big_pool()
        selected = bb.select_benchmark(pool, total=20, target_hist=10, target_newest=10, seed=9)
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "v1"
            # Fake report-like object.
            class FakeReport:
                total = len(pool)
                eligible = len([c for c in pool if c["eligible"]])
                error_count = 0
                warnings = []
                def eligible_by(self, name):
                    from collections import Counter
                    return Counter(str(c.get(name) if name != "subject" else c.get("subject")) for c in pool if c["eligible"])
            # eligible_by expects subject/year/split/type; adapt by monkeypatching distribution not needed.
            # Instead call write functions manually.
            out_dir.mkdir(parents=True, exist_ok=True)
            # Write benchmark
            with (out_dir / "benchmark.jsonl").open("w", encoding="utf-8") as fh:
                for c in selected:
                    fh.write(json.dumps(bb._model_safe(c), ensure_ascii=False) + "\n")
            with (out_dir / "marking_schemes.jsonl").open("w", encoding="utf-8") as fh:
                for c in selected:
                    fh.write(json.dumps(bb._marking_scheme_record(c), ensure_ascii=False) + "\n")
            b_ids = {json.loads(l)["id"] for l in (out_dir / "benchmark.jsonl").read_text().splitlines()}
            m_ids = {json.loads(l)["id"] for l in (out_dir / "marking_schemes.jsonl").read_text().splitlines()}
            self.assertEqual(b_ids, m_ids)
            self.assertEqual(len(b_ids), 20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
