"""Verify or_max_resolution_v1.json against local official marking schemes and checkpoint integrity.

Read-only on all original checkpoints, grades, answers, and billing records.
Writes only data/consolidated/or_max_verification_v1.json.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import ea465_live as live
import ea465_v3_heldout_eval as he

DEFAULT_IN_PATH = Path("data/consolidated/or_max_resolution_v1.json")
DEFAULT_OUT_PATH = Path("data/consolidated/or_max_verification_v1.json")

OFFICIAL_OR_RULES = {
    ("maths", "2022"): "data/raw/marking_schema/2022/Mathematic_Standard/041_30_4_1_Mathematics (Standard).pdf (Inst. 8: both options -> retain higher-mark answer)",
    ("science", "2022"): "data/raw/marking_schema/2022/science/X_086_31_1_MS_UNSIGNED (3).pdf (Inst. 8: extra question -> retain higher-mark answer)",
    ("sst", "2022"): "data/raw/marking_schema/2022/social science/087_32_1_1_Social Science (14.05.2022).pdf (Inst. 8: extra question -> retain higher-mark answer)",
    ("english", "2023"): "data/raw/marking_schema/2023/English Language _ Literature/J0280A 2-1-1.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("maths", "2023"): "data/raw/marking_schema/2023/Maths_Standard/MS 041_30-1-1 Mathematics 2022-23.pdf (Q1-20: first attempt only; Q21-38: retain higher-mark answer)",
    ("science", "2023"): "data/raw/marking_schema/2023/Science_English_Medium/Science(MS) Set 1.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("sst", "2023"): "data/raw/marking_schema/2023/Social_Science_English_Medium/32-1-1   FINAL.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("english", "2024"): "data/raw/marking_schema/2024/English_Language_Lit/2-1-1.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("maths", "2024"): "data/raw/marking_schema/2024/Mathematics_Standard/Marking scheme 30 4 1.pdf (Q1-20: first attempt only; Q21-38: retain higher-mark answer)",
    ("science", "2024"): "data/raw/marking_schema/2024/Science/science (English) set no. 1.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("sst", "2024"): "data/raw/marking_schema/2024/Social_Science/32-1-1 E.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("english", "2025"): "data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_1_1_.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("maths", "2025"): "data/raw/marking_schema/2025/Math/X_MS_041_Mathematics Standard _30-4-1_2024-25_.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("science", "2025"): "data/raw/marking_schema/2025/Science/X_086_31-1-1 to 3 Science_MS.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("sst", "2025"): "data/raw/marking_schema/2025/Social Science/087 Social Science (English Medium)/X_087_Social Science_MS 32-1-1 E.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("english", "2026"): "data/raw/marking_schema/2026/ENGLISH_LANGUAGE_AND_LITERATURE/184 2_1_1 English (Lang & Lit).pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("maths", "2026"): "data/raw/marking_schema/2026/MATHEMATICS_STANDARD/MS_X_041_Mathematics_30-1-1_2025-26 (1).pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("science", "2026"): "data/raw/marking_schema/2026/SCIENCE/Revised MS X_086_31.4 ALL ENGLISH.pdf (Inst. 9: extra question -> retain higher-mark answer)",
    ("sst", "2026"): "data/raw/marking_schema/2026/SOCIAL_SCIENCE/087_32_4_1_E.pdf (Inst. 9: extra question -> retain higher-mark answer)",
}


def _qnum(qid: str) -> int | None:
    m = re.search(r"-q(\d+)$", qid)
    return int(m.group(1)) if m else None


def _has_branch_evidence(grade: dict, branch: str) -> bool:
    alt_ev = grade.get("alternative_evidence")
    if isinstance(alt_ev, dict) and isinstance(alt_ev.get(branch), list) and len(alt_ev[branch]) > 0:
        return True
    for s in grade.get("per_step_evaluation") or []:
        if str(s.get("choice", "")).lower() == branch and str(s.get("evidence") or "").strip():
            return True
    return False


def verify_or_item(item: dict, rec: dict, scheme_marks: float | None,
                   existing_valid_names: set[str], exclusions: set[str]) -> tuple[str, list[str]]:
    qid = item["question_id"]
    name = item["name"]
    parts = qid.split("-")
    year, subj = parts[0], parts[1]
    reasons: list[str] = []

    if name in existing_valid_names or qid in exclusions:
        reasons.append("overlaps_existing_valid_or_excluded")
        return "overlaps_with_valid_or_excluded", reasons

    rule = OFFICIAL_OR_RULES.get((subj, year))
    if not rule:
        reasons.append("missing_official_rule")
        return "different_or_unverified_or_policy", reasons

    if subj == "maths" and year in ("2023", "2024"):
        qn = _qnum(qid)
        if qn is not None and qn <= 20:
            reasons.append("maths_2023_2024_q1_to_q20_first_attempt_only")
            return "different_or_unverified_or_policy", reasons

    g = rec.get("grade") or {}
    b = rec.get("binding") or {}
    prod_meta = g.get("production") or {}

    # Answer hash present & valid
    cand_hash = b.get("candidate") or prod_meta.get("candidate_sha256")
    if not cand_hash or not isinstance(cand_hash, str) or len(cand_hash) < 16:
        reasons.append("missing_answer_hash")

    # Max marks present & valid
    mm = g.get("max_marks")
    if not isinstance(mm, (int, float)) or mm <= 0:
        reasons.append("missing_or_invalid_max_marks")
    elif scheme_marks is not None and abs(float(mm) - float(scheme_marks)) > 1e-6:
        reasons.append("max_marks_mismatch_with_scheme")

    # Both branch scores present & valid
    alt_scores = g.get("alternative_scores")
    if not isinstance(alt_scores, dict) or "a" not in alt_scores or "b" not in alt_scores:
        reasons.append("missing_branch_scores")
    else:
        for br in ("a", "b"):
            val = alt_scores.get(br)
            if not isinstance(val, (int, float)) or val < 0 or (isinstance(mm, (int, float)) and val > mm + 1e-6):
                reasons.append(f"invalid_branch_score_{br}")

    # Attempt evidence present & valid for both branches
    if not _has_branch_evidence(g, "a") or not _has_branch_evidence(g, "b"):
        reasons.append("missing_or_ambiguous_branch_evidence")

    if any("missing_or_ambiguous" in r or "missing_branch_scores" in r or "invalid_branch_score" in r
           or "missing_answer_hash" in r or "max_marks" in r for r in reasons):
        return "missing_or_ambiguous_evidence", reasons

    return "passes_all_checks", []


def verify_report(root: Path = Path("."), in_path: Path = DEFAULT_IN_PATH, base=None) -> dict:
    root = Path(root)
    base = live.LIVE if base is None else Path(base)
    rep = json.loads(in_path.read_text(encoding="utf-8"))

    # Load marking schemes for max_marks check
    schemes: dict[str, float] = {}
    for ms_path in (root / "data" / "benchmark" / "v3_full2000" / "marking_schemes.jsonl",
                    root / "data" / "benchmark" / "v7_heldout2006" / "marking_schemes.jsonl"):
        if ms_path.is_file():
            for line in ms_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    schemes[row["id"]] = float(row["marks"])

    # Load exclusions
    excl_path = root / "data" / "consolidated" / "comparison_exclusions_v1.json"
    exclusions = set()
    if excl_path.is_file():
        exclusions = set((json.loads(excl_path.read_text(encoding="utf-8")).get("excluded_questions") or {}).keys())

    # Existing valid names in main & heldout checkpoints
    v3_root = base / "vercel" / he.V3
    main_comp = [
        v3_root / "provisional" / "main" / "completed",
        v3_root / "provisional_retry" / "main" / "completed",
        v3_root / "provisional_main_mr" / "main" / "completed",
        v3_root / "provisional_first" / "main" / "completed",
        v3_root / "provisional_minimax_main" / "main" / "completed",
    ]
    held_comp = [
        v3_root / "provisional_heldout" / "heldout" / "completed",
        v3_root / "provisional_heldout_det_mr" / "heldout" / "completed",
        v3_root / "provisional_heldout_retry" / "heldout" / "completed",
        v3_root / "provisional_minimax_heldout" / "heldout" / "completed",
    ]

    def _find_checkpoint(comp_dirs: list[Path], stem: str) -> Path | None:
        for d in comp_dirs:
            fp = d / f"{stem}.json"
            if fp.is_file():
                return fp
        return None

    def _verify_split(items: list[dict], comp_dirs: list[Path]) -> dict:
        counts = Counter()
        fail_reasons = Counter()
        existing_valid = set()
        for comp_dir in comp_dirs:
            if comp_dir.is_dir():
                for fp in comp_dir.glob("*.json"):
                    try:
                        if json.loads(fp.read_text(encoding="utf-8")).get("status") == "valid":
                            existing_valid.add(fp.stem)
                    except Exception:
                        pass

        for it in items:
            fp = _find_checkpoint(comp_dirs, it["name"])
            if fp is None:
                counts["missing_or_ambiguous_evidence"] += 1
                fail_reasons["missing_checkpoint_file"] += 1
                continue
            rec = json.loads(fp.read_text(encoding="utf-8"))
            bucket, reasons = verify_or_item(it, rec, schemes.get(it["question_id"]), existing_valid, exclusions)
            counts[bucket] += 1
            for r in reasons:
                fail_reasons[r] += 1

        return {
            "total_items": len(items),
            "passes_all_checks": counts["passes_all_checks"],
            "missing_or_ambiguous_evidence": counts["missing_or_ambiguous_evidence"],
            "different_or_unverified_or_policy": counts["different_or_unverified_or_policy"],
            "overlaps_with_valid_or_excluded": counts["overlaps_with_valid_or_excluded"],
            "failure_reasons": dict(sorted(fail_reasons.items())),
        }

    main_v = _verify_split(rep["main_2022_2025"]["resolved_items"], main_comp)
    held_v = _verify_split(rep["heldout_2026"]["resolved_items"], held_comp)
    return {
        "version": "or_max_verification_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_report": str(in_path),
        "official_rules_by_subject_year": {f"{s}_{y}": r for (s, y), r in sorted(OFFICIAL_OR_RULES.items())},
        "main_2022_2025": main_v,
        "heldout_2026": held_v,
        "combined_totals": {
            "total_items": main_v["total_items"] + held_v["total_items"],
            "passes_all_checks": main_v["passes_all_checks"] + held_v["passes_all_checks"],
            "missing_or_ambiguous_evidence": main_v["missing_or_ambiguous_evidence"] + held_v["missing_or_ambiguous_evidence"],
            "different_or_unverified_or_policy": main_v["different_or_unverified_or_policy"] + held_v["different_or_unverified_or_policy"],
            "overlaps_with_valid_or_excluded": main_v["overlaps_with_valid_or_excluded"] + held_v["overlaps_with_valid_or_excluded"],
        },
    }


def compute_or_resolved_leaderboard_views(root: Path = Path("."), base=None,
                                          verification_path: Path = DEFAULT_OUT_PATH,
                                          resolution_path: Path = DEFAULT_IN_PATH) -> dict:
    """Compute separate Main & 2026 'OR-resolved, AI-graded' before/after leaderboard views.

    Reads or_max_verification_v1.json and rechecks every saved source checkpoint
    on refresh (answer hash, branch evidence, applicable paper rule, max marks,
    exclusions, and deduplication against already-counted valid grades).
    """
    import cbse_leaderboard as cbse_lb
    import ea465_or_resolution as orr

    root = Path(root)
    base = live.LIVE if base is None else Path(base)
    ver_meta = {}
    if verification_path.is_file():
        try:
            ver_meta = json.loads(verification_path.read_text(encoding="utf-8"))
        except Exception:
            ver_meta = {}
    res_data = {}
    if resolution_path.is_file():
        try:
            res_data = json.loads(resolution_path.read_text(encoding="utf-8"))
        except Exception:
            res_data = {}

    # Load marking schemes and exclusions fresh on refresh
    schemes: dict[str, float] = {}
    for ms_path in (root / "data" / "benchmark" / "v3_full2000" / "marking_schemes.jsonl",
                    root / "data" / "benchmark" / "v7_heldout2006" / "marking_schemes.jsonl"):
        if ms_path.is_file():
            for line in ms_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    schemes[row["id"]] = float(row["marks"])

    excl_path = root / "data" / "consolidated" / "comparison_exclusions_v1.json"
    exclusions = set()
    if excl_path.is_file():
        exclusions = set((json.loads(excl_path.read_text(encoding="utf-8")).get("excluded_questions") or {}).keys())

    # Before baselines (strictly separate Main vs 2026)
    main_before = cbse_lb.compute_combined_glm_leaderboard(root)
    held_before = cbse_lb.compute_heldout_glm_leaderboard(root)

    v3_root = base / "vercel" / he.V3
    main_comp = [
        v3_root / "provisional" / "main" / "completed",
        v3_root / "provisional_retry" / "main" / "completed",
        v3_root / "provisional_main_mr" / "main" / "completed",
        v3_root / "provisional_first" / "main" / "completed",
        v3_root / "provisional_minimax_main" / "main" / "completed",
    ]
    held_comp = [
        v3_root / "provisional_heldout" / "heldout" / "completed",
        v3_root / "provisional_heldout_det_mr" / "heldout" / "completed",
        v3_root / "provisional_heldout_retry" / "heldout" / "completed",
        v3_root / "provisional_minimax_heldout" / "heldout" / "completed",
    ]

    def _build_split_view(before_models: list[dict], items: list[dict], comp_dirs: list[Path], is_heldout: bool) -> dict:
        existing_valid: set[str] = set()
        for comp_dir in comp_dirs:
            if comp_dir.is_dir():
                for fp in comp_dir.glob("*.json"):
                    try:
                        if json.loads(fp.read_text(encoding="utf-8")).get("status") == "valid":
                            existing_valid.add(fp.stem)
                    except Exception:
                        pass
        # Also include any valid names already counted in before_models if not in comp_dir
        seen_or: set[str] = set()
        or_by_model: dict[str, dict] = {}
        recheck_counts = Counter()

        for it in items:
            name = it.get("name", "")
            qid = it.get("question_id", "")
            model = it.get("model", "")
            if is_heldout and not str(qid).startswith("2026-"):
                recheck_counts["wrong_split_rejected"] += 1
                continue
            if (not is_heldout) and str(qid).startswith("2026-"):
                recheck_counts["wrong_split_rejected"] += 1
                continue
            if name in seen_or:
                recheck_counts["duplicate_or_entry"] += 1
                continue
            seen_or.add(name)

            fp = None
            for d in comp_dirs:
                cand_fp = d / f"{name}.json"
                if cand_fp.is_file():
                    fp = cand_fp
                    break
            if fp is None:
                recheck_counts["missing_checkpoint"] += 1
                continue
            rec = json.loads(fp.read_text(encoding="utf-8"))
            bucket, _ = verify_or_item(it, rec, schemes.get(qid), existing_valid, exclusions)
            recheck_counts[bucket] += 1
            if bucket != "passes_all_checks":
                continue
            ok, resolved_marks, _ = orr.resolve_or_max_from_grade(rec.get("grade") or {})
            if not ok or resolved_marks is None:
                recheck_counts["resolve_failed"] += 1
                continue
            mm = float((rec.get("grade") or {}).get("max_marks") or 0.0)
            pm = or_by_model.setdefault(model, {"n": 0, "marks": 0.0, "possible": 0.0})
            pm["n"] += 1
            pm["marks"] += resolved_marks
            pm["possible"] += mm

        rows = []
        for bm in before_models:
            m = bm["model"]
            b_n = bm.get("glm_valid_n", bm.get("scored_n", 0))
            b_marks = float(bm.get("marks", 0.0))
            b_poss = float(bm.get("possible", 0.0))
            b_pct = round(b_marks / b_poss * 100.0, 2) if b_poss > 0 else 0.0

            add = or_by_model.get(m, {"n": 0, "marks": 0.0, "possible": 0.0})
            a_n = b_n + add["n"]
            a_marks = round(b_marks + add["marks"], 2)
            a_poss = round(b_poss + add["possible"], 2)
            a_pct = round(a_marks / a_poss * 100.0, 2) if a_poss > 0 else 0.0
            rows.append({
                "model": m,
                "before_scored_n": b_n,
                "before_marks": round(b_marks, 2),
                "before_possible": round(b_poss, 2),
                "before_pct": b_pct,
                "or_newly_included_n": add["n"],
                "or_marks": round(add["marks"], 2),
                "or_possible": round(add["possible"], 2),
                "after_scored_n": a_n,
                "after_marks": a_marks,
                "after_possible": a_poss,
                "after_pct": a_pct,
                "delta_pct": round(a_pct - b_pct, 2) if (b_poss > 0 and a_poss > 0) else 0.0,
            })
        rows.sort(key=lambda r: (-r["after_pct"], -r["after_scored_n"], r["model"]))
        for idx, r in enumerate(rows, 1):
            r["rank"] = idx
        return {
            "total_or_newly_included": sum(r["or_newly_included_n"] for r in rows),
            "recheck_counts": dict(sorted(recheck_counts.items())),
            "models": rows,
        }

    main_items = (res_data.get("main_2022_2025") or {}).get("resolved_items", [])
    held_items = (res_data.get("heldout_2026") or {}).get("resolved_items", [])
    return {
        "version": "or_resolved_ai_graded_v1",
        "label": "OR-resolved, AI-graded",
        "verification_version": ver_meta.get("version", "or_max_verification_v1"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "main_2022_2025": _build_split_view(main_before.get("models", []), main_items, main_comp, is_heldout=False),
        "heldout_2026": _build_split_view(held_before.get("models", []), held_items, held_comp, is_heldout=True),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify or_max_resolution_v1.json (read-only on checkpoints)")
    ap.add_argument("--in", dest="in_path", default=str(DEFAULT_IN_PATH))
    ap.add_argument("--out", default=str(DEFAULT_OUT_PATH))
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    out = verify_report(in_path=Path(args.in_path))
    if args.write:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, indent=2), encoding="utf-8")
        print(f"Wrote {p}")
    print(json.dumps({k: v for k, v in out.items() if k != "official_rules_by_subject_year"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
