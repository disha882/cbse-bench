import json, collections, re, validate_dataset as vd

def load(path): return [json.loads(l) for l in open(path,encoding='utf-8') if l.strip()]

for v in ['v2_scored','v3_full2000','v3_heldout2026']:
    ms=load(f'data/benchmark/{v}/marking_schemes.jsonl')
    bmap={}
    for l in open(f'data/benchmark/{v}/benchmark.jsonl',encoding='utf-8'):
        r=json.loads(l); bmap[r['id']]=r
    total=len(ms)
    rule_problem_records=0
    problem_codes=collections.Counter()
    or_untagged=0
    or_records=0
    for r in ms:
        bid=r['id']; rec=bmap.get(bid,{})
        marks=float(rec.get('marks',r.get('marks')))
        steps=r.get('marking_scheme') or []
        rules=r.get('rules') or []
        ar=vd.analyse_rules(steps, [x for x in rules if isinstance(x,dict)], marks)
        if ar.problems:
            rule_problem_records+=1
            for code,msg in ar.problems:
                problem_codes[code]+=1
        qtext=rec.get('question','')
        if re.search(r'(^|\n)\s*OR\s*(\n|$)', qtext, re.IGNORECASE):
            or_records+=1
            choices={s.get('choice') for s in steps}
            if not ({'a','b'} <= choices):
                or_untagged+=1
    print(f'{v}: records={total} rule-problem records={rule_problem_records} or_records={or_records} or_untagged={or_untagged}')
    print('  problem codes:', dict(problem_codes))
