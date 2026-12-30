#!/usr/bin/env python3
"""Read-only terminal monitor for CBSE-Bench. No API calls."""
from __future__ import annotations
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
TRACK = DATA / "project_tracking"
try:
    import migration_utils as _mu
except Exception:
    _mu = None

try:
    import progress_aggregation as _pa
except Exception:
    _pa = None


def load_json(p):
    p = Path(p)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def load_jsonl(p):
    p = Path(p)
    out = []
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _truncated(rec):
    if _mu is not None:
        try:
            return bool(_mu.is_truncated_answer(rec))
        except Exception:
            pass
    if not isinstance(rec, dict):
        return False
    if str(rec.get("status") or "").lower() == "truncated":
        return True
    fr = str(rec.get("finish_reason") or "").lower()
    return fr in ("length", "max_tokens", "maxtokens", "max_output_tokens")


def _pid_alive_tm(pid):
    if pid is None:
        return False
    try:
        import psutil as _ps
        return bool(_ps.pid_exists(int(pid)))
    except Exception:
        try:
            import os as _os
            _os.kill(int(pid), 0)
            return True
        except Exception:
            return False


def _heldout_ids_tm():
    path = ROOT / "data" / "benchmark" / "v3_heldout2026" / "benchmark.jsonl"
    ids = set()
    for rec in load_jsonl(path):
        if rec.get("id"):
            ids.add(rec["id"])
    if not ids and _mu is not None:
        try:
            ids = set(_mu.reserved_2026_question_ids(ROOT))
        except Exception:
            ids = set()
    return ids


def _heldout_gen_progress(m):
    held_ids = _heldout_ids_tm()
    answers = []
    run_dirs = []
    model_id = m.get("model_id")
    runs_root = ROOT / "data" / "runs"
    if runs_root.exists():
        for p in sorted(runs_root.rglob("heldout2026/answers.jsonl")):
            recs = load_jsonl(p)
            if not recs:
                continue
            ckpt = load_json(p.parent / "checkpoint.json") or {}
            manifest = load_json(p.parent / "run_manifest.json") or {}
            mid = manifest.get("model") or ckpt.get("model")
            if mid is None:
                mid = recs[0].get("model_id")
            if model_id is not None and mid not in (None, model_id):
                continue
            answers.extend(recs)
            run_dirs.append(p.parent)
    # active detection
    active_flag = False
    if _mu is not None:
        for rd in run_dirs:
            try:
                active_flag = active_flag or bool(_mu.is_active_run(rd))
            except Exception:
                pass
    else:
        for rd in run_dirs:
            lock = load_json(rd / "run.lock") or {}
            pid = lock.get("pid")
            if _pid_alive_tm(pid):
                active_flag = True
            else:
                manifest = load_json(rd / "run_manifest.json") or {}
                if manifest.get("finished_at") is None and manifest.get("stopped_reason") is None and (rd / "answers.jsonl").exists():
                    active_flag = True
    # counting with unique eligible (held-out) ids
    if _mu is not None:
        try:
            acct = _mu.question_accounting(answers, held_ids)
            processed = int(acct.get("processed", 0))
            success = int(acct.get("successful", 0))
            failed = int(acct.get("failed", 0))
            truncated = int(acct.get("truncated", 0))
        except Exception:
            processed = 0
            success = 0
            failed = 0
            truncated = 0
            by_q = {}
            for rec in answers:
                qid = rec.get("question_id") or rec.get("id")
                if not qid or qid not in held_ids:
                    continue
                existing = by_q.get(qid)
                if existing is None:
                    by_q[qid] = rec
                elif rec.get("status") == "success" and existing.get("status") != "success":
                    by_q[qid] = rec
                elif rec.get("status") == existing.get("status") and (rec.get("timestamp") or "") > (existing.get("timestamp") or ""):
                    by_q[qid] = rec
            processed = len(by_q)
            success = sum(1 for a in by_q.values() if str(a.get("status") or "").lower() == "success")
            failed = processed - success
            truncated = sum(1 for a in by_q.values() if _truncated(a))
    else:
        by_q = {}
        for rec in answers:
            qid = rec.get("question_id") or rec.get("id")
            if not qid or qid not in held_ids:
                continue
            existing = by_q.get(qid)
            if existing is None:
                by_q[qid] = rec
            elif rec.get("status") == "success" and existing.get("status") != "success":
                by_q[qid] = rec
            elif rec.get("status") == existing.get("status") and (rec.get("timestamp") or "") > (existing.get("timestamp") or ""):
                by_q[qid] = rec
        processed = len(by_q)
        success = sum(1 for a in by_q.values() if str(a.get("status") or "").lower() == "success")
        failed = processed - success
        truncated = sum(1 for a in by_q.values() if _truncated(a))
    target = len(held_ids) if held_ids else 330
    if success >= target and target > 0:
        status = "COMPLETE"
    elif active_flag:
        status = "ACTIVE"
    else:
        status = "PARTIAL"
    return {
        "processed": processed,
        "success": success,
        "failed": failed,
        "truncated": truncated,
        "active": active_flag,
        "status": status,
        "target": target,
    }


def _gen_progress(m):
    run_dir = ROOT / m["canonical_run_dir"] / m.get("canonical_run", "")
    answers = load_jsonl(run_dir / "answers.jsonl")
    if _mu is not None:
        try:
            allowed = _mu.eligible_question_ids(ROOT) if hasattr(_mu, "eligible_question_ids") else None
        except Exception:
            allowed = None
        try:
            acct = _mu.question_accounting(answers, allowed)
            processed = acct.get("processed", len(answers))
            success = acct.get("successful", 0)
            failed = acct.get("failed", 0)
            truncated = acct.get("truncated", 0)
        except Exception:
            processed = len(answers)
            success = sum(1 for a in answers if str(a.get("status") or "").lower() == "success")
            failed = processed - success
            truncated = sum(1 for a in answers if _truncated(a))
    else:
        processed = len(answers)
        success = sum(1 for a in answers if str(a.get("status") or "").lower() == "success")
        failed = processed - success
        truncated = sum(1 for a in answers if _truncated(a))
    # active state from lock/manifest, not stale snapshot
    active_flag = False
    if _mu is not None:
        try:
            active_flag = bool(_mu.is_active_run(run_dir))
        except Exception:
            active_flag = False
    manifest = load_json(run_dir / "run_manifest.json") or {}
    finished_at = manifest.get("finished_at")
    stopped_reason = manifest.get("stopped_reason")
    if not active_flag:
        active = "done" if finished_at else "stopped"
    else:
        active = "ACTIVE"
    return {
        "processed": processed,
        "success": success,
        "failed": failed,
        "truncated": truncated,
        "active": active,
        "stopped_reason": stopped_reason,
        "finished_at": finished_at,
    }


def _eval_progress():
    runs = []
    grade_root = DATA / "grades"
    for scores_path in sorted(grade_root.glob("**/scores.jsonl")):
        if any(tok in str(scores_path).lower() for tok in ("backup", "before_recovery", "mock")):
            continue
        run_dir = scores_path.parent
        manifest = load_json(run_dir / "run_manifest.json") or {}
        ckpt = load_json(run_dir / "checkpoint.json") or {}
        records = load_jsonl(scores_path)
        runs.append({
            "run_dir": str(run_dir.relative_to(ROOT)),
            "judge_model": manifest.get("judge_model") or (records[0].get("judge_model_id") if records else None),
            "evaluated_model": manifest.get("evaluated_model") or (records[0].get("evaluated_model_id") if records else None),
            "records": len(records),
            "valid": sum(1 for r in records if r.get("counts_toward_performance") is True),
            "failed": sum(1 for r in records if r.get("review_status") in ("judge_error", "invalid_judge_response")),
            "invalid": sum(1 for r in records if r.get("review_status") == "invalid_judge_response"),
            "manual_review": sum(1 for r in records if r.get("review_status") == "manual_review"),
            "missing": max(0, (manifest.get("total_cases") or len(ckpt.get("completed", [])) or len(records)) - len(records)),
            "tokens": ckpt.get("cumulative_tokens") or manifest.get("cumulative_tokens"),
            "cost": ckpt.get("cumulative_cost_usd") or manifest.get("cumulative_cost_usd"),
            "timeout_errors": manifest.get("timeout_errors", 0),
            "retry_attempts": manifest.get("retry_attempts", 0),
            "stopped_reason": manifest.get("stopped_reason"),
            "finished_at": manifest.get("finished_at"),
        })
    return runs


def main():
    reg = load_json(TRACK / "model_registry.json") or {}
    models = reg.get("models", [])
    tasks = load_json(TRACK / "task_tracker.json") or {}
    blockers = []
    if _pa is not None:
        for r in (_pa.build_progress() if hasattr(_pa, "build_progress") else []):
            if r.get("status") == "BLOCKED":
                blockers.append(f"{r.get('key')}: {r.get('stopped_reason')}")

    print("CBSE-Bench Terminal Monitor (read-only)")
    print("=" * 70)
    print(f"Eligible (non-2026): {reg.get('eligible_total', 1670)}  Reserved 2026: {reg.get('reserved_2026_total', 330)}")
    print()
    progress_rows = _pa.build_progress() if _pa is not None else []
    progress_by_key = {r["key"]: r for r in progress_rows}
    print(f"{'Model':22}{'Platform':16}{'CanonS':>7}{'CanonF':>7}{'CanonT':>7}{'RecovS':>7}{'RecovF':>7}{'RecovT':>7}{'Combined':>9}{'Remain':>7}{'Status':>11}")
    heldout_progress_rows = []
    for m in models:
        key = m.get("key")
        pr = progress_by_key.get(key, {})
        g = _gen_progress(m)
        canon_s = pr.get("canonical_success", g["success"])
        canon_f = pr.get("canonical_failed", g["failed"])
        canon_t = pr.get("canonical_truncated", g["truncated"])
        recov_s = pr.get("recovery_success", 0)
        recov_f = pr.get("recovery_failed", 0)
        recov_t = pr.get("recovery_truncated", 0)
        combined = pr.get("combined_success", canon_s)
        remaining = pr.get("combined_remaining", 1670 - combined)
        status = pr.get("status", g["active"])
        print(f"{m['name'][:22]:22}{m.get('platform','')[:16]:16}{canon_s:>7}{canon_f:>7}{canon_t:>7}{recov_s:>7}{recov_f:>7}{recov_t:>7}{combined:>9}{remaining:>7}{status:>11}")
        heldout_progress_rows.append((m, _heldout_gen_progress(m)))
    total_combined = sum(r.get("combined_success", 0) for r in progress_rows)
    print()
    print(f"Overall combined progress: {total_combined} / 16700 ({round(100.0*total_combined/16700,1)}%)")
    print("Combined coverage is mixed-configuration coverage (canonical plus recovery settings).")
    # Unregistered recovery directories are intentionally not counted.
    if _pa is not None and hasattr(_pa, "unregistered_recovery_dirs"):
        for d in _pa.unregistered_recovery_dirs():
            print(f"  UNREGISTERED RECOVERY DIR (ignored): {d}")
    # Provenance issues
    for r in progress_rows:
        if not r.get("provenance_ok", True):
            print(f"  PROVENANCE ISSUE {r['key']}: {r.get('provenance_issues')}")
    # Recovery active detection
    for r in progress_rows:
        if r.get("recovery_active"):
            print(f"  RECOVERING: {r['key']} (recovery process active)")
    print()

    # 2026 held-out generation progress (separate from main 1,670)
    heldout_total = len(_heldout_ids_tm())
    if heldout_total == 0:
        heldout_total = 330
    total_heldout_success = 0
    headers = ["Model", "API platform", "Successful answers", "Failed answers", "Truncated answers",
               f"Target ({heldout_total})", "Remaining", "Completion percentage", "Status"]
    widths = [22, 16] + [max(len(h), 10) + 2 for h in headers[2:]]
    aligns = ["l", "l"] + ["r"] * (len(headers) - 2)
    def _fmt_row_tm(values):
        parts = []
        for v, w, a in zip(values, widths, aligns):
            s = str(v)
            parts.append(s.ljust(w) if a == "l" else s.rjust(w))
        return "".join(parts)
    print("2026 Held-out Generation Progress (separate from main 1,670)")
    print(_fmt_row_tm(headers))
    print("-" * sum(widths))
    for m, hp in heldout_progress_rows:
        remaining = heldout_total - hp["success"]
        pct = round(100.0 * hp["success"] / heldout_total, 1) if heldout_total else 0.0
        print(_fmt_row_tm([
            str(m.get("name", ""))[:widths[0]],
            str(m.get("platform", ""))[:widths[1]],
            hp["success"],
            hp["failed"],
            hp["truncated"],
            heldout_total,
            remaining,
            f"{pct}%",
            hp["status"],
        ]))
        total_heldout_success += hp["success"]
    print()
    # Overall progress lines
    total_combined_now = sum(r.get("combined_success", 0) for r in progress_rows)
    print(f"Overall non-2026 generation progress: {total_combined_now} / 16700 ({round(100.0*total_combined_now/16700,1)}%)")
    print(f"Overall non-2026 generation progress out of 16,700: {total_combined_now} / 16,700 ({round(100.0*total_combined_now/16700,1)}%)")
    print(f"Overall 2026 generation progress: {total_heldout_success} / 3300 ({round(100.0*total_heldout_success/3300,1)}%)")
    print(f"Overall 2026 generation progress out of 3,300: {total_heldout_success} / 3,300 ({round(100.0*total_heldout_success/3300,1)}%)")
    combined_gen_total = total_combined_now + total_heldout_success
    print(f"Combined generation progress: {combined_gen_total} / 20000 ({round(100.0*combined_gen_total/20000,1)}%)")
    print(f"Combined generation progress out of 20,000: {combined_gen_total} / 20,000 ({round(100.0*combined_gen_total/20000,1)}%)")
    # Separate primary evaluation coverage
    if _pa is not None:
        try:
            cov = _pa.production_eval_coverage()
            print(f"Primary evaluation coverage: {cov['records']} / {cov['target']} ({cov['coverage_pct']}%)")
            print(f"Production evaluation coverage (current 2,435-question phase): {cov['records']} / {cov['target']} ({cov['coverage_pct']}%)")
        except Exception:
            pass
    print()

    # GLM 5.3 Flash Controlled V5 dedicated section
    v5_runs = [r for r in _eval_progress() if "controlled_v5" in r["run_dir"]]
    print("GLM 5.3 Flash Controlled V5 Evaluation (NVIDIA NIM)")
    print("-" * 70)
    if v5_runs:
        for r in v5_runs:
            run_dir = ROOT / r["run_dir"]
            metrics = load_json(run_dir / "controlled_metrics.json") or {}
            total = r["records"] + r["missing"] if (r["records"] + r["missing"]) > 0 else r["records"]
            valid_coverage = (r["valid"] / total * 100.0) if total else 0.0
            exact = metrics.get("exact_agreement")
            exact_total = metrics.get("total_compared") or total
            exact_pct = (exact / exact_total * 100.0) if exact is not None and exact_total else 0.0
            within_one = metrics.get("within_one_mark", metrics.get("within_0_5_mark"))
            mae = metrics.get("mean_absolute_error")
            print(f"  run_dir: {r['run_dir']}")
            print(f"  expected cases: 46  records: {r['records']}  valid: {r['valid']}  failed: {r['failed']}  invalid: {r['invalid']}  manual_review: {r['manual_review']}  missing: {r['missing']}")
            print(f"  valid coverage: {r['valid']}/{total} = {valid_coverage:.2f}%")
            print(f"  exact agreement: {exact}/{exact_total} = {exact_pct:.2f}%")
            print(f"  within-one-mark: {within_one}/{exact_total}")
            print(f"  MAE: {mae}")
            print(f"  tokens: {r['tokens']}  cost: {r['cost']}  timeouts: {r['timeout_errors']}  retries: {r['retry_attempts']}  stop: {r['stopped_reason']}")
    else:
        print("  No Controlled V5 runs found.")
    print()

    if _pa is not None:
        eval_runs = _pa.eval_progress()
    else:
        eval_runs = _eval_progress()
    print(f"Evaluator runs tracked: {len(eval_runs)}")
    # Production evaluation coverage for current 2,435-question phase
    if _pa is not None:
        cov = _pa.production_eval_coverage()
        print(f"Production evaluation coverage (current 2,435-question phase): {cov['records']} / {cov['target']} ({cov['coverage_pct']}%) across {cov['completed_runs']}/{cov['expected_runs']} expected runs")
    print()
    for er in eval_runs[:15]:
        print(f"  {er['run_dir']}  judge={er['judge_model']} ({er.get('judge_platform','?')})  records={er['records']} valid={er['valid']} failed={er['failed']} tokens={er['tokens']}")
    print()

    print("Tasks:")
    task_list = _pa.dynamic_task_status() if _pa is not None else tasks.get("tasks", [])
    for t in task_list:
        print(f"  [{t['status']}] {t['id']}: {t['task']}")
    if blockers:
        print()
        print("Blockers:")
        for b in blockers:
            print(f"  - {b}")


# ---------------------------------------------------------------------------
# Evaluation monitoring mode (read-only, auto-refresh)
# ---------------------------------------------------------------------------

import argparse as _argparse
import collections as _collections
import datetime as _dt
import os as _os
import time as _time

try:
    import psutil as _psutil
except Exception:
    _psutil = None


def _eval_now_utc():
    return _dt.datetime.now(_dt.timezone.utc)


def _parse_dt_eval(value):
    if not value:
        return None
    if isinstance(value, _dt.datetime):
        return value
    try:
        s = str(value).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return _dt.datetime.fromisoformat(s)
    except Exception:
        return None


def _model_platform_eval(model_id):
    if not model_id:
        return "Unknown"
    reg = load_json(TRACK / "model_registry.json") or {}
    for m in reg.get("models", []):
        if model_id in (m.get("key"), m.get("model_id"), m.get("name")):
            return m.get("platform") or "Unknown"
    low = str(model_id).lower()
    if "gemini" in low:
        return "Google AI Studio"
    if "gpt-oss" in low:
        return "Groq"
    if "mistral-large" in low or "mistral large" in low:
        return "NVIDIA NIM"
    if "mistral" in low:
        return "Cloudflare"
    if "llama" in low:
        return "Cloudflare"
    if "meta" in low or "muse" in low:
        return "OpenRouter"
    if "gemma" in low:
        return "Google AI Studio"
    if "glm" in low:
        if "z-ai" in low or "glm-5" in low:
            return "NVIDIA NIM"
        return "Cloudflare"
    if "minimax" in low or "nemotron" in low:
        return "NVIDIA"
    if "kimi" in low or "moonshot" in low:
        return "NVIDIA NIM"
    return "Unknown"


def _model_name_eval(model_id):
    if not model_id:
        return "Unknown"
    reg = load_json(TRACK / "model_registry.json") or {}
    for m in reg.get("models", []):
        if model_id in (m.get("key"), m.get("model_id")):
            return m.get("name") or model_id
    return str(model_id)


def _judge_platform_eval(judge_model):
    if _pa is not None:
        try:
            return _pa.judge_platform(judge_model)
        except Exception:
            pass
    if not judge_model:
        return "Unknown"
    j = str(judge_model).lower()
    if "gemini" in j:
        return "Google AI Studio"
    if "glm" in j or "z-ai" in j:
        return "NVIDIA NIM"
    if "kimi" in j or "moonshot" in j:
        return "NVIDIA NIM"
    if "mistral" in j:
        return "NVIDIA NIM"
    if "gpt-oss" in j:
        return "Groq"
    return "Unknown"


def _evaluator_pids_for_run(run_dir):
    pids = []
    try:
        rel = str(Path(run_dir).relative_to(ROOT)).replace("\\", "/").lower()
    except Exception:
        rel = str(run_dir).replace("\\", "/").lower()
    if _psutil is None:
        return pids
    for proc in _psutil.process_iter(["pid", "cmdline"]):
        try:
            cl = proc.info.get("cmdline") or []
        except Exception:
            continue
        cmd = " ".join(cl).lower().replace("\\", "/")
        if not cmd:
            continue
        if not any(s in cmd for s in ("auto_marker.py", "run_controlled_evaluation.py",
                                      "run_production_evaluation.py")):
            continue
        if rel and rel in cmd:
            pids.append(proc.info["pid"])
    return pids


def _run_category_eval(run_dir, manifest):
    s = str(run_dir).lower().replace("\\", "/")
    if "controlled" in s:
        return "controlled_validation"
    if "human" in s or "teacher_validation" in s:
        return "human_validation"
    if "expanded" in s:
        return "expanded_benchmark"
    if "_initial" in s:
        return "production_evaluation"
    if "pilot" in s or "main500_scored" in s or "judge_pilots" in s:
        return "historical_pilot"
    if "main500" in s:
        return "original_500"
    bench = str((manifest or {}).get("benchmark") or "").lower().replace("\\", "/")
    if "expanded" in bench:
        return "expanded_benchmark"
    if "v2_scored" in bench or "v2_main" in bench or "v2/benchmark" in bench:
        return "original_500"
    return "other"


def _discover_eval_runs():
    runs = []
    for scores_path in sorted((DATA / "grades").glob("**/scores.jsonl")):
        if any(tok in str(scores_path).lower() for tok in ("backup", "before_recovery", "mock")):
            continue
        run_dir = scores_path.parent
        manifest = load_json(run_dir / "run_manifest.json") or {}
        ckpt = load_json(run_dir / "checkpoint.json") or {}
        records = load_jsonl(scores_path)
        judge_model = manifest.get("judge_model") or (records[0].get("judge_model_id") if records else None)
        evaluated_model = manifest.get("evaluated_model") or (records[0].get("evaluated_model_id") if records else None)
        total = manifest.get("total_cases")
        if total is None:
            total = len(ckpt.get("completed", [])) if isinstance(ckpt.get("completed"), list) else None
        if total is None or total < len(records):
            total = len(records)
        active = False
        if _mu is not None:
            try:
                active = bool(_mu.is_active_run(run_dir))
            except Exception:
                active = False
        if not active:
            lock = run_dir / "run.lock"
            if lock.exists():
                try:
                    ld = json.loads(lock.read_text(encoding="utf-8"))
                    pid = ld.get("pid")
                    if pid is not None:
                        try:
                            _os.kill(int(pid), 0)
                            active = True
                        except Exception:
                            active = False
                except Exception:
                    pass
        if not active and manifest.get("finished_at") is None and manifest.get("stopped_reason") is None and len(records) > 0:
            active = True
        runs.append({
            "run_dir": str(run_dir.relative_to(ROOT)).replace("\\", "/"),
            "run_dir_path": run_dir,
            "manifest": manifest,
            "ckpt": ckpt,
            "records": records,
            "judge_model": judge_model,
            "evaluated_model": evaluated_model,
            "total_expected": int(total or 0),
            "active": active,
            "category": _run_category_eval(run_dir, manifest),
        })
    hg_path = DATA / "teacher_validation" / "internal_human50" / "human_grades.jsonl"
    if hg_path.exists():
        records = load_jsonl(hg_path)
        sample_manifest = load_json(DATA / "teacher_validation" / "internal_human50" / "sample_manifest.json") or {}
        total = len(sample_manifest) if isinstance(sample_manifest, dict) and sample_manifest else 50
        if total < len(records):
            total = len(records)
        runs.append({
            "run_dir": "data/teacher_validation/internal_human50",
            "run_dir_path": hg_path.parent,
            "manifest": {},
            "ckpt": {},
            "records": records,
            "judge_model": "human",
            "evaluated_model": "human_validation",
            "total_expected": int(total or 0),
            "active": False,
            "category": "human_validation",
        })
    return runs


def _build_eval_run_info(run):
    records = run["records"]
    manifest = run["manifest"] or {}
    ckpt = run["ckpt"] or {}
    total = run["total_expected"]
    valid = sum(1 for r in records if r.get("counts_toward_performance") is True)
    invalid = sum(1 for r in records if r.get("review_status") == "invalid_judge_response")
    manual = sum(1 for r in records if r.get("review_status") == "manual_review")
    judge_err = sum(1 for r in records if r.get("review_status") == "judge_error")
    processed = len(records)
    remaining_unprocessed = max(0, total - processed)
    remaining_valid = max(0, total - valid)

    succ_records = [r for r in records if r.get("counts_toward_performance") is True]
    if not succ_records:
        succ_records = [r for r in records if r.get("review_status") in ("ok", "graded", "success")]
    last_q = None
    last_ts = None
    for r in succ_records:
        ts = _parse_dt_eval(r.get("timestamp"))
        if last_ts is None or (ts is not None and ts > last_ts):
            last_ts = ts
            last_q = r.get("question_id") or r.get("eval_id") or r.get("case_id")
    if last_q is None and succ_records:
        lr = succ_records[-1]
        last_q = lr.get("question_id") or lr.get("eval_id") or lr.get("case_id")
        last_ts = _parse_dt_eval(lr.get("timestamp"))

    started = _parse_dt_eval(manifest.get("started_at"))
    finished = _parse_dt_eval(manifest.get("finished_at"))
    now = _eval_now_utc()
    if started is None and records:
        ts_list = [_parse_dt_eval(r.get("timestamp")) for r in records if r.get("timestamp")]
        ts_list = [t for t in ts_list if t is not None]
        if ts_list:
            started = min(ts_list)
    if finished is None and records and not run.get("active"):
        ts_list = [_parse_dt_eval(r.get("timestamp")) for r in records if r.get("timestamp")]
        ts_list = [t for t in ts_list if t is not None]
        if ts_list:
            finished = max(ts_list)
    if run.get("active"):
        end = now
    else:
        end = finished or now
    elapsed = (end - started).total_seconds() if (started and end) else None
    throughput = (processed / elapsed) if (elapsed and elapsed > 0) else None
    speed_str = f"{throughput * 60:.2f} records/min" if throughput else "n/a"
    if run.get("active") and throughput and remaining_unprocessed > 0:
        eta_dt = now + _dt.timedelta(seconds=remaining_unprocessed / throughput)
        eta_str = eta_dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    else:
        eta_str = "n/a"

    api_calls = manifest.get("actual_api_requests")
    if api_calls is None:
        api_calls = manifest.get("request_count")
    if api_calls is None:
        api_calls = manifest.get("estimated_api_requests")
    if api_calls is None:
        api_calls = 0

    input_tokens = sum((r.get("token_usage") or {}).get("prompt", 0) or 0 for r in records)
    output_tokens = sum((r.get("token_usage") or {}).get("completion", 0) or 0 for r in records)
    cost = ckpt.get("cumulative_cost_usd")
    if cost is None:
        cost = manifest.get("cumulative_cost_usd")
    if cost is None:
        cost = 0
    cum_tokens = ckpt.get("cumulative_tokens")
    if cum_tokens is None:
        cum_tokens = manifest.get("cumulative_tokens")

    sr = manifest.get("stopped_reason")
    if sr and ("rate" in str(sr).lower() or "quota" in str(sr).lower()):
        rl_status = "RATE LIMITED"
    elif run.get("active"):
        rl_status = "OK"
    elif sr:
        rl_status = "STOPPED"
    else:
        rl_status = "COMPLETED"

    timeout_errors = manifest.get("timeout_errors", 0)
    if timeout_errors is None:
        timeout_errors = 0
    retry_attempts = manifest.get("retry_attempts", 0)
    if retry_attempts is None:
        retry_attempts = 0

    evaluated_model = run["evaluated_model"] or "unknown"
    judge_model = run["judge_model"] or "unknown"
    active_pids = _evaluator_pids_for_run(run["run_dir_path"])

    return {
        "run_dir": run["run_dir"],
        "category": run["category"],
        "evaluated_model": evaluated_model,
        "evaluated_platform": _model_platform_eval(evaluated_model),
        "judge_model": judge_model,
        "judge_platform": _judge_platform_eval(judge_model),
        "active_pids": active_pids,
        "total_expected": total,
        "processed": processed,
        "valid": valid,
        "invalid": invalid,
        "manual_review": manual,
        "judge_errors": judge_err,
        "remaining_unprocessed": remaining_unprocessed,
        "remaining_valid": remaining_valid,
        "last_q": last_q or "n/a",
        "last_ts": last_ts.strftime("%Y-%m-%d %H:%M:%S UTC") if last_ts else "n/a",
        "speed": speed_str,
        "eta": eta_str,
        "api_calls": api_calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cumulative_tokens": cum_tokens,
        "cost": cost,
        "rl_status": rl_status,
        "timeout_errors": timeout_errors,
        "retry_attempts": retry_attempts,
        "stopped_reason": sr,
        "active": run.get("active", False),
    }


def _production_five_models():
    models = []
    if _pa is not None:
        try:
            for key in _pa.PRODUCTION_PHASE_MODELS:
                name = key
                platform = "Unknown"
                reg = load_json(TRACK / "model_registry.json") or {}
                for m in reg.get("models", []):
                    if m.get("key") == key:
                        name = m.get("name") or key
                        platform = m.get("platform") or platform
                        break
                models.append((key, name, platform))
            if models:
                return models
        except Exception:
            pass
    reg = load_json(TRACK / "model_registry.json") or {}
    for m in reg.get("models", []):
        if m.get("key") in ("gemini-3.5-flash-lite", "gpt-oss-120b", "gpt-oss-20b",
                            "mistral-small-3.1", "llama-4-scout"):
            models.append((m.get("key"), m.get("name"), m.get("platform")))
    return models


def _render_eval_monitor():
    now = _eval_now_utc()
    print("CBSE-Bench Evaluation Monitor (read-only)")
    print("=" * 78)
    print(f"Refreshed: {now.strftime('%Y-%m-%d %H:%M:%S UTC')}  |  Auto-refresh: 10s  |  No API calls")
    print()

    runs = _discover_eval_runs()
    infos = [_build_eval_run_info(r) for r in runs]

    print("Five expected production evaluation models (from configuration):")
    print("-" * 78)
    for key, name, platform in _production_five_models():
        present = any(i["category"] == "production_evaluation" and
                      (i["evaluated_model"] == key or _model_name_eval(i["evaluated_model"]) == name)
                      for i in infos)
        status = "run present" if present else "pending"
        print(f"  {name}  |  platform={platform}  |  {status}")
    print()

    category_labels = [
        ("controlled_validation", "CONTROLLED VALIDATION"),
        ("human_validation", "HUMAN VALIDATION"),
        ("production_evaluation", "PRODUCTION EVALUATION"),
        ("historical_pilot", "HISTORICAL PILOT EVALUATIONS"),
        ("original_500", "ORIGINAL 500-QUESTION BENCHMARK"),
        ("expanded_benchmark", "EXPANDED BENCHMARK"),
        ("other", "OTHER"),
    ]

    for cat_key, cat_label in category_labels:
        cat_infos = [i for i in infos if i["category"] == cat_key]
        print(cat_label)
        print("-" * 78)
        if not cat_infos:
            print("  (none)")
            print()
            continue
        for i in cat_infos:
            print(f"  Run: {i['run_dir']}")
            print(f"    Evaluated model: {i['evaluated_model']} ({i['evaluated_platform']})")
            print(f"    Judge model: {i['judge_model']} ({i['judge_platform']})")
            pids = ", ".join(str(p) for p in i["active_pids"]) if i["active_pids"] else "none"
            print(f"    Active evaluator process ID(s): {pids}")
            print(f"    Total expected questions: {i['total_expected']}")
            print(f"    Processed records: {i['processed']}")
            print(f"    Valid grades: {i['valid']}")
            print(f"    Invalid grades: {i['invalid']}")
            print(f"    Manual review cases: {i['manual_review']}")
            print(f"    Judge errors: {i['judge_errors']}")
            print(f"    Remaining unprocessed questions: {i['remaining_unprocessed']}")
            print(f"    Remaining valid grades needed: {i['remaining_valid']}")
            print(f"    Last successfully graded question ID: {i['last_q']}")
            print(f"    Last successful grading timestamp: {i['last_ts']}")
            print(f"    Current processing speed: {i['speed']}")
            print(f"    Estimated completion time: {i['eta']}")
            print(f"    Total API calls: {i['api_calls']}")
            print(f"    Input tokens: {i['input_tokens']}")
            print(f"    Output tokens: {i['output_tokens']}")
            print(f"    Recorded cost (USD): {i['cost']}")
            print(f"    Rate-limit status: {i['rl_status']}")
            print(f"    Timeout errors: {i['timeout_errors']}")
            print(f"    Retry attempts: {i['retry_attempts']}")
            print(f"    Current stopped_reason: {i['stopped_reason']}")
            print()

    prod_records = []
    for r in runs:
        if r["category"] == "production_evaluation":
            prod_records.extend(r["records"])
    print("PRODUCTION NON-VALID CATEGORIZATION")
    print("-" * 78)
    if prod_records:
        total_prod = len(prod_records)
        valid_prod = sum(1 for r in prod_records if r.get("counts_toward_performance") is True)
        print(f"  Production records: {total_prod}  |  Valid: {valid_prod}  |  Non-valid: {total_prod - valid_prod}")
        cat = _collections.Counter()
        for r in prod_records:
            if r.get("counts_toward_performance") is True:
                continue
            cat[(r.get("review_status"), r.get("error_status"))] += 1
        if cat:
            for (rs, es), n in cat.items():
                print(f"    review_status={rs!r}  error_status={es!r}: {n}")
        else:
            print("  No non-valid production records.")
    else:
        print("  No production evaluation records found.")
    print()

    # Manual-review recovery summary (GLM 5.3 Flash production grades, all models)
    mr_dirs = sorted((DATA / "grades" / "glm-5.3-flash").glob("*_initial"))
    all_mr_scores = []
    all_mr_audit = []
    for d in mr_dirs:
        all_mr_scores.extend(load_jsonl(d / "scores.jsonl"))
        all_mr_audit.extend(load_jsonl(d / "manual_review_audit.jsonl"))
    original_mr_count = len(all_mr_audit) if all_mr_audit else sum(1 for r in all_mr_scores if r.get("review_status") == "manual_review")
    retried_cases = sum(1 for r in all_mr_scores if r.get("manual_review_retried"))
    resolved_cases = sum(1 for r in all_mr_scores if r.get("manual_review_retried") and r.get("counts_toward_performance") is True)
    remaining_mr = sum(1 for r in all_mr_scores if r.get("review_status") == "manual_review")
    valid_mr = sum(1 for r in all_mr_scores if r.get("counts_toward_performance") is True)
    total_mr = len(all_mr_scores)
    valid_coverage_mr = (valid_mr / total_mr * 100.0) if total_mr else 0.0
    print("MANUAL-REVIEW RECOVERY (GLM 5.3 Flash, all production models)")
    print("-" * 78)
    print(f"  Original manual-review count: {original_mr_count}")
    print(f"  Retried cases: {retried_cases}")
    print(f"  Successfully resolved: {resolved_cases}")
    print(f"  Remaining manual-review: {remaining_mr}")
    print(f"  Valid grading coverage: {valid_mr}/{total_mr} = {valid_coverage_mr:.2f}%")
    print()

    # Agreement between GLM 5.3 Flash and GPT-OSS 120B (Groq) on Gemini answers
    gpt_mr_path = DATA / "grades" / "gpt-oss-120b" / "gemini-3.5-flash-lite_initial" / "scores.jsonl"
    if glm_mr_scores and gpt_mr_path.exists():
        try:
            import judge_comparison as _jc
            _glm = _jc.load_scores(glm_mr_dir / "scores.jsonl")
            _gpt = _jc.load_scores(gpt_mr_path)
            _res = _jc.compare_judges({"glm": _glm, "gptoss": _gpt})
            _pw = _res.get("pairwise", {}).get("glm_vs_gptoss", {})
            print("JUDGE AGREEMENT (GLM 5.3 Flash vs GPT-OSS 120B)")
            print("-" * 78)
            print(f"  Common questions: {_pw.get('common_questions')}")
            print(f"  Exact agreement: {_pw.get('exact_agreement')} ({_pw.get('exact_agreement_pct')}%)")
            print(f"  Within one mark: {_pw.get('within_one_mark')} ({_pw.get('within_one_mark_pct')}%)")
            print(f"  Mean absolute difference: {_pw.get('mean_absolute_difference')}")
            print(f"  Signed bias (GLM - GPT-OSS): {_pw.get('signed_bias')}")
            print(f"  Rubric-level agreement: {_pw.get('rubric_level_agreement_pct')}%")
            print(f"  Unresolved disagreements: {_pw.get('unresolved_disagreement_count', len(_pw.get('unresolved_disagreements', [])))}")
            print()
        except Exception as _e:
            print(f"  Judge agreement unavailable: {_e}")
            print()

    global_pids = set()
    for i in infos:
        global_pids.update(i["active_pids"])
    print(f"Active evaluator process IDs (all): {', '.join(str(p) for p in sorted(global_pids)) if global_pids else 'none'}")
    print()


def eval_monitor_main(args=None):
    from ea465_live import Release, report
    release = Release()
    if args is None:
        ns = _argparse.Namespace(once=False, iterations=0, interval=10)
        args = ns
    iterations = getattr(args, "iterations", 0) or 0
    if getattr(args, "once", False):
        iterations = 1
    interval = getattr(args, "interval", 10) or 10
    count = 0
    while True:
        report(release)
        count += 1
        if iterations and count >= iterations:
            break
        if getattr(args, "once", False):
            break
        _time.sleep(interval)


def _main_cli():
    parser = _argparse.ArgumentParser(description="CBSE-Bench terminal monitor (read-only)")
    parser.add_argument("--eval", "--evaluation", "--eval-monitor", "--monitor-eval",
                        action="store_true", dest="eval_mode",
                        help="Run dedicated evaluation monitoring mode")
    parser.add_argument("--once", action="store_true", help="Print once and exit")
    parser.add_argument("--iterations", type=int, default=0, help="Number of refresh iterations (0=infinite)")
    parser.add_argument("--interval", type=int, default=10, help="Refresh interval in seconds")
    args = parser.parse_args()
    if args.eval_mode:
        eval_monitor_main(args)
    else:
        main()


if __name__ == "__main__":
    _main_cli()
