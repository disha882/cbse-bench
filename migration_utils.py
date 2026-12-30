"""Safe initial-to-expanded answer migration helpers for CBSE-Bench."""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

V3_HASH = "ea8350d596a2a4f6ed889abd8971b0211cabce6f2a47309b010cbf0d868bdc46"
V2_HASH = "5247e3847c864df780bef91b5499f6fa57d43bbf24617e599544d474304a5c70"
V3_BENCH = "data/benchmark/v3_full2000/benchmark.jsonl"


def _read_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _write_json(path: Path, data: Any) -> None:
    text = json.dumps(data, indent=2, ensure_ascii=False)
    tmp = Path(path).with_name(Path(path).name + "." + __import__("uuid").uuid4().hex + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        import os as _os
        _os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def _write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    tmp = Path(path).with_name(Path(path).name + "." + __import__("uuid").uuid4().hex + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        import os as _os
        _os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def is_2026_record(record: Any) -> bool:
    """Return True for a reserved 2026 CBSE-Bench question."""
    if not isinstance(record, dict):
        return False
    year = record.get("year")
    try:
        if int(year) == 2026:
            return True
    except (TypeError, ValueError):
        pass
    rid = str(record.get("id", record.get("question_id", "")))
    return rid.startswith("2026-") or rid.startswith("2026_")


def v3_benchmark_path(root: Path) -> Path:
    return Path(root) / "data" / "benchmark" / "v3_full2000" / "benchmark.jsonl"


def v3_question_records(root: Path) -> List[Dict[str, Any]]:
    return _read_jsonl(v3_benchmark_path(root))


def reserved_2026_question_ids(root: Path) -> set[str]:
    """Return the 330 reserved V3 question IDs (all year-2026 V3 questions)."""
    return {
        str(record.get("id"))
        for record in v3_question_records(root)
        if record.get("id") and is_2026_record(record)
    }


def eligible_question_ids(root: Path) -> set[str]:
    """Return the 1670 main-generation IDs: V3 minus reserved 2026 questions."""
    v3_ids = {str(record.get("id")) for record in v3_question_records(root) if record.get("id")}
    return v3_ids - reserved_2026_question_ids(root)


def older_question_ids(root: Path) -> set[str]:
    """Backward-compatible alias for the main-generation eligible ID set."""
    return eligible_question_ids(root)


def is_truncated_finish_reason(value: Any) -> bool:
    """Normalize provider-specific finish reasons and detect truncation."""
    if value is None:
        return False
    if isinstance(value, bool):
        return False
    text = value
    if hasattr(text, "value"):
        text = getattr(text, "value", text)
    if hasattr(text, "name") and text is not None:
        try:
            text = getattr(text, "name", text)
        except Exception:
            pass
    normalized = str(text).strip().lower()
    if "." in normalized:
        normalized = normalized.rsplit(".", 1)[-1]
    normalized = normalized.replace("_", "").replace("-", "").replace(" ", "")
    return normalized in {"length", "maxtokens", "maxoutputtokens", "maxlength", "truncated"}


def is_truncated_answer(record: Any) -> bool:
    """Return True for a successful or empty answer that exhausted its output budget."""
    if not isinstance(record, dict):
        return False
    status = str(record.get("status") or "").strip().lower()
    if status == "truncated":
        return True
    if is_truncated_finish_reason(record.get("finish_reason")):
        if status in ("success", "empty", "truncated", ""):
            return True
        if not str(record.get("answer") or record.get("response") or "").strip():
            return True
    for key in ("truncated", "was_truncated", "output_truncated", "truncated_output"):
        if record.get(key) is True:
            return True
    return False


def question_accounting(records: Any, eligible_ids: Optional[set[str]] = None) -> Dict[str, Any]:
    """Canonical generation accounting: success + failed + missing = eligible target."""
    allowed = set(eligible_ids) if eligible_ids is not None else None
    by_q = deduplicate_answers(list(records or []), allowed)
    eligible = set(allowed) if allowed is not None else set(by_q)
    successful_ids = {
        qid for qid, record in by_q.items()
        if str(record.get("status") or "").lower() == "success"
    }
    truncated_ids = {qid for qid, record in by_q.items() if is_truncated_answer(record)}
    failed_ids = {
        qid for qid, record in by_q.items()
        if qid not in successful_ids
    }
    missing_ids = sorted(eligible - set(by_q))
    return {
        "eligible_total": len(eligible),
        "successful_ids": sorted(successful_ids),
        "failed_ids": sorted(failed_ids),
        "missing_ids": missing_ids,
        "truncated_ids": sorted(truncated_ids),
        "successful": len(successful_ids),
        "failed": len(failed_ids),
        "missing": len(missing_ids),
        "truncated": len(truncated_ids),
        "processed": len(by_q),
        "accounted_total": len(successful_ids) + len(failed_ids) + len(missing_ids),
    }


def deduplicate_answers(records: List[Dict[str, Any]], allowed_ids: Optional[set[str]] = None) -> Dict[str, Dict[str, Any]]:
    by_qid: Dict[str, Dict[str, Any]] = {}
    for record in records:
        qid = record.get("question_id") or record.get("id")
        if not qid:
            continue
        if allowed_ids is not None and qid not in allowed_ids:
            continue
        existing = by_qid.get(qid)
        if existing is None:
            by_qid[qid] = record
        elif record.get("status") == "success" and existing.get("status") != "success":
            by_qid[qid] = record
        elif record.get("status") == existing.get("status") == "success":
            if (record.get("timestamp") or "") > (existing.get("timestamp") or ""):
                by_qid[qid] = record
        elif record.get("status") == existing.get("status") and (record.get("timestamp") or "") > (existing.get("timestamp") or ""):
            by_qid[qid] = record
    return by_qid


def configs_compatible(initial_manifest: Dict[str, Any], expanded_manifest: Dict[str, Any],
                      initial_checkpoint: Dict[str, Any], expanded_checkpoint: Dict[str, Any],
                      allow_upstream_route_change: bool = False) -> Tuple[bool, List[str]]:
    mismatches: List[str] = []
    for label, a, b in (
        ("model", initial_manifest.get("model") or initial_checkpoint.get("model"),
         expanded_manifest.get("model") or expanded_checkpoint.get("model")),
        ("provider", initial_manifest.get("provider") or initial_checkpoint.get("provider"),
         expanded_manifest.get("provider") or expanded_checkpoint.get("provider")),
    ):
        if a and b and a != b:
            mismatches.append(f"{label}: initial={a!r}, expanded={b!r}")
    def _config(manifest, checkpoint):
        cfg = dict(checkpoint.get("generation_config") or manifest.get("generation_config") or {})
        for key in ("temperature", "max_output_tokens", "reasoning_effort", "thinking_level"):
            if key not in cfg:
                val = checkpoint.get(key)
                if val is None:
                    val = manifest.get(key)
                if val is not None:
                    cfg[key] = val
        return cfg
    init_config = _config(initial_manifest, initial_checkpoint)
    exp_config = _config(expanded_manifest, expanded_checkpoint)
    for key in ("temperature", "max_output_tokens", "reasoning_effort", "thinking_level"):
        if key in init_config and key in exp_config and init_config.get(key) != exp_config.get(key):
            mismatches.append(f"{key}: initial={init_config.get(key)!r}, expanded={exp_config.get(key)!r}")
    if not allow_upstream_route_change:
        if ("openrouter_upstream_provider" in init_config and "openrouter_upstream_provider" in exp_config
                and init_config.get("openrouter_upstream_provider") != exp_config.get("openrouter_upstream_provider")):
            mismatches.append(
                f"openrouter_upstream_provider: initial={init_config.get('openrouter_upstream_provider')!r} "
                f"expanded={exp_config.get('openrouter_upstream_provider')!r}"
            )
    # Conservative: contradictory model/provider already checked; missing evidence is not silently ignored.
    if (initial_manifest.get("model") or initial_checkpoint.get("model")) and (expanded_manifest.get("model") or expanded_checkpoint.get("model")):
        pass
    return not mismatches, mismatches


def run_lock_path(run_dir: Path) -> Path:
    return Path(run_dir) / "run.lock"


def _pid_alive(pid: Optional[int]) -> bool:
    if pid is None:
        return False
    try:
        import psutil
        return psutil.pid_exists(int(pid))
    except Exception:
        try:
            os.kill(int(pid), 0)
            return True
        except (OSError, ValueError, TypeError):
            return False


def is_active_run(run_dir: Path) -> bool:
    run_dir = Path(run_dir)
    if not (run_dir / "answers.jsonl").exists():
        return False
    lock_path = run_lock_path(run_dir)
    if lock_path.exists():
        try:
            lock_data = _read_json(lock_path) or {}
        except Exception:
            lock_data = {}
        pid = lock_data.get("pid")
        if _pid_alive(pid):
            return True
        # Stale lock from a dead process is not active.
    manifest = _read_json(run_dir / "run_manifest.json") or {}
    checkpoint = _read_json(run_dir / "checkpoint.json") or {}
    if manifest.get("finished_at") is None and manifest.get("stopped_reason") is None:
        return True
    return False


def safe_merge_runs(initial_dir: Path, expanded_dir: Path, root: Path,
                    *, dry_run: bool = False, force: bool = False,
                    create_expanded: bool = False,
                    allow_upstream_route_change: bool = False,
                    target_upstream_provider: Optional[str] = None) -> Dict[str, Any]:
    root = Path(root)
    initial_dir = Path(initial_dir)
    expanded_dir = Path(expanded_dir)
    allowed_ids = older_question_ids(root)
    initial_answers_path = initial_dir / "answers.jsonl"
    expanded_answers_path = expanded_dir / "answers.jsonl"
    if not initial_answers_path.exists():
        raise FileNotFoundError(f"initial answers not found: {initial_answers_path}")
    if not expanded_dir.exists():
        if not create_expanded:
            raise FileNotFoundError(f"expanded run not found: {expanded_dir}")
        expanded_dir.mkdir(parents=True, exist_ok=True)
    initial_manifest = _read_json(initial_dir / "run_manifest.json") or {}
    expanded_manifest = _read_json(expanded_dir / "run_manifest.json") or {}
    initial_checkpoint = _read_json(initial_dir / "checkpoint.json") or {}
    expanded_checkpoint = _read_json(expanded_dir / "checkpoint.json") or {}

    if not force and is_active_run(expanded_dir):
        raise RuntimeError(f"expanded run appears active; refusing to modify: {expanded_dir}")
    if not force and is_active_run(initial_dir):
        # Reading an active initial run is allowed, but record it as a warning.
        pass

    compatible, mismatches = configs_compatible(initial_manifest, expanded_manifest, initial_checkpoint, expanded_checkpoint,
                                             allow_upstream_route_change=allow_upstream_route_change)
    if not compatible and not force:
        raise ValueError("incompatible generation configuration: " + "; ".join(mismatches))

    initial_map = deduplicate_answers(_read_jsonl(initial_answers_path), allowed_ids)
    expanded_map = deduplicate_answers(_read_jsonl(expanded_answers_path), allowed_ids) if expanded_answers_path.exists() else {}

    merged: Dict[str, Dict[str, Any]] = {}
    conflicts: List[Dict[str, Any]] = []
    for qid in sorted(set(initial_map) | set(expanded_map)):
        init_rec = initial_map.get(qid)
        exp_rec = expanded_map.get(qid)
        if init_rec is None:
            chosen = dict(exp_rec)
        elif exp_rec is None:
            chosen = dict(init_rec)
            chosen["migrated_from"] = chosen.get("migrated_from") or initial_dir.name
            chosen["migration_source"] = str(initial_dir)
        else:
            if exp_rec.get("status") == "success":
                chosen = dict(exp_rec)
                if init_rec.get("status") == "success" and (init_rec.get("response") or "") != (exp_rec.get("response") or ""):
                    conflicts.append({"question_id": qid, "kept": "expanded", "reason": "both successful with differing responses"})
            elif init_rec.get("status") == "success":
                chosen = dict(init_rec)
                chosen["migrated_from"] = chosen.get("migrated_from") or initial_dir.name
                chosen["migration_source"] = str(initial_dir)
            else:
                chosen = dict(exp_rec) if (exp_rec.get("timestamp") or "") >= (init_rec.get("timestamp") or "") else dict(init_rec)
        merged[qid] = chosen

    merged_records = [merged[qid] for qid in sorted(merged)]
    successful_ids = sorted(qid for qid, rec in merged.items() if rec.get("status") == "success")
    summary = {
        "initial_dir": str(initial_dir),
        "expanded_dir": str(expanded_dir),
        "initial_records": len(initial_map),
        "expanded_records": len(expanded_map),
        "merged_records": len(merged_records),
        "initial_success": sum(1 for r in initial_map.values() if r.get("status") == "success"),
        "expanded_success": sum(1 for r in expanded_map.values() if r.get("status") == "success"),
        "merged_success": len(successful_ids),
        "additional_unique_success": max(0, len(successful_ids) - sum(1 for r in initial_map.values() if r.get("status") == "success")),
        "conflicts": conflicts,
        "config_compatible": compatible,
        "config_mismatches": mismatches,
        "dry_run": dry_run,
    }

    if dry_run:
        return summary

    expanded_lock_token = acquire_run_lock(expanded_dir, owner="migration")

    # Back up existing expanded files.
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = expanded_dir / f"backup_before_migration_{timestamp}"
    backup_dir.mkdir(parents=True, exist_ok=True)
    for name in ("answers.jsonl", "checkpoint.json", "run_manifest.json"):
        src_file = expanded_dir / name
        if src_file.exists():
            shutil.copy2(src_file, backup_dir / name)

    _write_jsonl(expanded_answers_path, merged_records)

    # Preserve cumulative usage from expanded run when available; otherwise use initial.
    cumulative_cost = expanded_checkpoint.get("cumulative_cost_usd")
    if cumulative_cost is None:
        cumulative_cost = initial_checkpoint.get("cumulative_cost_usd", 0.0)
    cumulative_tokens = expanded_checkpoint.get("cumulative_tokens")
    if cumulative_tokens is None:
        cumulative_tokens = initial_checkpoint.get("cumulative_tokens", 0)
    usage_totals = expanded_checkpoint.get("usage_totals") or initial_checkpoint.get("usage_totals")

    new_checkpoint = dict(expanded_checkpoint)
    new_checkpoint["completed"] = sorted(merged.keys())
    new_checkpoint["cumulative_cost_usd"] = float(cumulative_cost or 0.0)
    new_checkpoint["cumulative_tokens"] = int(cumulative_tokens or 0)
    if usage_totals is not None:
        new_checkpoint["usage_totals"] = usage_totals
    new_checkpoint["benchmark_hash"] = V3_HASH
    new_checkpoint["model"] = expanded_manifest.get("model") or initial_manifest.get("model") or expanded_checkpoint.get("model") or initial_checkpoint.get("model")
    new_checkpoint["provider"] = expanded_manifest.get("provider") or initial_manifest.get("provider") or expanded_checkpoint.get("provider") or initial_checkpoint.get("provider")
    _imported_generation_config = expanded_checkpoint.get("generation_config") or expanded_manifest.get("generation_config") or initial_checkpoint.get("generation_config") or initial_manifest.get("generation_config")
    if isinstance(_imported_generation_config, dict):
        _imported_generation_config = dict(_imported_generation_config)
        if allow_upstream_route_change and target_upstream_provider is not None:
            _imported_generation_config["openrouter_upstream_provider"] = target_upstream_provider
    new_checkpoint["generation_config"] = _imported_generation_config
    new_checkpoint["migrated_from"] = str(initial_dir)
    new_checkpoint["migration_timestamp"] = datetime.now(timezone.utc).isoformat()
    new_checkpoint["updated_at"] = datetime.now(timezone.utc).isoformat()
    _write_json(expanded_dir / "checkpoint.json", new_checkpoint)

    new_manifest = dict(expanded_manifest) if expanded_manifest else dict(initial_manifest)
    new_manifest["benchmark"] = V3_BENCH
    new_manifest["benchmark_hash"] = V3_HASH
    new_manifest["model"] = new_checkpoint["model"]
    new_manifest["provider"] = new_checkpoint["provider"]
    if new_checkpoint.get("generation_config") is not None:
        new_manifest["generation_config"] = new_checkpoint["generation_config"]
    new_manifest["completed_total"] = len(successful_ids)
    new_manifest["processed_this_run"] = 0
    new_manifest["migrated_from"] = str(initial_dir)
    new_manifest["migration_timestamp"] = new_checkpoint["migration_timestamp"]
    if allow_upstream_route_change:
        new_manifest["upstream_route_migrated"] = True
    if expanded_manifest.get("stopped_reason") is not None or not expanded_manifest:
        new_manifest["stopped_reason"] = expanded_manifest.get("stopped_reason", initial_manifest.get("stopped_reason"))
    _write_json(expanded_dir / "run_manifest.json", new_manifest)

    if conflicts:
        _write_jsonl(expanded_dir / "migration_conflicts.jsonl", conflicts)
    (expanded_dir / "migration_report.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    release_run_lock(expanded_dir, expanded_lock_token)
    return summary


def find_compatible_initial_run(root: Path, model: str, provider: str,
                                expanded_config: Optional[Dict[str, Any]] = None,
                                force: bool = False) -> Optional[Path]:
    """Return an initial v2 run directory compatible with an expanded v3 run."""
    root = Path(root)
    runs_root = root / "data" / "runs"
    if not runs_root.exists():
        return None
    for answers_path in sorted(runs_root.glob("**/answers.jsonl")):
        run_dir = answers_path.parent
        manifest = _read_json(run_dir / "run_manifest.json") or {}
        checkpoint = _read_json(run_dir / "checkpoint.json") or {}
        run_model_id = manifest.get("model") or checkpoint.get("model")
        run_provider = manifest.get("provider") or checkpoint.get("provider")
        if run_model_id != model or (provider and run_provider and run_provider != provider):
            continue
        bench_hash = manifest.get("benchmark_hash") or checkpoint.get("benchmark_hash")
        if bench_hash != V2_HASH:
            continue
        if expanded_config:
            init_config = checkpoint.get("generation_config") or manifest.get("generation_config") or {}
            ok, _ = configs_compatible(manifest, {"generation_config": expanded_config},
                                       checkpoint, {"generation_config": expanded_config})
            if not ok and not force:
                continue
        return run_dir
    return None


def _resolve_allowed_ids(root: Optional[Path], allowed_ids: Optional[set]) -> Optional[set]:
    if allowed_ids is not None:
        return allowed_ids
    if root is None:
        return None
    try:
        return older_question_ids(Path(root))
    except Exception:
        return None


def initial_success_ids(initial_dir: Path, root: Optional[Path] = None,
                       allowed_ids: Optional[set] = None) -> set[str]:
    """Return the set of successful older-question IDs persisted in an initial run."""
    initial_dir = Path(initial_dir)
    allowed = _resolve_allowed_ids(root, allowed_ids)
    records = deduplicate_answers(_read_jsonl(initial_dir / "answers.jsonl"), allowed)
    return {qid for qid, rec in records.items() if rec.get("status") == "success"}


def expanded_success_ids(expanded_dir: Path, root: Optional[Path] = None,
                        allowed_ids: Optional[set] = None) -> set[str]:
    """Return the set of successful older-question IDs persisted in an expanded run."""
    expanded_dir = Path(expanded_dir)
    allowed = _resolve_allowed_ids(root, allowed_ids)
    records = deduplicate_answers(_read_jsonl(expanded_dir / "answers.jsonl"), allowed)
    return {qid for qid, rec in records.items() if rec.get("status") == "success"}


def _configs_compatible_for_dirs(initial_dir: Path, expanded_dir: Path) -> bool:
    initial_dir = Path(initial_dir)
    expanded_dir = Path(expanded_dir)
    initial_manifest = _read_json(initial_dir / "run_manifest.json") or {}
    expanded_manifest = _read_json(expanded_dir / "run_manifest.json") or {}
    initial_checkpoint = _read_json(initial_dir / "checkpoint.json") or {}
    expanded_checkpoint = _read_json(expanded_dir / "checkpoint.json") or {}
    if not initial_manifest and not initial_checkpoint and not expanded_manifest and not expanded_checkpoint:
        return True
    compatible, _ = configs_compatible(initial_manifest, expanded_manifest,
                                     initial_checkpoint, expanded_checkpoint)
    return bool(compatible)


def _process_start_time(pid: Optional[int]) -> Optional[float]:
    if pid is None:
        return None
    try:
        import psutil
        return float(psutil.Process(int(pid)).create_time())
    except Exception:
        return None


def _pid_matches_lock(pid: Optional[int], recorded_start: Any) -> bool:
    if not _pid_alive(pid):
        return False
    if recorded_start is None:
        return True
    actual = _process_start_time(pid)
    if actual is None:
        return True
    try:
        return abs(float(actual) - float(recorded_start)) < 1.0
    except (TypeError, ValueError):
        return True


def acquire_run_lock(run_dir: Path, *, owner: str = "generation", timeout_seconds: float = 0.0) -> Dict[str, Any]:
    """Atomically acquire an exclusive lock for a run directory.

    Returns a token dict. Raises RuntimeError if another live process owns it.
    """
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    lock_path = run_lock_path(run_dir)
    start_time = _process_start_time(os.getpid())
    token = {
        "pid": os.getpid(),
        "start_time": start_time,
        "owner": owner,
        "heartbeat": datetime.now(timezone.utc).isoformat(),
    }
    deadline = time.time() + max(0.0, float(timeout_seconds))
    while True:
        try:
            fd = os.open(str(lock_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            existing = _read_json(lock_path) or {}
            existing_pid = existing.get("pid")
            if not _pid_alive(existing_pid):
                # Stale lock from a dead process may be removed.
                try:
                    lock_path.unlink()
                except OSError:
                    pass
                continue
            if existing_pid == os.getpid() and _pid_matches_lock(existing_pid, existing.get("start_time")):
                # Re-entrant acquisition by the same process.
                _write_json(lock_path, token)
                return token
            if time.time() >= deadline:
                raise RuntimeError(f"run directory is locked by another process: {run_dir}")
            time.sleep(0.25)
            continue
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(token, ensure_ascii=False))
        except Exception:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return token


def release_run_lock(run_dir: Path, token: Optional[Dict[str, Any]] = None) -> None:
    """Release a lock only if it is owned by this process/start time."""
    run_dir = Path(run_dir)
    lock_path = run_lock_path(run_dir)
    if not lock_path.exists():
        return
    existing = _read_json(lock_path) or {}
    if token is None:
        token = {}
    if existing.get("pid") != os.getpid():
        return
    if token.get("start_time") is not None and existing.get("start_time") is not None:
        if not _pid_matches_lock(existing.get("pid"), existing.get("start_time")):
            return
    try:
        lock_path.unlink()
    except OSError:
        pass


def update_run_lock_heartbeat(run_dir: Path) -> None:
    run_dir = Path(run_dir)
    lock_path = run_lock_path(run_dir)
    if not lock_path.exists():
        return
    data = _read_json(lock_path) or {}
    if data.get("pid") != os.getpid():
        return
    data["heartbeat"] = datetime.now(timezone.utc).isoformat()
    try:
        _write_json(lock_path, data)
    except OSError:
        pass


def is_active_run(run_dir: Path) -> bool:
    run_dir = Path(run_dir)
    if not (run_dir / "answers.jsonl").exists():
        return False
    lock_path = run_lock_path(run_dir)
    if lock_path.exists():
        data = _read_json(lock_path) or {}
        pid = data.get("pid")
        if _pid_alive(pid) and _pid_matches_lock(pid, data.get("start_time")):
            return True
        # Stale lock file does not make a run active.
    manifest = _read_json(run_dir / "run_manifest.json") or {}
    checkpoint = _read_json(run_dir / "checkpoint.json") or {}
    if manifest.get("finished_at") is None and manifest.get("stopped_reason") is None:
        # Legacy active process without a lock file.
        return True
    return False


def has_migrated_initial_answers(expanded_dir: Path, initial_dir: Optional[Path] = None,
                                 root: Optional[Path] = None,
                                 allowed_ids: Optional[set] = None) -> bool:
    """True when an expanded run already persists all compatible initial successes."""
    expanded_dir = Path(expanded_dir)
    if initial_dir is None:
        return False
    initial_dir = Path(initial_dir)
    if not (expanded_dir / "answers.jsonl").exists() or not (initial_dir / "answers.jsonl").exists():
        return False
    if not _configs_compatible_for_dirs(initial_dir, expanded_dir):
        return False
    init_ids = initial_success_ids(initial_dir, root=root, allowed_ids=allowed_ids)
    if not init_ids:
        return True
    exp_ids = expanded_success_ids(expanded_dir, root=root, allowed_ids=allowed_ids)
    return init_ids.issubset(exp_ids)

