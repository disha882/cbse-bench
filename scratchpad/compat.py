import json
from pathlib import Path
from collections import Counter

PIN="92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
base=Path("data/results/ea465_v7")/PIN
ledger={}
for split in ("main","heldout"):
    for line in (base/split/"ledger.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip(): continue
        r=json.loads(line)
        ledger[r["model"]+"__"+r["question_id"]]=r

# find vercel main completed checkpoints
vroot=Path("data/grades/ea465_v7_live")/PIN/"vercel"
compat_counter=Counter()
examples=[]
for cfgdir in vroot.iterdir():
    if not cfgdir.is_dir(): continue
    cdir=cfgdir/"main"/"completed"
    if not cdir.is_dir(): continue
    for f in cdir.glob("*.json"):
        name=f.stem
        if name not in ledger: 
            continue
        # only V3 queue pending pairs
        lr=ledger[name]
        if lr.get("status")!="pending_glm":
            continue
        rec=json.loads(f.read_text(encoding="utf-8"))
        g=rec.get("grade",{}) if isinstance(rec,dict) else {}
        prod=g.get("production",{}) if isinstance(g,dict) else {}
        ans_ok = prod.get("answer_sha256")==lr.get("answer_sha256")
        rub_ok = prod.get("rubric_sha256")==lr.get("rubric_sha256") or prod.get("marking_sha256")==lr.get("rubric_sha256")
        ds=prod.get("dataset_sha256")
        compat = ans_ok and rub_ok
        compat_counter[compat]+=1
        if len(examples)<5:
            examples.append((name,cfgdir.name,ans_ok,rub_ok,prod.get("judge_prompt"),prod.get("scoring_engine")))
print("Vercel checkpoints for pending V7 pairs:", sum(compat_counter.values()))
print("compatible (answer+rubric):", compat_counter)
for e in examples:
    print(e)
