#!/usr/bin/env python3
"""Compare human grades to AI judge grades for CBSE-Bench teacher validation.

Offline, read-only. Does not make API calls.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def load_jsonl(p):
    if not Path(p).exists():
        return []
    return [json.loads(l) for l in Path(p).read_text(encoding="utf-8").splitlines() if l.strip()]


def ai_score(rec):
    # Try common fields.
    for k in ("human_marks", "awarded_marks", "marks", "score"):
        if k in rec and rec.get(k) is not None:
            try:
                return float(rec.get(k))
            except (TypeError, ValueError):
                pass
    return None


def main():
    ap = argparse.ArgumentParser(description="Compare human and AI grades")
    ap.add_argument("--human", required=True, help="Path to human grades JSONL")
    ap.add_argument("--ai", required=True, help="Path to AI grades JSONL")
    ap.add_argument("--tolerance", type=float, default=1.0, help="Within-mark tolerance")
    ap.add_argument("--out", default=None, help="Optional output JSON path")
    args = ap.parse_args()

    human = load_jsonl(args.human)
    ai = load_jsonl(args.ai)

    # Index AI by eval_id then question_id.
    ai_by_eval = {}
    ai_by_q = {}
    for r in ai:
        if r.get("eval_id"):
            ai_by_eval[r.get("eval_id")] = r
        if r.get("question_id"):
            ai_by_q[r.get("question_id")] = r

    pairs = []
    for h in human:
        if h.get("review_status") not in (None, "graded"):
            continue
        hm = h.get("human_marks")
        if hm is None:
            continue
        hm = float(hm)
        ai_rec = ai_by_eval.get(h.get("eval_id")) or ai_by_q.get(h.get("question_id"))
        if ai_rec is None:
            continue
        am = ai_score(ai_rec)
        if am is None:
            continue
        pairs.append((h.get("eval_id"), h.get("question_id"), hm, am))

    n = len(pairs)
    exact = sum(1 for _, _, h, a in pairs if abs(h - a) < 1e-9)
    within = sum(1 for _, _, h, a in pairs if abs(h - a) <= args.tolerance)
    mae = (sum(abs(h - a) for _, _, h, a in pairs) / n) if n else 0.0
    disagreements = [(eid, qid, h, a) for eid, qid, h, a in pairs if abs(h - a) > 1e-9]

    result = {
        "compared": n,
        "exact_agreement": exact,
        "exact_agreement_pct": round(100.0 * exact / n, 2) if n else 0.0,
        "within_one_mark": within,
        "within_one_mark_pct": round(100.0 * within / n, 2) if n else 0.0,
        "mean_absolute_error": round(mae, 4),
        "disagreements": [
            {"eval_id": eid, "question_id": qid, "human": h, "ai": a, "delta": round(abs(h - a), 4)}
            for eid, qid, h, a in disagreements
        ],
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.out:
        Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
PYEOF
python -m py_compile compare_human_ai_grades.py && echo OK