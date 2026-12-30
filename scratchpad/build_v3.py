import sys, json, random, hashlib
sys.path.insert(0,'D:/ai_ready_school/aireadyschool/CBSE-Bench')
import build_benchmark as bb
from pathlib import Path
from collections import Counter, defaultdict

base=Path('D:/ai_ready_school/aireadyschool/CBSE-Bench')
questions_dir=base/'data/questions'
manifest_path=base/'data/manifest.csv'
out_dir=base/'data/benchmark/v3_full2000'
seed=42
total=2000

# Load eligible candidates
report, candidates = bb.load_eligible(questions_dir, manifest_path)
print('validator total/eligible', report.total, report.eligible)

# Pin main500
main_ids=set(json.loads(l)['id'] for l in open(base/'data/benchmark/v2_main/benchmark.jsonl',encoding='utf-8'))
print('main500', len(main_ids))

# Map id->candidate
by_id={c['id']:c for c in candidates}
missing=[i for i in main_ids if i not in by_id]
print('main ids missing from eligible:', len(missing))

# Pool excluding main
pool=[c for c in candidates if c['id'] not in main_ids and c['eligible']]
# exclude visual (none, but defensive)
pool=[c for c in pool if not (c.get('has_figure') is True)]

# Subject quotas for total 2000
quotas=bb._subject_quotas  # function
# compute main contribution per subject
from collections import Counter
main_subj=Counter(by_id[i]['subject'] for i in main_ids if i in by_id)
print('main by subject', dict(main_subj))

# remaining needed per subject
# English has only 184 eligible total; use all of them. Redistribute remainder.
total_quota={'english':184,'maths':603,'science':607,'sst':606}
remaining_quota={s: total_quota[s]-main_subj.get(s,0) for s in bb.SUBJECTS}
print('total quotas', total_quota)
print('remaining quotas', remaining_quota)
print('sum remaining', sum(remaining_quota.values()))

# Select remaining per subject using type round-robin, seeded
rng=random.Random(seed)
selected_remaining=[]
for s in bb.SUBJECTS:
    k=remaining_quota[s]
    bucket=[c for c in pool if c['subject']==s]
    # deterministic shuffle tie-break then sort by id (bb uses sorted by id in _select_from_pool)
    chosen=bb._select_from_pool(bucket, k)
    if len(chosen)<k:
        raise SystemExit(f'could not select {k} for {s}: got {len(chosen)}')
    selected_remaining.extend(chosen)

# Combine
selected=[by_id[i] for i in main_ids if i in by_id] + selected_remaining
# dedup check
ids=[c['id'] for c in selected]
assert len(ids)==len(set(ids)), 'duplicate ids'
assert len(selected)==total, f'size {len(selected)}'

# sort by id
selected.sort(key=lambda c: c['id'])

# Write outputs
out_dir.mkdir(parents=True, exist_ok=True)
files={
  'benchmark.jsonl': out_dir/'benchmark.jsonl',
  'marking_schemes.jsonl': out_dir/'marking_schemes.jsonl',
}
# force overwrite if exists
for p in files.values():
    if p.exists(): p.unlink()
for extra in ['manifest.json','selection_manifest.json','counts.json']:
    p=out_dir/extra
    if p.exists(): p.unlink()

with files['benchmark.jsonl'].open('w',encoding='utf-8') as fh:
    for c in selected:
        fh.write(json.dumps(bb._model_safe(c), ensure_ascii=False)+'\n')
with files['marking_schemes.jsonl'].open('w',encoding='utf-8') as fh:
    for c in selected:
        fh.write(json.dumps(bb._marking_scheme_record(c), ensure_ascii=False)+'\n')

dist=bb._distribution(selected)
with (out_dir/'counts.json').open('w',encoding='utf-8') as fh:
    json.dump(dist, fh, indent=2, ensure_ascii=False)
    fh.write('\n')

# scoring exclusions = diagram exclusions that are in selected
diag=json.load(open(base/'data/proposed_frozen_benchmark_corrections.json',encoding='utf-8'))
excl_ids=[x['question_id'] for x in diag['diagram_exclusions_for_verification']]
scoring_excl=[q for q in excl_ids if q in set(ids)]
print('scoring exclusions in v3:', len(scoring_excl))

manifest={
  'version': out_dir.name,
  'seed': seed,
  'total_requested': total,
  'selected_count': len(selected),
  'main500_preserved': len(main_ids),
  'additional_selected': len(selected_remaining),
  'selected_ids': [c['id'] for c in selected],
  'distribution': dist,
  'scoring_exclusions': scoring_excl,
  'source': {
    'questions_dir': str(questions_dir),
    'manifest_path': str(manifest_path),
    'source_hash': bb.source_hash(questions_dir, manifest_path),
  },
  'validator': {
    'total': report.total,
    'eligible': report.eligible,
    'errors': report.error_count,
    'warnings': len(report.warnings),
    'eligible_by_subject': dict(sorted(report.eligible_by('subject').items())),
    'eligible_by_split': dict(sorted(report.eligible_by('split').items())),
    'eligible_by_type': dict(sorted(report.eligible_by('type').items())),
  },
  'files': {
    'benchmark.jsonl': bb.sha256_file(files['benchmark.jsonl']),
    'marking_schemes.jsonl': bb.sha256_file(files['marking_schemes.jsonl']),
  },
}
# add hashes for manifest itself later
with (out_dir/'manifest.json').open('w',encoding='utf-8') as fh:
    json.dump(manifest, fh, indent=2, ensure_ascii=False)
    fh.write('\n')
# also write selection_manifest.json for compatibility
with (out_dir/'selection_manifest.json').open('w',encoding='utf-8') as fh:
    json.dump(manifest, fh, indent=2, ensure_ascii=False)
    fh.write('\n')

print('wrote', len(selected), 'to', out_dir)
print(json.dumps(dist, indent=2))
