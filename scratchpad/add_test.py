import re
p="test_ea465_vercel.py"
s=open(p).read()
addition='''

def test_stale_diagnostic_claim_is_retired_for_new_route(tmp_path, monkeypatch):
    import ea465_live as live
    real_root = live.route_root(live.Release().routed("vercel"), live.LIVE)
    source = next((real_root / "diagnostic/responses").glob("*.json"))
    saved = json.loads(source.read_bytes())
    release = live.Release().routed("vercel")
    prepared = release.prepare("diagnostic", source.stem)
    receipt_binding = live.receipt("diagnostic", source.stem, prepared, release)
    status, grade = live.evaluate(release, "diagnostic", prepared, saved)
    ticket = f"{live.PIN}/{gateway.VERSION}/diagnostic/{source.stem}"
    ledger = {ticket: {"state": "settled", "amount": gateway.usage_cost(saved, prepared[2]),
                      "phase": "diagnostic", "request": receipt_binding["request"]}}

    fake_live = tmp_path / "grades"
    fake_budget = tmp_path / "budget.json"
    fake_budget.write_text(json.dumps(ledger), encoding="utf-8")
    monkeypatch.setattr(live, "LIVE", fake_live)
    monkeypatch.setattr(gateway, "BUDGET", fake_budget)

    fake_root = live.route_root(release, fake_live)
    (fake_root / "diagnostic/responses").mkdir(parents=True)
    (fake_root / "diagnostic/completed").mkdir(parents=True)
    live.atomic(fake_root / "diagnostic/responses" / source.name, saved)
    record = {"binding": receipt_binding, "status": status, "grade": grade, "response": saved}
    live.atomic(fake_root / "diagnostic/completed" / source.name, record)
    live.atomic(fake_root / "diagnostic/inflight" / source.name, receipt_binding)

    result = gateway.retire_stale_inflight_claims()
    assert result["retired_count"] == 1
    assert not (fake_root / "diagnostic/inflight" / source.name).exists()
    assert (fake_root / "diagnostic/retired_inflight" / source.name).exists()
    assert gateway.require_no_inflight("diagnostic") is True
    low_release = live.Release().routed("vercel", "boundless_reasoning_low_v1")
    assert gateway.inflight_claims("diagnostic") == []
'''
s += addition
open(p,"w").write(s)
print("done")
