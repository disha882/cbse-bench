#!/usr/bin/env python3
"""
Offline model comparison using existing V7 ledger data.
No live API calls, no checkpoint modifications.
Uses only existing graded data from the V7 ledger and grade files.
"""

import json
import hashlib
from pathlib import Path
from collections import Counter, defaultdict

# Root directories
ROOT = Path(".")
PIN = "92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
V3_CONFIG = "boundless_reasoning_low_v3_spans_v1"

GRADES_DIR = Path(f"data/grades/ea465_v7_live") / PIN / "vercel"
V7_MAIN_LEDGER = Path("data/results/ea465_v7") / PIN / "main" / "ledger.jsonl"
V7_HELDOUT_LEDGER = Path("data/results/ea465_v7") / PIN / "heldout" / "ledger.jsonl"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_str(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_jsonl(path: Path) -> list:
    records = []
    if not path.is_file():
        return records
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except Exception:
                continue
    return records


def load_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main():
    print("=" * 70)
    print("CBSE-Bench Offline Model Comparison")
    print("=" * 70)
    print("Using existing V7 ledger and grade data (read-only)")
    print("No live API calls, no checkpoint modifications")
    print()

    # === Step 1: Load V7 ledger entries ===
    print("[1/6] Loading V7 ledger entries...")
    v7_main_ledger = {}
    if V7_MAIN_LEDGER.is_file():
        for rec in load_jsonl(V7_MAIN_LEDGER):
            name = str(rec.get("model")) + "__" + str(rec.get("question_id"))
            v7_main_ledger[name] = rec
    print(f"  Loaded {len(v7_main_ledger)} main ledger entries")

    v7_heldout_ledger = {}
    if V7_HELDOUT_LEDGER.is_file():
        for rec in load_jsonl(V7_HELDOUT_LEDGER):
            name = str(rec.get("model")) + "__" + str(rec.get("question_id"))
            v7_heldout_ledger[name] = rec
    print(f"  Loaded {len(v7_heldout_ledger)} heldout ledger entries")

    # === Step 2: Load V3 provisional grades ===
    print()
    print("[2/6] Loading V3 provisional grades...")
    v3_prov_main = {}
    v3_prov_dir = GRADES_DIR / V3_CONFIG / "provisional" / "main" / "completed"
    if v3_prov_dir.is_dir():
        for fp in sorted(v3_prov_dir.glob("*.json")):
            name = fp.stem
            rec = load_json(fp)
            v3_prov_main[name] = rec
    print(f"  Loaded {len(v3_prov_main)} V3 provisional main entries")

    # === Step 3: Count models and their statuses ===
    print()
    print("[3/6] Counting model statuses from V7 ledger...")

    model_statuses = defaultdict(lambda: Counter())
    for name, rec in v7_main_ledger.items():
        model = rec.get("model", "")
        status = rec.get("status", "unknown")
        model_statuses[model][status] += 1

    # Also include V3 provisional data
    for name, rec in v3_prov_main.items():
        model = rec.get("model", "")
        status = rec.get("status", "provisional")
        model_statuses[model][status] += 1

    all_models = sorted(model_statuses.keys())
    print(f"  Found {len(all_models)} models with data")

    for model in all_models:
        statuses = model_statuses[model]
        total = sum(statuses.values())
        print(f"\n  {model}:")
        for status, count in sorted(statuses.items(), key=lambda x: -x[1]):
            pct = count / total * 100 if total > 0 else 0
            print(f"    {status}: {count} ({pct:.1f}%)")

    # === Step 4: Compare models across categories ===
    print()
    print("[4/6] Comparing models across status categories...")

    # Define the status categories we care about
    status_categories = {
        "authoritative_valid": "valid",
        "pending_glm": "pending_glm",
        "manual_review": "manual_review",
        "missing_candidate": "missing_candidate",
        "provisional_valid": "provisional_valid",
    }

    # Build comparison table
    comparison = {}
    for model in all_models:
        comparison[model] = {}
        for cat, status_key in status_categories.items():
            # Count from V7 ledger only (authoritative)
            v7_count = v7_main_ledger.get(model + "__" + "", {}).get(status_key, 0) if False else 0
            # Better: count from all entries for this model
            count = sum(1 for name, rec in v7_main_ledger.items()
                       if name.startswith(model + "__") and rec.get("status") == status)
            # Also include V3 provisional
            prov_count = sum(1 for name, rec in v3_prov_main.items()
                            if name.startswith(model + "__") and rec.get("status") == status)
            total = count + prov_count
            comparison[model][cat] = {
                "count": total,
                "ledger_only": count,
                "provisional": prov_count,
            }

    # Print comparison table
    print("\n  Model Comparison (main split):")
    headers = ["Model", "Auth Valid", "Pending GLM", "Manual Review", "Missing", "Provisional"]
    print(f"  {' | '.join(headers)}")
    print(f"  {' '.join(['---' * len(h) for h in headers])}")
    for model in all_models:
        row = [model]
        for cat in ["authoritative_valid", "pending_glm", "manual_review", "missing_candidate", "provisional_valid"]:
            c = comparison[model].get(cat, {"count": 0})
            row.append(str(c["count"]))
        print(f"  {' | '.join(row)}")

    # === Step 5: Model rankings by mean marks ===
    print()
    print("[5/6] Comparing model performance (mean marks)...")

    # Try to get marks from grade files
    model_marks = defaultdict(list)

    # Load grade files from V3 provisional
    for name, rec in v3_prov_main.items():
        model = rec.get("model", "")
        grade = rec.get("grade", {})
        marks = grade.get("awarded_marks", 0)
        if marks is not None:
            model_marks[model].append(marks)

    # Also try from V7 ledger entries that have marks
    for name, rec in v7_main_ledger.items():
        model = rec.get("model", "")
        marks = rec.get("marks", 0)
        if marks is not None and marks > 0:
            model_marks[model].append(marks)

    # Calculate statistics
    print("  Model mean marks (from graded records):")
    for model in sorted(model_marks.keys(), key=lambda m: -sum(model_marks[m])/len(model_marks[m]) if model_marks[m] else 0):
        marks = model_marks[model]
        mean = sum(marks) / len(marks) if marks else 0
        median = sorted(marks)[len(marks)//2] if marks else 0
        min_m = min(marks) if marks else 0
        max_m = max(marks) if marks else 0
        print(f"  {model}: mean={mean:.2f}, median={median:.2f}, min={min_m}, max={max_m} "
              f"(n={len(marks)})")

    # === Step 6: Summary ===
    print()
    print("[6/6] Summary")
    print(f"  Total models evaluated: {len(all_models)}")
    print(f"  Total main pairs: {len(v7_main_ledger)}")
    print(f"  Total heldout pairs: {len(v7_heldout_ledger)}")
    print(f"  Models with V3 provisional data: {sum(1 for m in all_models if m in v3_prov_main)}")
    print(f"  Models with V7 ledger data: {len(all_models)}")

    # Write comparison results
    comparison_path = Path("data/consolidated/model_comparison_v1.json")
    comparison_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(comparison_path, {
        "version": "model_comparison_v1",
        "generated": __import__('datetime').datetime.now().isoformat(),
        "models": all_models,
        "v7_ledger_entries": len(v7_main_ledger),
        "v3_provisional_entries": len(v3_prov_main),
        "model_statuses": {m: dict(v7_main_ledger_statuses[m])
                          for m, v7_main_ledger_statuses in
                          {k: model_statuses[k] for k in all_models}.items()},
        "model_marks": {m: {"count": len(model_marks[m]), "mean": sum(model_marks[m])/len(model_marks[m])
                          if model_marks[m] else 0} for m in all_models if model_marks[m]},
    })
    print(f"\n  Comparison written to: {comparison_path}")

    return True


if __name__ == "__main__":
    main()