import json, os, glob

flagged = {
    "2024-english-s4-q5","2025-english-s3-q4","2025-english-s3-q5",
    "2022-sst-s4-q6","2023-english-s4-q8","2023-english-s4-q9","2023-english-s4-q10","2023-english-s4-q11",
    "2024-english-s1-q4","2024-science-s2-q31","2026-english-s1-q5","2026-science-s3-q15","2026-science-s4-q16",
}

affected = []
for root,_,files in os.walk("data/grades"):
    for f in files:
        if f != "scores.jsonl":
            continue
        p = os.path.join(root,f)
        for line in open(p,encoding="utf-8"):
            line=line.strip()
            if not line: continue
            try:
                r=json.loads(line)
            except: continue
            qid = r.get("question_id")
            if qid in flagged:
                affected.append({"grade_file":p,"question_id":qid,"evaluated_model":r.get("evaluated_model_id"),"score":r.get("awarded_marks")})

# also runs
for root,_,files in os.walk("data/runs"):
    for f in files:
        if f != "scores.jsonl":
            continue
        p = os.path.join(root,f)
        for line in open(p,encoding="utf-8"):
            line=line.strip()
            if not line: continue
            try:
                r=json.loads(line)
            except: continue
            qid = r.get("question_id")
            if qid in flagged:
                affected.append({"grade_file":p,"question_id":qid,"evaluated_model":r.get("evaluated_model_id"),"score":r.get("awarded_marks")})

# dedupe by file+qid+model
seen=set(); uniq=[]
for a in affected:
    k=(a["grade_file"],a["question_id"],a["evaluated_model"])
    if k in seen: continue
    seen.add(k); uniq.append(a)

print("total affected grade records:", len(uniq))
# group by question
from collections import Counter
c=Counter(a["question_id"] for a in uniq)
for q,n in c.most_common():
    print(q,n)
# write list
with open("data/affected_grades_for_reevaluation.json","w",encoding="utf-8") as fh:
    json.dump(uniq, fh, indent=2, ensure_ascii=False)
print("written")