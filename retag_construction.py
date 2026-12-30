import json, glob, re

PAT = re.compile(r"(^|\n|\)\s|\.\s)(draw|construct)\b|\bconstruct\b", re.I)
n = 0
for f in sorted(glob.glob("data/questions/*maths*.json")):
    qs = json.load(open(f, encoding="utf-8"))
    dirty = False
    for q in qs:
        if q.get("type") in ("mcq", "assertion_reason", "map_or_diagram"):
            continue
        if PAT.search(str(q.get("question", ""))):
            q["type"] = "map_or_diagram"
            q["has_figure"] = True
            print("retagged", f[-18:-5], q["qno"])
            dirty = True
            n += 1
    if dirty:
        open(f, "w", encoding="utf-8").write(json.dumps(qs, indent=1, ensure_ascii=False))
print("total retagged:", n)