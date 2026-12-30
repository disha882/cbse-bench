import json, collections

def load(path): return [json.loads(l) for l in open(path,encoding='utf-8') if l.strip()]

def artificial(m):
    m=float(m)
    if abs(m-int(m))<1e-9: return False
    if abs(m-(int(m)+0.5))<1e-9: return False
    return True

for v in ['v2_scored','v3_full2000','v3_heldout2026']:
    ms=load(f'data/benchmark/{v}/marking_schemes.jsonl')
    bmap={}
    for l in open(f'data/benchmark/{v}/benchmark.jsonl',encoding='utf-8'):
        r=json.loads(l); bmap[r['id']]=r
    recs=collections.defaultdict(list)
    for r in ms:
        bid=r['id']; subj=bmap.get(bid,{}).get('subject','?')
        steps=r.get('marking_scheme') or []
        if any(artificial(s.get('marks',0)) for s in steps):
            recs[subj].append(bid)
    print(v, 'records with artificial (non-half) fractional step marks:', sum(len(x) for x in recs.values()), {k:len(v) for k,v in recs.items()})
