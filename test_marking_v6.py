import hashlib
import json
import unittest

from auto_marker import apply_rules, build_items, validate_judge_evaluations
from build_marking_v6 import LONG, PARAGRAPH, ROOT as BASE, SCIENCE, SOURCES, TARGETS


ROOT = BASE / "v6_verified_1"


def targets(path):
    with path.open(encoding="utf8") as stream:
        return {row["id"]: row for row in map(json.loads, stream) if row["id"] in TARGETS}


FULL = targets(ROOT / "v6_full2000/marking_schemes.jsonl")


def score(row, award):
    items = build_items(row)
    evaluations = []
    choice = next((i["choice"] for i in items if i["choice"] and award(i)), None)
    answer = "A worked response"
    for item in items:
        attempted = item["choice"] == choice
        marks = award(item)
        evaluations.append(dict(item=item["item"], awarded=marks > 0,
                                attempted=attempted if choice else None,
                                evidence=answer if attempted else None,
                                awarded_marks=marks, reason="Offline fixture"))
    return apply_rules(row, items, validate_judge_evaluations(evaluations, items), answer)[0]


class MarkingV6(unittest.TestCase):
    def test_release(self):
        self.assertEqual(set(FULL), TARGETS)
        for line in (ROOT / "SHA256SUMS").read_text().splitlines():
            digest, name = line.split("  ")
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), digest)
        report = json.loads((ROOT / "integrity.json").read_bytes())
        self.assertEqual(set(report["v6_full2000"]["changed_fields"]), TARGETS)
        for version, source in SOURCES.items():
            folder = ROOT / version
            manifest = json.loads((folder / "manifest.json").read_bytes())
            self.assertEqual(manifest, json.loads((folder / "selection_manifest.json").read_bytes()))
            self.assertEqual(manifest["files"]["marking_schemes.jsonl"], report[version]["expected"])
            self.assertEqual(manifest["selected_count"], report[version]["records"])
            if version != "v6_full2000":
                for qid in manifest["selected_ids"]:
                    self.assertEqual(qid.startswith("2026-"), version == "v6_heldout2026")
            for filename, digest in manifest["files"].items():
                data = (folder / filename).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                if filename == "benchmark.jsonl":
                    self.assertEqual(data, (BASE / source / filename).read_bytes())
            self.assertEqual(targets(folder / "marking_schemes.jsonl"),
                             {k: FULL[k] for k in manifest["selected_ids"] if k in TARGETS})

    def test_short(self):
        for number, count in [(8, 4), (9, 2)]:
            row = FULL[f"2023-english-s4-q{number}"]
            self.assertEqual(row["rules"][0]["select_n"], count)
            self.assertTrue(all(s["marks"] == 0 for s in row["marking_scheme"]))
            self.assertRegex(row["scheme_rule"], r"more than (three|3)")
            self.assertEqual(score(row, lambda i: i["marks"]), 3 * count)
            for part in [r for r in row["rules"] if r.get("label") == "Content"]:
                def partial(i):
                    if i["part"] != part["part"]:
                        return 0
                    return {"Content": 1, "Expression": 0.5}.get(i.get("label"), 0)
                self.assertEqual(score(row, partial), 1.5)
            self.assertEqual(score(row, lambda i: 0 if i["part"] == "(a)" else i["marks"]),
                             count * 3)
        self.assertIn("any two reasons", FULL["2023-english-s4-q8"]["scheme_rule"])

    def test_english_alternatives(self):
        for qid in LONG | {PARAGRAPH}:
            row = FULL[qid]
            expected = ({"Content": 2, "Organisation": 2, "Accuracy": 1}
                        if qid == PARAGRAPH else {"Content": 3, "Expression": 2, "Accuracy": 1})
            for choice in "ab":
                rules = [r for r in row["rules"] if r["choice"] == choice]
                self.assertEqual(len(rules), 3)
                self.assertEqual({r["label"]: r["marks"] for r in rules}, expected)
                self.assertEqual(score(row, lambda i: i["marks"] if i["choice"] == choice else 0),
                                 sum(expected.values()))
                self.assertEqual(score(row, lambda i: 1 if i["choice"] == choice
                                       and i.get("label") == "Content" else 0), 1)
        self.assertIn("if only two", FULL[PARAGRAPH]["scheme_rule"])

    def test_rainbow(self):
        row = FULL[SCIENCE]
        items = [i for i in build_items(row) if i["choice"] == "b"]
        self.assertEqual(len(items), 6)
        for item, phrase in zip(items, ["Diagram", "A - dispersion", "B - internal reflection",
                                        "C - refraction", "water droplets", "behind"]):
            self.assertIn(phrase, item["text"])
            self.assertEqual(score(row, lambda i: i["marks"] if i == item else 0), 0.5)
        for n in (3, 5, 6):
            self.assertEqual(score(row, lambda i: i["marks"] if i in items[:n] else 0), n / 2)
