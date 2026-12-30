import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import migration_utils as mu
try:
    import cbse_bench_site as site
    CANONICAL_MODEL_IDS = {m.get("model_id") for m in site.CANONICAL_MODELS if m.get("model_id")}
except Exception:
    CANONICAL_MODEL_IDS = None

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"

V2_HASH = mu.V2_HASH
V3_HASH = mu.V3_HASH


def discover_runs():
    by_model = {}
    for manifest_path in RUNS.glob("**/run_manifest.json"):
        run_dir = manifest_path.parent
        manifest = mu._read_json(manifest_path) or {}
        checkpoint = mu._read_json(run_dir / "checkpoint.json") or {}
        answers = run_dir / "answers.jsonl"
        if not answers.exists():
            continue
        if manifest.get("mock"):
            continue
        model = manifest.get("model") or checkpoint.get("model")
        if not model:
            continue
        bh = manifest.get("benchmark_hash") or checkpoint.get("benchmark_hash")
        if bh not in (V2_HASH, V3_HASH):
            continue
        by_model.setdefault(model, {"initial": [], "expanded": []})
        entry = {"dir": run_dir, "manifest": manifest, "checkpoint": checkpoint, "hash": bh}
        if bh == V2_HASH:
            by_model[model]["initial"].append(entry)
        else:
            by_model[model]["expanded"].append(entry)
    return by_model


def run_dir_name(model: str, provider: str) -> str:
    slug = model.replace("/", "-").replace(":", "-")
    return f"{provider or 'unknown'}-{slug}"


def main():
    ap = argparse.ArgumentParser(description="Safely migrate initial answers into expanded runs.")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--create-missing", action="store_true", help="Create expanded runs for models that have none.")
    ap.add_argument("--force-active", action="store_true", help="Allow modifying runs that appear active (not recommended).")
    ap.add_argument("--model", default=None, help="Only migrate this model id.")
    args = ap.parse_args()

    by_model = discover_runs()
    if CANONICAL_MODEL_IDS:
        by_model = {m: r for m, r in by_model.items() if m in CANONICAL_MODEL_IDS}
    print("Discovered models:", len(by_model))
    for model, runs in sorted(by_model.items()):
        if args.model and model != args.model:
            continue
        initial_runs = runs["initial"]
        expanded_runs = runs["expanded"]
        print(f"\n=== {model} ===")
        print("  initial runs:", len(initial_runs))
        print("  expanded runs:", len(expanded_runs))
        if not initial_runs:
            print("  no initial run; skipping")
            continue
        # choose latest initial by mtime
        initial_entry = max(initial_runs, key=lambda e: e["dir"].stat().st_mtime)
        initial_dir = initial_entry["dir"]
        if expanded_runs:
            # choose expanded run with most records, then latest
            expanded_entry = max(expanded_runs, key=lambda e: ( (e["dir"] / "answers.jsonl").stat().st_size, e["dir"].stat().st_mtime))
            expanded_dir = expanded_entry["dir"]
            if mu.is_active_run(expanded_dir) and not args.force_active:
                print(f"  expanded run appears active: {expanded_dir}; skipping migration")
                continue
        else:
            if not args.create_missing:
                print("  no expanded run; use --create-missing to create one")
                continue
            provider = initial_entry["manifest"].get("provider") or initial_entry["checkpoint"].get("provider") or "unknown"
            expanded_dir = RUNS / run_dir_name(model, provider) / "full2000"
            print(f"  creating expanded run: {expanded_dir}")

        try:
            summary = mu.safe_merge_runs(
                initial_dir,
                expanded_dir,
                ROOT,
                dry_run=args.dry_run,
                force=args.force_active,
                create_expanded=(not expanded_runs and args.create_missing),
            )
            print("  initial success:", summary["initial_success"])
            print("  expanded success:", summary["expanded_success"])
            print("  merged success:", summary["merged_success"])
            print("  additional unique:", summary["additional_unique_success"])
            print("  conflicts:", len(summary["conflicts"]))
            if summary["config_mismatches"]:
                print("  config mismatches:", summary["config_mismatches"])
        except Exception as e:
            print("  ERROR:", repr(e))


if __name__ == "__main__":
    main()
