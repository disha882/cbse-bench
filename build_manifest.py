"""Pair question papers with marking schemes from your existing folder layout and write data/manifest.csv.
Run from D:\\ai_ready_school\\cbse :   pip install pymupdf   then   python build_manifest.py
Layout expected: data/raw/question_paper/<year>/<any subject folder>/*.pdf  and  data/raw/marking_schema/<year>/...
Nothing is moved or renamed. It only reads and reports."""
import csv, os, re, sys
from pathlib import Path
try:
    import pymupdf
except ImportError:
    pymupdf = None

ROOT = Path("data/raw")
CODE = {"maths": "30", "science": "31", "sst": "32", "english": "2"}
SKIP_WORDS = ("punjabi", "urdu", "hindi", "blind", "for vi", "(b)", "_b_", "v.i")


def subject_of(path: str):
    p = path.lower()
    if "social" in p: return "sst"
    if "math" in p: return "maths"
    if "sci" in p: return "science"
    if "english" in p or "eng" in p: return "english"
    return None


def series_of(subject: str, name: str):
    """Series number (1..6) from a file name, or None."""
    n = name.lower()
    if any(w in n for w in SKIP_WORDS):
        return None
    code = CODE[subject]
    if subject == "english":
        m = re.search(r"ms(2)(\d)(\d)(?!\d)", n)            # 2022 style: X_184_MS211
        if m: return int(m.group(2))
        m = re.search(r"(?<![0-9])2\D{1,2}(\d)(?!\d)", n)
    else:
        m = re.search(rf"(?<![0-9]){code}\D{{1,2}}(\d)(?!\d)", n)
    if m: return int(m.group(1))
    if subject == "science":                                 # 'science (English) set no. 1'
        m = re.search(r"set\D{0,6}(\d)", n)
        if m: return int(m.group(1))
    return None


def text_info(f: Path):
    if pymupdf is None:
        return "?", ""
    try:
        d = pymupdf.open(f)
        chars = sum(len(p.get_text()) for p in d)
        return ("text" if chars / max(len(d), 1) > 150 else "scanned"), len(d)
    except Exception as e:
        return "error", ""


def main():
    files = {"question_paper": {}, "marking_schema": {}}
    unmatched = []
    for kind in files:
        for f in sorted((ROOT / kind).rglob("*.pdf")):
            ym = re.search(r"20\d\d", str(f.relative_to(ROOT / kind)))
            sub = subject_of(str(f.relative_to(ROOT / kind)))
            ser = series_of(sub, f.name) if sub else None
            if not (ym and sub and ser):
                unmatched.append((kind, str(f)))
                continue
            key = (ym.group(0), sub, ser)
            files[kind].setdefault(key, []).append(f)
    keys = sorted(set(files["question_paper"]) | set(files["marking_schema"]))
    rows, problems = [], []
    for k in keys:
        qp, ms = files["question_paper"].get(k, []), files["marking_schema"].get(k, [])
        issue = []
        if not qp: issue.append("NO QUESTION PAPER")
        if not ms: issue.append("NO MARKING SCHEME")
        if len(qp) > 1: issue.append("several question papers")
        if len(ms) > 1: issue.append("several schemes")
        qtype, qpages = text_info(qp[0]) if qp else ("", "")
        mtype, mpages = text_info(ms[0]) if ms else ("", "")
        rows.append({"year": k[0], "subject": k[1], "series": k[2],
                     "qp_file": str(qp[0]) if qp else "", "ms_file": str(ms[0]) if ms else "",
                     "qp_type": qtype, "qp_pages": qpages, "ms_type": mtype, "ms_pages": mpages,
                     "issues": "; ".join(issue)})
    Path("data").mkdir(exist_ok=True)
    with open("data/manifest.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    ok = [r for r in rows if not r["issues"]]
    print(f"{len(rows)} paper slots, {len(ok)} complete pairs, {len(rows)-len(ok)} with problems\n")
    print("year subject  pairs  scanned-QP")
    for y in sorted({r['year'] for r in rows}):
        for s in CODE:
            rr = [r for r in ok if r['year'] == y and r['subject'] == s]
            if rr: print(f"{y} {s:8s} {len(rr):3d}  {sum(r['qp_type']=='scanned' for r in rr):3d}")
    for r in rows:
        if r["issues"]: print("PROBLEM", r["year"], r["subject"], "series", r["series"], "->", r["issues"])
    print("\nFILES NOT PAIRED (move to spare if they are language versions / blind papers):")
    for kind, f in unmatched: print(" ", kind, "|", f)
    print("\nwrote data/manifest.csv")

if __name__ == "__main__":
    main()
