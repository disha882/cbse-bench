import json, os
import ea465_live as live
path = 'data/results/ea465_v7/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/main/ledger.jsonl'
rows = [json.loads(l) for l in open(path, encoding='utf-8') if l.strip()]
release = live.Release().routed('vercel', 'boundless_reasoning_low_v3_spans_v1')
queue_names = {r['model'] + '__' + r['question_id'] for r in []}
# queue job names from release
qset = set()
for j in release.jobs['main']:
    # job is a tuple; find name
    pass
# release.jobs main contains prepared? Let's inspect
qset = set(release.jobs['main'].keys())
print('queue size', len(qset))
# ledger pending names
ledger_pending = set()
for r in rows:
    if r.get('status') == 'pending_glm':
        ledger_pending.add(r['model'] + '__' + r['question_id'])
print('ledger pending', len(ledger_pending))
print('in queue not in ledger:', len(qset - ledger_pending))
print('in ledger not in queue:', len(ledger_pending - qset))
print('extra in ledger:', sorted(ledger_pending - qset)[:10])
print('missing from ledger:', sorted(qset - ledger_pending)[:10])