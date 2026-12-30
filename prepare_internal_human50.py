import json, random, hashlib, os
from pathlib import Path
import collections

files={
 'Gemini':'data/runs/gemini-3.5-flash-lite/main500_v2/answers.jsonl',
 'GPT120':'data/runs/groq-openai-gpt-oss-120b/main500/answers.jsonl',
 'GPT20':'data/runs/groq-openai-gpt-oss-20b/main500/answers.jsonl',
 'Mistral':'data/runs/cloudflare/mistral-small-3.1/main500/answers.jsonl',
}
raw={}
for f in [x for x in os.listdir('data/questions') if x.endswith('.json')]:
    for q in json.load(open('data/questions/'+f,encoding='utf-8')):
        raw[q['id']]=q
manifest=json.load(open('data/scored_set_manifest.json',encoding='utf-8'))
scored=set(manifest['subsets']['main500']['eligible_ids'])

def is_subjective(q):
    return q.get('type') not in ('mcq','assertion_reason')

answers_by_model={}
for name,path in files.items():
    rows=[json.loads(l) for l in open(path,encoding='utf-8') if l.strip()]
    answers_by_model[name]={r['question_id']:r for r in rows}

model_quotas={'Gemini':13,'GPT120':13,'GPT20':12,'Mistral':12}
subject_quotas_per_model={
 'Gemini':{'maths':4,'science':3,'sst':3,'english':3},
 'GPT120':{'maths':3,'science':4,'sst':3,'english':3},
 'GPT20':{'maths':3,'science':3,'sst':3,'english':3},
 'Mistral':{'maths':3,'science':3,'sst':3,'english':3},
}
rng=random.Random(20261211)
selected=[]
for model,quota in model_quotas.items():
    for subj,qcount in subject_quotas_per_model[model].items():
        pool=[qid for qid in scored
              if raw[qid]['subject']==subj and is_subjective(raw[qid])
              and qid in answers_by_model[model]
              and answers_by_model[model][qid].get('status')=='success']
        rng.shuffle(pool)
        remaining=list(pool)
        chosen=[]
        seen_types=set(); seen_marks=set()
        while len(chosen)<qcount and remaining:
            best=None; best_gain=-1
            for qid in remaining:
                g=0
                if raw[qid]['type'] not in seen_types: g+=2
                if raw[qid]['marks'] not in seen_marks: g+=1
                if g>best_gain:
                    best_gain=g; best=qid
            if best is None: break
            chosen.append(best)
            remaining.remove(best)
            seen_types.add(raw[best]['type'])
            seen_marks.add(raw[best]['marks'])
        while len(chosen)<qcount and remaining:
            chosen.append(remaining.pop())
        for qid in chosen:
            selected.append((model,qid))

def find_refs(y,subj,series):
    ms_refs=[]; qp_refs=[]
    ms_root=Path(f'data/raw/marking_schema/{y}')
    qp_root=Path(f'data/raw/question_paper/{y}')
    if ms_root.exists():
        for root in ms_root.iterdir():
            if subj.lower().replace('sst','social') in root.name.lower() or subj in root.name.lower():
                ms_refs += [str(p) for p in root.rglob('*') if p.is_file()]
    if qp_root.exists():
        for root in qp_root.iterdir():
            if subj.lower().replace('sst','social') in root.name.lower() or subj in root.name.lower():
                qp_refs += [str(p) for p in root.rglob('*') if p.is_file()]
    def filt(paths):
        out=[p for p in paths if str(series) in Path(p).name]
        return out if out else paths
    return filt(ms_refs), filt(qp_refs)

sample_rows=[]
for idx,(model,qid) in enumerate(selected,1):
    q=raw[qid]
    ans=answers_by_model[model][qid]['answer']
    ms_refs,qp_refs=find_refs(q['year'],q['subject'],q.get('series'))
    eval_id=f"H{idx:03d}"
    sample_rows.append({
        'eval_id':eval_id,
        'question_id':qid,
        'subject':q['subject'],
        'year':q['year'],
        'series':q.get('series'),
        'type':q['type'],
        'max_marks':q['marks'],
        'question':q['question'],
        'candidate_answer':ans,
        'marking_scheme':q.get('marking_scheme',[]),
        'marking_scheme_text':'\n'.join(f"[{i}] part={s.get('part')} choice={s.get('choice')} marks={s.get('marks')}: {s.get('step')}" for i,s in enumerate(q.get('marking_scheme',[]))),
        'rules':q.get('rules',[]),
        'accepts_other_relevant':q.get('accepts_other_relevant',False),
        'source_refs':{'marking_scheme':ms_refs,'question_paper':qp_refs},
        'answer_hash':hashlib.sha256(ans.encode()).hexdigest(),
        'marking_scheme_hash':hashlib.sha256(json.dumps(q.get('marking_scheme',[]),sort_keys=True).encode()).hexdigest(),
    })

out=Path('data/teacher_validation/internal_human50')
out.mkdir(parents=True,exist_ok=True)
with open(out/'sample.jsonl','w',encoding='utf-8') as f:
    for r in sample_rows:
        f.write(json.dumps(r,ensure_ascii=False)+'\n')

idmap={}
for sr,(model,qid) in zip(sample_rows,selected):
    idmap[sr['eval_id']]={'model':model,'question_id':qid,'answer_hash':sr['answer_hash']}
(out/'identity_map.json').write_text(json.dumps(idmap,indent=2),encoding='utf-8')

manifest_out={
 'sample_size':len(sample_rows),
 'seed':20261211,
 'model_quotas':model_quotas,
 'subject_quotas_per_model':subject_quotas_per_model,
 'overall_subject_targets':{'maths':13,'science':13,'sst':12,'english':12},
 'eval_ids':[r['eval_id'] for r in sample_rows],
 'question_ids':[r['question_id'] for r in sample_rows],
 'answer_hashes':{r['eval_id']:r['answer_hash'] for r in sample_rows},
 'marking_scheme_hashes':{r['eval_id']:r['marking_scheme_hash'] for r in sample_rows},
 'source_refs':{r['eval_id']:r['source_refs'] for r in sample_rows},
 'exclusions':['mcq','assertion_reason','diagram-dependent','non-success answers'],
}
(out/'sample_manifest.json').write_text(json.dumps(manifest_out,indent=2),encoding='utf-8')
print('created',len(sample_rows))
