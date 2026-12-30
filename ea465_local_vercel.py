"""Vercel GLM 5.3 Flash V3 evaluator for local Gemma 4 26B answers.

Reuses the exact official Vercel V3 configuration (`boundless_reasoning_low_v3_spans_v1`),
upstream routing (`boundless`), source-span resolution (`source_spans_v3_1`),
V7 grouped-credit validation, and the shared Vercel lifetime budget ledger
(`data/ea465_vercel_lifetime_budget.json`).

Design invariants:
- Never modifies or deletes Sarvam grades, official API-model grades, local
  Gemma answers, or frozen datasets/marking schemes.
- Reuses existing compatible deterministic grades read-only where available
  and grades newly generated objective answers locally at $0.00 cost.
- Keeps local Gemma grades isolated under
  `data/grades/local_phase2_vercel/gemma4-26b/<split>/` with `provisional_local`
  provenance; never promotes to official validated grades.
"""
from __future__ import annotations

import argparse
from collections import Counter
import copy
import json
import math
import os
from pathlib import Path
import time

import auto_marker as marker
import ea465_live as live
from ea465_objective import decision as objective_decision, objective as is_objective_question
import ea465_sarvam as sarvam
import ea465_source_spans as source_spans
import ea465_vercel as gateway
import production_v6 as prod
from quota_limiter import _FileLock

PROVIDER = "vercel"
V3_CONFIG = "boundless_reasoning_low_v3_spans_v1"
V3_CONFIG_SHA = gateway.CONFIG_SHA[V3_CONFIG]
PROMPT_VERSION = gateway.PROMPT_VERSION_BY_CONFIG[V3_CONFIG]
LOCAL_VERCEL_ROOT = prod.ROOT / "data/grades/local_phase2_vercel"
LOCAL_BUDGET_PATH = prod.ROOT / "data/ea465_local_gemma_vercel_budget.json"
LOCAL_ALLOCATION_ID = "local_gemma4_26b_vercel_v1"
LOCAL_HARD_CAP_ND = 1_000_000_000     # $1.00 hard cap (excl. historical Vercel spend)
LOCAL_STOP_AT_ND = 950_000_000        # $0.95 safety stop threshold
LOCAL_PHASES = frozenset({"local_main", "local_heldout"})
DEFAULT_ANSWERS = {
    "main": prod.ROOT / "data/runs/local-gemma4-26b/full1670_main/answers.jsonl",
    "heldout": prod.ROOT / "data/runs/local-gemma4-26b/heldout330_default/answers.jsonl",
}


def local_root(split, model_slug="gemma4-26b", base=None):
    root = LOCAL_VERCEL_ROOT if base is None else Path(base)
    return root / model_slug / split


def _dirs(split, model_slug="gemma4-26b", base=None):
    root = local_root(split, model_slug=model_slug, base=base)
    return {
        "root": root,
        "deterministic": root / "deterministic",
        "completed": root / "completed",
        "manual_review": root / "manual_review",
        "or_resolved": root / "or_resolved",
        "failures": root / "failures",
        "inflight": root / "inflight",
    }


def _det_binding(qid, answer, scheme, split):
    return {
        "question_id": qid,
        "split": split,
        "scoring_method": "deterministic",
        "answer_sha256": prod.sha(answer.encode("utf-8")),
        "rubric_sha256": prod.digest(scheme),
        "origin": "provisional_local",
    }


def _vercel_binding(qid, answer, scheme, split):
    return {
        "question_id": qid,
        "split": split,
        "judge_provider": PROVIDER,
        "judge_model": gateway.MODEL,
        "config_version": V3_CONFIG,
        "config_sha256": V3_CONFIG_SHA,
        "prompt_version": PROMPT_VERSION,
        "source_span_version": source_spans.VERSION,
        "answer_sha256": prod.sha(answer.encode("utf-8")),
        "rubric_sha256": prod.digest(scheme),
        "origin": "provisional_local",
    }


def _has_compatible_det(qid, answer, scheme, split, vercel_det_dir, sarvam_det_dir=None):
    """Check Vercel deterministic dir first, then read-only Sarvam deterministic dir."""
    ans_sha = prod.sha(answer.encode("utf-8"))
    rub_sha = prod.digest(scheme)
    v_path = vercel_det_dir / f"{qid}.json"
    if v_path.is_file():
        try:
            rec = json.loads(v_path.read_bytes())
            b = rec.get("binding") or {}
            if b.get("answer_sha256") == ans_sha and b.get("rubric_sha256") == rub_sha:
                return rec, "vercel_det"
        except (OSError, ValueError):
            pass
    if sarvam_det_dir is not None:
        s_path = sarvam_det_dir / f"{qid}.json"
        if s_path.is_file():
            try:
                rec = json.loads(s_path.read_bytes())
                b = rec.get("binding") or {}
                if (b.get("answer_sha256") == ans_sha
                        and b.get("rubric_sha256") == rub_sha
                        and b.get("split") == split):
                    return rec, "reused_sarvam_det"
            except (OSError, ValueError):
                pass
    return None, None


def _has_compatible_vercel(qid, binding, dirs):
    for key in ("completed", "manual_review"):
        p = dirs[key] / f"{qid}.json"
        if p.is_file():
            try:
                rec = json.loads(p.read_bytes())
                if rec.get("binding") == binding:
                    return rec, key
            except (OSError, ValueError):
                pass
    return None, None


def _has_failure(qid, dirs):
    return any(dirs["failures"].glob(f"{qid}*.json")) if dirs["failures"].exists() else False


def inspect_local(answers_path, audit, split="main", model_slug="gemma4-26b",
                  base=None, sarvam_base=None, defer_failed=True):
    """Inspect local answers safely (concurrent-write tolerant) and partition work."""
    phase = "heldout" if split == "heldout" else "expanded"
    allowed_ids = audit.ids[phase]
    answers = sarvam.load_local_answers(answers_path)
    dirs = _dirs(split, model_slug=model_slug, base=base)
    s_root = sarvam.local_eval_root(split, model_slug=model_slug, base=sarvam_base)
    sarvam_det_dir = s_root / "deterministic"

    det_total = rub_total = 0
    det_ready = det_done = det_reused = 0
    rub_ready = rub_valid = rub_mr = rub_deferred = 0
    failed = blank = missing = 0
    det_pending = []
    rub_pending = []

    for qid in sorted(allowed_ids):
        scheme = audit.schemes[qid]
        question = audit.questions[qid]
        is_obj = bool(is_objective_question(question, scheme))
        if is_obj:
            det_total += 1
        else:
            rub_total += 1

        row = answers.get(qid)
        if row is None:
            missing += 1
            continue
        if row.get("status") != "success":
            failed += 1
            continue
        ans = row.get("answer") or ""
        if marker.is_blank_answer(ans):
            blank += 1
            continue

        if is_obj:
            det_ready += 1
            rec, src = _has_compatible_det(qid, ans, scheme, split,
                                           dirs["deterministic"], sarvam_det_dir)
            if rec is not None:
                det_done += 1
                if src == "reused_sarvam_det":
                    det_reused += 1
            else:
                det_pending.append((qid, row, _det_binding(qid, ans, scheme, split)))
        else:
            rub_ready += 1
            binding = _vercel_binding(qid, ans, scheme, split)
            rec, bucket = _has_compatible_vercel(qid, binding, dirs)
            if rec is not None:
                if bucket == "manual_review":
                    rub_mr += 1
                else:
                    rub_valid += 1
            elif defer_failed and _has_failure(qid, dirs):
                rub_deferred += 1
            else:
                rub_pending.append((qid, row, binding))

    return {
        "split": split,
        "provider": PROVIDER,
        "config_version": V3_CONFIG,
        "config_sha256": V3_CONFIG_SHA,
        "answers_path": str(answers_path),
        "out_root": str(dirs["root"]),
        "totals": {"questions": len(allowed_ids), "deterministic": det_total, "rubric": rub_total},
        "available": {
            "deterministic_success": det_ready,
            "rubric_success": rub_ready,
            "generation_failed": failed,
            "blank": blank,
            "not_generated_yet": missing,
        },
        "deterministic": {
            "done": det_done,
            "reused_existing": det_reused,
            "pending": len(det_pending),
        },
        "vercel_rubric": {
            "valid": rub_valid,
            "manual_review": rub_mr,
            "done": rub_valid + rub_mr,
            "deferred_failed": rub_deferred,
            "pending": len(rub_pending),
        },
        "_det_pending": det_pending,
        "_rub_pending": rub_pending,
    }


def grade_deterministic(answers_path, audit, split="main", model_slug="gemma4-26b",
                        base=None, sarvam_base=None):
    """Grade newly available objective answers deterministically at $0.00 cost."""
    info = inspect_local(answers_path, audit, split=split, model_slug=model_slug,
                         base=base, sarvam_base=sarvam_base)
    det_dir = Path(info["out_root"]) / "deterministic"
    det_dir.mkdir(parents=True, exist_ok=True)
    graded = valid = mr = 0
    for qid, row, binding in info["_det_pending"]:
        scheme = audit.schemes[qid]
        res = objective_decision(row["answer"], scheme)
        if res is None:
            status, awarded, reason = "manual_review", None, "deterministic_abstain"
            mr += 1
        else:
            awarded, reason = res
            status = "valid"
            valid += 1
        live.atomic(det_dir / f"{qid}.json", {
            "binding": binding,
            "origin": "provisional_local",
            "scoring_method": "deterministic",
            "status": status,
            "awarded_marks": awarded,
            "max_marks": scheme.get("marks", 0),
            "reason": reason,
        })
        graded += 1
    return {
        "split": split,
        "graded_this_run": graded,
        "valid": valid,
        "manual_review": mr,
        "reused_existing": info["deterministic"]["reused_existing"],
        "total_done": info["deterministic"]["done"] + graded,
        "out_dir": str(det_dir),
    }


def prepare_request(qid, ans, audit, model_id="gemma4:26b"):
    """Build the exact V3 source-span Vercel request body."""
    q = audit.questions[qid]
    scheme = audit.schemes[qid]
    cand = {"question_id": qid, "model_id": model_id, "answer": ans, "status": "success"}
    items = marker.build_items(scheme)
    base_prompt = marker.build_batch_judge_prompt(
        [dict(question=q, scheme=scheme, candidate=cand, items=items)],
        revised=True,
    )
    prompt_text = source_spans.prompt(base_prompt, ans)
    estimate = max(1, len(prompt_text) // 4)
    cap = next((c for c in prod.FRESH_OUTPUT_CAPS if estimate + c <= live.LIMITS["tpm"]), None)
    if cap is None:
        # Fallback for unusually long passages while staying within V3 caps.
        cap = prod.FRESH_OUTPUT_CAPS[0]
    body = gateway.payload_for({
        "messages": [{"role": "user", "content": prompt_text}],
        "max_tokens": cap,
    }, V3_CONFIG)
    return cand, items, body


def evaluate_response(qid, cand, items, body, response, audit, binding):
    """Validate a Vercel V3 source-span response using strict V7 checks."""
    q = audit.questions[qid]
    scheme = audit.schemes[qid]
    ans = cand["answer"]
    raw_before_resolve = response["choices"][0]["message"]["content"]
    resolved = source_spans.resolve(copy.deepcopy(response), ans, items)
    gateway.verify(resolved, body, config=V3_CONFIG)
    cost_nanodollars = gateway.usage_cost(resolved, body)
    raw_content = resolved["choices"][0]["message"]["content"]
    ev = marker.parse_batch_judge_response(
        raw_content, ["CASE_1"], {"CASE_1": items}, grouped_credit=True
    )["CASE_1"]
    for item in ev:
        quote = item.get("evidence")
        if quote and (not isinstance(quote, str) or not quote.strip() or quote not in ans):
            raise ValueError("unmatched evidence quote")

    g = marker._ai_base_result(q, scheme, cand, gateway.MODEL, False, PROVIDER)
    g["judge_prompt_version"] = PROMPT_VERSION
    g["returned_model_id"] = gateway.MODEL
    g = marker._apply_ai_evaluation(g, scheme, ev, resolved.get("usage", {}), grouped_credit=True)
    g.update(
        batch_case_id="CASE_1",
        batch_question_ids=[qid],
        raw_judge_response=raw_content,
        finish_reason="stop",
        source_span_version=source_spans.VERSION,
        source_span_raw_sha256=prod.sha(raw_before_resolve.encode("utf-8")),
        origin="provisional_local",
        config_version=V3_CONFIG,
        config_sha256=V3_CONFIG_SHA,
    )
    status = "manual_review" if g["review_status"] == "manual_review" else "valid"
    if status == "valid":
        live.verify_grouped_credit_response(g, scheme, ans)
    return status, g, cost_nanodollars, binding


def _is_local_ticket(ticket, entry):
    return (
        ticket.startswith("local/")
        or (isinstance(entry, dict) and entry.get("phase") in LOCAL_PHASES)
    )


def init_local_budget(budget_path=None):
    """Idempotently initialize the dedicated $1.00 local Gemma allocation.

    Never resets an existing allocation or grants another $1.00 on re-run.
    """
    from datetime import datetime, timezone
    target = LOCAL_BUDGET_PATH if budget_path is None else Path(budget_path)
    with _FileLock(str(target.with_name(target.name + ".lock")), timeout=0):
        if target.is_file():
            data = json.loads(target.read_bytes())
            if data.get("allocation_id") != LOCAL_ALLOCATION_ID:
                raise ValueError("unexpected local budget allocation_id")
            return data, False
        data = {
            "allocation_id": LOCAL_ALLOCATION_ID,
            "hard_cap_nanodollars": LOCAL_HARD_CAP_ND,
            "stop_at_nanodollars": LOCAL_STOP_AT_ND,
            "hard_cap_usd": LOCAL_HARD_CAP_ND / 1e9,
            "stop_at_usd": LOCAL_STOP_AT_ND / 1e9,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "phases": sorted(LOCAL_PHASES),
        }
        live.atomic(target, data)
        return data, True


def local_budget_totals(ledger):
    """Compute local spent & held nanodollars from the shared lifetime ledger (zero double-counting)."""
    spent = 0
    held = 0
    settled_count = 0
    total_tickets = 0
    for ticket, entry in ledger.items():
        if not _is_local_ticket(ticket, entry):
            continue
        total_tickets += 1
        st = entry.get("state")
        amt = entry.get("amount", 0)
        if st in gateway.SPENT_STATES:
            spent += amt
            if st == "settled":
                settled_count += 1
        elif st in ("reserved", gateway.UNCERTAIN_TERMINAL):
            held += amt
    return spent, held, settled_count, total_tickets


def local_budget_summary(local_budget_path=None, lifetime_budget_path=None):
    """Report dedicated local $1.00 allocation separately from global lifetime ledger."""
    alloc, _ = init_local_budget(local_budget_path)
    lt_path = gateway.BUDGET if lifetime_budget_path is None else Path(lifetime_budget_path)
    ledger = json.loads(lt_path.read_bytes()) if lt_path.exists() else {}
    spent, held, settled_n, total_n = local_budget_totals(ledger)
    cap_nd = int(alloc["hard_cap_nanodollars"])
    stop_nd = int(alloc["stop_at_nanodollars"])
    return {
        "allocation_id": alloc["allocation_id"],
        "local_spent_usd": round(spent / 1e9, 9),
        "local_reserved_usd": round(held / 1e9, 9),
        "local_remaining_to_cap_usd": round(max(0, cap_nd - spent - held) / 1e9, 9),
        "local_remaining_to_stop_usd": round(max(0, stop_nd - spent - held) / 1e9, 9),
        "local_hard_cap_usd": cap_nd / 1e9,
        "local_stop_at_usd": stop_nd / 1e9,
        "local_settled_count": settled_n,
        "local_total_tickets": total_n,
    }


def reserve_local_and_lifetime(base_ticket, amount_nd, local_budget_path=None,
                               lifetime_budget_path=None, **updates):
    """Atomically enforce BOTH local ($0.95/$1.00) and global ($4.25/$4.50) caps.

    Records the ticket once in the lifetime ledger (zero double-counting).
    """
    alloc, _ = init_local_budget(local_budget_path)
    cap_nd = int(alloc["hard_cap_nanodollars"])
    stop_nd = int(alloc["stop_at_nanodollars"])
    lt_path = gateway.BUDGET if lifetime_budget_path is None else Path(lifetime_budget_path)
    lock_path = str(lt_path.with_name(lt_path.name + ".lock"))

    with _FileLock(lock_path, timeout=0):
        ledger = json.loads(lt_path.read_bytes()) if lt_path.exists() else {}
        ticket, attempt = _next_vercel_ticket(ledger, base_ticket)
        # 1. Enforce dedicated local allocation ($0.95 stop / $1.00 hard cap).
        loc_spent, loc_held, _, _ = local_budget_totals(ledger)
        loc_projected = loc_spent + loc_held + amount_nd
        if loc_projected > cap_nd:
            raise ValueError(
                f"local Gemma hard budget cap reached: ${loc_projected/1e9:.6f} > ${cap_nd/1e9:.2f}"
            )
        if loc_projected > stop_nd:
            raise ValueError(
                f"local Gemma safety stop threshold reached: ${loc_projected/1e9:.6f} > ${stop_nd/1e9:.2f}"
            )
        # 2. Enforce existing global lifetime caps ($4.25 stop / $4.50 hard cap).
        gateway._reserve_unlocked(ledger, ticket, amount_nd)
        ledger[ticket].update(base_ticket=base_ticket, attempt=attempt,
                              allocation_id=alloc["allocation_id"], **updates)
        live.atomic(lt_path, ledger)
        return ticket, attempt, ledger


def _next_vercel_ticket(ledger, base_ticket):
    matching = [k for k in ledger if k == base_ticket or k.startswith(base_ticket + "#attempt-")]
    for k in matching:
        if ledger[k].get("state") == "settled":
            raise ValueError(f"case already settled in Vercel ledger: {base_ticket}")
    attempt = len(matching) + 1
    candidate = f"{base_ticket}#attempt-{attempt}"
    while candidate in ledger:
        attempt += 1
        candidate = f"{base_ticket}#attempt-{attempt}"
    return candidate, attempt


def _circuit_breaker_tripped(events):
    """Official Vercel rolling quality breaker (12/40 same cause, 24/60 overall)."""
    cause_sample = events[-gateway.CAUSE_WINDOW:]
    if len(cause_sample) == gateway.CAUSE_WINDOW:
        counts = Counter(e["cause"] for e in cause_sample if e.get("failed"))
        for cause, n in counts.items():
            if n >= gateway.CAUSE_LIMIT:
                return f"cause_breaker:{cause}:{n}/{gateway.CAUSE_WINDOW}"
    overall_sample = events[-gateway.OVERALL_WINDOW:]
    if len(overall_sample) == gateway.OVERALL_WINDOW:
        n_fail = sum(1 for e in overall_sample if e.get("failed"))
        if n_fail >= gateway.OVERALL_LIMIT:
            return f"overall_breaker:{n_fail}/{gateway.OVERALL_WINDOW}"
    return None


def recover_failures(audit, split="main", model_slug="gemma4-26b", base=None,
                     answers_path=None, budget_path=None):
    """Replay saved complete Vercel failure responses offline without API calls."""
    dirs = _dirs(split, model_slug=model_slug, base=base)
    ans_path = Path(answers_path) if answers_path else DEFAULT_ANSWERS[split]
    answers = sarvam.load_local_answers(ans_path) if ans_path.is_file() else {}
    target_budget = gateway.BUDGET if budget_path is None else Path(budget_path)
    recovered = []
    still_failed = []
    if not dirs["failures"].exists():
        return {"recovered_count": 0, "still_failed_count": 0, "recovered": [], "still_failed": []}

    for fpath in sorted(dirs["failures"].glob("*.json")):
        try:
            fobj = json.loads(fpath.read_bytes())
        except (OSError, ValueError) as exc:
            still_failed.append({"file": str(fpath), "reason": str(exc)})
            continue
        response = fobj.get("response")
        binding = fobj.get("binding") or {}
        qid = binding.get("question_id")
        if not isinstance(response, dict) or not qid or qid not in audit.schemes:
            still_failed.append({"file": str(fpath), "reason": "no_saved_response_or_unknown_qid"})
            continue
        existing, _ = _has_compatible_vercel(qid, binding, dirs)
        if existing is not None:
            continue
        row = answers.get(qid)
        if not row or row.get("status") != "success":
            still_failed.append({"file": str(fpath), "qid": qid, "reason": "missing_candidate"})
            continue
        ans = row["answer"]
        expected_binding = _vercel_binding(qid, ans, audit.schemes[qid], split)
        if binding != expected_binding:
            still_failed.append({"file": str(fpath), "qid": qid, "reason": "binding_mismatch"})
            continue
        cand, items, body = prepare_request(qid, ans, audit, row.get("model_id", "gemma4:26b"))
        try:
            status, g, cost_nd, _ = evaluate_response(qid, cand, items, body, response, audit, binding)
        except Exception as exc:
            still_failed.append({"file": str(fpath), "qid": qid, "reason": str(exc)[:150]})
            continue

        dest = dirs["manual_review"] if status == "manual_review" else dirs["completed"]
        live.atomic(dest / f"{qid}.json", {
            "binding": binding,
            "origin": "provisional_local",
            "scoring_method": "ai_judge",
            "status": status,
            "grade": g,
            "response": response,
            "cost_usd": cost_nd / 1e9,
            "recovered_from_failure": str(fpath),
        })
        base_ticket = f"local/{model_slug}/{V3_CONFIG}/{split}/{qid}"
        with _FileLock(str(target_budget.with_name(target_budget.name + ".lock")), timeout=0):
            ledger = json.loads(target_budget.read_bytes()) if target_budget.exists() else {}
            matched = next(
                (k for k, v in sorted(ledger.items())
                 if (k == base_ticket or k.startswith(base_ticket + "#attempt-"))
                 and v.get("state") == gateway.BILLED_FAILED),
                None,
            )
            if matched:
                ledger[matched].update(state="settled", amount=cost_nd, status=status, recovered_offline=True)
                ledger[matched].pop("error", None)
                live.atomic(target_budget, ledger)
        recovered.append({"qid": qid, "status": status, "cost_usd": cost_nd / 1e9})
    return {
        "recovered_count": len(recovered),
        "still_failed_count": len(still_failed),
        "recovered": recovered,
        "still_failed": still_failed,
    }


def progress_report(answers_path, audit, split="main", model_slug="gemma4-26b",
                    base=None, sarvam_base=None):
    info = inspect_local(answers_path, audit, split=split, model_slug=model_slug,
                         base=base, sarvam_base=sarvam_base)
    dirs = _dirs(split, model_slug=model_slug, base=base)
    latencies = []
    cost_usd = 0.0
    for key in ("completed", "manual_review"):
        d = dirs[key]
        if not d.exists():
            continue
        for p in d.glob("*.json"):
            try:
                r = json.loads(p.read_bytes())
                lat = r.get("latency_s")
                if isinstance(lat, (int, float)) and math.isfinite(lat) and lat >= 0:
                    latencies.append(float(lat))
                c = r.get("cost_usd")
                if isinstance(c, (int, float)) and math.isfinite(c):
                    cost_usd += float(c)
            except (OSError, ValueError):
                pass
    mean_lat = sum(latencies) / len(latencies) if latencies else None
    eta_min = round((info["vercel_rubric"]["pending"] * mean_lat) / 60.0, 1) if mean_lat else None
    return {
        "split": split,
        "provider": PROVIDER,
        "config_version": V3_CONFIG,
        "totals": info["totals"],
        "available": info["available"],
        "deterministic": info["deterministic"],
        "vercel_rubric": {
            **info["vercel_rubric"],
            "cost_usd": round(cost_usd, 6),
            "latency_mean_s": round(mean_lat, 2) if mean_lat else None,
            "eta_min_for_available_pending": eta_min,
        },
        "local_budget": local_budget_summary(),
        "vercel_lifetime_budget": gateway.progress(),
    }


def _extract_eval_evidence(grade):
    raw_str = grade.get("raw_judge_response")
    if isinstance(raw_str, str) and raw_str.strip():
        try:
            parsed = json.loads(raw_str)
            if isinstance(parsed, dict):
                if isinstance(parsed.get("results"), list) and parsed["results"]:
                    return parsed["results"][0].get("evaluations") or []
                if isinstance(parsed.get("evaluations"), list):
                    return parsed["evaluations"]
        except ValueError:
            pass
    return []


def compare_sarvam_vs_vercel(answers_path, audit, split="main", model_slug="gemma4-26b",
                               vercel_base=None, sarvam_base=None):
    """Offline provider comparison on identical local Gemma answers & schemes."""
    answers = sarvam.load_local_answers(answers_path)
    v_dirs = _dirs(split, model_slug=model_slug, base=vercel_base)
    s_root = sarvam.local_eval_root(split, model_slug=model_slug, base=sarvam_base)

    v_rows = {}
    for key in ("completed", "manual_review"):
        d = v_dirs[key]
        if d.exists():
            for p in d.glob("*.json"):
                try:
                    v_rows[p.stem] = json.loads(p.read_bytes())
                except (OSError, ValueError):
                    pass
    s_rows = {}
    if (s_root / "completed").exists():
        for p in (s_root / "completed").glob("*.json"):
            try:
                s_rows[p.stem] = json.loads(p.read_bytes())
            except (OSError, ValueError):
                pass

    common = sorted(set(v_rows) & set(s_rows))
    exact = within_one = 0
    abs_errors = []
    comparable_n = 0
    s_ev_ok = s_ev_tot = v_ev_ok = v_ev_tot = 0
    s_lat, v_lat = [], []
    s_cost_inr = v_cost_usd = 0.0
    s_mr = v_mr = 0

    for qid in common:
        vr, sr = v_rows[qid], s_rows[qid]
        if vr["binding"]["answer_sha256"] != sr["binding"]["answer_sha256"]:
            continue
        ans = (answers.get(qid) or {}).get("answer", "")
        vg, sg = vr.get("grade") or {}, sr.get("grade") or {}
        if vr.get("status") == "manual_review":
            v_mr += 1
        if sr.get("status") == "manual_review":
            s_mr += 1
        vm, sm = vg.get("awarded_marks"), sg.get("awarded_marks")
        if vm is not None and sm is not None:
            comparable_n += 1
            err = abs(float(vm) - float(sm))
            abs_errors.append(err)
            if err == 0.0:
                exact += 1
            if err <= 1.0:
                within_one += 1
        for item in _extract_eval_evidence(sg):
            q = item.get("evidence")
            if q:
                s_ev_tot += 1
                if isinstance(q, str) and q.strip() and (not ans or q in ans):
                    s_ev_ok += 1
        for item in _extract_eval_evidence(vg):
            q = item.get("evidence")
            if q:
                v_ev_tot += 1
                if isinstance(q, str) and q.strip() and (not ans or q in ans):
                    v_ev_ok += 1
        if isinstance(sr.get("latency_s"), (int, float)):
            s_lat.append(float(sr["latency_s"]))
        if isinstance(vr.get("latency_s"), (int, float)):
            v_lat.append(float(vr["latency_s"]))
        if isinstance(sr.get("cost_ninr_excl_gst"), int):
            s_cost_inr += sr["cost_ninr_excl_gst"] / 1e9
        if isinstance(vr.get("cost_usd"), (int, float)):
            v_cost_usd += float(vr["cost_usd"])

    def _p95(vals):
        if not vals:
            return None
        s = sorted(vals)
        return round(s[max(0, int(math.ceil(0.95 * len(s))) - 1)], 3)

    s_fail_n = len(list((s_root / "failures").glob("*.json"))) if (s_root / "failures").exists() else 0
    v_fail_n = len(list(v_dirs["failures"].glob("*.json"))) if v_dirs["failures"].exists() else 0
    n_common = len(common)
    return {
        "split": split,
        "sarvam_total_completed": len(s_rows),
        "vercel_total_completed": len(v_rows),
        "common_count": n_common,
        "comparable_marks_count": comparable_n,
        "exact_mark_agreement": round(exact / comparable_n, 4) if comparable_n else None,
        "within_one_mark_agreement": round(within_one / comparable_n, 4) if comparable_n else None,
        "mae": round(sum(abs_errors) / comparable_n, 4) if comparable_n else None,
        "sarvam_evidence_validity": round(s_ev_ok / s_ev_tot, 4) if s_ev_tot else None,
        "vercel_evidence_validity": round(v_ev_ok / v_ev_tot, 4) if v_ev_tot else None,
        "sarvam_manual_review_rate": round(s_mr / n_common, 4) if n_common else None,
        "vercel_manual_review_rate": round(v_mr / n_common, 4) if n_common else None,
        "sarvam_rejection_rate": round(s_fail_n / max(1, len(s_rows) + s_fail_n), 4),
        "vercel_rejection_rate": round(v_fail_n / max(1, len(v_rows) + v_fail_n), 4),
        "sarvam_latency_mean_s": round(sum(s_lat) / len(s_lat), 3) if s_lat else None,
        "sarvam_latency_p95_s": _p95(s_lat),
        "vercel_latency_mean_s": round(sum(v_lat) / len(v_lat), 3) if v_lat else None,
        "vercel_latency_p95_s": _p95(v_lat),
        "sarvam_cost_per_eval_inr_excl_gst": round(s_cost_inr / n_common, 6) if n_common else None,
        "vercel_cost_per_eval_usd": round(v_cost_usd / n_common, 6) if n_common else None,
    }


def resolve_local_or(split="main", model_slug="gemma4-26b", base=None):
    """Resolve `both_attempted` manual_review grades offline using official max(a, b) policy.

    Preserves all original manual_review/*.json files intact and writes resolved
    records to `or_resolved/<qid>.json`.
    """
    import ea465_or_resolution as orr

    dirs = _dirs(split, model_slug=model_slug, base=base)
    mr_dir = dirs["manual_review"]
    or_dir = dirs["or_resolved"]
    or_dir.mkdir(parents=True, exist_ok=True)
    resolved_n = already_n = skipped_n = 0
    if not mr_dir.exists():
        return {"split": split, "resolved_this_run": 0, "already_resolved": 0, "remaining_manual_review": 0}

    for p in sorted(mr_dir.glob("*.json")):
        qid = p.stem
        try:
            rec = json.loads(p.read_bytes())
        except (OSError, ValueError):
            skipped_n += 1
            continue
        binding = rec.get("binding") or {}
        out_path = or_dir / f"{qid}.json"
        if out_path.is_file():
            try:
                ex = json.loads(out_path.read_bytes())
                if ex.get("binding") == binding:
                    already_n += 1
                    continue
            except (OSError, ValueError):
                pass
        g = rec.get("grade") or {}
        ok, marks, reason = orr.resolve_or_max_from_grade(g)
        if not ok or marks is None:
            skipped_n += 1
            continue
        live.atomic(out_path, {
            "binding": binding,
            "origin": "provisional_local",
            "scoring_method": "ai_judge_or_max_ab",
            "status": "valid",
            "awarded_marks": float(marks),
            "max_marks": float(g["max_marks"]),
            "resolution_reason": reason,
            "source_manual_review": str(p),
        })
        resolved_n += 1

    return {
        "split": split,
        "resolved_this_run": resolved_n,
        "already_resolved": already_n,
        "remaining_manual_review": skipped_n,
        "out_dir": str(or_dir),
    }


def _load_local_valid_scores(audit, split="main", model_slug="gemma4-26b",
                             vercel_base=None, sarvam_base=None):
    """Load valid local Gemma 4 26B scores (deterministic + Vercel V3 rubric + OR-resolved)."""
    dirs = _dirs(split, model_slug=model_slug, base=vercel_base)
    s_det = sarvam.local_eval_root(split, model_slug=model_slug, base=sarvam_base) / "deterministic"
    scores = {}
    for d, mode in (
        (s_det, "det"),
        (dirs["deterministic"], "det"),
        (dirs["completed"], "rubric"),
        (dirs["or_resolved"], "or"),
    ):
        if not d.exists():
            continue
        for p in d.glob("*.json"):
            qid = p.stem
            if qid not in audit.schemes:
                continue
            try:
                r = json.loads(p.read_bytes())
                if r.get("status") != "valid":
                    continue
                marks = r.get("awarded_marks") if mode in ("det", "or") else (r.get("grade") or {}).get("awarded_marks")
                if marks is not None:
                    scores[qid] = (float(marks), float(audit.schemes[qid]["marks"]), mode)
            except (OSError, ValueError):
                pass
    return scores


def _load_api_valid_scores(audit, models=("gemma-4-26b", "meta-muse-ember", "gemini-3.5-flash-lite"),
                           split="main"):
    """Fast read-only loader for official API valid grades (V3 + V2 + V7 deterministic)."""
    import ea465_candidates as cand
    phase = "heldout" if split == "heldout" else "expanded"
    allowed = audit.ids[phase]
    by_model = {m: {} for m in models}

    # 1. V7 deterministic valid grades from candidate ledger + ea465_objective.
    ledger_path = cand.ROOT / live.PIN / split / "ledger.jsonl"
    if ledger_path.is_file():
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            m, qid = row.get("model"), row.get("question_id")
            if m in by_model and qid in allowed and row.get("status") == "valid":
                marks = row.get("awarded_marks")
                if marks is not None:
                    by_model[m][qid] = (float(marks), float(audit.schemes[qid]["marks"]),
                                        row.get("scoring_method", "deterministic"))

    # 2. V3 & V2 Vercel completed valid grades.
    v_root = live.LIVE / "vercel"
    if v_root.exists():
        for cfg_name in ("boundless_reasoning_low_v2_grouped_v2", "boundless_reasoning_low_v3_spans_v1"):
            cfg_dir = v_root / cfg_name
            if not cfg_dir.exists():
                continue
            for m in models:
                for p in cfg_dir.rglob(f"{split}/completed/{m}__*.json"):
                    qid = p.stem.split("__", 1)[1]
                    if qid not in allowed:
                        continue
                    try:
                        r = json.loads(p.read_bytes())
                        if r.get("status") != "valid":
                            continue
                        marks = (r.get("grade") or {}).get("awarded_marks")
                        if marks is not None:
                            by_model[m][qid] = (float(marks), float(audit.schemes[qid]["marks"]), "rubric")
                    except (OSError, ValueError):
                        pass
    return by_model


def compare_local_vs_api_models(audit, split="main",
                                models=("gemma-4-26b", "meta-muse-ember", "gemini-3.5-flash-lite"),
                                model_slug="gemma4-26b", vercel_base=None, sarvam_base=None):
    """Compare Local gemma4:26b against API models on common valid question sets."""
    local_scores = _load_local_valid_scores(audit, split=split, model_slug=model_slug,
                                            vercel_base=vercel_base, sarvam_base=sarvam_base)
    api_scores = _load_api_valid_scores(audit, models=models, split=split)

    def _agg(qids, score_map):
        earned = sum(score_map[q][0] for q in qids)
        possible = sum(score_map[q][1] for q in qids)
        by_subj = {}
        for q in qids:
            subj = audit.questions[q].get("subject", "unknown")
            b = by_subj.setdefault(subj, {"n": 0, "earned": 0.0, "possible": 0.0})
            b["n"] += 1
            b["earned"] += score_map[q][0]
            b["possible"] += score_map[q][1]
        for b in by_subj.values():
            b["pct"] = round(100.0 * b["earned"] / b["possible"], 2) if b["possible"] else None
        return {
            "n": len(qids),
            "earned": round(earned, 2),
            "possible": round(possible, 2),
            "pct": round(100.0 * earned / possible, 2) if possible else None,
            "by_subject": by_subj,
        }

    # Strict common set across Local + all requested API models.
    common_all = set(local_scores)
    for m in models:
        common_all &= set(api_scores[m])
    common_all_sorted = sorted(common_all)

    strict_table = {"local-gemma4-26b": _agg(common_all_sorted, local_scores)}
    for m in models:
        strict_table[m] = _agg(common_all_sorted, api_scores[m])

    # Pairwise head-to-head vs each API model.
    pairwise = {}
    for m in models:
        pair_q = sorted(set(local_scores) & set(api_scores[m]))
        pairwise[m] = {
            "common_n": len(pair_q),
            "local_gemma4_26b": _agg(pair_q, local_scores),
            "api_model": _agg(pair_q, api_scores[m]),
        }

    return {
        "split": split,
        "valid_counts": {"local-gemma4-26b": len(local_scores),
                         **{m: len(api_scores[m]) for m in models}},
        "strict_common_all_n": len(common_all_sorted),
        "strict_common_all": strict_table,
        "pairwise": pairwise,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Vercel GLM 5.3 Flash V3 local Gemma evaluator")
    parser.add_argument(
        "action",
        choices=("init-budget", "status", "deterministic", "eval", "progress",
                 "recover", "resolve-or", "compare-sarvam", "compare-models"),
    )
    parser.add_argument("--split", choices=("main", "heldout"), default="main")
    parser.add_argument("--answers", help="Path to local Gemma answers.jsonl")
    parser.add_argument("--model-slug", default="gemma4-26b")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--retry-failed", action="store_true")
    args = parser.parse_args(argv)

    if args.action == "init-budget":
        alloc, created = init_local_budget()
        print(json.dumps({
            "created": created,
            "budget_file": str(LOCAL_BUDGET_PATH),
            "allocation": alloc,
            "local_budget": local_budget_summary(),
            "vercel_lifetime_budget": gateway.progress(),
        }, indent=2))
        return 0

    release = live.Release()
    ans_path = Path(args.answers) if args.answers else DEFAULT_ANSWERS[args.split]

    if args.action == "status":
        info = inspect_local(ans_path, release.audit, split=args.split, model_slug=args.model_slug)
        info.pop("_det_pending", None)
        info.pop("_rub_pending", None)
        info["local_budget"] = local_budget_summary()
        info["vercel_lifetime_budget"] = gateway.progress()
        print(json.dumps(info, indent=2))
        return 0

    if args.action == "deterministic":
        print(json.dumps(grade_deterministic(ans_path, release.audit, split=args.split, model_slug=args.model_slug), indent=2))
        return 0

    if args.action == "progress":
        print(json.dumps(progress_report(ans_path, release.audit, split=args.split, model_slug=args.model_slug), indent=2))
        return 0

    if args.action == "recover":
        print(json.dumps(recover_failures(release.audit, split=args.split, model_slug=args.model_slug, answers_path=ans_path), indent=2))
        return 0

    if args.action == "resolve-or":
        print(json.dumps(resolve_local_or(split=args.split, model_slug=args.model_slug), indent=2))
        return 0

    if args.action == "compare-sarvam":
        print(json.dumps(compare_sarvam_vs_vercel(ans_path, release.audit, split=args.split, model_slug=args.model_slug), indent=2))
        return 0

    if args.action == "compare-models":
        print(json.dumps(compare_local_vs_api_models(release.audit, split=args.split, model_slug=args.model_slug), indent=2))
        return 0

    # action == "eval"
    det_res = grade_deterministic(ans_path, release.audit, split=args.split, model_slug=args.model_slug)
    print("deterministic:", json.dumps(det_res), flush=True)
    if not args.live:
        parser.error("Live Vercel evaluation requires --live (explicit approval required)")
    key = os.environ.get("VERCEL_AI_GATEWAY_API_KEY") or os.environ.get("AI_GATEWAY_API_KEY")
    if not key:
        parser.error("VERCEL_AI_GATEWAY_API_KEY (or AI_GATEWAY_API_KEY) is required")

    info = inspect_local(ans_path, release.audit, split=args.split, model_slug=args.model_slug,
                         defer_failed=not args.retry_failed)
    dirs = _dirs(args.split, model_slug=args.model_slug)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    pending_rub = info["_rub_pending"][:args.limit] if args.limit > 0 else info["_rub_pending"]

    events = []
    with _FileLock(dirs["root"] / "writer.lock", timeout=0):
        done_n = 0
        for qid, row, binding in pending_rub:
            cand, items, body = prepare_request(qid, row["answer"], release.audit, row.get("model_id", "gemma4:26b"))
            est_nd = gateway.reserve_cost(body)
            base_ticket = f"local/{args.model_slug}/{V3_CONFIG}/{args.split}/{qid}"
            ticket, attempt, _ = reserve_local_and_lifetime(
                base_ticket, est_nd,
                phase=f"local_{args.split}", name=qid,
                request=prod.digest(body),
            )
            inflight_file = dirs["inflight"] / f"{qid}.json"
            live.atomic(inflight_file, binding)
            t0 = time.monotonic()
            try:
                response = gateway.send(body, key)
            except KeyboardInterrupt:
                gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL,
                                      error="KeyboardInterrupt during HTTP request")
                print("Interrupted safely; reservation held:", qid, flush=True)
                return 130
            except ValueError as exc:
                msg = str(exc)
                if "HTTP 401" in msg or "HTTP 403" in msg:
                    gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, error=msg[:150])
                    live.atomic(dirs["failures"] / f"{qid}.attempt{attempt}.json",
                                {"binding": binding, "attempt": attempt, "reason": msg[:150]})
                    inflight_file.unlink(missing_ok=True)
                    print("Stopped on permanent auth error:", qid, msg, flush=True)
                    return 2
                gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, error=msg[:150])
                live.atomic(dirs["failures"] / f"{qid}.attempt{attempt}.json",
                            {"binding": binding, "attempt": attempt, "reason": msg[:150]})
                inflight_file.unlink(missing_ok=True)
                events.append({"failed": True, "cause": msg[:60]})
                tripped = _circuit_breaker_tripped(events)
                if tripped:
                    print("Circuit breaker tripped:", tripped, flush=True)
                    return 2
                continue
            except Exception as exc:
                gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, error=str(exc)[:150])
                live.atomic(dirs["failures"] / f"{qid}.attempt{attempt}.json",
                            {"binding": binding, "attempt": attempt, "reason": str(exc)[:150]})
                print("Stopped on transport error (reservation held):", qid, str(exc), flush=True)
                return 2

            latency_s = round(time.monotonic() - t0, 3)
            try:
                status, g, cost_nd, _ = evaluate_response(qid, cand, items, body, response,
                                                          release.audit, binding)
            except Exception as exc:
                reason = gateway.safe_reason(exc)
                billed_nd = est_nd
                try:
                    billed_nd = gateway.usage_cost(response, body)
                except ValueError:
                    pass
                gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=billed_nd, error=reason)
                live.atomic(dirs["failures"] / f"{qid}.attempt{attempt}.json",
                            {"binding": binding, "attempt": attempt, "reason": reason, "response": response})
                inflight_file.unlink(missing_ok=True)
                events.append({"failed": True, "cause": reason})
                print("Rejected:", qid, reason, flush=True)
                tripped = _circuit_breaker_tripped(events)
                if tripped:
                    print("Circuit breaker tripped:", tripped, flush=True)
                    return 2
                continue

            gateway.update_ledger(ticket, state="settled", amount=cost_nd, status=status)
            dest = dirs["manual_review"] if status == "manual_review" else dirs["completed"]
            live.atomic(dest / f"{qid}.json", {
                "binding": binding,
                "origin": "provisional_local",
                "scoring_method": "ai_judge",
                "status": status,
                "grade": g,
                "response": response,
                "latency_s": latency_s,
                "cost_usd": cost_nd / 1e9,
            })
            inflight_file.unlink(missing_ok=True)
            events.append({"failed": False})
            done_n += 1
            print(f"vercel-{args.split} {done_n}/{len(pending_rub)} {qid} {status} "
                  f"${cost_nd/1e9:.6f} {latency_s:.2f}s", flush=True)

    print(json.dumps(progress_report(ans_path, release.audit, split=args.split, model_slug=args.model_slug), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
