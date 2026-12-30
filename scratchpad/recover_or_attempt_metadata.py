import json, copy, os
import ea465_live as live
import ea465_vercel as v

# V2 cases: direct saved response
v2cfg = 'boundless_reasoning_low_v2_grouped_v2'
v2release = live.Release().routed('vercel', v2cfg)
v2root = live.route_root(v2release, live.LIVE)
v2phase = 'main'
v2ledger_phase = 'main'
v2names = ["gemini-3.5-flash-lite__2022-science-s2-q5","gemini-3.5-flash-lite__2022-sst-s1-q10","gemini-3.5-flash-lite__2022-sst-s2-q6","gemini-3.5-flash-lite__2022-sst-s2-q9","gemini-3.5-flash-lite__2022-sst-s4-q6","gemini-3.5-flash-lite__2023-english-s2-q10","gemini-3.5-flash-lite__2023-english-s2-q11","gemini-3.5-flash-lite__2023-english-s4-q11","gemini-3.5-flash-lite__2023-english-s5-q11","gemini-3.5-flash-lite__2023-maths-s2-q33","gemini-3.5-flash-lite__2023-maths-s2-q35"]

# V3 case: corrected response
v3cfg = 'boundless_reasoning_low_v3_spans_v1'
v3release = live.Release().routed('vercel', v3cfg)
v3root = live.route_root(v3release, live.LIVE) / 'provisional'
v3phase = 'main'
v3ledger_phase = 'provisional_main'
v3name = 'gemma-4-26b__2023-sst-s2-q31'

recovered = []
deferred = []

with live._FileLock(str(live.LIVE / "writer.lock"), timeout=0):
    ledger = v.load_budget()

    # V2
    for name in sorted(v2names):
        ticket_name = f"{live.PIN}/{v2cfg}/{v2ledger_phase}/{name}"
        ticket = ledger.get(ticket_name)
        if not ticket or ticket.get("state") != v.BILLED_FAILED:
            print('SKIP (not billed_failed):', name); continue
        try:
            prepared = v2release.prepare(v2phase, name)
            body = prepared[2]
            resp_path = v2root / v2phase / "responses" / (name + ".json")
            response = json.loads(resp_path.read_bytes())
            v.verify(response, body, config=v2cfg)
            if ticket.get("amount") != v.usage_cost(response, body):
                raise ValueError("charge mismatch")
            status, grade = live.evaluate(v2release, v2phase, prepared, response, config=v2cfg)
            if status not in ("valid", "manual_review"):
                raise ValueError("status " + str(status))
            binding = live.receipt(v2phase, name, prepared, v2release, config=v2cfg)
            completed_path = v2root / v2phase / "completed" / (name + ".json")
            if completed_path.exists():
                raise ValueError("already completed")
            record = dict(binding=binding, status=status, grade=grade, response=response)
            live.atomic(completed_path, record)
            # settle ledger
            ledger2 = v.load_budget()
            e2 = ledger2.get(ticket_name)
            if e2 and e2.get("state") == v.BILLED_FAILED:
                e2.update(state="settled", status=status, outcome="offline_or_attempt_metadata_recovery")
                live.atomic(v.BUDGET, ledger2)
                ledger[ticket_name] = e2
            rq = v2root / v2phase / "recovery_queue" / (name + ".json")
            if rq.exists():
                rq.unlink()
            recovered.append((v2cfg, name, status))
            print('RECOVERED', name, status)
        except Exception as e:
            deferred.append((v2cfg, name, str(e)[:120]))
            print('DEFERRED', name, str(e)[:120])

    # V3 gemma
    ticket_name = f"{live.PIN}/{v3cfg}/{v3ledger_phase}/{v3name}"
    ticket = ledger.get(ticket_name)
    if ticket and ticket.get("state") == v.BILLED_FAILED:
        try:
            prepared = v3release.prepare(v3phase, v3name)
            body = prepared[2]
            resp_path = v3root / v3phase / "responses" / (v3name + ".json")
            response = json.loads(resp_path.read_bytes())
            parsed = json.loads(response["choices"][0]["message"]["content"])
            for ev in parsed["results"][0]["evaluations"]:
                if ev.get("attempted") is True and not ev.get("evidence_id") and not ev.get("evidence"):
                    ev["attempted"] = False
            corrected = copy.deepcopy(response)
            corrected["choices"][0]["message"]["content"] = json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))
            v.verify(corrected, body, config=v3cfg)
            if ticket.get("amount") != v.usage_cost(corrected, body):
                # charge computed on original response; verify original charge matches original usage
                orig_charge = v.usage_cost(response, body)
                if ticket.get("amount") != orig_charge:
                    raise ValueError("charge mismatch")
            status, grade = live.evaluate(v3release, v3phase, prepared, corrected, config=v3cfg)
            if status not in ("valid", "manual_review"):
                raise ValueError("status " + str(status))
            binding = live.receipt(v3phase, v3name, prepared, v3release, config=v3cfg)
            completed_path = v3root / v3phase / "completed" / (v3name + ".json")
            if completed_path.exists():
                raise ValueError("already completed")
            recovery = dict(method="or_attempt_metadata_normalization_v1",
                            original_response_sha256=v.prod.digest(response),
                            validated_response_sha256=v.prod.digest(corrected))
            record = dict(binding=binding, status=status, grade=grade, response=corrected, recovery=recovery)
            live.atomic(completed_path, record)
            ledger2 = v.load_budget()
            e2 = ledger2.get(ticket_name)
            if e2 and e2.get("state") == v.BILLED_FAILED:
                e2.update(state="settled", status=status, outcome="offline_or_attempt_metadata_recovery", recovery=recovery)
                live.atomic(v.BUDGET, ledger2)
                ledger[ticket_name] = e2
            rq = v3root / v3phase / "recovery_queue" / (v3name + ".json")
            if rq.exists():
                rq.unlink()
            recovered.append((v3cfg, v3name, status))
            print('RECOVERED', v3name, status)
        except Exception as e:
            deferred.append((v3cfg, v3name, str(e)[:120]))
            print('DEFERRED', v3name, str(e)[:120])

print('RECOVERED:', len(recovered))
for r in recovered: print(' ', r)
print('DEFERRED:', len(deferred))
for d in deferred: print(' ', d)
