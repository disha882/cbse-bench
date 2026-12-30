import json, os, collections
files=[l.strip() for l in open("scratchpad/jp_files.txt") if l.strip()]
prov_records=collections.Counter()
prov_files=collections.Counter()
model_counts=collections.Counter()
mixed_files=[]
def walk(obj, cb):
    if isinstance(obj, dict):
        if "judge_provider" in obj:
            cb(obj)
        for v in obj.values():
            walk(v, cb)
    elif isinstance(obj, list):
        for v in obj:
            walk(v, cb)
for p in files:
    try:
        text=open(p,encoding="utf-8",errors="replace").read()
    except Exception:
        continue
    objs=[]
    if p.endswith(".jsonl"):
        for line in text.splitlines():
            line=line.strip()
            if line:
                try: objs.append(json.loads(line))
                except: pass
    else:
        try:
            j=json.loads(text)
            if isinstance(j,list): objs=j
            elif isinstance(j,dict): objs=[j]
        except Exception:
            continue
    providers_in_file=[]
    def cb(o):
        jp=str(o.get("judge_provider"))
        prov_records[jp]+=1
        if jp not in providers_in_file:
            providers_in_file.append(jp)
        jm=o.get("judge_model_id") or o.get("judge_model")
        if jm is not None:
            model_counts[(jp,str(jm))]+=1
    for o in objs:
        walk(o, cb)
    for jp in providers_in_file:
        prov_files[jp]+=1
    if len(providers_in_file)>1:
        mixed_files.append(p)
print("RECORDS BY PROVIDER")
for k,v in prov_records.most_common():
    print(f"{k}: {v}")
print("\nFILES BY PROVIDER (file contains that provider)")
for k,v in prov_files.most_common():
    print(f"{k}: {v}")
print("\nMIXED FILES:", len(mixed_files))
for p in mixed_files[:50]:
    print(p)
print("\nMODEL COUNTS")
for k,v in model_counts.most_common():
    print(f"{k}: {v}")
open("scratchpad/mixed_files.txt","w").write("\n".join(mixed_files))
