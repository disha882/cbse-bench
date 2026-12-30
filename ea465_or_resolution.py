"""Offline OR-question resolution (max(a, b) policy) for saved V3 GLM checkpoints.

Reads saved checkpoints in provisional/main/completed and
provisional_heldout/heldout/completed without modifying any original files,
answers, grades, checkpoints, or running workers.

Uses auto_marker.apply_rules(..., verified_or=True) semantics on
`both_attempted` cases (which already have step-level evaluations for both
choice 'a' and choice 'b') to compute max(marks_a, marks_b) offline ($0 cost).
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import ea465_live as live
import ea465_v3_heldout_eval as he
import production_v6 as prod

DEFAULT_OUT_PATH = Path("data/consolidated/or_max_resolution_v1.json")


def resolve_or_max_from_grade(grade: dict) -> tuple[bool, float | None, str]:
    """Resolve a saved `both_attempted` grade using max(marks_a, marks_b).

    Returns (resolved_ok, resolved_marks, reason).
    """
    if not isinstance(grade, dict):
        return False, None, "invalid_grade"
    alt_status = grade.get("alternative_status")
    if alt_status != "both_attempted":
        return False, None, f"not_both_attempted:{alt_status}"
    scores = grade.get("alternative_scores")
    if not isinstance(scores, dict) or not scores:
        return False, None, "missing_alternative_scores"
    max_marks = grade.get("max_marks")
    if not isinstance(max_marks, (int, float)) or max_marks <= 0:
        return False, None, "invalid_max_marks"

    base_marks = grade.get("provisional_marks")
    if not isinstance(base_marks, (int, float)):
        base_marks = 0.0
    best_alt = max(float(v) for v in scores.values() if isinstance(v, (int, float)))
    resolved = round(max(0.0, min(float(max_marks), float(base_marks) + best_alt)), 4)
    return True, resolved, "resolved_max_ab"


def _scan_completed_dirs(comp_dirs: list[Path], exclusions: set[str]) -> dict:
    by_model: dict[str, dict] = defaultdict(lambda: {
        "valid_existing_n": 0,
        "or_both_attempted_resolved_n": 0,
        "or_both_attempted_marks": 0.0,
        "or_both_attempted_possible": 0.0,
        "or_other_mr_n": 0,
        "non_or_mr_n": 0,
        "excluded_defective_n": 0,
    })
    stats = Counter()
    resolved_items = []
    seen_stems: set[str] = set()

    for comp_dir in comp_dirs:
        if not comp_dir.is_dir():
            continue
        for fp in sorted(comp_dir.glob("*.json")):
            if "__" not in fp.stem or fp.stem in seen_stems:
                continue
            seen_stems.add(fp.stem)
            model, qid = fp.stem.split("__", 1)
            try:
                rec = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                stats["unreadable"] += 1
                continue
            if qid in exclusions:
                stats["excluded_defective"] += 1
                by_model[model]["excluded_defective_n"] += 1
                continue

            st = rec.get("status")
            g = rec.get("grade") or {}
            if st == "valid":
                stats["valid_existing"] += 1
                by_model[model]["valid_existing_n"] += 1
                continue
            if st != "manual_review":
                stats[f"other_{st}"] += 1
                continue

            alt = g.get("alternative_status")
            if alt == "both_attempted":
                ok, marks, reason = resolve_or_max_from_grade(g)
                if ok and marks is not None:
                    stats["or_both_attempted_resolved"] += 1
                    by_model[model]["or_both_attempted_resolved_n"] += 1
                    by_model[model]["or_both_attempted_marks"] += marks
                    by_model[model]["or_both_attempted_possible"] += float(g["max_marks"])
                    resolved_items.append({
                        "name": fp.stem,
                        "model": model,
                        "question_id": qid,
                        "resolved_marks": marks,
                        "max_marks": float(g["max_marks"]),
                        "alternative_scores": g.get("alternative_scores"),
                    })
                else:
                    stats[f"or_both_unresolved:{reason}"] += 1
                    by_model[model]["or_other_mr_n"] += 1
            elif alt:
                stats[f"or_other_{alt}"] += 1
                by_model[model]["or_other_mr_n"] += 1
            else:
                stats["non_or_manual_review"] += 1
                by_model[model]["non_or_mr_n"] += 1

    for m, d in by_model.items():
        d["or_both_attempted_marks"] = round(d["or_both_attempted_marks"], 2)
        d["or_both_attempted_possible"] = round(d["or_both_attempted_possible"], 2)
    return {"stats": dict(sorted(stats.items())), "by_model": dict(sorted(by_model.items())), "resolved_items": resolved_items}


def compute_or_max_report(root: Path = Path("."), base=None) -> dict:
    root = Path(root)
    base = live.LIVE if base is None else Path(base)
    excl_path = root / "data" / "consolidated" / "comparison_exclusions_v1.json"
    exclusions = set()
    if excl_path.is_file():
        data = json.loads(excl_path.read_text(encoding="utf-8"))
        exclusions = set((data.get("excluded_questions") or {}).keys())

    v3_root = base / "vercel" / he.V3
    main_res = _scan_completed_dirs([
        v3_root / "provisional" / "main" / "completed",
        v3_root / "provisional_retry" / "main" / "completed",
        v3_root / "provisional_main_mr" / "main" / "completed",
        v3_root / "provisional_first" / "main" / "completed",
        v3_root / "provisional_minimax_main" / "main" / "completed",
    ], exclusions)
    held_res = _scan_completed_dirs([
        v3_root / "provisional_heldout" / "heldout" / "completed",
        v3_root / "provisional_heldout_det_mr" / "heldout" / "completed",
        v3_root / "provisional_heldout_retry" / "heldout" / "completed",
        v3_root / "provisional_minimax_heldout" / "heldout" / "completed",
    ], exclusions)
    return {
        "version": "or_max_resolution_v1",
        "policy": "max(marks_a, marks_b) on both_attempted OR questions (offline from saved step evaluations; original checkpoints preserved)",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "main_2022_2025": main_res,
        "heldout_2026": held_res,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline OR-max(a,b) resolution report (read-only on checkpoints)")
    ap.add_argument("--out", default=str(DEFAULT_OUT_PATH))
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    rep = compute_or_max_report()
    if args.write:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(f"Wrote {p}")
    summary = {
        "version": rep["version"],
        "main_stats": rep["main_2022_2025"]["stats"],
        "heldout_2026_stats": rep["heldout_2026"]["stats"],
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
