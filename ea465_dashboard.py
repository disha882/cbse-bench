"""Shared V7 presentation for both Streamlit entry points."""
import streamlit as st
import ea465_vercel as gateway
import copy
import json
from pathlib import Path

from ea465_live import (Release, PIN, LIVE, completed, pilot_report,
                        receipt, route_root, require_pilot)
import cbse_leaderboard as cbse_lb

COMBINED_GLM_CACHE_PATH = Path("data/leaderboard/v1/combined_glm_leaderboard.json")
HELDOUT_GLM_CACHE_PATH = Path("data/leaderboard/v1/heldout_glm_leaderboard.json")
_GLM_MEM_CACHE: dict[tuple, dict] = {}

# --- Master ledger data paths ---
MASTER_LEDGER_PATH = Path("data/consolidated/verified_phase2/master_ledger.json")
MODEL_SUMMARY_PATH = Path("data/consolidated/verified_phase2/model_summary.json")
SUBJECT_SUMMARY_PATH = Path("data/consolidated/verified_phase2/subject_summary.json")

# --- Load master ledger data ---
@st.cache_data
def load_master_ledger():
    with open(MASTER_LEDGER_PATH, encoding="utf-8") as f:
        data = json.load(f)
    return data["master_ledger"]

@st.cache_data
def load_model_summary():
    if MODEL_SUMMARY_PATH.exists():
        with open(MODEL_SUMMARY_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("model_summary", {})
    return {}

@st.cache_data
def load_subject_summary():
    if SUBJECT_SUMMARY_PATH.exists():
        with open(SUBJECT_SUMMARY_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("subject_summary", {})
    return {}


# Status categories with display labels and colors
status_categories = [
    ("authoritative_validated", "Authoritative Validated", "#2ecc71"),
    ("provisional_valid", "Provisional Valid", "#3498db"),
    ("provisional_manual_review", "Provisional Manual Review", "#3498db"),
    ("manual_review", "Manual Review", "#e67e22"),
    ("historical_compatible_valid", "Historical Compatible Valid", "#95a5a6"),
    ("historical_manual_review", "Historical Manual Review", "#95a5a6"),
    ("failed_unresolved", "Failed Unresolved", "#e74c3c"),
    ("missing_candidate", "Missing Candidate", "#e74c3c"),
    ("deferred", "Deferred", "#f1c40f"),
    ("unattempted", "Unattempted", "#95a5a6"),
]


def get_primary_status(record):
    """Return the primary status for a ledger record, based on priority order.

    Priority order (higher priority first):
    authoritative_validated > provisional_valid > provisional_manual_review >
    manual_review > historical_compatible_valid > historical_manual_review >
    failed_unresolved > missing_candidate > deferred > unattempted
    """
    for code, _, _ in status_categories:
        if record.get(code):
            return code
    return None


def compute_grace_common_qids(ledger, split: str | None = None, min_models: int = 9) -> set[str]:
    """Return question IDs with authoritative_validated or provisional_valid grades for >= min_models.

    Used strictly for Common Set display; Master Ledger totals must always use raw compute_status_counts.
    """
    from collections import defaultdict

    q_models: dict[str, set[str]] = defaultdict(set)
    for key, record in ledger.items():
        if split is not None:
            rec_split = record.get("split")
            if rec_split is None:
                rec_split = "heldout" if "__2026-" in key else "main"
            if rec_split != split:
                continue
        primary = get_primary_status(record)
        if primary in ("authoritative_validated", "provisional_valid"):
            qid = record.get("question_id") or (key.split("__", 1)[1] if "__" in key else None)
            model = record.get("model") or (key.split("__", 1)[0] if "__" in key else None)
            if qid and model:
                q_models[qid].add(model)
    return {qid for qid, models in q_models.items() if len(models) >= min_models}


def compute_status_counts(ledger, split: str | None = None, grace_period: bool = False):
    """Compute primary status counts from a ledger dictionary, optionally filtered by split ('main' or 'heldout').

    Note: grace_period is accepted for API symmetry with Common Set filtering, but Master Ledger
    counts and total_pairs always remain strictly accurate to the raw status counts.

    Returns:
        tuple: (status_counts, total_pairs, multi_status_count)
            - status_counts: dict mapping status code to primary status count
            - total_pairs: total unique pairs in the selected scope
            - multi_status_count: pairs with multiple status flags (data integrity warning)
    """
    _ = grace_period  # Master Ledger totals are never altered by the 9/10 Common Set grace period.
    counts = {code: 0 for code, _, _ in status_categories}
    multi_status_count = 0
    total_pairs = 0

    for key, record in ledger.items():
        if split is not None:
            rec_split = record.get("split")
            if rec_split is None:
                rec_split = "heldout" if "__2026-" in key else "main"
            if rec_split != split:
                continue
        total_pairs += 1
        primary = get_primary_status(record)
        if primary:
            counts[primary] += 1

        # Check for multiple status flags (count as secondary metadata)
        active_statuses = [code for code, _, _ in status_categories if record.get(code)]
        if len(active_statuses) > 1:
            multi_status_count += 1

    return counts, total_pairs, multi_status_count


def checkpoint_versions(release, mode, root):
    """Split checkpoints into current-config names and incompatible historical ones.

    Display-only helper. Live execution still calls completed() with no name
    filter, so stale checkpoints are rejected there exactly as before.
    """
    current, historical = [], []
    for f in sorted((root / mode / "completed").glob("*.json")):
        name = f.stem
        try:
            row = json.loads(f.read_bytes())
        except (OSError, UnicodeError, json.JSONDecodeError):
            historical.append((name, "malformed"))
            continue
        version = (row.get("binding") or {}).get("config_version") or "legacy"
        try:
            matches = (name in release.jobs[mode] and
                       row["binding"] == receipt(mode, name, release.prepare(mode, name),
                                                 release=release))
        except (KeyError, TypeError, ValueError):
            matches = False
        (current if matches else historical).append((name, version))
    return current, historical


def validated_checkpoints(release, mode, root, names):
    """Replay-validate selected checkpoints one by one; return (done, rejected)."""
    done, rejected = {}, []
    for name in names:
        try:
            done.update(completed(release, mode, root, names={name}))
        except (KeyError, TypeError, ValueError):
            rejected.append(name)
    return done, rejected


def display_coverage(release, splits):
    """Aggregate only current, replay-valid checkpoints for dashboard display.

    Stale records are reported to the UI and excluded. Live evaluation keeps
    using ea465_live.merged()/completed(), which reject any stale checkpoint.
    """
    summary = copy.deepcopy(release.summary)
    excluded = []
    metadata = {}
    for split in splits:
        selected = {}
        duplicates = set()
        sources = [(provider, release.routed(provider)) for provider in ("nvidia", "beatapi")]
        vercel_root = LIVE / "vercel"
        if vercel_root.exists():
            for folder in sorted(vercel_root.iterdir()):
                if folder.is_dir():
                    try:
                        config = gateway.resolve_config(folder.name)
                    except ValueError:
                        continue
                    sources.append(("vercel:" + config, release.routed("vercel", config)))
        provenance = {}
        for source, route in sources:
            root = route_root(route, LIVE)
            if route.provider == "vercel" and (root / split / "completed").exists():
                try:
                    require_pilot(route, LIVE)
                except (OSError, KeyError, TypeError, ValueError):
                    excluded.append((source, split, "pilot gate", "unverified"))
                    continue
            names, historical = checkpoint_versions(route, split, root)
            excluded.extend((source, split, name, version) for name, version in historical)
            done, rejected = validated_checkpoints(route, split, root,
                                                    [name for name, _ in names])
            excluded.extend((source, split, name, "replay") for name in rejected)
            for name, row in done.items():
                if name in selected:
                    excluded.append((source, split, name, "duplicate provider record"))
                    selected.pop(name, None)
                    provenance.pop(name, None)
                    duplicates.add(name)
                elif name not in duplicates:
                    selected[name] = row
                    provenance[name] = source
        from ea465_vercel_batch import production_rows, VERSION
        if (LIVE / "vercel" / VERSION / split / "completed").exists():
            try:
                batches = production_rows(release.routed("vercel"), LIVE, split)
            except (OSError, ValueError, TypeError, KeyError):
                batches = {}
                excluded.append(("vercel", split, "adaptive pilot or checkpoint", "unverified"))
            for name, record in batches.items():
                if name in selected or name in duplicates:
                    selected.pop(name, None)
                    provenance.pop(name, None)
                    excluded.append(("vercel", split, name, "duplicate adaptive grade"))
                else:
                    selected[name] = record
                    provenance[name] = "vercel:adaptive_batch"
        if split == "main":
            from ea465_vercel_concurrent import production_rows as concurrent_rows
            from ea465_vercel_concurrent import JUDGE_CONFIG as concurrent_judge_config
            from ea465_vercel_concurrent import VERSION as concurrent_version
            if (LIVE / "vercel" / concurrent_version / "main" / "completed").exists():
                try:
                    concurrent = concurrent_rows(release.routed("vercel", concurrent_judge_config), LIVE)
                except (OSError, ValueError, TypeError, KeyError):
                    concurrent = {}
                    excluded.append(("vercel", split, "concurrent checkpoint", "unverified"))
                for name, record in concurrent.items():
                    if name in selected or name in duplicates:
                        selected.pop(name, None)
                        provenance.pop(name, None)
                        excluded.append(("vercel", split, name, "duplicate concurrent grade"))
                    else:
                        selected[name] = record
                        provenance[name] = "vercel:" + concurrent_version
        # Overlay provisional Vercel V3 grades on disk so Pending GLM reflects actual remaining work
        prov_dirs = (
            ("provisional", "provisional_first", "provisional_main_mr", "provisional_minimax_main", "provisional_retry")
            if split == "main"
            else ("provisional_heldout", "provisional_heldout_det_mr", "provisional_heldout_retry", "provisional_minimax_heldout")
        )
        v3_base = LIVE / "vercel" / "boundless_reasoning_low_v3_spans_v1"
        for pdir_name in prov_dirs:
            comp_dir = v3_base / pdir_name / split / "completed"
            if not comp_dir.is_dir():
                continue
            for f in sorted(comp_dir.glob("*.json")):
                name = f.stem
                if name in selected or name in duplicates or name not in release.jobs[split]:
                    continue
                try:
                    rec = json.loads(f.read_bytes())
                except (OSError, UnicodeError, json.JSONDecodeError):
                    continue
                st_val = str(rec.get("status") or "")
                if st_val in ("valid", "manual_review", "failed"):
                    selected[name] = rec
                    provenance[name] = f"vercel:{pdir_name}"
        metadata[split] = {"provider_grades": {}, "failed_requests": {},
                           "failed_by_model": {}}
        for name, row in selected.items():
            job = release.jobs[split][name]
            model = summary["splits"][split][job["model"]]
            if model["counts"].get("pending_glm", 0) > 0:
                model["counts"]["pending_glm"] -= 1
            model["counts"][row["status"]] = model["counts"].get(row["status"], 0) + 1
            if row["status"] == "valid":
                source = provenance[name]
                counts = metadata[split]["provider_grades"]
                counts[source] = counts.get(source, 0) + 1
                grade_obj = row.get("grade") or row
                model["earned"] += float(grade_obj.get("awarded_marks") or 0.0)
                model["covered_marks"] += job["max_marks"]
                methods = model.setdefault("methods", {})
                methods["ai_judge"] = methods.get("ai_judge", 0) + 1
        for ticket, item in gateway.load_budget().items():
            if item.get("phase") != split or item.get("state") not in (
                    gateway.BILLED_FAILED, gateway.UNCERTAIN_TERMINAL):
                continue
            parts = ticket.split("/")
            if len(parts) != 4 or parts[0] != PIN or parts[2] != split:
                continue
            source = "vercel:" + parts[1]
            counts = metadata[split]["failed_requests"]
            counts[source] = counts.get(source, 0) + 1
            job = release.jobs[split].get(parts[3])
            if job:
                by_model = metadata[split]["failed_by_model"]
                model = job["model"]
                by_model[model] = by_model.get(model, 0) + 1
    summary["dashboard_live"] = metadata
    return summary, excluded


from contextlib import nullcontext


def _expander(st_obj, label: str, expanded: bool = False):
    fn = getattr(st_obj, "expander", None)
    return fn(label, expanded=expanded) if callable(fn) else nullcontext()


def _container(st_obj):
    fn = getattr(st_obj, "container", None)
    return fn() if callable(fn) else nullcontext()


def _status_indicator(
    glm_n: int,
    det_n: int,
    or_n: int,
    has_scored: bool = True,
    failed_n: int = 0,
) -> tuple[str, str]:
    """Return (single-dot status indicator, full methodology label)."""
    if not has_scored or (glm_n == 0 and det_n == 0 and or_n == 0):
        if failed_n > 0:
            return "🔴", "Failed / No valid grades"
        return "⚪", "Pending / No grades yet"
    ai_parts = []
    if glm_n > 0:
        ai_parts.append("GLM")
    if or_n > 0:
        ai_parts.append("OR")
    if ai_parts and det_n > 0:
        return "🟢", f"AI-graded ({' + '.join(ai_parts)}) + Det"
    if ai_parts:
        return "🔵", f"AI-graded ({' + '.join(ai_parts)})"
    return "🟡", "Deterministic"


STATUS_LEGEND = "Status: 🟢 AI + Det · 🔵 AI-graded · 🟡 Deterministic · ⚪ Pending · 🔴 Failed"


DEFAULT_MIN_MEM_QUESTIONS = 20


def compute_memorization_index(
    main_pct: float | None,
    heldout_pct: float | None,
    main_n: int,
    heldout_n: int,
    min_questions: int = DEFAULT_MIN_MEM_QUESTIONS,
) -> float | None:
    """Compute Held-out / Main score ratio when both splits have statistically significant coverage."""
    if (
        main_pct is None
        or heldout_pct is None
        or main_pct <= 0
        or main_n < min_questions
        or heldout_n < min_questions
    ):
        return None
    return round(float(heldout_pct) / float(main_pct), 3)


def _mem_risk_cell_style(val) -> str:
    """Conditional formatting for Mem-Risk Index: <0.70 red, <0.85 yellow, >=0.85 green."""
    if val is None or (isinstance(val, float) and val != val):
        return ""
    try:
        v = float(val)
    except (TypeError, ValueError):
        return ""
    if v < 0.70:
        return "background-color: #fde8e8; color: #9b1c1c; font-weight: 700;"
    if v < 0.85:
        return "background-color: #fef3c7; color: #92400e; font-weight: 700;"
    return "background-color: #ecfdf5; color: #065f46;"


def _render_leaderboard_table(
    st_obj,
    rows: list[dict],
    score_col: str = "Score %",
    total_col: str = "Total (N)",
    status_col: str = "Status",
) -> None:
    """Render a clean, readable leaderboard table inside st.container with column_config & Score % gradient."""
    cc = getattr(st_obj, "column_config", None)
    with _container(st_obj):
        if cc is None or not rows:
            st_obj.dataframe(rows, width="stretch", hide_index=True)
            return

        import pandas as pd

        df = pd.DataFrame(rows)
        col_cfg = {}
        if "Rank" in df.columns:
            col_cfg["Rank"] = cc.NumberColumn("Rank", width="small", pinned=True, format="%d")
        if "Model" in df.columns:
            col_cfg["Model"] = cc.TextColumn("Model", width="large", pinned=True)
        if score_col in df.columns:
            col_cfg[score_col] = cc.NumberColumn(
                score_col,
                width="small",
                format="%.2f%%",
                help="Percentage of available marks earned across evaluated questions",
            )
        for split_col, split_help in (
            ("Main %", "Percentage of marks earned on Main (2022–2025) questions"),
            ("2026 %", "Percentage of marks earned on 2026 Held-out questions"),
        ):
            if split_col in df.columns:
                col_cfg[split_col] = cc.NumberColumn(
                    split_col,
                    width="small",
                    format="%.2f%%",
                    help=split_help,
                )
        if "Delta (2026−Main)" in df.columns:
            col_cfg["Delta (2026−Main)"] = cc.NumberColumn(
                "Delta (2026−Main)",
                width="small",
                format="%+.2f pp",
                help="Percentage-point change from Main (2022–2025) to 2026 Held-out",
            )
        if "Mem-Risk Index" in df.columns:
            col_cfg["Mem-Risk Index"] = cc.NumberColumn(
                "Mem-Risk Index",
                width="small",
                format="%.3f",
                help="Held-out / Main score ratio (<0.85 moderate risk in yellow; <0.70 high risk in red)",
            )
        if "Common Set Count" in df.columns:
            col_cfg["Common Set Count"] = cc.NumberColumn(
                "Common Set Count",
                width="small",
                format="%d",
                help="Evaluated questions in the 9-of-10 grace-period Common Set",
            )
        if total_col in df.columns:
            col_cfg[total_col] = cc.TextColumn(
                total_col,
                width="small",
                help="Evaluated questions / eligible questions",
            )
        if status_col in df.columns:
            col_cfg[status_col] = cc.TextColumn(
                status_col,
                width="small",
                help=STATUS_LEGEND,
            )

        styler = df.style
        right_cols = [
            c for c in ("Rank", score_col, "Main %", "2026 %", "Delta (2026−Main)", "Mem-Risk Index", "Common Set Count", total_col)
            if c in df.columns
        ]
        if right_cols:
            styler = styler.set_properties(subset=right_cols, **{"text-align": "right"})
        if "Model" in df.columns:
            styler = styler.set_properties(subset=["Model"], **{"text-align": "left", "font-weight": "600"})
        if status_col in df.columns:
            styler = styler.set_properties(subset=[status_col], **{"text-align": "center"})

        fmt_map = {}
        if "Rank" in df.columns:
            fmt_map["Rank"] = "{:.0f}"
        for pct_col in ("Main %", "2026 %"):
            if pct_col in df.columns:
                fmt_map[pct_col] = "{:.2f}%"
        if "Delta (2026−Main)" in df.columns:
            fmt_map["Delta (2026−Main)"] = "{:+.2f} pp"
        if "Common Set Count" in df.columns:
            fmt_map["Common Set Count"] = "{:.0f}"
        for split_col, split_help in (
            ("Main %", "Percentage of marks earned on Main (2022–2025) questions"),
            ("2026 %", "Percentage of marks earned on 2026 Held-out questions"),
        ):
            if split_col in df.columns:
                col_cfg[split_col] = cc.NumberColumn(
                    split_col,
                    width="small",
                    format="%.2f%%",
                    help=split_help,
                )
        if "Delta (2026−Main)" in df.columns:
            col_cfg["Delta (2026−Main)"] = cc.NumberColumn(
                "Delta (2026−Main)",
                width="small",
                format="%+.2f pp",
                help="Percentage-point change from Main (2022–2025) to 2026 Held-out",
            )
        if "Mem-Risk Index" in df.columns:
            styler = styler.map(_mem_risk_cell_style, subset=["Mem-Risk Index"])
            fmt_map["Mem-Risk Index"] = "{:.3f}"
        if score_col in df.columns:
            styler = styler.set_properties(subset=[score_col], **{"font-weight": "600"})
            valid_scores = pd.to_numeric(df[score_col], errors="coerce").dropna()
            if not valid_scores.empty:
                s_min = float(valid_scores.min())
                s_max = float(valid_scores.max())
                vmin = max(0.0, s_min - 5.0) if s_max > s_min else 0.0
                vmax = s_max if s_max > s_min else 100.0
                styler = styler.background_gradient(
                    subset=[score_col],
                    cmap="Blues",
                    vmin=vmin,
                    vmax=vmax,
                )
            fmt_map[score_col] = "{:.2f}%"
        if fmt_map:
            styler = styler.format(fmt_map, na_rep="N/A")

        st_obj.dataframe(styler, width="stretch", hide_index=True, column_config=col_cfg)


def build_cognitive_failure_clusters(
    canonical_models: list[dict],
    glm_data: dict,
    q_meta_map: dict,
) -> list[dict]:
    """Group cognitive failures (awarded_marks < max_marks) by question Type across all models."""
    from collections import defaultdict

    type_stats = defaultdict(
        lambda: {"models": set(), "qids": set(), "failures": 0, "awarded": 0.0, "max": 0.0}
    )
    for m in canonical_models:
        key = m["key"]
        for r in glm_data.get(key, {}).get("by_q", {}).values():
            if not r.get("counts_toward_performance"):
                continue
            qid = r.get("question_id")
            qm = q_meta_map.get(qid, {})
            qtype = qm.get("type") or r.get("type") or "unknown"
            awarded = float(r.get("awarded_marks") or 0.0)
            max_m = float(r.get("max_marks") or 0.0)
            if max_m <= 0:
                continue
            bucket = type_stats[str(qtype)]
            bucket["models"].add(m["name"])
            bucket["qids"].add(qid)
            if awarded < max_m:
                bucket["failures"] += 1
            bucket["awarded"] += awarded
            bucket["max"] += max_m

    rows = []
    for qtype, st_d in type_stats.items():
        if st_d["max"] > 0:
            avg_pct = round(100.0 * st_d["awarded"] / st_d["max"], 2)
            rows.append({
                "Type": qtype,
                "Models Evaluated": len(st_d["models"]),
                "Questions": len(st_d["qids"]),
                "Failures (awarded < max)": st_d["failures"],
                "Avg Score %": avg_pct,
                "Marks Lost": round(st_d["max"] - st_d["awarded"], 2),
            })
    rows.sort(key=lambda r: (r["Avg Score %"], -r["Marks Lost"], r["Type"]))
    return rows


def _is_truncated_record(record: dict) -> bool:
    """Return True if an answer record was truncated by status or finish_reason."""
    if str(record.get("status") or "").lower() == "truncated":
        return True
    fr = str(record.get("finish_reason") or "").lower()
    return fr in ("length", "max_tokens")


def build_infra_heatmap_rows(canonical_models: list[dict], gen_data: dict, glm_data: dict) -> list[dict]:
    """Build per-model infrastructure failure counts and failure rate % for the Failure Heatmap."""
    rows = []
    for m in canonical_models:
        key = m["key"]
        grades = glm_data.get(key, {}).get("by_q", {}).values()
        je = sum(1 for r in grades if r.get("review_status") == "judge_error")
        merged = gen_data.get(key, {}).get("merged", {})
        total_n = len(merged)
        api_fail = sum(1 for a in merged.values() if a.get("status") in ("failed", "error"))
        empty_n = sum(1 for a in merged.values() if a.get("status") == "empty")
        trunc_n = sum(1 for a in merged.values() if _is_truncated_record(a))
        infra_total = api_fail + empty_n + trunc_n
        fail_rate = round(100.0 * infra_total / total_n, 2) if total_n > 0 else 0.0
        rows.append({
            "Model": m["name"],
            "Total Answers": total_n,
            "Judge Errors": je,
            "API Failures": api_fail,
            "Empty": empty_n,
            "Truncated": trunc_n,
            "Failure Rate %": fail_rate,
            "Alert": "🔴 >5%" if fail_rate > 5.0 else "🟢 ≤5%",
        })
    return rows


def get_recent_model_failures(merged: dict, limit: int = 10) -> list[dict]:
    """Return the most recent failed or truncated answer records for a model."""
    failures = []
    for qid, a in merged.items():
        status = str(a.get("status") or "")
        truncated = _is_truncated_record(a)
        if status in ("failed", "error", "empty") or truncated:
            reason = (
                a.get("reason")
                or a.get("error")
                or a.get("error_message")
                or ("Truncated at token limit" if truncated else "—")
            )
            failures.append({
                "Question ID": a.get("question_id") or a.get("id") or qid,
                "Status": "truncated" if truncated and status == "success" else (status or "failed"),
                "Finish Reason": a.get("finish_reason") or "—",
                "Reason": str(reason),
                "Timestamp": str(a.get("timestamp") or "—"),
            })
    failures.sort(key=lambda r: r["Timestamp"], reverse=True)
    return failures[:limit]


def build_config_correlation_rows(canonical_models: list[dict], gen_data: dict) -> list[dict]:
    """Aggregate failure and truncation rates by reasoning_effort / thinking_level across runs."""
    buckets = {}
    for m in canonical_models:
        for run in gen_data.get(m["key"], {}).get("runs", []):
            re_lvl = run.get("reasoning_effort")
            th_lvl = run.get("thinking_level")
            if re_lvl and th_lvl:
                label = f"reasoning:{re_lvl} / thinking:{th_lvl}"
            elif re_lvl:
                label = f"reasoning:{re_lvl}"
            elif th_lvl:
                label = f"thinking:{th_lvl}"
            else:
                label = "default / unset"
            b = buckets.setdefault(label, {"runs": 0, "total": 0, "failed": 0, "truncated": 0})
            b["runs"] += 1
            b["total"] += int(run.get("total_answers") or 0)
            b["failed"] += int(run.get("failed_answers") or 0)
            b["truncated"] += int(run.get("truncated_answers") or 0)

    out = []
    for label, b in sorted(buckets.items()):
        tot = b["total"]
        fail_total = b["failed"] + b["truncated"]
        out.append({
            "Setting": label,
            "Runs": b["runs"],
            "Total Answers": tot,
            "Failed": b["failed"],
            "Truncated": b["truncated"],
            "Failure Rate %": round(100.0 * fail_total / tot, 2) if tot > 0 else 0.0,
            "Truncation Rate %": round(100.0 * b["truncated"] / tot, 2) if tot > 0 else 0.0,
        })
    return out


def render(st, splits=("main", "heldout")):
    release = Release()
    summary, excluded = display_coverage(release, splits)
    budget = gateway.progress()
    st.header("Benchmark Leaderboard & Evaluation Progress")
    st.caption(
        "Three separate views: **Main (2022–2025)** shows all valid GLM-evaluated grades; "
        "**Common Set** compares all 10 models on identical questions; "
        "**2026 Held-out** is kept separate to test for memorisation on unseen 2026 papers."
    )
    # --- All Models sidebar toggle ---
    selected_models = st.sidebar.multiselect(
        "Filter Models",
        options=sorted(summary["splits"]["main"].keys()),
        default=None,
        help="Select specific models to compare; leave empty for all 10 models")
    # --- Master ledger data ---
    ledger = load_master_ledger()
    ledger_counts, ledger_total, multi_status_count = compute_status_counts(ledger)

    tabs_fn = getattr(st, "tabs", None)
    if splits == ("main", "heldout") and callable(tabs_fn):
        tab_all, tab_main, tab_held, tab_or = tabs_fn([
            "Combined (All 2,000)",
            "Main (2022–2025)",
            "2026 Held-out",
            "Optional Questions (OR) & Coverage",
        ])
        with tab_all:
            render_all_combined_section(st, selected_models=selected_models)
        with tab_main:
            render_combined_glm_section(st, nested=False)
        with tab_held:
            render_heldout_glm_section(st, nested=False)
        with tab_or:
            render_or_resolved_glm_section(st, splits=splits)
    else:
        if splits == ("main", "heldout"):
            render_all_combined_section(st, selected_models=selected_models)
            with _expander(st, "Main (2022–2025) & 2026 Held-out Separate Leaderboards", expanded=False):
                render_combined_glm_section(st, nested=True)
                render_heldout_glm_section(st, nested=True)
        else:
            if "main" in splits:
                render_combined_glm_section(st)
            if "heldout" in splits:
                render_heldout_glm_section(st)
        with _expander(st, "OR-resolved (max(a, b)) Before/After Breakdown (Main & 2026)", expanded=False):
            render_or_resolved_glm_section(st, splits=splits)

    with _expander(st, "Technical & V7 Master-Ledger Coverage Details", expanded=False):
        st.caption(f"Vercel · spent ${budget['spent_usd']:.5f} · reserved ${budget['reserved_usd']:.5f} · "
                   f"available ${budget['remaining_usd']:.5f} · {budget['valid_production']} validated · "
                   f"projected additional cases at observed mean cost: {budget['projected_additional_at_sample_mean'] if budget['projected_additional_at_sample_mean'] is not None else 'awaiting usage'}")
        st.caption(f"Snapshot {PIN[:12]} plus replay-validated GLM 5.3 Flash grades. "
                   "Models are listed alphabetically because coverage differs.")
        for provider in ("nvidia", "beatapi"):
            route = release.routed(provider)
            local = route_root(route, LIVE)
            current, historical = checkpoint_versions(route, "pilot", local)
            done, rejected = validated_checkpoints(route, "pilot", local, [n for n, _ in current])
            historical += [(name, "replay") for name in rejected]
            pilot = pilot_report(route, "pilot", done)
            st.caption(f"{provider} pilot · {pilot['completed']}/{pilot['expected']} complete · "
                       f"{len(pilot['mismatches'])} mismatches · excluded from marks")
            if historical:
                st.warning(f"{provider} pilot · {len(historical)} incompatible historical "
                           "checkpoint(s) excluded: " +
                           ", ".join(f"{n} ({v})" for n, v in historical))
            if provider == "beatapi":
                _, legacy = checkpoint_versions(route, "pilot", LIVE / "beatapi")
                if legacy:
                    st.warning("BeatAPI pilot · pre-V2 checkpoints excluded from the V2 gate: " +
                               ", ".join(name for name, _ in legacy))
        for split in splits:
            stale = [e for e in excluded if e[1] == split]
            if stale:
                st.warning(f"{split} · {len(stale)} stale, invalid or duplicate checkpoint(s) "
                           "excluded from dashboard coverage: " +
                           ", ".join(f"{provider}:{name} ({version})"
                                     for provider, _, name, version in stale))
            models = summary["splits"][split]
            total = sum(m["eligible"] for m in models.values())
            valid = sum(m["counts"]["valid"] for m in models.values())
            pending = sum(m["counts"]["pending_glm"] for m in models.values())
            deferred = len(release.deferred[split])
            st.subheader("Main" if split == "main" else "2026 held-out")
            if split == "heldout":
                exposed = summary.get("previously_exposed_heldout", [])
                st.warning(
                    f"Disclosure (records preserved): {len(exposed)} of the 330 held-out 2026 questions "
                    f"were previously exposed in controlled or pilot evaluations: {', '.join(exposed)}. "
                    "Keep these flagged when interpreting 2026 held-out scores."
                )
            st.progress(valid / total)
            st.write(f"{valid:,} / {total:,} valid · {pending-deferred:,} queued · {deferred} deferred")
            split_counts, split_total, split_multi = compute_status_counts(ledger, split=split)
            split_label = "Main (2022-2025)" if split == "main" else "2026 Held-out"
            st.caption(
                f"Status breakdown ({split_label} — {split_total:,} pairs; "
                f"Global Master Ledger Total across Main + Held-out: {ledger_total:,} pairs):"
            )
            status_lines = []
            primary_sum = 0
            for code, label, color in status_categories:
                count = split_counts.get(code, 0)
                primary_sum += count
                status_lines.append(f"  {label}: {count}")
            st.text("\n".join(status_lines))
            st.caption(
                f"{split_label} primary status sum: {primary_sum:,} | "
                f"{split_label} pairs: {split_total:,} | Global Master Ledger Total: {ledger_total:,}"
            )
            if split_multi > 0:
                st.caption(f"{split_label} pairs with multiple status flags: {split_multi}")
            if primary_sum != split_total:
                st.error(f"Data integrity ({split_label}): primary status sum ({primary_sum}) ≠ split pairs ({split_total})")
            details = summary.get("dashboard_live", {}).get(split, {})
            if details.get("provider_grades"):
                st.caption("Validated live grades by provider: " + ", ".join(
                    f"{source} {count}" for source, count in sorted(
                        details["provider_grades"].items())))
            if details.get("failed_requests"):
                st.caption("Ungraded failed requests: " + ", ".join(
                    f"{source} {count}" for source, count in sorted(
                        details["failed_requests"].items())))
            table = []
            selected_set = set(selected_models) if selected_models else None
            for name, row in sorted(models.items()):
                if selected_set is not None and name not in selected_set:
                    continue
                c = row["counts"]
                table.append({"Model": name, "Valid": c["valid"], "Eligible": row["eligible"],
                              "Earned": row["earned"], "Covered marks": row["covered_marks"],
                              "Full marks": row["available_marks"], "Pending GLM": c["pending_glm"],
                              "Review": c.get("manual_review", 0), "Missing": c.get("missing_candidate", 0),
                              "Failed requests": details.get("failed_by_model", {}).get(name, 0),
                              "Valid coverage": f"{c['valid']}/{row['eligible']}"})
            st.dataframe(table, width="stretch", hide_index=True)


def load_or_compute_combined_glm(root: Path = Path("."), cache_path: Path = COMBINED_GLM_CACHE_PATH,
                                 force_refresh: bool = False, include_deterministic: bool = True,
                                 include_or_resolved: bool = True, include_mcq_recovery: bool = True) -> dict:
    """Load cached combined GLM+deterministic+OR-resolved leaderboard or compute it from saved records (offline)."""
    mem_key = ("combined", str(root.resolve()), str(cache_path), include_deterministic, include_or_resolved, include_mcq_recovery)
    if not force_refresh and mem_key in _GLM_MEM_CACHE:
        return _GLM_MEM_CACHE[mem_key]
    if not force_refresh and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (isinstance(cached, dict)
                    and cached.get("evaluation_type") == "AI-graded / GLM-evaluated"
                    and cached.get("includes_deterministic") is include_deterministic
                    and cached.get("includes_or_resolved") is include_or_resolved
                    and cached.get("includes_mcq_recovery") is include_mcq_recovery
                    and "comparison_exclusions" in cached):
                _GLM_MEM_CACHE[mem_key] = cached
                return cached
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    _, data = cbse_lb.refresh_combined_glm(
        root,
        cache_path,
        include_deterministic=include_deterministic,
        include_or_resolved=include_or_resolved,
        include_mcq_recovery=include_mcq_recovery,
    )
    _GLM_MEM_CACHE[mem_key] = data
    return data


def load_or_compute_heldout_glm(root: Path = Path("."), cache_path: Path = HELDOUT_GLM_CACHE_PATH,
                                force_refresh: bool = False, include_deterministic: bool = True,
                                include_or_resolved: bool = True, include_mcq_recovery: bool = True) -> dict:
    """Load cached 2026 held-out GLM+deterministic+OR-resolved leaderboard or compute it offline."""
    mem_key = ("heldout", str(root.resolve()), str(cache_path), include_deterministic, include_or_resolved, include_mcq_recovery)
    if not force_refresh and mem_key in _GLM_MEM_CACHE:
        return _GLM_MEM_CACHE[mem_key]
    if not force_refresh and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (isinstance(cached, dict)
                    and cached.get("includes_deterministic") is include_deterministic
                    and cached.get("includes_or_resolved") is include_or_resolved
                    and cached.get("includes_mcq_recovery") is include_mcq_recovery):
                _GLM_MEM_CACHE[mem_key] = cached
                return cached
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    data = cbse_lb.compute_heldout_glm_leaderboard(
        root,
        include_deterministic=include_deterministic,
        include_or_resolved=include_or_resolved,
        include_mcq_recovery=include_mcq_recovery,
    )
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    _GLM_MEM_CACHE[mem_key] = data
    return data


def _uncertain_charge_by_model(root: Path = Path(".")) -> dict[str, int]:
    """Count provisional_main uncertain-charge tickets per model from the Vercel budget ledger."""
    counts: dict[str, int] = {}
    bpath = root / "data" / "ea465_vercel_lifetime_budget.json"
    if not bpath.is_file():
        return counts
    try:
        budget = json.loads(bpath.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return counts
    for key, item in budget.items():
        if item.get("state") == "uncertain_terminal" and item.get("phase") == "provisional_main":
            pair = key.rsplit("/", 1)[-1]
            if "__" in pair:
                model = pair.split("__", 1)[0]
                counts[model] = counts.get(model, 0) + 1
    return counts


def _details_block(st_obj, label: str, toggle_key: str, nested: bool = False):
    """Return an expander context when top-level, or a toggle check when nested inside another expander."""
    if not nested:
        return _expander(st_obj, label, expanded=False)
    toggle_fn = getattr(st_obj, "toggle", None)
    if callable(toggle_fn):
        return nullcontext() if toggle_fn(label, value=False, key=toggle_key) else None
    return nullcontext()


def _render_model_comparison_chart(st_obj, rows: list[dict]) -> None:
    """Render a grouped bar chart comparing Main (2022-2025) vs 2026 Held-out scores."""
    plotly_chart = getattr(st_obj, "plotly_chart", None)
    if not callable(plotly_chart) or not rows:
        return
    try:
        import pandas as pd
        import plotly.express as px
    except Exception:
        return

    chart_rows = []
    for r in rows:
        if isinstance(r.get("Main %"), (int, float)):
            chart_rows.append({"Model": r["Model"], "Split": "Main (2022–2025)", "Score %": r["Main %"]})
        if isinstance(r.get("2026 %"), (int, float)):
            chart_rows.append({"Model": r["Model"], "Split": "2026 Held-out", "Score %": r["2026 %"]})
    if not chart_rows:
        return

    df_chart = pd.DataFrame(chart_rows)
    fig = px.bar(
        df_chart,
        x="Model",
        y="Score %",
        color="Split",
        barmode="group",
        title="Model Comparison: Main (2022–2025) vs 2026 Held-out",
        text_auto=".1f",
    )
    fig.update_layout(
        xaxis_title="",
        yaxis_title="Score (%)",
        yaxis_range=[0, 100],
        legend_title="",
        margin=dict(l=10, r=10, t=45, b=10),
    )
    plotly_chart(fig, use_container_width=True)


def _render_head_to_head_comparison(st_obj, details: list[dict]) -> None:
    """Render an interactive side-by-side comparison of selected models."""
    multiselect_fn = getattr(st_obj, "multiselect", None)
    columns_fn = getattr(st_obj, "columns", None)
    if not callable(multiselect_fn) or not callable(columns_fn) or len(details) < 2:
        return

    st_obj.subheader("Head-to-Head Model Comparison")
    options = [r["Model"] for r in details]
    default_pick = options[:min(3, len(options))]
    picked = multiselect_fn(
        "Select 2 to 4 models to compare side-by-side",
        options=options,
        default=default_pick,
        max_selections=4,
        key="head_to_head_model_compare",
    )
    if not picked:
        st_obj.info("Select at least one model above to inspect side-by-side metrics.")
        return

    by_model = {r["Model"]: r for r in details}
    chosen = [by_model[m] for m in picked if m in by_model]
    cols = columns_fn(len(chosen))
    for col, r in zip(cols, chosen):
        delta_val = r.get("Delta (2026−Main)")
        delta_str = f"{delta_val:+.2f} pp (2026 vs Main)" if isinstance(delta_val, (int, float)) else None
        col.metric(f"#{r['Rank']} {r['Model']}", f"{r['Score %']:.2f}%", delta=delta_str)
        main_s = f"{r['Main %']:.2f}%" if isinstance(r.get("Main %"), (int, float)) else "—"
        held_s = f"{r['2026 %']:.2f}%" if isinstance(r.get("2026 %"), (int, float)) else "—"
        mem_s = f"{r['Mem-Risk Index']:.3f}" if isinstance(r.get("Mem-Risk Index"), (int, float)) else "N/A"
        col.caption(f"Main: {main_s} · 2026: {held_s}\nMem-Risk: {mem_s} · Common: {r['Common Set Count']} · Total: {r['Total']}")


def render_all_combined_section(st_obj, root: Path = Path("."), selected_models: list[str] | None = None):
    """Render one combined leaderboard table across all 2,000 questions (Main 2022-2025 + 2026 Held-out)."""
    st_obj.subheader("Overall Combined Leaderboard (All 2,000 Questions: Main + 2026 Held-out)")
    main_data = load_or_compute_combined_glm(root)
    held_data = load_or_compute_heldout_glm(
        root, include_deterministic=True, include_or_resolved=True, include_mcq_recovery=True
    )
    main_by_m = {m["model"]: m for m in main_data.get("models", [])}
    held_by_m = {m["model"]: m for m in held_data.get("models", [])}
    main_cq_by_m = {r["model"]: int(r.get("n", 0)) for r in main_data.get("common_questions", {}).get("rows", []) if r.get("model")}
    held_cq_by_m = {r["model"]: int(r.get("n", 0)) for r in held_data.get("common_questions", {}).get("rows", []) if r.get("model")}
    all_models = sorted(set(main_by_m.keys()) | set(held_by_m.keys()))
    if selected_models:
        selected_set = set(selected_models)
        all_models = [m for m in all_models if m in selected_set]

    combined_details = []
    for model in all_models:
        mm = main_by_m.get(model, {})
        hm = held_by_m.get(model, {})
        marks = round(float(mm.get("marks", 0.0)) + float(hm.get("marks", 0.0)), 2)
        possible = round(float(mm.get("possible", 0.0)) + float(hm.get("possible", 0.0)), 2)
        pct = round(marks / possible * 100.0, 2) if possible > 0 else 0.0
        main_scored = int(mm.get("scored_n", 0))
        held_scored = int(hm.get("scored_n", hm.get("glm_valid_n", 0)))
        scored_n = main_scored + held_scored
        eligible = int(mm.get("total_eligible", 1670)) + int(hm.get("eligible", 330))
        glm_n = int(mm.get("glm_valid_n", mm.get("provisional_n", 0))) + int(hm.get("glm_valid_n", 0))
        det_n = int(mm.get("deterministic_valid_n", 0)) + int(hm.get("det_added_n", 0))
        or_n = int(mm.get("or_resolved_valid_n", 0)) + int(hm.get("or_resolved_valid_n", 0))
        main_pct = round(float(mm["pct"]), 2) if main_scored > 0 and isinstance(mm.get("pct"), (int, float)) else None
        held_pct = round(float(hm["pct"]), 2) if held_scored > 0 and isinstance(hm.get("pct"), (int, float)) else None
        delta_pct = round(held_pct - main_pct, 2) if (main_pct is not None and held_pct is not None) else None
        mem_idx = compute_memorization_index(main_pct, held_pct, main_scored, held_scored)
        common_cnt = main_cq_by_m.get(model, 0) + held_cq_by_m.get(model, 0)
        dot, status_label = _status_indicator(glm_n, det_n, or_n, has_scored=scored_n > 0)
        combined_details.append({
            "Model": model,
            "Score %": pct,
            "Main %": main_pct,
            "2026 %": held_pct,
            "Delta (2026−Main)": delta_pct,
            "Mem-Risk Index": mem_idx,
            "Common Set Count": common_cnt,
            "Total": f"{scored_n}/{eligible}",
            "Status": dot,
            "_status_label": status_label,
            "_marks": f"{marks:.2f}/{possible:.2f}",
            "_glm": glm_n,
            "_det": det_n,
            "_or": or_n,
            "_scored_n": scored_n,
        })

    combined_details.sort(key=lambda r: (-r["Score %"], -r["_scored_n"], r["Model"]))
    summary_rows = []
    for rank, r in enumerate(combined_details, 1):
        r["Rank"] = rank
        summary_rows.append({
            "Rank": rank,
            "Model": r["Model"],
            "Score %": r["Score %"],
            "Main %": r["Main %"],
            "2026 %": r["2026 %"],
            "Delta (2026−Main)": r["Delta (2026−Main)"],
            "Mem-Risk Index": r["Mem-Risk Index"],
            "Common Set Count": r["Common Set Count"],
            "Total": r["Total"],
        })

    st_obj.caption(
        "All valid evaluations combined across Main (2022–2025) and 2026 Held-out (not teacher-validated). "
        "Common Set uses the 9-of-10 grace period; Mem-Risk Index = 2026 % / Main % (<0.85 yellow, <0.70 red)."
    )
    _render_leaderboard_table(st_obj, summary_rows, total_col="Total")
    _render_model_comparison_chart(st_obj, summary_rows)
    _render_head_to_head_comparison(st_obj, combined_details)

    with _expander(st_obj, "Per-Model Evaluation Breakdown (Marks & Grading Sources)", expanded=False):
        for r in combined_details:
            main_s = f"{r['Main %']:.2f}%" if isinstance(r["Main %"], (int, float)) else "—"
            held_s = f"{r['2026 %']:.2f}%" if isinstance(r["2026 %"], (int, float)) else "—"
            mem_s = f"{r['Mem-Risk Index']:.3f}" if isinstance(r["Mem-Risk Index"], (int, float)) else "N/A"
            st_obj.caption(
                f"**#{r['Rank']} {r['Model']}** ({r['Score %']:.2f}%) · {r['Status']} {r['_status_label']} · Total: {r['Total']} · "
                f"Marks: {r['_marks']} · GLM: {r['_glm']} · Det.: {r['_det']} · OR-resolved: {r['_or']} · "
                f"Main %: {main_s} · 2026 %: {held_s} · Mem-Risk Index: {mem_s}"
            )


def render_combined_glm_section(st_obj, root: Path = Path("."), cache_path: Path = COMBINED_GLM_CACHE_PATH, nested: bool = False):
    """Render the combined GLM-only leaderboard section inside the main dashboard."""
    st_obj.subheader("Combined GLM Leaderboard (GLM-evaluated / AI-graded)")
    force_refresh = bool(getattr(st_obj, "button", None) and st_obj.button(
        "Refresh combined GLM leaderboard (offline, no API calls)"
    ))
    data = load_or_compute_combined_glm(root, cache_path, force_refresh=force_refresh)
    uc_by_model = _uncertain_charge_by_model(root)
    ce = data.get("comparison_exclusions", {})
    excl_note = (
        f" | {ce.get('excluded_question_count', 0)} defective main Qs excluded"
        if ce.get("excluded_question_ids") else ""
    )

    st_obj.caption(
        f"{data.get('status_label', 'GLM-evaluated (AI-graded) — not teacher-validated')} | "
        f"Judge: {data.get('judge_model', 'z-ai/glm-5.3-flash')} | "
        f"Last refresh: {data.get('generated_at', 'unknown')}{excl_note} | {STATUS_LEGEND}"
    )

    summary_rows = []
    detail_rows = []
    for m in data.get("models", []):
        glm_n = m.get("glm_valid_n", m.get("provisional_n", 0))
        det_n = m.get("deterministic_valid_n", 0)
        or_n = m.get("or_resolved_valid_n", 0)
        scored_n = m.get("scored_n", glm_n + det_n + or_n)
        dot, row_status = _status_indicator(
            glm_n, det_n, or_n, has_scored=scored_n > 0, failed_n=m.get("failed_n", 0)
        )
        summary_rows.append({
            "Rank": m["rank"],
            "Model": m["model"],
            "Score %": round(float(m["pct"]), 2),
            "Total": m["coverage"],
            "Status": dot,
        })
        detail_rows.append({
            "Rank": m["rank"],
            "Model": m["model"],
            "Status": row_status,
            "Judge": data.get("judge_model", "z-ai/glm-5.3-flash"),
            "Scored": m["coverage"],
            "Marks": f"{m['marks']}/{m['possible']}",
            "Score %": round(float(m["pct"]), 2),
            "GLM-evaluated": glm_n,
            "Deterministic": det_n,
            "OR-resolved": or_n,
            "Manual Review": m["manual_review_n"],
            "Failed": m["failed_n"],
            "Uncertain Charge": uc_by_model.get(m["model"], 0),
            "Conflicts": m["conflict_n"],
            "Excluded Defective": m.get("excluded_defective_n", 0),
            "By Provider": ", ".join(f"{k}:{v}" for k, v in m.get("by_provider", {}).items()) or "none",
            "By Configuration": ", ".join(f"{k}:{v}" for k, v in m.get("by_config", {}).items()) or "none",
        })
    _render_leaderboard_table(st_obj, summary_rows, total_col="Total")

    cq = data.get("common_questions", {})
    held_data = load_or_compute_heldout_glm(root, include_deterministic=True, include_or_resolved=True)
    held_cq = held_data.get("common_questions", {})
    main_c_n = int(cq.get("count", 0))
    held_c_n = int(held_cq.get("count", 0))
    total_c_n = main_c_n + held_c_n
    held_by_model = {r["model"]: r for r in held_cq.get("rows", []) if r.get("model")}
    combined_c_rows = []
    for r in cq.get("rows", []):
        m_key = r["model"]
        hr = held_by_model.get(m_key, {})
        mk = round(float(r.get("marks", 0)) + float(hr.get("marks", 0)), 2)
        mx = round(float(r.get("possible", 0)) + float(hr.get("possible", 0)), 2)
        n_tot = int(r.get("n", 0)) + int(hr.get("n", 0))
        combined_c_rows.append({
            "model": m_key,
            "n": n_tot,
            "main_n": int(r.get("n", 0)),
            "heldout_2026_n": int(hr.get("n", 0)),
            "marks": mk,
            "possible": mx,
            "pct": round(mk / mx * 100.0, 2) if mx > 0 else 0.0,
        })
    combined_c_rows.sort(key=lambda r: (-r["pct"], r["model"]))
    cq_ctx = _details_block(
        st_obj,
        f"Apples-to-Apples Common Set ({total_c_n} Identical Questions: {main_c_n} Main + {held_c_n} 2026)",
        toggle_key="toggle_main_common_set",
        nested=nested,
    )
    if cq_ctx is not None:
        with cq_ctx:
            st_obj.caption(
                f"Common compatible GLM questions across all 10 models: {main_c_n} Main + {held_c_n} 2026 Held-out = {total_c_n} total "
                "(apples-to-apples ranking on identical questions, including deterministic)"
            )
            if combined_c_rows:
                st_obj.dataframe(combined_c_rows, width="stretch", hide_index=True)

    det_ctx = _details_block(
        st_obj,
        "Details: Provider, Configuration, Manual Review & Exclusions",
        toggle_key="toggle_main_details",
        nested=nested,
    )
    if det_ctx is not None:
        with det_ctx:
            st_obj.dataframe(detail_rows, width="stretch", hide_index=True)
            if ce.get("excluded_question_ids"):
                st_obj.caption(
                    f"Main comparison exclusions ({ce.get('version', 'comparison_exclusions_v1')}): "
                    f"{ce.get('excluded_question_count', len(ce['excluded_question_ids']))} defective question(s) excluded "
                    f"({', '.join(ce['excluded_question_ids'])}) — "
                    f"{ce.get('excluded_valid_grades_count', 0)} valid GLM grade(s) / "
                    f"{ce.get('excluded_total_records_count', 0)} total GLM evaluation(s) excluded; "
                    f"{ce.get('explanation', 'original dataset, answers, and grades preserved.')}"
                )
            st_obj.caption(
                f"Common-set providers: {cq.get('grade_provider_counts', {})} | "
                f"Configs: {cq.get('grade_config_counts', {})}"
            )
            pa = data.get("provider_accounting", {})
            inc = pa.get("included", {})
            exc = pa.get("excluded", {})
            st_obj.caption(
                f"Included valid: {inc.get('combined_dedup_valid_by_provider', {})} "
                f"(total={inc.get('combined_dedup_valid_total', 0)}, "
                f"manual_review={inc.get('combined_dedup_manual_review_total', 0)}, "
                f"failed={inc.get('combined_dedup_failed_total', 0)}, "
                f"conflicts_excluded={inc.get('combined_conflicts_excluded', 0)}) | "
                f"Excluded incompatible/controlled: V2 grouped={exc.get('vercel_v2_grouped_v2', {}).get('valid_n', 0)} valid, "
                f"NVIDIA V4/V5={exc.get('nvidia_v4_v5_incompatible_ruleset', {}).get('valid_n', 0)} valid, "
                f"BeatAPI benchmark={exc.get('beatapi_controlled_only', {}).get('benchmark_model_records', 0)} "
                f"(controlled={exc.get('beatapi_controlled_only', {}).get('controlled_fixture_records', 0)}), "
                f"2026 held-out={exc.get('heldout_2026_excluded', 0)}"
            )
            conflicts = data.get("conflicts", [])
            if conflicts:
                st_obj.warning(
                    f"{len(conflicts)} conflicting (model, question_id) pair(s) excluded from the combined GLM score."
                )
                st_obj.dataframe(
                    [
                        {
                            "Model": c["model"],
                            "Question ID": c["question_id"],
                            "Reason": c["reason"],
                            "Providers": ", ".join(c.get("providers", [])),
                        }
                        for c in conflicts
                    ],
                    width="stretch",
                    hide_index=True,
                )


def render_heldout_glm_section(st_obj, root: Path = Path("."), nested: bool = False):
    """Render a strictly separate 2026 held-out progress & GLM-evaluated (AI-graded) leaderboard section."""
    st_obj.subheader("2026 Held-out Evaluation & GLM Leaderboard (SEPARATE)")
    force_refresh = bool(st_obj.button("Refresh 2026 held-out GLM leaderboard (offline, no API calls)")) if getattr(st_obj, "button", None) else False
    data = load_or_compute_heldout_glm(root, force_refresh=force_refresh, include_deterministic=True, include_or_resolved=True)
    st_obj.caption(
        f"{data.get('status_label', 'AI-graded (GLM + OR-resolved) + Deterministic — 2026 held-out kept strictly separate from main; not teacher-validated')} | "
        f"Judge: {data.get('judge_model', 'z-ai/glm-5.3-flash')} | Last refresh: {data['generated_at']} | {STATUS_LEGEND}"
    )

    summary_rows = []
    detail_rows = []
    for m in data.get("models", []):
        scored_n = m.get("scored_n", m["glm_valid_n"])
        glm_n = m["glm_valid_n"]
        det_added_n = m.get("det_added_n", 0)
        or_added_n = m.get("or_resolved_valid_n", 0)
        has_scored = scored_n > 0
        dot, row_status = _status_indicator(
            glm_n, det_added_n, or_added_n, has_scored=has_scored, failed_n=m.get("glm_failed_n", 0)
        )
        summary_rows.append({
            "Rank": m["rank"] if has_scored else None,
            "Model": m["model"],
            "Score %": round(float(m["pct"]), 2) if has_scored else None,
            "Total (N)": f"{scored_n}/{m['eligible']}",
            "Status": dot,
        })
        detail_rows.append({
            "Rank": m["rank"] if has_scored else "—",
            "Model": m["model"],
            "Status": row_status,
            "Judge": m.get("judge_model", "z-ai/glm-5.3-flash"),
            "Scored": f"{scored_n}/{m['eligible']}",
            "GLM Valid": glm_n,
            "Det. Added": det_added_n,
            "OR-resolved": or_added_n,
            "Marks": f"{m['marks']}/{m['possible']}" if has_scored else "—",
            "Score %": round(float(m["pct"]), 2) if has_scored else "No grades yet",
            "By Provider": ", ".join(f"{k}:{v}" for k, v in m.get("by_provider", {}).items()) or "none",
            "By Configuration": ", ".join(f"{k}:{v}" for k, v in m.get("by_config", {}).items()) or "none",
            "Flagged Invalid": m.get("glm_flagged_invalid_n", 0),
            "GLM MR": m.get("glm_manual_review_n", 0),
            "GLM Failed": m.get("glm_failed_n", 0),
            "GLM Uncertain": m.get("glm_uncertain_n", 0),
            "Exposed Qs Scored": m.get("glm_exposed_valid_n", 0),
            "Det. Valid (total)": m["deterministic_valid_n"],
            "Pending GLM": m["pending_glm_n"],
            "Manual Review": m["manual_review_n"],
            "Missing Cand.": m["missing_candidate_n"],
        })
    _render_leaderboard_table(st_obj, summary_rows)

    det_ctx = _details_block(
        st_obj,
        "Details: Ledger, Exclusions, MR, Failed & Deterministic Counts",
        toggle_key="toggle_heldout_details",
        nested=nested,
    )
    if det_ctx is not None:
        with det_ctx:
            ce = data.get("comparison_exclusions", {})
            if ce.get("excluded_question_ids"):
                st_obj.caption(
                    f"Comparison exclusions ({ce.get('version', 'comparison_exclusions_v1')}): "
                    f"{', '.join(ce['excluded_question_ids'])} "
                    f"({ce.get('excluded_grades_count', 0)} existing grade(s) flagged invalid for comparison; "
                    "original records preserved)."
                )
            try:
                ledger = gateway.load_budget()
                heldout_entries = [e for e in ledger.values() if isinstance(e, dict) and e.get("phase") == "provisional_heldout_2026"]
                if heldout_entries:
                    from collections import Counter
                    states = dict(sorted(Counter(e.get("state", "unknown") for e in heldout_entries).items()))
                    spent, held = gateway.budget_totals(ledger)
                    stop_rem = max(0, gateway.STOP_AT - spent - held) / 1e9
                    st_obj.caption(
                        f"Provisional 2026 ledger states: {states} | "
                        f"Global Vercel spent: ${spent / 1e9:.6f}, held: ${held / 1e9:.6f}, "
                        f"stop-at remaining: ${stop_rem:.6f}"
                    )
            except Exception:
                pass
            st_obj.dataframe(detail_rows, width="stretch", hide_index=True)


def render_or_resolved_glm_section(st_obj, root: Path = Path("."), splits=("main", "heldout")):
    """Render a separate, clearly labelled 'OR-resolved, AI-graded' before/after view."""
    import ea465_or_verification as orv

    st_obj.subheader("OR-resolved, AI-graded Leaderboard View (SEPARATE)")
    if getattr(st_obj, "button", None):
        st_obj.button("Refresh OR-resolved, AI-graded view (offline, no API calls)")

    ver_path = root / orv.DEFAULT_OUT_PATH
    res_path = root / orv.DEFAULT_IN_PATH
    if not ver_path.is_file() or not res_path.is_file():
        st_obj.caption("OR-resolved, AI-graded view unavailable (verification/resolution files not found).")
        return

    data = orv.compute_or_resolved_leaderboard_views(
        root=root, verification_path=ver_path, resolution_path=res_path
    )
    st_obj.caption(
        f"Label: {data['label']} | Policy: max(marks_a, marks_b) verified against official marking schemes "
        f"({data.get('verification_version', 'or_max_verification_v1')}) | "
        f"Last refresh: {data['generated_at']} | Original grades preserved untouched."
    )

    def _to_summary_table(split_view: dict) -> list[dict]:
        out = []
        for r in split_view.get("models", []):
            dot, _ = _status_indicator(
                glm_n=r.get("after_scored_n", 0),
                det_n=0,
                or_n=r.get("or_newly_included_n", 0),
                has_scored=r.get("after_scored_n", 0) > 0,
            )
            out.append({
                "Rank": r["rank"],
                "Model": r["model"],
                "Score %": round(float(r["after_pct"]), 2),
                "Total (N)": str(r["after_scored_n"]),
                "Status": dot,
            })
        return out

    def _to_detail_table(split_view: dict) -> list[dict]:
        out = []
        for r in split_view.get("models", []):
            out.append({
                "Rank": r["rank"],
                "Model": r["model"],
                "Before Scored": r["before_scored_n"],
                "Before %": round(float(r["before_pct"]), 2),
                "OR Included": r["or_newly_included_n"],
                "After Scored": r["after_scored_n"],
                "After Marks": f"{r['after_marks']}/{r['after_possible']}",
                "After %": round(float(r["after_pct"]), 2),
                "Delta %": round(float(r["delta_pct"]), 2),
                "Status": "OR-resolved, AI-graded",
            })
        return out

    if "main" in splits:
        mv = data["main_2022_2025"]
        st_obj.caption(
            f"Main (2022–2025) OR-resolved, AI-graded: +{mv['total_or_newly_included']} OR cases included | "
            f"Recheck: {mv['recheck_counts']} | {STATUS_LEGEND}"
        )
        _render_leaderboard_table(st_obj, _to_summary_table(mv))
        det_ctx = _details_block(
            st_obj, "Main OR-resolved Before/After Details", toggle_key="toggle_or_main_details", nested=True
        )
        if det_ctx is not None:
            with det_ctx:
                st_obj.dataframe(_to_detail_table(mv), width="stretch", hide_index=True)

    if "heldout" in splits:
        hv = data["heldout_2026"]
        st_obj.caption(
            f"2026 Held-out OR-resolved, AI-graded (SEPARATE): +{hv['total_or_newly_included']} OR cases included | "
            f"Recheck: {hv['recheck_counts']} | {STATUS_LEGEND}"
        )
        _render_leaderboard_table(st_obj, _to_summary_table(hv))
        det_ctx = _details_block(
            st_obj, "2026 Held-out OR-resolved Before/After Details", toggle_key="toggle_or_held_details", nested=True
        )
        if det_ctx is not None:
            with det_ctx:
                st_obj.dataframe(_to_detail_table(hv), width="stretch", hide_index=True)
