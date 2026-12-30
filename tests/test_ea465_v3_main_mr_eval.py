import json
from pathlib import Path
from unittest import mock

import ea465_v3_main_mr_eval as mm
import ea465_vercel as gateway


def test_main_mr_run_live_end_to_end_isolated(tmp_path):
    qdata = json.loads(mm.DEFAULT_QUEUE_PATH.read_text(encoding="utf-8"))
    one_item = qdata["items"][0]
    qpath = tmp_path / "queue.json"
    qpath.write_text(json.dumps({"items": [one_item]}), encoding="utf-8")

    fake_ledger = {}
    def fake_load():
        return dict(fake_ledger)
    def fake_reserve(ticket, amount, **updates):
        fake_ledger[ticket] = {"state": "reserved", "amount": amount, **updates}
    def fake_update(ticket, **updates):
        fake_ledger[ticket].update(updates)

    def fake_send(body):
        return {
            "id": "gen-test",
            "model": "zai/glm-5.3-flash",
            "provider": "boundless",
            "choices": [{"message": {"content": json.dumps({
                "per_step_evaluation": [{"step_number": 1, "awarded_marks": 0, "max_marks": 1, "evidence": "none"}],
                "total_awarded_marks": 0,
                "total_max_marks": 1,
                "review_status": "ok",
            })}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
        }

    with mock.patch.object(gateway, "load_budget", side_effect=fake_load), \
         mock.patch.object(gateway, "reserve_persisted", side_effect=fake_reserve), \
         mock.patch.object(gateway, "update_ledger", side_effect=fake_update):
        def fake_send_with_meta(body):
            r = fake_send(body)
            r["usage"]["completion_tokens_details"] = {"reasoning_tokens": 0}
            r["provider_metadata"] = {
                "gateway": {
                    "cost": "0.0001",
                    "routing": {"finalProvider": "boundless", "fallbacksAvailable": []},
                }
            }
            return r
        res = mm.run_live(queue_path=qpath, limit=1, sleep_seconds=0.0, base=tmp_path, send_fn=fake_send_with_meta)
        assert res["processed"] == 1
        assert res.get("settled", 0) + res.get("failed_terminal", 0) == 1
