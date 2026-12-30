import json

def frac(m):
    m=float(m)
    if abs(m-round(m,2))>1e-9: return False
    if abs(m-int(m))<1e-9: return False
    if abs(m-(int(m)+0.5))<1e-9: return False
    return True

sample=[json.loads(l) for l in open('data/teacher_validation/internal_human50/sample.jsonl',encoding='utf-8')]
frac_ids=[]; missing=[]; orids=[]
for r in sample:
    steps=r.get('marking_scheme',[])
    if any(frac(s.get('marks',0)) for s in steps):
        frac_ids.append(r['eval_id'])
    labels=[rr.get('label') for rr in (r.get('rules') or []) if rr.get('kind')=='rubric']
    has_org=any('rganisation' in str(l) for l in labels); has_acc=any('ccuracy' in str(l) for l in labels)
    if r['subject']=='english' and not (has_org and has_acc):
        missing.append(r['eval_id'])
    if '\nOR\n' in r['question'] or ' OR ' in r['question']:
        orids.append(r['eval_id'])
print('sample',len(sample))
print('fractional:',len(frac_ids), frac_ids)
print('english missing org/acc:',len(missing), missing)
print('OR:',len(orids), orids)
