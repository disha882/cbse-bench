import json, os, re, sys
import fitz

BASE = "data"
SAMPLE = "data/source_verification_sample_120_rebuilt.jsonl"
OUT = "data/source_verification_120_results.jsonl"
CORR = "data/proposed_source_verification_120_corrections.json"

SUBJECT_DIR = {
    "english": ("English_Language_and_Literature", "English", "English_L&L", "ENGLISH_L&L"),
    "maths": ("Mathematics_Standard", "Math", "MATHEMATICS_STANDARD", "Mathematics_Standard"),
    "science": ("Science", "Science", "SCIENCE", "Science"),
    "sst": ("Social_Science", "Social Science", "SOCIAL_SCIENCE", "Social_Science"),
}

def norm(s): return re.sub(r"\s+", " ", (s or "")).strip().lower()

def _subject_dir_match(d, subject):
    dl = d.lower().replace("_", "").replace(" ", "")
    if subject == "english" and "english" in dl: return True
    if subject == "maths" and "math" in dl: return True
    if subject == "science" and "science" in dl and "social" not in dl: return True
    if subject == "sst" and "social" in dl: return True
    return False

def _paper_series_match(fname, series):
    snum = series.replace("s", "")
    m = re.search(r"(\d+)[-_](\d+)[-_](\d+)", fname)
    if m:
        return m.group(2) == snum
    return False

def _ms_series_match(fname, subject, series):
    snum = int(series.replace("s", ""))
    # science combined ranges
    m = re.search(r"31[-_](\d+)[-_](\d+)(?:\s*to\s*(\d+))?", fname)
    if m and subject == "science":
        lo = int(m.group(1)); hi = int(m.group(3)) if m.group(3) else lo
        # series range lo..hi (lo is start series)
        if lo <= snum <= hi:
            return True
        # also handle 31-4-1 to 3 meaning series 4,5,6
        return False
    # generic middle token
    m = re.search(r"(\d+)[-_](\d+)[-_](\d+)", fname)
    if m:
        return int(m.group(2)) == snum
    # underscore with spaces: MS_2_2_1
    m = re.search(r"MS[_\s]+(\d+)[_\s]+(\d+)[_\s]+(\d+)", fname, re.I)
    if m:
        return int(m.group(2)) == snum
    return False

def _ms_pick(files, subject, series):
    snum = int(series.replace('s',''))
    fls = [(f, f.lower()) for f in files]
    # science special
    if subject == 'science':
        # per-set exact
        for f, fl in fls:
            if (re.search(r'set\s*no\.?\s*'+str(snum)+r'\b', fl) or
                re.search(r'set\s+'+str(snum)+r'\b', fl)):
                return f
        # combined range 31-x ... to y
        for f, fl in fls:
            m = re.search(r'31[-_\s]*(\d+).*?to\s*(\d+)', fl)
            if m:
                start = int(m.group(1)); rng = int(m.group(2))
                if start in (1,4) and start <= snum <= start + rng - 1:
                    return f
        # direct 31-snum
        for f, fl in fls:
            if re.search(r'31[-_\s]*'+str(snum)+r'(?![0-9])', fl):
                return f
        # all sets
        for f, fl in fls:
            if 'all set' in fl:
                return f
        return None
    # other subjects: exact middle token
    for f, fl in fls:
        m = re.search(r'(\d+)[-_](\d+)[-_](\d+)', f)
        if m and int(m.group(2)) == snum:
            return f
    # underscore MS_2_2_1
    for f, fl in fls:
        m = re.search(r'MS[_\s]+(\d+)[_\s]+(\d+)[_\s]+(\d+)', f, re.I)
        if m and int(m.group(2)) == snum:
            return f
    # set no. N
    for f, fl in fls:
        if re.search(r'set\s*no\.?\s*'+str(snum)+r'\b', fl) or re.search(r'set\s+'+str(snum)+r'\b', fl):
            return f
    # all sets
    for f, fl in fls:
        if 'all set' in fl:
            return f
    return None

def find_pdf(year, subject, series, kind):
    if kind == "paper":
        root = os.path.join(BASE, "raw", "question_paper", str(year))
    else:
        root = os.path.join(BASE, "raw", "marking_schema", str(year))
    cand_dirs = [d for d in os.listdir(root) if _subject_dir_match(d, subject) and os.path.isdir(os.path.join(root, d))]
    files = []
    for d in cand_dirs:
        dirp = os.path.join(root, d)
        for f in os.listdir(dirp):
            if f.lower().endswith(".pdf"):
                files.append(os.path.join(dirp, f))
    if not files:
        return None
    if kind == "paper":
        matches = [fp for fp in files if _paper_series_match(os.path.basename(fp), series)]
        if not matches:
            matches = files
        matches.sort(key=lambda x: (len(x), x))
        return matches[0]
    # ms
    pick = _ms_pick([os.path.basename(f) for f in files], subject, series)
    if pick is None:
        return None
    for fp in files:
        if os.path.basename(fp) == pick:
            return fp
    return None

def extract_text(pdf_path):
    try:
        doc = fitz.open(pdf_path)
        txt = ""
        for page in doc:
            txt += page.get_text() + "\n"
        doc.close()
        return txt
    except Exception as e:
        return None

def qnum_from_id(qid):
    m = re.search(r"q(\d+)", qid)
    return int(m.group(1)) if m else None

def main():
    rows = [json.loads(l) for l in open(SAMPLE, encoding="utf-8")]
    results = []
    corr = []
    counts = {"verified":0, "mismatched":0, "unreadable":0, "pending":0}
    for r in rows:
        qid = r["question_id"]
        subject = r["subject"]
        year = r["year"]
        series = r["series"]
        slabel = f"s{series}"
        qnum = qnum_from_id(qid)
        paper_pdf = find_pdf(year, subject, slabel, "paper")
        ms_pdf = find_pdf(year, subject, slabel, "ms")
        paper_text = extract_text(paper_pdf) if paper_pdf else None
        ms_text = extract_text(ms_pdf) if ms_pdf else None

        status = "pending"
        evidence = {
            "question_id": qid,
            "subject": subject,
            "year": year,
            "series": series,
            "paper_pdf": paper_pdf,
            "ms_pdf": ms_pdf,
            "paper_found": bool(paper_pdf),
            "ms_found": bool(ms_pdf),
            "paper_text_len": len(paper_text) if paper_text else 0,
            "ms_text_len": len(ms_text) if ms_text else 0,
        }

        if paper_pdf is None or ms_pdf is None or paper_text is None or ms_text is None:
            if paper_pdf is None or ms_pdf is None:
                status = "pending"
            else:
                status = "unreadable"
            evidence["status_reason"] = "missing pdf or extraction failure"
            results.append({"question_id": qid, "status": status, "evidence": evidence})
            counts[status] += 1
            continue
        # detect garbled PDF text (private-use unicode)
        pu = sum(1 for ch in paper_text if '\ue000' <= ch <= '\uf8ff')
        if len(paper_text) > 0 and pu / len(paper_text) > 0.02:
            status = "unreadable"
            evidence["status_reason"] = "garbled PDF text (embedded font)"
            evidence["private_use_ratio"] = round(pu/len(paper_text), 3)
            results.append({"question_id": qid, "status": status, "evidence": evidence})
            counts[status] += 1
            continue

        # check question text presence in paper
        qtext = norm(r.get("question", ""))
        first_chunk = qtext[:50]
        paper_n = norm(paper_text)
        ms_n = norm(ms_text)
        text_found = first_chunk in paper_n if len(first_chunk) >= 15 else False
        if not text_found and len(qtext) >= 30:
            # try a distinctive mid-chunk (skip leading option labels)
            alt = qtext[5:55]
            text_found = alt in paper_n

        # marks check: sampled marks appears in ms text
        marks = r.get("marks")
        marks_str = str(marks)
        marks_found = marks_str in ms_text if marks is not None else False

        # question number presence
        qnum_found = False
        if qnum is not None:
            # search for qnum followed by . or space
            qnum_found = bool(re.search(r"(^|\s)" + str(qnum) + r"[\.\)]", paper_text))

        if text_found and marks_found:
            status = "verified"
        elif text_found or marks_found:
            status = "pending"
        else:
            status = "pending"

        evidence["question_text_found_in_paper"] = text_found
        evidence["marks_found_in_ms"] = marks_found
        evidence["question_number_found_in_paper"] = qnum_found
        evidence["sampled_marks"] = marks
        evidence["sampled_question_excerpt"] = r.get("question", "")[:120]

        # proposed correction if marks mismatch? We can't auto-detect; leave empty.
        results.append({"question_id": qid, "status": status, "evidence": evidence})
        counts[status] += 1

    # write results
    with open(OUT, "w", encoding="utf-8") as f:
        for res in results:
            f.write(json.dumps(res, ensure_ascii=False) + "\n")
    with open(CORR, "w", encoding="utf-8") as f:
        json.dump(corr, f, indent=2, ensure_ascii=False)
    print("counts:", counts)
    print("total:", len(results))

if __name__ == "__main__":
    main()
