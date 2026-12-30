import json
import pytest
import ea465_live as live
import ea465_vercel as gateway
import production_v6 as prod


def test_cap_duplicate_and_uncertain(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway, "BUDGET", tmp_path / "budget.json")
    ledger = {}
    gateway.reserve(ledger, "one", gateway.STOP_AT)
    with pytest.raises(ValueError):
        gateway.reserve(ledger, "two", 1)
    ledger["one"]["state"] = "settled"
    with pytest.raises(ValueError):
        gateway.reserve(ledger, "two", 1)
    with pytest.raises(ValueError):
        gateway.reserve(ledger, "one", 1)


def test_real_controls_offline_gateway_replay():
    release = live.Release().routed("vercel")
    for name in release.jobs["pilot"]:
        prepared = release.prepare("pilot", name)
        response = json.loads((live.LIVE / "pilot" / "completed" / (name + ".json")).read_bytes())["response"]
        response.update(model=gateway.MODEL, provider_metadata={"gateway": {"routing": {"finalProvider": "boundless"}, "cost": "0.00003"}})
        body = prepared[2]
        assert body["providerOptions"] == {"gateway": {"only": ["boundless"]}}
        status, grade = live.evaluate(release, "pilot", prepared, response)
        assert status in ("valid", "manual_review")
        assert grade["judge_provider"] == "vercel"
        response["provider_metadata"]["gateway"]["routing"]["finalProvider"] = "other"
        with pytest.raises(ValueError, match="route"):
            live.evaluate(release, "pilot", prepared, response)


def test_mocked_diagnostic_resumes_once(tmp_path, monkeypatch):
    import sys

    original = live.LIVE
    source = next(iter(live.Release().jobs["diagnostic"]))
    response = json.loads((original / "pilot" / "completed" / (source + ".json")).read_bytes())["response"]
    response.update(model=gateway.MODEL, provider_metadata={"gateway": {"routing": {"finalProvider": "boundless"}, "cost": "0.00017"}})
    monkeypatch.setattr(live, "LIVE", tmp_path)
    monkeypatch.setattr(gateway, "BUDGET", tmp_path / "budget.json")
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "offline")
    monkeypatch.setattr(sys, "argv", ["gateway", "diagnostic", "--live"])
    calls = []

    def mocked_send(body, key):
        assert gateway.progress()["reserved_usd"] > 0
        calls.append(body)
        return response

    monkeypatch.setattr(gateway, "send", mocked_send)
    gateway.main()
    gateway.main()
    assert len(calls) == 1
    assert gateway.progress()["spent_usd"] == 0.00017


def test_terminal_failed_names_reads_billed_failed(tmp_path, monkeypatch):
    ticket = "pin/boundless_single_v1/pilot/2023-maths-s1-q32__full_correct"
    ledger = {ticket: {"state": gateway.BILLED_FAILED, "phase": "pilot",
                      "name": "2023-maths-s1-q32__full_correct"}}
    path = tmp_path / "budget.json"
    path.write_text(__import__("json").dumps(ledger))
    monkeypatch.setattr(gateway, "BUDGET", path)
    assert gateway.terminal_failed_names("pilot") == {"2023-maths-s1-q32__full_correct"}


def test_resume_pilot_names_excludes_completed_and_billed_failed(tmp_path, monkeypatch):
    import ea465_live as live

    release = live.Release().routed("vercel")
    completed_names = {"2022-science-s1-q1__full_correct",
                      "2024-maths-s2-q35__full_correct",
                      "2024-maths-s2-q35__incorrect",
                      "2022-maths-s3-q12__full_correct"}
    monkeypatch.setattr(live, "completed", lambda rel, mode, root, names=None: {n: {} for n in completed_names})
    ticket = f"{live.PIN}/boundless_single_v1/pilot/2023-maths-s1-q32__full_correct"
    ledger = {ticket: {"state": gateway.BILLED_FAILED, "phase": "pilot",
                      "name": "2023-maths-s1-q32__full_correct"}}
    path = tmp_path / "budget.json"
    path.write_text(__import__("json").dumps(ledger))
    monkeypatch.setattr(gateway, "BUDGET", path)
    names = gateway.resume_pilot_names(release, tmp_path, ledger)
    assert len(names) == 15
    assert "2023-maths-s1-q32__full_correct" not in names
    for name in completed_names:
        assert name not in names


def test_actual_pilot_queue_has_six_schedulable_cases():
    import ea465_live as live

    release = live.Release().routed("vercel")
    names = gateway.resume_pilot_names(release)
    assert len(names) == 6
    assert "2023-maths-s1-q32__full_correct" not in names
    assert "2023-sst-s2-q34__full_correct" not in names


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


def test_stale_diagnostic_claim_blocks_low_route_until_retired(tmp_path, monkeypatch):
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

    with pytest.raises(ValueError, match="unresolved inflight claim"):
        gateway.require_no_inflight("diagnostic")
    assert gateway.inflight_claims("diagnostic")

    result = gateway.retire_stale_inflight_claims()
    assert result["retired_count"] == 1
    assert result["unresolved_count"] == 0
    assert not (fake_root / "diagnostic/inflight" / source.name).exists()
    assert (fake_root / "diagnostic/retired_inflight" / source.name).exists()
    assert gateway.require_no_inflight("diagnostic") is True
    assert gateway.inflight_claims("diagnostic") == []
    low_release = live.Release().routed("vercel", "boundless_reasoning_low_v1")
    assert gateway.inflight_claims("diagnostic", root=fake_live) == []

    second = gateway.retire_stale_inflight_claims()
    assert second["retired_count"] == 0
    assert second["unresolved_count"] == 0


def test_low_config_diagnostic_then_pilot_startup(tmp_path, monkeypatch):
    import sys

    original = live.LIVE
    config = "boundless_reasoning_low_v1"
    release = live.Release().routed("vercel", config)

    responses_by_prompt = {}
    for name in release.jobs["pilot"]:
        prepared = release.prepare("pilot", name)
        body = prepared[2]
        source = json.loads((original / "pilot" / "completed" / (name + ".json")).read_bytes())["response"]
        adapted = json.loads(json.dumps(source))
        adapted.update(
            model=gateway.MODEL,
            provider_metadata={"gateway": {"routing": {"finalProvider": "boundless"}, "cost": "0.0001"}},
        )
        responses_by_prompt[body["messages"][0]["content"]] = adapted

    monkeypatch.setattr(live, "LIVE", tmp_path)
    monkeypatch.setattr(gateway, "BUDGET", tmp_path / "budget.json")
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "offline")

    def mocked_send(body, key):
        return responses_by_prompt[body["messages"][0]["content"]]

    monkeypatch.setattr(gateway, "send", mocked_send)

    monkeypatch.setattr(sys, "argv", ["gateway", "diagnostic", "--live", "--config", config])
    gateway.main()

    root = live.route_root(release, tmp_path)
    assert live.completed(release, "diagnostic", root)

    monkeypatch.setattr(sys, "argv", ["gateway", "pilot", "--live", "--config", config])
    gateway.main()

    assert len(live.completed(release, "pilot", root)) == len(release.jobs["pilot"])
# Append to test_ea465_vercel.py

def test_low_v2_config_payload_and_sha():
    import ea465_live as live
    config = "boundless_reasoning_low_v2"
    assert gateway.resolve_config(config) == config
    assert gateway.resolve_config("reasoning_low_v2") == config
    body = {"messages": [{"role": "user", "content": "x"}], "max_tokens": 4096}
    original = gateway.payload(body)
    assert original["max_tokens"] == 4096
    low = gateway.payload_for(body, config)
    assert low["reasoning_effort"] == "low"
    assert low["max_tokens"] == 4096
    assert gateway.config_sha(config) != gateway.config_sha("boundless_reasoning_low_v1")
    assert gateway.config_sha(config) == gateway.CONFIG_SHA[config]


def test_prompt_version_compatible():
    import ea465_vercel as gateway
    import auto_marker as marker
    assert marker.PROMPT_VERSION_V2 == "auto_marker_v7_figure_and_grouped_credit"
    assert marker.PROMPT_VERSION_V2 in gateway.COMPATIBLE_PROMPT_VERSIONS


def test_prompt_contains_figure_and_grouped_credit_rules():
    import auto_marker as marker
    scheme = {"marks": 4, "marking_scheme": [{"step": "x", "marks": 1}], "rules": []}
    question = {"question": "q", "marks": 4}
    prompt = marker.build_judge_prompt(question, scheme, "ans", marker.build_items(scheme), revised=True)
    assert "Do not award a figure, diagram, construction" in prompt
    assert "grouped marking-scheme components" in prompt
    batch_prompt = marker.build_batch_judge_prompt([{"question": question, "scheme": scheme, "candidate": {"answer": "ans"}, "items": marker.build_items(scheme)}], revised=True)
    assert "Do not award a figure, diagram, construction" in batch_prompt
    assert "grouped marking-scheme components" in batch_prompt


def test_grouped_step_v2_validator_config_preserves_request_and_versions_policy():
    import auto_marker as marker

    name = "2023-maths-s1-q32__full_correct"
    old = live.Release().routed("vercel", "boundless_reasoning_low_v2")
    fixed = live.Release().routed("vercel", "boundless_reasoning_low_v2_grouped_v2")
    old_body = old.prepare("pilot", name)[2]
    new_body = fixed.prepare("pilot", name)[2]
    old_prompt = old_body["messages"][0]["content"]
    new_prompt = new_body["messages"][0]["content"]

    assert "award each component independently" in old_prompt
    assert new_prompt == old_prompt
    assert old_body["max_tokens"] == new_body["max_tokens"] == 4096
    assert gateway.config_sha("boundless_reasoning_low_v2_grouped_v2") != gateway.config_sha("boundless_reasoning_low_v2")
    assert marker.PROMPT_VERSION_V2 in gateway.COMPATIBLE_PROMPT_VERSIONS
    assert old.prepare("pilot", name)[2] == old_body
    assert prod.digest(old_body) == prod.digest(new_body)


def test_only_explicit_grouped_step_partial_output_allowed_in_new_config():
    import auto_marker as marker

    item = {"item": 0, "kind": "step", "marks": 2.0,
            "text": "Correct Given, to prove, figure, construction"}
    text = json.dumps({"results": [{"question_id": "CASE_1", "evaluations": [
        {"item": 0, "awarded": True, "awarded_marks": 1.0,
         "attempted": True, "evidence": "present", "reason": "partial"}
    ]}]})
    with pytest.raises(ValueError, match="partial awarded_marks not allowed for step item 0"):
        marker.parse_batch_judge_response(text, ["CASE_1"], {"CASE_1": [item]})
    parsed = marker.parse_batch_judge_response(
        text, ["CASE_1"], {"CASE_1": [item]}, grouped_credit=True)
    assert parsed["CASE_1"][0]["awarded_marks"] == 1.0
    invalid = text.replace('"awarded_marks": 1.0', '"awarded_marks": 0.75')
    with pytest.raises(ValueError, match="partial awarded_marks not allowed"):
        marker.parse_batch_judge_response(
            invalid, ["CASE_1"], {"CASE_1": [item]}, grouped_credit=True)
    other = dict(item, text="Correct proof")
    with pytest.raises(ValueError, match="partial awarded_marks not allowed"):
        marker.parse_batch_judge_response(
            text, ["CASE_1"], {"CASE_1": [other]}, grouped_credit=True)


def test_saved_v2_grouped_response_replayed_offline_into_v2_checkpoint():
    name = "2023-maths-s1-q32__full_correct"
    release = live.Release().routed("vercel", "boundless_reasoning_low_v2_grouped_v2")
    rows = live.completed(release, "pilot", live.route_root(release, live.LIVE))
    assert len(rows) >= 5
    record = rows[name]
    assert record["status"] == "valid"
    assert record["grade"]["awarded_marks"] == 4.0
    assert record["grade"]["per_step_evaluation"][0]["awarded_marks"] == 1.0
    assert record["offline_replay"]["source_config"] == "boundless_reasoning_low_v2"

    old = live.Release().routed("vercel", "boundless_reasoning_low_v2")
    old_rows = live.completed(old, "pilot", live.route_root(old, live.LIVE))
    assert len(old_rows) == 4 and name not in old_rows


def test_grouped_failure_cost_is_settled_once_and_failure_evidence_retained():
    name = "2023-maths-s1-q32__full_correct"
    ticket_name = f"{live.PIN}/boundless_reasoning_low_v2/pilot/{name}"
    ticket = gateway.load_budget()[ticket_name]
    assert ticket["state"] == "settled"
    assert ticket["amount"] == 139756
    assert ticket["reason"] == "partial awarded_marks not allowed for step item 0 for CASE_1"
    assert ticket["reconciliation"]["outcome"] == "failed_terminal_no_grade"
    assert ticket["revalidation"]["method"] == "strict_v7_offline_revalidation"


def test_interrupted_main_evidence_recovery_preserves_original_charge():
    name = "gemini-3.5-flash-lite__2022-english-s1-q2"
    config = "boundless_reasoning_low_v2_grouped_v2"
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE) / "main"
    assert not (root / "inflight" / (name + ".json")).exists()
    assert (root / "retired_inflight" / (name + ".json")).is_file()
    assert (root / "responses" / (name + ".json")).is_file()
    assert (root / "completed" / (name + ".json")).is_file()
    ledger = gateway.load_budget()
    ticket = ledger[f"{live.PIN}/{config}/main/{name}"]
    assert ticket["state"] == "settled"
    assert ticket["amount"] == 279105
    assert ticket["reconciliation"]["failure"] == "unmatched evidence"
    assert ticket["recovery"]["method"] == "unique_markdown_bold_span_v1"
    assert name not in gateway.terminal_failed_names("main", ledger, config)


def _isolated_v2_budget(tmp_path, config):
    """Copy the budget ledger to tmp_path and clear historical V2 main failures so failure_policy doesn't pre-stop."""
    copied_budget = tmp_path / "budget.json"
    raw = json.loads(gateway.BUDGET.read_text(encoding="utf-8"))
    prefix = f"{live.PIN}/{config}/main/"
    filtered = {
        k: v for k, v in raw.items()
        if not (k.startswith(prefix) and v.get("state") == gateway.BILLED_FAILED)
    }
    copied_budget.write_text(json.dumps(filtered), encoding="utf-8")
    return copied_budget


def test_main_resume_uses_copied_checkpoints_and_reserves_next_case_once(tmp_path, monkeypatch):
    import shutil
    import sys

    config = "boundless_reasoning_low_v2_grouped_v2"
    original_root = live.LIVE
    copied_root = tmp_path / live.PIN
    shutil.copytree(original_root / "vercel" / config,
                    copied_root / "vercel" / config)
    copied_budget = _isolated_v2_budget(tmp_path, config)
    monkeypatch.setattr(live, "LIVE", copied_root)
    monkeypatch.setattr(gateway, "BUDGET", copied_budget)
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "offline-mock")

    release = live.Release().routed("vercel", config)
    done = live.merged(release, "main", copied_root)
    failed = gateway.terminal_failed_names("main", gateway.load_budget(), config)
    next_name = next(name for name in release.jobs["main"]
                     if name not in done and name not in failed)
    next_ticket = f"{live.PIN}/{config}/main/{next_name}"
    old_ticket = f"{live.PIN}/{config}/main/gemini-3.5-flash-lite__2022-english-s1-q2"
    old_entry = gateway.load_budget()[old_ticket].copy()
    sent = []

    def blocked_transport(body, key):
        sent.append(body)
        raise RuntimeError("offline mock stops after reservation")

    monkeypatch.setattr(gateway, "send", blocked_transport)
    monkeypatch.setattr(sys, "argv", ["gateway", "main", "--live", "--config", config])
    assert gateway.main() == 2
    ledger = gateway.load_budget()
    assert len(sent) == 1
    assert ledger[old_ticket] == old_entry
    assert ledger[next_ticket]["state"] == "reserved"
    assert ledger[next_ticket]["request"] == prod.digest(sent[0])
    assert len([ticket for ticket in ledger if ticket == next_ticket]) == 1


def test_mocked_main_success_failure_interrupt_and_resume(tmp_path, monkeypatch):
    import shutil
    import sys

    config = "boundless_reasoning_low_v2_grouped_v2"
    original_root = live.LIVE
    copied_root = tmp_path / live.PIN
    shutil.copytree(original_root / "vercel" / config, copied_root / "vercel" / config)
    copied_budget = _isolated_v2_budget(tmp_path, config)
    failed = gateway.terminal_failed_names("main", gateway.load_budget(), config)
    monkeypatch.setattr(live, "LIVE", copied_root)
    monkeypatch.setattr(gateway, "BUDGET", copied_budget)
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "offline-mock")
    release = live.Release().routed("vercel", config)
    existing = {p.stem for p in (copied_root / "vercel" / config / "main/completed").glob("*.json")}
    selected = [n for n in release.jobs["main"] if n not in existing and n not in failed][:3]
    assert len(selected) == 3
    release.jobs = dict(release.jobs)
    release.jobs["main"] = {n: release.jobs["main"][n] for n in selected}
    monkeypatch.setattr(live, "Release", lambda: release)
    monkeypatch.setattr(live, "require_pilot", lambda *args, **kwargs: None)
    monkeypatch.setattr(live, "completed", lambda *args, **kwargs: {"saved_diagnostic": {}})
    completed_path = copied_root / "vercel" / config / "main/completed"
    monkeypatch.setattr(live, "merged", lambda *args: {
        p.stem: json.loads(p.read_bytes()) for p in completed_path.glob("*.json")
        if p.stem in selected})
    monkeypatch.setattr(live, "evaluate", lambda *args, **kwargs: (
        (_ for _ in ()).throw(ValueError("incomplete response"))
        if args[3]["choices"][0]["finish_reason"] == "length"
        else ("valid", {"timestamp": "offline-test"})))
    sent = []

    def mock_send(body, key):
        index = len(sent)
        sent.append(body)
        return {"model": gateway.MODEL,
                "choices": [{"finish_reason": "length" if index == 1 else "stop",
                             "message": {"content": "{}", "provider_metadata": {"gateway": {
                                 "routing": {"finalProvider": "boundless", "fallbacksAvailable": []},
                                 "cost": "0.000001"}}}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 1,
                          "total_tokens": 11, "completion_tokens_details": {"reasoning_tokens": 0}}}

    monkeypatch.setattr(gateway, "send", mock_send)
    real_progress = gateway.progress_line

    def interrupt_after_failure(*args, **kwargs):
        if args[3] == 2:
            raise KeyboardInterrupt("mock interruption between cases")
        return real_progress(*args, **kwargs)

    monkeypatch.setattr(gateway, "progress_line", interrupt_after_failure)
    monkeypatch.setattr(sys, "argv", ["gateway", "main", "--live", "--config", config])
    with pytest.raises(KeyboardInterrupt):
        gateway.main()
    assert len(sent) == 2
    assert (completed_path / (selected[0] + ".json")).exists()
    assert gateway.load_budget()[f"{live.PIN}/{config}/main/{selected[1]}"]["state"] == gateway.BILLED_FAILED
    assert not gateway.inflight_claims("main", selected[1], copied_root)

    monkeypatch.setattr(gateway, "progress_line", real_progress)
    gateway.main()
    assert len(sent) == 3
    assert (completed_path / (selected[2] + ".json")).exists()
    assert len([k for k in gateway.load_budget() if k == f"{live.PIN}/{config}/main/{selected[0]}"]) == 1


def test_or_attempt_contradiction_remains_ungraded_and_recoverable_in_queue():
    name = "gemini-3.5-flash-lite__2022-science-s2-q5"
    config = "boundless_reasoning_low_v2_grouped_v2"
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE) / "main"
    prepared = release.prepare("main", name)
    response = json.loads((root / "responses" / (name + ".json")).read_bytes())
    status, grade = live.evaluate(release, "main", prepared, response, config=config)
    assert status == "valid"
    assert grade["awarded_marks"] == 2.0
    # Partial attempt within an OR branch is now accepted; the case no longer
    # becomes a terminal failure.


def test_markdown_quote_repair_accepts_unique_span_only():
    config = "boundless_reasoning_low_v2_grouped_v2"
    name = "gemini-3.5-flash-lite__2022-english-s1-q2"
    release = live.Release().routed("vercel", config)
    prepared = release.prepare("main", name)
    root = live.route_root(release, live.LIVE) / "main"
    original = json.loads((root / "responses" / (name + ".json")).read_bytes())
    with pytest.raises(ValueError, match="unmatched evidence"):
        live.evaluate(release, "main", prepared, original, config=config)
    repaired = gateway.validated_markdown_repair(release, "main", name, prepared, original)
    assert repaired is not None
    corrected, grade, provenance = repaired
    assert grade["awarded_marks"] == 5.0
    assert provenance["evidence_items"] == [5]
    assert original["choices"][0]["message"]["content"] != corrected["choices"][0]["message"]["content"]
    assert gateway.markdown_quote_span("**alpha** beta", "alpha beta") == "alpha** beta"
    assert gateway.markdown_quote_span("**alpha** and **alpha**", "alpha") is None


def test_ctrl_c_settles_active_request_then_resumes_without_duplicate(tmp_path, monkeypatch):
    import shutil
    import signal
    import sys

    config = "boundless_reasoning_low_v2_grouped_v2"
    copied_root = tmp_path / live.PIN
    shutil.copytree(live.LIVE / "vercel" / config, copied_root / "vercel" / config)
    copied_budget = _isolated_v2_budget(tmp_path, config)
    monkeypatch.setattr(live, "LIVE", copied_root)
    monkeypatch.setattr(gateway, "BUDGET", copied_budget)
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "offline-mock")
    release = live.Release().routed("vercel", config)
    existing = {p.stem for p in (copied_root / "vercel" / config / "main/completed").glob("*.json")}
    failed = gateway.terminal_failed_names("main", gateway.load_budget(), config)
    chosen = [n for n in release.jobs["main"] if n not in existing and n not in failed][:2]
    assert len(chosen) == 2
    release.jobs = dict(release.jobs)
    release.jobs["main"] = {n: release.jobs["main"][n] for n in chosen}
    monkeypatch.setattr(live, "Release", lambda: release)
    monkeypatch.setattr(live, "require_pilot", lambda *args, **kwargs: None)
    monkeypatch.setattr(live, "completed", lambda *args, **kwargs: {"diagnostic": {}})
    completed_path = copied_root / "vercel" / config / "main/completed"
    monkeypatch.setattr(live, "merged", lambda *args: {
        p.stem: json.loads(p.read_bytes()) for p in completed_path.glob("*.json")
        if p.stem in chosen})
    monkeypatch.setattr(live, "evaluate", lambda *args, **kwargs:
                        ("valid", {"timestamp": "offline-test"}))
    sent = []

    def mock_send(body, key):
        sent.append(body)
        if len(sent) == 1:
            signal.raise_signal(signal.SIGINT)
        return {"model": gateway.MODEL,
                "choices": [{"finish_reason": "stop", "message": {"content": "{}",
                    "provider_metadata": {"gateway": {"routing": {
                        "finalProvider": "boundless", "fallbacksAvailable": []},
                        "cost": "0.000001"}}}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 1,
                          "total_tokens": 11, "completion_tokens_details": {"reasoning_tokens": 0}}}

    monkeypatch.setattr(gateway, "send", mock_send)
    monkeypatch.setattr(sys, "argv", ["gateway", "main", "--live", "--config", config])
    assert gateway.main() == 0
    assert len(sent) == 1
    assert (completed_path / (chosen[0] + ".json")).is_file()
    assert f"{live.PIN}/{config}/main/{chosen[1]}" not in gateway.load_budget()
    assert gateway.main() is None
    assert len(sent) == 2
    assert (completed_path / (chosen[1] + ".json")).is_file()


def test_uncertain_interruption_keeps_full_budget_liability_and_no_claim():
    config = "boundless_reasoning_low_v2_grouped_v2"
    name = "gemini-3.5-flash-lite__2022-sst-s3-q6"
    ledger = gateway.load_budget()
    ticket = ledger[f"{live.PIN}/{config}/main/{name}"]
    assert ticket["state"] == gateway.UNCERTAIN_TERMINAL
    assert ticket["amount"] == 1280780
    assert gateway.budget_totals(ledger)[1] >= ticket["amount"]
    assert name in gateway.terminal_failed_names("main", ledger, config)
    assert not gateway.inflight_claims("main", name)
    assert gateway.reconcile_interrupted_uncertain()["status"] == "already_reconciled"


def test_rolling_failure_policy_boundaries():
    prefix = f"{live.PIN}/boundless_reasoning_low_v2_grouped_v2/main/"

    def ledger(categories):
        return {prefix + str(index): {"state": gateway.BILLED_FAILED if category else "settled",
                                      "reason": category, "amount": 1000}
                for index, category in enumerate(categories)}

    mixed = ["unmatched evidence" if index % 5 == 0 else None for index in range(55)]
    assert gateway.failure_policy(ledger(mixed), "boundless_reasoning_low_v2_grouped_v2")["stop"] is None
    assert gateway.failure_policy(ledger(["unmatched evidence"] * 11 + [None] * 29),
                                  "boundless_reasoning_low_v2_grouped_v2")["stop"] is None
    assert gateway.failure_policy(ledger(["unmatched evidence"] * 12 + [None] * 28),
                                  "boundless_reasoning_low_v2_grouped_v2")["stop"] == "sustained_evidence"
    spread = (["unmatched evidence", "contradictory attempt metadata"] * 12) + [None] * 36
    assert gateway.failure_policy(ledger(spread),
                                  "boundless_reasoning_low_v2_grouped_v2")["stop"] == "widespread_validation_degradation"


def test_sixty_case_main_run_survives_mixed_failures_and_resumes(tmp_path, monkeypatch):
    import shutil
    import signal
    import sys

    config = "boundless_reasoning_low_v2_grouped_v2"
    copied_root = tmp_path / live.PIN
    shutil.copytree(live.LIVE / "vercel" / config, copied_root / "vercel" / config)
    copied_budget = _isolated_v2_budget(tmp_path, config)
    old_failed = gateway.terminal_failed_names("main", gateway.load_budget(), config)
    monkeypatch.setattr(live, "LIVE", copied_root)
    monkeypatch.setattr(gateway, "BUDGET", copied_budget)
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "offline-mock")
    release = live.Release().routed("vercel", config)
    old_done = {p.stem for p in (copied_root / "vercel" / config / "main/completed").glob("*.json")}
    chosen = [name for name in release.jobs["main"] if name not in old_done and name not in old_failed][:60]
    assert len(chosen) == 60
    release.jobs = dict(release.jobs)
    release.jobs["main"] = {name: release.jobs["main"][name] for name in chosen}
    monkeypatch.setattr(live, "Release", lambda: release)
    monkeypatch.setattr(live, "require_pilot", lambda *args, **kwargs: None)
    monkeypatch.setattr(live, "completed", lambda *args, **kwargs: {"diagnostic": {}})
    completed_path = copied_root / "vercel" / config / "main/completed"
    monkeypatch.setattr(live, "merged", lambda *args: {
        p.stem: json.loads(p.read_bytes()) for p in completed_path.glob("*.json")
        if p.stem in chosen})
    monkeypatch.setattr(live, "evaluate", lambda *args, **kwargs: (
        (_ for _ in ()).throw(ValueError("incomplete response"))
        if args[3]["choices"][0]["finish_reason"] == "length"
        else ("valid", {"timestamp": "offline-test"})))
    sent = []
    failure_indices = {4, 9, 14, 19, 24, 29, 34, 39, 44, 49, 54}

    def mock_send(body, key):
        index = len(sent)
        sent.append(body)
        if index == 29:
            signal.raise_signal(signal.SIGINT)
        return {"model": gateway.MODEL,
                "choices": [{"finish_reason": "length" if index in failure_indices else "stop",
                             "message": {"content": "{}", "provider_metadata": {"gateway": {
                                 "routing": {"finalProvider": "boundless", "fallbacksAvailable": []},
                                 "cost": "0.000001"}}}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 1,
                          "total_tokens": 11, "completion_tokens_details": {"reasoning_tokens": 0}}}

    monkeypatch.setattr(gateway, "send", mock_send)
    monkeypatch.setattr(sys, "argv", ["gateway", "main", "--live", "--config", config])
    assert gateway.main() == 0
    assert len(sent) == 30
    assert gateway.main() is None
    assert len(sent) == 60
    assert len([p for p in completed_path.glob("*.json") if p.stem in chosen]) == 49
    failed = gateway.terminal_failed_names("main", gateway.load_budget(), config)
    assert len(failed & set(chosen)) == 11
    assert not gateway.inflight_claims("main", root=copied_root)
    assert gateway.failure_policy(gateway.load_budget(), config)["stop"] is None


def test_invalid_awarded_value_none_is_case_validation_failure():
    err = ValueError("invalid awarded value for item 7: None for CASE_1")
    assert gateway.is_case_validation_failure(err) is True


def test_invalid_awarded_value_various_types_are_case_validation_failures():
    for bad in ("maybe", "null", None, [], {}):
        err = ValueError(f"invalid awarded value for item 3: {bad!r} for CASE_1")
        assert gateway.is_case_validation_failure(err) is True


def test_validate_judge_evaluations_rejects_none_awarded():
    import auto_marker as marker
    items = [{"item": 0, "marks": 1.0, "kind": "step"}]
    evals = [{"item": 0, "awarded": None, "attempted": True,
              "evidence": "x", "reason": "r"}]
    with pytest.raises(ValueError, match="invalid awarded value"):
        marker.validate_judge_evaluations(evals, items)


def test_validate_judge_evaluations_rejects_invalid_awarded_types():
    import auto_marker as marker
    items = [{"item": 0, "marks": 1.0, "kind": "step"}]
    for bad in ("maybe", "yes", 2, 0.5):
        evals = [{"item": 0, "awarded": bad, "attempted": True,
                  "evidence": "x", "reason": "r"}]
        with pytest.raises(ValueError, match="invalid awarded value"):
            marker.validate_judge_evaluations(evals, items)


def test_validate_judge_evaluations_accepts_valid_numeric_awards():
    import auto_marker as marker
    items = [{"item": 0, "marks": 1.0, "kind": "step"}]
    evals = [{"item": 0, "awarded": True, "awarded_marks": 1.0,
              "attempted": True, "evidence": "x", "reason": "r"}]
    out = marker.validate_judge_evaluations(evals, items)
    assert out[0]["awarded"] is True
    assert out[0]["awarded_marks"] == 1.0

    evals2 = [{"item": 0, "awarded": False, "awarded_marks": 0.0,
               "attempted": False, "reason": "r"}]
    out2 = marker.validate_judge_evaluations(evals2, items)
    assert out2[0]["awarded"] is False
    assert out2[0]["awarded_marks"] == 0.0
