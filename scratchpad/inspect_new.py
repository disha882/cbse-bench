import json
p = "data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/vercel/boundless_single_v1/pilot/responses/2023-sst-s2-q34__full_correct.json"
d = json.load(open(p))
c = d["choices"][0]
print("model:", d.get("model"))
print("finish_reason:", c.get("finish_reason"))
print("content repr:", repr(c["message"].get("content"))[:300])
u = d.get("usage", {})
print("usage:", json.dumps(u, indent=2))
print("provider_metadata top:", json.dumps(d.get("provider_metadata"), indent=2)[:500])
md = c["message"].get("provider_metadata")
print("nested meta:", json.dumps(md, indent=2)[:500])