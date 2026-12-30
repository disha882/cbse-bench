"""Mocked concurrent V2 transport: no provider calls or historical writes."""
import json
import threading

import pytest

import ea465_live as live
import ea465_vercel as gateway
import ea465_vercel_concurrent as concurrent
import production_v6 as prod


def _response(body, *, bad=False):
    return {"model": gateway.MODEL, "mock_bad": bad,
            "choices": [{"finish_reason": "stop", "message": {
                "content": "{}", "provider_metadata": {"gateway": {
                    "routing": {"finalProvider": "boundless", "fallbacksAvailable": []},
                    "cost": "0.000001"}}}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11,
                      "completion_tokens_details": {"reasoning_tokens": 0}}}


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "LIVE", tmp_path / "live")
    monkeypatch.setattr(gateway, "BUDGET", tmp_path / "budget.json")
    gateway.BUDGET.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(live, "require_pilot", lambda *args, **kwargs: None)
    monkeypatch.setattr(live, "merged", lambda *args, **kwargs: {})
    release = live.Release().routed("vercel", concurrent.JUDGE_CONFIG)
    names = list(release.jobs["main"])[:3]
    policy = dict(config_sha256=concurrent.CONFIG_SHA256, provider="boundless",
                  model=gateway.MODEL, account="offline-account", verified_source=
                  "https://vercel.com/docs/ai-gateway/rate-limits", approved_by="offline-test",
                  rpm=20, max_concurrent=2)
    return release, names, policy


def test_mocked_success_failure_and_duplicate_free_resume(isolated, monkeypatch):
    release, names, policy = isolated
    by_request = {prod.digest(release.prepare("main", name)[2]): name for name in names}
    sent = []
    guard = threading.Lock()

    def send(body):
        name = by_request[prod.digest(body)]
        with guard:
            sent.append(name)
        return _response(body, bad=name == names[1])

    def evaluate(_release, _phase, _prepared, response, **_kwargs):
        if response["mock_bad"]:
            raise ValueError("incomplete response")
        return "valid", {"timestamp": "2026-12-22T00:00:00+00:00", "awarded_marks": 1.0}

    monkeypatch.setattr(live, "evaluate", evaluate)
    first = concurrent.run_mockable(release, names, send, policy, base=live.LIVE)
    assert first["stopped"] is None and set(first["outcomes"]) == set(names)
    assert sorted(first["outcomes"].values()) == ["failed", "valid", "valid"]
    ledger = gateway.load_budget()
    assert [ledger[concurrent.ticket(n)]["state"] for n in names].count("settled") == 2
    assert ledger[concurrent.ticket(names[1])]["state"] == gateway.BILLED_FAILED
    assert len(list((concurrent.root() / "main" / "completed").glob("*.json"))) == 2
    assert (concurrent.root() / "main" / "recovery_queue" / (names[1]+".json")).is_file()
    assert len(concurrent.production_rows(release, live.LIVE)) == 2
    second = concurrent.run_mockable(release, names, send, policy, base=live.LIVE)
    assert second["outcomes"] == {} and len(sent) == 3


def test_unknown_billing_keeps_reservation_and_claim(isolated):
    release, names, policy = isolated

    def lost(_body):
        raise TimeoutError("unknown send outcome")

    result = concurrent.run_mockable(release, names[:1], lost, policy, base=live.LIVE)
    assert result["stopped"]
    name = names[0]
    assert gateway.load_budget()[concurrent.ticket(name)]["state"] == "reserved"
    assert (concurrent.root() / "main" / "inflight" / (name+".json")).is_file()
    assert concurrent.recover_saved(release, live.LIVE)["unresolved"] == [name]


def test_account_rate_limit_and_retry_after_cooldown(isolated):
    release, names, policy = isolated
    policy = dict(policy, rpm=1)
    concurrent.reserve_case(names[0], release.prepare("main", names[0]), policy,
                            base=live.LIVE, now=1000)
    with pytest.raises(ValueError, match="provider rate cooldown"):
        concurrent.reserve_case(names[1], release.prepare("main", names[1]), policy,
                                base=live.LIVE, now=1001)
    assert len(gateway.load_budget()) == 1


def test_policy_requires_verified_account_limit():
    with pytest.raises(ValueError, match="unverified"):
        concurrent.checked_policy(dict(config_sha256=concurrent.CONFIG_SHA256,
                                       provider="boundless", model=gateway.MODEL,
                                       account="x", rpm=100, max_concurrent=2), "x")


def test_recover_saved_billed_response_without_new_send(isolated, monkeypatch):
    release, names, policy = isolated
    name = names[0]
    prepared = release.prepare("main", name)
    concurrent.reserve_case(name, prepared, policy, base=live.LIVE)
    response = _response(prepared[2])
    live.freeze(concurrent.root() / "main" / "responses" / (name + ".json"),
                json.dumps(response).encode())
    charge = gateway.usage_cost(response, prepared[2])
    ledger = gateway.load_budget()
    ledger[concurrent.ticket(name)].update(state="billed_pending_validation",
                                           amount=charge, usage=response["usage"])
    live.atomic(gateway.BUDGET, ledger)
    monkeypatch.setattr(live, "evaluate", lambda *_args, **_kwargs:
                        ("valid", {"timestamp": "2026-12-22T00:00:00+00:00"}))
    result = concurrent.recover_saved(release, live.LIVE)
    assert result["recovered"] == [(name, "valid")] and not result["unresolved"]
    assert gateway.load_budget()[concurrent.ticket(name)]["state"] == "settled"
    assert (concurrent.root() / "main" / "completed" / (name + ".json")).is_file()


def test_resume_accepts_own_merged_checkpoint(isolated, monkeypatch):
    release, names, policy = isolated
    monkeypatch.setattr(live, "evaluate", lambda *_args, **_kwargs:
                        ("valid", {"timestamp": "2026-12-22T00:00:00+00:00"}))
    sent = []
    def send(body):
        sent.append(body)
        return _response(body)
    assert concurrent.run_mockable(release, names[:1], send, policy)["stopped"] is None
    monkeypatch.setattr(live, "merged", lambda *_args, **_kwargs:
                        concurrent.production_rows(release, live.LIVE))
    again = concurrent.run_mockable(release, names[:1], send, policy)
    assert again["outcomes"] == {} and len(sent) == 1


def test_orphan_reservation_blocks_new_request(isolated):
    release, names, policy = isolated
    concurrent.reserve_case(names[0], release.prepare("main", names[0]), policy)
    (concurrent.root() / "main" / "inflight" / (names[0] + ".json")).unlink()
    with pytest.raises(ValueError, match="orphan concurrent budget reservation"):
        concurrent.reserve_case(names[1], release.prepare("main", names[1]), policy)


def test_provider_429_sets_cooldown_and_retains_uncertain_claim(isolated):
    release, names, policy = isolated
    def rate_limited(_body):
        raise ValueError("HTTP 429 Retry-After 120")
    result = concurrent.run_mockable(release, names[:2], rate_limited,
                                      dict(policy, max_concurrent=1))
    assert result["stopped"]
    state = json.loads((concurrent.root() / "rate_state.json").read_bytes())
    assert state["cooldown_until"] > 0
    assert gateway.load_budget()[concurrent.ticket(names[0])]["state"] == "reserved"
    assert (concurrent.root() / "main" / "inflight" / (names[0] + ".json")).is_file()
