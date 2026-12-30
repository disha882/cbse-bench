"""Read-only generation gap analysis. No files modified."""
import json, sys
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(".")
PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"

# Eligible question ids per model from V7 ledger main
v7_main = {}
p = ROOT / "data/results/ea465_v7" / PIN / "main" / "ledger.jsonl"
for line in p.read_text(encoding="utf-8").splitlines():
    line=line.strip()
    if not line: continue
    try:
        rec=json.loads(line)
        v7_main.setdefault(str(rec.get("model")), []).append(str(rec.get("question_id")))
    except Exception:
        pass

models = sorted(v7_main.keys())

# Explicit dir mapping for model -> run subdirs
dir_map = {
 'gemini-3.5-flash-lite': ['gemini-3.5-flash-lite'],
 'gemma-4-26b': ['gemma-4-26b', 'gemini-gemma-4-26b-a4b-it'],
 'glm-4.7-flash': ['cloudflare/glm-4.7-flash'],
 'gpt-oss-120b': ['groq-openai-gpt-oss-120b'],
 'gpt-oss-20b': ['groq-openai-gpt-oss-20b'],
 'llama-4-scout': ['cloudflare/llama-4-scout'],
 'meta-muse-ember': ['meta-muse-ember-1.1-free'],
 'minimax-m3.1-flash': ['nvidia/minimax-m3.1-flash'],
 'mistral-small-3.1': ['cloudflare/mistral-small-3.1'],
 'nemotron-lightning': ['nvidia/nemotron-3.5-lightning'],
}
print("models:", models)
print("eligible per model:", {m: len(v7_main[m]) for m in models})

# Find all answer files per model (canonical + recovery)
def answer_files_for(model):
    out = []
    runs = ROOT / "data/runs"
    for rel in dir_map.get(model, []):
        base = runs / rel
        if base.is_dir():
            for a in base.rglob("answers.jsonl"):
                out.append(a)
    # recovery dirs: match by model name in path
    rec_root = runs / "ea465_v7_candidate_recovery"
    if rec_root.is_dir():
        for ver in rec_root.iterdir():
            if not ver.is_dir(): continue
            mdir = ver / model
            if mdir.is_dir():
                for a in mdir.rglob("answers.jsonl"):
                    out.append(a)
            # also handle dir names containing model (e.g. gemini-gemma not used)
    # dedup
    seen=set(); uniq=[]
    for a in out:
        if str(a) not in seen:
            seen.add(str(a)); uniq.append(a)
    return uniq

def classify_answer(rec):
    status = rec.get("status")
    ans = rec.get("answer")
    fr = rec.get("finish_reason")
    if status != "success":
        return "failed"
    if not isinstance(ans, str) or not ans.strip():
        return "empty"
    if fr == "length" or rec.get("truncated"):
        return "truncated"
    return "success"

results = {}
for m in models:
    eligible = set(v7_main[m])
    files = answer_files_for(m)
    # build best status per question across all files (prefer success)
    qstatus = {}  # qid -> best status
    file_sources = defaultdict(list)
    for f in files:
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                line=line.strip()
                if not line: continue
                try:
                    rec=json.loads(line)
                except Exception:
                    continue
                qid = rec.get("question_id")
                if qid not in eligible:
                    continue
                st = classify_answer(rec)
                # prefer success over others; if already success keep
                if qid not in qstatus or (qstatus[qid] != "success" and st == "success"):
                    qstatus[qid] = st
                file_sources[qid].append((str(f), st))
        except Exception as e:
            pass
    missing = sorted(q for q in eligible if q not in qstatus)
    failed = sorted(q for q in eligible if qstatus.get(q) == "failed")
    empty = sorted(q for q in eligible if qstatus.get(q) == "empty")
    truncated = sorted(q for q in eligible if qstatus.get(q) == "truncated")
    success = sorted(q for q in eligible if qstatus.get(q) == "success")
    results[m] = {
        "eligible": len(eligible),
        "success": len(success),
        "failed": len(failed),
        "empty": len(empty),
        "truncated": len(truncated),
        "missing": len(missing),
        "answer_files": [str(f) for f in files],
    }
    # save missing/failed/empty/truncated lists
    out_dir = ROOT / "scratchpad" / "gen_recovery" / m
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "missing.json").write_text(json.dumps(missing, indent=2))
    (out_dir / "failed.json").write_text(json.dumps(failed, indent=2))
    (out_dir / "empty.json").write_text(json.dumps(empty, indent=2))
    (out_dir / "truncated.json").write_text(json.dumps(truncated, indent=2))

print(json.dumps(results, indent=2))
(ROOT / "scratchpad" / "gen_recovery" / "summary.json").write_text(json.dumps(results, indent=2))
