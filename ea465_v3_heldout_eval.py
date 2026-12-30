"""Separate PROVISIONAL 2026 held-out V3 Vercel GLM evaluator.

Strictly isolated from 2022-2025 main and from official heldout/:
- Writes checkpoints/responses/recovery only under provisional_heldout/heldout/
- Writes budget tickets under phase 'provisional_heldout_2026'
- Evaluates only 2026- pairs with usable answers that GLM 5.3 Flash has NEVER
  attempted through any provider (NVIDIA, Vercel, BeatAPI, etc.)
- Excludes oversized prompts (> 6,000 TPM) by default
- Preserves previously_exposed_in_pilot flags and labels every grade PROVISIONAL
- Never releases/alters existing billing records or promotes grades

Usage:
    python ea465_v3_heldout_eval.py --write-batch10
    python ea465_v3_heldout_eval.py --dry-run --batch data/consolidated/heldout_2026_batch10_v1.json
    python ea465_v3_heldout_eval.py --status
    python ea465_v3_heldout_eval.py --live --batch data/consolidated/heldout_2026_batch10_v1.json
"""
from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

import cbse_leaderboard as cl
import ea465_live as live
import ea465_vercel as gateway
import ea465_v3_first_eval as fe
import production_v6 as prod
from ea465_candidates import ROOT as CAND_ROOT

V3 = "boundless_reasoning_low_v3_spans_v1"
HELDOUT_PHASE = "provisional_heldout_2026"
HELDOUT_VERSION = "v3_provisional_heldout_v1"
DEFAULT_BATCH10_PATH = Path("data/consolidated/heldout_2026_batch10_v1.json")


def _heldout_dirs(release, base=None):
    base = live.LIVE if base is None else Path(base)
    root = live.route_root(release, base) / "provisional_heldout" / "heldout"
    return {
        "root": root,
        "completed": root / "completed",
        "inflight": root / "inflight",
        "responses": root / "responses",
        "retired_inflight": root / "retired_inflight",
        "recovery_queue": root / "recovery_queue",
    }


def _ticket(name: str, config: str = V3) -> str:
    return f"{live.PIN}/{config}/{HELDOUT_PHASE}/{name}"


def _has_prior_heldout_eval(name: str, release, ledger: dict, base=None) -> tuple[bool, str | None]:
    base = live.LIVE if base is None else Path(base)
    route = live.route_root(release, base)
    for sub in ("heldout/completed", "heldout/recovery_queue",
                "provisional_heldout/heldout/completed", "provisional_heldout/heldout/recovery_queue"):
        if (route / sub / f"{name}.json").is_file():
            return True, sub
    t = _ticket(name, release.vercel_config or V3)
    entry = ledger.get(t)
    if isinstance(entry, dict) and entry.get("state") in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL):
        return True, f"budget:{entry.get('state')}"
    return False, None


def _load_heldout_queue_rules(root: Path) -> tuple[set[str], set[str]]:
    """Return (runnable_excluded_qids, flagged_for_inspection_qids) from comparison_exclusions_v1.json."""
    p = root / "data" / "consolidated" / "comparison_exclusions_v1.json"
    if not p.is_file():
        return set(), set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return set(), set()
    excl = set((data.get("excluded_from_runnable_queue") or {}).keys())
    excl |= set((data.get("excluded_questions") or {}).keys())
    insp = set((data.get("flagged_for_inspection") or {}).keys())
    return excl, insp


def discover_heldout_glm_candidates(root: Path = Path("."), base=None, ledger: dict | None = None,
                                    include_det_or_mr: bool = False) -> tuple[list[dict], list[dict]]:
    """Discover usable 2026 held-out pairs never attempted by GLM 5.3 Flash.

    Returns (eligible_items, skipped_oversized).
    """
    root = Path(root)
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", V3)
    if ledger is None:
        ledger = gateway.load_budget()

    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.is_file() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    glm_attempted = fe._all_glm_attempted_pairs(root, model_meta, ledger, base)
    exposed = set(release.summary.get("previously_exposed_heldout", []))
    runnable_excl, flagged_insp = _load_heldout_queue_rules(root)

    held_path = CAND_ROOT / live.PIN / "heldout" / "ledger.jsonl"
    held_rows = prod.rows(held_path.read_bytes()) if held_path.is_file() else []

    eligible: list[dict] = []
    oversized: list[dict] = []
    for x in sorted(held_rows, key=lambda r: (r["model"], r["question_id"])):
        model, qid = x["model"], x["question_id"]
        name = f"{model}__{qid}"
        if not qid.startswith("2026-") or x.get("split") != "heldout":
            continue
        st = x.get("status")
        if st == "missing_candidate":
            continue
        if not include_det_or_mr and st != "pending_glm":
            continue
        if qid in runnable_excl:
            continue
        if name in glm_attempted:
            continue
        prior, _ = _has_prior_heldout_eval(name, release, ledger, base=base)
        if prior:
            continue
        # Verify candidate answer & marking scheme via release.prepare("heldout", name)
        if name not in release.jobs["heldout"]:
            continue
        try:
            prepared = release.prepare("heldout", name)
        except ValueError as exc:
            if "safe token budget" in str(exc):
                oversized.append({"name": name, "reason": str(exc)})
            continue
        except Exception:
            continue

        _, cand, body, est = prepared
        eligible.append({
            "name": name,
            "model": model,
            "question_id": qid,
            "v7_status": st,
            "max_marks": x.get("max_marks"),
            "previously_exposed_in_pilot": qid in exposed,
            "flagged_for_inspection": qid in flagged_insp,
            "answer_sha256": prod.sha(cand["answer"].encode()),
            "rubric_sha256": prod.digest(release.audit.schemes[qid]),
            "est_prompt_tokens": est,
            "max_tokens": body["max_tokens"],
            "reserve_cost_nanodollars": gateway.reserve_cost(body),
        })
    return eligible, oversized


def select_first_batch10(eligible: list[dict]) -> list[dict]:
    """Select 10 eligible pairs (1 per model, preferring non-exposed questions)."""
    chosen: list[dict] = []
    seen_models: set[str] = set()
    # First pass: 1 non-exposed pair per model
    for it in eligible:
        if it["model"] not in seen_models and not it["previously_exposed_in_pilot"]:
            chosen.append(it)
            seen_models.add(it["model"])
            if len(chosen) == 10:
                return chosen
    # Fallback pass if any model lacks non-exposed
    for it in eligible:
        if it["model"] not in seen_models:
            chosen.append(it)
            seen_models.add(it["model"])
            if len(chosen) == 10:
                return chosen
    return chosen


def write_batch10_file(root: Path = Path("."), out_path: Path = DEFAULT_BATCH10_PATH, base=None) -> Path:
    eligible, oversized = discover_heldout_glm_candidates(root=root, base=base)
    batch = select_first_batch10(eligible)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": HELDOUT_VERSION,
        "phase": HELDOUT_PHASE,
        "config": V3,
        "label": "PROVISIONAL",
        "scope": "2026 held-out ONLY (first batch of 10, 1 per model); strictly separate from main and official heldout.",
        "count": len(batch),
        "oversized_excluded": oversized,
        "items": batch,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out_path


def preflight(config: str = V3, base=None):
    config = gateway.resolve_config(config)
    if config not in gateway.SPAN_CONFIGS:
        raise ValueError("heldout provisional runner requires a V3 span config")
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", config)
    route = live.route_root(release, base)
    try:
        with live._FileLock(base / "writer.lock", timeout=0):
            pass
    except Exception as exc:
        raise ValueError("active evaluation worker detected") from exc
    if not live.completed(release, "diagnostic", route):
        raise ValueError("gateway diagnostic required before provisional held-out evaluation")
    if not (route / "teacher_approved_v1.json").is_file():
        raise ValueError("teacher approval file missing; pilot not approved")
    ledger = gateway.load_budget()
    unresolved = [
        (k, v.get("state")) for k, v in ledger.items()
        if v.get("state") not in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL)
    ]
    spent, held = gateway.budget_totals(ledger)
    return {
        "config": config,
        "release": release,
        "route": route,
        "ledger": ledger,
        "unresolved_tickets": unresolved,
        "spent_usd": spent / 1e9,
        "held_usd": held / 1e9,
        "stop_remaining_usd": max(0, gateway.STOP_AT - spent - held) / 1e9,
    }


def _load_batch_names(batch_path: Path | None, root: Path, base=None, ledger: dict | None = None,
                      limit: int | None = None) -> tuple[list[dict], list[dict]]:
    if batch_path is not None and batch_path.is_file():
        data = json.loads(batch_path.read_text(encoding="utf-8"))
        items = list(data.get("items", []))
        oversized = list(data.get("oversized_excluded", []))
    else:
        items, oversized = discover_heldout_glm_candidates(root=root, base=base, ledger=ledger)
    # Enforce 2026-only isolation and runnable-queue exclusions even if a batch file was edited
    runnable_excl, _ = _load_heldout_queue_rules(root)
    items = [
        it for it in items
        if str(it.get("question_id", "")).startswith("2026-") and it.get("question_id") not in runnable_excl
    ]
    if limit is not None:
        items = items[:limit]
    return items, oversized


def dry_run_report(root: Path = Path("."), config: str = V3, base=None,
                   batch_path: Path | None = DEFAULT_BATCH10_PATH, limit: int | None = None) -> dict:
    pf = preflight(config, base=base)
    items, oversized = _load_batch_names(batch_path, root, base=base, ledger=pf["ledger"], limit=limit)
    runnable_excl, flagged_insp = _load_heldout_queue_rules(root)
    total_res = sum(int(it["reserve_cost_nanodollars"]) for it in items)
    return {
        "version": HELDOUT_VERSION,
        "phase": HELDOUT_PHASE,
        "label": "PROVISIONAL",
        "config": pf["config"],
        "ready_for_live": len(pf["unresolved_tickets"]) == 0,
        "unresolved_budget_blockers": pf["unresolved_tickets"],
        "eligible_count": len(items),
        "eligible_names": [it["name"] for it in items] if len(items) <= 20 else [it["name"] for it in items[:10]] + ["..."],
        "previously_exposed_in_batch": sum(1 for it in items if it.get("previously_exposed_in_pilot")),
        "flagged_for_inspection_qids": sorted(flagged_insp),
        "flagged_for_inspection_pairs": sum(1 for it in items if it.get("question_id") in flagged_insp),
        "excluded_from_runnable_qids": sorted(runnable_excl),
        "oversized_excluded_count": len(oversized),
        "estimated_reserve_usd": round(total_res / 1e9, 6),
        "spent_usd": round(pf["spent_usd"], 6),
        "held_usd": round(pf["held_usd"], 6),
        "stop_remaining_usd": round(pf["stop_remaining_usd"], 6),
    }


def run_live(root: Path = Path("."), config: str = V3, base=None,
             batch_path: Path | None = DEFAULT_BATCH10_PATH, limit: int | None = None,
             sleep_seconds: float = 2.0, send_fn=None) -> dict:
    key = os.environ.get("AI_GATEWAY_API_KEY", "").strip()
    if not key and send_fn is None:
        raise ValueError("AI_GATEWAY_API_KEY is required for --live")
    if send_fn is None:
        send_fn = lambda body: gateway.send(body, key)

    pf = preflight(config, base=base)
    release = pf["release"]
    dirs = _heldout_dirs(release, base=base)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    # Check global unresolved tickets (excluding this phase's own resumable tickets handled per-item below)
    other_unresolved = [
        (k, st) for k, st in pf["unresolved_tickets"]
        if f"/{HELDOUT_PHASE}/" not in k
    ]
    if other_unresolved:
        raise ValueError(f"blocked by unresolved budget ticket(s): {other_unresolved}")

    items, _ = _load_batch_names(batch_path, root, base=base, ledger=pf["ledger"], limit=limit)
    exposed = set(release.summary.get("previously_exposed_heldout", []))
    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.is_file() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    glm_attempted = fe._all_glm_attempted_pairs(root, model_meta, pf["ledger"], Path(base or live.LIVE))

    results = []
    for idx, it in enumerate(items):
        name = it["name"]
        qid = it["question_id"]
        if not qid.startswith("2026-"):
            results.append({"name": name, "status": "skipped", "reason": "non_2026_rejected"})
            continue
        ledger = gateway.load_budget()
        prior, reason = _has_prior_heldout_eval(name, release, ledger, base=base)
        if prior:
            results.append({"name": name, "status": "skipped", "reason": reason})
            continue
        # Check cross-provider GLM attempts (ignoring our own in-flight ticket if resuming)
        ticket = _ticket(name, pf["config"])
        other_glm = [src for src in glm_attempted.get(name, []) if src[1] != ticket]
        if other_glm:
            results.append({"name": name, "status": "skipped", "reason": "prior_glm_attempt"})
            continue

        prepared = release.prepare("heldout", name)
        _, cand, body, _ = prepared
        receipt = live.receipt("main", name, prepared, release, config=pf["config"])
        receipt["mode"] = "heldout"
        receipt["provisional"] = True
        req_digest = prod.digest(body)

        entry = ledger.get(ticket)
        if isinstance(entry, dict) and entry.get("state") in ("reserved", "billed_pending_validation"):
            resp_path = dirs["responses"] / f"{name}.json"
            inflight_path = dirs["inflight"] / f"{name}.json"
            if resp_path.is_file():
                saved = json.loads(resp_path.read_text(encoding="utf-8"))
                gateway.verify(saved, body, config=pf["config"])
                charge = gateway.usage_cost(saved, body)
                try:
                    status, grade = live.evaluate(release, "heldout", prepared, saved, config=pf["config"])
                except Exception as exc:
                    if gateway.is_case_validation_failure(exc):
                        gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge,
                                              usage=saved.get("usage"), reason=str(exc))
                        live.freeze(dirs["recovery_queue"] / f"{name}.json",
                                    json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                        results.append({"name": name, "status": "failed_terminal", "resumed": True})
                    else:
                        gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, outcome="uncertain_terminal")
                        results.append({"name": name, "status": "uncertain", "resumed": True})
                    continue
                record = {
                    "binding": receipt,
                    "provisional": True,
                    "label": "PROVISIONAL",
                    "previously_exposed_in_pilot": qid in exposed,
                    "status": status,
                    "grade": grade,
                    "response": saved,
                }
                live.freeze(dirs["completed"] / f"{name}.json", json.dumps(record, indent=2).encode())
                inflight_path.unlink(missing_ok=True)
                gateway.update_ledger(ticket, state="settled", amount=charge, status=status, usage=saved.get("usage"))
                results.append({"name": name, "status": "settled", "resumed": True})
                continue
            # Interrupted after sending without a saved response -> NEVER resend automatically
            gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, outcome="uncertain_terminal",
                                  version=HELDOUT_VERSION)
            live.freeze(dirs["recovery_queue"] / f"{name}.json", json.dumps({
                "case": name, "config": pf["config"], "phase": HELDOUT_PHASE,
                "status": "ungraded_uncertain_charge", "request_sha256": req_digest,
                "note": "interrupted before response saved; not re-sent",
            }, sort_keys=True).encode())
            results.append({"name": name, "status": "uncertain", "reason": "interrupted_no_saved_response"})
            continue

        est = gateway.reserve_cost(body)
        spent, held = gateway.budget_totals(ledger)
        if spent + held + est > gateway.STOP_AT:
            print("Stopped: budget stop threshold reached")
            break
        if spent + held + est > gateway.CAP:
            print("Stopped: hard cap reached")
            break

        gateway.reserve_persisted(ticket, est, phase=HELDOUT_PHASE, config=pf["config"],
                                  request=req_digest, name=name, version=HELDOUT_VERSION)
        live.atomic(dirs["inflight"] / f"{name}.json", receipt)
        try:
            response = send_fn(body)
            gateway.verify(response, body, config=pf["config"])
            charge = gateway.usage_cost(response, body)
        except Exception as exc:
            results.append({"name": name, "status": "uncertain", "reason": str(exc)[:120]})
            continue

        live.atomic(dirs["responses"] / f"{name}.json", response)
        try:
            status, grade = live.evaluate(release, "heldout", prepared, response, config=pf["config"])
        except Exception as exc:
            if gateway.is_case_validation_failure(exc):
                gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge,
                                      usage=response.get("usage"), reason=str(exc))
                live.freeze(dirs["recovery_queue"] / f"{name}.json",
                            json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                results.append({"name": name, "status": "failed_terminal"})
            else:
                results.append({"name": name, "status": "uncertain", "reason": str(exc)[:120]})
            continue

        record = {
            "binding": receipt,
            "provisional": True,
            "label": "PROVISIONAL",
            "previously_exposed_in_pilot": qid in exposed,
            "status": status,
            "grade": grade,
            "response": response,
        }
        live.freeze(dirs["completed"] / f"{name}.json", json.dumps(record, indent=2).encode())
        (dirs["inflight"] / f"{name}.json").unlink(missing_ok=True)
        gateway.update_ledger(ticket, state="settled", amount=charge, status=status, usage=response.get("usage"))
        results.append({"name": name, "status": "settled", "grade_status": status})
        if sleep_seconds and idx + 1 < len(items):
            time.sleep(sleep_seconds)

    return {
        "version": HELDOUT_VERSION,
        "phase": HELDOUT_PHASE,
        "processed": len(results),
        "settled": sum(1 for r in results if r.get("status") == "settled"),
        "failed_terminal": sum(1 for r in results if r.get("status") == "failed_terminal"),
        "uncertain": sum(1 for r in results if r.get("status") == "uncertain"),
        "skipped": sum(1 for r in results if r.get("status") == "skipped"),
    }


def reconcile_reserved_case(name: str, config: str = V3, base=None) -> dict:
    """Offline-only reconciliation for a reserved held-out ticket with no saved response.

    Never makes API calls or releases the held reservation; marks the ticket
    uncertain_terminal, retires the inflight claim for auditability, and writes
    an ungraded_uncertain_charge record to prevent automatic resend.
    """
    if not name or not str(name).strip():
        raise ValueError("case name is required")
    pf = preflight(config, base=base)
    release = pf["release"]
    dirs = _heldout_dirs(release, base=base)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    ticket = _ticket(name, pf["config"])
    ledger = pf["ledger"]
    entry = ledger.get(ticket)
    if not isinstance(entry, dict) or entry.get("phase") != HELDOUT_PHASE:
        raise ValueError(f"held-out ticket missing or wrong phase: {ticket}")
    if entry.get("state") not in ("reserved", "billed_pending_validation"):
        raise ValueError(f"ticket is not in reserved/pending state: {ticket}")

    inflight_path = dirs["inflight"] / f"{name}.json"
    response_path = dirs["responses"] / f"{name}.json"
    completed_path = dirs["completed"] / f"{name}.json"
    if not inflight_path.is_file():
        raise ValueError(f"inflight record missing: {inflight_path}")
    if response_path.is_file():
        raise ValueError(f"saved response exists; use resume path instead: {response_path}")
    if completed_path.is_file():
        raise ValueError(f"completed checkpoint already exists: {completed_path}")

    preserved_amount = entry.get("amount", 0)
    retired_path = dirs["retired_inflight"] / f"{name}.json"
    if not retired_path.is_file():
        live.freeze(retired_path, inflight_path.read_bytes())
    inflight_path.unlink(missing_ok=True)

    recovery_path = dirs["recovery_queue"] / f"{name}.json"
    if not recovery_path.is_file():
        live.freeze(recovery_path, json.dumps({
            "case": name,
            "config": pf["config"],
            "phase": HELDOUT_PHASE,
            "status": "ungraded_uncertain_charge",
            "version": HELDOUT_VERSION,
            "request_sha256": entry.get("request"),
            "held_nanodollars": preserved_amount,
            "note": "offline reconciliation: interrupted before response saved; not re-sent",
        }, sort_keys=True).encode())

    gateway.update_ledger(
        ticket,
        state=gateway.UNCERTAIN_TERMINAL,
        outcome="uncertain_terminal",
        version=HELDOUT_VERSION,
        reconciliation={
            "method": "offline_interrupted_no_response",
            "preserved_state": entry.get("state"),
            "preserved_amount_nanodollars": preserved_amount,
            "retired_inflight": str(retired_path),
            "recovery_record": str(recovery_path),
        },
    )
    after_ledger = gateway.load_budget()
    spent, held = gateway.budget_totals(after_ledger)
    return {
        "name": name,
        "ticket": ticket,
        "phase": HELDOUT_PHASE,
        "state_before": entry.get("state"),
        "state_after": after_ledger[ticket]["state"],
        "preserved_amount_nanodollars": preserved_amount,
        "retired_inflight": str(retired_path),
        "recovery_record": str(recovery_path),
        "spent_usd": round(spent / 1e9, 6),
        "held_usd": round(held / 1e9, 6),
        "api_calls": 0,
    }


def main():
    ap = argparse.ArgumentParser(description="Provisional 2026 held-out V3 Vercel GLM evaluator")
    ap.add_argument("--config", default=V3)
    ap.add_argument("--batch", default=str(DEFAULT_BATCH10_PATH))
    ap.add_argument("--all-eligible", action="store_true", help="Use full discovered eligible queue instead of --batch")
    ap.add_argument("--dry-run", action="store_true", default=True)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--reconcile-reserved", action="store_true")
    ap.add_argument("--case", dest="case")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--write-batch10", action="store_true")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sleep", type=float, default=2.0)
    args = ap.parse_args()
    if args.live:
        args.dry_run = False

    config = gateway.resolve_config(args.config)
    if args.reconcile_reserved:
        if not args.case:
            ap.error("--reconcile-reserved requires --case")
        print(json.dumps(reconcile_reserved_case(args.case, config=config), indent=2, sort_keys=True))
        return 0
    if args.write_batch10:
        p = write_batch10_file()
        print(f"Wrote batch10: {p}")
        return 0
    if args.status:
        release = live.Release().routed("vercel", config)
        dirs = _heldout_dirs(release)
        comp = len(list(dirs["completed"].glob("*.json"))) if dirs["completed"].is_dir() else 0
        rq = len(list(dirs["recovery_queue"].glob("*.json"))) if dirs["recovery_queue"].is_dir() else 0
        ledger = gateway.load_budget()
        entries = {t: e for t, e in ledger.items() if e.get("phase") == HELDOUT_PHASE}
        spent, held = gateway.budget_totals(ledger)
        print(json.dumps({
            "phase": HELDOUT_PHASE,
            "label": "PROVISIONAL",
            "heldout_completed": comp,
            "heldout_recovery_queue": rq,
            "heldout_ledger_entries": len(entries),
            "heldout_states": dict(Counter(e.get("state") for e in entries.values())),
            "spent_usd": round(spent / 1e9, 6),
            "held_usd": round(held / 1e9, 6),
        }, indent=2, sort_keys=True))
        return 0
    batch_path = None if args.all_eligible else (Path(args.batch) if args.batch else None)
    if args.dry_run:
        print(json.dumps(dry_run_report(config=config, batch_path=batch_path, limit=args.limit), indent=2, sort_keys=True))
        return 0
    print(json.dumps(run_live(config=config, batch_path=batch_path, limit=args.limit, sleep_seconds=args.sleep), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
