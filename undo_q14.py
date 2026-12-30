import json
f = "data/questions/2022_maths_s1.json"
qs = json.load(open(f, encoding="utf-8"))
for q in qs:
    if q["qno"] == "14":
        q["type"] = "case_based"
        print("restored", q["qno"], q["type"])
open(f, "w", encoding="utf-8").write(json.dumps(qs, indent=1, ensure_ascii=False))
