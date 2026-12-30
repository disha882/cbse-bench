import json, auto_marker as am
rec=None
for line in open('data/benchmark/v4_full2000/marking_schemes.jsonl',encoding='utf-8'):
    r=json.loads(line)
    if r['id']=='2025-english-s3-q5':
        rec=r;break
q={'id':rec['id'],'marks':rec['marks'],'type':rec['type'],'question':'Q'}
cand={'question_id':rec['id'],'model_id':'m','answer':'x','status':'success'}
import auto_marker as amm
orig=amm.call_judge
items=amm.build_items(rec)
neval=[{'item':i,'awarded':True,'reason':'ok'} for i in range(len(items))]
amm.call_judge=lambda prompt,**kw:(json.dumps({'evaluations':neval}),{'prompt':1,'completion':1,'total':2})
r=am.score_question(q,rec,cand,judge_model='judge',mock=False)
print('awarded',r['awarded_marks'],'max',r['max_marks'],'review',r['review_status'])
amm.call_judge=orig
