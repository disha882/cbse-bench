"""Build the offline V6 release without replacing any existing directory."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).parent / "data" / "benchmark"
SHORT = {"2023-english-s4-q8", "2023-english-s4-q9"}
LONG = {"2023-english-s4-q10", "2023-english-s4-q11"}
SCIENCE = "2024-science-s2-q31"
PARAGRAPH = "2025-english-s3-q5"
TARGETS = SHORT | LONG | {SCIENCE, PARAGRAPH}
SOURCES = {"v6_full2000": "v5_full2000", "v6_scored": "v4_scored",
           "v6_heldout2026": "v5_heldout2026"}


def correct(row):
    qid = row["id"]
    steps = row["marking_scheme"]
    if qid in SHORT:
        for step in steps:
            step["marks"] = 0
        rules = []
        for rule in row["rules"]:
            if rule.get("select_n"):
                rules.append(rule)
            elif rule.get("kind") == "rubric":
                # apply_rules needs one ordinary group per selectable part.
                group = dict(part=rule["part"], choice="")
                rules.extend([group, dict(rule, label="Content", marks=2),
                              dict(rule, label="Expression", marks=1)])
        row["rules"] = rules
        row["scheme_rule"] = (
            "Per part, use value points as guidance only. Content 2 for a complete "
            "answer or 1 for a partial answer. Expression 1 for effective organisation. "
            "Deduct 0.5 for more than three grammatical or spelling mistakes."
        )
        if qid.endswith("q8"):
            row["scheme_rule"] += " For (c), Content is 1 for baker and 1 for any two reasons."
    elif qid in LONG:
        row["scheme_rule"] += (
            ". Mark one alternative. For Content, use the value points to assess "
            "development of the personal response and justification with evidence. "
            "For Expression, assess structure, sequencing, cohesion and vocabulary. "
            "Mark down if the response does not meet all descriptors of a level. "
            "For Accuracy, assess spelling, punctuation and grammar by whether errors "
            "leave communication clear, mildly impede it or impede it."
        )
    elif qid == SCIENCE:
        labels = {"Label 1": "A - dispersion of light",
                  "Label 2": "B - internal reflection of light",
                  "Label 3": "C - refraction of light"}
        for step in steps:
            if step["choice"] == "b":
                step["step"] = labels.get(step["step"], step["step"])
    elif qid == PARAGRAPH:
        row["scheme_rule"] = (
            "Write an analytical paragraph, not a descriptive one. For either alternative, "
            "Content 2 for all value points given in the question, 1 if only two are "
            "included. Organisation 2 for using the inputs and linking words, formal "
            "tone, functional vocabulary, one paragraph, orderly sequence and effective "
            "style. Accuracy 1 for spelling, punctuation and grammar."
        )
    return row


def build(root=ROOT):
    if any((root / name).exists() for name in SOURCES):
        raise FileExistsError("V6 release already present")
    replacements = {}
    for name, source in SOURCES.items():
        base = root / source
        questions = (base / "benchmark.jsonl").read_bytes()
        ids = [json.loads(line)["id"] for line in questions.splitlines()]
        lines = (base / "marking_schemes.jsonl").read_bytes().splitlines(True)
        seen = set()
        for index, line in enumerate(lines):
            row = json.loads(line)
            qid = row["id"]
            seen.add(qid)
            if qid in TARGETS:
                if source == "v5_full2000":
                    replacements[qid] = (json.dumps(correct(row), ensure_ascii=False)
                                         + "\n").encode()
                lines[index] = replacements[qid]
        if seen != set(ids) or len(seen) != len(lines) or len(ids) != len(lines):
            raise ValueError(f"Unpaired records in {source}")
        if source == "v5_full2000" and replacements.keys() != TARGETS:
            raise ValueError("Missing correction target")
        dest = root / name
        dest.mkdir()
        files = {"benchmark.jsonl": questions, "marking_schemes.jsonl": b"".join(lines)}
        for filename, data in files.items():
            (dest / filename).write_bytes(data)
        manifest = dict(version=name, source=source, selected_count=len(ids),
                        selected_ids=ids, corrected_ids=sorted(TARGETS & seen),
                        files={k: hashlib.sha256(v).hexdigest() for k, v in files.items()})
        for filename in ("manifest.json", "selection_manifest.json"):
            (dest / filename).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    build()
