"""Isolated, fail-closed concurrent transport for the approved V2 GLM judge.

No account rate entitlement is bundled. Live use requires a separately approved,
account-scoped policy; tests inject a policy and a mock transport.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
import time

import ea465_live as live
import ea465_vercel as gateway
import production_v6 as prod

VERSION = "boundless_concurrent_transport_v1"
JUDGE_CONFIG = "boundless_reasoning_low_v2_grouped_v2"
CONFIG_SHA256 = prod.digest([VERSION, JUDGE_CONFIG, gateway.CONFIG_SHA[JUDGE_CONFIG],
                            gateway.MODEL, gateway.URL, "boundless", "account_scoped_rate_v1"])
_LOCAL_BUDGET_LOCK = threading.RLock()


@contextmanager
def _budget_guard():
    # The filesystem lock protects other processes; this lock serializes the
    # local worker threads before they try its fail-fast acquisition.
    with _LOCAL_BUDGET_LOCK:
        with gateway.budget_lock(timeout=5):
            yield


def root(base=None):
    return (live.LIVE if base is None else Path(base)) / "vercel" / VERSION


def ticket(name, phase="main"):
    return f"{live.PIN}/{VERSION}/{phase}/{name}"


def checked_policy(data, account):
    """Require account-specific documented limits; no invented default RPM."""
    if (not isinstance(data, dict) or data.get("config_sha256") != CONFIG_SHA256
            or data.get("provider") != "boundless" or data.get("model") != gateway.MODEL
            or data.get("account") != account or not account
            or not isinstance(data.get("verified_source"), str)
            or not data["verified_source"].startswith("https://")
            or not isinstance(data.get("approved_by"), str) or not data["approved_by"].strip()
            or type(data.get("rpm")) is not int or data["rpm"] < 1
            or type(data.get("max_concurrent")) is not int or not 1 <= data["max_concurrent"] <= 4):
        raise ValueError("unverified concurrent provider limit policy")
    return data


def _rate_state(path, account):
    if not path.exists():
        return dict(account=account, dispatches=[], cooldown_until=0)
    state = json.loads(path.read_bytes())
    if (state.get("account") != account or not isinstance(state.get("dispatches"), list)
            or not isinstance(state.get("cooldown_until"), (int, float))):
        raise ValueError("rate state identity mismatch")
    return state


def reserve_case(name, prepared, policy, base=None, now=None):
    """Reserve maximum cost and an account rate slot under one shared lock."""
    base = root(base)
    now = time.time() if now is None else now
    body = prepared[2]
    receipt = live.receipt("main", name, prepared, config=JUDGE_CONFIG)
    amount = gateway.reserve_cost(body)
    claim = base / "main" / "inflight" / (name + ".json")
    state_path = base / "rate_state.json"
    with _budget_guard():
        ledger = gateway.load_budget()
        state = _rate_state(state_path, policy["account"])
        for key, row in ledger.items():
            if (key.startswith(f"{live.PIN}/{VERSION}/main/")
                    and row["state"] not in gateway.SPENT_STATES + (gateway.UNCERTAIN_TERMINAL,)):
                prior = key.rsplit("/", 1)[-1]
                if not (base / "main" / "inflight" / (prior + ".json")).is_file():
                    raise ValueError("orphan concurrent budget reservation")
        if claim.exists() or ticket(name) in ledger:
            raise ValueError("duplicate or unresolved concurrent case")
        active = [(key, row) for key, row in ledger.items()
                  if row["state"] not in gateway.SPENT_STATES + (gateway.UNCERTAIN_TERMINAL,)]
        if any(not key.startswith(f"{live.PIN}/{VERSION}/main/") or row["state"] != "reserved"
               for key, row in active):
            raise ValueError("other unresolved gateway request")
        if len(active) >= policy["max_concurrent"]:
            raise ValueError("concurrent account capacity reached")
        recent = [v for v in state["dispatches"] if now - 60 < v <= now]
        if now < state["cooldown_until"] or len(recent) >= policy["rpm"]:
            raise ValueError("provider rate cooldown active")
        spent, held = gateway.budget_totals(ledger)
        if spent + held + amount > gateway.CAP:
            raise ValueError("gateway hard cap reached")
        if spent + held + amount > gateway.STOP_AT:
            raise ValueError("gateway budget stop threshold reached")
        ledger[ticket(name)] = dict(state="reserved", amount=amount, phase="main",
                                    name=name, request=receipt["request"],
                                    transport_config_sha256=CONFIG_SHA256)
        live.atomic(gateway.BUDGET, ledger)
        state["dispatches"] = recent + [now]
        live.atomic(state_path, state)
        live.freeze(claim, json.dumps(receipt, sort_keys=True).encode())
    return receipt


def _settle(name, receipt, response, prepared, base, *, prebilled=False):
    """Saved responses are billed and validated before becoming checkpoints."""
    response_path = base / "main" / "responses" / (name + ".json")
    live.freeze(response_path, json.dumps(response, ensure_ascii=False).encode())
    gateway.verify(response, prepared[2], config=JUDGE_CONFIG)
    charge = gateway.usage_cost(response, prepared[2])
    with _budget_guard():
        ledger = gateway.load_budget()
        entry = ledger.get(ticket(name))
        expected_state = "billed_pending_validation" if prebilled else "reserved"
        if (not entry or entry["state"] != expected_state or entry["request"] != receipt["request"]
                or (charge != entry["amount"] if prebilled else charge > entry["amount"])):
            raise ValueError("unknown concurrent billing state")
        if not prebilled:
            entry.update(state="billed_pending_validation", amount=charge,
                         usage=response["usage"])
            live.atomic(gateway.BUDGET, ledger)
    try:
        status, grade = live.evaluate(
            live.Release().routed("vercel", JUDGE_CONFIG), "main", prepared, response,
            config=JUDGE_CONFIG)
    except Exception as exc:
        if not gateway.is_case_validation_failure(exc):
            raise
        failure = dict(name=name, reason=gateway.safe_reason(exc), status="ungraded_recovery",
                       response_sha256=prod.digest(response), request_sha256=receipt["request"],
                       charge_nanodollars=charge, transport_config_sha256=CONFIG_SHA256)
        live.freeze(base / "main" / "recovery_queue" / (name + ".json"),
                    json.dumps(failure, sort_keys=True).encode())
        with _budget_guard():
            ledger = gateway.load_budget()
            entry = ledger[ticket(name)]
            if entry["state"] != "billed_pending_validation" or entry["amount"] != charge:
                raise ValueError("concurrent failed settlement conflict")
            entry.update(state=gateway.BILLED_FAILED, status="ungraded", reason=failure["reason"],
                         outcome="failed_terminal_no_grade")
            live.atomic(gateway.BUDGET, ledger)
        _retire(name, receipt, base)
        return "failed"
    record = dict(binding=receipt, response=response, status=status, grade=grade,
                  transport_config_sha256=CONFIG_SHA256)
    live.freeze(base / "main" / "completed" / (name + ".json"),
                json.dumps(record, ensure_ascii=False).encode())
    with _budget_guard():
        ledger = gateway.load_budget()
        entry = ledger[ticket(name)]
        if entry["state"] != "billed_pending_validation" or entry["amount"] != charge:
            raise ValueError("concurrent settlement conflict")
        entry.update(state="settled", status=status)
        live.atomic(gateway.BUDGET, ledger)
    _retire(name, receipt, base)
    return status


def _retire(name, receipt, base):
    claim = base / "main" / "inflight" / (name + ".json")
    if not claim.is_file() or json.loads(claim.read_bytes()) != receipt:
        raise ValueError("concurrent inflight receipt mismatch")
    live.freeze(base / "main" / "retired_inflight" / (name + ".json"), claim.read_bytes())
    claim.unlink()


def recover_saved(release, base=None):
    """Offline crash recovery; unknown sends remain reserved for human review."""
    base = root(base)
    recovered, unresolved = [], []
    for claim in sorted((base / "main" / "inflight").glob("*.json")):
        name = claim.stem
        receipt = json.loads(claim.read_bytes())
        prepared = release.prepare("main", name)
        if receipt != live.receipt("main", name, prepared, config=JUDGE_CONFIG):
            raise ValueError("foreign concurrent inflight claim")
        response_path = base / "main" / "responses" / (name + ".json")
        if not response_path.exists():
            unresolved.append(name)
            continue
        row = gateway.load_budget().get(ticket(name))
        if not row or row["state"] not in ("reserved", "billed_pending_validation",
                                          "settled", gateway.BILLED_FAILED):
            raise ValueError("inflight billing mismatch")
        completed_path = base / "main" / "completed" / (name + ".json")
        if row["state"] == gateway.BILLED_FAILED:
            if not (base / "main" / "recovery_queue" / (name + ".json")).is_file():
                raise ValueError("failed concurrent request missing recovery record")
            _retire(name, receipt, base)
            recovered.append((name, "retired_failed"))
            continue
        if row["state"] == "settled":
            if not completed_path.is_file():
                raise ValueError("settled concurrent request missing checkpoint")
            if name not in production_rows(release, base.parent.parent):
                raise ValueError("unverifiable settled concurrent checkpoint")
            _retire(name, receipt, base)
            recovered.append((name, "retired_settled"))
            continue
        if completed_path.exists():
            if row["state"] != "billed_pending_validation":
                raise ValueError("checkpoint without confirmed concurrent billing")
            saved = json.loads(completed_path.read_bytes())
            response = json.loads(response_path.read_bytes())
            gateway.verify(response, prepared[2], config=JUDGE_CONFIG)
            if (saved.get("binding") != receipt or saved.get("response") != response
                    or saved.get("transport_config_sha256") != CONFIG_SHA256
                    or row["amount"] != gateway.usage_cost(response, prepared[2])):
                raise ValueError("interrupted concurrent checkpoint mismatch")
            status, grade = live.evaluate(release, "main", prepared, response, config=JUDGE_CONFIG)
            grade["timestamp"] = saved["grade"]["timestamp"]
            if status != saved["status"] or prod.digest(grade) != prod.digest(saved["grade"]):
                raise ValueError("interrupted concurrent grade mismatch")
            with _budget_guard():
                ledger = gateway.load_budget()
                if ledger[ticket(name)]["state"] != "billed_pending_validation":
                    raise ValueError("concurrent billing changed during recovery")
                ledger[ticket(name)].update(state="settled", status=status)
                live.atomic(gateway.BUDGET, ledger)
            _retire(name, receipt, base)
            recovered.append((name, "settled_saved_checkpoint"))
            continue
        # A saved response may have settled before a crash. Never request it again.
        recovered.append((name, _settle(name, receipt,
                                         json.loads(response_path.read_bytes()), prepared, base,
                                         prebilled=row["state"] == "billed_pending_validation")))
    return dict(recovered=recovered, unresolved=unresolved)


def production_rows(release, base=None):
    """Strict replay for aggregation; the approved V2 judge pilot remains binding."""
    base = root(base)
    if not (base / "main" / "completed").exists():
        return {}
    live.require_pilot(release, live.LIVE)
    ledger = gateway.load_budget()
    rows = {}
    for path in sorted((base / "main" / "completed").glob("*.json")):
        name = path.stem
        if name not in release.jobs["main"] or name in rows:
            raise ValueError("foreign or duplicate concurrent checkpoint")
        saved = json.loads(path.read_bytes())
        prepared = release.prepare("main", name)
        receipt = live.receipt("main", name, prepared, config=JUDGE_CONFIG)
        if saved.get("binding") != receipt or saved.get("transport_config_sha256") != CONFIG_SHA256:
            raise ValueError("concurrent checkpoint provenance mismatch")
        response = saved["response"]
        gateway.verify(response, prepared[2], config=JUDGE_CONFIG)
        status, grade = live.evaluate(release, "main", prepared, response, config=JUDGE_CONFIG)
        grade["timestamp"] = saved["grade"]["timestamp"]
        if status != saved["status"] or prod.digest(grade) != prod.digest(saved["grade"]):
            raise ValueError("concurrent checkpoint replay mismatch")
        entry = ledger.get(ticket(name))
        if (not entry or entry["state"] != "settled" or entry["request"] != receipt["request"]
                or entry["amount"] != gateway.usage_cost(response, prepared[2])):
            raise ValueError("concurrent checkpoint billing mismatch")
        rows[name] = saved
    return rows


def run_mockable(release, names, transport, policy, base=None):
    """Run bounded workers; an unsafe request stops new scheduling."""
    base = root(base)
    checked_policy(policy, policy.get("account"))
    live.require_pilot(release, live.LIVE)
    recovery = recover_saved(release, base.parent.parent)
    if recovery["unresolved"]:
        raise ValueError("unresolved concurrent request; do not redispatch")
    done = live.merged(release, "main", live.LIVE)
    existing = production_rows(release, base.parent.parent)
    # Strict merged replay already includes this transport's checkpoints.
    # Overlap here is expected on resume, not an additional grade.
    excluded = set(done) | set(existing)
    ledger = gateway.load_budget()
    excluded |= {key.split("/")[-1] for key, row in ledger.items()
                 if key.startswith(f"{live.PIN}/{VERSION}/main/") and
                 row["state"] in (gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL)}
    pending = [name for name in names if name in release.jobs["main"] and name not in excluded]
    if len(pending) != len(set(pending)):
        raise ValueError("duplicate queued concurrent case")
    outcomes = {}
    with live._FileLock(live.LIVE / "writer.lock", timeout=0):
        with ThreadPoolExecutor(max_workers=policy["max_concurrent"]) as pool:
            active = {}
            index = 0
            stopped = None
            while index < len(pending) or active:
                while not stopped and index < len(pending) and len(active) < policy["max_concurrent"]:
                    name = pending[index]
                    prepared = release.prepare("main", name)
                    try:
                        receipt = reserve_case(name, prepared, policy, base.parent.parent)
                    except ValueError as exc:
                        stopped = str(exc)
                        break
                    future = pool.submit(_send_and_settle, name, receipt, prepared, transport, base)
                    active[future] = name
                    index += 1
                if not active:
                    break
                ready, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in ready:
                    name = active.pop(future)
                    try:
                        outcomes[name] = future.result()
                        quality = gateway.failure_policy(gateway.load_budget(), VERSION)
                        if quality["stop"]:
                            stopped = quality["stop"]
                    except Exception as exc:
                        stopped = gateway.safe_reason(exc)
            return dict(outcomes=outcomes, stopped=stopped, remaining=len(pending)-index)


def _send_and_settle(name, receipt, prepared, transport, base):
    try:
        response = transport(prepared[2])
    except Exception as exc:
        match = re.search(r"(?:HTTP 429).*?Retry-After\s+([0-9]+)", str(exc), re.I)
        if match:
            with _budget_guard():
                path = base / "rate_state.json"
                state = _rate_state(path, json.loads(path.read_bytes())["account"])
                state["cooldown_until"] = max(state["cooldown_until"], time.time()+int(match[1]))
                live.atomic(path, state)
        # Unknown billing: retain the reserved maximum and the inflight claim.
        raise
    return _settle(name, receipt, response, prepared, base)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("check", "recover", "main"))
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--limits-file")
    args = parser.parse_args()
    release = live.Release().routed("vercel", JUDGE_CONFIG)
    if args.action == "check":
        live.require_pilot(release, live.LIVE)
        print("V2 judge pilot valid; concurrent transport policy still required")
        return 0
    if args.action == "recover":
        print(json.dumps(recover_saved(release), sort_keys=True))
        return 0
    if not args.live or not args.limits_file or not os.getenv("AI_GATEWAY_API_KEY"):
        parser.error("--live, --limits-file and AI_GATEWAY_API_KEY required")
    policy = checked_policy(json.loads(Path(args.limits_file).read_bytes()),
                            os.getenv("VERCEL_ACCOUNT_ID"))
    result = run_mockable(release, list(release.jobs["main"]),
                          lambda body: gateway.send(body, os.environ["AI_GATEWAY_API_KEY"]), policy)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["stopped"] is None else 2


if __name__ == "__main__":
    raise SystemExit(main())
