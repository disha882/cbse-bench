"""Re-check every saved paper with the current rules and label what can be used. No AI, no manual work.
    python autofix.py
For each data/questions/*.json (a one-time backup goes to data/questions_backup_v2/):
  1. re-runs extract_one.check_question on papers extracted with schema 3
  2. if a single rule's cap is bigger than the question's marks, the cap is lowered to the marks (recorded in auto_fixed)
  3. questions that still have a real problem get include_in_benchmark = false
  4. papers with schema below 3 are left out of scoring until they are re-extracted
Writes data/autofix_report.csv."""
import csv, json, shutil
from pathlib import Path
import extract_one as eo


def one_branch_clamp(q):
    notes = []
    marks = float(q.get("marks", 0))
    by = {}
    for r in q.get("rules") or []:
        by.setdefault(str(r.get("choice") or ""), []).append(r)
    if set(by) - {""} and "" in by:        # shared parts exist: leave to the checker
        return notes
    for ch, rs in by.items():
        total = sum(float(r.get("cap") or 0) for r in rs)
        if len(rs) == 1 and total > marks + 1e-9:
            notes.append(f"cap {rs[0]['cap']:g} -> {marks:g} (branch '{ch or '-'}')")
            rs[0]["cap"] = marks
    return notes


def main():
    d = Path("data/questions")
    bk = Path("data/questions_backup_v2")
    if not bk.exists():
        bk.mkdir(parents=True, exist_ok=True)
        for f in d.glob("*.json"):
            shutil.copy(f, bk / f.name)

    rows = []
    for f in sorted(d.glob("*.json")):
        qs = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(qs, list) or not qs or "marking_scheme" not in qs[0]:
            continue
        year = qs[0].get("year", 2026)
        schema_version = qs[0].get("schema", 0)

        if schema_version < 3:
            total = sum(float(q.get("marks", 0)) for q in qs)
            rows.append({"paper": f.stem, "questions": len(qs), "total_marks": f"{total:g}",
                         "expected": eo.expected_total(year), "auto_fixed": 0, "excluded": len(qs),
                         "paper_ok": abs(total - eo.expected_total(year)) < 1e-9,
                         "schema_version": schema_version})
            continue

        fixed = excluded = 0
        for q in qs:
            notes = one_branch_clamp(q)
            if notes:
                q["auto_fixed"] = notes
                fixed += 1
            eo.check_question(q)
            q["include_in_benchmark"] = not q["needs_review"]
            excluded += not q["include_in_benchmark"]
        f.write_text(json.dumps(qs, indent=1, ensure_ascii=False), encoding="utf-8")
        total = sum(float(q.get("marks", 0)) for q in qs)
        rows.append({"paper": f.stem, "questions": len(qs), "total_marks": f"{total:g}",
                     "expected": eo.expected_total(year), "auto_fixed": fixed, "excluded": excluded,
                     "paper_ok": abs(total - eo.expected_total(year)) < 1e-9})

    if rows:
        fields = list(dict.fromkeys(k for r in rows for k in r))
        with open("data/autofix_report.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, restval="")
            w.writeheader()
            w.writerows(rows)
    for r in rows:
        print(r)
    print(f"{len(rows)} papers processed; questions excluded: {sum(r['excluded'] for r in rows)}; "
          f"papers with wrong mark total: {sum(not r['paper_ok'] for r in rows)}")


if __name__ == "__main__":
    main()