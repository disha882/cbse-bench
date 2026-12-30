import json, glob, os, shutil

for f in sorted(glob.glob("data/questions/*.json")):
    if "_english_" in f:
        continue
    if os.path.getsize(f) == 0:
        bk = os.path.join("data/questions_prefix", os.path.basename(f))
        shutil.copy(bk, f)
        print("restored from backup:", f)
    qs = json.load(open(f, encoding="utf-8"))
    for q in qs:
        q["schema"] = 3
    open(f, "w", encoding="utf-8").write(json.dumps(qs, indent=1, ensure_ascii=False))
    print("ok", os.path.basename(f), len(qs))