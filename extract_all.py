"""Extract every paper listed in data/manifest.csv, one after another. Safe to stop and run again any time.
    python extract_all.py                    -> everything not done yet (2026 first, text papers before scanned ones, 2022 last)
    python extract_all.py --dry-run          -> only list what would run
    python extract_all.py --year 2026 2025   -> only these years
    python extract_all.py --subject maths    -> only one subject (maths, science, sst, english)
    python extract_all.py --limit 5          -> stop after 5 papers (good for a first trial)
    python extract_all.py --text-only        -> skip scanned question papers
    python extract_all.py --redo-bad         -> re-read papers whose marks did not add up
Free-tier limits: when the daily limit is used up it stops cleanly. Run it again tomorrow, it carries on where it stopped.
Chunks Gemini already answered are saved in data/chunks/, so an interrupted paper resumes there instead of starting again.
Results: data/questions/*.json (one per paper), data/questions.jsonl (all merged), data/extract_log.csv, data/needs_attention.txt"""
import argparse, csv, json, os, sys, time
from pathlib import Path
import extract_one as eo

LOG = Path("data/extract_log.csv")
PAUSE = 4          # seconds between papers, to stay under the per-minute limit


def paper_total(row):
    f = eo.out_path(row)
    try:
        return sum(float(q["marks"]) for q in json.loads(f.read_text(encoding="utf-8")))
    except Exception:
        return None


def status_of(row):
    t = paper_total(row)
    if t is None:
        return "missing"
    try:
        qs = json.loads(eo.out_path(row).read_text(encoding="utf-8"))
        # check if all questions have schema 3
        old = any(q.get("schema") != 3 for q in qs)
    except Exception:
        old = True
    if old:
        return "old_schema"           # extracted by an older version of the script: read it again
    return "ok" if abs(t - eo.expected_total(row["year"])) < 1e-6 else "bad_total"


def log(row, status, n="", total="", flagged="", note=""):
    new = not LOG.exists()
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["time", "year", "subject", "series", "status", "questions", "total_marks", "flagged", "note"])
        w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), row["year"], row["subject"], row["series"], status, n, total, flagged, note])


def merge_dataset():
    qs, seen = [], set()
    for f in sorted(Path("data/questions").glob("*.json")):
        for q in json.loads(f.read_text(encoding="utf-8")):
            if q["id"] not in seen:
                seen.add(q["id"]); qs.append(q)
    Path("data/questions.jsonl").write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in qs), encoding="utf-8")
    return qs


def report(rows):
    qs = merge_dataset()
    print(f"\n=== dataset: {len(qs)} questions in data/questions.jsonl ===")
    by = {}
    for q in qs:
        by.setdefault((q["year"], q["subject"]), 0)
        by[(q["year"], q["subject"])] += 1
    for y in sorted({k[0] for k in by}, reverse=True):
        print(f"  {y}: " + ", ".join(f"{s} {by[(y, s)]}" for s in ("maths", "science", "sst", "english") if (y, s) in by))
    todo = [r for r in rows if status_of(r) in ("missing", "old_schema")]
    bad = [r for r in rows if status_of(r) == "bad_total"]
    lines = []
    for r in rows:
        f = eo.out_path(r)
        if not f.exists():
            continue
        qs_p = json.loads(f.read_text(encoding="utf-8"))
        flagged = [q for q in qs_p if q.get("needs_review")]
        total = sum(float(q["marks"]) for q in qs_p)
        if abs(total - eo.expected_total(r["year"])) > 1e-6:
            lines.append(f"{f.name}: marks add up to {total:g}, expected {eo.expected_total(r['year'])}")
        for q in flagged:
            lines.append(f"{f.name} {q['id']}: " + "; ".join(q.get("review_reasons", [])))
    Path("data/needs_attention.txt").write_text("\n".join(lines) if lines else "nothing flagged", encoding="utf-8")
    print(f"\npapers not done yet: {len(todo)} | wrong marks total: {len(bad)} | flagged items: {len([l for l in lines if 'add up' not in l])}")
    print("details: data/needs_attention.txt")


def main(argv=None):
    global PAUSE
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", nargs="*"); ap.add_argument("--subject", nargs="*")
    ap.add_argument("--limit", type=int); ap.add_argument("--text-only", action="store_true")
    ap.add_argument("--redo-bad", action="store_true"); ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--model", default=None)
    ap.add_argument("--provider", default=os.getenv("EXTRACT_PROVIDER", "gemini"))
    ap.add_argument("--fallback", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--chunk-pages", type=int, default=None)
    ap.add_argument("--max-retries", type=int, default=None)
    ap.add_argument("--sleep", type=float, default=None)
    ap.add_argument("--zero-budget", action="store_true")
    ap.add_argument("--confirm-free-tier", action="store_true")
    ap.add_argument("--track-usage-only", action="store_true")
    ap.add_argument("--allow-budgeted-api", action="store_true")
    ap.add_argument("--max-budget-usd", type=float, default=None)
    ap.add_argument("--task-budget-usd", type=float, default=None, help="optional task-specific sub-limit (USD)")
    a = ap.parse_args(argv)
    if a.sleep is not None:
        PAUSE = max(0.0, float(a.sleep))
    if a.zero_budget and not a.confirm_free_tier:
        sys.exit("--zero-budget requires --confirm-free-tier")
    if a.provider is not None:
        eo.EXTRACT_PROVIDER = str(a.provider).strip().lower()
    if a.max_budget_usd is not None:
        eo.MAX_BUDGET_USD = float(a.max_budget_usd)
    if a.task_budget_usd is not None:
        eo.TASK_BUDGET_USD = float(a.task_budget_usd)
    if a.chunk_pages is not None:
        eo.CHUNK_PAGES = max(1, int(a.chunk_pages))
    if a.max_retries is not None:
        eo.MAX_MODEL_RETRIES = max(1, int(a.max_retries))
    if a.model or a.fallback or a.zero_budget or a.confirm_free_tier or a.provider or a.allow_budgeted_api:
        try:
            eo._configure_model_selection(a.model, a.fallback, a.zero_budget, a.confirm_free_tier,
                                         provider=a.provider, allow_budgeted_api=a.allow_budgeted_api,
                                         max_budget_usd=a.max_budget_usd)
        except eo.ExtractError as e:
            sys.exit(str(e))
    rows = [r for r in eo.load_manifest() if not r["issues"]]
    rows.sort(key=lambda r: (-int(r["year"]), r["qp_type"] == "scanned", r["subject"], int(r["series"])))
    if a.year: rows = [r for r in rows if r["year"] in a.year]
    if a.subject: rows = [r for r in rows if r["subject"] in a.subject]
    wanted = {"missing", "old_schema", "bad_total"} if a.redo_bad else {"missing", "old_schema"}
    todo = [r for r in rows if status_of(r) in wanted and not (a.text_only and r["qp_type"] == "scanned")]
    if a.limit: todo = todo[:a.limit]
    print(f"{len(rows)} papers in scope, {len(todo)} to extract now")
    if a.dry_run:
        for r in todo:
            saved = eo.chunk_count(r)
            print("  would run:", r["year"], r["subject"], "series", r["series"], f"({r['qp_type']})",
                  f"- resumes {saved} saved chunks" if saved else "")
        return
    done = 0
    try:
        for i, r in enumerate(todo, 1):
            print(f"\n[{i}/{len(todo)}] {r['year']} {r['subject']} series {r['series']} ({r['qp_type']}, {r['qp_pages']} pages)")
            saved = eo.chunk_count(r)
            if saved:
                print(f"  resuming: {saved} answered chunks already saved")
            try:
                qs, pmax, f = eo.extract_paper(r)
            except eo.DailyQuota as e:
                print(f"\nSTOPPED: {e}\nRun the same command again tomorrow; finished papers and answered chunks are saved, so it resumes.")
                log(r, "daily_limit", note=str(e)[:150]); break
            except Exception as e:
                print(f"  FAILED: {str(e)[:200]}")
                log(r, "failed", note=str(e)[:150]); time.sleep(PAUSE); continue
            total = sum(float(q["marks"]) for q in qs); flagged = sum(bool(q.get("needs_review")) for q in qs)
            exp = eo.expected_total(r["year"])
            st = "ok" if abs(total - exp) < 1e-6 and not flagged else ("check_total" if abs(total - exp) > 1e-6 else "check_flags")
            print(f"  -> {len(qs)} questions, {total:g}/{exp} marks, {flagged} flagged [{st}]")
            try:
                spent = eo.extraction_budget_spent()
                remaining = eo.extraction_budget_remaining()
                print(f"  budget: spent ${spent:.4f}, remaining ${remaining:.4f} (limit ${eo.MAX_BUDGET_USD:.2f})")
            except Exception:
                pass
            print(f"  papers remaining: {len(todo) - i}")
            log(r, st, len(qs), f"{total:g}", flagged); done += 1
            time.sleep(PAUSE)
    except KeyboardInterrupt:
        print("\nstopped by you; finished papers and answered chunks are saved.")
    print(f"\nextracted this run: {done}")
    report([r for r in eo.load_manifest() if not r["issues"]])


if __name__ == "__main__":
    main()