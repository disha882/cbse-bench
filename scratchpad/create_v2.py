import json, hashlib, shutil
from pathlib import Path
import collections

ROOT = Path('.').resolve()
V1 = ROOT/'data/recovery/ea465_v7_missing_candidates_20261221_v1'
V2 = ROOT/'data/recovery/ea465_v7_missing_candidates_20261223_v2'
V2.mkdir(parents=True, exist_ok=True)
(V2/'benchmarks').mkdir(exist_ok=True)

# Load missing pairs and root causes
snap = json.loads(Path('scratchpad/missing_scan.json').read_text(encoding='utf-8'))
pair_root = {tuple(k.split('__',1)): v for k,v in snap['pair_root'].items()}
found = snap['found']

# Recoverable pairs (relaxed) and selection
recoverable_pairs = []
for k,v in found.items():
    good = [e for e in v if e['usable'] and e['config']]
    if good:
        recoverable_pairs.append(tuple(k.split('__',1)))
recoverable_set = set(recoverable_pairs)

# genuinely missing = all missing pairs - recoverable
all_pairs = set(pair_root.keys())
genuine = sorted(all_pairs - recoverable_set)

# group by model
by_model = collections.defaultdict(list)
for m,q in genuine:
    by_model[m].append(q)

# model -> provider/model id mapping from registry
import json as J
reg = J.load(open(ROOT/'data/project_tracking/model_registry.json',encoding='utf-8'))
model_info = {}
for m in reg['models']:
    rd = ROOT / Path(m['canonical_run_dir']) / m['canonical_run']
    man = J.load(open(rd/'run_manifest.json',encoding='utf-8'))
    model_info[m['key']] = {
        'provider': man['provider'],
        'model_id': man['model'],
    }

# Map v1 model keys to run dir names used in v1
v1_dirnames = {
 'gemini-3.5-flash-lite': 'gemini-3.5-flash-lite',
 'gemma-4-26b': 'gemma-4-26b',
 'glm-4.7-flash': 'glm-4.7-flash',
 'gpt-oss-120b': 'gpt-oss-120b',
 'gpt-oss-20b': 'gpt-oss-20b',
 'minimax-m3.1-flash': 'minimax-m3.1-flash',
 'mistral-small-3.1': 'mistral-small-3.1',
 'nemotron-lightning': 'nemotron-lightning',
}

# Benchmark question map
qmap = {}
for line in open(ROOT/'data/benchmark/v3_full2000/benchmark.jsonl',encoding='utf-8'):
    if line.strip():
        q=json.loads(line); qmap[q['id']]=q

def sha256_file(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for chunk in iter(lambda:f.read(65536),b''):
            h.update(chunk)
    return h.hexdigest()

# Create benchmarks
runs = []
for model in sorted(by_model):
    qids = sorted(by_model[model])
    bench_path = V2/'benchmarks'/f'{model}__main.jsonl'
    with open(bench_path,'w',encoding='utf-8') as f:
        for qid in qids:
            f.write(json.dumps(qmap[qid], ensure_ascii=False) + '\n')
    bench_hash = sha256_file(bench_path)
    out_dir = f'data/runs/ea465_v7_candidate_recovery/20261223_v2/{v1_dirnames[model]}/main'
    provider = model_info[model]['provider']
    model_id = model_info[model]['model_id']
    runs.append({
        'model_key': model,
        'split': 'main',
        'provider': provider,
        'model_id': model_id,
        'benchmark': bench_path.relative_to(ROOT).as_posix(),
        'benchmark_sha256': bench_hash,
        'output_dir': out_dir,
        'question_ids': qids,
    })

# recovery manifest
manifest = {
    'version': '20261223_v2',
    'v7_pin': '92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22',
    'source': 'frozen V7 missing_candidate ledger (main only; 2026 held-out excluded)',
    'total': len(genuine),
    'offline_recovered': len(recoverable_pairs),
    'genuinely_missing': len(genuine),
    'by_model_split': {f'{m}|main': len(by_model[m]) for m in sorted(by_model)},
    'root_cause_counts': {
        'missing_response': sum(1 for p,rc in pair_root.items() if rc=='missing_response' and p not in recoverable_set),
        'failed_generation': sum(1 for p,rc in pair_root.items() if rc=='failed_generation' and p not in recoverable_set),
        'truncated_response': sum(1 for p,rc in pair_root.items() if rc=='truncated_response' and p not in recoverable_set),
        'invalid_response': sum(1 for p,rc in pair_root.items() if rc=='invalid_response' and p not in recoverable_set),
        'incompatible_provenance': sum(1 for p,rc in pair_root.items() if rc=='incompatible_provenance' and p not in recoverable_set),
    },
    'original_root_cause_counts_all_282': {
        'missing_response': sum(1 for rc in pair_root.values() if rc=='missing_response'),
        'failed_generation': sum(1 for rc in pair_root.values() if rc=='failed_generation'),
        'truncated_response': sum(1 for rc in pair_root.values() if rc=='truncated_response'),
        'invalid_response': sum(1 for rc in pair_root.values() if rc=='invalid_response'),
        'incompatible_provenance': sum(1 for rc in pair_root.values() if rc=='incompatible_provenance'),
    },
    'offline_recovered_by_original_root_cause': dict(collections.Counter(pair_root[p] for p in recoverable_pairs)),
    'note': 'Outputs are candidate recovery sources only; new V7 candidate reconciliation is required before grading. Free-tier only; no live calls made by this script.',
    'runs': runs,
}
(V2/'recovery_manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')

# Root cause report
root_report = {
    'total_missing_candidate_main': 282,
    'offline_recoverable': len(recoverable_pairs),
    'genuinely_missing': len(genuine),
    'by_model': {},
}
for model in sorted(by_model.keys() | set(m for m,_ in all_pairs)):
    qids = sorted(by_model.get(model, []))
    rec = [p for p in recoverable_pairs if p[0]==model]
    root_report['by_model'][model] = {
        'missing_total': len([p for p in all_pairs if p[0]==model]),
        'offline_recovered': len(rec),
        'genuinely_missing': len(qids),
        'original_root_causes': dict(collections.Counter(pair_root[p] for p in all_pairs if p[0]==model)),
    }
(V2/'root_cause_report.json').write_text(json.dumps(root_report, indent=2, ensure_ascii=False), encoding='utf-8')

# Save recovered answers separately
# Select best source per recoverable pair
kind_rank = {'canonical':0,'recovery':1,'diagnostic':2}
recovered_rows = []
for pair in sorted(recoverable_pairs):
    model,qid = pair
    entries = found[f'{model}__{qid}']
    usable = [e for e in entries if e['usable'] and e['config']]
    # classify kind
    def kind_of(e):
        s=e['source'].lower()
        if 'diag' in s: return 'diagnostic'
        if 'recovery' in s: return 'recovery'
        return 'canonical'
    usable.sort(key=lambda e: kind_rank.get(kind_of(e),9))
    chosen = usable[0]
    # read original row
    ap = ROOT / chosen['source']
    lines = ap.read_text(encoding='utf-8').splitlines()
    row = json.loads(lines[chosen['line']-1])
    wrapped = {
        'model': model,
        'question_id': qid,
        'provider': chosen['provider'],
        'model_id': chosen['model_id'],
        'source': chosen['source'],
        'line': chosen['line'],
        'run_dir': chosen['run_dir'],
        'recovery_kind': kind_of(chosen),
        'config': chosen['config'],
        'original_root_cause': pair_root[pair],
        'answer_row': row,
    }
    recovered_rows.append(wrapped)

with open(V2/'recovered_answers.jsonl','w',encoding='utf-8') as f:
    for w in recovered_rows:
        f.write(json.dumps(w, ensure_ascii=False) + '\n')

# Also save just answer rows for potential overlay use
with open(V2/'recovered_answer_rows.jsonl','w',encoding='utf-8') as f:
    for w in recovered_rows:
        f.write(json.dumps(w['answer_row'], ensure_ascii=False) + '\n')

print('V2 created:', V2)
print('genuine missing:', len(genuine))
print('recovered:', len(recovered_rows))
print('by model genuine:', {m:len(qs) for m,qs in by_model.items()})
