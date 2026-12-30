"""Strict deduplicated (model, question_id) reconciliation across all 20,000 CBSE-Bench pairs.

Read-only on original datasets, answers, grades, checkpoints, and billing records.
Writes data/consolidated/project_reconciliation_v1.json and .md.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import cbse_leaderboard as cbse_lb
import ea465_dashboard as dash
import ea465_live as live
import ea465_or_verification as orv
import ea465_v3_heldout_eval as he
import ea465_vercel as gateway

DEFAULT_JSON_OUT = Path("data/consolidated/project_reconciliation_v1.json")
DEFAULT_MD_OUT = Path("data/consolidated/project_reconciliation_v1.md")


def _audit_human50(root: Path) -> dict:
    p = root / "data" / "teacher_validation" / "internal_human50" / "human_grades.jsonl"
    if not p.is_file():
        return {"exists": False, "raw_lines": 0, "unique_graded": 0}
    lines = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    unique_keys = set()
    graded_keys = set()
    for l in lines:
        try:
            r = json.loads(l)
        except Exception:
            continue
        key = (r.get("evaluated_model_id") or r.get("model"), r.get("question_id"))
        unique_keys.add(key)
        if r.get("review_status") == "graded" and isinstance(r.get("awarded_marks"), (int, float)):
            graded_keys.add(key)
    return {
        "exists": True,
        "target": 50,
        "raw_lines": len(lines),
        "unique_entries": len(unique_keys),
        "unique_graded": len(graded_keys),
        "remaining_for_50": max(0, 50 - len(graded_keys)),
    }


def build_reconciliation(root: Path = Path("."), base=None) -> dict:
    root = Path(root)
    base = live.LIVE if base is None else Path(base)
    ledger = dash.load_master_ledger()
    budget = gateway.load_budget()

    excl_path = root / "data" / "consolidated" / "comparison_exclusions_v1.json"
    excl_data = json.loads(excl_path.read_text(encoding="utf-8")) if excl_path.is_file() else {}
    excluded_qids = set((excl_data.get("excluded_questions") or {}).keys()) | set(
        (excl_data.get("excluded_from_runnable_queue") or {}).keys()
    )

    # 1. Valid GLM pairs (strictly deduplicated)
    main_glm = cbse_lb.compute_combined_glm_leaderboard(root)
    or_views = orv.compute_or_resolved_leaderboard_views(root=root, base=base)

    # Build exact (model, qid) sets from disk for Main GLM, 2026 GLM, OR-resolved, Det, etc.
    v3_root = base / "vercel" / he.V3
    main_glm_valid: set[tuple[str, str]] = set()
    main_glm_mr: set[tuple[str, str]] = set()
    for d in (v3_root / "provisional" / "main" / "completed",
              v3_root / "provisional_retry" / "main" / "completed",
              v3_root / "provisional_first" / "main" / "completed"):
        if d.is_dir():
            for fp in d.glob("*.json"):
                if "__" not in fp.stem:
                    continue
                m, q = fp.stem.split("__", 1)
                if q.startswith("2026-"):
                    continue
                try:
                    st = json.loads(fp.read_text(encoding="utf-8")).get("status")
                except Exception:
                    continue
                if st == "valid":
                    main_glm_valid.add((m, q))
                elif st == "manual_review":
                    main_glm_mr.add((m, q))
    # Add NVIDIA V6.1 compatible valid from combined_glm_leaderboard
    for c in main_glm.get("conflicts", []):
        main_glm_valid.discard((c["model"], c["question_id"]))

    held_glm_valid: set[tuple[str, str]] = set()
    held_glm_mr: set[tuple[str, str]] = set()
    for d in (v3_root / "provisional_heldout" / "heldout" / "completed",
              v3_root / "provisional_heldout_det_mr" / "heldout" / "completed",
              v3_root / "provisional_heldout_retry" / "heldout" / "completed"):
        if d.is_dir():
            for fp in d.glob("*.json"):
                if "__" not in fp.stem:
                    continue
                m, q = fp.stem.split("__", 1)
                if not q.startswith("2026-"):
                    continue
                try:
                    st = json.loads(fp.read_text(encoding="utf-8")).get("status")
                except Exception:
                    continue
                if st == "valid":
                    held_glm_valid.add((m, q))
                elif st == "manual_review":
                    held_glm_mr.add((m, q))

    # Verified OR-resolved sets
    ver_res = json.loads((root / orv.DEFAULT_IN_PATH).read_text(encoding="utf-8")) if (root / orv.DEFAULT_IN_PATH).is_file() else {}
    or_valid_pairs: set[tuple[str, str]] = set()
    for split_k in ("main_2022_2025", "heldout_2026"):
        for it in (ver_res.get(split_k) or {}).get("resolved_items", []):
            or_valid_pairs.add((it["model"], it["question_id"]))

    # Conflicts & uncertain tickets
    conflict_pairs = {(c["model"], c["question_id"]) for c in main_glm.get("conflicts", [])}
    uncertain_pairs = set()
    for k, v in budget.items():
        if isinstance(v, dict) and v.get("state") == gateway.UNCERTAIN_TERMINAL:
            pair = k.rsplit("/", 1)[-1]
            if "__" in pair:
                m, q = pair.split("__", 1)
                uncertain_pairs.add((m, q))

    # Reconcile every one of the 20,000 master-ledger pairs into ONE mutually exclusive bucket
    split_buckets = {"main": Counter(), "heldout": Counter()}
    per_model: dict[str, Counter] = defaultdict(Counter)
    v7_ai_in_auth = Counter()

    for _, row in ledger.items():
        m = row.get("model")
        q = row.get("question_id")
        sp = row.get("split")
        pair = (m, q)
        pstatus = dash.get_primary_status(row)

        if pstatus == "authoritative_validated" and row.get("authoritative_method") != "deterministic":
            v7_ai_in_auth[sp] += 1

        if q in excluded_qids:
            bucket = "excluded_defective_question"
        elif pair in conflict_pairs:
            bucket = "conflict_excluded"
        elif (sp == "main" and pair in main_glm_valid) or (sp == "heldout" and pair in held_glm_valid):
            bucket = "valid_glm"
        elif pair in or_valid_pairs:
            bucket = "valid_or_resolved"
        elif pstatus == "authoritative_validated":
            bucket = "valid_deterministic_or_v7_auth"
        elif (sp == "main" and pair in main_glm_mr) or (sp == "heldout" and pair in held_glm_mr) or pstatus in (
            "provisional_manual_review", "manual_review", "historical_manual_review"
        ):
            bucket = "manual_review_unresolved"
        elif pair in uncertain_pairs:
            bucket = "uncertain_terminal"
        elif pstatus == "failed_unresolved":
            bucket = "failed_unresolved"
        elif pstatus == "missing_candidate":
            bucket = "missing_candidate"
        else:
            bucket = "deferred_or_unattempted"

        split_buckets[sp][bucket] += 1
        per_model[m][bucket] += 1

    def _summarize(c: Counter, total: int) -> dict:
        valid_tot = c["valid_glm"] + c["valid_or_resolved"] + c["valid_deterministic_or_v7_auth"]
        return {
            "total_pairs": total,
            "valid_dedup_total": valid_tot,
            "valid_dedup_pct": round(100.0 * valid_tot / total, 2) if total else 0.0,
            "buckets": dict(sorted(c.items())),
        }

    all_counts = split_buckets["main"] + split_buckets["heldout"]
    spent, held = gateway.budget_totals(budget)
    return {
        "version": "project_reconciliation_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_pairs_checked": sum(all_counts.values()),
        "main_2022_2025": _summarize(split_buckets["main"], 16700),
        "heldout_2026": _summarize(split_buckets["heldout"], 3300),
        "overall_20000": _summarize(all_counts, 20000),
        "v7_authoritative_non_deterministic_note": dict(v7_ai_in_auth),
        "per_model": {m: dict(sorted(c.items())) for m, c in sorted(per_model.items())},
        "teacher_human50": _audit_human50(root),
        "budget_snapshot": {
            "spent_usd": round(spent / 1e9, 6),
            "held_usd": round(held / 1e9, 6),
            "stop_remaining_usd": round(max(0, gateway.STOP_AT - spent - held) / 1e9, 6),
        },
    }


def _to_markdown(rep: dict) -> str:
    ov = rep["overall_20000"]
    mn = rep["main_2022_2025"]
    hd = rep["heldout_2026"]
    h50 = rep["teacher_human50"]
    lines = [
        "# CBSE-Bench Deduplicated Reconciliation (`project_reconciliation_v1`)",
        "",
        f"**Generated:** `{rep['generated_at']}`  ",
        f"**Total unique `(model, question_id)` pairs checked:** `{rep['total_pairs_checked']}`",
        "",
        "## Summary (Mutually Exclusive, Zero Double-Counting)",
        "",
        f"- **Overall Valid Numerical Grades:** `{ov['valid_dedup_total']} / {ov['total_pairs']}` (**`{ov['valid_dedup_pct']}%`**)",
        f"  - **Main (2022–2025):** `{mn['valid_dedup_total']} / {mn['total_pairs']}` (**`{mn['valid_dedup_pct']}%`**)",
        f"  - **2026 Held-out:** `{hd['valid_dedup_total']} / {hd['total_pairs']}` (**`{hd['valid_dedup_pct']}%`**)",
        f"- **Teacher 50-Answer Study (`human_grades.jsonl`):** `{h50['unique_graded']} / {h50['target']}` unique graded (`{h50['raw_lines']}` raw lines, `{h50['remaining_for_50']}` remaining)",
        f"- **Budget:** `${rep['budget_snapshot']['spent_usd']}` spent, `${rep['budget_snapshot']['held_usd']}` held, `${rep['budget_snapshot']['stop_remaining_usd']}` remaining before `$4.25` stop-at",
        "",
        "## Bucket Breakdown",
        "",
        "| Bucket | Main (16,700) | 2026 Held-out (3,300) | Total (20,000) |",
        "|---|---:|---:|---:|",
    ]
    all_keys = sorted(set(mn["buckets"]) | set(hd["buckets"]))
    for k in all_keys:
        lines.append(f"| `{k}` | {mn['buckets'].get(k, 0)} | {hd['buckets'].get(k, 0)} | {ov['buckets'].get(k, 0)} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Strict deduplicated 20,000-pair reconciliation")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    rep = build_reconciliation()
    if args.write:
        DEFAULT_JSON_OUT.parent.mkdir(parents=True, exist_ok=True)
        DEFAULT_JSON_OUT.write_text(json.dumps(rep, indent=2), encoding="utf-8")
        DEFAULT_MD_OUT.write_text(_to_markdown(rep), encoding="utf-8")
        print(f"Wrote {DEFAULT_JSON_OUT} and {DEFAULT_MD_OUT}")
    print(json.dumps({k: v for k, v in rep.items() if k != "per_model"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
