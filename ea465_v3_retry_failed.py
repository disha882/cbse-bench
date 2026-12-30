"""Offline-first retry tool for failed V3 provisional evaluation cases.

Version: v3_retry_failed_v1
Phase: provisional_retry_main (distinct from provisional_main)

Retries a deduplicated allowlist of failed V3 provisional pairs. Never modifies
the original provisional/main tickets, responses, inflight receipts, or
completed checkpoints. Each retry creates a distinct attempt identity (new
ticket key, separate response/completed/recovery directories).

Defaults to dry-run. Live mode requires --live and AI_GATEWAY_API_KEY.
"""

import argparse
import json
import os
import time
from pathlib import Path

import ea465_live as live
import ea465_vercel as gateway
import production_v6 as prod

ROOT = Path(".")
PIN = live.PIN
V3 = "boundless_reasoning_low_v3_spans_v1"
RETRY_VERSION = "v3_retry_failed_v1"
RETRY_PHASE = "provisional_retry_main"
UNCERTAIN = gateway.UNCERTAIN_TERMINAL
BILLED_FAILED = gateway.BILLED_FAILED
DEFAULT_ALLOWLIST = Path("scratchpad/v3_unresolved_investigation/needs_new_judge_request.json")
UNCERTAIN_CASES = {
    "llama-4-scout__2024-science-s5-q24",
    "minimax-m3.1-flash__2024-sst-s5-q23",
}


def _names_from_allowlist(path):
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        raw = data
    elif isinstance(data, dict):
        if isinstance(data.get("records"), list):
            raw = data["records"]
        elif isinstance(data.get("names"), list):
            raw = data["names"]
        else:
            raw = []
    else:
        raw = []
    out = []
    for item in raw:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            name = item.get("pair_name") or item.get("name")
            if name:
                out.append(name)
    seen = set()
    deduped = []
    for n in out:
        if n in seen:
            continue
        seen.add(n)
        deduped.append(n)
    deduped = [n for n in deduped if n not in UNCERTAIN_CASES]
    return deduped


def _retry_root(release):
    route = live.route_root(release, live.LIVE)
    return route / "provisional_retry"


def _retry_dirs(release):
    root = _retry_root(release)
    base = root / "main"
    return {
        "root": root,
        "base": base,
        "completed": base / "completed",
        "responses": base / "responses",
        "inflight": base / "inflight",
        "retired": base / "retired_inflight",
        "recovery": base / "recovery_queue",
    }


def _ticket(name):
    return f"{PIN}/{V3}/{RETRY_PHASE}/{name}"


def _already_resolved(name, dirs, ledger):
    if (dirs["completed"] / (name + ".json")).is_file():
        return True, "completed_checkpoint"
    entry = ledger.get(_ticket(name))
    if isinstance(entry, dict):
        if entry.get("state") in ("settled", BILLED_FAILED, UNCERTAIN):
            return True, "ledger_" + str(entry.get("state"))
    # cross-source check
    if not hasattr(cross_source_resolved, "_release_cache"):
        cross_source_resolved._release_cache = live.Release().routed("vercel", V3)
    release = cross_source_resolved._release_cache
    resolved, src = cross_source_resolved(name, release, ledger)
    if resolved:
        return True, "cross_source_" + str(src)
    return False, None


def preflight(config):
    config = gateway.resolve_config(config)
    if config not in gateway.SPAN_CONFIGS:
        raise ValueError("retry requires a V3 span config")
    release = live.Release().routed("vercel", config)
    route = live.route_root(release, live.LIVE)
    try:
        with live._FileLock(live.LIVE / "writer.lock", timeout=0):
            pass
    except Exception as exc:
        raise ValueError("active evaluation worker detected") from exc
    if not live.completed(release, "diagnostic", route):
        raise ValueError("gateway diagnostic required before retries")
    approved_path = route / "teacher_approved_v1.json"
    if not approved_path.is_file():
        raise ValueError("teacher approval file missing; pilot not approved")
    ledger = _cached_budget()
    spent, held = gateway.budget_totals(ledger)
    return {
        "config": config,
        "release": release,
        "route": route,
        "ledger": ledger,
        "spent_usd": spent / 1e9,
        "held_usd": held / 1e9,
        "stop_remaining_usd": max(0, gateway.STOP_AT - spent - held) / 1e9,
    }


def dry_run_report(allowlist_path, config, limit=None, case=None):
    names = _names_from_allowlist(allowlist_path)
    if case:
        names = [n for n in names if n == case]
    if limit is not None:
        names = names[:limit]
    pf = preflight(config)
    release = pf["release"]
    dirs = _retry_dirs(release)
    for d in dirs.values():
        if isinstance(d, Path):
            d.mkdir(parents=True, exist_ok=True)

    eligible = []
    skipped = []
    estimated_cost = 0
    for name in names:
        resolved, reason = _already_resolved(name, dirs, pf["ledger"])
        if resolved:
            skipped.append((name, reason))
            continue
        try:
            prepared = release.prepare("main", name)
            body = prepared[2]
            est = gateway.reserve_cost(body)
        except Exception as exc:
            skipped.append((name, "prepare_error: " + str(exc)[:80]))
            continue
        spent, held = gateway.budget_totals(pf["ledger"])
        if spent + held + est > gateway.STOP_AT:
            skipped.append((name, "stop_threshold"))
            continue
        eligible.append((name, est))
        estimated_cost += est

    return {
        "version": RETRY_VERSION,
        "phase": RETRY_PHASE,
        "allowlist_path": str(allowlist_path),
        "total_allowlist": len(_names_from_allowlist(allowlist_path)),
        "requested": len(names),
        "eligible_to_retry": len(eligible),
        "skipped_already_resolved": len(skipped),
        "estimated_cost_usd": estimated_cost / 1e9,
        "stop_remaining_usd": pf["stop_remaining_usd"],
        "eligible_names": [n for n, _ in eligible],
        "skipped": skipped,
    }



V2_CONFIG = "boundless_reasoning_low_v2_grouped_v2"


def _v2_completed_dir(release):
    root = live.route_root(release, live.LIVE)
    vercel_dir = root.parent
    return vercel_dir / V2_CONFIG / "main" / "completed"


def _overlay_names():
    if hasattr(_overlay_names, "_cache"):
        return _overlay_names._cache
    names = set()
    try:
        d = json.loads(Path("data/consolidated/recovery_overlay_v1.json").read_text(encoding="utf-8"))
    except Exception:
        _overlay_names._cache = names
        return names
    stack = [d]
    while stack:
        obj = stack.pop()
        if isinstance(obj, str):
            if "__" in obj:
                names.add(obj)
        elif isinstance(obj, dict):
            for key in ("case", "name", "pair", "pair_name", "id"):
                val = obj.get(key)
                if isinstance(val, str) and "__" in val:
                    names.add(val)
            stack.extend(obj.values())
        elif isinstance(obj, list):
            stack.extend(obj)
    return names



def _cached_budget():
    return gateway.load_budget()


def cross_source_resolved(name, release, ledger=None):
    prov_completed = live.route_root(release, live.LIVE) / "provisional" / "main" / "completed"
    if (prov_completed / (name + ".json")).is_file():
        return True, "v3_provisional_completed"
    retry_completed = live.route_root(release, live.LIVE) / "provisional_retry" / "main" / "completed"
    if (retry_completed / (name + ".json")).is_file():
        return True, "v3_retry_completed"
    try:
        v2dir = _v2_completed_dir(release)
        if (v2dir / (name + ".json")).is_file():
            return True, "v2_completed"
    except Exception:
        pass
    if not hasattr(cross_source_resolved, "_v7_cache"):
        v7set = set()
        v7_path = Path("data/results/ea465_v7") / live.PIN / "main" / "ledger.jsonl"
        if v7_path.is_file():
            for line in v7_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                r = json.loads(line)
                if r.get("status") == "valid":
                    v7set.add(str(r.get("model")) + "__" + str(r.get("question_id")))
        cross_source_resolved._v7_cache = v7set
    if name in cross_source_resolved._v7_cache:
        return True, "v7_valid"
    if name in _overlay_names():
        return True, "approved_overlay"
    if ledger is None:
        ledger = _cached_budget()
    ticket = "{}/{}/provisional_retry_main/{}".format(live.PIN, V3, name)
    entry = ledger.get(ticket)
    if isinstance(entry, dict) and entry.get("state") in ("settled", "billed_failed", "uncertain_terminal"):
        return True, "retry_ledger_" + str(entry.get("state"))
    return False, None


def process_one(name, release, dirs, ledger, send_fn, sleep_seconds=0):
    ticket = _ticket(name)
    resolved, reason = _already_resolved(name, dirs, ledger)
    if resolved:
        return {"name": name, "status": "skipped", "reason": reason}

    try:
        prepared = release.prepare("main", name)
    except Exception as exc:
        return {"name": name, "status": "prepare_error", "reason": str(exc)[:120]}
    x, candidate, body, _est = prepared
    receipt = live.receipt("main", name, prepared, release, config=V3)
    request_digest = prod.digest(body)

    ledger = _cached_budget()
    entry = ledger.get(ticket)
    # Resume path: ticket already exists from an interrupted attempt.
    if isinstance(entry, dict) and entry.get("state") in ("reserved", "billed_pending_validation"):
        inflight_path = dirs["inflight"] / (name + ".json")
        response_path = dirs["responses"] / (name + ".json")
        saved = None
        if response_path.is_file():
            try:
                saved = json.loads(response_path.read_text(encoding="utf-8"))
            except Exception:
                saved = None
        if saved is not None:
            try:
                gateway.verify(saved, body, config=V3)
            except Exception as exc:
                # cannot verify; mark uncertain
                try:
                    gateway.update_ledger(ticket, state=UNCERTAIN, outcome="uncertain_terminal",
                                         retry_version=RETRY_VERSION)
                except Exception:
                    pass
                return {"name": name, "status": "uncertain", "reason": "unverifiable_saved_response"}
            charge = gateway.usage_cost(saved, body)
            try:
                gateway.update_ledger(ticket, state="billed_pending_validation", amount=charge,
                                     usage=saved.get("usage"))
            except Exception:
                pass
            try:
                status, grade = live.evaluate(release, "main", prepared, saved, config=V3)
            except Exception as exc:
                if gateway.is_case_validation_failure(exc):
                    try:
                        gateway.settle_case_failure(release, "main", name, exc,
                                                   storage_base=dirs["root"], ledger_phase=RETRY_PHASE)
                    except Exception:
                        try:
                            gateway.update_ledger(ticket, state=BILLED_FAILED, amount=charge,
                                                 outcome="failed_terminal_no_grade",
                                                 failure=type(exc).__name__,
                                                 reason=gateway.safe_reason(exc),
                                                 retry_version=RETRY_VERSION)
                        except Exception:
                            pass
                    try:
                        if inflight_path.is_file():
                            live.freeze(dirs["retired"] / (name + ".json"), inflight_path.read_bytes())
                            inflight_path.unlink()
                    except Exception:
                        pass
                    return {"name": name, "status": "failed_terminal", "reason": gateway.safe_reason(exc)}
                try:
                    gateway.update_ledger(ticket, state=UNCERTAIN, outcome="uncertain_terminal",
                                         retry_version=RETRY_VERSION)
                except Exception:
                    pass
                try:
                    if inflight_path.is_file():
                        live.freeze(dirs["retired"] / (name + ".json"), inflight_path.read_bytes())
                        inflight_path.unlink()
                except Exception:
                    pass
                return {"name": name, "status": "uncertain", "reason": str(exc)[:120]}
            record = dict(binding=receipt, status=status, grade=grade, response=saved)
            live.atomic(dirs["completed"] / (name + ".json"), record)
            gateway.update_ledger(ticket, state="settled", amount=charge, status=status,
                                  retry_version=RETRY_VERSION)
            try:
                if inflight_path.is_file():
                    live.freeze(dirs["retired"] / (name + ".json"), inflight_path.read_bytes())
                    inflight_path.unlink()
            except Exception:
                pass
            return {"name": name, "status": "settled", "charge_nanodollars": charge, "resumed": True}
        # no saved response: do not re-send (avoid double charge); mark uncertain
        try:
            gateway.update_ledger(ticket, state=UNCERTAIN, outcome="uncertain_terminal",
                                 retry_version=RETRY_VERSION)
        except Exception:
            pass
        try:
            live.freeze(dirs["recovery"] / (name + ".json"), json.dumps({
                "case": name, "config": V3, "phase": RETRY_PHASE,
                "status": "ungraded_uncertain_charge", "version": RETRY_VERSION,
                "request_sha256": request_digest,
                "note": "interrupted before response saved; not re-sent",
            }, sort_keys=True).encode())
        except Exception:
            pass
        return {"name": name, "status": "uncertain", "reason": "interrupted_no_saved_response"}

    # cross-source check immediately before request
    resolved_cs, src_cs = cross_source_resolved(name, release, ledger)
    if resolved_cs:
        return {"name": name, "status": "skipped_cross_source", "source": src_cs}

    # reserve
    try:
        est = gateway.reserve_cost(body)
        gateway.reserve_persisted(ticket, est, phase=RETRY_PHASE, request=request_digest,
                                 name=name, config=V3, version=RETRY_VERSION)
    except Exception as exc:
        return {"name": name, "status": "reserve_error", "reason": str(exc)[:120]}
    ledger = _cached_budget()

    inflight_path = dirs["inflight"] / (name + ".json")
    try:
        live.atomic(inflight_path, receipt)
    except Exception as exc:
        return {"name": name, "status": "inflight_write_error", "reason": str(exc)[:120]}

    billed = False
    charge = None
    response = None
    try:
        response = send_fn(body, os.environ["AI_GATEWAY_API_KEY"])
        live.atomic(dirs["responses"] / (name + ".json"), response)
        gateway.verify(response, body, config=V3)
        charge = gateway.usage_cost(response, body)
        gateway.update_ledger(ticket, state="billed_pending_validation", amount=charge,
                             usage=response.get("usage"))
        billed = True
        # inline markdown repair for unmatched evidence
        if False:
            pass
        status, grade = live.evaluate(release, "main", prepared, response, config=V3)
    except Exception as exc:
        if billed and gateway.is_case_validation_failure(exc):
            # attempt markdown repair if unmatched evidence
            repair = None
            if str(exc) == "unmatched evidence":
                try:
                    repair = gateway.validated_markdown_repair(release, "main", name, prepared, response)
                except Exception:
                    repair = None
            if repair is not None:
                corrected, grade, recovery = repair
                recovery.update(original_response_path=str(dirs["responses"] / (name + ".json")),
                                original_charge_nanodollars=charge)
                record = dict(binding=receipt, status="valid", grade=grade,
                              response=corrected, recovery=recovery)
                live.atomic(dirs["completed"] / (name + ".json"), record)
                gateway.update_ledger(ticket, state="settled", amount=charge, status="valid",
                                      outcome="inline_markdown_evidence_recovery", recovery=recovery)
                try:
                    if inflight_path.is_file():
                        live.freeze(dirs["retired"] / (name + ".json"), inflight_path.read_bytes())
                        inflight_path.unlink()
                except Exception:
                    pass
                if sleep_seconds:
                    time.sleep(sleep_seconds)
                return {"name": name, "status": "settled", "charge_nanodollars": charge,
                        "recovery": "markdown"}
            # settle as case failure
            try:
                gateway.settle_case_failure(release, "main", name, exc,
                                           storage_base=dirs["root"], ledger_phase=RETRY_PHASE)
            except Exception:
                # fallback manual
                try:
                    gateway.update_ledger(ticket, state=BILLED_FAILED, amount=charge,
                                         outcome="failed_terminal_no_grade",
                                         failure=type(exc).__name__,
                                         reason=gateway.safe_reason(exc),
                                         retry_version=RETRY_VERSION)
                except Exception:
                    pass
                try:
                    live.freeze(dirs["recovery"] / (name + ".json"), json.dumps({
                        "case": name, "config": V3, "phase": RETRY_PHASE,
                        "status": "ungraded_recovery", "version": RETRY_VERSION,
                        "reason": gateway.safe_reason(exc),
                        "response_sha256": prod.digest(response),
                        "request_sha256": request_digest,
                        "billed_cost_nanodollars": charge,
                        "original_ticket": f"{PIN}/{V3}/provisional_main/{name}",
                    }, sort_keys=True).encode())
                except Exception:
                    pass
            try:
                if inflight_path.is_file():
                    live.freeze(dirs["retired"] / (name + ".json"), inflight_path.read_bytes())
                    inflight_path.unlink()
            except Exception:
                pass
            if sleep_seconds:
                time.sleep(sleep_seconds)
            return {"name": name, "status": "failed_terminal", "reason": gateway.safe_reason(exc)}
        # uncertain or transport error
        try:
            gateway.update_ledger(ticket, state=UNCERTAIN,
                                 outcome="uncertain_terminal", retry_version=RETRY_VERSION)
        except Exception:
            pass
        try:
            live.freeze(dirs["recovery"] / (name + ".json"), json.dumps({
                "case": name, "config": V3, "phase": RETRY_PHASE,
                "status": "ungraded_uncertain_charge", "version": RETRY_VERSION,
                "request_sha256": request_digest,
            }, sort_keys=True).encode())
        except Exception:
            pass
        try:
            if inflight_path.is_file():
                live.freeze(dirs["retired"] / (name + ".json"), inflight_path.read_bytes())
                inflight_path.unlink()
        except Exception:
            pass
        if sleep_seconds:
            time.sleep(sleep_seconds)
        return {"name": name, "status": "uncertain", "reason": str(exc)[:120]}

    # success path
    record = dict(binding=receipt, status=status, grade=grade, response=response)
    live.atomic(dirs["completed"] / (name + ".json"), record)
    gateway.update_ledger(ticket, state="settled", amount=charge, status=status,
                          retry_version=RETRY_VERSION)
    try:
        if inflight_path.is_file():
            live.freeze(dirs["retired"] / (name + ".json"), inflight_path.read_bytes())
            inflight_path.unlink()
    except Exception:
        pass
    if sleep_seconds:
        time.sleep(sleep_seconds)
    return {"name": name, "status": "settled", "charge_nanodollars": charge}


def run_live(allowlist_path, config, limit=None, case=None, sleep_seconds=2,
             send_fn=None):
    if send_fn is None:
        send_fn = gateway.send
    if not os.environ.get("AI_GATEWAY_API_KEY"):
        raise ValueError("AI_GATEWAY_API_KEY required for live mode")
    pf = preflight(config)
    release = pf["release"]
    dirs = _retry_dirs(release)
    for d in dirs.values():
        if isinstance(d, Path):
            d.mkdir(parents=True, exist_ok=True)
    names = _names_from_allowlist(allowlist_path)
    if case:
        names = [n for n in names if n == case]
    if limit is not None:
        names = names[:limit]

    results = []
    for name in names:
        ledger = _cached_budget()
        resolved, _ = _already_resolved(name, dirs, ledger)
        if resolved:
            results.append({"name": name, "status": "skipped", "reason": "already_resolved"})
            continue
        try:
            prepared = release.prepare("main", name)
            body = prepared[2]
            est = gateway.reserve_cost(body)
        except Exception as exc:
            results.append({"name": name, "status": "prepare_error", "reason": str(exc)[:120]})
            continue
        spent, held = gateway.budget_totals(ledger)
        if spent + held + est > gateway.STOP_AT:
            print("Stopped: budget stop threshold reached")
            break
        if spent + held + est > gateway.CAP:
            print("Stopped: hard cap reached")
            break
        res = process_one(name, release, dirs, ledger, send_fn, sleep_seconds)
        results.append(res)
        print(json.dumps(res, sort_keys=True), flush=True)
    summary = {
        "version": RETRY_VERSION,
        "phase": RETRY_PHASE,
        "processed": len(results),
        "settled": sum(1 for r in results if r.get("status") == "settled"),
        "failed_terminal": sum(1 for r in results if r.get("status") == "failed_terminal"),
        "uncertain": sum(1 for r in results if r.get("status") == "uncertain"),
        "skipped": sum(1 for r in results if r.get("status") == "skipped"),
        "errors": sum(1 for r in results if r.get("status") not in ("settled", "failed_terminal", "uncertain", "skipped")),
    }
    print(json.dumps(summary, indent=2))
    return summary


def reconcile_reserved_case(name, config=V3):
    """Offline-only reconciliation for a reserved retry ticket with no saved response.

    Never makes API calls or releases the held reservation; marks the ticket
    uncertain_terminal, retires the inflight claim for auditability, and writes
    an ungraded_uncertain_charge record to prevent automatic resend.
    """
    pf = preflight(config)
    release = pf["release"]
    dirs = _retry_dirs(release)
    for d in dirs.values():
        if isinstance(d, Path):
            d.mkdir(parents=True, exist_ok=True)
    ticket = _ticket(name)
    ledger = _cached_budget()
    entry = ledger.get(ticket)
    if not isinstance(entry, dict) or entry.get("state") not in ("reserved", "billed_pending_validation"):
        raise ValueError(f"ticket is not in reserved/pending state: {ticket}")
    inflight_path = dirs["inflight"] / (name + ".json")
    response_path = dirs["responses"] / (name + ".json")
    if not inflight_path.is_file():
        raise ValueError(f"inflight record missing: {inflight_path}")
    if response_path.is_file():
        raise ValueError(f"saved response exists; use resume path instead: {response_path}")

    preserved_amount = entry.get("amount", 0)
    retired_path = dirs["retired"] / (name + ".json")
    if not retired_path.is_file():
        live.freeze(retired_path, inflight_path.read_bytes())
    inflight_path.unlink(missing_ok=True)

    recovery_path = dirs["recovery"] / (name + ".json")
    if not recovery_path.is_file():
        live.freeze(recovery_path, json.dumps({
            "case": name,
            "config": pf["config"],
            "phase": RETRY_PHASE,
            "status": "ungraded_uncertain_charge",
            "version": RETRY_VERSION,
            "request_sha256": entry.get("request"),
            "held_nanodollars": preserved_amount,
            "note": "offline reconciliation: interrupted before response saved; not re-sent",
        }, sort_keys=True).encode())

    gateway.update_ledger(
        ticket,
        state=UNCERTAIN,
        outcome="uncertain_terminal",
        retry_version=RETRY_VERSION,
        reconciliation={
            "method": "offline_interrupted_no_response",
            "preserved_state": entry.get("state"),
            "preserved_amount_nanodollars": preserved_amount,
            "retired_inflight": str(retired_path),
            "recovery_record": str(recovery_path),
        },
    )
    after_ledger = _cached_budget()
    spent, held = gateway.budget_totals(after_ledger)
    return {
        "name": name,
        "ticket": ticket,
        "state_before": entry.get("state"),
        "state_after": after_ledger[ticket]["state"],
        "preserved_amount_nanodollars": preserved_amount,
        "spent_usd": spent / 1e9,
        "held_usd": held / 1e9,
        "api_calls": 0,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST))
    ap.add_argument("--config", default=V3)
    ap.add_argument("--dry-run", action="store_true", default=True)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--reconcile-reserved", action="store_true")
    ap.add_argument("--case", dest="case")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sleep", type=int, default=2)
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    if args.live:
        args.dry_run = False

    config = gateway.resolve_config(args.config)

    if args.reconcile_reserved:
        if not args.case:
            ap.error("--reconcile-reserved requires --case")
        print(json.dumps(reconcile_reserved_case(args.case, config=config), indent=2, sort_keys=True))
        return 0

    if args.status:
        release = live.Release().routed("vercel", config)
        dirs = _retry_dirs(release)
        completed = sorted(p.stem for p in (dirs["completed"].glob("*.json"))) if dirs["completed"].is_dir() else []
        ledger = _cached_budget()
        retry_entries = {t: e for t, e in ledger.items() if e.get("phase") == RETRY_PHASE}
        from collections import Counter
        print(json.dumps({
            "retry_completed": len(completed),
            "retry_ledger_entries": len(retry_entries),
            "retry_states": dict(Counter(e.get("state") for e in retry_entries.values())),
            "spent_usd": gateway.budget_totals(ledger)[0] / 1e9,
            "held_usd": gateway.budget_totals(ledger)[1] / 1e9,
        }, indent=2, sort_keys=True))
        return 0

    if args.dry_run:
        report = dry_run_report(args.allowlist, config, limit=args.limit, case=args.case)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0

    if not args.live:
        print("Use --live to execute. Default is dry-run.")
        return 0

    run_live(args.allowlist, config, limit=args.limit, case=args.case, sleep_seconds=args.sleep)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
