"""Offline V3 provisional inflight reconciliation utility."""

import json

import ea465_live as live
import ea465_vercel as gateway
import production_v6 as prod

V3 = "boundless_reasoning_low_v3_spans_v1"
UNCERTAIN_TERMINAL = gateway.UNCERTAIN_TERMINAL
BILLED_FAILED = gateway.BILLED_FAILED
PROVISIONAL_PHASE = gateway.PROVISIONAL_PHASE
SPAN_CONFIGS = gateway.SPAN_CONFIGS
resolve_config = gateway.resolve_config
load_budget = gateway.load_budget
budget_lock = gateway.budget_lock
reserve_cost = gateway.reserve_cost
is_case_validation_failure = gateway.is_case_validation_failure
safe_reason = gateway.safe_reason
usage_cost = gateway.usage_cost


def _find_name(config, root, name=None):
    if name:
        return name
    claim_dir = root / "provisional" / "main" / "inflight"
    claims = sorted(p.stem for p in claim_dir.glob("*.json")) if claim_dir.is_dir() else []
    if len(claims) == 1:
        return claims[0]
    retired_dir = root / "provisional" / "main" / "retired_inflight"
    retired = sorted(p.stem for p in retired_dir.glob("*.json")) if retired_dir.is_dir() else []
    if len(retired) == 1:
        return retired[0]
    prefix = f"{live.PIN}/{config}/provisional_main/"
    ledger = load_budget()
    matches = [t[len(prefix):] for t in ledger if t.startswith(prefix)
               and ledger[t].get("state") in ("reserved", "billed_pending_validation",
                                             UNCERTAIN_TERMINAL, BILLED_FAILED)]
    if len(matches) == 1:
        return matches[0]
    if claims:
        raise ValueError("multiple V3 provisional inflight claims: " + ", ".join(claims))
    if retired:
        raise ValueError("multiple retired V3 provisional inflight claims: " + ", ".join(retired))
    if matches:
        raise ValueError("multiple V3 provisional budget claims: " + ", ".join(matches))
    raise ValueError("no V3 provisional inflight claim found")


def reconcile(config=None, name=None, dry_run=False):
    global resolve_config, load_budget, budget_lock, reserve_cost
    global is_case_validation_failure, safe_reason, usage_cost
    resolve_config = gateway.resolve_config
    load_budget = gateway.load_budget
    budget_lock = gateway.budget_lock
    reserve_cost = gateway.reserve_cost
    is_case_validation_failure = gateway.is_case_validation_failure
    safe_reason = gateway.safe_reason
    usage_cost = gateway.usage_cost
    config = resolve_config(config) if config else V3
    if config not in SPAN_CONFIGS:
        raise ValueError("provisional reconciliation requires a V3 span config")
    release = live.Release().routed("vercel", config)
    root = live.route_root(release, live.LIVE)
    name = _find_name(config, root, name)
    phase = "main"
    prov_root = root / "provisional"
    claim_path = prov_root / phase / "inflight" / (name + ".json")
    retired_path = prov_root / phase / "retired_inflight" / (name + ".json")
    response_path = prov_root / phase / "responses" / (name + ".json")
    completed_path = prov_root / phase / "completed" / (name + ".json")
    recovery_path = prov_root / phase / "recovery_queue" / (name + ".json")
    ticket_name = f"{live.PIN}/{config}/{PROVISIONAL_PHASE}/{name}"

    try:
        with live._FileLock(live.LIVE / "writer.lock", timeout=0):
            pass
    except Exception as exc:
        raise ValueError("active evaluation worker detected") from exc

    prepared = release.prepare(phase, name)
    x, candidate, body, _estimated = prepared
    receipt = live.receipt(phase, name, prepared, release, config=config)
    request_digest = prod.digest(body)
    candidate_digest = prod.digest(candidate)
    try:
        scheme = release.audit.schemes[x["question_id"]]
    except Exception:
        scheme = None
    rubric_digest = prod.digest(scheme) if scheme is not None else None

    source_path = claim_path if claim_path.is_file() else retired_path
    if not source_path.is_file():
        raise ValueError("matching interrupted receipt missing")
    try:
        claim_data = json.loads(source_path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("unreadable interrupted receipt") from exc
    if claim_data != receipt:
        raise ValueError("interrupted receipt mismatch")
    if claim_data.get("config_version") != config:
        raise ValueError("configuration hash mismatch")
    if claim_data.get("request") != request_digest:
        raise ValueError("request hash mismatch")
    if claim_data.get("candidate") not in (None, candidate_digest):
        raise ValueError("candidate hash mismatch")

    job = (release.jobs.get(phase) or {}).get(name, {})
    if isinstance(job, dict):
        if ("rubric_sha256" in job and rubric_digest is not None
                and job["rubric_sha256"] != rubric_digest):
            raise ValueError("rubric hash mismatch")

    ledger = load_budget()
    entry = ledger.get(ticket_name)
    if not isinstance(entry, dict):
        raise ValueError("budget ticket missing")
    if entry.get("phase") != PROVISIONAL_PHASE:
        raise ValueError("budget ticket phase mismatch")
    if entry.get("request") != request_digest:
        raise ValueError("budget ticket request hash mismatch")
    if entry.get("state") not in ("reserved", "billed_pending_validation", BILLED_FAILED,
                                 UNCERTAIN_TERMINAL, "settled"):
        raise ValueError("unexpected budget ticket state")
    reserved_amount = entry.get("amount")
    if entry.get("state") == "reserved" and reserved_amount != reserve_cost(body):
        raise ValueError("budget ticket amount mismatch")
    state_before = entry.get("state")
    completed_exists = completed_path.is_file()
    response_exists = response_path.is_file()

    saved_response = None
    if response_exists:
        try:
            saved_response = json.loads(response_path.read_bytes())
        except (OSError, ValueError) as exc:
            raise ValueError("unreadable saved response") from exc

    proposed_state = state_before
    proposed_changes = []
    validation_error = None
    charge = None
    evaluate_status = None
    evaluate_grade = None

    if completed_exists or state_before in ("settled", BILLED_FAILED, UNCERTAIN_TERMINAL):
        proposed_state = state_before
    elif saved_response is not None:
        try:
            gateway.verify(saved_response, body, config=config)
        except Exception as exc:
            raise ValueError("saved response hash or cost mismatch") from exc
        charge = usage_cost(saved_response, body)
        if not isinstance(charge, int) or charge < 0 or charge > reserve_cost(body):
            raise ValueError("invalid saved response charge")
        try:
            evaluate_status, evaluate_grade = live.evaluate(
                release, phase, prepared, saved_response, config=config)
        except Exception as exc:
            validation_error = exc
            proposed_state = BILLED_FAILED if is_case_validation_failure(exc) else UNCERTAIN_TERMINAL
        else:
            proposed_state = "settled"
    else:
        proposed_state = UNCERTAIN_TERMINAL

    if claim_path.is_file():
        proposed_changes.append(f"preserve {claim_path} as {retired_path}")
        proposed_changes.append(f"remove {claim_path}")
    if proposed_state == UNCERTAIN_TERMINAL and state_before != UNCERTAIN_TERMINAL:
        proposed_changes.append(f"set {ticket_name} state to {UNCERTAIN_TERMINAL}")
        proposed_changes.append(f"write {recovery_path}")
    elif proposed_state == BILLED_FAILED:
        proposed_changes.append(f"set {ticket_name} state to {BILLED_FAILED}")
        proposed_changes.append(f"write {recovery_path}")
    elif proposed_state == "settled":
        proposed_changes.append(f"set {ticket_name} state to settled")
        proposed_changes.append(f"write {completed_path}")

    result = {
        "dry_run": dry_run,
        "case": name,
        "config": config,
        "phase": PROVISIONAL_PHASE,
        "scope": "provisional/main",
        "state_before": state_before,
        "proposed_state": proposed_state,
        "claim_path": str(claim_path),
        "retired_path": str(retired_path),
        "response_path": str(response_path),
        "completed_path": str(completed_path),
        "recovery_queue_path": str(recovery_path),
        "budget_ticket": ticket_name,
        "response_found": response_exists,
        "completed_found": completed_exists,
        "candidate_sha256": candidate_digest,
        "rubric_sha256": rubric_digest,
        "request_sha256": request_digest,
        "proposed_changes": proposed_changes,
    }
    if charge is not None:
        result["charge_nanodollars"] = charge
    if evaluate_status is not None:
        result["validated_status"] = evaluate_status

    if dry_run:
        return result

    # Already reconciled.
    if state_before == UNCERTAIN_TERMINAL:
        if claim_path.is_file():
            try:
                live.freeze(retired_path, claim_path.read_bytes())
                claim_path.unlink()
            except Exception:
                pass
        if not recovery_path.is_file():
            live.freeze(recovery_path, json.dumps(
                {"case": name, "status": "ungraded_uncertain_charge",
                 "request_sha256": request_digest,
                 "held_nanodollars": reserved_amount or reserve_cost(body)},
                sort_keys=True).encode())
        result.update(status="already_reconciled", state_after=UNCERTAIN_TERMINAL,
                      retired_inflight=str(retired_path),
                      recovery_queue=str(recovery_path),
                      held_nanodollars=reserved_amount or reserve_cost(body))
        return result
    if completed_exists and state_before == "settled":
        result.update(status="already_reconciled", state_after="settled",
                      completed_checkpoint=str(completed_path))
        return result
    if state_before == BILLED_FAILED:
        result.update(status="already_reconciled", state_after=BILLED_FAILED)
        return result

    # Saved response: validation failure.
    if saved_response is not None and validation_error is not None:
        if not is_case_validation_failure(validation_error):
            raise ValueError("systemic validation failure; reservation preserved") from validation_error
        if claim_path.is_file():
            if json.loads(claim_path.read_bytes()) != receipt:
                raise ValueError("interrupted receipt mismatch")
            live.freeze(retired_path, claim_path.read_bytes())
            claim_path.unlink()
        elif not retired_path.is_file() or json.loads(retired_path.read_bytes()) != receipt:
            raise ValueError("matching interrupted receipt missing")
        with budget_lock():
            current = load_budget()
            cur = current.get(ticket_name)
            if (not cur or cur.get("state") not in ("reserved", "billed_pending_validation")
                    or cur.get("request") != request_digest):
                raise ValueError("budget ticket changed during reconciliation")
            cur.update(state=BILLED_FAILED, amount=charge,
                       outcome="failed_terminal_no_grade",
                       failure=type(validation_error).__name__,
                       reason=safe_reason(validation_error),
                       reconciliation={"method": "verified_billed_case_failure",
                                       "response_sha256": prod.digest(saved_response),
                                       "receipt_sha256": prod.digest(receipt),
                                       "reported_cost_nanodollars": charge,
                                       "validator_error": safe_reason(validation_error),
                                       "retired_inflight": str(retired_path)})
            live.atomic(gateway.BUDGET, current)
        live.freeze(recovery_path, json.dumps(
            {"case": name, "config": config, "phase": PROVISIONAL_PHASE,
             "status": "ungraded_recovery", "reason": safe_reason(validation_error),
             "response_sha256": prod.digest(saved_response),
             "request_sha256": request_digest,
             "billed_cost_nanodollars": charge}, sort_keys=True).encode())
        result.update(status="reconciled_failed", state_after=BILLED_FAILED,
                      retired_inflight=str(retired_path),
                      recovery_queue=str(recovery_path),
                      charge_nanodollars=charge)
        return result

    # Saved response: valid.
    if saved_response is not None:
        if claim_path.is_file():
            if json.loads(claim_path.read_bytes()) != receipt:
                raise ValueError("interrupted receipt mismatch")
            live.freeze(retired_path, claim_path.read_bytes())
            claim_path.unlink()
        elif not retired_path.is_file() or json.loads(retired_path.read_bytes()) != receipt:
            raise ValueError("matching interrupted receipt missing")

        if completed_path.exists():
            existing = json.loads(completed_path.read_bytes())
            if (existing.get("binding") != receipt
                    or existing.get("status") != evaluate_status
                    or prod.digest(existing.get("response")) != prod.digest(saved_response)):
                raise ValueError("existing provisional checkpoint conflicts")
        else:
            record = {"binding": receipt, "status": evaluate_status,
                      "grade": evaluate_grade, "response": saved_response}
            live.freeze(completed_path, json.dumps(record, ensure_ascii=False).encode())

        with budget_lock():
            current = load_budget()
            cur = current.get(ticket_name)
            if not cur or cur.get("request") != request_digest:
                raise ValueError("budget ticket changed during reconciliation")
            cur.update(state="settled", amount=charge, status=evaluate_status,
                       reconciliation={"method": "offline_saved_response",
                                       "response_sha256": prod.digest(saved_response),
                                       "checkpoint_sha256": prod.sha(completed_path.read_bytes()),
                                       "request": request_digest,
                                       "reserved_nanodollars": reserved_amount or reserve_cost(body),
                                       "reported_cost_nanodollars": charge,
                                       "retired_inflight": str(retired_path),
                                       "timestamp": __import__("datetime").datetime.now(
                                           __import__("datetime").timezone.utc).isoformat()})
            live.atomic(gateway.BUDGET, current)
        result.update(status="reconciled", state_after="settled",
                      retired_inflight=str(retired_path),
                      completed_checkpoint=str(completed_path),
                      charge_nanodollars=charge, validated_status=evaluate_status)
        return result

    # No saved response: preserve full reservation.
    if claim_path.is_file():
        if json.loads(claim_path.read_bytes()) != receipt:
            raise ValueError("interrupted receipt mismatch")
        live.freeze(retired_path, claim_path.read_bytes())
        claim_path.unlink()
    elif not retired_path.is_file() or json.loads(retired_path.read_bytes()) != receipt:
        raise ValueError("matching interrupted receipt missing")

    held = reserved_amount if isinstance(reserved_amount, int) else reserve_cost(body)
    with budget_lock():
        current = load_budget()
        cur = current.get(ticket_name)
        if (not cur or cur.get("request") != request_digest
                or cur.get("amount") != reserve_cost(body)):
            raise ValueError("uncertain request budget binding mismatch")
        if cur.get("state") == UNCERTAIN_TERMINAL:
            pass
        elif cur.get("state") != "reserved":
            raise ValueError("interrupted request has unexpected billing state")
        else:
            cur.update(state=UNCERTAIN_TERMINAL, outcome="ungraded_uncertain_charge",
                       reconciliation={"method": "interrupted_no_saved_response",
                                       "receipt_sha256": prod.digest(receipt),
                                       "request_sha256": request_digest,
                                       "held_nanodollars": held,
                                       "retired_inflight": str(retired_path)})
            live.atomic(gateway.BUDGET, current)
    if not recovery_path.is_file():
        live.freeze(recovery_path, json.dumps(
            {"case": name, "status": "ungraded_uncertain_charge",
             "request_sha256": request_digest, "held_nanodollars": held},
            sort_keys=True).encode())
    result.update(status="reconciled_uncertain", state_after=UNCERTAIN_TERMINAL,
                  retired_inflight=str(retired_path), recovery_queue=str(recovery_path),
                  held_nanodollars=held)
    return result


# Aliases expected by callers/tests.
reconcile_provisional_inflight = reconcile
reconcile_provisional_interrupted = reconcile
reconcile_provisional_uncertain = reconcile
reconcile_v3_provisional_inflight = reconcile
reconcile_v3_provisional_interrupted = reconcile
reconcile_v3_provisional_uncertain = reconcile
reconcile_provisional_main_inflight = reconcile
reconcile_provisional_interrupted_uncertain = reconcile
