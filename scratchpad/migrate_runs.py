import json, os, shutil
from pathlib import Path
base=Path('D:/ai_ready_school/aireadyschool/CBSE-Bench')
v3_hash='ea8350d596a2a4f6ed889abd8971b0211cabce6f2a47309b010cbf0d868bdc46'
v3_bench='data\\\\benchmark\\\\v3_full2000\\\\benchmark.jsonl'

# gemini
src='gemini-3.5-flash-lite/main500_v2'
dst='gemini-3.5-flash-lite/full2000'
os.makedirs(base/'data/runs'/dst, exist_ok=True)
# migrate answers
out=[]
for line in open(base/'data/runs'/src/'answers.jsonl',encoding='utf-8'):
    r=json.loads(line)
    r['run_id']='full2000'
    r['migrated_from']='main500_v2'
    out.append(r)
with open(base/'data/runs'/dst/'answers.jsonl','w',encoding='utf-8') as f:
    for r in out: f.write(json.dumps(r,ensure_ascii=False)+'\n')
# checkpoint
main_ids=[json.loads(l)['question_id'] for l in open(base/'data/runs'/src/'answers.jsonl',encoding='utf-8')]
cp={'completed': main_ids, 'cumulative_cost_usd':0.0, 'cumulative_tokens':287327,
    'benchmark_hash':v3_hash, 'model':'gemini-3.5-flash-lite', 'provider':'gemini',
    'updated_at':'2026-12-10T07:25:04.658672+00:00'}
json.dump(cp, open(base/'data/runs'/dst/'checkpoint.json','w',encoding='utf-8'), indent=2, ensure_ascii=False)
# run manifest (copy from original, adjust)
orig=json.load(open(base/'data/runs'/src/'run_manifest.json',encoding='utf-8'))
manifest=dict(orig)
manifest['benchmark']=v3_bench
manifest['benchmark_hash']=v3_hash
manifest['completed_total']=500
manifest['processed_this_run']=0
manifest['stopped_reason']=None
manifest['started_at']=None
manifest['finished_at']=None
json.dump(manifest, open(base/'data/runs'/dst/'run_manifest.json','w',encoding='utf-8'), indent=2, ensure_ascii=False)
print('gemini migrated', len(out))

# groq 20b
src='groq-openai-gpt-oss-20b/main500'
dst='groq-openai-gpt-oss-20b/full2000'
os.makedirs(base/'data/runs'/dst, exist_ok=True)
out=[]
for line in open(base/'data/runs'/src/'answers.jsonl',encoding='utf-8'):
    r=json.loads(line)
    r['run_id']='full2000'
    r['migrated_from']='main500'
    out.append(r)
with open(base/'data/runs'/dst/'answers.jsonl','w',encoding='utf-8') as f:
    for r in out: f.write(json.dumps(r,ensure_ascii=False)+'\n')
main_ids=[json.loads(l)['question_id'] for l in open(base/'data/runs'/src/'answers.jsonl',encoding='utf-8')]
cp={'completed': main_ids, 'cumulative_cost_usd':0.0, 'cumulative_tokens':380808,
    'benchmark_hash':v3_hash, 'model':'openai/gpt-oss-20b', 'provider':'groq',
    'generation_config': orig if False else json.load(open(base/'data/runs/src/run_manifest.json' if False else base/'data/runs/groq-openai-gpt-oss-20b/main500/run_manifest.json',encoding='utf-8')).get('generation_config'),
    'updated_at':'2026-12-10T11:28:10.558478+00:00'}
json.dump(cp, open(base/'data/runs'/dst/'checkpoint.json','w',encoding='utf-8'), indent=2, ensure_ascii=False)
orig=json.load(open(base/'data/runs/groq-openai-gpt-oss-20b/main500/run_manifest.json',encoding='utf-8'))
manifest=dict(orig)
manifest['benchmark']=v3_bench
manifest['benchmark_hash']=v3_hash
manifest['completed_total']=500
manifest['processed_this_run']=0
manifest['stopped_reason']=None
manifest['started_at']=None
manifest['finished_at']=None
json.dump(manifest, open(base/'data/runs'/dst/'run_manifest.json','w',encoding='utf-8'), indent=2, ensure_ascii=False)
print('groq20 migrated', len(out))

# groq 120b
src='groq-openai-gpt-oss-120b/main500'
dst='groq-openai-gpt-oss-120b/full2000'
os.makedirs(base/'data/runs'/dst, exist_ok=True)
out=[]
for line in open(base/'data/runs'/src/'answers.jsonl',encoding='utf-8'):
    r=json.loads(line)
    r['run_id']='full2000'
    r['migrated_from']='main500'
    out.append(r)
with open(base/'data/runs'/dst/'answers.jsonl','w',encoding='utf-8') as f:
    for r in out: f.write(json.dumps(r,ensure_ascii=False)+'\n')
main_ids=[json.loads(l)['question_id'] for l in open(base/'data/runs'/src/'answers.jsonl',encoding='utf-8')]
orig=json.load(open(base/'data/runs/groq-openai-gpt-oss-120b/main500/run_manifest.json',encoding='utf-8'))
cp={'completed': main_ids, 'cumulative_cost_usd':0.0, 'cumulative_tokens':460436,
    'benchmark_hash':v3_hash, 'model':'openai/gpt-oss-120b', 'provider':'groq',
    'generation_config': orig.get('generation_config'),
    'updated_at':'2026-12-10T11:39:21.186316+00:00'}
json.dump(cp, open(base/'data/runs'/dst/'checkpoint.json','w',encoding='utf-8'), indent=2, ensure_ascii=False)
manifest=dict(orig)
manifest['benchmark']=v3_bench
manifest['benchmark_hash']=v3_hash
manifest['completed_total']=500
manifest['processed_this_run']=0
manifest['stopped_reason']=None
manifest['started_at']=None
manifest['finished_at']=None
json.dump(manifest, open(base/'data/runs'/dst/'run_manifest.json','w',encoding='utf-8'), indent=2, ensure_ascii=False)
print('groq120 migrated', len(out))
