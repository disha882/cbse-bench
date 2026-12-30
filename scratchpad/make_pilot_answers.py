import json, os
from pathlib import Path
base=Path('D:/ai_ready_school/aireadyschool/CBSE-Bench')
bench=[json.loads(l) for l in open(base/'data/benchmark/v2_scored/benchmark.jsonl',encoding='utf-8')]
answers={json.loads(l)['question_id']:json.loads(l) for l in open(base/'data/runs/groq-openai-gpt-oss-120b/main500/answers.jsonl',encoding='utf-8')}
marking=[json.loads(l) for l in open(base/'data/benchmark/v2_scored/marking_schemes.jsonl',encoding='utf-8')]
mark_by_id={m['id']:m for m in marking}

# failed grading cases from gpt-oss-120b main500_scored_v1
failed_ids=set()
try:
    for l in open(base/'data/grades/gpt-oss-120b/main500_scored_v1/scores.jsonl',encoding='utf-8'):
        r=json.loads(l)
        if r.get('review_status') in ('judge_error','invalid_judge_response'):
            failed_ids.add(r['question_id'])
except FileNotFoundError:
    pass
print('failed ids available in bench:', len(failed_ids & {b['id'] for b in bench}))

# select 5 per subject, prioritizing failed cases, covering different types
by_subj={}
for r in bench:
    by_subj.setdefault(r['subject'],[]).append(r)

selected=[]
for s in ['english','maths','science','sst']:
    # prioritize failed
    pool_failed=[r for r in by_subj[s] if r['id'] in failed_ids and r['id'] in answers and answers[r['id']].get('status')=='success']
    pool_ok=[r for r in by_subj[s] if r['id'] not in failed_ids and r['id'] in answers and answers[r['id']].get('status')=='success']
    # diversify types
    chosen=[]
    seen_types=set()
    for r in pool_failed+pool_ok:
        if r['id'] in chosen: continue
        if r['type'] not in seen_types or len(chosen)>=5:
            chosen.append(r['id']); seen_types.add(r['type'])
        if len(chosen)>=5: break
    # fill if needed
    for r in pool_failed+pool_ok:
        if len(chosen)>=5: break
        if r['id'] not in chosen:
            chosen.append(r['id'])
    selected.extend(chosen[:5])

print('selected count', len(selected))
from collections import Counter
print('by subject', Counter(x.split('-')[1] for x in selected))
# type diversity
for qid in selected:
    b=[r for r in bench if r['id']==qid][0]
    print(qid, b['subject'], b['type'])

# write answers subset
os.makedirs(base/'data', exist_ok=True)
with open(base/'data/pilot_answers_20.jsonl','w',encoding='utf-8') as f:
    for qid in selected:
        f.write(json.dumps(answers[qid],ensure_ascii=False)+'\n')

# write subset benchmark + marking schemes
os.makedirs(base/'data/benchmark/pilot20', exist_ok=True)
sub_bench=sorted([r for r in bench if r['id'] in set(selected)], key=lambda x:x['id'])
with open(base/'data/benchmark/pilot20/benchmark.jsonl','w',encoding='utf-8') as f:
    for r in sub_bench: f.write(json.dumps(r,ensure_ascii=False)+'\n')
sub_mark=sorted([m for m in marking if m['id'] in set(selected)], key=lambda x:x['id'])
with open(base/'data/benchmark/pilot20/marking_schemes.jsonl','w',encoding='utf-8') as f:
    for m in sub_mark: f.write(json.dumps(m,ensure_ascii=False)+'\n')
# selection manifest
import hashlib
def sha(p): 
    h=hashlib.sha256()
    for c in open(p,'rb'): h.update(c)
    return h.hexdigest()
manifest={'version':'pilot20','total':len(selected),'selected_ids':selected,
  'files':{'benchmark.jsonl':sha(base/'data/benchmark/pilot20/benchmark.jsonl'),
           'marking_schemes.jsonl':sha(base/'data/benchmark/pilot20/marking_schemes.jsonl')}}
json.dump(manifest, open(base/'data/benchmark/pilot20/selection_manifest.json','w',encoding='utf-8'), indent=2)
print('done')
PYEOF