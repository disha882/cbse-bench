"""Boundless GLM 5.3 Flash, EA-465 lifetime budget in integer nanodollars."""
import argparse
from collections import Counter
import http.client
import json
import os
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path

import production_v6 as prod
import ea465_source_spans as source_spans

MODEL = "zai/glm-5.3-flash"
URL = "https://ai-gateway.vercel.sh/v1/chat/completions"
VERSION = "boundless_single_v1"
CAP = 4_500_000_000
STOP_AT = 4_250_000_000
BUDGET = prod.ROOT / "data/ea465_vercel_lifetime_budget.json"

# Billed attempts that are terminal failures stay in spent cost but no longer
# block a later reservation. They never become valid checkpoints.
BILLED_FAILED = "billed_failed"
UNCERTAIN_TERMINAL = "uncertain_terminal"
SPENT_STATES = ("settled", "billed_pending_validation", BILLED_FAILED)
# Rolling, account-persistent output-quality breakers. The prior session-only
# 20% aggregate threshold stopped on mixed isolated defects. Twelve failures
# of one kind in 40 attempts, or 24 failures of any kind in 60 attempts,
# indicate sustained degradation worth halting for investigation.
CAUSE_WINDOW = 40
CAUSE_LIMIT = 12
OVERALL_WINDOW = 60
OVERALL_LIMIT = 24
FAILED_PILOT = "2023-maths-s1-q32__full_correct"

# Only the failed control may be retried, and only under one of these explicit
# versions. `reasoning_effort` is documented by both Vercel AI Gateway and
# Boundless; `clear_thinking` is NVIDIA-specific and is deliberately absent.
RETRY_CONFIGS = {
    "boundless_reasoning_low_v1": {"reasoning_effort": "low"},
    "boundless_reasoning_low_v2": {"reasoning_effort": "low"},
    "boundless_reasoning_low_v2_grouped_v1": {"reasoning_effort": "low"},
    "boundless_reasoning_low_v2_grouped_v2": {"reasoning_effort": "low"},
    "boundless_reasoning_low_v3_spans_v1": {"reasoning_effort": "low"},
    "boundless_output8192_v1": {"max_tokens": 8192},
}
RETRY_SHA = {name: prod.digest([name, MODEL, URL, "boundless", spec])
             for name, spec in RETRY_CONFIGS.items()}
RETRY_SHA["boundless_reasoning_low_v2_grouped_v1"] = prod.digest([
    "boundless_reasoning_low_v2_grouped_v1", MODEL, URL, "boundless",
    RETRY_CONFIGS["boundless_reasoning_low_v2_grouped_v1"],
    "grouped_step_credit_policy_v1",
])
RETRY_SHA["boundless_reasoning_low_v2_grouped_v2"] = prod.digest([
    "boundless_reasoning_low_v2_grouped_v2", MODEL, URL, "boundless",
    RETRY_CONFIGS["boundless_reasoning_low_v2_grouped_v2"],
    "grouped_step_credit_policy_v1_scoring_engine_partial_steps",
])
RETRY_SHA["boundless_reasoning_low_v3_spans_v1"] = prod.digest([
    "boundless_reasoning_low_v3_spans_v1", MODEL, URL, "boundless",
    RETRY_CONFIGS["boundless_reasoning_low_v3_spans_v1"],
    source_spans.VERSION, prod.sha(Path(source_spans.__file__).read_bytes()),
    "grouped_step_credit_policy_v1_scoring_engine_partial_steps",
])
CONFIG_SHA = {VERSION: prod.digest([VERSION, MODEL, URL, "boundless", {}])}
CONFIG_SHA.update(RETRY_SHA)
RETRY_ALIASES = {
    "reasoning_low_v1": "boundless_reasoning_low_v1",
    "reasoning_low_v2": "boundless_reasoning_low_v2",
    "output8192_v1": "boundless_output8192_v1",
}
PROMPT_VERSION_BY_CONFIG = {
    "boundless_reasoning_low_v2": "auto_marker_v7_figure_and_grouped_credit",
    "boundless_reasoning_low_v2_grouped_v1": "auto_marker_v7_figure_and_grouped_credit",
    "boundless_reasoning_low_v2_grouped_v2": "auto_marker_v7_figure_and_grouped_credit",
    "boundless_reasoning_low_v3_spans_v1": "auto_marker_v8_source_spans_v1",
}
GROUPED_CREDIT_CONFIGS = {"boundless_reasoning_low_v2_grouped_v2",
                          "boundless_reasoning_low_v3_spans_v1"}
SPAN_CONFIGS = {"boundless_reasoning_low_v3_spans_v1"}
PROVISIONAL_PHASE = "provisional_main"

# Vercel may use the revised prompt version without changing the frozen
# production_v6 compatibility set.
COMPATIBLE_PROMPT_VERSIONS = prod.COMPATIBLE_PROMPT_VERSIONS | {
    "auto_marker_v7_figure_and_grouped_credit",
    "auto_marker_v8_source_spans_v1",
}


def payload(body):
    return dict(model=MODEL, messages=body["messages"], temperature=0,
                max_tokens=body["max_tokens"], response_format={"type": "json_object"},
                providerOptions={"gateway": {"only": ["boundless"]}})


def resolve_config(config):
    config = RETRY_ALIASES.get(config, config)
    if config != VERSION and config not in RETRY_CONFIGS:
        raise ValueError("unknown gateway retry configuration")
    return config


def config_sha(config):
    return CONFIG_SHA[resolve_config(config)]


def payload_for(body, config=VERSION):
    config = resolve_config(config)
    result = payload(body)
    if config != VERSION:
        result.update(RETRY_CONFIGS[config])
    return result


def reserve_cost(body):
    # UTF-8 byte upper estimate plus chat framing. Output includes reasoning.
    return (len(json.dumps(body["messages"], ensure_ascii=False).encode()) + 512) * 70 + body["max_tokens"] * 220


def gateway_metadata(response):
    """Return the strict gateway metadata from either supported response shape."""
    if not isinstance(response, dict):
        raise ValueError("malformed gateway response")
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise ValueError("malformed gateway response choices")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise ValueError("malformed gateway response message")
    top = response.get("provider_metadata")
    nested = message.get("provider_metadata")
    if top is None and nested is None:
        raise ValueError("missing gateway provider_metadata")
    if top is not None and nested is not None and top != nested:
        raise ValueError("conflicting gateway provider_metadata")
    meta = top if top is not None else nested
    if not isinstance(meta, dict) or not isinstance(meta.get("gateway"), dict):
        raise ValueError("malformed gateway provider_metadata")
    return meta


def usage_cost(response, body):
    gateway = gateway_metadata(response)["gateway"]
    routing = gateway.get("routing")
    if not isinstance(routing, dict):
        raise ValueError("malformed gateway routing metadata")
    fallbacks = routing.get("fallbacksAvailable")
    if (routing.get("finalProvider") != "boundless" or fallbacks not in (None, [])
            or response.get("model") != MODEL):
        raise ValueError("unverified gateway route")
    usage = response.get("usage")
    if not isinstance(usage, dict):
        raise ValueError("unverified usage")
    details = usage.get("completion_tokens_details") or {}
    if not isinstance(details, dict):
        raise ValueError("unverified usage")
    prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
    reasoning = details.get("reasoning_tokens", 0)
    if (not all(type(v) is int and v >= 0 for v in (prompt, completion, reasoning))
            or not reasoning <= completion <= body["max_tokens"]
            or usage.get("total_tokens") != prompt + completion):
        raise ValueError("unverified usage")
    try:
        billed = Decimal(str(gateway.get("cost")))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("invalid reported cost")
    if not billed.is_finite() or billed < 0:
        raise ValueError("invalid reported cost")
    return int((billed * 10**9).to_integral_value(rounding=ROUND_CEILING))


def verify(response, body, config=None):
    """Verify a saved response against one explicitly bound gateway config."""
    name = VERSION if config is None else resolve_config(config)
    expected = payload_for(body, name)
    if body != expected or usage_cost(response, body) > reserve_cost(body):
        raise ValueError("gateway configuration or cost exceeded reservation")
    return name


def load_budget():
    return json.loads(BUDGET.read_bytes()) if BUDGET.exists() else {}


def budget_lock(timeout=0):
    from quota_limiter import _FileLock
    return _FileLock(str(BUDGET.with_name(BUDGET.name + ".lock")), timeout=timeout)


def budget_totals(ledger):
    entries = ledger.values()
    spent = sum(x["amount"] for x in entries if x["state"] in SPENT_STATES)
    held = sum(x["amount"] for x in entries if x["state"] in ("reserved", UNCERTAIN_TERMINAL))
    return spent, held


def terminal_failed_names(phase, ledger=None, config=None):
    ledger = load_budget() if ledger is None else ledger
    names = set()
    for ticket, entry in ledger.items():
        if entry.get("phase") != phase or entry.get("state") not in (BILLED_FAILED, UNCERTAIN_TERMINAL):
            continue
        parts = ticket.split("/")
        if len(parts) != 4 or parts[2] != phase:
            continue
        if config is not None and parts[1] != config:
            continue
        name = entry.get("name") or parts[3]
        if name != parts[3]:
            raise ValueError("terminal failure ticket/name mismatch")
        if name:
            names.add(name)
    return names


def safe_reason(exc):
    if isinstance(exc, ValueError):
        text = " ".join(str(exc).split())
        return (text or "validation failed")[:150]
    if isinstance(exc, KeyError):
        return "missing gateway response field"
    if isinstance(exc, (TypeError, AttributeError)):
        return "malformed gateway response structure"
    return f"unexpected {type(exc).__name__}: sanitized failure"[:150]


def _reserve_unlocked(ledger, ticket, amount):
    if (ticket in ledger or amount <= 0
            or any(x["state"] not in ("settled", BILLED_FAILED, UNCERTAIN_TERMINAL)
                   for x in ledger.values())):
        raise ValueError("duplicate or unresolved gateway request")
    spent, held = budget_totals(ledger)
    projected = spent + held + amount
    if projected > CAP:
        raise ValueError("gateway hard cap reached")
    if projected > STOP_AT:
        raise ValueError("gateway budget stop threshold reached")
    ledger[ticket] = dict(state="reserved", amount=amount)


def reserve(ledger, ticket, amount):
    with budget_lock():
        _reserve_unlocked(ledger, ticket, amount)


def reserve_persisted(ticket, amount, **updates):
    import ea465_live as live
    with budget_lock():
        ledger = load_budget()
        _reserve_unlocked(ledger, ticket, amount)
        ledger[ticket].update(updates)
        live.atomic(BUDGET, ledger)
        return ledger


def update_ledger(ticket, **updates):
    import ea465_live as live
    with budget_lock():
        ledger = load_budget()
        if ticket not in ledger:
            raise ValueError("gateway budget ticket missing")
        ledger[ticket].update(updates)
        live.atomic(BUDGET, ledger)
        return ledger


def retire_stale_inflight_claims(root=None, ledger=None):
    """Retire stale inflight receipts only when completed and billed evidence matches."""
    import ea465_live as live

    base = live.LIVE if root is None else root
    ledger = load_budget() if ledger is None else ledger
    retired = []
    unresolved = []
    for inflight_path in sorted(base.rglob("*/inflight/*.json")):
        try:
            relative = inflight_path.relative_to(base)
        except ValueError:
            unresolved.append(str(inflight_path))
            continue
        if relative.parts[0] != "vercel" or "inflight" not in relative.parts:
            unresolved.append(str(inflight_path))
            continue
        inflight_index = relative.parts.index("inflight")
        if inflight_index < 2:
            unresolved.append(str(inflight_path))
            continue
        config = relative.parts[1]
        phase = relative.parts[inflight_index - 1]
        if phase not in ("diagnostic", "pilot", "main", "heldout"):
            unresolved.append(str(inflight_path))
            continue
        try:
            data = json.loads(inflight_path.read_bytes())
        except (OSError, ValueError):
            unresolved.append(str(inflight_path))
            continue
        if not isinstance(data, dict) or isinstance(data.get("names"), list):
            unresolved.append(str(inflight_path))
            continue
        name = inflight_path.stem
        try:
            release = live.Release().routed("vercel", config)
        except ValueError:
            unresolved.append(str(inflight_path))
            continue
        if phase not in release.jobs or name not in release.jobs[phase]:
            unresolved.append(str(inflight_path))
            continue
        config_dir = inflight_path.parents[2]
        try:
            done = live.completed(release, phase, config_dir)
        except Exception:
            unresolved.append(str(inflight_path))
            continue
        if name not in done or done[name].get("binding") != data:
            unresolved.append(str(inflight_path))
            continue
        ticket = f"{live.PIN}/{config}/{phase}/{name}"
        entry = ledger.get(ticket)
        if (not isinstance(entry, dict) or entry.get("phase") != phase
                or entry.get("state") not in ("settled", BILLED_FAILED)
                or entry.get("request") != data.get("request")):
            unresolved.append(str(inflight_path))
            continue
        retired_path = inflight_path.parent.parent / "retired_inflight" / inflight_path.name
        try:
            live.freeze(retired_path, inflight_path.read_bytes())
            if inflight_path.exists():
                inflight_path.unlink()
            retired.append(str(retired_path))
        except Exception:
            unresolved.append(str(inflight_path))
    return {"retired": retired, "unresolved": unresolved,
            "retired_count": len(retired), "unresolved_count": len(unresolved)}


def retire_stale_inflight(root=None, ledger=None):
    return retire_stale_inflight_claims(root=root, ledger=ledger)


def audit_inflight_claims(root=None, ledger=None):
    return retire_stale_inflight_claims(root=root, ledger=ledger)


def inflight_claims(phase, name=None, root=None):
    """Find single-case or batch inflight claims across every provider root."""
    import ea465_live as live
    base = live.LIVE if root is None else root
    claims = []
    for path in base.rglob(f"{phase}/inflight/*.json"):
        if name is None or path.stem == name:
            claims.append(path)
            continue
        try:
            data = json.loads(path.read_bytes())
        except (OSError, ValueError):
            claims.append(path)
            continue
        names = data.get("names") if isinstance(data, dict) else None
        if isinstance(names, list) and any(item == name for item in names):
            claims.append(path)
    return claims


def require_no_inflight(phase, name=None, root=None):
    claims = inflight_claims(phase, name, root)
    if claims:
        raise ValueError(f"unresolved inflight claim: {claims[0]}")
    return True


def send(body, key):
    conn = http.client.HTTPSConnection("ai-gateway.vercel.sh", timeout=180)
    try:
        conn.request("POST", "/v1/chat/completions", json.dumps(body).encode(),
                     {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"gateway HTTP {response.status}, Retry-After {response.getheader('Retry-After')}")
        return json.load(response)
    finally:
        conn.close()


def progress():
    ledger = load_budget()
    entries = list(ledger.values())
    spent, held = budget_totals(ledger)
    remaining = max(0, CAP - spent - held)
    stop_remaining = max(0, STOP_AT - spent - held)
    valid = [x for x in entries if x.get("phase") in ("main", "heldout") and x.get("status") == "valid"]
    sample = [x for x in entries if x["state"] == "settled" and x.get("phase") != "diagnostic"]
    attempts = [x for x in entries if x["state"] in SPENT_STATES and x.get("phase") != "diagnostic"]
    sample_cost = sum(x["amount"] for x in sample)
    attempt_cost = sum(x["amount"] for x in attempts)
    successful_evaluations = sum(max(0, x.get("valid_cases", x.get("cases", 1)))
                                 for x in sample)
    cost_per_success = attempt_cost / max(1, successful_evaluations)
    return dict(
        spent_usd=spent/1e9, reserved_usd=held/1e9, remaining_usd=remaining/1e9,
        stop_remaining_usd=stop_remaining/1e9, hard_cap_usd=CAP/1e9,
        stop_at_usd=STOP_AT/1e9,
        valid_production=len(valid) + sum(x.get("valid_cases", 0) for x in entries
                                          if x.get("phase") in ("main", "heldout") and x["state"] == "settled"),
        projected_additional_at_sample_mean=remaining*sum(x.get("cases", 1) for x in sample)//sample_cost if sample_cost else None,
        successful_request_average_usd=sample_cost/len(sample)/1e9 if sample else None,
        all_attempt_average_usd=attempt_cost/len(attempts)/1e9 if attempts else None,
        cost_per_successful_evaluation_usd=cost_per_success/1e9 if attempts else None,
        conservative_affordable_evaluations=int(stop_remaining//cost_per_success) if attempts else None,
        hard_cap_affordable_evaluations=int(remaining//cost_per_success) if attempts else None,
    )


DISPUTED = ("2022-maths-s3-q12__full_correct", "2023-maths-s1-q32__full_correct")
V3_REVIEW_CONTROLS = frozenset({
    "2022-maths-s3-q12__full_correct",
    "2023-maths-s1-q32__full_correct",
    "2024-science-s4-q27__incorrect",
    "2022-sst-s1-q7__incorrect",
})
V3_REVIEW_VERSION = "v3_manual_review_adjudication_v1"
V3_REVIEW_PACK = "teacher_review_pack_v1.json"
V3_REVIEW_TEMPLATE = "teacher_review_template_v1.json"
V3_REVIEW_APPROVED = "teacher_review_approved_v1.json"


def teacher_form(release):
    return {name: {"control_sha256": prod.digest(release.jobs["pilot"][name]),
                   "approved_marks": None, "teacher": "", "rationale": "", "approval_reference": ""}
            for name in DISPUTED}


def expected_pilot_job(release, forms, name):
    job = release.jobs["pilot"][name]
    if name in forms:
        decision = forms[name]
        marks = decision["approved_marks"]
        if (decision["control_sha256"] != prod.digest(job)
                or type(marks) not in (int, float)
                or not 0 <= marks <= release.audit.schemes[job["question_id"]]["marks"]
                or not all(isinstance(decision[k], str) and decision[k].strip()
                           for k in ("teacher", "rationale", "approval_reference"))):
            raise ValueError("unapproved or stale control " + name)
        job = dict(job, expected=marks)
    return job


def v3_review_pack(release, root, done):
    """Build the immutable review pack for the four V3 manual-review controls."""
    forms_path = root / "teacher_approved_v1.json"
    forms = json.loads(forms_path.read_bytes()) if forms_path.is_file() else {}
    pack = {}
    for name in sorted(V3_REVIEW_CONTROLS):
        if name not in done:
            raise ValueError("V3 manual-review control incomplete: " + name)
        job = release.jobs["pilot"][name]
        row = done[name]
        prepared = release.prepare("pilot", name)
        answer = prepared[1]["answer"]
        mapping = {s["id"]: s for s in source_spans.spans(answer)}
        raw = json.loads(row["response"]["choices"][0]["message"]["content"])
        evaluations = raw["results"][0]["evaluations"]
        resolved, review_reasons = [], []
        for ev in evaluations:
            eid = ev.get("evidence_id")
            span = mapping.get(eid)
            reason = str(ev.get("reason") or "")
            flagged = "review:" in reason.lower()
            if flagged:
                review_reasons.append(dict(item=ev.get("item"), reason=reason))
            resolved.append(dict(
                item=ev.get("item"), awarded=ev.get("awarded"),
                awarded_marks=ev.get("awarded_marks"), attempted=ev.get("attempted"),
                evidence_id=eid, resolved_evidence=span["text"] if span else None,
                evidence_start=span["start"] if span else None,
                evidence_end=span["end"] if span else None,
                judge_reason=reason, requires_review=flagged))
        if name in DISPUTED and forms:
            expected = expected_pilot_job(release, forms, name)["expected"]
        else:
            expected = job.get("expected")
        pack[name] = dict(
            version=V3_REVIEW_VERSION, case=name, question_id=job["question_id"],
            question=release.audit.questions[job["question_id"]],
            official_marking_scheme=release.audit.schemes[job["question_id"]],
            candidate_answer=answer,
            control_sha256=prod.digest(job),
            response_sha256=prod.digest(row["response"]),
            pilot_expected_marks=job.get("expected"),
            existing_teacher_approved_marks=(forms.get(name) or {}).get("approved_marks"),
            expected_marks=expected,
            awarded_marks=row["grade"]["awarded_marks"],
            grade_status=row.get("status"),
            review_status=row["grade"].get("review_status"),
            resolved_evidence=resolved,
            review_rationale=dict(trigger="judge_reason_contains_REVIEW",
                                  flagged_items=review_reasons))
    return pack


def v3_review_template(pack):
    """Blank independent teacher decision form; never pre-approves marks."""
    return {name: dict(
        version=record["version"], control_sha256=record["control_sha256"],
        response_sha256=record["response_sha256"],
        expected_marks=record["expected_marks"],
        awarded_marks=record["awarded_marks"],
        approved_marks=None, approved_review_status="",
        teacher="", rationale="", approval_reference="")
        for name, record in sorted(pack.items())}


def v3_review_forms(root):
    path = root / V3_REVIEW_APPROVED
    if not path.is_file():
        raise ValueError(
            "teacher_review_approved_v1.json is missing at " + str(path)
            + ". Run 'python -B ea465_vercel.py prepare --config boundless_reasoning_low_v3_spans_v1' "
            "to create teacher_review_pack_v1.json and teacher_review_template_v1.json; have an "
            "independent teacher complete every field for all four V3 manual-review pilot controls, "
            "save the completed file as teacher_review_approved_v1.json (do not rename the "
            "unapproved template), then rerun revalidate.")
    forms = json.loads(path.read_bytes())
    if not isinstance(forms, dict) or set(forms) != set(V3_REVIEW_CONTROLS):
        raise ValueError("all four V3 manual-review pilot controls require independent teacher decisions")
    return forms


def v3_review_approved(release, forms, name, job, row):
    record = forms.get(name)
    grade = row.get("grade") or {}
    if (not isinstance(record, dict)
            or record.get("version") != V3_REVIEW_VERSION
            or record.get("control_sha256") != prod.digest(release.jobs["pilot"][name])
            or record.get("response_sha256") != prod.digest(row.get("response"))
            or type(record.get("approved_marks")) not in (int, float)
            or isinstance(record.get("approved_marks"), bool)
            or record.get("approved_marks") != job.get("expected")
            or record.get("approved_marks") != grade.get("awarded_marks")
            or record.get("expected_marks") != job.get("expected")
            or record.get("awarded_marks") != grade.get("awarded_marks")
            or record.get("approved_review_status") != "manual_review"
            or row.get("status") != "manual_review"
            or grade.get("review_status") != "manual_review"
            or not all(isinstance(record.get(key), str) and record[key].strip()
                       for key in ("teacher", "rationale", "approval_reference"))
            or not 0 <= record["approved_marks"] <= release.audit.schemes[job["question_id"]]["marks"]):
        return False
    return True


def adjudicated_report(release, root, done):
    import ea465_live as live
    approval_path = root / "teacher_approved_v1.json"
    if not approval_path.is_file():
        raise ValueError(
            "teacher_approved_v1.json is missing at " + str(approval_path)
            + ". Run 'python -B ea465_vercel.py prepare' to create teacher_template_v1.json, "
            "have an independent teacher complete every field for both disputed controls, "
            "save the completed file as teacher_approved_v1.json (do not rename the unapproved "
            "template), then rerun 'python -B ea465_vercel.py revalidate'."
        )
    forms = json.loads(approval_path.read_bytes())
    if set(forms) != set(DISPUTED):
        raise ValueError("both disputed controls require independent teacher decisions")
    review_forms = v3_review_forms(root) if getattr(release, "vercel_config", None) in SPAN_CONFIGS else None
    mismatches = []
    for name in release.jobs["pilot"]:
        job = expected_pilot_job(release, forms, name)
        row = done.get(name)
        if (review_forms is not None and name in V3_REVIEW_CONTROLS
                and row is not None and row.get("status") == "manual_review"):
            if not v3_review_approved(release, review_forms, name, job, row):
                mismatches.append(name)
        elif row is None or not live.matched(job, row):
            mismatches.append(name)
    return {"passed": len(done) == 20 and not mismatches, "mismatches": mismatches}


def reconcile_diagnostic(config=None):
    """Settle the saved diagnostic response offline without another request."""
    from datetime import datetime, timezone

    import ea465_live as live

    config = resolve_config(config) if config else VERSION
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE)
    names = list(release.jobs["diagnostic"])
    if len(names) != 1:
        raise ValueError("expected one Vercel diagnostic control")
    name = names[0]
    ticket = f"{live.PIN}/{config}/diagnostic/{name}"
    response_path = root / "diagnostic" / "responses" / (name + ".json")
    completed_path = root / "diagnostic" / "completed" / (name + ".json")
    inflight_path = root / "diagnostic" / "inflight" / (name + ".json")
    retired_inflight_path = root / "diagnostic" / "retired_inflight" / (name + ".json")
    if not response_path.is_file():
        raise ValueError("saved diagnostic response missing")
    if not inflight_path.is_file() and not retired_inflight_path.is_file():
        raise ValueError("saved diagnostic inflight record missing")
    if not inflight_path.is_file():
        inflight_path = retired_inflight_path

    response = json.loads(response_path.read_bytes())
    prepared = release.prepare("diagnostic", name)
    x, _, body, _ = prepared
    binding = live.receipt("diagnostic", name, prepared, release,
                           config=release.vercel_config)
    if json.loads(inflight_path.read_bytes()) != binding:
        raise ValueError("stale diagnostic inflight binding")
    request = prod.digest(body)
    if binding["request"] != request:
        raise ValueError("diagnostic request digest mismatch")

    verify(response, body, config=release.vercel_config)
    charge = usage_cost(response, body)
    status, grade = live.evaluate(release, "diagnostic", prepared, response,
                                 config=release.vercel_config)
    if status != "valid" or not live.matched(x, {"status": status, "grade": grade}):
        raise ValueError("diagnostic failed strict validation")
    response_digest = prod.digest(response)
    if completed_path.exists():
        existing = json.loads(completed_path.read_bytes())
        if (existing.get("binding") != binding or existing.get("status") != status
                or prod.digest(existing.get("response")) != response_digest
                or "timestamp" not in (existing.get("grade") or {})):
            raise ValueError("existing diagnostic checkpoint conflicts")
        grade["timestamp"] = existing["grade"]["timestamp"]
        if prod.digest(existing.get("grade")) != prod.digest(grade):
            raise ValueError("existing diagnostic checkpoint conflicts")
        record = existing
    else:
        record = dict(binding=binding, status=status, grade=grade, response=response)
    checkpoint_digest = prod.digest(record)

    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        with budget_lock():
            ledger = load_budget()
            entry = ledger.get(ticket)
            if entry is None:
                raise ValueError("diagnostic budget ticket missing")
            if entry.get("request") != request:
                raise ValueError("budget ticket request mismatch")
            marker = entry.get("reconciliation")
            if entry["state"] == "settled":
                if (not marker or marker.get("response_sha256") != response_digest
                        or marker.get("checkpoint_sha256") != checkpoint_digest
                        or marker.get("reported_cost_nanodollars") != charge
                        or entry.get("amount") != charge):
                    raise ValueError("budget ticket already settled without matching reconciliation")
                if not completed_path.exists():
                    live.atomic(completed_path, record)
                return dict(status="already_reconciled", case=name,
                            reported_cost_nanodollars=charge, state=entry["state"],
                            checkpoint=str(completed_path))
            if entry["state"] not in ("reserved", "billed_pending_validation"):
                raise ValueError("unexpected diagnostic budget state")
            if not isinstance(entry.get("amount"), int) or entry["amount"] < charge:
                raise ValueError("reported cost exceeds diagnostic reservation")
            if not completed_path.exists():
                live.atomic(completed_path, record)
            reserved = entry["amount"]
            entry.update(state="settled", amount=charge, status=status,
                         usage=response.get("usage"),
                         reconciliation=dict(
                             method="offline_saved_response",
                             response_sha256=response_digest,
                             checkpoint_sha256=checkpoint_digest,
                             request=request,
                             reserved_nanodollars=reserved,
                             reported_cost_nanodollars=charge,
                             status=status,
                             inflight_preserved=str(inflight_path),
                             timestamp=datetime.now(timezone.utc).isoformat()))
            live.atomic(BUDGET, ledger)
            return dict(status="reconciled", case=name,
                        reported_cost_nanodollars=charge, state=entry["state"],
                        checkpoint=str(completed_path))


def reconcile_failed_pilot(name=FAILED_PILOT):
    """Terminal-settle a billed failed pilot attempt without creating a grade."""
    from datetime import datetime, timezone

    import ea465_live as live

    release = live.Release().routed("vercel")
    if name not in release.jobs["pilot"]:
        raise ValueError("failed control is not in the frozen pilot")
    base = live.LIVE
    root = live.route_root(release, base)
    response_path = root / "pilot/responses" / (name + ".json")
    inflight_path = root / "pilot/inflight" / (name + ".json")
    retired_path = root / "pilot/retired_inflight" / (name + ".json")
    completed_path = root / "pilot/completed" / (name + ".json")
    if not response_path.is_file():
        raise ValueError("saved failed response missing")

    response = json.loads(response_path.read_bytes())
    prepared = release.prepare("pilot", name)
    body = prepared[2]
    binding = live.receipt("pilot", name, prepared, release)
    request = prod.digest(body)
    response_digest = prod.digest(response)
    charge = usage_cost(response, body)

    choice = response["choices"][0]
    message = choice["message"]
    usage = response["usage"]
    details = usage.get("completion_tokens_details") or {}
    evidence = dict(finish_reason=choice.get("finish_reason"),
                    content=message.get("content"),
                    reasoning_tokens=details.get("reasoning_tokens"),
                    completion_tokens=usage.get("completion_tokens"),
                    max_tokens=body["max_tokens"])
    if not (evidence["finish_reason"] == "length" and evidence["content"] == ""
            and evidence["reasoning_tokens"] == evidence["completion_tokens"]
            and evidence["completion_tokens"] == evidence["max_tokens"]):
        raise ValueError("saved response is not the expected reasoning-exhausted failure")

    if inflight_path.is_file():
        if json.loads(inflight_path.read_bytes()) != binding:
            raise ValueError("failed control inflight binding mismatch")
    elif retired_path.is_file():
        if json.loads(retired_path.read_bytes()) != binding:
            raise ValueError("retired failed control binding mismatch")
    else:
        raise ValueError("failed control receipt missing")

    for config in (VERSION, *RETRY_CONFIGS):
        other = base / "vercel" / config / "pilot/completed" / (name + ".json")
        if other.exists():
            raise ValueError("failed control already has a valid checkpoint")

    ticket = f"{live.PIN}/{VERSION}/pilot/{name}"
    with live._FileLock(base / "writer.lock", timeout=0):
        with budget_lock():
            ledger = load_budget()
            entry = ledger.get(ticket)
            if entry is None:
                raise ValueError("failed pilot budget ticket missing")
            if entry.get("phase") != "pilot" or entry.get("request") != request:
                raise ValueError("failed pilot budget ticket mismatch")
            marker = entry.get("reconciliation") or {}
            if entry["state"] == BILLED_FAILED:
                if (marker.get("outcome") != "failed_terminal"
                        or marker.get("response_sha256") != response_digest
                        or marker.get("request") != request
                        or marker.get("reported_cost_nanodollars") != charge
                        or entry.get("amount") != charge
                        or marker.get("retired_inflight") != str(retired_path)):
                    raise ValueError("failed pilot ticket settled without matching reconciliation")
                if inflight_path.exists() or not retired_path.is_file():
                    raise ValueError("retired failed control receipt mismatch")
                return dict(status="already_reconciled", case=name,
                            reported_cost_nanodollars=charge, state=entry["state"],
                            retired_inflight=str(retired_path))
            if entry["state"] != "billed_pending_validation":
                raise ValueError("unexpected failed pilot budget state")
            if entry.get("amount") != charge:
                raise ValueError("failed pilot charge mismatch")
            if (entry.get("failure") != "ValueError"
                    or entry.get("reason") != "incomplete response"):
                raise ValueError("failed pilot evidence mismatch")
            if inflight_path.is_file():
                live.freeze(retired_path, inflight_path.read_bytes())
                inflight_path.unlink()
            reserved = reserve_cost(body)
            entry.update(state=BILLED_FAILED, outcome="failed_terminal", name=name,
                         config=VERSION,
                         reconciliation=dict(
                             method="offline_saved_failed_response",
                             outcome="failed_terminal",
                             response_sha256=response_digest,
                             request=request,
                             reserved_nanodollars=reserved,
                             reported_cost_nanodollars=charge,
                             evidence=evidence,
                             preserved_failure=entry.get("failure"),
                             preserved_reason=entry.get("reason"),
                             retired_inflight=str(retired_path),
                             completion_checkpoint_created=False,
                             timestamp=datetime.now(timezone.utc).isoformat()))
            live.atomic(BUDGET, ledger)
            return dict(status="reconciled", case=name,
                        reported_cost_nanodollars=charge, state=entry["state"],
                        retired_inflight=str(retired_path))


def reconcile_grouped_step_failure(name="2023-maths-s1-q32__full_correct",
                                   config="boundless_reasoning_low_v2"):
    """Settle the saved, billed V2 schema rejection without creating a grade.

    The raw response and original receipt are retained; the receipt is moved to
    a versioned retired-inflight location so resume cannot mistake it for an
    unresolved request. No network access is performed.
    """
    from datetime import datetime, timezone

    import ea465_live as live

    config = resolve_config(config)
    release = live.Release().routed("vercel", config)
    if config != "boundless_reasoning_low_v2" or name not in release.jobs["pilot"]:
        raise ValueError("reconciliation is restricted to the saved V2 pilot failure")
    root = live.route_root(release, live.LIVE)
    response_path = root / "pilot/responses" / (name + ".json")
    inflight_path = root / "pilot/inflight" / (name + ".json")
    retired_path = root / "pilot/retired_inflight" / (name + ".json")
    completed_path = root / "pilot/completed" / (name + ".json")
    if not response_path.is_file() or completed_path.exists():
        raise ValueError("saved response missing or a completion already exists")
    response = json.loads(response_path.read_bytes())
    prepared = release.prepare("pilot", name)
    body = prepared[2]
    binding = live.receipt("pilot", name, prepared, release)
    request = prod.digest(body)
    response_digest = prod.digest(response)
    charge = usage_cost(response, body)
    message = response["choices"][0]["message"]
    raw = message.get("content")
    raw_obj = json.loads(raw) if isinstance(raw, str) else None
    evaluation = (((raw_obj or {}).get("results") or [{}])[0].get("evaluations") or [{}])[0]
    if (request != "4d73d34a8ee805d7bb4cacbb4694e7cd6235b40871e1008af0035608f988d12c"
            or binding["prompt_sha256"] != "8149d77959eb4f83175ef4be4064efcd133fb16716630cd399b4a27d710f1323"
            or response["choices"][0].get("finish_reason") != "stop"
            or evaluation.get("item") != 0 or evaluation.get("awarded_marks") != 1.0):
        raise ValueError("saved response is not the exact grouped-step rejection")
    ticket = f"{live.PIN}/{config}/pilot/{name}"
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        with budget_lock():
            ledger = load_budget()
            entry = ledger.get(ticket)
            if not entry or entry.get("request") != request:
                raise ValueError("matching billed request ticket missing")
            if entry.get("state") == BILLED_FAILED:
                marker = entry.get("reconciliation") or {}
                if marker.get("response_sha256") != response_digest or entry.get("amount") != charge:
                    raise ValueError("existing failed-request reconciliation conflicts")
                return dict(status="already_reconciled", case=name, amount=charge,
                            state=entry["state"], retired_inflight=str(retired_path))
            if entry.get("state") != "billed_pending_validation" or entry.get("amount") != charge:
                raise ValueError("request is not in the expected billed-pending state")
            if entry.get("failure") != "ValueError" or entry.get("reason") != (
                    "partial awarded_marks not allowed for step item 0 for CASE_1"):
                raise ValueError("saved failure reason does not match the known validator rejection")
            if inflight_path.is_file():
                if json.loads(inflight_path.read_bytes()) != binding:
                    raise ValueError("inflight receipt does not match saved request")
                live.freeze(retired_path, inflight_path.read_bytes())
                inflight_path.unlink()
            elif not retired_path.is_file() or json.loads(retired_path.read_bytes()) != binding:
                raise ValueError("matching in-flight receipt missing")
            entry.update(state=BILLED_FAILED, amount=charge, outcome="failed_terminal",
                         reconciliation=dict(
                             method="offline_saved_response",
                             outcome="failed_terminal_no_grade",
                             response_sha256=response_digest,
                             receipt_sha256=prod.digest(binding), request=request,
                             reported_cost_nanodollars=charge,
                             validator_error=entry["reason"],
                             prompt_sha256=binding["prompt_sha256"],
                             retired_inflight=str(retired_path),
                             completion_checkpoint_created=False,
                             timestamp=datetime.now(timezone.utc).isoformat()))
            live.atomic(BUDGET, ledger)
    return dict(status="reconciled", case=name, amount=charge, state=BILLED_FAILED,
                retired_inflight=str(retired_path))


def replay_grouped_credit_pilot():
    """Offline-revalidate V2 pilot receipts into the isolated grouped-credit config."""
    import ea465_live as live

    source_config = "boundless_reasoning_low_v2"
    target_config = "boundless_reasoning_low_v2_grouped_v2"
    source = live.Release().routed("vercel", source_config)
    release = live.Release().routed("vercel", target_config)
    source_root = live.route_root(source, live.LIVE)
    target_root = live.route_root(release, live.LIVE)
    existing = {phase: live.completed(release, phase, target_root)
                for phase in ("diagnostic", "pilot")}
    replayed = {"diagnostic": [], "pilot": []}
    lock_path = live.LIVE / "writer.lock"
    with live._FileLock(lock_path, timeout=0):
        with budget_lock():
            ledger = load_budget()
            for phase in ("diagnostic", "pilot"):
                for name in release.jobs[phase]:
                    if name in existing[phase]:
                        continue
                    response_path = source_root / phase / "responses" / (name + ".json")
                    if not response_path.is_file():
                        continue
                    response = json.loads(response_path.read_bytes())
                    prepared = release.prepare(phase, name)
                    source_prepared = source.prepare(phase, name)
                    body, source_body = prepared[2], source_prepared[2]
                    request = prod.digest(body)
                    if prod.digest(source_body) != request:
                        raise ValueError("V2 and grouped-credit request bodies differ")
                    source_ticket = f"{live.PIN}/{source_config}/{phase}/{name}"
                    ticket = ledger.get(source_ticket)
                    if not ticket or ticket.get("request") != request:
                        raise ValueError("saved response has no matching billed V2 ticket")
                    charge = usage_cost(response, body)
                    if ticket.get("amount") != charge:
                        raise ValueError("saved V2 charge differs from response usage")
                    try:
                        status, grade = live.evaluate(release, phase, prepared, response,
                                                      config=target_config)
                    except Exception as error:
                        # Keep the raw response and source V2 record untouched.
                        raise ValueError(f"offline grouped-credit replay rejected {name}: {error}") from error
                    binding = live.receipt(phase, name, prepared, release, config=target_config)
                    record = dict(binding=binding, status=status, grade=grade, response=response,
                                  offline_replay=dict(
                                      source_config=source_config,
                                      source_response=str(response_path),
                                      source_response_sha256=prod.digest(response),
                                      source_request_sha256=request,
                                      source_ticket=source_ticket,
                                      billed_cost_nanodollars=charge,
                                      method="strict_v7_offline_revalidation"))
                    path = target_root / phase / "completed" / (name + ".json")
                    live.freeze(path, json.dumps(record, ensure_ascii=False, indent=2).encode())
                    if ticket.get("state") == BILLED_FAILED:
                        ticket.update(state="settled", outcome="offline_revalidated_valid",
                                      status=status,
                                      revalidation=dict(
                                          config=target_config,
                                          response_sha256=prod.digest(response),
                                          grade_sha256=prod.digest(grade),
                                          amount=charge,
                                          method="strict_v7_offline_revalidation",
                                          timestamp=__import__("datetime").datetime.now(
                                              __import__("datetime").timezone.utc).isoformat()))
                    replayed[phase].append(name)
            live.atomic(BUDGET, ledger)
    return {"replayed": replayed,
            "completed": {phase: len(live.completed(release, phase, target_root))
                          for phase in ("diagnostic", "pilot")},
            "output": str(target_root)}


def reconcile_interrupted_main_evidence():
    """Retire one billed main request whose saved quote fails strict V7 evidence."""
    from datetime import datetime, timezone
    import ea465_live as live

    config = "boundless_reasoning_low_v2_grouped_v2"
    name = "gemini-3.5-flash-lite__2022-english-s1-q2"
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE) / "main"
    response_path = root / "responses" / (name + ".json")
    claim_path = root / "inflight" / (name + ".json")
    retired_path = root / "retired_inflight" / (name + ".json")
    if not response_path.is_file() or (root / "completed" / (name + ".json")).exists():
        raise ValueError("saved response missing or grade already completed")
    prepared = release.prepare("main", name)
    body = prepared[2]
    receipt = live.receipt("main", name, prepared, release)
    response = json.loads(response_path.read_bytes())
    verify(response, body, config=config)
    charge = usage_cost(response, body)
    try:
        live.evaluate(release, "main", prepared, response, config=config)
    except ValueError as error:
        if str(error) != "unmatched evidence":
            raise ValueError("saved response failed for a different reason") from error
    else:
        raise ValueError("saved response is valid; recover its grade instead")
    if claim_path.is_file():
        if json.loads(claim_path.read_bytes()) != receipt:
            raise ValueError("inflight receipt does not match current request")
    elif not retired_path.is_file() or json.loads(retired_path.read_bytes()) != receipt:
        raise ValueError("matching original receipt missing")
    ticket_name = f"{live.PIN}/{config}/main/{name}"
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        with budget_lock():
            ledger = load_budget()
            ticket = ledger.get(ticket_name)
            if (not ticket or ticket.get("request") != receipt["request"]
                    or ticket.get("amount") != charge or ticket.get("phase") != "main"):
                raise ValueError("billed budget ticket does not match receipt")
            if ticket["state"] == BILLED_FAILED:
                audit = ticket.get("reconciliation") or {}
                if audit.get("response_sha256") != prod.digest(response):
                    raise ValueError("prior reconciliation conflicts")
                return {"status": "already_reconciled", "charge_nanodollars": charge}
            if (ticket["state"] != "billed_pending_validation"
                    or ticket.get("reason") != "unmatched evidence"):
                raise ValueError("unexpected budget ticket state or failure")
            if claim_path.is_file():
                live.freeze(retired_path, claim_path.read_bytes())
                claim_path.unlink()
            ticket.update(state=BILLED_FAILED, outcome="failed_terminal_no_grade",
                          reconciliation=dict(method="offline_saved_invalid_response",
                              response_sha256=prod.digest(response),
                              receipt_sha256=prod.digest(receipt),
                              request_sha256=receipt["request"],
                              reported_cost_nanodollars=charge,
                              failure="unmatched evidence",
                              retired_inflight=str(retired_path),
                              timestamp=datetime.now(timezone.utc).isoformat()))
            live.atomic(BUDGET, ledger)
    return {"status": "reconciled", "charge_nanodollars": charge,
            "case": name, "retired_inflight": str(retired_path)}


CASE_FAILURE_PREFIXES = (
    "incomplete response", "invalid content", "unmatched evidence",
    "missing_attempt_evidence", "missing attempt evidence", "invalid evidence",
    "empty judge response", "no JSON object", "judge response missing",
    "batch response", "invalid awarded_marks", "awarded_marks out of range",
    "partial awarded_marks", "contradictory award", "duplicate evaluation",
    "contradictory attempt metadata",
    "evaluation item", "missing item ids", "unknown item ids",
    "invalid attempted", "evidence without attempt", "award without attempt",
    "missing reason", "invalid grade", "replay_score", "step_evidence",
    "invalid source-span", "unknown source-span", "irrelevant source-span",
    "cross-branch source-span",
    "invalid awarded value",
    "expected ",
)


def is_case_validation_failure(error):
    """Only explicit response defects may be quarantined and skipped."""
    if isinstance(error, json.JSONDecodeError):
        return True
    return type(error) is ValueError and str(error).startswith(CASE_FAILURE_PREFIXES)


def failure_category(reason):
    reason = str(reason or "").lower()
    if "evidence" in reason or "source-span" in reason:
        return "evidence"
    if "attempt metadata" in reason:
        return "or_attempt"
    if "awarded_marks" in reason or "contradictory award" in reason:
        return "award_fields"
    if "incomplete response" in reason:
        return "output_length"
    if "json" in reason or "content" in reason:
        return "json_content"
    return "other_validation"


def failure_policy(ledger, config, phase="main"):
    """Measure recent billed outcomes across restarts, excluding uncertain sends."""
    import ea465_live as live
    prefix = f"{live.PIN}/{config}/{phase}/"
    events = [failure_category(row.get("reason")) if row["state"] == BILLED_FAILED else None
              for ticket, row in ledger.items()
              if ticket.startswith(prefix) and row.get("state") in ("settled", BILLED_FAILED)]
    cause_sample = events[-CAUSE_WINDOW:]
    overall_sample = events[-OVERALL_WINDOW:]
    categories = Counter(x for x in cause_sample if x)
    overall_failures = sum(x is not None for x in overall_sample)
    cause = next((name for name, count in categories.items()
                  if len(cause_sample) == CAUSE_WINDOW and count >= CAUSE_LIMIT), None)
    stop = (f"sustained_{cause}" if cause else
            "widespread_validation_degradation" if len(overall_sample) == OVERALL_WINDOW
            and overall_failures >= OVERALL_LIMIT else None)
    return dict(stop=stop, recent40_attempts=len(cause_sample),
                recent40_categories=dict(categories),
                recent60_attempts=len(overall_sample),
                recent60_failures=overall_failures,
                recent60_failure_rate=round(overall_failures / len(overall_sample), 4)
                if overall_sample else 0.0)


def settle_case_failure(release, phase, name, error, *, storage_base=None, ledger_phase=None):
    """Called under the V7 writer lock after a verified, billed response."""
    import ea465_live as live
    if not is_case_validation_failure(error):
        raise ValueError("systemic validation failure; request remains pending") from error
    config = release.vercel_config
    base = live.route_root(release, live.LIVE) if storage_base is None else storage_base
    root = base / phase
    ledger_phase = phase if ledger_phase is None else ledger_phase
    response_path = root / "responses" / (name + ".json")
    claim_path = root / "inflight" / (name + ".json")
    retired_path = root / "retired_inflight" / (name + ".json")
    if not response_path.is_file() or (root / "completed" / (name + ".json")).exists():
        raise ValueError("saved response missing or grade already exists")
    prepared = release.prepare(phase, name)
    body = prepared[2]
    receipt = live.receipt(phase, name, prepared, release)
    response = json.loads(response_path.read_bytes())
    verify(response, body, config=config)
    charge = usage_cost(response, body)
    if not claim_path.is_file() or json.loads(claim_path.read_bytes()) != receipt:
        raise ValueError("unverified inflight receipt")
    ticket_name = f"{live.PIN}/{config}/{ledger_phase}/{name}"
    with budget_lock():
        ledger = load_budget()
        entry = ledger.get(ticket_name)
        if (not entry or entry.get("state") != "billed_pending_validation"
                or entry.get("request") != receipt["request"]
                or entry.get("amount") != charge):
            raise ValueError("unknown billing state for failed response")
        live.freeze(retired_path, claim_path.read_bytes())
        claim_path.unlink()
        reason = safe_reason(error)
        entry.update(state=BILLED_FAILED, outcome="failed_terminal_no_grade",
                     failure=type(error).__name__, reason=reason,
                     reconciliation=dict(method="verified_billed_case_failure",
                         response_sha256=prod.digest(response),
                         receipt_sha256=prod.digest(receipt),
                         reported_cost_nanodollars=charge,
                         validator_error=reason,
                         retired_inflight=str(retired_path)))
        live.atomic(BUDGET, ledger)
    queue_record = dict(case=name, config=config, phase=ledger_phase, status="ungraded_recovery",
                        reason=reason, response_sha256=prod.digest(response),
                        request_sha256=receipt["request"],
                        billed_cost_nanodollars=charge)
    live.freeze(root / "recovery_queue" / (name + ".json"),
                json.dumps(queue_record, sort_keys=True).encode())
    return queue_record


def progress_line(release, phase, started, processed, completed_count, failed_count, ledger_phase=None):
    import time
    ledger = load_budget()
    remaining = len(release.jobs[phase]) - completed_count - failed_count
    spent, held = budget_totals(ledger)
    elapsed = max(time.monotonic() - started, 1e-6)
    rate = processed / elapsed
    quality = failure_policy(ledger, release.vercel_config, ledger_phase or phase)
    print(json.dumps(dict(completed=completed_count, failed=failed_count, remaining=remaining,
                          spent_usd=spent / 1e9, reserved_usd=held / 1e9,
                          cases_per_hour=round(rate * 3600, 2),
                          eta_hours=round(remaining / rate / 3600, 2) if rate else None,
                          **quality)), flush=True)


def reconcile_pending_main():
    """Offline-settle saved billed main responses, then list every failed case."""
    import ea465_live as live
    config = "boundless_reasoning_low_v2_grouped_v2"
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE) / "main"
    recovered = []
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        ledger = load_budget()
        prefix = f"{live.PIN}/{config}/main/"
        for ticket, entry in ledger.items():
            if not ticket.startswith(prefix) or entry.get("state") != "billed_pending_validation":
                continue
            name = ticket[len(prefix):]
            response_path = root / "responses" / (name + ".json")
            if not response_path.is_file():
                raise ValueError("billed request has no saved response: " + name)
            prepared = release.prepare("main", name)
            response = json.loads(response_path.read_bytes())
            verify(response, prepared[2], config=config)
            try:
                live.evaluate(release, "main", prepared, response, config=config)
            except Exception as error:
                if not is_case_validation_failure(error):
                    raise
                recovered.append(settle_case_failure(release, "main", name, error))
            else:
                raise ValueError("saved response is valid and requires grade recovery: " + name)
        for name in terminal_failed_names("main", load_budget(), config):
            path = root / "recovery_queue" / (name + ".json")
            if path.exists():
                continue
            ticket = load_budget()[prefix + name]
            response_path = root / "responses" / (name + ".json")
            if not response_path.is_file():
                raise ValueError("terminal failure response missing: " + name)
            response = json.loads(response_path.read_bytes())
            record = dict(case=name, config=config, phase="main", status="ungraded_recovery",
                          reason=ticket.get("reason"), response_sha256=prod.digest(response),
                          request_sha256=ticket["request"],
                          billed_cost_nanodollars=ticket["amount"])
            live.freeze(path, json.dumps(record, sort_keys=True).encode())
    return dict(reconciled=recovered,
                recovery_queue_count=len(list((root / "recovery_queue").glob("*.json"))))


def reconcile_interrupted_uncertain():
    """Retain the full reservation when a sent request has no saved response."""
    import ea465_live as live
    config = "boundless_reasoning_low_v2_grouped_v2"
    name = "gemini-3.5-flash-lite__2022-sst-s3-q6"
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE) / "main"
    prepared = release.prepare("main", name)
    receipt = live.receipt("main", name, prepared, release)
    claim = root / "inflight" / (name + ".json")
    retired = root / "retired_inflight" / (name + ".json")
    if (root / "responses" / (name + ".json")).exists() or (root / "completed" / (name + ".json")).exists():
        raise ValueError("saved response exists; validate it before uncertain settlement")
    source = claim if claim.is_file() else retired
    if not source.is_file() or json.loads(source.read_bytes()) != receipt:
        raise ValueError("matching interrupted receipt missing")
    ticket_name = f"{live.PIN}/{config}/main/{name}"
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        with budget_lock():
            ledger = load_budget()
            entry = ledger.get(ticket_name)
            if (not entry or entry.get("request") != receipt["request"]
                    or entry.get("amount") != reserve_cost(prepared[2])):
                raise ValueError("uncertain request budget binding mismatch")
            if entry["state"] == UNCERTAIN_TERMINAL:
                return dict(status="already_reconciled", held_nanodollars=entry["amount"])
            if entry["state"] != "reserved":
                raise ValueError("interrupted request has unexpected billing state")
            if claim.is_file():
                live.freeze(retired, claim.read_bytes())
                claim.unlink()
            entry.update(state=UNCERTAIN_TERMINAL, outcome="ungraded_uncertain_charge",
                         reconciliation=dict(method="interrupted_no_saved_response",
                             receipt_sha256=prod.digest(receipt),
                             request_sha256=receipt["request"],
                             held_nanodollars=entry["amount"],
                             retired_inflight=str(retired)))
            live.atomic(BUDGET, ledger)
    live.freeze(root / "recovery_queue" / (name + ".json"),
                json.dumps(dict(case=name, status="ungraded_uncertain_charge",
                                request_sha256=receipt["request"],
                                held_nanodollars=reserve_cost(prepared[2])),
                           sort_keys=True).encode())
    return dict(status="reconciled_uncertain", held_nanodollars=reserve_cost(prepared[2]),
                retired_inflight=str(retired))


def markdown_quote_span(answer, quote):
    """Map a unique quote through Markdown bold markers to original answer bytes."""
    if not isinstance(quote, str) or not quote or quote in answer:
        return None
    characters, positions = [], []
    index = 0
    while index < len(answer):
        if answer.startswith("**", index):
            index += 2
            continue
        characters.append(answer[index])
        positions.append(index)
        index += 1
    needle = quote.replace("**", "")
    text = "".join(characters)
    if not needle or text.count(needle) != 1:
        return None
    start = text.index(needle)
    result = answer[positions[start]:positions[start + len(needle) - 1] + 1]
    if result == quote or result.replace("**", "") != needle:
        return None
    return result


def validated_markdown_repair(release, phase, name, prepared, original):
    """Return a fully validated quote-only repair, or None."""
    import copy
    import ea465_live as live
    answer = prepared[1]["answer"]
    try:
        parsed = json.loads(original["choices"][0]["message"]["content"])
        evaluations = parsed["results"][0]["evaluations"]
    except (TypeError, KeyError, IndexError, json.JSONDecodeError):
        return None
    changed = []
    for evaluation in evaluations:
        quote = evaluation.get("evidence")
        if quote and quote not in answer:
            span = markdown_quote_span(answer, quote)
            if span is None:
                return None
            changed.append(evaluation["item"])
            evaluation["evidence"] = span
    if not changed:
        return None
    corrected = copy.deepcopy(original)
    corrected["choices"][0]["message"]["content"] = json.dumps(
        parsed, ensure_ascii=False, separators=(",", ":"))
    try:
        status, grade = live.evaluate(release, phase, prepared, corrected,
                                      config=release.vercel_config)
    except (ValueError, KeyError, TypeError):
        return None
    if status != "valid":
        return None
    recovery = dict(method="unique_markdown_bold_span_v1",
                    original_response_sha256=prod.digest(original),
                    validated_response_sha256=prod.digest(corrected),
                    evidence_items=changed)
    return corrected, grade, recovery


def recover_markdown_evidence():
    """Create validated grades from uniquely formatted quotes; keep raw outputs."""
    import copy
    import ea465_live as live
    config = "boundless_reasoning_low_v2_grouped_v2"
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE) / "main"
    recovered, deferred = [], []
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        ledger = load_budget()
        for name in sorted(terminal_failed_names("main", ledger, config)):
            ticket_name = f"{live.PIN}/{config}/main/{name}"
            ticket = ledger[ticket_name]
            if ticket.get("reason") != "unmatched evidence":
                continue
            path = root / "responses" / (name + ".json")
            if not path.is_file():
                raise ValueError("failed response missing: " + name)
            original = json.loads(path.read_bytes())
            prepared = release.prepare("main", name)
            answer = prepared[1]["answer"]
            verify(original, prepared[2], config=config)
            if ticket.get("amount") != usage_cost(original, prepared[2]):
                raise ValueError("failed response charge mismatch")
            content = original["choices"][0]["message"].get("content")
            try:
                parsed = json.loads(content)
                evaluations = parsed["results"][0]["evaluations"]
            except (TypeError, KeyError, IndexError, json.JSONDecodeError):
                deferred.append(name)
                continue
            changed = []
            for evaluation in evaluations:
                quote = evaluation.get("evidence")
                if quote and quote not in answer:
                    span = markdown_quote_span(answer, quote)
                    if span is None:
                        changed = []
                        break
                    changed.append((evaluation["item"], quote, span))
                    evaluation["evidence"] = span
            if not changed:
                deferred.append(name)
                continue
            corrected = copy.deepcopy(original)
            corrected["choices"][0]["message"]["content"] = json.dumps(
                parsed, ensure_ascii=False, separators=(",", ":"))
            try:
                status, grade = live.evaluate(release, "main", prepared, corrected, config=config)
            except (ValueError, KeyError, TypeError):
                deferred.append(name)
                continue
            if status != "valid":
                deferred.append(name)
                continue
            binding = live.receipt("main", name, prepared, release)
            checkpoint = root / "completed" / (name + ".json")
            recovery = dict(method="unique_markdown_bold_span_v1",
                            original_response_sha256=prod.digest(original),
                            validated_response_sha256=prod.digest(corrected),
                            original_response_path=str(path),
                            evidence_items=[item for item, _, _ in changed],
                            original_charge_nanodollars=ticket["amount"])
            live.freeze(checkpoint, json.dumps(dict(binding=binding, status=status,
                         grade=grade, response=corrected, recovery=recovery),
                         ensure_ascii=False).encode())
            ticket.update(state="settled", status="valid", outcome="offline_evidence_recovery",
                          recovery=recovery)
            live.atomic(BUDGET, ledger)
            live.freeze(root / "recovered" / (name + ".json"),
                        json.dumps(recovery, sort_keys=True).encode())
            recovered.append(name)
    return dict(recovered=recovered, deferred=deferred,
                remaining_failed=len(terminal_failed_names("main", load_budget(), config)))


FORMAT_RECOVERY_CASES = frozenset({
    "gemini-3.5-flash-lite__2022-sst-s4-q9",
    "gemini-3.5-flash-lite__2023-english-s5-q4",
    "gemini-3.5-flash-lite__2023-english-s6-q3",
    "gemini-3.5-flash-lite__2023-maths-s2-q32",
})


def unique_format_span(answer, quote):
    """Find a unique original span differing only in bold markers/whitespace."""
    def compact(text):
        chars, offsets = [], []
        index = 0
        while index < len(text):
            if text.startswith("**", index):
                index += 2
                continue
            char = text[index]
            if char.isspace():
                if chars and chars[-1] != " ":
                    chars.append(" ")
                    offsets.append(index)
            else:
                chars.append(char)
                offsets.append(index)
            index += 1
        while chars and chars[-1] == " ":
            chars.pop()
            offsets.pop()
        return "".join(chars), offsets

    if not isinstance(quote, str) or not quote or quote in answer:
        return None
    haystack, offsets = compact(answer)
    needle, _ = compact(quote)
    if not needle or haystack.count(needle) != 1:
        return None
    start = haystack.index(needle)
    span = answer[offsets[start]:offsets[start + len(needle) - 1] + 1]
    return span if span and compact(span)[0] == needle else None


def recover_format_evidence():
    """Recover the four audited formatting-only failures without changing credit."""
    import copy
    import ea465_live as live
    config = "boundless_reasoning_low_v2_grouped_v2"
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE) / "main"
    recovered = []
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        ledger = load_budget()
        for name in sorted(FORMAT_RECOVERY_CASES):
            ticket_name = f"{live.PIN}/{config}/main/{name}"
            ticket = ledger.get(ticket_name)
            if not ticket or ticket.get("state") != BILLED_FAILED or ticket.get("reason") != "unmatched evidence":
                raise ValueError("format recovery ticket changed: " + name)
            path = root / "responses" / (name + ".json")
            original = json.loads(path.read_bytes())
            prepared = release.prepare("main", name)
            verify(original, prepared[2], config=config)
            if ticket.get("amount") != usage_cost(original, prepared[2]):
                raise ValueError("format recovery charge mismatch: " + name)
            parsed = json.loads(original["choices"][0]["message"]["content"])
            changed = []
            answer = prepared[1]["answer"]
            for evaluation in parsed["results"][0]["evaluations"]:
                quote = evaluation.get("evidence")
                if quote and quote not in answer:
                    span = unique_format_span(answer, quote)
                    if span is None:
                        raise ValueError("non-format evidence: " + name)
                    evaluation["evidence"] = span
                    changed.append(dict(item=evaluation["item"], original=quote,
                                        resolved=span, start=answer.index(span),
                                        end=answer.index(span) + len(span)))
            if not changed:
                raise ValueError("no format repair needed: " + name)
            corrected = copy.deepcopy(original)
            corrected["choices"][0]["message"]["content"] = json.dumps(
                parsed, ensure_ascii=False, separators=(",", ":"))
            status, grade = live.evaluate(release, "main", prepared, corrected, config=config)
            if status != "valid":
                raise ValueError("format repair did not yield a valid grade: " + name)
            binding = live.receipt("main", name, prepared, release)
            recovery = dict(method="unique_markdown_whitespace_span_v1",
                            original_response_path=str(path),
                            original_response_sha256=prod.digest(original),
                            validated_response_sha256=prod.digest(corrected),
                            original_charge_nanodollars=ticket["amount"],
                            evidence=changed)
            live.freeze(root / "completed" / (name + ".json"), json.dumps(
                dict(binding=binding, status=status, grade=grade, response=corrected,
                     recovery=recovery), ensure_ascii=False).encode())
            ticket.update(state="settled", status="valid", outcome="offline_evidence_recovery",
                          recovery=recovery)
            live.atomic(BUDGET, ledger)
            live.freeze(root / "recovered" / (name + ".json"),
                        json.dumps(recovery, ensure_ascii=False, sort_keys=True).encode())
            recovered.append(name)
    return recovered


def retry_root(base, config):
    return base / "vercel" / resolve_config(config)


def retry_validation_path(base, config):
    config = resolve_config(config)
    return retry_root(base, config) / ("pilot-validation-" + RETRY_SHA[config] + ".json")


def retry_body(prepared, config):
    original = prepared[2]
    if original != payload(original):
        raise ValueError("retry requires the unchanged original gateway body")
    body = payload_for(original, config)
    estimated = max(1, len(original["messages"][0]["content"].encode()) // 4 + body["max_tokens"])
    return body, estimated


def retry_receipt(name, prepared, config, body, estimated, release=None):
    binding = dict(live_receipt(prepared, name, release=release))
    original_request = binding["request"]
    binding.update(config_version=config, retry_config_sha256=CONFIG_SHA[config],
                   base_config_version=VERSION, base_request_sha256=original_request,
                   request=prod.digest(body), reserved=estimated)
    return binding


def live_receipt(prepared, name, release=None, config=None):
    import ea465_live as live
    if config is None and release is not None:
        config = getattr(release, "vercel_config", None)
    return live.receipt("pilot", name, prepared, release=release, config=config)


def retry_report(release, base, config):
    import ea465_live as live

    config = resolve_config(config)
    if config == VERSION:
        raise ValueError("retry report requires a versioned retry configuration")
    approval_path = live.route_root(release, base) / "teacher_approved_v1.json"
    if not approval_path.is_file():
        raise ValueError(
            "teacher_approved_v1.json is missing at " + str(approval_path)
            + ". Complete teacher validation before retrying the failed control."
        )
    forms = json.loads(approval_path.read_bytes())
    if set(forms) != set(DISPUTED):
        raise ValueError("both disputed controls require independent teacher decisions")
    expected = expected_pilot_job(release, forms, FAILED_PILOT)
    root = retry_root(base, config)
    rows, mismatches = {}, []
    for path in sorted((root / "pilot/completed").glob("*.json")):
        name = path.stem
        if name != FAILED_PILOT or name in rows:
            raise ValueError("foreign or duplicate retry checkpoint")
        record = json.loads(path.read_bytes())
        prepared = release.prepare("pilot", name)
        body, estimated = retry_body(prepared, config)
        binding = retry_receipt(name, prepared, config, body, estimated, release=release)
        if record["binding"] != binding:
            raise ValueError("stale retry checkpoint binding")
        status, grade = live.evaluate(release, "pilot", prepared,
                                      record["response"], config=config)
        grade["timestamp"] = record["grade"]["timestamp"]
        if status != record["status"] or prod.digest(grade) != prod.digest(record["grade"]):
            raise ValueError("retry checkpoint replay mismatch")
        if not live.matched(expected, {"status": status, "grade": grade}):
            mismatches.append(name)
        rows[name] = record
    report = dict(config=config, completed=len(rows), expected=1,
                  mismatches=mismatches, passed=len(rows) == 1 and not mismatches)
    return rows, report


def retry_validation_record(release, base, config, rows, report):
    config = resolve_config(config)
    return dict(config=config, config_sha256=RETRY_SHA[config],
                cases=sorted(rows), report=report,
                response_sha256={name: prod.digest(row["response"]) for name, row in rows.items()},
                checkpoint_sha256={name: prod.digest(row) for name, row in rows.items()},
                request_sha256={name: row["binding"]["request"] for name, row in rows.items()})


def pilot_gate(release, base=None, config=None):
    import ea465_live as live

    base = live.LIVE if base is None else base
    if config is None:
        config = getattr(release, "vercel_config", VERSION)
    config = resolve_config(config)
    decision_root = live.route_root(release, base)
    manifest = decision_root / ("pilot20-" + live.PILOT_SHA + ".json")
    if not manifest.is_file() or json.loads(manifest.read_bytes()) != list(release.jobs["pilot"].values()):
        raise ValueError("V2 pilot manifest missing or changed")
    original = live.completed(release, "pilot", decision_root)
    combined = dict(original)
    failed = terminal_failed_names("pilot", config=config)
    if config == VERSION:
        if failed and failed != {FAILED_PILOT}:
            raise ValueError("unexpected terminal failed controls in the frozen pilot")
    else:
        if failed:
            raise ValueError("unexpected terminal failed controls in the calibrated pilot")
    retries = {}
    if config == VERSION:
        for retry_name in RETRY_CONFIGS:
            rows, report = retry_report(release, base, retry_name)
            if not rows:
                continue
            validation_path = retry_validation_path(base, retry_name)
            if not validation_path.is_file():
                raise ValueError("unvalidated retry configuration " + retry_name)
            expected = retry_validation_record(release, base, retry_name, rows, report)
            if json.loads(validation_path.read_bytes()) != expected or not report["passed"]:
                raise ValueError("retry validation artifact mismatch: " + retry_name)
            for name in rows:
                if name not in failed:
                    raise ValueError("retry configuration covers a non-failed control")
                if name in combined:
                    raise ValueError("duplicate valid pilot checkpoint")
            combined.update(rows)
            retries[retry_name] = report
        if len(retries) > 1:
            raise ValueError("multiple retry configurations cannot satisfy one pilot gate")
    result = adjudicated_report(release, decision_root, combined)
    result.update(original_completed=len(original), retry_reports=retries,
                  isolated_failed=sorted(failed - combined.keys()))
    return result


def resume_pilot_names(release, base=None, ledger=None, config=None):
    import ea465_live as live

    base = live.LIVE if base is None else base
    done = live.completed(release, "pilot", live.route_root(release, base))
    if config is None:
        config = getattr(release, "vercel_config", None)
    failed = terminal_failed_names("pilot", ledger, config)
    return [name for name in release.jobs["pilot"] if name not in done and name not in failed]


def retry_control(release, base, config, live_request=False, key=None):
    import ea465_live as live

    config = resolve_config(config)
    if config == VERSION:
        raise ValueError("isolated retry requires a versioned retry configuration")
    name = FAILED_PILOT
    if name not in terminal_failed_names("pilot"):
        raise ValueError("failed pilot control has not been reconciled")
    if (live.route_root(release, base) / "pilot/completed" / (name + ".json")).exists():
        raise ValueError("failed control already completed under the original configuration")
    prepared = release.prepare("pilot", name)
    body, estimated = retry_body(prepared, config)
    binding = retry_receipt(name, prepared, config, body, estimated, release=release)
    root = retry_root(base, config)
    completed = root / "pilot/completed" / (name + ".json")
    plan = dict(case=name, config=config, config_sha256=RETRY_SHA[config],
                request_sha256=binding["request"],
                base_request_sha256=binding["base_request_sha256"],
                max_tokens=body["max_tokens"], reserved_nanodollars=reserve_cost(body),
                body=body)
    if not live_request:
        return dict(status="planned", **plan)

    ticket = f"{live.PIN}/{config}/pilot/{name}"
    ledger = load_budget()
    if ticket in ledger and ledger[ticket]["state"] == "settled":
        _, report = retry_report(release, base, config)
        return dict(status="already_validated", case=name, config=config, report=report)
    if ticket in ledger:
        raise ValueError("unresolved retry budget ticket")
    require_no_inflight("pilot", base=base)
    if completed.exists():
        _, report = retry_report(release, base, config)
        return dict(status="already_validated", case=name, config=config, report=report)
    if not key:
        raise ValueError("retry requires a gateway key")

    reserve_persisted(ticket, reserve_cost(body), phase="pilot", config=config,
                      name=name, request=prod.digest(body))
    pending = root / "pilot/inflight" / (name + ".json")
    live.atomic(pending, binding)
    try:
        response = send(body, key)
        live.atomic(root / "pilot/responses" / (name + ".json"), response)
        verify(response, body, config=config)
        charge = usage_cost(response, body)
        update_ledger(ticket, state="billed_pending_validation", amount=charge,
                      usage=response["usage"])
        status, grade = live.evaluate(release, "pilot", prepared, response, config=config)
    except Exception as exc:
        failure, reason = type(exc).__name__, safe_reason(exc)
        update_ledger(ticket, failure=failure, reason=reason)
        print("Stopped:", failure, reason)
        return dict(status="failed", case=name, config=config, failure=failure, reason=reason)
    record = dict(binding=binding, status=status, grade=grade, response=response)
    live.atomic(completed, record)
    update_ledger(ticket, state="settled", amount=charge, status=status)
    pending.unlink()
    rows, report = retry_report(release, base, config)
    if not report["passed"]:
        raise ValueError("isolated retry did not pass")
    validation = retry_validation_record(release, base, config, rows, report)
    live.freeze(retry_validation_path(base, config),
                json.dumps(validation, indent=2).encode())
    return dict(status="validated", case=name, config=config,
                reported_cost_nanodollars=charge, report=report)


def revalidate_retry(release, base, config):
    rows, report = retry_report(release, base, config)
    if not report["passed"]:
        raise ValueError("isolated retry is incomplete or mismatched")
    validation_path = retry_validation_path(base, config)
    if not validation_path.is_file():
        raise ValueError("retry validation artifact missing")
    expected = retry_validation_record(release, base, config, rows, report)
    if json.loads(validation_path.read_bytes()) != expected:
        raise ValueError("retry validation artifact mismatch")
    return report


_STOP_REQUESTED = False


def provisional_progress(config):
    """Offline provisional progress monitor. Never writes official storage."""
    import ea465_live as live
    config = resolve_config(config)
    if config not in SPAN_CONFIGS:
        raise ValueError("provisional mode requires a V3 span config")
    release = live.Release().routed("vercel", config)
    route = live.route_root(release, live.LIVE)
    completed_dir = route / "provisional" / "main" / "completed"
    rows = {}
    for path in sorted(completed_dir.glob("*.json")) if completed_dir.is_dir() else []:
        rows[path.stem] = json.loads(path.read_bytes())
    counts = Counter(row.get("status") for row in rows.values())
    mt = sorted(path.stat().st_mtime for path in completed_dir.glob("*.json")) if completed_dir.is_dir() else []
    ledger = load_budget()
    prefix = f"{live.PIN}/{config}/{PROVISIONAL_PHASE}/"
    entries = {t[len(prefix):]: row for t, row in ledger.items() if t.startswith(prefix)}
    failed_names = {name for name, row in entries.items()
                    if row.get("state") in (BILLED_FAILED, UNCERTAIN_TERMINAL)}
    pending = sum(1 for row in entries.values()
                  if row.get("state") in ("reserved", "billed_pending_validation"))
    prov_spent = sum(row.get("amount", 0) for row in entries.values()
                     if row.get("state") in SPENT_STATES)
    prov_held = sum(row.get("amount", 0) for row in entries.values()
                    if row.get("state") in ("reserved", UNCERTAIN_TERMINAL))
    official_done = set(live.merged(release, "main", live.LIVE))
    occupied = official_done | set(rows) | failed_names
    remaining = max(0, len(release.jobs["main"]) - len(occupied))
    spent, held = budget_totals(ledger)
    rate = None
    if len(mt) >= 2:
        elapsed = mt[-1] - mt[0]
        if elapsed > 0:
            rate = (len(mt) - 1) / elapsed
    return dict(config=config, phase=PROVISIONAL_PHASE,
                completed=len(rows), valid=counts.get("valid", 0),
                manual_review=counts.get("manual_review", 0),
                failed=len(failed_names), pending=pending, remaining=remaining,
                expenditure_usd=prov_spent / 1e9,
                provisional_spent_usd=prov_spent / 1e9,
                provisional_reserved_usd=prov_held / 1e9,
                total_spent_usd=spent / 1e9, total_reserved_usd=held / 1e9,
                remaining_budget_usd=max(0, CAP - spent - held) / 1e9,
                stop_remaining_usd=max(0, STOP_AT - spent - held) / 1e9,
                hard_cap_usd=CAP / 1e9, stop_at_usd=STOP_AT / 1e9,
                cases_per_hour=round(rate * 3600, 2) if rate else None,
                eta_hours=round(remaining / rate / 3600, 2) if rate and remaining else None)


def promote_provisional(config):
    """Crash-safe offline promotion after the existing V3 teacher approval gate."""
    import ea465_live as live
    from datetime import datetime, timezone
    config = resolve_config(config)
    if config not in SPAN_CONFIGS:
        raise ValueError("provisional promotion requires a V3 span config")
    release = live.Release().routed("vercel", config)
    route = live.route_root(release, live.LIVE)
    live.require_pilot(release, live.LIVE)
    provisional_base = route / "provisional"
    completed_dir = provisional_base / "main" / "completed"
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        ledger = load_budget()
        prefix = f"{live.PIN}/{config}/{PROVISIONAL_PHASE}/"
        busy = [t for t, row in ledger.items() if t.startswith(prefix)
                and row.get("state") in ("reserved", "billed_pending_validation")]
        if busy:
            raise ValueError("unresolved provisional ledger request: " + busy[0])
        inflight = sorted((provisional_base / "main" / "inflight").glob("*.json"))
        if inflight:
            raise ValueError("unresolved provisional inflight: " + inflight[0].name)
        provisional_done = live.completed(release, "main", provisional_base)
        promoted, already = [], []
        official_dir = route / "main" / "completed"
        for name in sorted(provisional_done):
            record = provisional_done[name]
            prepared = release.prepare("main", name)
            binding = live.receipt("main", name, prepared, release)
            if record.get("binding") != binding:
                raise ValueError("provisional binding mismatch: " + name)
            response = record["response"]
            verify(response, prepared[2], config=config)
            charge = usage_cost(response, prepared[2])
            prov_path = completed_dir / (name + ".json")
            official_path = official_dir / (name + ".json")
            data = prov_path.read_bytes()
            if official_path.exists():
                if official_path.read_bytes() != data:
                    raise ValueError("official checkpoint conflict: " + name)
                existed = True
            else:
                live.freeze(official_path, data)
                existed = False
            prov_ticket = prefix + name
            off_ticket = f"{live.PIN}/{config}/main/{name}"
            with budget_lock():
                current = load_budget()
                prov_entry = current.get(prov_ticket)
                off_entry = current.get(off_ticket)
                if prov_entry is not None:
                    if (prov_entry.get("state") != "settled"
                            or prov_entry.get("amount") != charge
                            or prov_entry.get("request") != binding["request"]):
                        raise ValueError("provisional ledger mismatch: " + name)
                    if off_entry is None:
                        entry = dict(prov_entry)
                        entry["phase"] = "main"
                        entry["promoted_from"] = PROVISIONAL_PHASE
                        entry["promoted_at"] = datetime.now(timezone.utc).isoformat()
                        current[off_ticket] = entry
                    elif (off_entry.get("state") != "settled"
                            or off_entry.get("amount") != charge
                            or off_entry.get("request") != binding["request"]):
                        raise ValueError("official ledger conflict: " + name)
                    del current[prov_ticket]
                    live.atomic(BUDGET, current)
                elif off_entry is None:
                    raise ValueError("missing provisional ledger ticket: " + name)
                elif (off_entry.get("state") != "settled"
                        or off_entry.get("amount") != charge
                        or off_entry.get("request") != binding["request"]):
                    raise ValueError("official ledger conflict: " + name)
            (already if existed else promoted).append(name)
        return dict(promoted=promoted, already_promoted=already,
                    provisional_completed=len(provisional_done), remaining_provisional=0,
                    official_main_completed=len(list(official_dir.glob("*.json"))))


def _main():
    import ea465_live as live
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["diagnostic", "pilot", "main", "heldout", "progress", "prepare", "revalidate", "reconcile", "reconcile_grouped_step", "replay_grouped_credit", "reconcile_interrupted_main", "reconcile_pending_main", "recover_markdown_evidence", "recover_format_evidence", "reconcile_interrupted_uncertain", "provisional_progress", "promote_provisional", "reconcile_provisional_inflight", "reconcile_provisional_interrupted", "reconcile_provisional_uncertain", "reconcile_v3_provisional_inflight"])
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--provisional", action="store_true")
    parser.add_argument("--config", default=VERSION)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--case", dest="case")
    args = parser.parse_args()
    config = resolve_config(args.config)
    if args.provisional and args.phase not in ("main", "provisional_progress"):
        parser.error("--provisional is valid only for main or provisional_progress")
    if args.phase == "provisional_progress":
        if args.live:
            parser.error("--live is not valid for provisional_progress")
        print(json.dumps(provisional_progress(config), sort_keys=True))
        return
    if args.phase == "promote_provisional":
        if args.live:
            parser.error("--live is not valid for promote_provisional")
        print(json.dumps(promote_provisional(config), sort_keys=True))
        return
    if args.phase.startswith("reconcile_") and "provisional" in args.phase:
        if args.live:
            parser.error("--live is not valid for provisional reconciliation")
        fn = reconcile_provisional_inflight
        print(json.dumps(fn(config=config, name=args.case, dry_run=args.dry_run), sort_keys=True))
        return
    if args.phase == "reconcile":
        if args.live:
            parser.error("--live is not valid for reconcile")
        print(json.dumps(reconcile_diagnostic(args.config), sort_keys=True))
        return
    if args.phase == "reconcile_grouped_step":
        if args.live:
            parser.error("--live is not valid for offline failure reconciliation")
        print(json.dumps(reconcile_grouped_step_failure(config=args.config), sort_keys=True))
        return
    if args.phase == "replay_grouped_credit":
        if args.live:
            parser.error("--live is not valid for offline checkpoint revalidation")
        if config != "boundless_reasoning_low_v2_grouped_v2":
            parser.error("replay_grouped_credit requires --config boundless_reasoning_low_v2_grouped_v2")
        print(json.dumps(replay_grouped_credit_pilot(), sort_keys=True))
        return
    if args.phase == "reconcile_interrupted_main":
        if args.live or config != "boundless_reasoning_low_v2_grouped_v2":
            parser.error("offline reconciliation requires the exact grouped V2 config")
        print(json.dumps(reconcile_interrupted_main_evidence(), sort_keys=True))
        return
    if args.phase == "reconcile_pending_main":
        if args.live or config != "boundless_reasoning_low_v2_grouped_v2":
            parser.error("offline main reconciliation requires the exact grouped V2 config")
        print(json.dumps(reconcile_pending_main(), sort_keys=True))
        return
    if args.phase == "recover_markdown_evidence":
        if args.live or config != "boundless_reasoning_low_v2_grouped_v2":
            parser.error("offline Markdown recovery requires the exact grouped V2 config")
        print(json.dumps(recover_markdown_evidence(), sort_keys=True))
        return
    if args.phase == "recover_format_evidence":
        if args.live or config != "boundless_reasoning_low_v2_grouped_v2":
            parser.error("offline format recovery requires the exact grouped V2 config")
        print(json.dumps(recover_format_evidence(), sort_keys=True))
        return
    if args.phase == "reconcile_interrupted_uncertain":
        if args.live or config != "boundless_reasoning_low_v2_grouped_v2":
            parser.error("offline uncertain settlement requires the exact grouped V2 config")
        print(json.dumps(reconcile_interrupted_uncertain(), sort_keys=True))
        return
    if args.phase == "progress":
        print(json.dumps(progress()))
        return
    if args.phase in ("prepare", "revalidate"):
        release = live.Release().routed("vercel", config)
        root = live.route_root(release, live.LIVE)
        if args.phase == "prepare":
            controls = list(release.jobs["pilot"].values())
            live.freeze(root / ("pilot20-" + live.PILOT_SHA + ".json"),
                        json.dumps(controls, indent=2).encode())
            path = root / "teacher_template_v1.json"
            live.freeze(path, json.dumps(teacher_form(release), indent=2).encode())
            if config in SPAN_CONFIGS:
                old = live.Release().routed("vercel", "boundless_reasoning_low_v2_grouped_v2")
                source = live.route_root(old, live.LIVE) / "teacher_approved_v1.json"
                if source.is_file():
                    forms = json.loads(source.read_bytes())
                    if set(forms) != set(DISPUTED):
                        raise ValueError("teacher approval carryover has wrong controls")
                    for name in DISPUTED:
                        expected_pilot_job(release, forms, name)
                    live.freeze(root / "teacher_approved_v1.json", source.read_bytes())
                    live.freeze(root / "teacher_approval_carryover_v1.json", json.dumps(
                        dict(source_path=str(source), source_sha256=prod.sha(source.read_bytes()),
                             config=config, control_sha256={name: prod.digest(release.jobs["pilot"][name])
                                                             for name in DISPUTED}),
                        sort_keys=True, indent=2).encode())
                done = live.completed(release, "pilot", root)
                if V3_REVIEW_CONTROLS <= set(done):
                    pack = v3_review_pack(release, root, done)
                    live.freeze(root / V3_REVIEW_PACK,
                                json.dumps(pack, indent=2, sort_keys=True).encode())
                    live.freeze(root / V3_REVIEW_TEMPLATE,
                                json.dumps(v3_review_template(pack), indent=2, sort_keys=True).encode())
            print(path)
        else:
            try:
                live.require_pilot(release, live.LIVE)
            except (FileNotFoundError, ValueError) as exc:
                print(str(exc))
                return 2
            print("Vercel pilot passed")
        return
    if not args.live or not os.environ.get("AI_GATEWAY_API_KEY"):
        parser.error("explicit --live and AI_GATEWAY_API_KEY required")
    release = live.Release().routed("vercel", config)
    phase = args.phase
    provisional = bool(args.provisional)
    if provisional and (phase != "main" or config not in SPAN_CONFIGS):
        parser.error("--provisional requires main and a V3 span config")
    route = live.route_root(release, live.LIVE)
    if provisional:
        ledger_phase = PROVISIONAL_PHASE
        root = route / "provisional"
        heldout_names = set(release.jobs["heldout"])
        if any(name.startswith("2026-") or name in heldout_names for name in release.jobs["main"]):
            raise ValueError("main queue contains held-out 2026 cases")
    else:
        ledger_phase = phase
        root = route
    if not provisional and phase == "main":
        prov_dir = route / "provisional" / "main" / "completed"
        official_done = set(live.merged(release, "main", live.LIVE))
        if prov_dir.is_dir() and any(path.stem not in official_done for path in prov_dir.glob("*.json")):
            raise ValueError("unpromoted provisional checkpoints exist; promote after teacher approval")
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        ledger = load_budget()
        if not ledger and route.exists() and any(path for folder in ("completed", "inflight", "responses")
                                                    for path in route.rglob(folder + "/*.json")):
            raise ValueError("missing gateway budget")
        controls = list(release.jobs["pilot"].values())
        live.freeze(route / ("pilot20-"+live.PILOT_SHA+".json"), json.dumps(controls, indent=2).encode())
        require_no_inflight(phase, root=root)
        if phase != "diagnostic" and not live.completed(release, "diagnostic", route):
            raise ValueError("gateway diagnostic required")
        if phase in ("main", "heldout"):
            if provisional:
                done = live.completed(release, "main", root)
                excluded_official = set(live.merged(release, "main", live.LIVE))
            else:
                live.require_pilot(release, live.LIVE)
                if phase == "heldout" and len(live.merged(release,"main",live.LIVE)) != len(release.jobs["main"]):
                    raise ValueError("finish ready main queue first")
                done = live.merged(release, phase, live.LIVE)
                excluded_official = set()
        else:
            done = live.completed(release, phase, root)
            excluded_official = set()
        excluded = set(done) | excluded_official
        excluded |= terminal_failed_names(ledger_phase, ledger, config)
        import time
        started = time.monotonic()
        processed = 0
        failed_count = len(terminal_failed_names(ledger_phase, ledger, config))
        if phase == "main":
            progress_line(release, phase, started, processed, len(done), failed_count, ledger_phase=ledger_phase)
            policy = failure_policy(ledger, config, ledger_phase)
            if policy["stop"]:
                print("Stopped: " + policy["stop"])
                return 2
        for name in release.jobs[phase]:
            if _STOP_REQUESTED:
                print("Ctrl+C requested: current request settled; stopping before next reservation", flush=True)
                return 0
            if name in excluded:
                continue
            prepared = release.prepare(phase, name)
            body = prepared[2]
            require_no_inflight(phase, name, root=root)
            ticket = f"{live.PIN}/{config}/{ledger_phase}/{name}"
            reserve_persisted(ticket, reserve_cost(body), phase=ledger_phase, request=prod.digest(body))
            pending = root / phase / "inflight" / (name+".json")
            binding = live.receipt(phase, name, prepared, release)
            live.atomic(pending, binding)
            billed = False
            try:
                response = send(body, os.environ["AI_GATEWAY_API_KEY"])
                live.atomic(root / phase / "responses" / (name+".json"), response)
                verify(response, body, config=config)
                charge = usage_cost(response, body)
                update_ledger(ticket, state="billed_pending_validation", amount=charge,
                              usage=response["usage"])
                billed = True
                status, grade = live.evaluate(release, phase, prepared, response, config=config)
            except Exception as exc:
                if phase == "main" and billed and str(exc) == "unmatched evidence":
                    repair = validated_markdown_repair(release, phase, name, prepared, response)
                    if repair is not None:
                        corrected, grade, recovery = repair
                        recovery.update(original_response_path=str(root / phase / "responses" / (name + ".json")),
                                        original_charge_nanodollars=charge)
                        record = dict(binding=binding, status="valid", grade=grade,
                                      response=corrected, recovery=recovery)
                        live.atomic(root / phase / "completed" / (name + ".json"), record)
                        update_ledger(ticket, state="settled", amount=charge, status="valid",
                                      outcome="inline_markdown_evidence_recovery", recovery=recovery)
                        pending.unlink()
                        done[name] = record
                        processed += 1
                        if processed % 10 == 0:
                            progress_line(release, phase, started, processed, len(done), failed_count, ledger_phase=ledger_phase)
                        continue
                if phase == "main" and billed and is_case_validation_failure(exc):
                    settle_case_failure(release, phase, name, exc,
                                        storage_base=root, ledger_phase=ledger_phase)
                    failed_count += 1
                    processed += 1
                    progress_line(release, phase, started, processed, len(done), failed_count, ledger_phase=ledger_phase)
                    policy = failure_policy(load_budget(), config, ledger_phase)
                    if policy["stop"]:
                        print("Stopped: " + policy["stop"])
                        return 2
                    continue
                failure, reason = type(exc).__name__, safe_reason(exc)
                update_ledger(ticket, failure=failure, reason=reason)
                print("Stopped:", failure, reason)
                return 2
            record = dict(binding=binding, status=status, grade=grade, response=response)
            live.atomic(root / phase / "completed" / (name+".json"), record)
            update_ledger(ticket, state="settled", amount=charge, status=status)
            pending.unlink()
            done[name] = record
            processed += 1
            if phase == "main" and processed % 10 == 0:
                progress_line(release, phase, started, processed, len(done), failed_count, ledger_phase=ledger_phase)
        if phase == "pilot":
            print(live.pilot_report(release, phase, done))
            if (root / "teacher_approved_v1.json").exists():
                live.require_pilot(release, live.LIVE)
            else:
                print("Production awaits teacher decisions")
                return 2


def main():
    """First Ctrl+C requests a clean stop after the active request settles."""
    import signal
    global _STOP_REQUESTED
    _STOP_REQUESTED = False
    previous = signal.getsignal(signal.SIGINT)

    def request_stop(_signum, _frame):
        global _STOP_REQUESTED
        if not _STOP_REQUESTED:
            print("Ctrl+C received: finishing the active request", flush=True)
        _STOP_REQUESTED = True

    signal.signal(signal.SIGINT, request_stop)
    try:
        return _main()
    finally:
        signal.signal(signal.SIGINT, previous)


# V3 provisional inflight reconciliation utility (offline, versioned).
try:
    from ea465_v3_provisional_reconcile import *
except Exception:
    pass

if __name__ == "__main__":
    raise SystemExit(main())

