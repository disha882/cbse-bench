import json, os, collections
root="data"
provider_counts=collections.Counter()
model_counts=collections.Counter()
files_with_provider=collections.defaultdict(list)
unknown_files=[]
total_records=0
for dirpath,_,files in os.walk(root):
    for fn in files:
        if not (fn.endswith(".json") or fn.endswith(".jsonl")):
            continue
        p=os.path.join(dirpath,fn)
        try:
            text=open(p,encoding="utf-8",errors="replace").read()
        except Exception:
            continue
        # parse jsonl or json
        objs=[]
        if fn.endswith(".jsonl"):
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
        has_provider=False
        for o in objs:
            if not isinstance(o,dict): continue
            jp=o.get("judge_provider")
            jm=o.get("judge_model_id") or o.get("judge_model")
            if jp is not None:
                has_provider=True
                provider_counts[str(jp)]+=1
                if jm is not None:
                    model_counts[(str(jp),str(jm))]+=1
        if has_provider:
            files_with_provider[os.path.relpath(p,root)].append(len(objs))
print("PROVIDER COUNTS")
for k,v in provider_counts.most_common():
    print(f"{k}: {v}")
print("\nMODEL COUNTS")
for k,v in model_counts.most_common():
    print(f"{k}: {v}")
print("\nFILES WITH PROVIDER:", len(files_with_provider))
# list top dirs
dirs=collections.Counter()
for p in files_with_provider:
    dirs[p.split(os.sep)[0]]+=1
print("BY TOP DIR")
for k,v in dirs.most_common():
    print(k,v)
