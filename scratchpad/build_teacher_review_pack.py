"""Build prioritized teacher review pack. Read-only; no grade promotion."""
import json, sys
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(".")
PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
V3 = "boundless_reasoning_low_v3_spans_v1"
V3BASE = ROOT / "data/grades/ea465_v7_live" / PIN / "vercel" / V3

# Load manual review analysis
analysis = json.loads((ROOT/"data/consolidated/verified_phase2/manual_review_analysis.json").read_text())
records = analysis.get("records", [])

# Load schemes
schemes = {}
sp = ROOT / "data/benchmark/v7_full2000/marking_schemes.jsonl"
if sp.is_file():
    for line in sp.read_text(encoding="utf-8").splitlines():
        line=line.strip()
        if not line: continue
        try:
            s=json.loads(line)
            if s.get("id"): schemes[s["id"]]=s
        except Exception:
            pass

# Load questions
questions = {}
qp = ROOT / "data/benchmark/v7_full2000/benchmark.jsonl"
if qp.is_file():
    for line in qp.read_text(encoding="utf-8").splitlines():
        line=line.strip()
        if not line: continue
        try:
            q=json.loads(line)
            if q.get("id"): questions[q["id"]]=q
        except Exception:
            pass

# Build pack entries for genuine teacher adjudication cases
teacher_cases = [r for r in records if r.get("recoverability") == "teacher_adjudication"]

# Priority scoring: internal_or_rule_unverified (OR rule) highest; then insufficient/overlapping evidence; then step_mismatch; then others
priority_rank = {
    "internal_or_rule_unverified": 1,
    "insufficient_attempt_evidence": 2,
    "overlapping_evidence": 3,
    "step_mismatch": 4,
    "consistent_awarded_marks": 5,
    "historical_manual_review": 6,
    "v7_manual_review": 7,
}

def load_v3_checkpoint(name):
    fp = V3BASE / "provisional" / "main" / "completed" / (name + ".json")
    if not fp.is_file(): return None
    try: return json.loads(fp.read_text(encoding="utf-8"))
    except Exception: return None

pack = []
for r in teacher_cases:
    name = r["pair_name"]
    model = r["model"]
    qid = r["question_id"]
    scheme = schemes.get(qid)
    question = questions.get(qid)
    ckpt = load_v3_checkpoint(name) if r.get("stage") == "v3_provisional" else None
    grade = ckpt.get("grade") if isinstance(ckpt, dict) and isinstance(ckpt.get("grade"), dict) else None
    raw = grade.get("raw_judge_response") if isinstance(grade, dict) else None
    # model answer: from V7 ledger? not available; point to run files
    entry = {
        "pair_name": name,
        "model": model,
        "question_id": qid,
        "subject": r.get("subject"),
        "stage": r.get("stage"),
        "root_cause": r.get("root_cause"),
        "priority": priority_rank.get(r.get("root_cause"), 9),
        "awarded_marks": r.get("awarded_marks"),
        "max_marks": r.get("max_marks"),
        "alternative_status": r.get("alternative_status"),
        "alternative_review_reason": r.get("alternative_review_reason"),
        "step_mismatch_count": r.get("step_mismatch_count"),
        "has_saved_judge_response": r.get("has_saved_response"),
        "v7_status": r.get("v7_status"),
        "question": question.get("question") if isinstance(question, dict) else None,
        "official_marking_scheme": scheme,
        "existing_judge_raw_response": raw,
        "judge_awarded_marks": (grade.get("awarded_marks") if isinstance(grade, dict) else None),
        "review_reason": r.get("root_cause"),
        "requires_teacher_decision": True,
    }
    pack.append(entry)

pack.sort(key=lambda e: (e["priority"], e["model"], e["question_id"]))

# Write full pack + high-priority subset
out_dir = ROOT / "data/consolidated/verified_phase2"
out_dir.mkdir(parents=True, exist_ok=True)
# Actually write:
import json as _j
(out_dir / "teacher_review_pack_v2.json").write_text(_j.dumps({
    "version": "teacher_review_pack_v2",
    "total_cases": len(pack),
    "priority_counts": dict(sorted(Counter(e["root_cause"] for e in pack).items())),
    "records": pack,
}, indent=2))
# high priority: internal_or_rule_unverified
hp = [e for e in pack if e["root_cause"] == "internal_or_rule_unverified"]
(out_dir / "teacher_review_pack_v2_high_priority.json").write_text(_j.dumps({
    "version": "teacher_review_pack_v2_high_priority",
    "total_cases": len(hp),
    "records": hp,
}, indent=2))
print("total teacher cases:", len(pack))
print("high priority (OR unverified):", len(hp))
print("priority counts:", dict(sorted(Counter(e["root_cause"] for e in pack).items())))
