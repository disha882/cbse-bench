import json, os
import ea465_live as live
import ea465_vercel as v

config = 'boundless_reasoning_low_v3_spans_v1'
release = live.Release().routed('vercel', config)
phase = 'main'
storage_base = live.route_root(release, live.LIVE) / 'provisional'
root = storage_base
ledger_phase = 'provisional_main'
ledger = v.load_budget()
prefix = f'{live.PIN}/{config}/{ledger_phase}/'
names = v.terminal_failed_names(ledger_phase, ledger, config)
print('remaining terminal before:', len(names))

recovered = 0
still_failed = 0
recovered_names = []
for name in sorted(names):
    try:
        prepared = release.prepare(phase, name)
        body = prepared[2]
        resp_path = root / phase / 'responses' / (name + '.json')
        if not resp_path.is_file():
            still_failed += 1; continue
        response = json.loads(resp_path.read_bytes())
        try:
            v.verify(response, body, config=config)
        except Exception:
            still_failed += 1; continue
        try:
            status, grade = live.evaluate(release, phase, prepared, response, config=config)
        except Exception:
            still_failed += 1; continue
        if status not in ('valid', 'manual_review'):
            still_failed += 1; continue
        binding = live.receipt(phase, name, prepared, release)
        completed_path = root / phase / 'completed' / (name + '.json')
        if completed_path.exists():
            still_failed += 1; continue
        record = dict(binding=binding, status=status, grade=grade, response=response)
        live.atomic(completed_path, record)
        with v.budget_lock():
            ledger2 = v.load_budget()
            ticket = prefix + name
            e2 = ledger2.get(ticket)
            if e2 and e2.get('state') == 'billed_failed':
                e2.update(state='settled', status=status, outcome='offline_recovery_post_fix')
                live.atomic(v.BUDGET, ledger2)
        rq = root / phase / 'recovery_queue' / (name + '.json')
        if rq.exists():
            rq.unlink()
        recovered += 1
        recovered_names.append(name)
    except Exception:
        still_failed += 1

print('recovered:', recovered, 'still_failed:', still_failed)