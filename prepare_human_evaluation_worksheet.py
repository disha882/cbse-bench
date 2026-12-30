#!/usr/bin/env python3
"""Prepare a human evaluation worksheet for the remaining CBSE-Bench teacher-validation cases.

Offline, read-only: reads sample.jsonl and existing human_grades.jsonl, writes a
worksheet for ungraded cases. AI judge scores are intentionally excluded.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SAMPLE = ROOT / "data" / "teacher_validation" / "internal_human50" / "sample.jsonl"
GRADES = ROOT / "data" / "teacher_validation" / "internal_human50" / "human_grades.jsonl"
OUT_CSV = ROOT / "data" / "teacher_validation" / "internal_human50" / "human_worksheet_remaining48.csv"
OUT_JSONL = ROOT / "data" / "teacher_validation" / "internal_human50" / "human_worksheet_remaining48.jsonl"


def load_jsonl(p):
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main():
    sample = load_jsonl(SAMPLE)
    graded_ids = {g.get("eval_id") for g in load_jsonl(GRADES)}
    remaining = [c for c in sample if c.get("eval_id") not in graded_ids]

    rows = []
    for c in remaining:
        rows.append({
            "Case ID": c.get("eval_id"),
            "Question ID": c.get("question_id"),
            "Subject": c.get("subject"),
            "Question type": c.get("type"),
            "Maximum marks": c.get("max_marks"),
            "Question": c.get("question", ""),
            "Candidate answer": c.get("candidate_answer", ""),
            "Official marking scheme": json.dumps(c.get("marking_scheme", []), ensure_ascii=False),
            "Human-awarded marks": "",
            "Human feedback": "",
        })

    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUT_CSV.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else [])
        writer.writeheader()
        writer.writerows(rows)

    with OUT_JSONL.open("w", encoding="utf-8") as fh:
        for c in remaining:
            rec = {
                "eval_id": c.get("eval_id"),
                "question_id": c.get("question_id"),
                "subject": c.get("subject"),
                "type": c.get("type"),
                "max_marks": c.get("max_marks"),
                "question": c.get("question", ""),
                "candidate_answer": c.get("candidate_answer", ""),
                "marking_scheme": c.get("marking_scheme", []),
                "human_marks": None,
                "human_feedback": "",
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"Prepared {len(remaining)} remaining cases -> {OUT_CSV} and {OUT_JSONL}")


if __name__ == "__main__":
    raise SystemExit(main())
