import json, os
import ea465_live as live
import ea465_vercel as v
import ea465_source_spans as source_spans

config = 'boundless_reasoning_low_v3_spans_v1'
release = live.Release().routed('vercel', config)
phase = 'main'
storage_base = live.route_root(release, live.LIVE) / 'provisional'
root = storage_base
ledger_phase = 'provisional_main'
ledger = v.load_budget()
prefix = f'{live.PIN}/{config}/{ledger_phase}/'
names = v.terminal_failed_names(ledger_phase, ledger, config)
# only contradictory attempt metadata
targets = []
for n in names:
    ticket = prefix + n
    e = ledger.get(ticket, {})
    if 'contradictory attempt metadata' in str(e.get('reason','')):
        targets.append(n)
print('targets:', len(targets))

recovered = 0
still_failed = 0
errors = []
for name in targets:
    try:
        prepared = release.prepare(phase, name)
        body = prepared[2]
        resp_path = root / phase / 'responses' / (name + '.json')
        if not resp_path.is_file():
            errors.append((name, 'no response')); still_failed += 1; continue
        response = json.loads(resp_path.read_bytes())
        # gateway verify
        try:
            v.verify(response, body, config=config)
        except Exception as e:
            errors.append((name, 'verify: ' + str(e))); still_failed += 1; continue
        charge = v.usage_cost(response, body)
        ticket = prefix + name
        entry = ledger.get(ticket)
        # re-evaluate
        try:
            status, grade = live.evaluate(release, phase, prepared, response, config=config)
        except Exception as e:
            errors.append((name, 'evaluate: ' + str(e)[:80])); still_failed += 1; continue
        if status not in ('valid', 'manual_review'):
            errors.append((name, 'status ' + str(status))); still_failed += 1; continue
        # create checkpoint
        binding = live.receipt(phase, name, prepared, release)
        claim_path = root / phase / 'inflight' / (name + '.json')
        retired_path = root / phase / 'retired_inflight' / (name + '.json')
        completed_path = root / phase / 'completed' / (name + '.json')
        # ensure no duplicate
        if completed_path.exists():
            errors.append((name, 'already completed')); continue
        record = dict(binding=binding, status=status, grade=grade, response=response)
        live.atomic(completed_path, record)
        # settle ledger
        with v.budget_lock():
            ledger2 = v.load_budget()
            e2 = ledger2.get(ticket)
            if e2 and e2.get('state') == 'billed_failed':
                e2.update(state='settled', status=status, outcome='offline_or_metadata_recovery')
                live.atomic(v.BUDGET, ledger2)
        # remove recovery_queue file if present
        rq = root / phase / 'recovery_queue' / (name + '.json')
        if rq.exists():
            rq.unlink()
        recovered += 1
    except Exception as e:
        errors.append((name, 'exc: ' + str(e)[:80])); still_failed += 1

print('recovered:', recovered, 'still_failed:', still_failed)
print('sample errors:', errors[:10])