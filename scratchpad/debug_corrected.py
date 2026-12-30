import json, auto_marker as am
rec=None
for line in open('data/benchmark/v4_full2000/marking_schemes.jsonl',encoding='utf-8'):
    r=json.loads(line)
    if r['id']=='2025-english-s3-q5':
        rec=r;break
q={'id':rec['id'],'marks':rec['marks'],'type':rec['type'],'question':'Q'}
cand={'question_id':rec['id'],'model_id':'m','answer':'x','status':'success'}
items=am.build_items(rec)
print('num items',len(items))
for it in items:
    print(it['item'], it['kind'], it.get('label'), it.get('marks'), it.get('choice'))
evals=[{'item':i,'awarded':True,'reason':'ok'} for i in range(len(items))]
awarded, per_step, rubric_list, review = am.apply_rules(rec, items, evals)
print('awarded',awarded,'review',review)
print('rubric_list',rubric_list)
print('per_step awarded_marks sum', sum(x['awarded_marks'] for x in per_step))
