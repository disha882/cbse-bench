import os, json, hashlib, collections, re
ROOT="."
PROPOSED=[
 "data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/beatapi",
 "data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/groq",
 "data/grades/ea465_v7_alt_judge",
 "data/grades/mock/controlled_v4",
 "data/grades/gpt-oss-120b/gemini-3.5-flash-lite_initial",
 "data/runs/controlled_evaluation/gemini-3.1-flash-lite",
 "data/runs/scores/zai-org",
 "data/results/attempt_detection_pilot_gonkabroker",
 "data/results/attempt_detection_pilot_orcarouter",
]
RETAIN={"nvidia","vercel"}
NONRETAIN={"gemini","groq","beatapi","gonkabroker","orcarouter"}
def sha256_file(p):
    h=hashlib.sha256()
    with open(p,"rb") as f:
        for chunk in iter(lambda:f.read(65536),b""):
            h.update(chunk)
    return h.hexdigest()
def size(p): return os.path.getsize(p)
def walk_json_values(obj, cb):
    if isinstance(obj, dict):
        for k,v in obj.items():
            cb(k,v)
            walk_json_values(v, cb)
    elif isinstance(obj, list):
        for v in obj: walk_json_values(v, cb)
def provider_evidence(p):
    # returns (set of providers, list evidence strings)
    provs=set()
    ev=[]
    # path-based
    low=p.lower().replace("\\","/")
    for pr in NONRETAIN|RETAIN:
        if f"/{pr}/" in low or low.startswith(pr+"/") or f"_{pr}" in low:
            # only add if directory/file name contains provider token as segment-ish
            pass
    # explicit path tokens
    for token in ["beatapi","groq","gonkabroker","orcarouter","gemini"]:
        if token in low.split("/"):
            provs.add(token if token!="gonkabroker" else "gonkabroker")
    # content
    try:
        text=open(p,encoding="utf-8",errors="replace").read()
    except Exception:
        return provs, ev
    # try json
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
            objs=[]
    found_jp=set()
    found_provider=set()
    def cb(k,v):
        nonlocal found_jp, found_provider
        if k=="judge_provider" and isinstance(v,str):
            found_jp.add(v)
        if k=="provider" and isinstance(v,str):
            found_provider.add(v)
    for o in objs:
        walk_json_values(o, cb)
    # also regex for provider strings
    for m in re.finditer(r'"judge_provider"\s*:\s*"([^"]+)"', text):
        found_jp.add(m.group(1))
    for m in re.finditer(r'"provider"\s*:\s*"([^"]+)"', text):
        found_provider.add(m.group(1))
    if found_jp:
        provs |= found_jp
        ev.append("judge_provider="+",".join(sorted(found_jp)))
    if found_provider:
        provs |= found_provider
        ev.append("provider="+",".join(sorted(found_provider)))
    if not ev:
        # fallback path token
        for token in ["beatapi","groq","gonkabroker","orcarouter","gemini"]:
            if token in low:
                provs.add("gonkabroker" if token=="gonkabroker" else token)
                ev.append("path contains "+token)
                break
    return provs, ev
def is_excluded(p, provs):
    low=p.lower().replace("\\","/")
    base=os.path.basename(p)
    reasons=[]
    if any(x in low for x in ["/answers.jsonl","/benchmark.jsonl","/marking_schemes.jsonl"]) or base in ("answers.jsonl","benchmark.jsonl","marking_schemes.jsonl"):
        reasons.append("generated answer or shared benchmark/marking scheme")
    if base.endswith(".lock") or "/inflight/" in low or base=="next_request.json":
        reasons.append("active-run state or lock")
    if any(x in base for x in ("quota","session_usage")):
        reasons.append("budget or quota state")
    if "quota_state" in base or "session_usage" in base:
        reasons.append("budget or quota state")
    # unknown/mixed handled separately
    if not (provs & NONRETAIN) or (provs - (NONRETAIN|RETAIN)):
        # if no known provider or unknown provider
        if not (provs & (NONRETAIN|RETAIN)):
            reasons.append("provider cannot be established")
    if len(provs & NONRETAIN)>1 or (provs & RETAIN and provs & NONRETAIN):
        reasons.append("mixed provider")
    # generated answers anywhere
    if base.endswith(".jsonl") and "answers" in base:
        reasons.append("generated answer")
    return reasons
# load code text
code_files=[]
for dirpath,_,files in os.walk("."):
    if any(x in dirpath for x in (".git","__pycache__","scratchpad","data","archive")): continue
    for fn in files:
        if fn.endswith(".py"):
            code_files.append(os.path.join(dirpath,fn))
code_text={}
for cf in code_files:
    try:
        code_text[cf]=open(cf,encoding="utf-8",errors="replace").read()
    except Exception:
        code_text[cf]=""
def deps_for(rel):
    out=[]
    for cf,txt in code_text.items():
        if rel in txt:
            out.append(cf)
    return out
rows=[]
for rootdir in PROPOSED:
    for dirpath,_,files in os.walk(rootdir):
        for fn in files:
            p=os.path.join(dirpath,fn)
            rel=p.replace("\\","/")
            provs,ev=provider_evidence(p)
            reasons=is_excluded(p,provs)
            # mixed check based on multiple distinct nonretain? 
            mixed = len(provs & NONRETAIN)>1 or (provs & RETAIN and provs & NONRETAIN)
            unknown = not (provs & (NONRETAIN|RETAIN))
            # include if nonretain provider, no exclude reasons, not mixed/unknown
            include = (provs & NONRETAIN) and not reasons and not mixed and not unknown
            # exclude generated/shared if path contains input/answers
            if "/input/" in rel.replace("\\","/"):
                if "answers" in rel or "benchmark" in rel or "marking_schemes" in rel:
                    reasons.append("generated answer or shared benchmark/marking scheme")
                    include=False
            # quota/lock already
            deps=deps_for(rel)
            rows.append({
                "path": rel,
                "provider": sorted(list(provs)),
                "provider_evidence": ev,
                "size_bytes": size(p),
                "sha256": sha256_file(p),
                "classification": os.path.splitext(fn)[1],
                "mixed": mixed,
                "unknown_provider": unknown,
                "excluded": (not include),
                "exclude_reasons": reasons,
                "dependencies": deps,
            })
# write manifest
out_dir="data/recovery/provider_cleanup_20261223"
os.makedirs(out_dir, exist_ok=True)
manifest_path=os.path.join(out_dir,"file_manifest.json")
def _convert(o):
    if isinstance(o, set): return sorted(list(o))
    if isinstance(o, dict): return {k:_convert(v) for k,v in o.items()}
    if isinstance(o, list): return [_convert(v) for v in o]
    return o
json.dump(_convert({"proposed_directories":PROPOSED, "files":rows}), open(manifest_path,"w"), indent=2)
# summary
inc=[r for r in rows if not r["excluded"]]
exc=[r for r in rows if r["excluded"]]
print("TOTAL FILES:", len(rows))
print("INCLUDED CANDIDATES:", len(inc))
print("EXCLUDED:", len(exc))
from collections import Counter
print("INCLUDED BY PROVIDER:")
c=Counter()
for r in inc:
    for pr in r["provider"]:
        if pr in NONRETAIN: c[pr]+=1
print(dict(c))
print("EXCLUDED REASONS:")
rc=Counter()
for r in exc:
    for reason in r["exclude_reasons"]:
        rc[reason]+=1
print(dict(rc))
print("Manifest:", manifest_path)