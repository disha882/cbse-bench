import json, os

base = "data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/vercel/boundless_reasoning_low_v3_spans_v1/provisional/main/completed"
n = 0
statuses = {}
total = 0
for fp in os.listdir(base):
    if not fp.endswith(".json"):
        continue
    p = os.path.join(base, fp)
    try:
        rec = json.load(open(p, encoding="utf-8"))
    except Exception as e:
        print("ERR", p, e)
        continue
    total += 1
    st = rec.get("status") if isinstance(rec, dict) else None
    if isinstance(rec, dict) and rec.get("manual_review"):
        st = "manual_review"
    statuses[st] = statuses.get(st, 0) + 1
    if st == "manual_review":
        n += 1
print("manual_review count:", n)
print("statuses:", statuses)
print("total files:", total)
