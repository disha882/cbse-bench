import json
main_ids=set(json.loads(l)['id'] for l in open('data/benchmark/v2_main/benchmark.jsonl',encoding='utf-8'))
d=json.load(open('data/proposed_frozen_benchmark_corrections.json',encoding='utf-8'))
excl=[x['question_id'] for x in d['diagram_exclusions_for_verification']]
print('diagram exclusions in main500:', [q for q in excl if q in main_ids])
print('main500 count', len(main_ids))
PYEOF