"""Additive first-time V3 Vercel GLM evaluator for verified main-split pairs.

Evaluates ONLY non-2026 main pairs that have a usable candidate answer and NO prior
Vercel evaluation or budget ticket:
  1. The 2 deferred V7 pending_glm pairs (output_cap=None under NVIDIA 6,000 TPM).
  2. The 33 V7 missing_candidate pairs that have verified usable recovery answers.

Writes to an isolated provisional phase (provisional_first_main under
provisional_first/main/) without altering original ledgers, checkpoints,
manifests, or existing retry/uncertain budget tickets.

Usage:
    python ea465_v3_first_eval.py --dry-run
    python ea465_v3_first_eval.py --status
    python ea465_v3_first_eval.py --live --config boundless_reasoning_low_v3_spans_v1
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
import ea465_source_spans as source_spans
import ea465_vercel as gateway
import production_v6 as prod
from ea465_candidates import ROOT as CAND_ROOT

V3 = "boundless_reasoning_low_v3_spans_v1"
FIRST_PHASE = "provisional_first_main"
FIRST_VERSION = "v3_first_eval_v1"
DEFAULT_QUEUE_PATH = Path("data/consolidated/first_time_main_queue_v1.json")


def _first_dirs(release, base=None):
    base = live.LIVE if base is None else Path(base)
    root = live.route_root(release, base) / "provisional_first" / "main"
    return {
        "root": root,
        "completed": root / "completed",
        "inflight": root / "inflight",
        "responses": root / "responses",
        "retired_inflight": root / "retired_inflight",
        "recovery_queue": root / "recovery_queue",
    }


def _ticket(name: str, config: str = V3) -> str:
    return f"{live.PIN}/{config}/{FIRST_PHASE}/{name}"


def _all_glm_attempted_pairs(root: Path, model_meta: dict, ledger: dict, base: Path) -> dict[str, list[tuple[str, str]]]:
    """Scan all GLM 5.3 Flash attempts across NVIDIA, Vercel, BeatAPI, and any other provider."""
    from collections import defaultdict
    attempted: dict[str, list[tuple[str, str]]] = defaultdict(list)
    id_to_model = cl._build_model_id_map(root, model_meta)

    grades_dir = root / "data" / "grades"
    if grades_dir.is_dir():
        for sf in sorted(grades_dir.rglob("*.jsonl")):
            rel = str(sf.relative_to(root)).replace("\\", "/")
            try:
                for line in sf.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    jm = r.get("judge_model_id") or r.get("judge")
                    if not cl._is_glm_judge(jm) or r.get("scoring_method") == "deterministic":
                        continue
                    m = id_to_model.get(r.get("evaluated_model_id"))
                    q = r.get("question_id")
                    if m and q and m != "controlled":
                        prov = r.get("judge_provider") or "unknown"
                        attempted[f"{m}__{q}"].append((prov, rel))
            except OSError:
                continue

    if base.is_dir():
        for prov_dir in sorted(base.iterdir()):
            if not prov_dir.is_dir() or prov_dir.name in ("diagnostic", "pilot"):
                continue
            pname = prov_dir.name
            for jf in sorted(prov_dir.rglob("*.json")):
                if "__" not in jf.stem:
                    continue
                pair = jf.stem.split(".", 1)[0]
                if "__" not in pair:
                    continue
                rel = str(jf).replace("\\", "/")
                if "/pilot/" in rel or "/diagnostic/" in rel:
                    continue
                try:
                    d = json.loads(jf.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(d, dict):
                    b = d.get("binding") or {}
                    g = d.get("grade") or {}
                    jm = g.get("judge_model_id") or b.get("judge") or d.get("judge")
                    if jm and not cl._is_glm_judge(jm):
                        continue
                    if not jm and pname not in ("vercel", "beatapi"):
                        continue
                    jp = g.get("judge_provider") or pname
                    attempted[pair].append((jp, rel))

    for k in ledger:
        if "/pilot/" in k or "/diagnostic/" in k:
            continue
        pair = k.rsplit("/", 1)[-1]
        if "__" in pair:
            attempted[pair].append(("vercel_budget", k))

    return attempted


def _has_prior_vercel_eval(name: str, release, ledger: dict, base=None) -> tuple[bool, str | None]:
    base = live.LIVE if base is None else Path(base)
    route = live.route_root(release, base)
    for sub in ("provisional/main/completed", "provisional/main/recovery_queue",
                "provisional_retry/main/completed", "provisional_retry/main/recovery_queue",
                "provisional_first/main/completed", "provisional_first/main/recovery_queue"):
        if (route / sub / f"{name}.json").is_file():
            return True, sub
    v2_comp = base / "vercel" / "boundless_reasoning_low_v2_grouped_v2" / "main" / "completed" / f"{name}.json"
    if v2_comp.is_file():
        return True, "v2_grouped_completed"
    # Never retry any pair that already has a Vercel budget ticket in any phase
    for k in ledger:
        if k.startswith(f"{live.PIN}/") and k.endswith(f"/{name}"):
            return True, f"existing_budget_ticket:{k}"
    return False, None


def discover_first_time_main_candidates(root: Path = Path("."), base=None, ledger: dict | None = None) -> list[dict]:
    """Discover and verify all non-2026 main pairs eligible for first-time Vercel GLM evaluation."""
    root = Path(root)
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", V3)
    if ledger is None:
        ledger = gateway.load_budget()

    v7_main_path = CAND_ROOT / live.PIN / "main" / "ledger.jsonl"
    v7_rows = prod.rows(v7_main_path.read_bytes()) if v7_main_path.is_file() else []
    v7_by_name = {f"{x['model']}__{x['question_id']}": x for x in v7_rows}
    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.is_file() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    glm_attempted = _all_glm_attempted_pairs(root, model_meta, ledger, base)

    # Index recovery/combined answer files per model
    ans_by_model_q: dict[str, dict[str, tuple[dict, str]]] = {}
    for m in sorted({x["model"] for x in v7_rows}):
        files = cl._gen_files_for_model(root, m)
        comb = root / "data" / "answers_combined" / "v1" / m / "answers.jsonl"
        if comb.is_file() and comb not in files:
            files.append(comb)
        qmap: dict[str, tuple[dict, str]] = {}
        for f in files:
            try:
                for line in f.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if cl._classify_answer(r) == "success":
                        q = r.get("question_id")
                        if q and q not in qmap:
                            qmap[q] = (r, str(f.relative_to(root)).replace("\\", "/"))
            except OSError:
                continue
        ans_by_model_q[m] = qmap

    items: list[dict] = []
    for name in sorted(v7_by_name):
        x = v7_by_name[name]
        model, qid = x["model"], x["question_id"]
        if qid.startswith("2026-") or x.get("split") != "main":
            continue
        st = x.get("status")
        if st not in ("pending_glm", "missing_candidate"):
            continue
        has_prior, reason = _has_prior_vercel_eval(name, release, ledger, base=base)
        if has_prior or name in glm_attempted:
            continue

        if st == "pending_glm":
            # Verify via release.candidate if output_cap is None (deferred pair)
            try:
                cand = release.candidate(x, "main")
            except Exception:
                continue
            items.append({
                "name": name,
                "model": model,
                "question_id": qid,
                "source_kind": "deferred_pending_glm",
                "answer_source": "pinned_manifest",
                "max_marks": x.get("max_marks"),
                "candidate": cand,
                "ledger_row": x,
            })
        else:
            rec = ans_by_model_q.get(model, {}).get(qid)
            if not rec:
                continue
            cand, src = rec
            items.append({
                "name": name,
                "model": model,
                "question_id": qid,
                "source_kind": "recovery_missing_candidate",
                "answer_source": src,
                "max_marks": x.get("max_marks"),
                "candidate": cand,
                "ledger_row": x,
            })
    return items


def prepare_first_time_job(release, item: dict, max_tokens_override: int = 4096):
    """Build (ledger_row, candidate, body, est_tokens) for a first-time main pair."""
    x = item["ledger_row"]
    cand = item["candidate"]
    qid = item["question_id"]
    scheme = release.audit.schemes[qid]
    question = release.audit.questions[qid]
    raw_prompt = marker.build_batch_judge_prompt(
        [dict(question=question, scheme=scheme, candidate=cand, items=marker.build_items(scheme))],
        revised=True,
    )
    prompt = source_spans.prompt(raw_prompt, cand["answer"])
    estimate = max(1, len(prompt) // 4)
    # Use standard FRESH_OUTPUT_CAPS under 6000 TPM when it fits; otherwise use Vercel cap (max_tokens_override)
    cap = next((c for c in prod.FRESH_OUTPUT_CAPS if estimate + c <= live.LIMITS["tpm"]), None)
    if cap is None:
        cap = max_tokens_override
    body = gateway.payload_for({
        "model": gateway.MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": cap,
        "response_format": {"type": "json_object"},
        "reasoning_effort": "low",
    }, V3)
    return x, cand, body, estimate


def build_queue_file(root: Path = Path("."), out_path: Path = DEFAULT_QUEUE_PATH, base=None) -> Path:
    root = Path(root)
    items = discover_first_time_main_candidates(root=root, base=base)
    release = live.Release().routed("vercel", V3)
    serializable = []
    for it in items:
        _, cand, body, est = prepare_first_time_job(release, it)
        scheme = release.audit.schemes[it["question_id"]]
        serializable.append({
            "name": it["name"],
            "model": it["model"],
            "question_id": it["question_id"],
            "source_kind": it["source_kind"],
            "answer_source": it["answer_source"],
            "answer_sha256": prod.sha(cand["answer"].encode()),
            "candidate_row_sha256": prod.digest(cand),
            "rubric_sha256": prod.digest(scheme),
            "snapshot": live.PIN,
            "config_version": V3,
            "max_marks": it["max_marks"],
            "est_prompt_tokens": est,
            "max_tokens": body["max_tokens"],
            "reserve_cost_nanodollars": gateway.reserve_cost(body),
        })
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": FIRST_VERSION,
        "phase": FIRST_PHASE,
        "config": V3,
        "count": len(serializable),
        "by_source_kind": dict(Counter(r["source_kind"] for r in serializable)),
        "items": serializable,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out_path


def preflight(config: str = V3, base=None):
    config = gateway.resolve_config(config)
    if config not in gateway.SPAN_CONFIGS:
        raise ValueError("first_eval requires a V3 span config")
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", config)
    route = live.route_root(release, base)
    try:
        with live._FileLock(base / "writer.lock", timeout=0):
            pass
    except Exception as exc:
        raise ValueError("active evaluation worker detected") from exc
    if not live.completed(release, "diagnostic", route):
        raise ValueError("gateway diagnostic required before first-time evaluation")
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


def dry_run_report(root: Path = Path("."), config: str = V3, base=None, limit: int | None = None) -> dict:
    pf = preflight(config, base=base)
    items = discover_first_time_main_candidates(root=root, base=base, ledger=pf["ledger"])
    if limit is not None:
        items = items[:limit]
    total_res = 0
    prepared_names = []
    for it in items:
        _, _, body, _ = prepare_first_time_job(pf["release"], it)
        total_res += gateway.reserve_cost(body)
        prepared_names.append(it["name"])
    return {
        "version": FIRST_VERSION,
        "phase": FIRST_PHASE,
        "config": pf["config"],
        "ready_for_live": len(pf["unresolved_tickets"]) == 0,
        "unresolved_budget_blockers": pf["unresolved_tickets"],
        "eligible_count": len(prepared_names),
        "by_source_kind": dict(Counter(it["source_kind"] for it in items)),
        "eligible_names": prepared_names,
        "estimated_reserve_usd": round(total_res / 1e9, 6),
        "spent_usd": round(pf["spent_usd"], 6),
        "held_usd": round(pf["held_usd"], 6),
        "stop_remaining_usd": round(pf["stop_remaining_usd"], 6),
    }


def run_live(root: Path = Path("."), config: str = V3, base=None, limit: int | None = None,
             sleep_seconds: float = 2.0, send_fn=None) -> dict:
    key = os.environ.get("AI_GATEWAY_API_KEY", "").strip()
    if not key and send_fn is None:
        raise ValueError("AI_GATEWAY_API_KEY is required for --live")
    if send_fn is None:
        send_fn = lambda body: gateway.send(body, key)

    pf = preflight(config, base=base)
    if pf["unresolved_tickets"]:
        raise ValueError(f"blocked by unresolved budget ticket(s): {pf['unresolved_tickets']}")
    release = pf["release"]
    dirs = _first_dirs(release, base=base)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    items = discover_first_time_main_candidates(root=root, base=base, ledger=pf["ledger"])
    if limit is not None:
        items = items[:limit]

    results = []
    for idx, it in enumerate(items):
        name = it["name"]
        ledger = gateway.load_budget()
        prior, reason = _has_prior_vercel_eval(name, release, ledger, base=base)
        if prior:
            results.append({"name": name, "status": "skipped", "reason": reason})
            continue
        prepared = prepare_first_time_job(release, it)
        _, _, body, _ = prepared
        est = gateway.reserve_cost(body)
        spent, held = gateway.budget_totals(ledger)
        if spent + held + est > gateway.STOP_AT:
            print("Stopped: budget stop threshold reached")
            break
        if spent + held + est > gateway.CAP:
            print("Stopped: hard cap reached")
            break

        ticket = _ticket(name, pf["config"])
        req_digest = prod.digest(body)
        receipt = live.receipt("main", name, prepared, release, config=pf["config"])
        gateway.reserve_persisted(ticket, est, phase=FIRST_PHASE, config=pf["config"],
                                  request=req_digest, name=name, version=FIRST_VERSION)
        live.atomic(dirs["inflight"] / f"{name}.json", receipt)
        try:
            response = send_fn(body)
            live.atomic(dirs["responses"] / f"{name}.json", response)
            gateway.verify(response, body, config=pf["config"])
            charge = gateway.usage_cost(response, body)
        except Exception as exc:
            results.append({"name": name, "status": "uncertain", "reason": str(exc)[:120]})
            break

        try:
            status, grade = live.evaluate(release, "main", prepared, response, config=pf["config"])
        except Exception as exc:
            if gateway.is_case_validation_failure(exc):
                gateway.update_ledger(ticket, state=gateway.BILLED_FAILED, amount=charge,
                                      usage=response.get("usage"), reason=str(exc))
                live.freeze(dirs["recovery_queue"] / f"{name}.json",
                            json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                results.append({"name": name, "status": "failed_terminal", "reason": str(exc)[:120]})
            else:
                gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, amount=charge,
                                      usage=response.get("usage"), reason=str(exc))
                live.freeze(dirs["recovery_queue"] / f"{name}.json",
                            json.dumps({"case": name, "status": "ungraded_recovery", "reason": str(exc)}, indent=2).encode())
                (dirs["inflight"] / f"{name}.json").unlink(missing_ok=True)
                results.append({"name": name, "status": "uncertain", "reason": str(exc)[:120]})
            continue

        record = {
            "binding": receipt,
            "provenance": {
                "source_kind": it["source_kind"],
                "answer_source": it["answer_source"],
                "answer_sha256": prod.sha(prepared[1]["answer"].encode()),
                "candidate_row_sha256": prod.digest(prepared[1]),
                "rubric_sha256": prod.digest(release.audit.schemes[it["question_id"]]),
                "snapshot": live.PIN,
                "config_version": pf["config"],
            },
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
        "version": FIRST_VERSION,
        "phase": FIRST_PHASE,
        "processed": len(results),
        "settled": sum(1 for r in results if r.get("status") == "settled"),
        "failed_terminal": sum(1 for r in results if r.get("status") == "failed_terminal"),
        "uncertain": sum(1 for r in results if r.get("status") == "uncertain"),
        "skipped": sum(1 for r in results if r.get("status") == "skipped"),
        "uncertain_reasons": [r.get("reason") for r in results if r.get("status") == "uncertain"],
    }


def reconcile_reserved_case(case_name: str, config: str = V3, base=None) -> dict:
    """Offline-only single-case reconciliation for a reserved provisional_first_main ticket."""
    release = live.Release().routed("vercel", config)
    cfg_name = gateway.resolve_config(config)
    dirs = _first_dirs(release, base=base)
    ticket = _ticket(case_name, cfg_name)
    ledger = gateway.load_budget()
    entry = ledger.get(ticket)
    if not isinstance(entry, dict) or entry.get("state") != "reserved":
        raise ValueError(f"ticket is not in reserved state: {ticket}")
    inflight_path = dirs["inflight"] / f"{case_name}.json"
    resp_path = dirs["responses"] / f"{case_name}.json"
    if resp_path.is_file():
        raw_resp = json.loads(resp_path.read_text(encoding="utf-8"))
        # Pass empty ledger so the currently-reserved case is not filtered out during lookup.
        items = discover_first_time_main_candidates(base=base, ledger={})
        item = next((it for it in items if it["name"] == case_name), None)
        if item is not None:
            prepared = prepare_first_time_job(release, item)
            x, cand, body, _ = prepared
            gateway.verify(raw_resp, body, config=cfg_name)
            charge = gateway.usage_cost(raw_resp, body)
            receipt = json.loads(inflight_path.read_text(encoding="utf-8")) if inflight_path.is_file() else live.receipt("main", case_name, prepared, release, config=cfg_name)
            try:
                status, grade = live.evaluate(release, "main", prepared, raw_resp, config=cfg_name)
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
                    "api_calls": 0, "name": case_name, "phase": FIRST_PHASE, "ticket": ticket,
                    "response_found": True, "state_before": "reserved", "state_after": new_state,
                    "reason": str(exc), "charge_nanodollars": charge,
                    "spent_usd": round(spent / 1e9, 6), "held_usd": round(held / 1e9, 6),
                }
            record = {
                "binding": receipt,
                "provenance": {
                    "source_kind": item["source_kind"],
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
                "api_calls": 0, "name": case_name, "phase": FIRST_PHASE, "ticket": ticket,
                "response_found": True, "state_before": "reserved", "state_after": "settled",
                "charge_nanodollars": charge, "spent_usd": round(spent / 1e9, 6), "held_usd": round(held / 1e9, 6),
            }
    if inflight_path.is_file():
        dirs["retired_inflight"].mkdir(parents=True, exist_ok=True)
        (dirs["retired_inflight"] / f"{case_name}.json").write_bytes(inflight_path.read_bytes())
        inflight_path.unlink(missing_ok=True)
    preserved = int(entry.get("amount") or 0)
    gateway.update_ledger(ticket, state=gateway.UNCERTAIN_TERMINAL, amount=preserved,
                          reason="offline_reconcile_reserved_no_response")
    spent, held = gateway.budget_totals(gateway.load_budget())
    return {
        "api_calls": 0, "name": case_name, "phase": FIRST_PHASE, "ticket": ticket,
        "response_found": False, "state_before": "reserved", "state_after": gateway.UNCERTAIN_TERMINAL,
        "preserved_amount_nanodollars": preserved,
        "spent_usd": round(spent / 1e9, 6), "held_usd": round(held / 1e9, 6),
    }


def main():
    ap = argparse.ArgumentParser(description="First-time V3 Vercel GLM evaluator (main split only)")
    ap.add_argument("--config", default=V3)
    ap.add_argument("--dry-run", action="store_true", default=True)
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--write-queue", action="store_true")
    ap.add_argument("--reconcile-reserved", action="store_true")
    ap.add_argument("--case", default=None)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--sleep", type=float, default=2.0)
    args = ap.parse_args()
    if args.live:
        args.dry_run = False

    config = gateway.resolve_config(args.config)
    if args.reconcile_reserved:
        if not args.case:
            raise SystemExit("--case is required with --reconcile-reserved")
        print(json.dumps(reconcile_reserved_case(args.case, config=config), indent=2))
        return 0
    if args.write_queue:
        p = build_queue_file()
        print(f"Wrote queue: {p}")
        return 0
    if args.status:
        release = live.Release().routed("vercel", config)
        dirs = _first_dirs(release)
        comp = len(list(dirs["completed"].glob("*.json"))) if dirs["completed"].is_dir() else 0
        ledger = gateway.load_budget()
        entries = {t: e for t, e in ledger.items() if e.get("phase") == FIRST_PHASE}
        spent, held = gateway.budget_totals(ledger)
        print(json.dumps({
            "phase": FIRST_PHASE,
            "first_completed": comp,
            "first_ledger_entries": len(entries),
            "first_states": dict(Counter(e.get("state") for e in entries.values())),
            "spent_usd": round(spent / 1e9, 6),
            "held_usd": round(held / 1e9, 6),
        }, indent=2, sort_keys=True))
        return 0
    if args.dry_run:
        print(json.dumps(dry_run_report(config=config, limit=args.limit), indent=2, sort_keys=True))
        return 0
    print(json.dumps(run_live(config=config, limit=args.limit, sleep_seconds=args.sleep), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
