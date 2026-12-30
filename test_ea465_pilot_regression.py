"""Offline regressions for the BeatAPI V2 pilot: reasoning exhaustion, budget,
control semantics and resume dispatch. No provider calls and no real writes."""
import copy
import json
import shutil

import pytest

import ea465_live as live


@pytest.fixture(scope="module")
def release():
    return live.Release()


def reasoning_exhaustion_response(release, name):
    prepared = release.prepare("pilot", name)
    body = prepared[2]
    return dict(
        model=live.beat.MODEL,
        choices=[dict(index=0, finish_reason="length", message=dict(
            role="assistant", content=None, reasoning_content="x" * 100, refusal=None))],
        usage=dict(prompt_tokens=body["max_tokens"] // 4, completion_tokens=4096,
                   total_tokens=4096 + body["max_tokens"] // 4,
                   completion_tokens_details=dict(reasoning_tokens=4095)),
    )


def test_reasoning_exhaustion_is_rejected_and_logged(release, tmp_path, monkeypatch):
    route = release.routed("beatapi")
    name = next(iter(release.jobs["pilot"]))
    route.jobs = dict(route.jobs)
    route.jobs["pilot"] = {name: route.jobs["pilot"][name]}
    response = reasoning_exhaustion_response(route, name)
    assert (response["usage"]["completion_tokens_details"]["reasoning_tokens"] ==
            response["usage"]["completion_tokens"] - 1)
    assert response["choices"][0]["message"]["content"] is None
    with pytest.raises(ValueError, match="incomplete response"):
        live.evaluate(route, "pilot", route.prepare("pilot", name), response)

    monkeypatch.setattr(live.urllib.request, "urlopen",
                        lambda *a, **kw: pytest.fail("network"))
    send = pytest.importorskip("unittest.mock").Mock(return_value=response)
    assert live.execute(route, "pilot", pytest.importorskip("unittest.mock").Mock(),
                        send, tmp_path) == 2
    failures = list((live.route_root(route, tmp_path) / "pilot/failures").glob("*.json"))
    assert len(failures) == 1
    row = json.loads(failures[0].read_bytes())
    assert row["reason"] == "invalid_response"
    assert row["response"]["choices"][0]["finish_reason"] == "length"
    assert row["response"]["usage"]["completion_tokens_details"]["reasoning_tokens"] == 4095
    assert not list((live.route_root(route, tmp_path) / "pilot/completed").glob("*.json"))


def test_pilot_token_budget_and_v2_request_shape(release):
    route = release.routed("beatapi")
    for name in route.jobs["pilot"]:
        x, a, body, estimated = route.prepare("pilot", name)
        assert body["max_tokens"] == 4096
        assert estimated <= 6000
        assert body == live.beat.payload(body)
        assert not {"response_format", "reasoning_effort", "chat_template_kwargs"} & set(body)
        assert live.receipt("pilot", name, (x, a, body, estimated))["reserved"] == estimated


def test_figure_control_semantics_are_locked(release):
    name = "2022-maths-s3-q12__full_correct"
    x = release.jobs["pilot"][name]
    data = json.loads(live.prod.checked(
        live.prod.ROOT / "data/controlled_answers_v5_verified.json", live.CONTROL_SHA))
    row = next(r for r in data if r["case_id"] == name)
    assert x["expected"] == row["expected_marks"] == 4.0 and x["review"] is False
    assert row["label_status"] == "verified" and not row["ambiguous_ground_truth"]
    assert not row["human_review_required"]
    assert row["reason"] == "All five marking-scheme steps satisfied."
    assert row["step_justifications"][0]["awarded"] is True
    scheme = release.audit.schemes[x["question_id"]]
    assert live.prod.digest(scheme) == x["rubric_sha256"]
    route = release.routed("beatapi")
    root = live.route_root(route, live.LIVE)
    current = json.loads((root / "pilot/completed" / (name + ".json")).read_bytes())
    assert current["status"] == "manual_review" and current["grade"]["awarded_marks"] == 3.0
    assert not live.matched(x, current)
    accepted = copy.deepcopy(current)
    accepted["status"] = "valid"
    accepted["grade"].update(awarded_marks=4.0, review_status="ok")
    assert live.matched(x, accepted)


def test_resume_dispatches_only_missing_cases(release, tmp_path, monkeypatch):
    from unittest.mock import Mock

    route = release.routed("beatapi")
    source = tmp_path / "seed"
    source.mkdir()
    local = live.route_root(route, tmp_path) / "pilot/completed"
    local.mkdir(parents=True)
    # Exercise dispatch with an isolated 11-case fixture. Historical provider
    # model IDs in the live pilot differ from the current BeatAPI route and
    # must not be silently restamped to make a replay test pass.
    fixture_names = sorted(release.jobs["pilot"])[:11]
    for name in fixture_names:
        (source / (name + ".json")).write_text(json.dumps({"fixture": name}))
    fixtures = sorted(source.glob("*.json"))
    real_hashes = {p.name: live.prod.sha(p.read_bytes()) for p in fixtures}
    for p in fixtures:
        shutil.copy2(p, local / p.name)
    known = {p.stem for p in fixtures}
    missing = set(release.jobs["pilot"]) - known
    assert len(missing) == 9
    rows = {name: {"status": "valid", "grade": {"awarded_marks": 0}} for name in known}

    # This test isolates scheduler resume behavior; other tests exercise
    # checkpoint provenance and replay validation.
    monkeypatch.setattr(live, "completed", lambda *a, **kw: rows)
    monkeypatch.setattr(live, "evaluate", lambda *a, **kw: ("valid", {}))
    monkeypatch.setattr(live, "pilot_report",
                        lambda rel, mode, done: dict(completed=len(done), expected=20,
                                                     mismatches=[], passed=True))
    send = Mock(side_effect=[{"sentinel": n} for n in range(9)])
    limiter = Mock()
    monkeypatch.setattr(live.urllib.request, "urlopen",
                        lambda *a, **kw: pytest.fail("network"))
    assert live.execute(route, "pilot", limiter, send, tmp_path) == 0
    assert send.call_count == limiter.acquire.call_count == 9
    added = {p.stem for p in local.glob("*.json")} - known
    assert added == missing
    assert all(live.prod.sha((source / n).read_bytes()) == h for n, h in real_hashes.items())
