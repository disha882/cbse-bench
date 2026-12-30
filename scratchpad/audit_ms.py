import json, collections, math

def load(path):
    return [json.loads(l) for l in open(path,encoding='utf-8') if l.strip()]

for v in ['v2_scored','v3_full2000','v3_heldout2026']:
    ms=load(f'data/benchmark/{v}/marking_schemes.jsonl')
    print('\n===',v,'records',len(ms))
    # subject from benchmark? load benchmark map
    bmap={}
    for l in open(f'data/benchmark/{v}/benchmark.jsonl',encoding='utf-8'):
        r=json.loads(l); bmap[r['id']]=r
    # fraction counts
    frac_counter=collections.Counter()
    rubric_labels=collections.Counter()
    missing_rubric=0
    total_step_sum_mismatch=0
    subjects=collections.Counter()
    for r in ms:
        bid=r['id']
        subj=bmap.get(bid,{}).get('subject','?')
        subjects[subj]+=1
        steps=r.get('marking_scheme') or []
        stepsum=sum(float(s.get('marks',0)) for s in steps)
        marks=float(r.get('marks'))
        # rubric labels
        rules=r.get('rules') or []
        labels=[ (rr.get('label'), rr.get('marks'), rr.get('choice')) for rr in rules if rr.get('kind')=='rubric']
        for lab,mk,ch in labels:
            rubric_labels[(subj,lab)]+=1
        # fractional steps
        for s in steps:
            m=float(s.get('marks',0))
            if abs(m-round(m,2))<1e-9:
                # check if not integer or half
                if not (abs(m-int(m))<1e-9 or abs(m-(int(m)+0.5))<1e-9):
                    frac_counter[(subj,m)]+=1
        # check if org/accuracy rubrics present for english long with marks>=4?
        if subj=='english':
            labs=[l for l,_,_ in labels]
            if 'Organisation of ideas' not in labs or 'Accuracy' not in labs:
                # only count long/letter/paragraph? 
                missing_rubric+=1
    print('subjects',dict(subjects))
    print('rubric labels counts (subject,label):')
    for k in sorted(rubric_labels, key=lambda x:(str(x[0]), str(x[1]))): print('  ',k,rubric_labels[k])
    print('records missing org or accuracy rubric (all english):',missing_rubric)
    print('fractional (non .0/.5) step-mark occurrences:',sum(frac_counter.values()))
    for k in sorted(frac_counter): print('   ',k,frac_counter[k])
