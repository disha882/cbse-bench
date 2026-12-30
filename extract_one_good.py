"""Extract ONE paper (question paper + official marking scheme) into structured questions with Gemini.
Run from your project folder (the one with data/manifest.csv):
    python extract_one.py                         -> default test paper: 2026 sst series 4
    python extract_one.py --year 2025 --subject maths --series 4
    python extract_one.py --mock                  -> no API call, checks file reading and the prompt
    python extract_one.py --series 1 --all-pages  -> scanned paper: send every page, including Hindi ones
Needs:  pip install google-genai pymupdf    and the key in the environment variable GEMINI_API_KEY.
The key is read from the environment only. It is never printed or saved.

Schema 2 (this version) adds, per scheme step: "part" and "choice"; per question: "rules" and
"accepts_other_relevant". extract_all.py imports the functions in this file.
Scanned bilingual papers: pages that look Hindi are not sent (saves usage). If the marks then do not add up,
the paper is re-read once with all pages."""
import argparse, csv, json, os, re, sys, time
from pathlib import Path

MODELS = [os.getenv("GEMINI_MODEL", "gemini-3.8-flash"), "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash"]
NEWEST_YEAR = 2026
ENGLISH_ONLY = True          # scanned papers: skip pages that look Hindi (falls back to all pages if the marks do not add up)


class DailyQuota(Exception):
    """The free-tier daily limit is used up. Stop and run again tomorrow."""


class Recitation(Exception):
    """Gemini refused to output the paper in one go (finish_reason RECITATION / empty). Retry in page chunks."""


class ExtractError(Exception):
    """This one paper failed. The caller can carry on with the next paper."""


PROMPT = """You are digitising a CBSE Class 10 board paper into clean data. You get the QUESTION PAPER and the official MARKING SCHEME for the same paper.
The scheme file may hold the schemes of several sets of the same series. Use only the scheme for the set of the question paper (the code on its first page, e.g. 31/2/1).
Return ONE JSON object: {{"paper_max_marks": <number>, "questions": [ ... ]}} and nothing else. Each question:
{{"qno": "<as printed, e.g. 21 or 5(a)>", "section": "<A/B/C/D/E if shown, else ''>", "marks": <number>,
 "type": "mcq | assertion_reason | very_short | short | long | case_based | map_or_diagram",
 "question": "<full question text. For MCQ include all options (A)-(D). For case/source based questions include the passage. Maths in LaTeX.>",
 "has_figure": <true if answering needs a diagram, map, graph or picture that is not in the text>,
 "marking_scheme": [{{"part": "<sub-question label or ''>", "choice": "<'a', 'b' or ''>", "step": "<one value point or step, keep the key words>", "marks": <number>}}],
 "rules": [{{"part": "<same label as in the steps>", "choice": "<'a', 'b' or ''>", "any_n": <number of points needed, or null if every point is needed>, "cap": <max marks for this group>, "kind": "<'' or 'rubric'>}}],
 "scheme_rule": "<the scheme's rule in words, e.g. 'any five points to be justified', else ''>",
 "accepts_other_relevant": <true if the scheme has an 'Any other relevant point' line for this question, else false>,
 "reference_answer": "<MCQ: the option letter. Others: one-line gist of the official answer>",
 "schema": 3}}
RULES
- Copy the official scheme faithfully. Never invent, merge, summarise or shorten value points. Keep half marks (0.5) exactly.
- LIST EVERY value point of the official scheme, one entry each, in the scheme's own words: (i), (ii), (iii)... all of them, even when the scheme says 'any five points'. Do NOT pick a subset and do NOT combine points.
- Each listed point carries the mark the scheme gives it (normally 1, or 0.5). NEVER divide a question's marks evenly across steps.
- "part": the sub-question the point belongs to, as printed in the scheme (e.g. "8.1", "18.3", "(a)" for the Germany/Italy style of split). Use "" when the question has no sub-parts. Do NOT write the label inside the step text.
- "choice": for an OR question, "a" for every point of the first alternative and "b" for every point of the second. Use "" when there is no OR. Do NOT prefix steps with 'OR:'. choice must be only "a", "b" or "". Never put part labels like "10A" in choice.
- "rules": one entry for each (choice, part) group. any_n is the number of points the scheme asks for ('any five points' -> 5, 'any one point' -> 1); null if all points are needed (MCQ, map labels). cap is the most marks that group can earn (usually any_n times the mark of one point). For an OR question give one set of rules per alternative. For each choice, the caps of all its parts add up to the question's marks. ADD THIS NEW RULE: if a rule has "kind":"rubric", do NOT match it against steps; instead add its "marks" to the cap total of its (choice, part). Also, if a rule has "select_n" and "of", it controls "answer any N of M" questions (see below).
- 'Attempt any three' or 'any two' questions (map labelling, choice of sub-questions) are 'any N' too: set any_n to N and cap to N times the mark of one point, so the cap equals the question's marks. Never use any_n null with a cap above the question's marks.
- For a table of differences (Formal vs Informal etc.) list each row as one entry, e.g. 'Formal: ... / Informal: ...'.
- Do not list the lines '(Any N points to be explained)' or 'Any other relevant point' as steps; they go into rules, scheme_rule and accepts_other_relevant.
- The scheme has a column of textbook page numbers next to marks (like '55' or '31, 39'). These are NOT marks.
- An OR question is ONE question: put both alternatives in the question text, label them (a) and (b), separated by a line containing only OR.
- A question is a top-level number only. A passage or case with parts (i), (ii), (iii)... is ONE question: output it once as "1", "2", "3", never as "1(i)", "1(ii)". The same goes for 'answer any four of five' questions: one question whose marks are the total (e.g. 8 with 12 marks), with the parts inside it.
- 'answer any N of M' questions (e.g. any ten of twelve, any four of five): output ONE question with marks = N * (per-point mark), and in rules add one {{"part":"","choice":"","select_n":N,"of":M}} rule plus one per-part rule for each sub-question (any_n/cap for that part only). The question total = select_n x per-part cap (parts must have equal caps; if not, use the sum of the largest select_n caps). Compare to q["marks"].
- Skip the "caps add to X" check against marks when select_n is present; use the select_n total instead.
- If marks are split into Content and Expression/Format/Accuracy, list only content points, each worth content_marks / any_n, and add a rule {{"kind":"rubric","label":"Expression","marks":<n>,"part":...,"choice":...}}.
- Rubric rules must use the key "marks", never "cap".
- If the scheme gives no mark per point ("any 3 points" for 6 marks), set each point's marks to cap / any_n.
- Skip every alternative marked 'for Visually Impaired candidates only'. Skip general instructions.
- Multiple-choice questions that show a picture, flowchart or cartoon stay type mcq, with has_figure true. Use map_or_diagram only for questions answered by labelling a map or drawing/labelling a diagram; set has_figure true for those too.
- If the scheme says any option earns the mark, or the scheme is unclear, still include the question and add the word 'CHECK' at the start of reference_answer.
- Some marking-scheme pages are attached as images, because their answers are pictures and the text above is empty or incomplete. Read every answer from the scheme (text or image). NEVER work out an answer yourself by solving the question. Use CHECK only when the scheme, text and images together give no answer.
- Output valid JSON only, no markdown fences.

=== QUESTION PAPER ===
{qp}

=== MARKING SCHEME ===
{ms}
"""


# ---------- reading the files ----------
_DEV = re.compile(r"[\u0900-\u097F]")


def english_text(page):
    """Page text without Hindi lines. A line is dropped when more than 30% of its letters are Devanagari, so English lines with a stray Hindi word survive."""
    keep, dropped = [], 0
    for line in page.get_text().splitlines():
        dev = len(_DEV.findall(line))
        letters = sum(ch.isalpha() for ch in line)
        if dev and dev > 0.3 * max(letters, 1):
            dropped += 1
        else:
            keep.append(line)
    return "\n".join(keep), dropped


def read_text(path):
    import pymupdf
    d = pymupdf.open(path)
    out, total = [], 0
    for i, p in enumerate(d):
        t, n = english_text(p)
        total += n
        out.append(f"[page {i+1}]\n{t}")
    if total:
        print(f"  dropped {total} Hindi lines from {Path(path).name}")
    return "\n".join(out)
def hindi_score(page, dpi=100):
    """Counts the short horizontal top-lines of Devanagari words. English pages score ~0, Hindi pages 120+."""
    import numpy as np
    import pymupdf
    pm = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    a = np.frombuffer(pm.samples, dtype=np.uint8).reshape(pm.height, pm.width) < 140
    cnt = 0
    for row in a:
        d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
        L = np.where(d == -1)[0] - np.where(d == 1)[0]
        cnt += int(((L >= 18) & (L <= 160)).sum())
    return cnt


def page_images(path, dpi=110):
    import pymupdf
    d = pymupdf.open(path)
    keep = [i for i, p in enumerate(d) if not ENGLISH_ONLY or hindi_score(p) < 120]
    if ENGLISH_ONLY:
        skipped = [i + 1 for i in range(len(d)) if i not in keep]
        print(f"  sending {len(keep)} of {len(d)} pages (skipped Hindi-looking pages: {skipped})")
    return [d[i].get_pixmap(dpi=dpi).tobytes("png") for i in keep]


def scheme_image_parts(row, dpi=110):
    """Marking-scheme pages that are mostly pictures (Maths answers and formulas, maps, figures) have almost no text.
    Send those pages as images too, labelled with the page number, so the answers come from the official scheme."""
    import pymupdf
    from google.genai import types
    d = pymupdf.open(row["ms_file"])
    out = []
    for i, p in enumerate(d):
        if p.get_images() and len(p.get_text().strip()) < 500:
            out.append(f"[marking scheme page {i+1}, attached as an image: read the answers and steps from it]")
            out.append(types.Part.from_bytes(data=p.get_pixmap(dpi=dpi).tobytes("png"), mime_type="image/png"))
    return out


def build_parts(row):
    ms_text = read_text(row["ms_file"])
    if row["qp_type"] == "text":
        return [PROMPT.format(qp=read_text(row["qp_file"]), ms=ms_text)] + scheme_image_parts(row)
    from google.genai import types
    imgs = page_images(row["qp_file"])
    parts = [PROMPT.format(qp="(the question paper is the attached page images, in order)", ms=ms_text)]
    parts += [types.Part.from_bytes(data=b, mime_type="image/png") for b in imgs]
    return parts + scheme_image_parts(row)


def prompt_size(parts):
    return f"{sum(len(p) for p in parts if isinstance(p, str)):,} characters" + (f" + {len(parts)-1} page images" if len(parts) > 1 else "")


# ---------- calling Gemini ----------
def call_gemini(contents, only=None):
    from google import genai
    from google.genai import types
    if not os.getenv("GEMINI_API_KEY"):
        raise ExtractError("GEMINI_API_KEY is not set. In PowerShell:  $env:GEMINI_API_KEY = Read-Host 'Paste key'   (then run again in the same window)")
    client = genai.Client()
    cfg = types.GenerateContentConfig(temperature=0, response_mime_type="application/json", max_output_tokens=60000)
    models = [only] if only else list(dict.fromkeys(MODELS))
    dead, daily_dead, last = set(), set(), None
    for rnd in range(4):
        for model in models:
            if model in dead:
                continue
            try:
                r = client.models.generate_content(model=model, contents=contents, config=cfg)
                if not r.text:
                    fr = ""
                    try:
                        fr = str(r.candidates[0].finish_reason)
                    except Exception:
                        pass
                    raise Recitation(f"empty response (finish_reason {fr or 'unknown'})")
                print(f"  model used: {model}")
                return r.text
            except Recitation:
                raise
            except Exception as e:
                last = e
                msg = str(e); low = msg.lower()
                if "404" in msg or "not found" in low:
                    dead.add(model)
                elif "429" in msg or "resource_exhausted" in low or "quota" in low:
                    if "perday" in low.replace(" ", "").replace("_", "") or "per day" in low:
                        dead.add(model); daily_dead.add(model)
                print(f"  {model}: {msg[:70]} ... trying next model")
        live = [m for m in models if m not in dead]
        if not live:
            break
        wait = 20 * (rnd + 1)
        print(f"  all models busy, waiting {wait}s, then trying again")
        time.sleep(wait)
    if daily_dead and len(daily_dead) == len(dead) == len(models):
        raise DailyQuota(f"daily free-tier limit reached ({str(last)[:150]})")
    raise ExtractError(f"all models failed. Last error: {str(last)[:300]}")

# ---------- checking what came back ----------
def _group(steps, ch, pt, sibling_parts=False):
    """Steps a rule covers. A rule with no part covers the whole branch, whatever part labels its steps carry (e.g. map items 19.1-19.4),
    unless other rules of the same branch name parts: then it covers only the steps that have no part label (e.g. a setup step before parts i and ii)."""
    if pt == "" and sibling_parts:
        return [s for s in steps if s["choice"] == ch and s["part"] == ""]
    return [s for s in steps if s["choice"] == ch and (pt == "" or s["part"] == pt)]


def check_question(q):
    """Fill in missing fields, return a list of reasons this question needs a human look (empty = fine)."""
    why = []
    steps = q.get("marking_scheme") or []
    for s in steps:
        s["part"] = str(s.get("part") or "")
        s["choice"] = str(s.get("choice") or "")
        s["marks"] = float(s.get("marks") or 0)
    q["accepts_other_relevant"] = bool(q.get("accepts_other_relevant", False))
    q.setdefault("scheme_rule", "")
    ref = str(q.get("reference_answer") or "")
    marks = float(q.get("marks") or 0)
    qtext = str(q.get("question", ""))

    if q.get("type") == "map_or_diagram" and marks == 1 and "(A)" in qtext and "(D)" in qtext:
        q["type"] = "mcq"
        q.setdefault("auto_fixes", []).append("type map_or_diagram -> mcq")
    if not steps:
        why.append("no scheme steps")
    m = re.fullmatch(r"CHECK\s*\(?([A-D])\)?\.?", ref)
    if m and len(steps) == 1 and re.match(rf"\(?{m.group(1)}\)", steps[0]["step"]) and not re.search(r"\bOR\b", steps[0]["step"]):
        ref = q["reference_answer"] = f"({m.group(1)})"
        q.setdefault("auto_fixes", []).append("cleared spurious CHECK")
    if ref.startswith("CHECK"):
        why.append("extractor unsure of the answer")

    rules = q.get("rules") or []
    for r in rules:
        r["part"] = str(r.get("part") or "")
        r["choice"] = str(r.get("choice") or "")
    sel = [r for r in rules if r.get("select_n")]
    rub = [r for r in rules if r.get("kind") == "rubric"]
    norm = [r for r in rules if not r.get("select_n") and r.get("kind") != "rubric"]

    if norm and not sel and not rub and (q.get("type") == "map_or_diagram" or re.search(r"\bany\s+(one|two|three|four|five|\d+)\b|attempt any", qtext + " " + str(q.get("scheme_rule", "")), re.I)):
        for ch in {r["choice"] for r in norm}:
            rs = [r for r in norm if r["choice"] == ch]
            marks_set = {s["marks"] for s in steps if s["choice"] == ch}
            if len(marks_set) != 1:
                continue
            mk = list(marks_set)[0]
            if (mk > 0 and sum(float(r.get("cap") or 0) for r in rs) > marks + 1e-9
                    and all(r.get("any_n") in (None, 1) and len(_group(steps, ch, r["part"])) == 1 for r in rs)
                    and abs(marks / mk - round(marks / mk)) < 1e-9):
                n = int(round(marks / mk))
                new = {"part": "", "choice": ch, "any_n": n, "cap": marks}
                norm = [r for r in norm if r["choice"] != ch] + [new]
                rules = [r for r in rules if r["choice"] != ch or r in sel or r in rub] + [new]
                q["rules"] = rules
                q.setdefault("auto_fixes", []).append(f"rules for choice '{ch or '-'}' collapsed to any {n}, cap {marks:g}")

    if not rules:
        why.append("no rules")
    else:
        caps = {}
        named = {r["choice"] for r in norm if r["part"]}
        for r in norm:
            ch, pt = r["choice"], r["part"]
            cap, n = r.get("cap"), r.get("any_n")
            label = f"{ch}{pt}".strip() or "whole question"
            grp = _group(steps, ch, pt, sibling_parts=(ch in named))
            if not grp:
                why.append(f"rule '{label}' has no steps"); continue
            if cap is None:
                why.append(f"rule '{label}' has no cap"); continue
            cap = float(cap)
            avail = sum(s["marks"] for s in grp)
            if avail + 1e-9 < cap:
                why.append(f"'{label}': listed points give {avail:g}, cap is {cap:g}")
            if n is None and avail - cap > 1 + 1e-9:
                why.append(f"'{label}': all points needed but they give {avail:g}, cap is {cap:g}")
            if n and abs(float(n) * max(s["marks"] for s in grp) - cap) > 1e-9:
                why.append(f"'{label}': any {n} x {max(s['marks'] for s in grp):g} is not cap {cap:g}")
            caps[ch] = caps.get(ch, 0) + cap
        rub_total = {}
        for r in rub:
            rub_total[r["choice"]] = rub_total.get(r["choice"], 0) + float(r.get("marks") or r.get("cap") or 0)

        if sel:
            n = int(sel[0]["select_n"])
            rub_by_part = {}
            for r in rub:
                k = (r["choice"], r["part"])
                rub_by_part[k] = rub_by_part.get(k, 0) + float(r.get("marks") or r.get("cap") or 0)
            sel_part = sel[0]["part"]
            all_parts = [x["part"] for x in norm if x["part"]]

            def in_select(r):
                p = r["part"]
                if sel_part:
                    return p.startswith(sel_part)
                nested = any(x.count("(") >= 2 for x in all_parts)
                groups = {x[:3] for x in all_parts if x.startswith("(") and x[2:3] == ")"}
                if nested and "(a)" in groups and "(b)" in groups:
                    return p.startswith("(b)")
                return True

            fixed_total = sum(float(r["cap"]) for r in norm
                              if r["part"] and r.get("cap") is not None and not in_select(r))
            part_totals = sorted(
                [float(r["cap"]) + rub_by_part.get((r["choice"], r["part"]), 0)
                 for r in norm if r["part"] and r.get("cap") is not None and in_select(r)],
                reverse=True)
            if len(part_totals) >= n:
                total = fixed_total + sum(part_totals[:n])
            elif sel[0].get("cap") is not None:
                total = float(sel[0]["cap"])
            else:
                total = None
            if total is None:
                why.append(f"select_n={n}: total cannot be worked out")
            elif abs(total - marks) > 1e-9:
                why.append(f"select_n={n}: total {total:g}, question is {marks:g}")
        else:
            for ch, v in rub_total.items():
                caps[ch] = caps.get(ch, 0) + v
            shared = caps.get("", 0)
            if {"a", "b"} & set(caps):
                totals = {ch: shared + t for ch, t in caps.items() if ch in ("a", "b")}
            else:
                totals = dict(caps)
            for ch, total in totals.items():
                if abs(total - marks) > 1e-9:
                    why.append(f"choice '{ch or '-'}': caps add to {total:g}, question is {marks:g}")

    steps_choices = {s["choice"] for s in steps}
    if "\nOR\n" in qtext and not {"a", "b"} <= steps_choices:
        why.append("OR question but steps are not tagged a and b")
    if q.get("scheme_rule") and not rules:
        why.append("scheme rule given in words but no rules")
    q["needs_review"] = bool(why)
    q["review_reasons"] = why
    return why
def expected_total(year):
    return 40 if int(year) == 2022 else 80          # 2022 papers are Term II, 40 marks


def parse_and_tag(raw, row):
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            if len(data) == 1 and isinstance(data[0], dict) and "questions" in data[0]:
                data = data[0]
            else:
                data = {"paper_max_marks": None, "questions": data}
        qs = data["questions"]
    except Exception as e:
        Path("data").mkdir(exist_ok=True)
        Path("data/last_raw_response.txt").write_text(raw, encoding="utf-8")
        raise ExtractError(f"response was not valid JSON ({e}); saved to data/last_raw_response.txt")
    year, subject, series = int(row["year"]), row["subject"], row["series"]
    split = "newest" if year == NEWEST_YEAR else "older"
    for q in qs:
        q["id"] = f"{year}-{subject}-s{series}-q{re.sub(r'[^0-9A-Za-z]', '', str(q['qno']))}"
        q.update(year=year, subject=subject, series=int(series), split=split, schema=3)
        check_question(q)
    return qs, data.get("paper_max_marks")


def out_path(row):
    return Path("data/questions") / f"{row['year']}_{row['subject']}_s{row['series']}.json"


def save_paper(row, qs):
    f = out_path(row)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(qs, indent=1, ensure_ascii=False), encoding="utf-8")
    return f


CHUNK_PAGES, CHUNK_OVERLAP = 5, 1


def _loads(raw):
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    data = json.loads(raw)
    return {"paper_max_marks": None, "questions": data} if isinstance(data, list) else data


def _richness(q):
    return (len(str(q.get("question", ""))), len(q.get("marking_scheme", [])))


def extract_chunked(row):
    """Fallback for papers Gemini will not return whole. Sends a few pages at a time (with 1 page of overlap),
    asks for only the questions that START on those pages, then merges by question number (keeps the fuller copy)."""
    ms_text = read_text(row["ms_file"])
    if row["qp_type"] == "text":
        import pymupdf
        d = pymupdf.open(row["qp_file"])
        pages = [f"[page {i+1}]\n{english_text(p)[0]}" for i, p in enumerate(d)]
        unit = lambda chunk: "\n".join(chunk)
        n = len(pages)
    else:
        from google.genai import types
        pages = page_images(row["qp_file"])
        n = len(pages)
    step = max(1, CHUNK_PAGES - CHUNK_OVERLAP)
    sch = scheme_image_parts(row)
    merged, order, pmax = {}, [], None
    for start in range(0, n, step):
        end = min(start + CHUNK_PAGES, n)
        note = (f"(this is ONLY pages {start+1}-{end} of {n} of the question paper. Extract only the questions that START on these pages. "
                f"Skip a question that began on an earlier page and only continues here. If a question is cut off at the end of these pages, still include what you can see.)")
        if row["qp_type"] == "text":
            parts = [PROMPT.format(qp=note + "\n" + unit(pages[start:end]), ms=ms_text)]
        else:
            parts = [PROMPT.format(qp=note + " The pages are attached as images, in order.", ms=ms_text)]
            parts += [types.Part.from_bytes(data=b, mime_type="image/png") for b in pages[start:end]]
        parts += sch
        print(f"  chunk: pages {start+1}-{end} of {n}")
        try:
            data = _loads(call_gemini(parts))
        except Recitation as e:
            print(f"  chunk {start+1}-{end} refused ({e}); retrying that chunk as single pages")
            data = {"questions": []}
            for k in range(start, end):
                sub = [PROMPT.format(qp=note.replace(f"pages {start+1}-{end}", f"page {k+1}") + ("\n" + pages[k] if row["qp_type"] == "text" else " The page is attached as an image."), ms=ms_text)]
                if row["qp_type"] != "text":
                    sub.append(types.Part.from_bytes(data=pages[k], mime_type="image/png"))
                sub += sch
                try:
                    data["questions"] += _loads(call_gemini(sub)).get("questions", [])
                except Recitation:
                    print(f"    page {k+1} refused too; skipped (will show as a missing question / wrong total)")
        except json.JSONDecodeError as e:
            print(f"  chunk {start+1}-{end} gave invalid JSON ({e}); skipped")
            continue
        if data.get("paper_max_marks"):
            pmax = max(pmax or 0, data["paper_max_marks"])
        for q in data.get("questions", []):
            k = str(q.get("qno"))
            if k not in merged:
                merged[k] = q; order.append(k)
            elif _richness(q) > _richness(merged[k]):
                merged[k] = q
        if end >= n:
            break
    if not merged:
        raise ExtractError("chunked extraction returned no questions")
    return json.dumps({"paper_max_marks": pmax, "questions": [merged[k] for k in order]})


def _read_once(row):
    parts = build_parts(row)
    print(f"  prompt size: {prompt_size(parts)}")
    last = None
    for model in list(dict.fromkeys(MODELS)):
        try:
            raw = call_gemini(parts, only=model)
        except Recitation as e:
            print(f"  whole-paper call refused ({e}); switching to page chunks")
            raw = extract_chunked(row)
            return parse_and_tag(raw, row)
        except ExtractError as e:
            last = e
            continue
        try:
            return parse_and_tag(raw, row)
        except ExtractError as e:
            print(f"  {model}: unusable reply ({str(e)[:60]}), trying next model")
            last = e
    raise last or ExtractError("all models failed")


def extract_paper(row):
    """Read the files, call Gemini, check the result, save it. Returns (questions, paper_max_marks, file).
    Scanned papers are first read without the Hindi-looking pages; if that fails or the marks do not add up, once more with all pages."""
    global ENGLISH_ONLY
    skip_hindi = ENGLISH_ONLY and row["qp_type"] != "text"
    qs = paper_max = None
    if skip_hindi:
        try:
            qs, paper_max = _read_once(row)
            total = sum(float(q["marks"]) for q in qs)
            if abs(total - expected_total(row["year"])) > 1e-6:
                print(f"  marks add up to {total:g}, expected {expected_total(row['year'])}: skipping Hindi pages may have dropped a question; reading again with all pages")
                qs = None
        except ExtractError as e:
            print(f"  English-only read failed ({e}); reading again with all pages")
            qs = None
        if qs is None:
            ENGLISH_ONLY = False
            try:
                qs, paper_max = _read_once(row)
            finally:
                ENGLISH_ONLY = True
    else:
        qs, paper_max = _read_once(row)
    return qs, paper_max, save_paper(row, qs)


def load_manifest():
    return list(csv.DictReader(open("data/manifest.csv", encoding="utf-8")))


def main():
    global ENGLISH_ONLY
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", default="2026"); ap.add_argument("--subject", default="sst"); ap.add_argument("--series", default="4")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--all-pages", action="store_true", help="scanned papers: send every page, including Hindi ones")
    a = ap.parse_args()
    if a.all_pages:
        ENGLISH_ONLY = False
    row = next((r for r in load_manifest() if r["year"] == a.year and r["subject"] == a.subject and r["series"] == a.series), None)
    if not row:
        sys.exit("paper not found in data/manifest.csv")
    print(f"paper: {a.year} {a.subject} series {a.series}  (question paper: {row['qp_type']}, {row['qp_pages']} pages)")
    if a.mock:
        print(f"prompt size: {prompt_size(build_parts(row))}")
        print("mock mode: files read and prompt built OK, no API call made"); return
    try:
        qs, paper_max, f = extract_paper(row)
    except (ExtractError, DailyQuota) as e:
        sys.exit(f"FAILED: {e}")
    total = sum(q["marks"] for q in qs)
    kinds = {}
    for q in qs: kinds[q["type"]] = kinds.get(q["type"], 0) + 1
    print(f"\nsaved {len(qs)} questions to {f}")
    print(f"total marks found: {total:g}  (paper says {paper_max}, expected {expected_total(a.year)})")
    print("types:", kinds)
    flagged = [q for q in qs if q["needs_review"]]
    print(f"flagged for review: {len(flagged)}")
    for q in flagged:
        print("  check", q["id"], "|", "; ".join(q["review_reasons"]))


if __name__ == "__main__":
    main()