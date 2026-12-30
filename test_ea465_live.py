import copy
import io
import json
import urllib.error
from unittest.mock import Mock

import pytest
import ea465_live as live


@pytest.fixture(scope="module")
def base():
    return live.Release()


@pytest.fixture
def run(base, monkeypatch):
    monkeypatch.setattr(live.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("network"))
    r = copy.copy(base)
    r.jobs = dict(base.jobs)
    key = "gemini-3.5-flash-lite__2023-science-s4-q26"
    r.jobs["main"] = {key: base.jobs["main"][key]}
    first = next(iter(base.jobs["heldout"]))
    r.jobs["heldout"] = {first: base.jobs["heldout"][first]}
    return r


def response(evals):
    text = json.dumps({"results": [{"question_id": "CASE_1", "evaluations": evals}]})
    return dict(model=live.prod.JUDGE, choices=[dict(finish_reason="stop", message=dict(content=text))],
                usage={"total_tokens": 137})


def grade():
    return response([dict(item=0, awarded=True, awarded_marks=2, attempted=True,
                          evidence="biological magnification", reason="Explains biomagnification")])


def test_resume_and_coverage(run, tmp_path):
    before = live.coverage(run, tmp_path)
    limiter, send = Mock(), Mock(return_value=grade())
    for _ in range(2):
        assert live.execute(run, "main", limiter, send, tmp_path) == 0
    send.assert_called_once()
    body = send.call_args.args[0]
    tokens = len(body["messages"][0]["content"]) // 4 + body["max_tokens"]
    assert body["model"] == "z-ai/glm-5.3-flash" and tokens <= 6000
    limiter.acquire.assert_called_once_with(body["model"], tokens, live.LIMITS)
    limiter.reconcile.assert_called_once_with(body["model"], estimated_tokens=tokens,
                                             actual_tokens=137, limits=live.LIMITS)
    after = live.coverage(run, tmp_path)
    assert before["splits"]["heldout"] == after["splits"]["heldout"]
    a, b = (x["splits"]["main"]["gemini-3.5-flash-lite"] for x in (before, after))
    assert b["earned"] == a["earned"] + 2
    assert b["covered_marks"] == a["covered_marks"] + 2
    assert b["counts"]["valid"] == a["counts"]["valid"] + 1
    assert b["counts"]["pending_glm"] == a["counts"]["pending_glm"] - 1
    assert after["overall_ranking"] is None
    f = next((tmp_path/"main/completed").glob("*.json"))
    row = json.loads(f.read_bytes())
    row["grade"]["awarded_marks"] = 0
    f.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="checkpoint"):
        live.execute(run, "main", limiter, send, tmp_path)
    send.assert_called_once()


def test_heldout_separation(run, tmp_path):
    key = next(iter(run.jobs["heldout"]))
    x = run.jobs["heldout"][key]
    with pytest.raises(ValueError):
        run.candidate(x, "main")
    s = run.audit.schemes[x["question_id"]]
    raw = response([dict(item=t["item"], awarded=False, awarded_marks=0, reason="absent",
                         evidence=None, attempted=False) for t in live.marker.build_items(s)])
    assert live.execute(run, "heldout", Mock(), lambda _: raw, tmp_path) == 0
    assert not live.completed(run, "main", tmp_path)
    assert key in live.completed(run, "heldout", tmp_path)


@pytest.mark.parametrize("problem", ["wrong_model", "length", "missing_item", "fake_quote", "wrong_case"])
def test_reject_failed_grade(run, tmp_path, problem):
    raw = grade()
    c = raw["choices"][0]
    if problem == "wrong_model":
        raw["model"] = "other"
    elif problem == "length":
        c["finish_reason"] = "length"
    elif problem == "missing_item":
        raw = response([])
    else:
        c["message"]["content"] = c["message"]["content"].replace(
            "CASE_1", "CASE_9") if problem == "wrong_case" else c["message"]["content"].replace(
                "biological magnification", "invented quote")
    quota = Mock()
    assert live.execute(run, "main", quota, lambda _: raw, tmp_path) == 2
    quota.reconcile.assert_called_once()
    assert not live.completed(run, "main", tmp_path)
    assert list((tmp_path/"main/failures").glob("*.json"))


@pytest.mark.parametrize("fault,limit", [(TimeoutError(), 2), (OSError(), 2), (ValueError(), 2),
    (urllib.error.HTTPError("unused", 429, "rate limit", {}, io.BytesIO(b"rate limit")), 1)])
def test_breaker(run, tmp_path, fault, limit):
    send = Mock(side_effect=fault)
    quota = Mock()
    assert live.execute(run, "pilot", quota, send, tmp_path) == 2
    assert send.call_count == quota.acquire.call_count == limit
    quota.reconcile.assert_not_called()
    assert not live.completed(run, "pilot", tmp_path)


def test_shared_quota(run, tmp_path):
    state = tmp_path / "isolated.json"
    def limiter():
        return live.QuotaLimiter(state, provider="nvidia", project="default", api_key="fixture")
    assert live.execute(run, "main", limiter(), lambda _: grade(), tmp_path) == 0
    assert limiter().snapshot(live.prod.JUDGE)["requests_today"] == 1
    assert "fixture" not in state.read_text()
    blocked, send = Mock(), Mock()
    blocked.acquire.side_effect = RuntimeError("quota exhausted")
    with pytest.raises(RuntimeError):
        live.execute(run, "pilot", blocked, send, tmp_path)
    send.assert_not_called()


def test_interrupted_send(run, tmp_path):
    with pytest.raises(KeyboardInterrupt):
        live.execute(run, "main", Mock(), Mock(side_effect=KeyboardInterrupt), tmp_path)
    send = Mock(return_value=grade())
    with pytest.raises(ValueError, match="uncertain"):
        live.execute(run, "main", Mock(), send, tmp_path)
    send.assert_not_called()
    assert live.execute(run, "main", Mock(), send, tmp_path, retry_interrupted=True) == 0


def test_disjoint_queues_and_deferred(base):
    for mode in ("main", "heldout"):
        valid = {(x["model"], x["question_id"]) for x in live.prod.rows(
            (live.BASE / mode / "ledger.jsonl").read_bytes()) if x["status"] == "valid"}
        queued = {(x["model"], x["question_id"]) for x in base.jobs[mode].values()}
        assert not valid & queued
        for x in base.deferred[mode]:
            assert (x["model"], x["question_id"]) not in queued
            assert live.payload(base.audit, x["question_id"], base.candidate(x, mode)) == (None, None)


@pytest.mark.parametrize("provider", ["nvidia", "beatapi"])
def test_controlled_pilot(run, tmp_path, provider):
    run = run.routed(provider)
    # Deterministic fixture responses exercise both branch selections, both
    # ambiguous cases, score caps, partial awards and rejection of stale cases.
    responses = []
    for name, x in run.jobs["pilot"].items():
        items = live.marker.build_items(run.audit.schemes[x["question_id"]])
        evidence = {}
        if name.endswith("branch_b"):
            evidence["b"] = "250 + 200 = 450"
        elif name.endswith("both_wrong"):
            evidence = ({"a": "2 computers", "b": "3 computers"} if "maths" in name
                        else {"a": "sound", "b": "rose"})
        elif "q38" in name:
            evidence["a"] = "50 or fewer" if "maths" in name else "Sugar solution"
        evs = []
        for t in items:
            ch, n = t["choice"], t["item"]
            award = name.endswith("full_correct") and ch != "b"
            if name.endswith("both_wrong") or name.endswith("one_formula"):
                award = n == 0
            elif name.endswith("branch_b"):
                award = ch == "b"
            elif name.endswith("two_edits"):
                award = n < 4
            evs.append(dict(item=n, awarded=award, awarded_marks=t["marks"] if award else 0,
                            attempted=ch in evidence if ch else None, evidence=evidence.get(ch),
                            reason="Matches marking point" if award else "No supporting work"))
        responses.append(response(evs))
    if provider == "beatapi":
        for row in responses:
            row["model"] = live.beat.MODEL
        local = live.route_root(run, tmp_path)
        pilot = list(run.jobs["pilot"].values())
        live.freeze(local / ("pilot20-"+live.prod.digest(pilot)+".json"),
                    json.dumps(pilot, indent=2).encode())
    send = Mock(side_effect=responses)
    assert live.execute(run, "pilot", Mock(), send, tmp_path) == 0
    assert send.call_count == 20
    assert not live.completed(run, "main", tmp_path)
    assert not live.completed(run, "heldout", tmp_path)
    done = live.completed(run, "pilot", live.route_root(run, tmp_path))
    assert live.pilot_report(run, "pilot", done)["passed"]
    if provider == "beatapi":
        assert not live.completed(run.routed("nvidia"), "pilot", tmp_path)
        raw = dict(grade(), model=live.beat.MODEL)
        send = Mock(return_value=raw)
        quota = Mock()
        for _ in range(2):
            assert live.execute(run, "main", quota, send, tmp_path) == 0
        send.assert_called_once()
        assert quota.acquire.call_args.args[0] == live.beat.MODEL
        assert quota.acquire.call_args.args[2]["rpm"] == 1
        row, = live.merged(run, "main", tmp_path).values()
        assert row["grade"]["judge_provider"] == "beatapi"
        assert row["grade"]["returned_model_id"] == "glm-5.3-flash-free"
        assert live.coverage(run.routed("nvidia"), tmp_path)["splits"]["main"][
            "gemini-3.5-flash-lite"]["earned"] == run.summary["splits"]["main"]["gemini-3.5-flash-lite"]["earned"] + 2
        assert live.execute(run.routed("nvidia"), "main", Mock(), send, tmp_path) == 0
        send.assert_called_once()
    done.pop(next(iter(done)))
    assert not live.pilot_report(run, "pilot", done)["passed"]


def test_no_implicit_live_or_pilot_bypass(run, monkeypatch, tmp_path):
    monkeypatch.setattr(live, "Release", lambda: run)
    monkeypatch.setattr(live, "LIVE", tmp_path)
    monkeypatch.setattr(live, "QuotaLimiter", lambda *a, **kw: pytest.fail("quota touched"))
    with pytest.raises(SystemExit):
        live.main(["pilot"])
    for mode in ("main", "heldout"):
        with pytest.raises(ValueError, match="pilot incomplete"):
            live.main([mode, "--live", "--confirm-free-tier"])


def test_daily_quota_and_transport(run, monkeypatch, tmp_path):
    quota = Mock()
    quota.acquire.side_effect = live.DailyQuotaExhausted("test")
    send = Mock()
    assert live.execute(run, "diagnostic", quota, send, tmp_path) == 2
    send.assert_not_called()
    body = run.prepare("diagnostic", next(iter(run.jobs["diagnostic"])))[2]
    transport = Mock(return_value=io.BytesIO(json.dumps(grade()).encode()))
    monkeypatch.setattr(live.urllib.request, "urlopen", transport)
    assert live.transmit(body, "fake-key") == grade()
    request = transport.call_args.args[0]
    assert request.full_url == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert json.loads(request.data) == body
    assert transport.call_args.kwargs["timeout"] == 180
    assert "expected_marks" not in body["messages"][0]["content"]


def test_beatapi_free_only_and_cooldown(run, tmp_path, monkeypatch):
    release = run.routed("beatapi")
    transport = live.beat.FreeTransport("fixture", tmp_path / "beatapi")
    opener = Mock()
    monkeypatch.setattr(live.beat.urllib.request, "build_opener", lambda *_: opener)
    name = next(iter(release.jobs["diagnostic"]))
    body = release.prepare("diagnostic", name)[2]
    assert body["model"] == "glm-5.3-flash-free"
    assert "response_format" not in body and "reasoning_effort" not in body
    for bad in (dict(body, model="glm-5.3-flash"), dict(body, fallback="paid")):
        with pytest.raises(ValueError):
            transport.send(bad)
    opener.open.assert_not_called()
    opener.open.side_effect = urllib.error.HTTPError(
        live.beat.ENDPOINT, 429, "rate limit", {"Retry-After": "3600"}, io.BytesIO())
    assert live.execute(release, "diagnostic", transport, transport.send, tmp_path) == 2
    opener.open.assert_called_once()
    req = opener.open.call_args.args[0]
    assert req.full_url == "https://direct.beatapi.io/v1/chat/completions"
    assert req.get_header("Authorization") == "Bearer fixture"
    assert transport.quota.snapshot(live.beat.MODEL)["requests_today"] == 1
    assert live.execute(release, "diagnostic", transport, transport.send, tmp_path) == 2
    opener.open.assert_called_once()
    assert "fixture" not in (tmp_path / "beatapi/quota.json").read_text()


def test_beatapi_gate_and_wrong_response(run, tmp_path):
    route = run.routed("beatapi")
    pilot = list(route.jobs["pilot"].values())
    live.freeze(live.route_root(route, tmp_path) / ("pilot20-"+live.prod.digest(pilot)+".json"),
                json.dumps(pilot, indent=2).encode())
    for mode in ("main", "heldout"):
        with pytest.raises(ValueError, match="pilot incomplete"):
            live.execute(route, mode, Mock(), Mock(), tmp_path)
    x = route.prepare("main", next(iter(route.jobs["main"])))
    for bad in ("glm-5.3-flash", "glm-5.3", live.prod.JUDGE):
        with pytest.raises(ValueError, match="judge identity"):
            live.evaluate(route, "main", x, dict(grade(), model=bad))
    wrong = dict(grade(), model=live.beat.MODEL)
    wrong["choices"][0]["message"]["content"] = ""
    with pytest.raises(ValueError):
        live.evaluate(route, "main", x, wrong)


def test_v2_configuration_hash_and_v1_gate_isolation(run, tmp_path):
    route = run.routed("beatapi")
    name = next(iter(route.jobs["pilot"]))
    prepared = route.prepare("pilot", name)
    receipt = live.receipt("pilot", name, prepared)
    assert receipt["config_version"] == live.beat.CONFIG_VERSION
    assert receipt["request"] == live.prod.digest(prepared[2])
    assert receipt["prompt_sha256"] == "f61962c9ff62786ad4f995e348b6ee60b79f68d81f5f3b2483eda7576c0c7249"
    assert prepared[2]["model"] == "glm-5.3-flash-free"
    assert "reasoning_effort" not in prepared[2] and "chat_template_kwargs" not in prepared[2]
    assert prepared[2]["max_tokens"] == 4096
    assert prepared[2]["stream"] is False
    v1 = tmp_path / "beatapi"
    (v1 / "pilot/completed").mkdir(parents=True)
    (v1 / "pilot/completed" / (name + ".json")).write_text("{}", encoding="utf8")
    assert not live.completed(route, "pilot", live.route_root(route, tmp_path))
    with pytest.raises(ValueError, match="pilot incomplete"):
        live.require_pilot(route, tmp_path)
