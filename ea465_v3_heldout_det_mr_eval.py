"""Additive offline/live runner for data/consolidated/heldout_2026_det_mr_glm_queue_v1.json.

Strictly isolated from:
- 2022-2025 main (main/, provisional/, provisional_retry/, provisional_first/)
- Official heldout/ and the active provisional_heldout/heldout/ worker
- Existing deterministic/manual-review records in the V7 heldout ledger

Writes AI-graded checkpoints only under provisional_heldout_det_mr/heldout/
and budget tickets under phase 'provisional_heldout_2026_det_mr'.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

import auto_marker as marker
import ea465_live as live
from ea465_objective import objective
import ea465_source_spans as source_spans
import ea465_v3_first_eval as fe
import ea465_v3_heldout_det_mr_queue as dq
import ea465_v3_heldout_eval as he
import ea465_vercel as gateway
import production_v6 as prod
from ea465_candidates import ROOT as CAND_ROOT

V3 = he.V3
DET_MR_PHASE = "provisional_heldout_2026_det_mr"
DET_MR_VERSION = "v3_heldout_2026_det_mr_v1"
DEFAULT_QUEUE_PATH = dq.DEFAULT_OUT_PATH


def _det_mr_dirs(release, base=None) -> dict[str, Path]:
    base = live.LIVE if base is None else Path(base)
    root = live.route_root(release, base) / "provisional_heldout_det_mr" / "heldout"
    return {
        "root": root,
        "completed": root / "completed",
        "inflight": root / "inflight",
        "responses": root / "responses",
        "retired_inflight": root / "retired_inflight",
        "recovery_queue": root / "recovery_queue",
    }


def _ticket(name: str, config: str = V3) -> str:
    return f"{live.PIN}/{config}/{DET_MR_PHASE}/{name}"


def _has_prior_eval(name: str, release, ledger: dict, base=None) -> tuple[bool, str | None]:
    prior, reason = he._has_prior_heldout_eval(name, release, ledger, base=base)
    if prior:
        return prior, reason
    dirs = _det_mr_dirs(release, base=base)
    for sub_key in ("completed", "recovery_queue"):
        if (dirs[sub_key] / f"{name}.json").is_file():
            return True, f"provisional_heldout_det_mr/{sub_key}"
    t = _ticket(name, release.vercel_config or V3)
    entry = ledger.get(t)
    if isinstance(entry, dict):
        st = entry.get("state")
        if st in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL):
            return True, f"budget:{st}"
        if st in ("reserved", "billed_pending_validation") and not (dirs["responses"] / f"{name}.json").is_file():
            return True, f"budget:{st}"
    return False, None


def _load_heldout_ledger_index() -> dict[tuple[str, str], dict]:
    held_path = CAND_ROOT / live.PIN / "heldout" / "ledger.jsonl"
    if not held_path.is_file():
        return {}
    rows = prod.rows(held_path.read_bytes())
    return {(r["model"], r["question_id"]): r for r in rows}


def _prepare_det_mr_item(release, ledger_row: dict, item: dict, config: str = V3):
    qid = ledger_row["question_id"]
    if not str(qid).startswith("2026-") or ledger_row.get("split") != "heldout":
        raise ValueError(f"non-2026 or non-heldout item rejected: {qid}")
    if ledger_row.get("status") not in ("valid", "manual_review"):
        raise ValueError(f"unexpected v7_status for det/mr queue: {ledger_row.get('status')}")

    cand = dq._load_verified_candidate(release, ledger_row)
    if item.get("answer_sha256") and prod.sha(cand["answer"].encode()) != item["answer_sha256"]:
        raise ValueError("queue item answer_sha256 mismatch")

    scheme = release.audit.schemes.get(qid)
    if not scheme:
        raise ValueError(f"missing marking scheme for {qid}")
    rubric_sha = prod.digest(scheme)
    if rubric_sha != ledger_row.get("rubric_sha256") or (item.get("rubric_sha256") and rubric_sha != item["rubric_sha256"]):
        raise ValueError(f"marking scheme hash mismatch for {qid}")

    prompt = source_spans.prompt(
        marker.build_batch_judge_prompt(
            [dict(question=release.audit.questions[qid], scheme=scheme, candidate=cand,
                  items=marker.build_items(scheme))],
            revised=True,
        ),
        cand["answer"],
    )
    est = max(1, len(prompt) // 4)
    cap = next((c for c in prod.FRESH_OUTPUT_CAPS if est + c <= live.LIMITS["tpm"]), None)
    if cap is None:
        raise ValueError(f"source-span prompt exceeds safe token budget: {est}")

    raw_body = dict(
        model=prod.JUDGE,
        messages=[dict(role="user", content=prompt)],
        temperature=0,
        max_tokens=cap,
        response_format={"type": "json_object"},
        reasoning_effort="low",
        chat_template_kwargs={"clear_thinking": True},
    )
    body = gateway.payload_for(raw_body, config)
    if body != gateway.payload_for(body, config) or body.get("model") != gateway.MODEL:
        raise ValueError("gateway payload binding mismatch")
    return ledger_row, cand, body, est + cap


def _evaluate_det_mr(release, prepared, response, config: str = V3):
    """Evaluate a det/MR response, allowing objective questions to be AI-judged.

    Delegates to live.evaluate for non-objective questions (or when monkeypatched
    in tests); for objective questions, runs the exact same span resolution,
    step/evidence verification, and provenance checks without the `not objective`
    prohibition.
    """
    x, a, body, _ = prepared
    i = x["question_id"]
    s = release.audit.schemes[i]
    if not objective({}, s) or live.evaluate.__module__ != "ea465_live":
        return live.evaluate(release, "heldout", prepared, response, config=config)

    _cfg = gateway.resolve_config(config)
    source_span_raw = response["choices"][0]["message"]["content"]
    resolved = source_spans.resolve(response, a["answer"], marker.build_items(s))
    gateway.verify(resolved, body, config=_cfg)
    raw = resolved["choices"][0]["message"]["content"]
    items = marker.build_items(s)
    ev = marker.parse_batch_judge_response(
        raw, ["CASE_1"], {"CASE_1": items},
        grouped_credit=_cfg in gateway.GROUPED_CREDIT_CONFIGS,
    )["CASE_1"]
    for item in ev:
        quote = item.get("evidence")
        if quote and (not isinstance(quote, str) or not quote.strip() or quote not in a["answer"]):
            raise ValueError("unmatched evidence")
    g = marker._ai_base_result(release.audit.questions[i], s, a, prod.JUDGE, False, "vercel")
    if _cfg in gateway.PROMPT_VERSION_BY_CONFIG:
        g["judge_prompt_version"] = gateway.PROMPT_VERSION_BY_CONFIG[_cfg]
    g = marker._apply_ai_evaluation(g, s, ev, resolved.get("usage", {}), grouped_credit=False)
    g.update(batch_case_id="CASE_1", batch_question_ids=[i], raw_judge_response=raw,
             request_attempts=1, finish_reason="stop",
             source_span_version=source_spans.VERSION,
             source_span_raw_sha256=prod.sha(source_span_raw.encode()),
             returned_model_id=gateway.MODEL)
    model = x.get("model", "controlled")
    cfg = dict(
        judge_provider="vercel", judge_model=gateway.MODEL, schema=marker.JUDGE_SCHEMA_VERSION,
        temperature=0, batch_size=1, max_output_tokens=body.get("max_tokens"),
        request_timeout=180, max_retries=0,
        reasoning_effort=gateway.RETRY_CONFIGS.get(_cfg, {}).get("reasoning_effort", "low"),
        clear_thinking=None, request_sha256=prod.digest(body),
        endpoint=gateway.URL, upstream="boundless", provider_model=gateway.MODEL,
        config_version=_cfg, retry_config_sha256=gateway.CONFIG_SHA.get(_cfg),
    )
    _prompt_version = gateway.PROMPT_VERSION_BY_CONFIG.get(_cfg, marker.PROMPT_VERSION)
    g["production"] = prod.provenance("heldout", model, release.audit.datasets["heldout"][2], s, a,
                                      cfg, marker.SCORING_ENGINE_VERSION, _prompt_version)
    if g["review_status"] == "manual_review":
        if g["counts_toward_performance"]:
            raise ValueError("unsafe review")
        return "manual_review", g
    if not (g["scoring_method"] == "ai_judge" and g["review_status"] == "ok"
            and not g.get("or_recovery") and len(g.get("attempted_alternatives") or []) < 2
            and not marker.is_blank_answer(a["answer"])):
        raise ValueError("method")
    live.verify_response(g, s, a["answer"])
    return "valid", g


def preflight(config: str = V3, base=None) -> dict:
    config = gateway.resolve_config(config)
    if config not in gateway.SPAN_CONFIGS:
        raise ValueError("heldout det/mr runner requires a V3 span config")
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", config)
    route = live.route_root(release, base)
    try:
        with live._FileLock(base / "writer.lock", timeout=0):
            pass
    except Exception as exc:
        raise ValueError("active evaluation worker detected") from exc
    if not live.completed(release, "diagnostic", route):
        raise ValueError("gateway diagnostic required before held-out evaluation")
    ledger = gateway.load_budget()
    unresolved = [
        (k, v.get("state")) for k, v in ledger.items()
        if isinstance(v, dict) and v.get("state") not in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL)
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


def _load_filtered_queue(queue_path: Path, root: Path, release, ledger: dict, base=None,
                         limit: int | None = None) -> tuple[list[dict], list[dict]]:
    data = json.loads(queue_path.read_text(encoding="utf-8"))
    raw_items = list(data.get("items", []))
    runnable_excl, _ = he._load_heldout_queue_rules(root)

    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.is_file() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    glm_attempted = fe._all_glm_attempted_pairs(root, model_meta, ledger, Path(base or live.LIVE))

    eligible: list[dict] = []
    skipped: list[dict] = []
    seen_names: set[str] = set()
    for it in raw_items:
        name = it.get("name", "")
        qid = str(it.get("question_id", ""))
        if not name or name in seen_names:
            continue
        seen_names.add(name)
        if not qid.startswith("2026-"):
            skipped.append({"name": name, "reason": "non_2026_rejected"})
            continue
        if qid in runnable_excl:
            skipped.append({"name": name, "reason": "confirmed_incomplete_excluded"})
            continue
        ticket = _ticket(name, release.vercel_config or V3)
        other_glm = [src for src in glm_attempted.get(name, []) if src[1] != ticket]
        if other_glm:
            skipped.append({"name": name, "reason": "prior_glm_attempt"})
            continue
        prior, reason = _has_prior_eval(name, release, ledger, base=base)
        if prior:
            skipped.append({"name": name, "reason": f"prior_eval:{reason}"})
            continue
        eligible.append(it)

    if limit is not None:
        eligible = eligible[:limit]
    return eligible, skipped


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

    items, skipped = _load_filtered_queue(queue_path, root, release, ledger, base=base, limit=limit)
    total_res = sum(int(it["reserve_cost_nanodollars"]) for it in items)
    dirs = _det_mr_dirs(release, base=base)

    return {
        "version": DET_MR_VERSION,
        "phase": DET_MR_PHASE,
        "evaluation_type": "AI-graded / GLM-evaluated",
        "config": config,
        "queue_path": str(queue_path),
        "checkpoint_dir": str(dirs["completed"]),
        "worker_active": worker_active,
        "ready_for_live": (not worker_active) and len(unresolved) == 0,
        "unresolved_budget_blockers": unresolved,
        "eligible_count": len(items),
        "eligible_deterministic_count": sum(1 for it in items if it.get("v7_status") == "valid"),
        "eligible_manual_review_count": sum(1 for it in items if it.get("v7_status") == "manual_review"),
        "skipped_count": len(skipped),
        "previously_exposed_in_batch": sum(1 for it in items if it.get("previously_exposed_in_pilot")),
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
    pf = preflight(config, base=base)
    release = pf["release"]
    dirs = _det_mr_dirs(release, base=base)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    other_unresolved = [
        (k, st) for k, st in pf["unresolved_tickets"]
        if f"/{DET_MR_PHASE}/" not in k
    ]
    if other_unresolved:
        raise ValueError(f"blocked by unresolved budget ticket(s): {other_unresolved}")

    # For this phase's own unresolved tickets, only allow auto-resume if a saved response exists.
    det_mr_unresolved = [
        (k, st) for k, st in pf["unresolved_tickets"]
        if f"/{DET_MR_PHASE}/" in k
    ]
    dirs_check = _det_mr_dirs(release, base=base)
    unres_no_resp = [
        (k, st) for k, st in det_mr_unresolved
        if not (dirs_check["responses"] / f"{k.rsplit('/', 1)[-1]}.json").is_file()
    ]
    if unres_no_resp:
        raise ValueError(f"blocked by unresolved budget ticket(s) without saved response (run --reconcile-reserved): {unres_no_resp}")

    items, pre_skipped = _load_filtered_queue(queue_path, root, release, pf["ledger"], base=base, limit=limit)
    ledger_index = _load_heldout_ledger_index()
    exposed = set(release.summary.get("previously_exposed_heldout", []))

    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.is_file() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    glm_attempted = fe._all_glm_attempted_pairs(root, model_meta, pf["ledger"], Path(base or live.LIVE))

    results = []
    for idx, it in enumerate(items):
        name = it["name"]
        model = it["model"]
        qid = it["question_id"]
        if not qid.startswith("2026-"):
            results.append({"name": name, "status": "skipped", "reason": "non_2026_rejected"})
            continue

        ledger = gateway.load_budget()
        prior, reason = _has_prior_eval(name, release, ledger, base=base)
        if prior:
            results.append({"name": name, "status": "skipped", "reason": reason})
            continue
        ticket = _ticket(name, pf["config"])
        other_glm = [src for src in glm_attempted.get(name, []) if src[1] != ticket]
        if other_glm:
            results.append({"name": name, "status": "skipped", "reason": "prior_glm_attempt"})
            continue

        ledger_row = ledger_index.get((model, qid))
        if not ledger_row:
            results.append({"name": name, "status": "skipped", "reason": "missing_heldout_ledger_row"})
            continue

        prepared = _prepare_det_mr_item(release, ledger_row, it, config=pf["config"])
        _, cand, body, _ = prepared
        req_digest = prod.digest(body)
        receipt = {
            "config_version": pf["config"],
            "snapshot": live.PIN,
            "mode": "heldout_det_mr",
            "name": name,
            "job": prod.digest(ledger_row),
            "candidate": prod.digest(cand),
            "rubric_sha256": prod.digest(release.audit.schemes[qid]),
            "request": req_digest,
            "reserved": gateway.reserve_cost(body),
            "judge": prod.JUDGE,
            "evaluation_type": "AI-graded / GLM-evaluated",
        }

        entry = ledger.get(ticket)
        if isinstance(entry, dict) and entry.get("state") in ("reserved", "billed_pending_validation"):
            resp_path = dirs["responses"] / f"{name}.json"
            inflight_path = dirs["inflight"] / f"{name}.json"
            if resp_path.is_file():
                saved = json.loads(resp_path.read_text(encoding="utf-8"))
                gateway.verify(saved, body, config=pf["config"])
                charge = gateway.usage_cost(saved, body)
                try:
                    status, grade = _evaluate_det_mr(release, prepared, saved, config=pf["config"])
                except Exception as exc:
                    if gateway.is_case_validation_failure(exc):
                        gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge,
                                              usage=saved.get("usage"), reason=str(exc))
                        live.freeze(dirs["recovery_queue"] / f"{name}.json",
                                    json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                        results.append({"name": name, "status": "failed_terminal", "resumed": True})
                        continue
                    gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, outcome="uncertain_terminal")
                    results.append({"name": name, "status": "uncertain", "resumed": True})
                    break

                record = {
                    "binding": receipt,
                    "evaluation_type": "AI-graded / GLM-evaluated",
                    "teacher_validation_required_for_display": False,
                    "v7_prior_status": it.get("v7_status"),
                    "v7_prior_method": it.get("v7_method"),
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

            # Interrupted without saved response -> NEVER resend automatically
            if inflight_path.is_file():
                live.freeze(dirs["retired_inflight"] / f"{name}.json", inflight_path.read_bytes())
                inflight_path.unlink(missing_ok=True)
            gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, outcome="uncertain_terminal", version=DET_MR_VERSION)
            live.freeze(dirs["recovery_queue"] / f"{name}.json", json.dumps({
                "case": name, "config": pf["config"], "phase": DET_MR_PHASE,
                "status": "ungraded_uncertain_charge", "request_sha256": req_digest,
                "note": "interrupted before response saved; not re-sent",
            }, sort_keys=True).encode())
            results.append({"name": name, "status": "uncertain", "reason": "interrupted_no_saved_response"})
            continue

        est = gateway.reserve_cost(body)
        spent, held = gateway.budget_totals(ledger)
        if spent + held + est > gateway.STOP_AT:
            break
        if spent + held + est > gateway.CAP:
            break

        gateway.reserve_persisted(ticket, est, phase=DET_MR_PHASE, config=pf["config"],
                                  request=req_digest, name=name, version=DET_MR_VERSION)
        live.atomic(dirs["inflight"] / f"{name}.json", receipt)
        try:
            response = send_fn(body)
            gateway.verify(response, body, config=pf["config"])
            charge = gateway.usage_cost(response, body)
        except Exception as exc:
            results.append({"name": name, "status": "uncertain", "reason": str(exc)[:120]})
            # Stop immediately rather than continuing with a reserved ticket in the ledger
            break

        live.atomic(dirs["responses"] / f"{name}.json", response)
        try:
            status, grade = _evaluate_det_mr(release, prepared, response, config=pf["config"])
        except Exception as exc:
            if gateway.is_case_validation_failure(exc):
                gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge,
                                      usage=response.get("usage"), reason=str(exc))
                live.freeze(dirs["recovery_queue"] / f"{name}.json",
                            json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                results.append({"name": name, "status": "failed_terminal"})
                continue
            results.append({"name": name, "status": "uncertain", "reason": str(exc)[:120]})
            break

        record = {
            "binding": receipt,
            "evaluation_type": "AI-graded / GLM-evaluated",
            "teacher_validation_required_for_display": False,
            "v7_prior_status": it.get("v7_status"),
            "v7_prior_method": it.get("v7_method"),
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
        "version": DET_MR_VERSION,
        "phase": DET_MR_PHASE,
        "pre_skipped": len(pre_skipped),
        "processed": len(results),
        "settled": sum(1 for r in results if r.get("status") == "settled"),
        "failed_terminal": sum(1 for r in results if r.get("status") == "failed_terminal"),
        "uncertain": sum(1 for r in results if r.get("status") == "uncertain"),
        "skipped": sum(1 for r in results if r.get("status") == "skipped"),
    }


def reconcile_reserved_case(name: str, config: str = V3, base=None) -> dict:
    """Offline-only reconciliation for a reserved det/MR held-out ticket.

    - If no response was saved: preserves full held amount, marks uncertain_terminal,
      retires inflight receipt, writes recovery_queue record, and never resends.
    - If a response was saved: verifies, evaluates, writes completed checkpoint (or
      billed_failed on case validation failure), retires inflight, and settles ledger.
    """
    if not name or not str(name).strip():
        raise ValueError("case name is required")
    pf = preflight(config, base=base)
    release = pf["release"]
    dirs = _det_mr_dirs(release, base=base)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    ticket = _ticket(name, pf["config"])
    ledger = pf["ledger"]
    entry = ledger.get(ticket)
    if not isinstance(entry, dict) or entry.get("phase") != DET_MR_PHASE:
        raise ValueError(f"det/mr held-out ticket missing or wrong phase: {ticket}")
    if entry.get("state") not in ("reserved", "billed_pending_validation"):
        raise ValueError(f"ticket is not in reserved/pending state: {ticket}")

    inflight_path = dirs["inflight"] / f"{name}.json"
    response_path = dirs["responses"] / f"{name}.json"
    completed_path = dirs["completed"] / f"{name}.json"
    if not inflight_path.is_file():
        raise ValueError(f"inflight record missing: {inflight_path}")
    if completed_path.is_file():
        raise ValueError(f"completed checkpoint already exists: {completed_path}")

    retired_path = dirs["retired_inflight"] / f"{name}.json"
    recovery_path = dirs["recovery_queue"] / f"{name}.json"
    preserved_amount = entry.get("amount", 0)

    if response_path.is_file():
        model, qid = name.split("__", 1)
        ledger_row = _load_heldout_ledger_index().get((model, qid))
        if not ledger_row:
            raise ValueError(f"missing heldout ledger row for {name}")
        prepared = _prepare_det_mr_item(release, ledger_row, {"name": name, "model": model, "question_id": qid}, config=pf["config"])
        _, cand, body, _ = prepared
        saved = json.loads(response_path.read_text(encoding="utf-8"))
        gateway.verify(saved, body, config=pf["config"])
        charge = gateway.usage_cost(saved, body)
        try:
            status, grade = _evaluate_det_mr(release, prepared, saved, config=pf["config"])
        except Exception as exc:
            if not retired_path.is_file():
                live.freeze(retired_path, inflight_path.read_bytes())
            inflight_path.unlink(missing_ok=True)
            if gateway.is_case_validation_failure(exc):
                gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge,
                                      usage=saved.get("usage"), reason=str(exc))
                if not recovery_path.is_file():
                    live.freeze(recovery_path, json.dumps({
                        "case": name, "status": "ungraded_recovery", "reason": str(exc)
                    }, indent=2).encode())
                after_ledger = gateway.load_budget()
                spent, held = gateway.budget_totals(after_ledger)
                return {
                    "name": name, "ticket": ticket, "phase": DET_MR_PHASE,
                    "state_before": entry.get("state"), "state_after": after_ledger[ticket]["state"],
                    "response_found": True, "charge_nanodollars": charge,
                    "spent_usd": round(spent / 1e9, 6), "held_usd": round(held / 1e9, 6), "api_calls": 0,
                }
            raise

        if not retired_path.is_file():
            live.freeze(retired_path, inflight_path.read_bytes())
        inflight_path.unlink(missing_ok=True)
        exposed = set(release.summary.get("previously_exposed_heldout", []))
        receipt = {
            "config_version": pf["config"],
            "snapshot": live.PIN,
            "mode": "heldout_det_mr",
            "name": name,
            "job": prod.digest(ledger_row),
            "candidate": prod.digest(cand),
            "rubric_sha256": prod.digest(release.audit.schemes[qid]),
            "request": prod.digest(body),
            "reserved": preserved_amount,
            "judge": prod.JUDGE,
            "evaluation_type": "AI-graded / GLM-evaluated",
        }
        record = {
            "binding": receipt,
            "evaluation_type": "AI-graded / GLM-evaluated",
            "teacher_validation_required_for_display": False,
            "v7_prior_status": ledger_row.get("status"),
            "v7_prior_method": ledger_row.get("method"),
            "previously_exposed_in_pilot": qid in exposed,
            "status": status,
            "grade": grade,
            "response": saved,
        }
        live.freeze(completed_path, json.dumps(record, indent=2).encode())
        gateway.update_ledger(ticket, state="settled", amount=charge, status=status, usage=saved.get("usage"))
        after_ledger = gateway.load_budget()
        spent, held = gateway.budget_totals(after_ledger)
        return {
            "name": name, "ticket": ticket, "phase": DET_MR_PHASE,
            "state_before": entry.get("state"), "state_after": after_ledger[ticket]["state"],
            "response_found": True, "completed_checkpoint": str(completed_path),
            "charge_nanodollars": charge,
            "spent_usd": round(spent / 1e9, 6), "held_usd": round(held / 1e9, 6), "api_calls": 0,
        }

    # No saved response: preserve full reservation, retire inflight, mark uncertain_terminal
    if not retired_path.is_file():
        live.freeze(retired_path, inflight_path.read_bytes())
    inflight_path.unlink(missing_ok=True)
    if not recovery_path.is_file():
        live.freeze(recovery_path, json.dumps({
            "case": name,
            "config": pf["config"],
            "phase": DET_MR_PHASE,
            "status": "ungraded_uncertain_charge",
            "version": DET_MR_VERSION,
            "request_sha256": entry.get("request"),
            "held_nanodollars": preserved_amount,
            "note": "offline reconciliation: interrupted before response saved; not re-sent",
        }, sort_keys=True).encode())

    gateway.update_ledger(
        ticket,
        state=gateway.UNCERTAIN_TERMINAL,
        outcome="uncertain_terminal",
        version=DET_MR_VERSION,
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
        "phase": DET_MR_PHASE,
        "state_before": entry.get("state"),
        "state_after": after_ledger[ticket]["state"],
        "response_found": False,
        "preserved_amount_nanodollars": preserved_amount,
        "retired_inflight": str(retired_path),
        "recovery_record": str(recovery_path),
        "spent_usd": round(spent / 1e9, 6),
        "held_usd": round(held / 1e9, 6),
        "api_calls": 0,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Additive 2026 det/MR held-out V3 Vercel GLM runner")
    ap.add_argument("--config", default=V3)
    ap.add_argument("--queue", default=str(DEFAULT_QUEUE_PATH))
    ap.add_argument("--dry-run", action="store_true", default=True)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--reconcile-reserved", action="store_true")
    ap.add_argument("--case", dest="case")
    ap.add_argument("--status", action="store_true")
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
    if args.status:
        release = live.Release().routed("vercel", config)
        dirs = _det_mr_dirs(release)
        comp = len(list(dirs["completed"].glob("*.json"))) if dirs["completed"].is_dir() else 0
        rq = len(list(dirs["recovery_queue"].glob("*.json"))) if dirs["recovery_queue"].is_dir() else 0
        ledger = gateway.load_budget()
        entries = {t: e for t, e in ledger.items() if isinstance(e, dict) and e.get("phase") == DET_MR_PHASE}
        spent, held = gateway.budget_totals(ledger)
        print(json.dumps({
            "phase": DET_MR_PHASE,
            "evaluation_type": "AI-graded / GLM-evaluated",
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
