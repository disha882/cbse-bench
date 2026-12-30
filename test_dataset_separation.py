import json
import unittest
from pathlib import Path

V3_FULL = Path("data/benchmark/v3_full2000/benchmark.jsonl")
V3_FULL_MARKS = Path("data/benchmark/v3_full2000/marking_schemes.jsonl")
V3_HELD = Path("data/benchmark/v3_heldout2026/benchmark.jsonl")
V3_HELD_MARKS = Path("data/benchmark/v3_heldout2026/marking_schemes.jsonl")
V1_BENCH_HASH = "368de583ff3fc72e078f75271e2628bbdcc5b16dc9e361cdac5e4c4ac306a05b"
V1_MARKS_HASH = "aae8f51e364e51f21a31a8867b0b46b598d8198091e02cdacc0fd991fa62a424"


def _ids(path):
    return [json.loads(line)["id"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _main_ids():
    full = set(_ids(V3_FULL))
    held = set(_ids(V3_HELD))
    return sorted(full - held)


def _held_ids():
    return _ids(V3_HELD)


class DatasetSeparationTests(unittest.TestCase):
    def test_main_has_no_2026(self):
        ids = _main_ids()
        self.assertEqual(len(ids), 1670)
        self.assertFalse(any(i.startswith("2026-") for i in ids))

    def test_heldout_only_2026(self):
        ids = _held_ids()
        self.assertTrue(all(i.startswith("2026-") for i in ids))
        self.assertEqual(len(ids), 330)

    def test_no_overlap(self):
        main = set(_main_ids())
        held = set(_held_ids())
        self.assertFalse(main & held)

    def test_union_2000(self):
        main = set(_main_ids())
        held = set(_held_ids())
        self.assertEqual(len(main | held), 2000)

    def test_marking_scheme_ids_match(self):
        for bench_path, marks_path in ((V3_FULL, V3_FULL_MARKS), (V3_HELD, V3_HELD_MARKS)):
            b = {json.loads(l)["id"] for l in bench_path.read_text(encoding="utf-8").splitlines() if l.strip()}
            m = {json.loads(l)["id"] for l in marks_path.read_text(encoding="utf-8").splitlines() if l.strip()}
            self.assertEqual(b, m)

    def test_historical_v1_unchanged(self):
        import hashlib

        def sha(p):
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                for chunk in iter(lambda: fh.read(65536), b""):
                    h.update(chunk)
            return h.hexdigest()

        self.assertEqual(sha(Path("data/benchmark/v1/benchmark.jsonl")), V1_BENCH_HASH)
        self.assertEqual(sha(Path("data/benchmark/v1/marking_schemes.jsonl")), V1_MARKS_HASH)

    def test_counts_reconcile(self):
        main_ids = _main_ids()
        held_ids = _held_ids()
        self.assertEqual(len(main_ids), len(set(main_ids)))
        self.assertEqual(len(held_ids), len(set(held_ids)))

    def test_reproducible_selection(self):
        # Re-running selection with the same seed must be deterministic.
        import build_benchmark as bb
        from pathlib import Path

        report1, candidates1 = bb.load_eligible(Path("data/questions"), Path("data/manifest.csv"))
        selected1 = bb.select_benchmark(candidates1, total=500, seed=42, main_only=True)
        ids1 = [c["id"] for c in selected1]

        report2, candidates2 = bb.load_eligible(Path("data/questions"), Path("data/manifest.csv"))
        selected2 = bb.select_benchmark(candidates2, total=500, seed=42, main_only=True)
        ids2 = [c["id"] for c in selected2]

        self.assertEqual(ids1, ids2)

        # Source hash must match the frozen v3 manifest (no silent drift).
        import json as _json
        manifest = _json.loads(Path("data/benchmark/v3_full2000/selection_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(bb.source_hash(Path("data/questions"), Path("data/manifest.csv")), manifest["source"]["source_hash"])

    def test_v2_source_drift_documented(self):
        # The pre-existing failure was caused by source data drift, not selection logic:
        # v2 source hash dce26... no longer matches current source hash 99e0f...
        import build_benchmark as bb
        from pathlib import Path

        current = bb.source_hash(Path("data/questions"), Path("data/manifest.csv"))
        v2_manifest = json.loads(Path("data/benchmark/v2/selection_manifest.json").read_text(encoding="utf-8"))
        self.assertNotEqual(current, v2_manifest["source"]["source_hash"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
