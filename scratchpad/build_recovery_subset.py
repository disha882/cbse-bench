"""Build an isolated recovery subset from the frozen v3_full2000 benchmark.

Usage:
  python scratchpad/build_recovery_subset.py \
    --answers data/runs/.../full2000/answers.jsonl \
    --diagnostic-answers scratchpad/diag_.../answers.jsonl \
    --out scratchpad/recovery_....jsonl \
    --manifest scratchpad/recovery_....manifest.json \
    --recovery-provider cloudflare \
    --recovery-model @cf/zai-org/glm-4.7-flash \
    --recovery-max-output-tokens 4096 \
    --recovery-reasoning-effort none
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import migration_utils as mu

SOURCE = Path("data/benchmark/v3_full2000/benchmark.jsonl")
ROOT = Path(".")


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _config_from_record(record: Dict[str, Any]) -> Dict[str, Any]:
    cfg = dict(record.get("model_config") or {})
    for key in ("temperature", "max_output_tokens", "reasoning_effort", "thinking_level"):
        if key not in cfg:
            value = record.get(key)
            if value is not None:
                cfg[key] = value
    if "provider" not in cfg and record.get("provider") is not None:
        cfg["provider"] = record.get("provider")
    return cfg


def _normalize_config(config: Dict[str, Any], provider: str, model: Optional[str]) -> Dict[str, Any]:
    result = dict(config)
    result.setdefault("provider", provider)
    if model is not None:
        result.setdefault("model", model)
    for key in ("temperature", "max_output_tokens", "reasoning_effort", "thinking_level"):
        result.setdefault(key, None)
    return result


def _compatible(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
    keys = ("provider", "model", "temperature", "max_output_tokens", "reasoning_effort", "thinking_level")
    for key in keys:
        if key in left and key in right and left.get(key) != right.get(key):
            return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Build an isolated recovery subset.")
    parser.add_argument("--answers", required=True, help="Production answers.jsonl")
    parser.add_argument("--diagnostic-answers", required=True, help="Diagnostic answers.jsonl")
    parser.add_argument("--out", required=True, help="Output subset JSONL")
    parser.add_argument("--manifest", required=True, help="Output manifest JSON")
    parser.add_argument("--recovery-provider", required=True)
    parser.add_argument("--recovery-model", required=True)
    parser.add_argument("--recovery-max-output-tokens", type=int, required=True)
    parser.add_argument("--recovery-temperature", type=float, default=0.0)
    parser.add_argument("--recovery-reasoning-effort", default=None)
    parser.add_argument("--recovery-thinking-level", default=None, choices=["minimal", "low", "medium", "high"])
    args = parser.parse_args()

    out_path = Path(args.out)
    manifest_path = Path(args.manifest)
    answers_path = Path(args.answers)
    diagnostic_path = Path(args.diagnostic_answers)

    if not SOURCE.is_file():
        raise SystemExit(f"benchmark not found: {SOURCE}")
    if not answers_path.is_file():
        raise SystemExit(f"answers not found: {answers_path}")
    if not diagnostic_path.is_file():
        raise SystemExit(f"diagnostic answers not found: {diagnostic_path}")

    source_rows = _read_jsonl(SOURCE)
    by_id: Dict[str, Dict[str, Any]] = {}
    for row in source_rows:
        qid = row.get("id")
        if not qid:
            raise SystemExit("source row is missing the 'id' field")
        if qid in by_id:
            raise SystemExit(f"duplicate source ID: {qid}")
        if mu.is_2026_record(row):
            continue
        by_id[qid] = row

    eligible = mu.eligible_question_ids(ROOT)
    if set(by_id) != eligible:
        raise SystemExit("source eligible ID set does not match migration_utils.eligible_question_ids()")

    production_rows = _read_jsonl(answers_path)
    production_map = mu.deduplicate_answers(production_rows, eligible)
    successful_production = {
        qid for qid, record in production_map.items()
        if str(record.get("status") or "").lower() == "success"
    }
    remaining = sorted(eligible - successful_production)

    diagnostic_rows = _read_jsonl(diagnostic_path)
    diagnostic_map = mu.deduplicate_answers(diagnostic_rows, eligible)

    recovery_config = _normalize_config(
        {
            "provider": args.recovery_provider,
            "model": args.recovery_model,
            "temperature": args.recovery_temperature,
            "max_output_tokens": args.recovery_max_output_tokens,
            "reasoning_effort": args.recovery_reasoning_effort,
            "thinking_level": args.recovery_thinking_level,
        },
        args.recovery_provider,
        args.recovery_model,
    )

    reused_ids: List[str] = []
    for qid in remaining:
        record = diagnostic_map.get(qid)
        if record is None:
            continue
        if str(record.get("status") or "").lower() != "success":
            continue
        diagnostic_config = _config_from_record(record)
        diagnostic_config = _normalize_config(diagnostic_config, diagnostic_config.get("provider", args.recovery_provider), record.get("model_id") or record.get("requested_model_id"))
        if _compatible(diagnostic_config, recovery_config):
            reused_ids.append(qid)

    reused_set = set(reused_ids)
    recovery_ids = [qid for qid in remaining if qid not in reused_set]

    # Validate subset IDs.
    if len(recovery_ids) != len(set(recovery_ids)):
        raise SystemExit("recovery subset contains duplicate IDs")
    for qid in recovery_ids:
        if qid not in by_id:
            raise SystemExit(f"recovery ID not found in source: {qid}")
        if qid.startswith("2026-") or qid.startswith("2026_"):
            raise SystemExit(f"refusing to include 2026 question: {qid}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for qid in recovery_ids:
            fh.write(json.dumps(by_id[qid], ensure_ascii=False) + "\n")

    # Old configuration distribution for provenance.
    old_configs: Dict[str, int] = {}
    for record in production_map.values():
        key = json.dumps(_config_from_record(record), sort_keys=True)
        old_configs[key] = old_configs.get(key, 0) + 1

    manifest = {
        "source_benchmark": str(SOURCE),
        "production_answers": str(answers_path),
        "diagnostic_answers": str(diagnostic_path),
        "eligible_total": len(eligible),
        "reserved_2026_excluded": len(mu.reserved_2026_question_ids(ROOT)),
        "production_successful": len(successful_production),
        "production_remaining": len(remaining),
        "reused_diagnostic_successes": len(reused_ids),
        "reused_diagnostic_ids": reused_ids,
        "recovery_subset_count": len(recovery_ids),
        "recovery_subset": str(out_path),
        "old_production_config_distribution": old_configs,
        "recovery_config": recovery_config,
        "assertions": {
            "unique_recovery_ids": len(recovery_ids) == len(set(recovery_ids)),
            "no_2026_recovery_ids": all(not (qid.startswith("2026-") or qid.startswith("2026_")) for qid in recovery_ids),
            "remaining_accounted": len(successful_production) + len(reused_ids) + len(recovery_ids) == len(eligible),
        },
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"production remaining: {len(remaining)}")
    print(f"reused compatible diagnostic successes: {len(reused_ids)}")
    print(f"wrote {len(recovery_ids)} recovery records to {out_path}")
    print(f"wrote manifest to {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
PY