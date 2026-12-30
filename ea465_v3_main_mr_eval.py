"""Additive offline/live V3 Vercel GLM evaluator for the 526 first-time Main pairs.

Targets ONLY non-2026 main pairs that:
1. Have a verified usable candidate answer in V7 main/ledger.jsonl (manual_review or deferred pending_glm)
2. Are NOT already valid (GLM, V7 deterministic, OR-resolved, or MCQ recovery)
3. Are NOT in comparison_exclusions_v1.json, conflicts, or uncertain_terminal
4. Have NEVER been attempted by GLM-5.3-flash through any provider

Writes checkpoints under provisional_main_mr/main/ and budget tickets under phase 'provisional_main_mr'.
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
import ea465_dashboard as dash
import ea465_live as live
from ea465_objective import objective
import ea465_source_spans as source_spans
import ea465_v3_first_eval as fe
import ea465_vercel as gateway
import production_v6 as prod
from ea465_candidates import ROOT as CAND_ROOT

V3 = fe.V3
MAIN_MR_PHASE = "provisional_main_mr"
MAIN_MR_VERSION = "v3_main_mr_v1"
DEFAULT_QUEUE_PATH = Path("data/consolidated/main_first_time_526_glm_queue_v1.json")


def _main_mr_dirs(release, base=None) -> dict[str, Path]:
    base = live.LIVE if base is None else Path(base)
    root = live.route_root(release, base) / "provisional_main_mr" / "main"
    return {
        "root": root,
        "completed": root / "completed",
        "inflight": root / "inflight",
        "responses": root / "responses",
        "retired_inflight": root / "retired_inflight",
        "recovery_queue": root / "recovery_queue",
    }


def _ticket(name: str, config: str = V3) -> str:
    return f"{live.PIN}/{config}/{MAIN_MR_PHASE}/{name}"


def _has_prior_main_mr_eval(name: str, release, ledger: dict, base=None) -> tuple[bool, str | None]:
    prior, reason = fe._has_prior_vercel_eval(name, release, ledger, base=base)
    if prior:
        return prior, reason
    dirs = _main_mr_dirs(release, base=base)
    for sub_key in ("completed", "recovery_queue"):
        if (dirs[sub_key] / f"{name}.json").is_file():
            return True, f"provisional_main_mr/{sub_key}"
    t = _ticket(name, release.vercel_config or V3)
    entry = ledger.get(t)
    if isinstance(entry, dict):
        st = entry.get("state")
        if st in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL):
            return True, f"budget:{st}"
        if st in ("reserved", "billed_pending_validation") and not (dirs["responses"] / f"{name}.json").is_file():
            return True, f"budget:{st}"
    return False, None


def _all_glm_pairs_full(root: Path, model_meta: dict) -> set[tuple[str, str]]:
    id_to_model = cl._build_model_id_map(root, model_meta)
    seen: set[tuple[str, str]] = set()
    grades_dir = root / "data" / "grades"
    if not grades_dir.is_dir():
        return seen
    for fp in grades_dir.rglob("*.json"):
        if "__" not in fp.stem:
            continue
        m, q = fp.stem.split("__", 1)
        if m not in model_meta:
            continue
        try:
            if "glm-5.3-flash" in fp.read_text(encoding="utf-8"):
                seen.add((m, q))
        except OSError:
            continue
    for sf in grades_dir.rglob("*.jsonl"):
        try:
            for line in sf.read_text(encoding="utf-8").splitlines():
                if "glm-5.3-flash" not in line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                m = id_to_model.get(r.get("evaluated_model_id")) or r.get("model")
                q = r.get("question_id")
                if m and q and m in model_meta:
                    seen.add((m, q))
        except OSError:
            continue
    return seen


def _load_verified_main_candidate(release, x: dict) -> dict:
    qid, model = x["question_id"], x["model"]
    row = release.selected[model, qid]
    a = row["selected"]
    if row["split"] != "main" or x.get("split") != "main":
        raise ValueError("non_main_split")
    if prod.digest(a) != x.get("candidate_sha256"):
        raise ValueError("candidate_sha256_mismatch")
    src = prod.ROOT / a["source"]
    lines = src.read_bytes().splitlines()
    cand = json.loads(lines[a["line"] - 1])
    if live.failure(cand):
        raise ValueError("candidate_marked_failure")
    if prod.digest(cand) != a["row_sha256"]:
        raise ValueError("row_sha256_mismatch")
    if prod.sha(cand["answer"].encode()) != x.get("answer_sha256"):
        raise ValueError("answer_sha256_mismatch")
    return cand


def build_main_mr_queue(root: Path = Path("."), config: str = V3, base=None) -> dict:
    root = Path(root)
    release = live.Release().routed("vercel", config)
    ledger = gateway.load_budget()
    reg = json.loads((root / "data" / "project_tracking" / "model_registry.json").read_text(encoding="utf-8"))
    model_meta = {m["key"]: m for m in reg.get("models", [])}

    main_res = cl.compute_combined_glm_leaderboard(
        root, include_deterministic=True, include_or_resolved=True, include_mcq_recovery=True, include_qids=True
    )
    valid_main = {(m["model"], q) for m in main_res["models"] for q in m["valid_qids"]}
    conflict_pairs = {(c["model"], c["question_id"]) for c in main_res.get("conflicts", [])}
    uncertain_pairs = cl._load_uncertain_pairs(root)
    excl = set(cl._load_comparison_exclusions(root).keys())
    any_glm = _all_glm_pairs_full(root, model_meta)

    v7_path = CAND_ROOT / live.PIN / "main" / "ledger.jsonl"
    v7_rows = prod.rows(v7_path.read_bytes()) if v7_path.is_file() else []

    items = []
    by_model = Counter()
    by_status = Counter()
    for x in sorted(v7_rows, key=lambda r: (r["model"], r["question_id"])):
        m, q = x["model"], x["question_id"]
        if q.startswith("2026-") or x.get("split") != "main" or q in excl:
            continue
        if (m, q) in valid_main or (m, q) in conflict_pairs or (m, q) in uncertain_pairs or (m, q) in any_glm:
            continue
        if x.get("status") not in ("manual_review", "pending_glm"):
            continue
        name = f"{m}__{q}"
        has_prior, _ = _has_prior_main_mr_eval(name, release, ledger, base=base)
        if has_prior:
            continue
        try:
            cand = _load_verified_main_candidate(release, x)
        except Exception:
            continue
        items.append({
            "name": name,
            "model": m,
            "question_id": q,
            "v7_status": x.get("status"),
            "max_marks": x.get("max_marks"),
            "answer_sha256": prod.sha(cand["answer"].encode()),
            "candidate_sha256": x.get("candidate_sha256"),
        })
        by_model[m] += 1
        by_status[x.get("status")] += 1

    return {
        "version": MAIN_MR_VERSION,
        "phase": MAIN_MR_PHASE,
        "config": config,
        "eligible_count": len(items),
        "by_model": dict(sorted(by_model.items())),
        "by_v7_status": dict(sorted(by_status.items())),
        "items": items,
    }


def _load_v7_main_index() -> dict[tuple[str, str], dict]:
    p = CAND_ROOT / live.PIN / "main" / "ledger.jsonl"
    if not p.is_file():
        return {}
    return {(r["model"], r["question_id"]): r for r in prod.rows(p.read_bytes())}


def _prepare_job(release, ledger_row: dict, item: dict, config: str = V3):
    cand = _load_verified_main_candidate(release, ledger_row)
    if item.get("answer_sha256") and prod.sha(cand["answer"].encode()) != item["answer_sha256"]:
        raise ValueError("queue item answer_sha256 mismatch")
    job_item = {"name": item["name"], "model": item["model"], "question_id": item["question_id"],
                "ledger_row": ledger_row, "candidate": cand}
    x, cand_out, raw_body, est_tokens = fe.prepare_first_time_job(release, job_item, max_tokens_override=4096)
    cfg_name = gateway.resolve_config(config)
    body = gateway.payload_for(raw_body, cfg_name)
    prepared = (x, cand_out, body, est_tokens)
    return prepared, gateway.reserve_cost(body)


def _worker_active(release, base=None) -> bool:
    dirs = _main_mr_dirs(release, base=base)
    lock = dirs["root"] / "worker.lock"
    if not lock.is_file():
        return False
    try:
        pid = int(lock.read_text(encoding="utf-8").strip())
    except Exception:
        return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def run_dry_run(config: str = V3, queue_path: Path = DEFAULT_QUEUE_PATH, root: Path = Path("."), base=None) -> dict:
    release = live.Release().routed("vercel", config)
    ledger = gateway.load_budget()
    spent, held = gateway.budget_totals(ledger)
    qdata = json.loads(queue_path.read_text(encoding="utf-8"))
    v7_idx = _load_v7_main_index()
    dirs = _main_mr_dirs(release, base=base)

    unresolved_blockers = [
        {"ticket": k, "state": e.get("state")}
        for k, e in sorted(ledger.items())
        if isinstance(e, dict) and e.get("phase") == MAIN_MR_PHASE
        and e.get("state") in ("reserved", "billed_pending_validation")
    ]

    est_total = 0
    eligible = []
    skipped = []
    for item in qdata.get("items", []):
        name = item["name"]
        has_prior, reason = _has_prior_main_mr_eval(name, release, ledger, base=base)
        if has_prior:
            skipped.append({"name": name, "reason": reason})
            continue
        row = v7_idx.get((item["model"], item["question_id"]))
        if not row:
            skipped.append({"name": name, "reason": "missing_v7_row"})
            continue
        _, est = _prepare_job(release, row, item, config=config)
        est_total += est
        eligible.append(name)

    stop_rem = max(0, gateway.STOP_AT - (spent + held))
    ready = bool(eligible) and (spent + held + est_total <= gateway.STOP_AT) and not unresolved_blockers
    return {
        "version": MAIN_MR_VERSION,
        "phase": MAIN_MR_PHASE,
        "config": config,
        "queue_path": str(queue_path),
        "checkpoint_dir": str(dirs["completed"]),
        "eligible_count": len(eligible),
        "skipped_count": len(skipped),
        "estimated_reserve_usd": round(est_total / 1e9, 6),
        "spent_usd": round(spent / 1e9, 6),
        "held_usd": round(held / 1e9, 6),
        "stop_remaining_usd": round(stop_rem / 1e9, 6),
        "unresolved_budget_blockers": unresolved_blockers,
        "worker_active": _worker_active(release, base=base),
        "ready_for_live": ready,
    }


def _evaluate_main_mr(release, prepared, response, config: str = V3):
    """Evaluate a main MR response, allowing objective questions to be AI-judged."""
    x, a, body, _ = prepared
    i = x["question_id"]
    s = release.audit.schemes[i]
    if not objective({}, s) or live.evaluate.__module__ != "ea465_live":
        return live.evaluate(release, "main", prepared, response, config=config)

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
    g["production"] = prod.provenance("expanded", model, release.audit.datasets["expanded"][2], s, a,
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


def run_live(config: str = V3, queue_path: Path = DEFAULT_QUEUE_PATH, limit: int | None = None,
             sleep_seconds: float = 0.25, base=None, send_fn=None) -> dict:
    release = live.Release().routed("vercel", config)
    dirs = _main_mr_dirs(release, base=base)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    lock_path = dirs["root"] / "worker.lock"
    if _worker_active(release, base=base):
        raise RuntimeError(f"worker already active: {lock_path}")
    lock_path.write_text(str(os.getpid()), encoding="utf-8")

    try:
        if send_fn is None:
            key = os.environ.get("AI_GATEWAY_API_KEY", "").strip()
            if not key:
                raise ValueError("AI_GATEWAY_API_KEY is required for --live")
            send_fn = lambda body: gateway.send(body, key)
        qdata = json.loads(queue_path.read_text(encoding="utf-8"))
        v7_idx = _load_v7_main_index()
        ledger = gateway.load_budget()
        counts = Counter()

        for item in qdata.get("items", []):
            if limit is not None and counts["processed"] >= limit:
                break
            name = item["name"]
            ledger = gateway.load_budget()
            has_prior, _ = _has_prior_main_mr_eval(name, release, ledger, base=base)
            if has_prior:
                counts["pre_skipped"] += 1
                continue
            row = v7_idx.get((item["model"], item["question_id"]))
            if not row:
                counts["pre_skipped"] += 1
                continue

            spent, held = gateway.budget_totals(ledger)
            prepared, est = _prepare_job(release, row, item, config=config)
            x, cand, body, _ = prepared
            if spent + held + est > gateway.STOP_AT:
                counts["budget_stop"] += 1
                break

            ticket = _ticket(name, config)
            cfg_name = gateway.resolve_config(config)
            req_digest = prod.digest(body)
            receipt = live.receipt("main", name, prepared, release, config=cfg_name)
            gateway.reserve_persisted(ticket, est, phase=MAIN_MR_PHASE, config=cfg_name,
                                      request=req_digest, name=name, version=MAIN_MR_VERSION)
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
                status, grade = _evaluate_main_mr(release, prepared, raw_resp, config=cfg_name)
            except Exception as exc:
                if gateway.is_case_validation_failure(exc):
                    gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge,
                                          usage=raw_resp.get("usage"), reason=str(exc))
                    live.freeze(dirs["recovery_queue"] / f"{name}.json",
                                json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                    counts["failed_terminal"] += 1
                    inflight_path.unlink(missing_ok=True)
                    continue
                counts["uncertain"] += 1
                break

            record = {
                "binding": receipt,
                "provenance": {
                    "source_kind": f"main_mr_{item.get('v7_status', 'manual_review')}",
                    "answer_sha256": prod.sha(cand["answer"].encode()),
                    "candidate_row_sha256": prod.digest(cand),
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

        return {"version": MAIN_MR_VERSION, "phase": MAIN_MR_PHASE, **dict(counts)}
    finally:
        lock_path.unlink(missing_ok=True)


def status_report(config: str = V3, base=None) -> dict:
    release = live.Release().routed("vercel", config)
    dirs = _main_mr_dirs(release, base=base)
    ledger = gateway.load_budget()
    spent, held = gateway.budget_totals(ledger)
    entries = [e for e in ledger.values() if isinstance(e, dict) and e.get("phase") == MAIN_MR_PHASE]
    states = dict(sorted(Counter(e.get("state", "unknown") for e in entries).items()))
    return {
        "phase": MAIN_MR_PHASE,
        "completed": len(list(dirs["completed"].glob("*.json"))) if dirs["completed"].is_dir() else 0,
        "recovery_queue": len(list(dirs["recovery_queue"].glob("*.json"))) if dirs["recovery_queue"].is_dir() else 0,
        "ledger_entries": len(entries),
        "states": states,
        "spent_usd": round(spent / 1e9, 6),
        "held_usd": round(held / 1e9, 6),
    }


def reconcile_reserved_case(case_name: str, config: str = V3, base=None) -> dict:
    """Offline-only single-case reconciliation for a reserved provisional_main_mr ticket."""
    release = live.Release().routed("vercel", config)
    if _worker_active(release, base=base):
        raise RuntimeError("refusing reconciliation while worker is active")
    dirs = _main_mr_dirs(release, base=base)
    cfg_name = gateway.resolve_config(config)
    ticket = _ticket(case_name, cfg_name)
    ledger = gateway.load_budget()
    entry = ledger.get(ticket)
    if not isinstance(entry, dict) or entry.get("state") != "reserved":
        raise ValueError(f"ticket is not in reserved state: {ticket}")
    resp_path = dirs["responses"] / f"{case_name}.json"
    inflight_path = dirs["inflight"] / f"{case_name}.json"
    if resp_path.is_file():
        raw_resp = json.loads(resp_path.read_text(encoding="utf-8"))
        qdata = json.loads(DEFAULT_QUEUE_PATH.read_text(encoding="utf-8"))
        item = next(it for it in qdata["items"] if it["name"] == case_name)
        row = _load_v7_main_index()[(item["model"], item["question_id"])]
        prepared, _ = _prepare_job(release, row, item, config=config)
        x, cand, body, _ = prepared
        gateway.verify(raw_resp, body, config=cfg_name)
        charge = gateway.usage_cost(raw_resp, body)
        receipt = json.loads(inflight_path.read_text(encoding="utf-8")) if inflight_path.is_file() else live.receipt("main", case_name, prepared, release, config=cfg_name)
        status, grade = _evaluate_main_mr(release, prepared, raw_resp, config=cfg_name)
        record = {
            "binding": receipt,
            "provenance": {
                "source_kind": f"main_mr_{item.get('v7_status', 'manual_review')}",
                "answer_sha256": prod.sha(cand["answer"].encode()),
                "candidate_row_sha256": prod.digest(cand),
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
            "api_calls": 0,
            "name": case_name,
            "phase": MAIN_MR_PHASE,
            "ticket": ticket,
            "response_found": True,
            "state_before": "reserved",
            "state_after": "settled",
            "charge_nanodollars": charge,
            "completed_checkpoint": str(comp_file),
            "spent_usd": round(spent / 1e9, 6),
            "held_usd": round(held / 1e9, 6),
        }
    if inflight_path.is_file():
        dirs["retired_inflight"].mkdir(parents=True, exist_ok=True)
        retired = dirs["retired_inflight"] / f"{case_name}.json"
        retired.write_bytes(inflight_path.read_bytes())
        inflight_path.unlink(missing_ok=True)
    preserved = int(entry.get("amount") or 0)
    gateway.update_ledger(
        ticket,
        state=gateway.UNCERTAIN_TERMINAL,
        amount=preserved,
        reason="offline_reconcile_reserved_no_response",
    )
    spent, held = gateway.budget_totals(gateway.load_budget())
    return {
        "api_calls": 0,
        "name": case_name,
        "phase": MAIN_MR_PHASE,
        "ticket": ticket,
        "state_before": "reserved",
        "state_after": gateway.UNCERTAIN_TERMINAL,
        "preserved_amount_nanodollars": preserved,
        "spent_usd": round(spent / 1e9, 6),
        "held_usd": round(held / 1e9, 6),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="First-time Main V3 Vercel GLM evaluator (526 pairs)")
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
        print(json.dumps(reconcile_reserved_case(args.case, args.config), indent=2))
        return 0

    if args.write_queue:
        q = build_main_mr_queue(Path("."), config=args.config)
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
