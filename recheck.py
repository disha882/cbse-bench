"""Re-run the checks and automatic repairs on questions you already extracted. No Gemini calls, no quota used.
Run from the project folder:   python recheck.py            (all files in data/questions)
                               python recheck.py 2026_sst_s1.json
Use it after a change to the checking code in extract_one.py."""
import json, sys
from pathlib import Path
from extract_one import check_question

files = [Path("data/questions") / a for a in sys.argv[1:]] or sorted(Path("data/questions").glob("*.json"))
flagged_total = 0
for f in files:
    qs = json.loads(f.read_text(encoding="utf-8"))
    for q in qs:
        check_question(q)
    f.write_text(json.dumps(qs, indent=1, ensure_ascii=False), encoding="utf-8")
    bad = [q for q in qs if q["needs_review"]]
    flagged_total += len(bad)
    fixes = [(q["id"], x) for q in qs for x in q.get("auto_fixes", [])]
    print(f"{f.name}: {len(qs)} questions, {len(bad)} flagged, {len(fixes)} auto-fixes")
    for qid, x in fixes: print("   fixed", qid, "|", x)
    for q in bad: print("   check", q["id"], "|", "; ".join(q["review_reasons"]))
print(f"\nflagged in total: {flagged_total}")
