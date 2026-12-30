"""Additive, read-only queue builder for 2026 held-out pairs outside pending_glm.

Targets ONLY 2026 held-out pairs in the V7 heldout ledger with status
'valid' (deterministic) or 'manual_review' that:
- Have a verified usable candidate answer and official marking scheme
- Have NEVER been attempted by GLM 5.3 Flash through any provider
- Are NOT in comparison_exclusions_v1.json (confirmed incomplete/defective)
- Fit within the V3 span safe token budget (LIMITS["tpm"])

Preserves 2026 split isolation, flags previously_exposed_in_pilot questions,
and never modifies the running worker, its queue, answers, grades, checkpoints,
or billing records.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import auto_marker as marker
import ea465_live as live
import ea465_source_spans as source_spans
import ea465_v3_first_eval as fe
import ea465_v3_heldout_eval as he
import ea465_vercel as gateway
import production_v6 as prod
from ea465_candidates import ROOT as CAND_ROOT

QUEUE_VERSION = "heldout_2026_det_mr_glm_queue_v1"
DEFAULT_OUT_PATH = Path("data/consolidated/heldout_2026_det_mr_glm_queue_v1.json")


def _load_verified_candidate(release, x: dict) -> dict:
    qid, model = x["question_id"], x["model"]
    row = release.selected[model, qid]
    a = row["selected"]
    if row["split"] != "heldout" or x.get("split") != "heldout":
        raise ValueError("non_heldout_split")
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
    if marker.is_blank_answer(cand.get("answer", "")):
        raise ValueError("blank_candidate_answer")
    return cand


def build_det_mr_heldout_queue(root: Path = Path("."), base=None, ledger: dict | None = None) -> dict:
    root = Path(root)
    base = live.LIVE if base is None else Path(base)
    release = live.Release().routed("vercel", he.V3)
    if ledger is None:
        ledger = gateway.load_budget()

    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.is_file() else {"models": []}
    model_meta = {m["key"]: m for m in reg.get("models", [])}
    glm_attempted = fe._all_glm_attempted_pairs(root, model_meta, ledger, base)
    exposed = set(release.summary.get("previously_exposed_heldout", []))
    runnable_excl, flagged_insp = he._load_heldout_queue_rules(root)

    held_path = CAND_ROOT / live.PIN / "heldout" / "ledger.jsonl"
    held_rows = prod.rows(held_path.read_bytes()) if held_path.is_file() else []

    stats = Counter()
    eligible: list[dict] = []
    excluded: list[dict] = []
    per_model = defaultdict(lambda: {"eligible": 0, "deterministic": 0, "manual_review": 0, "exposed": 0, "reserve_nanodollars": 0})

    for x in sorted(held_rows, key=lambda r: (r["model"], r["question_id"])):
        st = x.get("status")
        if st not in ("valid", "manual_review"):
            continue
        stats["source_det_mr_rows"] += 1
        model, qid = x["model"], x["question_id"]
        name = f"{model}__{qid}"

        if not qid.startswith("2026-") or x.get("split") != "heldout":
            stats["excluded_non_2026"] += 1
            excluded.append({"name": name, "reason": "non_2026_or_wrong_split"})
            continue
        if qid in runnable_excl:
            stats["excluded_incomplete_question"] += 1
            excluded.append({"name": name, "reason": "confirmed_incomplete_question"})
            continue
        if name in glm_attempted:
            stats["excluded_prior_glm_attempt"] += 1
            excluded.append({"name": name, "reason": "prior_glm_attempt"})
            continue
        prior, prior_src = he._has_prior_heldout_eval(name, release, ledger, base=base)
        if prior:
            stats["excluded_prior_heldout_eval"] += 1
            excluded.append({"name": name, "reason": f"prior_heldout_eval:{prior_src}"})
            continue

        try:
            cand = _load_verified_candidate(release, x)
        except Exception as exc:
            stats["excluded_unusable_candidate"] += 1
            excluded.append({"name": name, "reason": f"unusable_candidate:{exc}"})
            continue

        scheme = release.audit.schemes.get(qid)
        if not scheme or prod.digest(scheme) != x.get("rubric_sha256"):
            stats["excluded_scheme_mismatch"] += 1
            excluded.append({"name": name, "reason": "missing_or_mismatched_scheme"})
            continue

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
            stats["excluded_oversized_prompt"] += 1
            excluded.append({"name": name, "reason": f"exceeds_safe_token_budget:{est}"})
            continue

        raw_body = dict(
            model=prod.JUDGE,
            messages=[dict(role="user", content=prompt)],
            temperature=0,
            max_tokens=cap,
            response_format={"type": "json_object"},
            reasoning_effort="low",
            chat_template_kwargs={"clear_thinking": True},
        )
        body = gateway.payload_for(raw_body, he.V3)
        res_nano = gateway.reserve_cost(body)
        is_exposed = qid in exposed

        stats[f"eligible_{st}"] += 1
        pm = per_model[model]
        pm["eligible"] += 1
        pm["deterministic" if st == "valid" else "manual_review"] += 1
        if is_exposed:
            pm["exposed"] += 1
        pm["reserve_nanodollars"] += res_nano

        eligible.append({
            "name": name,
            "model": model,
            "question_id": qid,
            "v7_status": st,
            "v7_method": x.get("method"),
            "max_marks": x.get("max_marks"),
            "previously_exposed_in_pilot": is_exposed,
            "flagged_for_inspection": qid in flagged_insp,
            "answer_sha256": x.get("answer_sha256"),
            "candidate_sha256": x.get("candidate_sha256"),
            "rubric_sha256": x.get("rubric_sha256"),
            "est_prompt_tokens": est,
            "max_tokens": cap,
            "reserve_cost_nanodollars": res_nano,
        })

    spent, held = gateway.budget_totals(ledger)
    stop_rem = max(0, gateway.STOP_AT - spent - held)
    total_res = sum(it["reserve_cost_nanodollars"] for it in eligible)
    unresolved = [
        (k, v.get("state")) for k, v in ledger.items()
        if isinstance(v, dict) and v.get("state") not in ("settled", gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL)
    ]
    blockers = []
    if unresolved:
        blockers.append(f"unresolved_budget_tickets:{len(unresolved)}")
    if total_res > stop_rem:
        blockers.append(
            f"estimated_reserve_exceeds_stop_remaining (${total_res / 1e9:.6f} > ${stop_rem / 1e9:.6f})"
        )

    return {
        "version": QUEUE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "phase": he.HELDOUT_PHASE,
        "config": he.V3,
        "judge_model": prod.JUDGE,
        "scope": "Additive 2026 held-out queue for pairs outside pending_glm (deterministic valid + manual_review) never attempted by GLM 5.3 Flash.",
        "source_det_mr_count": stats["source_det_mr_rows"],
        "eligible_count": len(eligible),
        "eligible_deterministic_count": stats["eligible_valid"],
        "eligible_manual_review_count": stats["eligible_manual_review"],
        "previously_exposed_count": sum(1 for it in eligible if it["previously_exposed_in_pilot"]),
        "excluded_count": len(excluded),
        "excluded_breakdown": {k: v for k, v in sorted(stats.items()) if k.startswith("excluded_")},
        "per_model_breakdown": {
            m: {
                **d,
                "estimated_reserve_usd": round(d["reserve_nanodollars"] / 1e9, 6),
            }
            for m, d in sorted(per_model.items())
        },
        "budget_snapshot": {
            "spent_usd": round(spent / 1e9, 6),
            "held_usd": round(held / 1e9, 6),
            "stop_at_usd": round(gateway.STOP_AT / 1e9, 6),
            "stop_remaining_usd": round(stop_rem / 1e9, 6),
            "estimated_reserve_usd": round(total_res / 1e9, 6),
            "unresolved_tickets": unresolved,
        },
        "blockers": blockers,
        "items": eligible,
        "excluded_items_sample": excluded[:25],
    }


def write_det_mr_heldout_queue(root: Path = Path("."), out_path: Path = DEFAULT_OUT_PATH, base=None) -> tuple[Path, dict]:
    payload = build_det_mr_heldout_queue(root=root, base=base)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out_path, payload


def main() -> int:
    ap = argparse.ArgumentParser(description="Build additive 2026 det/MR held-out GLM queue (offline, read-only)")
    ap.add_argument("--out", default=str(DEFAULT_OUT_PATH))
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    if args.write:
        p, payload = write_det_mr_heldout_queue(out_path=Path(args.out))
        print(f"Wrote {p} ({payload['eligible_count']} eligible pairs)")
    else:
        payload = build_det_mr_heldout_queue()
    summary = {k: v for k, v in payload.items() if k not in ("items", "excluded_items_sample")}
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
