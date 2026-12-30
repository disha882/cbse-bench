"""Build a diagnostic subset from the frozen v3_full2000 benchmark.

Usage:
    python scratchpad/build_diag_subset.py <output.jsonl> <id1> <id2> ...
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SOURCE = Path("data/benchmark/v3_full2000/benchmark.jsonl")


def main() -> int:
    if len(sys.argv) < 3:
        raise SystemExit("usage: build_diag_subset.py <output.jsonl> <id> [id ...]")

    out_path = Path(sys.argv[1])
    requested = sys.argv[2:]

    if len(requested) != len(set(requested)):
        raise SystemExit("duplicate requested IDs are not allowed")

    rows = []
    with SOURCE.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    by_id = {}
    for row in rows:
        qid = row.get("id")
        if qid is None:
            raise SystemExit("source row is missing the 'id' field")
        if qid in by_id:
            raise SystemExit(f"duplicate source ID: {qid}")
        by_id[qid] = row

    missing = [qid for qid in requested if qid not in by_id]
    if missing:
        raise SystemExit(f"requested IDs not found in source: {missing}")

    selected = [by_id[qid] for qid in requested]

    for row in selected:
        qid = str(row.get("id", ""))
        year = row.get("year")
        if year == 2026 or qid.startswith("2026-") or qid.startswith("2026_"):
            raise SystemExit(f"refusing to include 2026 question: {qid}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for row in selected:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"wrote {len(selected)} unique non-2026 records to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
PY