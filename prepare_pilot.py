"""Prepare a deterministic, diverse 10-question pilot from the frozen CBSE-Bench benchmark.

Reads only the frozen benchmark and marking schemes. Writes new pilot artifacts under
data/runs/pilot (or --out-dir). Never modifies frozen inputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

DEFAULT_BENCHMARK = "data/benchmark/v1/benchmark.jsonl"
DEFAULT_MARKING = "data/benchmark/v1/marking_schemes.jsonl"
DEFAULT_OUT_DIR = "data/runs/pilot"

SELECTED_IDS = [
    "2024-maths-s2-q1",
    "2026-maths-s1-q27",
    "2024-maths-s2-q35",
    "2026-science-s2-q1",
    "2024-science-s4-q27",
    "2026-science-s2-q15",
    "2024-sst-s3-q3",
    "2026-sst-s1-q1",
    "2024-english-s4-q1",
    "2026-english-s2-q3",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Prepare a diverse 10-question pilot from the frozen benchmark.")
    ap.add_argument("--benchmark", default=DEFAULT_BENCHMARK)
    ap.add_argument("--marking-schemes", default=DEFAULT_MARKING)
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    bench_path = Path(args.benchmark)
    mark_path = Path(args.marking_schemes)
    out_dir = Path(args.out_dir)
    bench_rows = load_jsonl(bench_path)
    mark_rows = load_jsonl(mark_path)
    bench_by_id = {r["id"]: r for r in bench_rows}
    mark_by_id = {r["id"]: r for r in mark_rows}

    # Validate selected IDs.
    missing_bench = [i for i in SELECTED_IDS if i not in bench_by_id]
    missing_mark = [i for i in SELECTED_IDS if i not in mark_by_id]
    if missing_bench:
        raise SystemExit(f"selected IDs missing from benchmark: {missing_bench}")
    if missing_mark:
        raise SystemExit(f"selected IDs missing from marking schemes: {missing_mark}")
    if len(SELECTED_IDS) != len(set(SELECTED_IDS)):
        raise SystemExit("duplicate selected IDs")
    visual = [i for i in SELECTED_IDS if mark_by_id[i].get("has_figure") is True]
    if visual:
        raise SystemExit(f"selected questions require unavailable visual assets: {visual}")

    pilot_bench = [bench_by_id[i] for i in SELECTED_IDS]
    pilot_marks = [mark_by_id[i] for i in SELECTED_IDS]

    counts = {
        "total": len(SELECTED_IDS),
        "by_subject": dict(sorted(Counter(r.get("subject") for r in pilot_bench).items())),
        "by_split": dict(sorted(Counter(r.get("split") for r in pilot_bench).items())),
        "by_type": dict(sorted(Counter(r.get("type") for r in pilot_bench).items())),
    }

    source_bench_hash = sha256_file(bench_path)
    source_mark_hash = sha256_file(mark_path)
    pilot_bench_text = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in pilot_bench)
    pilot_mark_text = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in pilot_marks)
    pilot_bench_hash = hashlib.sha256(pilot_bench_text.encode("utf-8")).hexdigest()
    pilot_mark_hash = hashlib.sha256(pilot_mark_text.encode("utf-8")).hexdigest()

    manifest = {
        "pilot_name": "cbse-bench-diverse-10",
        "selected_ids": SELECTED_IDS,
        "selected_count": len(SELECTED_IDS),
        "selection_criteria": {
            "maths": 3,
            "science": 3,
            "sst": 2,
            "english": 2,
            "historical_and_newest": True,
            "no_unavailable_visual_assets": True,
        },
        "counts": counts,
        "source_benchmark": str(bench_path),
        "source_benchmark_hash": source_bench_hash,
        "source_marking_schemes": str(mark_path),
        "source_marking_schemes_hash": source_mark_hash,
        "pilot_benchmark": str(out_dir / "pilot_benchmark.jsonl"),
        "pilot_benchmark_hash": pilot_bench_hash,
        "pilot_marking_schemes": str(out_dir / "pilot_marking_schemes.jsonl"),
        "pilot_marking_schemes_hash": pilot_mark_hash,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    if args.dry_run:
        print(json.dumps(manifest, indent=2, ensure_ascii=False))
        print("dry-run: no files written")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "pilot_benchmark.jsonl": out_dir / "pilot_benchmark.jsonl",
        "pilot_marking_schemes.jsonl": out_dir / "pilot_marking_schemes.jsonl",
        "pilot_manifest.json": out_dir / "pilot_manifest.json",
    }
    if not args.force and any(p.exists() for p in files.values()):
        raise SystemExit(f"output files already exist; use --force to overwrite: {', '.join(str(p) for p in files.values() if p.exists())}")

    files["pilot_benchmark.jsonl"].write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in pilot_bench), encoding="utf-8", newline="\n")
    files["pilot_marking_schemes.jsonl"].write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in pilot_marks), encoding="utf-8", newline="\n")
    files["pilot_manifest.json"].write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    print(f"wrote {len(SELECTED_IDS)} questions to {out_dir}")
    print(json.dumps(counts, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
