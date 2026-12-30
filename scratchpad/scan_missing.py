import json, collections
from pathlib import Path
import sys
sys.path.insert(0, str(Path('.').resolve()))
import ea465_candidates as cand

snap_path = 'data/results/ea465_v7/candidates-36aeeada7b891b948ed91d0b68b8ec042a87a16d019e572a5ea1afc766aaad47.jsonl'
missing_pairs = {}  # model -> set qids
root_causes = collections.Counter()
pair_root = {}  # (model,qid) -> root cause
for line in open(snap_path, encoding='utf-8'):
    if not line.strip():
        continue
    r = json.loads(line)
    if r.get('split') != 'main' or r.get('resolution') not in ('missing','unusable'):
        continue
    model = r['model']
    qid = r['question_id']
    missing_pairs.setdefault(model, set()).add(qid)
    if r['resolution'] == 'missing':
        rc = 'missing_response'
    else:
        # unusable
        fs = [a.get('failure') for a in r.get('attempts',[])]
        if any(f == 'truncated' for f in fs):
            rc = 'truncated_response'
        elif any(f == 'failed' for f in fs):
            rc = 'failed_generation'
        elif any(f == 'mock' for f in fs):
            rc = 'invalid_response'
        elif any(f == 'identity_or_config' for f in fs):
            rc = 'incompatible_provenance'
        elif any(f == 'unverified_blank' for f in fs):
            rc = 'invalid_response'
        else:
            rc = 'invalid_response'
    pair_root[(model,qid)] = rc
    root_causes[rc] += 1

print('models missing counts:')
for m in sorted(missing_pairs):
    print(m, len(missing_pairs[m]))
print('root causes:', dict(root_causes))
print('total pairs:', len(pair_root))

# canonical config per model from registry
import json as J
reg = J.load(open('data/project_tracking/model_registry.json',encoding='utf-8'))
canon_cfg = {}
for m in reg['models']:
    rd = Path(m['canonical_run_dir']) / m['canonical_run']
    man = J.load(open(rd/'run_manifest.json',encoding='utf-8'))
    canon_cfg[m['key']] = {
        'provider': man.get('provider'),
        'model_id': man.get('model'),
        'temperature': man.get('temperature'),
        'max_output_tokens': man.get('max_output_tokens'),
        'reasoning_effort': man.get('reasoning_effort'),
        'thinking_level': man.get('thinking_level'),
    }

# scan all answers.jsonl
all_pairs = set(pair_root.keys())
found = collections.defaultdict(list)  # (model,qid) -> list of candidate dicts
for ap in Path('data').rglob('answers.jsonl'):
    try:
        lines = ap.read_text(encoding='utf-8').splitlines()
    except Exception:
        continue
    # read manifest if exists
    man_path = ap.parent / 'run_manifest.json'
    man = {}
    if man_path.exists():
        try:
            man = J.load(open(man_path,encoding='utf-8'))
        except Exception:
            man = {}
    for idx,line in enumerate(lines,1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        qid = row.get('question_id') or row.get('id')
        model_id = row.get('model_id')
        # map model_id to model key
        model_key = None
        for k,v in canon_cfg.items():
            if v['model_id'] == model_id:
                model_key = k
        if model_key is None:
            # maybe model id not canonical; skip
            continue
        if (model_key,qid) not in all_pairs:
            continue
        fail = cand.failure(row)
        # provenance config
        mc = row.get('model_config') or {}
        prov_ok = (
            row.get('model_id') == canon_cfg[model_key]['model_id'] and
            (row.get('provider') in (None, canon_cfg[model_key]['provider'])) and
            (row.get('returned_model_id') in (None, canon_cfg[model_key]['model_id'])) and
            mc.get('provider') in (None, canon_cfg[model_key]['provider']) and
            mc.get('temperature') in (None, canon_cfg[model_key]['temperature']) and
            mc.get('max_output_tokens') in (None, canon_cfg[model_key]['max_output_tokens']) and
            mc.get('reasoning_effort') in (None, canon_cfg[model_key]['reasoning_effort']) and
            mc.get('thinking_level') in (None, canon_cfg[model_key]['thinking_level'])
        )
        # answer nonempty
        ans = row.get('answer')
        has_answer = isinstance(ans,str) and ans.strip() != ''
        usable = (fail is None) and has_answer
        entry = {
            'source': str(ap.relative_to(Path('.'))),
            'line': idx,
            'run_dir': str(ap.parent.relative_to(Path('.'))),
            'provider': man.get('provider') or row.get('provider'),
            'model_id': model_id,
            'config': mc,
            'failure': fail,
            'usable': usable,
            'prov_ok': prov_ok,
            'manifest_model': man.get('model'),
            'manifest_provider': man.get('provider'),
            'manifest_max_tokens': man.get('max_output_tokens'),
            'manifest_temp': man.get('temperature'),
        }
        found[(model_key,qid)].append(entry)

# Summary
recoverable = 0
prov_mismatch = 0
unusable_found = 0
no_found = 0
for pair,rc in pair_root.items():
    entries = found.get(pair, [])
    # usable & prov_ok
    good = [e for e in entries if e['usable'] and e['prov_ok']]
    if good:
        recoverable += 1
    elif entries:
        # found but not usable/prov
        if any(e['usable'] for e in entries):
            prov_mismatch += 1
        else:
            unusable_found += 1
    else:
        no_found += 1

print('\nOffline scan summary:')
print('total missing pairs:', len(pair_root))
print('recoverable with provenance:', recoverable)
print('usable but provenance mismatch:', prov_mismatch)
print('found only unusable:', unusable_found)
print('no answer found:', no_found)

# per model recoverable
print('\nPer model:')
for model in sorted(missing_pairs):
    rec = sum(1 for (m,q) in pair_root if m==model and any(e['usable'] and e['prov_ok'] for e in found.get((m,q),[])))
    print(model, 'missing', len(missing_pairs[model]), 'recoverable', rec)

# Save found details
out = {
    'pair_root': {f'{m}__{q}': rc for (m,q),rc in pair_root.items()},
    'found': {f'{m}__{q}': v for (m,q),v in found.items()},
    'canon_cfg': canon_cfg,
}
Path('scratchpad/missing_scan.json').write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding='utf-8')
print('\nSaved scratchpad/missing_scan.json')
