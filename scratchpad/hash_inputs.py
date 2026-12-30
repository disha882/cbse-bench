import hashlib, json, os
from pathlib import Path

targets = []
for root in ["data/questions", "data/benchmark/v1", "data/benchmark/v2_scored", "data/benchmark/v3_full2000", "data/benchmark/v3_heldout2026", "data/benchmark/v4_scored", "data/benchmark/v4_full2000", "data/benchmark/v4_heldout2026"]:
    if os.path.exists(root):
        for dp,_,files in os.walk(root):
            for f in files:
                targets.append(os.path.join(dp,f))

def sha256_file(p):
    h=hashlib.sha256()
    with open(p,"rb") as fh:
        for c in iter(lambda: fh.read(65536), b""):
            h.update(c)
    return h.hexdigest()

out = {}
for t in sorted(targets):
    out[t] = sha256_file(t)
with open("data/input_hashes_baseline.json","w",encoding="utf-8") as fh:
    json.dump(out, fh, indent=2, sort_keys=True)
print("hashed", len(out), "files")