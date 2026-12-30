import json, os, collections
files=[l.strip() for l in open("scratchpad/jp_files.txt") if l.strip()]
RETAIN={"nvidia","vercel"}
def walk(obj, cb):
    if isinstance(obj, dict):
        if "judge_provider" in obj: cb(obj)
        for v in obj.values(): walk(v, cb)
    elif isinstance(obj, list):
        for v in obj: walk(v, cb)
out=[]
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
    provs=collections.Counter()
    models=collections.Counter()
    def cb(o):
        jp=str(o.get("judge_provider"))
        if jp not in RETAIN:
            provs[jp]+=1
            jm=o.get("judge_model_id") or o.get("judge_model")
            if jm is not None: models[(jp,str(jm))]+=1
    for o in objs: walk(o,cb)
    if provs:
        out.append((p,dict(provs),dict(models)))
# print
for p,pr,mc in sorted(out):
    print(f"{p} | providers={pr} | models={mc}")
print("\nTOTAL FILES:", len(out))
print("TOTAL RECORDS:", sum(sum(pr.values()) for _,pr,_ in out))
# save
import json as J
J.dump([{"path":p,"providers":pr,"models":{f"{a}|{b}":c for (a,b),c in mc.items()}} for p,pr,mc in out], open("scratchpad/nonretained_files.json","w"), indent=2)
