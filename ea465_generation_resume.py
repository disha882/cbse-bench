"""Render checkpoint-aware commands from the pinned V7 recovery instructions."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
COMMANDS = ROOT / "data/recovery/ea465_v7_missing_candidates_20261221_v1/commands.md"
OUTPUT = ROOT / "EA465_GENERATION_RESUME_20261222.md"


def render():
    source = COMMANDS.read_text(encoding="utf-8")
    sections = re.findall(r"^## ([^\n]+)\n(.*?)(?=^## |\Z)", source, re.M | re.S)
    entries = []
    for title, section in sections:
        commands = re.findall(r"```powershell\n([^\n]+)\n```", section)
        if len(commands) != 2:
            raise ValueError(f"missing recovery command: {title}")
        benchmark = ROOT / re.search(r'--benchmark "([^"]+)"', commands[0]).group(1)
        output = ROOT / re.search(r'--out-dir "([^"]+)"', commands[0]).group(1)
        questions = [json.loads(line)["id"] for line in benchmark.read_text(encoding="utf-8").splitlines() if line]
        if len(questions) != len(set(questions)):
            raise ValueError(f"duplicate benchmark ID: {title}")
        records = ([json.loads(line) for line in (output / "answers.jsonl").read_text(encoding="utf-8").splitlines() if line]
                   if (output / "answers.jsonl").exists() else [])
        by_id = {record["question_id"]: record for record in records}
        if len(by_id) != len(records) or set(by_id) - set(questions):
            raise ValueError(f"invalid recovery answer identities: {title}")
        good = sum(row.get("status") == "success" and row.get("answer", "").strip() and
                   str(row.get("finish_reason", "")).lower() not in ("length", "finishreason.length")
                   for row in records)
        failed = len(records) - good
        remaining = len(questions) - good
        if not remaining:
            continue
        command = commands[1] if failed else commands[0]
        if failed and not (output / "checkpoint.json").exists():
            raise ValueError(f"missing retry checkpoint: {title}")
        entries.append(dict(title=title, split="heldout" if " / heldout " in title else "main",
                            total=len(questions), good=good, failed=failed,
                            remaining=remaining, command=command))
    entries.sort(key=lambda x: (x["split"] != "main", x["title"]))
    lines = ["# EA-465 checkpoint-aware generation resume", "",
             "Commands are from the pinned recovery commands.md, checked against current answer files. ",
             "`--resume` skips successful records. Retry commands archive failed/truncated records ",
             "and retain successful answers. Execute only after confirming provider free-tier entitlement and quotas.", ""]
    for row in entries:
        lines.extend([f'## {row["title"]}: {row["remaining"]} remaining '
                      f'({row["good"]} usable recovered, {row["failed"]} failed/empty)',
                      "", "```powershell", row["command"], "```", ""])
    lines.extend([f'Main remaining: {sum(x["remaining"] for x in entries if x["split"] == "main")}.',
                  f'Held-out remaining: {sum(x["remaining"] for x in entries if x["split"] == "heldout")}.', ""])
    return "\n".join(lines)


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
    print(OUTPUT)
