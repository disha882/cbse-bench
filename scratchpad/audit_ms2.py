import json, collections

def load(path):
    return [json.loads(l) for l in open(path,encoding='utf-8') if l.strip()]

for v in ['v2_scored','v3_full2000','v3_heldout2026']:
    ms=load(f'data/benchmark/{v}/marking_schemes.jsonl')
    bmap={}
    for l in open(f'data/benchmark/{v}/benchmark.jsonl',encoding='utf-8'):
        r=json.loads(l); bmap[r['id']]=r
    print('\n===',v)
    # English records lacking org/accuracy rubrics, grouped by type and marks
    c=collections.Counter()
    examples=[]
    for r in ms:
        bid=r['id']; rec=bmap.get(bid,{})
        if rec.get('subject')!='english': continue
        rules=r.get('rules') or []
        labels=[rr.get('label') for rr in rules if rr.get('kind')=='rubric']
        has_org = any('rganisation' in str(l) for l in labels)
        has_acc = any('ccuracy' in str(l) for l in labels)
        if not (has_org and has_acc):
            c[(rec.get('type'), r.get('marks'))]+=1
            if len(examples)<10: examples.append((bid, rec.get('type'), r.get('marks'), labels, r.get('marking_scheme',[])[:2]))
    print('English records missing org+accuracy rubrics by (type,marks):')
    for k in sorted(c): print('  ',k,c[k])
    print('total missing:',sum(c.values()))
    print('examples:')
    for e in examples: print('  ',e[0], e[1], e[2], e[3])
