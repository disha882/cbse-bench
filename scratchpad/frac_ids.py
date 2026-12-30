import json
def artificial(m):
    m=float(m)
    if abs(m-int(m))<1e-9: return False
    if abs(m-(int(m)+0.5))<1e-9: return False
    return True
for v in ['v2_scored','v3_full2000','v3_heldout2026']:
    print('===',v)
    for l in open(f'data/benchmark/{v}/marking_schemes.jsonl',encoding='utf-8'):
        r=json.loads(l)
        steps=r.get('marking_scheme',[])
        if any(artificial(s.get('marks',0)) for s in steps):
            print(r['id'])
