#!/usr/bin/env python3
"""Generate a daily read-only progress report (markdown). No API calls."""
from __future__ import annotations
import json, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TRACK = ROOT / "data" / "project_tracking"
OUT = ROOT / "data" / "daily_report.md"

def load_json(p):
    if not Path(p).exists():
        return None
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return None

def main():
    reg = load_json(TRACK / "model_registry.json") or {}
    status = load_json(TRACK / "project_status.json") or {}
    gen = status.get("generation", {})
    lines = []
    lines.append(f"# CBSE-Bench Daily Report")
    lines.append(f"Generated: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")
    lines.append("")
    lines.append(f"Eligible (non-2026): {reg.get('eligible_total',1670)} | Reserved 2026: {reg.get('reserved_2026_total',330)}")
    lines.append("")
    lines.append("## Generation progress")
    lines.append("| Model | Processed | Success | Failed | Truncated | Status |")
    lines.append("|---|---:|---:|---:|---:|---|")
    for m in reg.get("models", []):
        g = gen.get(m["key"], {})
        status_str = "active" if g.get("is_active") else ("finished" if g.get("finished_at") else "stopped")
        lines.append(f"| {m['name']} | {g.get('processed',0)} | {g.get('success',0)} | {g.get('failed',0)} | {g.get('truncated',0)} | {status_str} |")
    lines.append("")
    lines.append("## Blockers")
    for b in status.get("blockers", []):
        lines.append(f"- {b}")
    lines.append("")
    lines.append("## Tasks")
    tasks = load_json(TRACK / "task_tracker.json") or {}
    for t in tasks.get("tasks", []):
        lines.append(f"- [{t['status']}] {t['id']}: {t['task']}")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Report written to {OUT}")

if __name__ == "__main__":
    main()
