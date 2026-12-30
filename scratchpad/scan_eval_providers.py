import json, os, collections
files=[l.strip() for l in open("scratchpad/awarded_files.txt") if l.strip()]
RETAIN={"nvidia","vercel"}
def walk(obj, cb):
    if isinstance(obj, dict):
        if ("question_id" in obj and "evaluated_model_id" in obj):
            cb(obj)
        for v in obj.values(): walk(v, cb)
    elif isinstance(obj, list):
        for v in obj: walk(v, cb)
total_records=0
prov_counter=collections.Counter()
file_provider_sets=collections.defaultdict(set)
mixed=[]
no_provider=[]
multi=[]
for p in files:
    try: text=open(p,encoding="utf-8",errors="replace").read()
    except Exception: continue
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
        except Exception: continue
    def cb(o):
        global total_records
        total_records+=1
        jp=o.get("judge_provider")
        if jp is None:
            prov_counter["<missing>"]+=1
        else:
            prov_counter[str(jp)]+=1
        # track file-level
        key = str(jp) if jp is not None else "<missing>"
        file_provider_sets[p].add(key)
    for o in objs: walk(o,cb)
    ps=file_provider_sets[p]
    if len(ps)==0:
        pass
    if "<missing>" in ps and len(ps)==1:
        no_provider.append(p)
    if len(ps)>1:
        multi.append((p,sorted(ps)))
# mixed provider files among all
mixed=[(p,ps) for p,ps in [(p,file_provider_sets[p]) for p in files] if len(ps)>1]
print("TOTAL EVAL RECORDS:", total_records)
print("PROVIDER COUNTS (records):")
for k,v in prov_counter.most_common():
    print(f"{k}: {v}")
print("FILES WITH NO PROVIDER:", len(no_provider))
print("FILES WITH MULTIPLE PROVIDERS:", len(multi))
print("MIXED FILES LIST:")
for p,ps in multi:
    print(p, ps)
# save
import json as J
J.dump({"total_records":total_records,"provider_counts":dict(prov_counter),"no_provider_files":no_provider,"multi_provider_files":[{"path":p,"providers":ps} for p,ps in multi]}, open("scratchpad/eval_provider_scan.json","w"), indent=2)
