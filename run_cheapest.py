import sys, time
from pathlib import Path
import extract_one as eo
import extract_all as ea

limit = int(sys.argv[1]) if len(sys.argv) > 1 else 3
rows = [r for r in eo.load_manifest() if not r["issues"]]
todo = [r for r in rows if ea.status_of(r) in ("missing", "old_schema")]
todo.sort(key=lambda r: (int(r["qp_pages"]), int(r["year"]) * -1))
todo = todo[:limit]
print(f"{len(todo)} papers, smallest first:")
for r in todo:
    print("  ", r["year"], r["subject"], "s" + r["series"], r["qp_type"], r["qp_pages"], "pages")

for i, r in enumerate(todo, 1):
    if Path("STOP").exists():
        print("STOP file found, stopping."); break
    print(f"\n[{i}/{len(todo)}] {r['year']} {r['subject']} series {r['series']} ({r['qp_type']}, {r['qp_pages']} pages)")
    try:
        qs, pmax, f = eo.extract_paper(r)
    except eo.DailyQuota as e:
        print("STOPPED: daily limit. Run again tomorrow."); ea.log(r, "daily_limit", note=str(e)[:150]); break
    except Exception as e:
        print("  FAILED:", str(e)[:200]); ea.log(r, "failed", note=str(e)[:150]); continue
    total = sum(float(q["marks"]) for q in qs)
    flagged = sum(bool(q.get("needs_review")) for q in qs)
    exp = eo.expected_total(r["year"])
    print(f"  -> {len(qs)} questions, {total:g}/{exp} marks, {flagged} flagged")
    ea.log(r, "ok" if abs(total - exp) < 1e-6 else "check_total", len(qs), f"{total:g}", flagged)
    time.sleep(4)
