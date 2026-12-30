"""Single, deduplicated retry queue & runner for failed 2026 held-out GLM evaluations.

Combines failed (`ungraded_recovery`) cases from:
- provisional_heldout/heldout/recovery_queue (provisional_heldout_2026)
- provisional_heldout_det_mr/heldout/recovery_queue (provisional_heldout_2026_det_mr)

Strictly preserves all original responses, grades, checkpoints, and billing tickets:
- Writes retry artifacts only under provisional_heldout_retry/heldout/
- Writes retry budget tickets only under phase 'provisional_heldout_2026_retry'
- Excludes all uncertain-charge cases (ungraded_uncertain_charge / uncertain_terminal)
- Excludes any pair with an existing valid matching GLM grade
- Enforces comparison_exclusions_v1.json and 2026-only split isolation
- Respects shared $4.25 stop-at and $4.50 hard cap
"""
from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import ea465_live as live
import ea465_v3_heldout_det_mr_eval as dme
import ea465_v3_heldout_eval as he
import ea465_vercel as gateway
import production_v6 as prod

V3 = he.V3
RETRY_PHASE = "provisional_heldout_2026_retry"
RETRY_VERSION = "v3_heldout_2026_retry_v1"
DEFAULT_QUEUE_PATH = Path("data/consolidated/heldout_2026_retry_glm_queue_v1.json")
DEFAULT_NON_SPAN_QUEUE_PATH = Path("data/consolidated/heldout_2026_retry_non_span_glm_queue_v1.json")
DEFAULT_SPAN_INVESTIGATE_PATH = Path("data/consolidated/heldout_2026_span_evidence_investigate_v1.json")


def _retry_dirs(release, base=None) -> dict[str, Path]:
    base = live.LIVE if base is None else Path(base)
    root = live.route_root(release, base) / "provisional_heldout_retry" / "heldout"
    return {
        "root": root,
        "completed": root / "completed",
        "inflight": root / "inflight",
        "responses": root / "responses",
        "retired_inflight": root / "retired_inflight",
        "recovery_queue": root / "recovery_queue",
    }


def _ticket(name: str, config: str = V3) -> str:
    return f"{live.PIN}/{config}/{RETRY_PHASE}/{name}"


def _categorize_reason(reason: str) -> str:
    r = (reason or "").strip()
    rl = r.lower()
    if "irrelevant source-span evidence" in rl:
        return "irrelevant_source_span_evidence"
    if "missing_attempt_evidence" in rl:
        return "missing_attempt_evidence"
    if "contradictory award" in rl:
        return "contradictory_award"
    if "evidence without attempt" in rl:
        return "evidence_without_attempt"
    if "out of range" in rl or "partial awarded_marks" in rl:
        return "marks_range_or_partial_error"
    if "unterminated string" in rl or "json" in rl or "invalid" in rl:
        return "json_or_schema_parse_error"
    return "other"


def build_retry_queue(root: Path = Path("."), base=None, ledger: dict | None = None) -> dict:
    root = Path(root)
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", V3)
    if ledger is None:
        ledger = gateway.load_budget()

    runnable_excl, _ = he._load_heldout_queue_rules(root)
    exposed = set(release.summary.get("previously_exposed_heldout", []))
    route = live.route_root(release, base)

    # Collect all existing valid/terminal completed GLM checkpoints across all heldout dirs
    existing_valid: set[str] = set()
    for sub in ("heldout/completed", "provisional_heldout/heldout/completed",
                "provisional_heldout_det_mr/heldout/completed", "provisional_heldout_retry/heldout/completed"):
        cdir = route / sub
        if cdir.is_dir():
            for fp in cdir.glob("*.json"):
                try:
                    if json.loads(fp.read_text(encoding="utf-8")).get("status") == "valid":
                        existing_valid.add(fp.stem)
                except Exception:
                    pass

    # Collect uncertain_terminal cases from ledger and recovery queues
    uncertain_names: set[str] = set()
    for k, v in ledger.items():
        if isinstance(v, dict) and v.get("state") == gateway.UNCERTAIN_TERMINAL and "heldout" in str(v.get("phase", "")):
            uncertain_names.add(k.rsplit("/", 1)[-1])

    ledger_index = dme._load_heldout_ledger_index()
    sources = [
        ("provisional_heldout_2026", route / "provisional_heldout" / "heldout" / "recovery_queue"),
        ("provisional_heldout_2026_det_mr", route / "provisional_heldout_det_mr" / "heldout" / "recovery_queue"),
    ]

    seen_names: set[str] = set()
    items: list[dict] = []
    excluded: list[dict] = []
    excl_counts = Counter()
    reason_groups = Counter()
    source_counts = Counter()

    for src_phase, rq_dir in sources:
        if not rq_dir.is_dir():
            continue
        for fp in sorted(rq_dir.glob("*.json")):
            name = fp.stem
            if "__" not in name:
                continue
            model, qid = name.split("__", 1)
            try:
                obj = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                excl_counts["unreadable_recovery_record"] += 1
                continue

            if obj.get("status") == "ungraded_uncertain_charge" or name in uncertain_names:
                uncertain_names.add(name)
                excl_counts["uncertain_charge_excluded"] += 1
                excluded.append({"name": name, "source_phase": src_phase, "reason": "uncertain_charge_excluded"})
                continue

            if not qid.startswith("2026-"):
                excl_counts["non_2026_rejected"] += 1
                excluded.append({"name": name, "source_phase": src_phase, "reason": "non_2026_rejected"})
                continue

            if qid in runnable_excl:
                excl_counts["incomplete_question_excluded"] += 1
                excluded.append({"name": name, "source_phase": src_phase, "reason": "incomplete_question_excluded"})
                continue

            if name in existing_valid:
                excl_counts["already_has_valid_glm"] += 1
                excluded.append({"name": name, "source_phase": src_phase, "reason": "already_has_valid_glm"})
                continue

            if name in seen_names:
                excl_counts["duplicate_skipped"] += 1
                continue
            seen_names.add(name)

            # Skip if already settled/failed/uncertain in retry phase itself
            rt_ticket = _ticket(name, V3)
            rt_entry = ledger.get(rt_ticket)
            if isinstance(rt_entry, dict) and rt_entry.get("state") in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL):
                excl_counts["already_retried_terminal"] += 1
                continue

            raw_reason = str(obj.get("reason") or obj.get("status") or "unknown")
            reason_cat = _categorize_reason(raw_reason)

            # Prepare request cost estimate (using release.prepare for pending_glm or _prepare_det_mr_item for det_mr)
            try:
                if name in release.jobs.get("heldout", {}):
                    _, cand, body, est = release.prepare("heldout", name)
                    row_meta = release.jobs["heldout"][name]
                else:
                    row_meta = ledger_index.get((model, qid))
                    if not row_meta:
                        raise ValueError("missing_heldout_ledger_row")
                    _, cand, body, est = dme._prepare_det_mr_item(release, row_meta, {"name": name, "model": model, "question_id": qid}, config=V3)
            except Exception as exc:
                excl_counts["prepare_failed"] += 1
                excluded.append({"name": name, "source_phase": src_phase, "reason": f"prepare_failed:{exc}"})
                continue

            res_nano = gateway.reserve_cost(body)
            reason_groups[reason_cat] += 1
            source_counts[src_phase] += 1
            items.append({
                "name": name,
                "model": model,
                "question_id": qid,
                "source_phase": src_phase,
                "prior_failure_category": reason_cat,
                "prior_failure_reason": raw_reason[:150],
                "v7_status": row_meta.get("status"),
                "previously_exposed_in_pilot": qid in exposed,
                "answer_sha256": prod.sha(cand["answer"].encode()),
                "rubric_sha256": prod.digest(release.audit.schemes[qid]),
                "est_prompt_tokens": est,
                "max_tokens": body["max_tokens"],
                "reserve_cost_nanodollars": res_nano,
            })

    spent, held = gateway.budget_totals(ledger)
    stop_rem = max(0, gateway.STOP_AT - spent - held)
    total_res = sum(it["reserve_cost_nanodollars"] for it in items)
    return {
        "version": RETRY_VERSION,
        "phase": RETRY_PHASE,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config": V3,
        "eligible_count": len(items),
        "by_source_phase": dict(sorted(source_counts.items())),
        "failure_reason_groups": dict(sorted(reason_groups.items(), key=lambda kv: (-kv[1], kv[0]))),
        "excluded_counts": dict(sorted(excl_counts.items())),
        "uncertain_excluded_names": sorted(uncertain_names),
        "previously_exposed_count": sum(1 for it in items if it["previously_exposed_in_pilot"]),
        "budget_snapshot": {
            "spent_usd": round(spent / 1e9, 6),
            "held_usd": round(held / 1e9, 6),
            "stop_at_usd": round(gateway.STOP_AT / 1e9, 6),
            "stop_remaining_usd": round(stop_rem / 1e9, 6),
            "estimated_reserve_usd": round(total_res / 1e9, 6),
        },
        "items": items,
        "excluded_items": excluded,
    }


def write_retry_queue(root: Path = Path("."), out_path: Path = DEFAULT_QUEUE_PATH, base=None) -> tuple[Path, dict]:
    payload = build_retry_queue(root=root, base=base)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out_path, payload


def write_non_span_retry_split(
    root: Path = Path("."),
    non_span_path: Path = DEFAULT_NON_SPAN_QUEUE_PATH,
    span_path: Path = DEFAULT_SPAN_INVESTIGATE_PATH,
    base=None,
    ledger: dict | None = None,
) -> tuple[Path, dict, Path, dict]:
    """Split the deduplicated retry pool into non-span retries (124) and span-evidence investigation (100)."""
    full = build_retry_queue(root=root, base=base, ledger=ledger)
    non_span_items = [it for it in full["items"] if it.get("prior_failure_category") != "irrelevant_source_span_evidence"]
    span_items = [it for it in full["items"] if it.get("prior_failure_category") == "irrelevant_source_span_evidence"]

    def _subset_payload(items: list[dict], ver_suffix: str, note: str) -> dict:
        cats = Counter(it.get("prior_failure_category", "other") for it in items)
        srcs = Counter(it.get("source_phase", "unknown") for it in items)
        res_nano = sum(int(it["reserve_cost_nanodollars"]) for it in items)
        return {
            **{k: v for k, v in full.items() if k not in ("items", "excluded_items")},
            "version": f"{RETRY_VERSION}_{ver_suffix}",
            "note": note,
            "eligible_count": len(items),
            "by_source_phase": dict(sorted(srcs.items())),
            "failure_reason_groups": dict(sorted(cats.items(), key=lambda kv: (-kv[1], kv[0]))),
            "previously_exposed_count": sum(1 for it in items if it.get("previously_exposed_in_pilot")),
            "budget_snapshot": {
                **full["budget_snapshot"],
                "estimated_reserve_usd": round(res_nano / 1e9, 6),
            },
            "items": items,
        }

    ns_payload = _subset_payload(
        non_span_items, "non_span",
        "Retry queue excluding irrelevant_source_span_evidence (kept separate for offline investigation).",
    )
    sp_payload = _subset_payload(
        span_items, "span_investigate",
        "Offline investigation list ONLY (irrelevant_source_span_evidence); do not retry with unchanged validators.",
    )
    non_span_path.parent.mkdir(parents=True, exist_ok=True)
    non_span_path.write_text(json.dumps(ns_payload, indent=2), encoding="utf-8")
    span_path.parent.mkdir(parents=True, exist_ok=True)
    span_path.write_text(json.dumps(sp_payload, indent=2), encoding="utf-8")
    return non_span_path, ns_payload, span_path, sp_payload


def dry_run_report(root: Path = Path("."), config: str = V3, base=None,
                   queue_path: Path = DEFAULT_QUEUE_PATH, limit: int | None = None) -> dict:
    root = Path(root)
    config = gateway.resolve_config(config)
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", config)
    ledger = gateway.load_budget()

    worker_active = False
    try:
        with live._FileLock(base / "writer.lock", timeout=0):
            pass
    except Exception:
        worker_active = True

    unresolved = [
        (k, v.get("state")) for k, v in ledger.items()
        if isinstance(v, dict) and v.get("state") not in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL)
    ]
    spent, held = gateway.budget_totals(ledger)
    stop_rem = max(0, gateway.STOP_AT - spent - held) / 1e9

    if queue_path.is_file():
        qdata = json.loads(queue_path.read_text(encoding="utf-8"))
    else:
        qdata = build_retry_queue(root=root, base=base, ledger=ledger)

    runnable_excl, _ = he._load_heldout_queue_rules(root)
    items = [
        it for it in qdata.get("items", [])
        if str(it.get("question_id", "")).startswith("2026-") and it.get("question_id") not in runnable_excl
    ]
    if limit is not None:
        items = items[:limit]
    total_res = sum(int(it["reserve_cost_nanodollars"]) for it in items)
    dirs = _retry_dirs(release, base=base)
    blockers = []
    if worker_active:
        blockers.append("active_evaluation_worker")
    if unresolved:
        blockers.append(f"unresolved_budget_tickets:{len(unresolved)}")
    if total_res / 1e9 > stop_rem:
        blockers.append(f"estimated_reserve_exceeds_stop_remaining (${total_res / 1e9:.6f} > ${stop_rem:.6f})")

    return {
        "version": RETRY_VERSION,
        "phase": RETRY_PHASE,
        "config": config,
        "queue_path": str(queue_path),
        "checkpoint_dir": str(dirs["completed"]),
        "worker_active": worker_active,
        "ready_for_live": len(blockers) == 0,
        "blockers": blockers,
        "unresolved_budget_tickets": unresolved,
        "eligible_count": len(items),
        "by_source_phase": qdata.get("by_source_phase", {}),
        "failure_reason_groups": qdata.get("failure_reason_groups", {}),
        "excluded_counts": qdata.get("excluded_counts", {}),
        "estimated_reserve_usd": round(total_res / 1e9, 6),
        "spent_usd": round(spent / 1e9, 6),
        "held_usd": round(held / 1e9, 6),
        "stop_remaining_usd": round(stop_rem, 6),
    }


def run_live(root: Path = Path("."), config: str = V3, base=None,
             queue_path: Path = DEFAULT_QUEUE_PATH, limit: int | None = None,
             sleep_seconds: float = 2.0, send_fn=None) -> dict:
    key = os.environ.get("AI_GATEWAY_API_KEY", "").strip()
    if not key and send_fn is None:
        raise ValueError("AI_GATEWAY_API_KEY is required for --live")
    if send_fn is None:
        send_fn = lambda body: gateway.send(body, key)

    root = Path(root)
    config = gateway.resolve_config(config)
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", config)
    route = live.route_root(release, base)
    try:
        with live._FileLock(base / "writer.lock", timeout=0):
            pass
    except Exception as exc:
        raise ValueError("active evaluation worker detected") from exc
    if not live.completed(release, "diagnostic", route):
        raise ValueError("gateway diagnostic required")

    ledger = gateway.load_budget()
    unresolved = [
        (k, v.get("state")) for k, v in ledger.items()
        if isinstance(v, dict) and v.get("state") not in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL)
    ]
    dirs = _retry_dirs(release, base=base)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    other_unres = [(k, st) for k, st in unresolved if f"/{RETRY_PHASE}/" not in k]
    if other_unres:
        raise ValueError(f"blocked by unresolved budget ticket(s): {other_unres}")
    retry_no_resp = [
        (k, st) for k, st in unresolved
        if f"/{RETRY_PHASE}/" in k and not (dirs["responses"] / f"{k.rsplit('/', 1)[-1]}.json").is_file()
    ]
    if retry_no_resp:
        raise ValueError(f"blocked by unresolved retry ticket(s) without saved response: {retry_no_resp}")

    qdata = json.loads(queue_path.read_text(encoding="utf-8"))
    runnable_excl, _ = he._load_heldout_queue_rules(root)
    ledger_index = dme._load_heldout_ledger_index()
    exposed = set(release.summary.get("previously_exposed_heldout", []))

    items = list(qdata.get("items", []))
    if limit is not None:
        items = items[:limit]

    results = []
    for idx, it in enumerate(items):
        name = it["name"]
        model = it["model"]
        qid = it["question_id"]
        if not str(qid).startswith("2026-") or qid in runnable_excl:
            results.append({"name": name, "status": "skipped", "reason": "excluded"})
            continue

        ledger = gateway.load_budget()
        ticket = _ticket(name, config)
        entry = ledger.get(ticket)
        if isinstance(entry, dict) and entry.get("state") in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL):
            results.append({"name": name, "status": "skipped", "reason": "already_retried_terminal"})
            continue
        if (dirs["completed"] / f"{name}.json").is_file() or (dirs["recovery_queue"] / f"{name}.json").is_file():
            results.append({"name": name, "status": "skipped", "reason": "already_retried_file"})
            continue

        if name in release.jobs.get("heldout", {}):
            prepared = release.prepare("heldout", name)
            is_det_mr = False
        else:
            row_meta = ledger_index.get((model, qid))
            prepared = dme._prepare_det_mr_item(release, row_meta, it, config=config)
            is_det_mr = True
        x, cand, body, _ = prepared
        req_digest = prod.digest(body)
        receipt = {
            "config_version": config, "snapshot": live.PIN, "mode": "heldout_retry",
            "name": name, "candidate": prod.digest(cand), "request": req_digest,
            "judge": prod.JUDGE, "evaluation_type": "AI-graded / GLM-evaluated",
        }

        if isinstance(entry, dict) and entry.get("state") in ("reserved", "billed_pending_validation"):
            resp_path = dirs["responses"] / f"{name}.json"
            saved = json.loads(resp_path.read_text(encoding="utf-8"))
            gateway.verify(saved, body, config=config)
            charge = gateway.usage_cost(saved, body)
            try:
                status, grade = (dme._evaluate_det_mr(release, prepared, saved, config=config)
                                 if is_det_mr else live.evaluate(release, "heldout", prepared, saved, config=config))
            except Exception as exc:
                if gateway.is_case_validation_failure(exc):
                    gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge, usage=saved.get("usage"), reason=str(exc))
                    live.freeze(dirs["recovery_queue"] / f"{name}.json", json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                    results.append({"name": name, "status": "failed_terminal", "resumed": True})
                    continue
                results.append({"name": name, "status": "uncertain", "resumed": True})
                break
            record = {"binding": receipt, "evaluation_type": "AI-graded / GLM-evaluated", "previously_exposed_in_pilot": qid in exposed, "status": status, "grade": grade, "response": saved}
            live.freeze(dirs["completed"] / f"{name}.json", json.dumps(record, indent=2).encode())
            (dirs["inflight"] / f"{name}.json").unlink(missing_ok=True)
            gateway.update_ledger(ticket, state="settled", amount=charge, status=status, usage=saved.get("usage"))
            results.append({"name": name, "status": "settled", "resumed": True})
            continue

        est = gateway.reserve_cost(body)
        spent, held = gateway.budget_totals(ledger)
        if spent + held + est > gateway.STOP_AT or spent + held + est > gateway.CAP:
            break

        gateway.reserve_persisted(ticket, est, phase=RETRY_PHASE, config=config, request=req_digest, name=name, version=RETRY_VERSION)
        live.atomic(dirs["inflight"] / f"{name}.json", receipt)
        try:
            response = send_fn(body)
            gateway.verify(response, body, config=config)
            charge = gateway.usage_cost(response, body)
        except Exception as exc:
            results.append({"name": name, "status": "uncertain", "reason": str(exc)[:120]})
            break

        live.atomic(dirs["responses"] / f"{name}.json", response)
        try:
            status, grade = (dme._evaluate_det_mr(release, prepared, response, config=config)
                             if is_det_mr else live.evaluate(release, "heldout", prepared, response, config=config))
        except Exception as exc:
            if gateway.is_case_validation_failure(exc):
                gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge, usage=response.get("usage"), reason=str(exc))
                live.freeze(dirs["recovery_queue"] / f"{name}.json", json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                results.append({"name": name, "status": "failed_terminal"})
                continue
            results.append({"name": name, "status": "uncertain", "reason": str(exc)[:120]})
            break

        record = {"binding": receipt, "evaluation_type": "AI-graded / GLM-evaluated", "previously_exposed_in_pilot": qid in exposed, "status": status, "grade": grade, "response": response}
        live.freeze(dirs["completed"] / f"{name}.json", json.dumps(record, indent=2).encode())
        (dirs["inflight"] / f"{name}.json").unlink(missing_ok=True)
        gateway.update_ledger(ticket, state="settled", amount=charge, status=status, usage=response.get("usage"))
        results.append({"name": name, "status": "settled"})
        if sleep_seconds and idx + 1 < len(items):
            time.sleep(sleep_seconds)

    return {
        "version": RETRY_VERSION,
        "phase": RETRY_PHASE,
        "processed": len(results),
        "settled": sum(1 for r in results if r.get("status") == "settled"),
        "failed_terminal": sum(1 for r in results if r.get("status") == "failed_terminal"),
        "uncertain": sum(1 for r in results if r.get("status") == "uncertain"),
        "skipped": sum(1 for r in results if r.get("status") == "skipped"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Deduplicated 2026 held-out retry runner")
    ap.add_argument("--config", default=V3)
    ap.add_argument("--queue", default=str(DEFAULT_QUEUE_PATH))
    ap.add_argument("--write-queue", action="store_true")
    ap.add_argument("--write-non-span-split", action="store_true")
    ap.add_argument("--dry-run", action="store_true", default=True)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sleep", type=float, default=2.0)
    args = ap.parse_args()
    if args.live:
        args.dry_run = False

    config = gateway.resolve_config(args.config)
    if args.write_queue:
        p, payload = write_retry_queue(out_path=Path(args.queue))
        print(f"Wrote {p} ({payload['eligible_count']} eligible pairs)")
        summary = {k: v for k, v in payload.items() if k not in ("items", "excluded_items")}
        print(json.dumps(summary, indent=2))
        return 0
    if args.write_non_span_split:
        ns_p, ns_pl, sp_p, sp_pl = write_non_span_retry_split()
        print(f"Wrote {ns_p} ({ns_pl['eligible_count']} non-span retry pairs)")
        print(f"Wrote {sp_p} ({sp_pl['eligible_count']} span-evidence investigation pairs)")
        return 0
    if args.status:
        release = live.Release().routed("vercel", config)
        dirs = _retry_dirs(release)
        comp = len(list(dirs["completed"].glob("*.json"))) if dirs["completed"].is_dir() else 0
        rq = len(list(dirs["recovery_queue"].glob("*.json"))) if dirs["recovery_queue"].is_dir() else 0
        ledger = gateway.load_budget()
        entries = {t: e for t, e in ledger.items() if isinstance(e, dict) and e.get("phase") == RETRY_PHASE}
        spent, held = gateway.budget_totals(ledger)
        print(json.dumps({
            "phase": RETRY_PHASE,
            "completed": comp,
            "recovery_queue": rq,
            "ledger_entries": len(entries),
            "states": dict(Counter(e.get("state") for e in entries.values())),
            "spent_usd": round(spent / 1e9, 6),
            "held_usd": round(held / 1e9, 6),
        }, indent=2, sort_keys=True))
        return 0
    if args.dry_run:
        print(json.dumps(dry_run_report(config=config, queue_path=Path(args.queue), limit=args.limit), indent=2, sort_keys=True))
        return 0
    print(json.dumps(run_live(config=config, queue_path=Path(args.queue), limit=args.limit, sleep_seconds=args.sleep), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
