"""Offline/live V3 Vercel GLM evaluator for newly recovered MiniMax M3.1 Flash answers.

Evaluates ONLY the newly generated MiniMax answers in:
- data/runs/ea465_v7_candidate_recovery/20261226_vercel*/minimax-m3.1-flash/main/answers.jsonl
- data/runs/ea465_v7_candidate_recovery/20261226_vercel_low/minimax-m3.1-flash/heldout/answers.jsonl
that are NOT already valid (GLM, deterministic, OR-resolved, or MCQ recovery)
and NOT in comparison_exclusions_v1.json.

Keeps Main (provisional_minimax_main) and 2026 Held-out (provisional_minimax_heldout)
strictly separate.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

import auto_marker as marker
import cbse_leaderboard as cl
import ea465_live as live
from ea465_objective import objective
import ea465_source_spans as source_spans
import ea465_vercel as gateway
import production_v6 as prod

V3 = "boundless_reasoning_low_v3_spans_v1"
MM_VERSION = "v3_minimax_recovery_v1"
MAIN_PHASE = "provisional_minimax_main"
HELD_PHASE = "provisional_minimax_heldout"
DEFAULT_QUEUE_PATH = Path("data/consolidated/minimax_recovery_glm_queue_v1.json")


def _dirs(release, is_heldout: bool, base=None) -> dict[str, Path]:
    base = live.LIVE if base is None else Path(base)
    sub = "provisional_minimax_heldout/heldout" if is_heldout else "provisional_minimax_main/main"
    root = live.route_root(release, base) / sub
    return {
        "root": root,
        "completed": root / "completed",
        "inflight": root / "inflight",
        "responses": root / "responses",
        "retired_inflight": root / "retired_inflight",
        "recovery_queue": root / "recovery_queue",
    }


def _ticket(name: str, is_heldout: bool, config: str = V3) -> str:
    phase = HELD_PHASE if is_heldout else MAIN_PHASE
    return f"{live.PIN}/{config}/{phase}/{name}"


def _load_new_minimax_answers(root: Path = Path(".")) -> tuple[dict[str, dict], dict[str, dict]]:
    main_ans: dict[str, dict] = {}
    for sub in ("20261226_vercel", "20261226_vercel_low", "20261226_vercel_4k"):
        ap = root / "data" / "runs" / "ea465_v7_candidate_recovery" / sub / "minimax-m3.1-flash" / "main" / "answers.jsonl"
        if ap.is_file():
            for line in ap.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                if r.get("status") == "success" and r.get("question_id"):
                    ans = r.get("answer_text") or r.get("response") or r.get("answer") or ""
                    if ans.strip():
                        r = dict(r)
                        r["answer"] = ans
                        main_ans[r["question_id"]] = r

    held_ans: dict[str, dict] = {}
    ap_h = root / "data" / "runs" / "ea465_v7_candidate_recovery" / "20261226_vercel_low" / "minimax-m3.1-flash" / "heldout" / "answers.jsonl"
    if ap_h.is_file():
        for line in ap_h.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("status") == "success" and r.get("question_id"):
                ans = r.get("answer_text") or r.get("response") or r.get("answer") or ""
                if ans.strip():
                    r = dict(r)
                    r["answer"] = ans
                    held_ans[r["question_id"]] = r
    return main_ans, held_ans


def build_queue(root: Path = Path("."), config: str = V3) -> dict:
    root = Path(root)
    main_ans, held_ans = _load_new_minimax_answers(root)
    excl = set(cl._load_comparison_exclusions(root).keys())
    main_res = cl.compute_combined_glm_leaderboard(
        root, include_deterministic=True, include_or_resolved=True, include_mcq_recovery=True, include_qids=True
    )
    held_res = cl.compute_heldout_glm_leaderboard(
        root, include_deterministic=True, include_or_resolved=True, include_mcq_recovery=True, include_qids=True
    )
    valid_main = set(next(m["valid_qids"] for m in main_res["models"] if m["model"] == "minimax-m3.1-flash"))
    valid_held = set(next(m["valid_qids"] for m in held_res["models"] if m["model"] == "minimax-m3.1-flash"))

    items = []
    for qid in sorted(main_ans):
        if qid.startswith("2026-") or qid in excl or qid in valid_main:
            continue
        items.append({
            "name": f"minimax-m3.1-flash__{qid}",
            "model": "minimax-m3.1-flash",
            "question_id": qid,
            "split": "main",
            "answer_sha256": prod.sha(main_ans[qid]["answer"].encode()),
        })
    for qid in sorted(held_ans):
        if not qid.startswith("2026-") or qid in excl or qid in valid_held:
            continue
        items.append({
            "name": f"minimax-m3.1-flash__{qid}",
            "model": "minimax-m3.1-flash",
            "question_id": qid,
            "split": "heldout",
            "answer_sha256": prod.sha(held_ans[qid]["answer"].encode()),
        })
    return {
        "version": MM_VERSION,
        "config": config,
        "eligible_count": len(items),
        "main_count": sum(1 for it in items if it["split"] == "main"),
        "heldout_count": sum(1 for it in items if it["split"] == "heldout"),
        "items": items,
    }


def _has_prior(name: str, is_heldout: bool, release, ledger: dict, base=None) -> tuple[bool, str | None]:
    dirs = _dirs(release, is_heldout, base=base)
    for k in ("completed", "recovery_queue"):
        if (dirs[k] / f"{name}.json").is_file():
            return True, f"minimax_recovery/{k}"
    t = _ticket(name, is_heldout, release.vercel_config or V3)
    e = ledger.get(t)
    if isinstance(e, dict):
        st = e.get("state")
        if st in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL):
            return True, f"budget:{st}"
        if st in ("reserved", "billed_pending_validation") and not (dirs["responses"] / f"{name}.json").is_file():
            return True, f"budget:{st}"
    return False, None


def _prepare_job(release, item: dict, cand: dict, config: str = V3):
    qid = item["question_id"]
    scheme = release.audit.schemes[qid]
    question = release.audit.questions[qid]
    raw_prompt = marker.build_batch_judge_prompt(
        [dict(question=question, scheme=scheme, candidate=cand, items=marker.build_items(scheme))],
        revised=True,
    )
    prompt = source_spans.prompt(raw_prompt, cand["answer"])
    cap = 4096
    raw_body = {
        "model": gateway.MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": cap,
        "response_format": {"type": "json_object"},
        "reasoning_effort": "low",
    }
    cfg_name = gateway.resolve_config(config)
    body = gateway.payload_for(raw_body, cfg_name)
    ledger_row = {"model": "minimax-m3.1-flash", "question_id": qid, "split": item["split"], "max_marks": scheme.get("marks")}
    prepared = (ledger_row, cand, body, max(1, len(prompt) // 4))
    return prepared, gateway.reserve_cost(body)


def _evaluate_mm(release, prepared, response, is_heldout: bool, config: str = V3):
    x, a, body, _ = prepared
    i = x["question_id"]
    s = release.audit.schemes[i]
    ds_key = "heldout" if is_heldout else "expanded"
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
    g["production"] = prod.provenance(ds_key, "minimax-m3.1-flash", release.audit.datasets[ds_key][2], s, a,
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


def run_dry_run(config: str = V3, queue_path: Path = DEFAULT_QUEUE_PATH, root: Path = Path("."), base=None) -> dict:
    release = live.Release().routed("vercel", config)
    ledger = gateway.load_budget()
    spent, held = gateway.budget_totals(ledger)
    qdata = json.loads(queue_path.read_text(encoding="utf-8"))
    main_ans, held_ans = _load_new_minimax_answers(root)
    est_total = 0
    eligible = []
    skipped = 0
    for item in qdata.get("items", []):
        is_h = item["split"] == "heldout"
        hp, _ = _has_prior(item["name"], is_h, release, ledger, base=base)
        if hp:
            skipped += 1
            continue
        cand = (held_ans if is_h else main_ans).get(item["question_id"])
        if not cand:
            skipped += 1
            continue
        if objective({}, release.audit.schemes[item["question_id"]]):
            skipped += 1
            continue
        _, est = _prepare_job(release, item, cand, config=config)
        est_total += est
        eligible.append(item["name"])
    stop_rem = max(0, gateway.STOP_AT - (spent + held))
    return {
        "version": MM_VERSION,
        "config": config,
        "eligible_count": len(eligible),
        "skipped_count": skipped,
        "estimated_reserve_usd": round(est_total / 1e9, 6),
        "spent_usd": round(spent / 1e9, 6),
        "held_usd": round(held / 1e9, 6),
        "stop_remaining_usd": round(stop_rem / 1e9, 6),
        "ready_for_live": bool(eligible) and (spent + held + est_total <= gateway.STOP_AT),
    }


def run_live(config: str = V3, queue_path: Path = DEFAULT_QUEUE_PATH, limit: int | None = None,
             sleep_seconds: float = 0.25, root: Path = Path("."), base=None, send_fn=None) -> dict:
    key = os.environ.get("AI_GATEWAY_API_KEY", "").strip()
    if not key and send_fn is None:
        raise ValueError("AI_GATEWAY_API_KEY is required for --live")
    if send_fn is None:
        send_fn = lambda body: gateway.send(body, key)
    release = live.Release().routed("vercel", config)
    qdata = json.loads(queue_path.read_text(encoding="utf-8"))
    main_ans, held_ans = _load_new_minimax_answers(root)
    counts = Counter()

    for item in qdata.get("items", []):
        if limit is not None and counts["processed"] >= limit:
            break
        is_h = item["split"] == "heldout"
        dirs = _dirs(release, is_h, base=base)
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)
        name = item["name"]
        ledger = gateway.load_budget()
        hp, _ = _has_prior(name, is_h, release, ledger, base=base)
        if hp:
            counts["pre_skipped"] += 1
            continue
        cand = (held_ans if is_h else main_ans).get(item["question_id"])
        if not cand:
            counts["pre_skipped"] += 1
            continue
        if objective({}, release.audit.schemes[item["question_id"]]):
            counts["pre_skipped"] += 1
            continue

        spent, held = gateway.budget_totals(ledger)
        prepared, est = _prepare_job(release, item, cand, config=config)
        x, _, body, _ = prepared
        if spent + held + est > gateway.STOP_AT:
            counts["budget_stop"] += 1
            break

        cfg_name = gateway.resolve_config(config)
        phase = HELD_PHASE if is_h else MAIN_PHASE
        ticket = _ticket(name, is_h, cfg_name)
        req_digest = prod.digest(body)
        receipt = live.receipt(item["split"], name, prepared, release, config=cfg_name)
        gateway.reserve_persisted(ticket, est, phase=phase, config=cfg_name,
                                  request=req_digest, name=name, version=MM_VERSION)
        inflight_path = dirs["inflight"] / f"{name}.json"
        live.atomic(inflight_path, receipt)
        counts["processed"] += 1

        try:
            raw_resp = send_fn(body)
            live.atomic(dirs["responses"] / f"{name}.json", raw_resp)
            gateway.verify(raw_resp, body, config=cfg_name)
            charge = gateway.usage_cost(raw_resp, body)
        except Exception as exc:
            live.freeze(dirs["recovery_queue"] / f"{name}.json",
                        json.dumps({"name": name, "status": "uncertain_error", "error": repr(exc), "ticket": ticket}, indent=2).encode())
            counts["uncertain"] += 1
            break

        try:
            status, grade = _evaluate_mm(release, prepared, raw_resp, is_h, config=cfg_name)
        except Exception as exc:
            new_state = gateway.BILLED_FAILED if gateway.is_case_validation_failure(exc) else gateway.UNCERTAIN_TERMINAL
            gateway.update_ledger(ticket, state=new_state, amount=charge,
                                  usage=raw_resp.get("usage"), reason=str(exc))
            live.freeze(dirs["recovery_queue"] / f"{name}.json",
                        json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
            if new_state == gateway.BILLED_FAILED:
                counts["failed_terminal"] += 1
            else:
                counts["uncertain"] += 1
            inflight_path.unlink(missing_ok=True)
            continue

        record = {
            "binding": receipt,
            "provenance": {
                "source_kind": f"minimax_recovery_{item['split']}",
                "answer_sha256": prod.sha(cand["answer"].encode()),
                "rubric_sha256": prod.digest(release.audit.schemes[x["question_id"]]),
                "snapshot": live.PIN,
                "config_version": cfg_name,
            },
            "status": status,
            "grade": grade,
            "response": raw_resp,
        }
        comp_file = dirs["completed"] / f"{name}.json"
        live.atomic(comp_file, record)
        try:
            comp_rel = str(comp_file.relative_to(live.ROOT))
        except ValueError:
            comp_rel = str(comp_file)
        gateway.update_ledger(ticket, state="settled", amount=charge, usage=raw_resp.get("usage"),
                              completed_path=comp_rel)
        inflight_path.unlink(missing_ok=True)
        counts["settled"] += 1
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    return {"version": MM_VERSION, **dict(counts)}


def status_report(config: str = V3, base=None) -> dict:
    release = live.Release().routed("vercel", config)
    ledger = gateway.load_budget()
    spent, held = gateway.budget_totals(ledger)
    d_m = _dirs(release, False, base=base)
    d_h = _dirs(release, True, base=base)
    return {
        "main_completed": len(list(d_m["completed"].glob("*.json"))) if d_m["completed"].is_dir() else 0,
        "heldout_completed": len(list(d_h["completed"].glob("*.json"))) if d_h["completed"].is_dir() else 0,
        "spent_usd": round(spent / 1e9, 6),
        "held_usd": round(held / 1e9, 6),
    }


def reconcile_reserved_case(case_name: str, config: str = V3, queue_path: Path = DEFAULT_QUEUE_PATH,
                            root: Path = Path("."), base=None) -> dict:
    """Offline-only single-case reconciliation for a reserved provisional_minimax_* ticket."""
    release = live.Release().routed("vercel", config)
    cfg_name = gateway.resolve_config(config)
    qdata = json.loads(queue_path.read_text(encoding="utf-8"))
    item = next((it for it in qdata.get("items", []) if it["name"] == case_name), None)
    if item is None:
        raise ValueError(f"case not found in queue: {case_name}")
    is_h = item["split"] == "heldout"
    phase = HELD_PHASE if is_h else MAIN_PHASE
    dirs = _dirs(release, is_h, base=base)
    ticket = _ticket(case_name, is_h, cfg_name)
    ledger = gateway.load_budget()
    entry = ledger.get(ticket)
    if not isinstance(entry, dict) or entry.get("state") != "reserved":
        raise ValueError(f"ticket is not in reserved state: {ticket}")
    resp_path = dirs["responses"] / f"{case_name}.json"
    inflight_path = dirs["inflight"] / f"{case_name}.json"
    if resp_path.is_file():
        raw_resp = json.loads(resp_path.read_text(encoding="utf-8"))
        main_ans, held_ans = _load_new_minimax_answers(root)
        cand = (held_ans if is_h else main_ans).get(item["question_id"])
        if not cand:
            raise ValueError(f"candidate answer not found for {item['question_id']}")
        prepared, _ = _prepare_job(release, item, cand, config=config)
        x, _, body, _ = prepared
        gateway.verify(raw_resp, body, config=cfg_name)
        charge = gateway.usage_cost(raw_resp, body)
        receipt = json.loads(inflight_path.read_text(encoding="utf-8")) if inflight_path.is_file() else live.receipt(item["split"], case_name, prepared, release, config=cfg_name)
        try:
            status, grade = _evaluate_mm(release, prepared, raw_resp, is_h, config=cfg_name)
        except Exception as exc:
            new_state = gateway.BILLED_FAILED if gateway.is_case_validation_failure(exc) else gateway.UNCERTAIN_TERMINAL
            gateway.update_ledger(ticket, state=new_state, amount=charge,
                                  usage=raw_resp.get("usage"), reason=str(exc))
            live.freeze(dirs["recovery_queue"] / f"{case_name}.json",
                        json.dumps({"case": case_name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
            if inflight_path.is_file():
                dirs["retired_inflight"].mkdir(parents=True, exist_ok=True)
                (dirs["retired_inflight"] / f"{case_name}.json").write_bytes(inflight_path.read_bytes())
                inflight_path.unlink(missing_ok=True)
            spent, held = gateway.budget_totals(gateway.load_budget())
            return {
                "api_calls": 0, "name": case_name, "phase": phase, "ticket": ticket,
                "response_found": True, "state_before": "reserved", "state_after": new_state,
                "reason": str(exc), "charge_nanodollars": charge,
                "spent_usd": round(spent / 1e9, 6), "held_usd": round(held / 1e9, 6),
            }
        record = {
            "binding": receipt,
            "provenance": {
                "source_kind": f"minimax_recovery_{item['split']}",
                "answer_sha256": prod.sha(cand["answer"].encode()),
                "rubric_sha256": prod.digest(release.audit.schemes[x["question_id"]]),
                "snapshot": live.PIN,
                "config_version": cfg_name,
            },
            "status": status,
            "grade": grade,
            "response": raw_resp,
        }
        comp_file = dirs["completed"] / f"{case_name}.json"
        live.atomic(comp_file, record)
        try:
            comp_rel = str(comp_file.relative_to(live.ROOT))
        except ValueError:
            comp_rel = str(comp_file)
        gateway.update_ledger(ticket, state="settled", amount=charge, usage=raw_resp.get("usage"),
                              completed_path=comp_rel)
        inflight_path.unlink(missing_ok=True)
        spent, held = gateway.budget_totals(gateway.load_budget())
        return {
            "api_calls": 0, "name": case_name, "phase": phase, "ticket": ticket,
            "response_found": True, "state_before": "reserved", "state_after": "settled",
            "charge_nanodollars": charge, "completed_checkpoint": str(comp_file),
            "spent_usd": round(spent / 1e9, 6), "held_usd": round(held / 1e9, 6),
        }
    if inflight_path.is_file():
        dirs["retired_inflight"].mkdir(parents=True, exist_ok=True)
        retired = dirs["retired_inflight"] / f"{case_name}.json"
        retired.write_bytes(inflight_path.read_bytes())
        inflight_path.unlink(missing_ok=True)
    preserved = int(entry.get("amount") or 0)
    gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, amount=preserved,
                          reason="offline_reconcile_reserved_no_response")
    spent, held = gateway.budget_totals(gateway.load_budget())
    return {
        "api_calls": 0, "name": case_name, "phase": phase, "ticket": ticket,
        "state_before": "reserved", "state_after": gateway.UNCERTAIN_TERMINAL,
        "preserved_amount_nanodollars": preserved,
        "spent_usd": round(spent / 1e9, 6), "held_usd": round(held / 1e9, 6),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate newly recovered MiniMax answers with GLM-5.3-flash")
    ap.add_argument("--config", default=V3)
    ap.add_argument("--queue", default=str(DEFAULT_QUEUE_PATH))
    ap.add_argument("--write-queue", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--reconcile-reserved", action="store_true")
    ap.add_argument("--case", default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--sleep", type=float, default=0.25)
    args = ap.parse_args()

    if args.reconcile_reserved:
        if not args.case:
            raise SystemExit("--case is required with --reconcile-reserved")
        print(json.dumps(reconcile_reserved_case(args.case, args.config, Path(args.queue)), indent=2))
        return 0

    if args.write_queue:
        q = build_queue(Path("."), config=args.config)
        qp = Path(args.queue)
        qp.parent.mkdir(parents=True, exist_ok=True)
        qp.write_text(json.dumps(q, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in q.items() if k != "items"}, indent=2))
        return 0
    if args.status:
        print(json.dumps(status_report(args.config), indent=2))
        return 0
    if args.dry_run:
        print(json.dumps(run_dry_run(args.config, Path(args.queue)), indent=2))
        return 0
    if args.live:
        print(json.dumps(run_live(args.config, Path(args.queue), limit=args.limit, sleep_seconds=args.sleep), indent=2))
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
