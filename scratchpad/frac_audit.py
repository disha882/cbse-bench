import json, collections

def load(path): return [json.loads(l) for l in open(path,encoding='utf-8') if l.strip()]

for v in ['v2_scored','v3_full2000','v3_heldout2026']:
    ms=load(f'data/benchmark/{v}/marking_schemes.jsonl')
    bmap={}
    for l in open(f'data/benchmark/{v}/benchmark.jsonl',encoding='utf-8'):
        r=json.loads(l); bmap[r['id']]=r
    # count records with any non-integer step mark
    rec_frac=collections.Counter()
    step_frac_values=collections.Counter()
    subjects_affected=collections.Counter()
    for r in ms:
        bid=r['id']; subj=bmap.get(bid,{}).get('subject','?')
        steps=r.get('marking_scheme') or []
        hasfrac=False
        for s in steps:
            m=float(s.get('marks',0))
            if abs(m-int(m))>1e-9:
                hasfrac=True
                step_frac_values[(subj,round(m,4))]+=1
        if hasfrac:
            rec_frac[subj]+=1
            subjects_affected[subj]+=1
    print(v, 'records with fractional step marks:', sum(rec_frac.values()), dict(rec_frac))
    # total distinct fractional values
    print('  fractional step mark values:')
    for k in sorted(step_frac_values): print('     ',k,step_frac_values[k])
