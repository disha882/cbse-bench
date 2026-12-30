import json
from pathlib import Path
from collections import Counter
PIN="92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
d=Path("data/grades/ea465_v7_live")/PIN/"vercel"/"boundless_reasoning_low_v3_spans_v1"/"provisional"/"main"/"completed"
files=list(d.glob("*.json"))
print("total files", len(files))
c=Counter()
for f in files:
    r=json.loads(f.read_text(encoding="utf-8"))
    st=r.get("status")
    if r.get("manual_review"): st="manual_review"
    c[st]+=1
print(c)
# by model prefix glm
glm=[f for f in files if f.stem.startswith("glm-4.7-flash__")]
print("glm files", len(glm))
