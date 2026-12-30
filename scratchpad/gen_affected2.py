import json, os

flagged = {
    "2024-english-s4-q5","2025-english-s3-q4","2025-english-s3-q5",
    "2022-sst-s4-q6","2023-english-s4-q8","2023-english-s4-q9","2023-english-s4-q10","2023-english-s4-q11",
    "2024-english-s1-q4","2024-science-s2-q31","2026-english-s1-q5","2026-science-s3-q15","2026-science-s4-q16",
}

# Build a lookup of marking schemes -> has_rubric / has_or
ms_lookup = {}
for v in ["v2_scored","v3_full2000","v3_heldout2026"]:
    p = f"data/benchmark/{v}/marking_schemes.jsonl"
    if not os.path.exists(p): continue
    for line in open(p,encoding="utf-8"):
        if not line.strip(): continue
        r = json.loads(line)
        has_rubric = any(x.get("kind")=="rubric" for x in (r.get("rules") or []))
        choices = {s.get("choice") for s in (r.get("marking_scheme") or [])}
        has_or = ("a" in choices and "b" in choices)
        ms_lookup[r["id"]] = {"has_rubric": has_rubric, "has_or": has_or}

affected = []
for root,_,files in os.walk("data"):
    for f in files:
        if f != "scores.jsonl": continue
        p = os.path.join(root,f)
        for line in open(p,encoding="utf-8"):
            line=line.strip()
            if not line: continue
            try: r=json.loads(line)
            except: continue
            qid = r.get("question_id")
            info = ms_lookup.get(qid, {})
            shared = info.get("has_rubric") or info.get("has_or")
            if qid in flagged or shared:
                affected.append({"grade_file":p,"question_id":qid,"evaluated_model":r.get("evaluated_model_id"),
                                 "score":r.get("awarded_marks"),"reason":"flagged" if qid in flagged else "shared_rubric_or"})

seen=set(); uniq=[]
for a in affected:
    k=(a["grade_file"],a["question_id"],a["evaluated_model"])
    if k in seen: continue
    seen.add(k); uniq.append(a)

print("total affected grade records:", len(uniq))
from collections import Counter
reasons=Counter(a["reason"] for a in uniq)
print("by reason:", dict(reasons))
flagged_qs=Counter(a["question_id"] for a in uniq if a["reason"]=="flagged")
print("flagged q count distinct:", len(flagged_qs))
# write
with open("data/affected_grades_for_reevaluation.json","w",encoding="utf-8") as fh:
    json.dump(uniq, fh, indent=2, ensure_ascii=False)
print("written")