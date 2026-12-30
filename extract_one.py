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
import argparse, csv, hashlib, json, os, re, sys, time, urllib.request
_urlopen = urllib.request.urlopen
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERIFIED_FREE_GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash"]
MODELS = [os.getenv("GEMINI_MODEL", VERIFIED_FREE_GEMINI_MODELS[0])] + [m for m in VERIFIED_FREE_GEMINI_MODELS if m != os.getenv("GEMINI_MODEL", VERIFIED_FREE_GEMINI_MODELS[0])]
MAX_MODEL_RETRIES = int(os.getenv("GEMINI_MAX_RETRIES", "4"))
RETRY_SLEEP = float(os.getenv("GEMINI_RETRY_SLEEP", "0"))
LAST_TOKEN_USAGE = {}
NEWEST_YEAR = 2026

# ---------- Vercel AI Gateway extraction (optional, budget-controlled) ----------
EXTRACT_PROVIDER = os.getenv("EXTRACT_PROVIDER", "gemini").strip().lower() or "gemini"
VERCEL_BASE_URL = "https://ai-gateway.vercel.sh/v1"
VERCEL_MODELS = ["google/gemini-3.5-flash-lite", "google/gemini-3.1-flash-lite"]
VERCEL_PRICE_INPUT_PER_1M = 0.30
VERCEL_PRICE_OUTPUT_PER_1M = 2.50
ALLOW_BUDGETED_API = False
MAX_BUDGET_USD = float(os.getenv("CBSE_MAX_EXTRACTION_BUDGET_USD", "4.50"))
TASK_BUDGET_USD = None
BUDGET_FILE = Path(os.getenv("CBSE_EXTRACTION_BUDGET_FILE", "data/extraction_budget.json"))


class BudgetExceededError(Exception):
    """Raised when a request would exceed the authorized extraction budget."""
    pass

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
 "rules": [{{"part": "<same label as in the steps>", "choice": "<'a', 'b' or ''>", "any_n": <number of points needed, or null if every point is needed>, "cap": <max marks for this group>, "kind": "<'' or 'rubric'>}}],  // MANDATORY: non-empty for every question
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
    d.close()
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


def select_pages(path):
    """Open the PDF and return (document, the 0-based page indices that will be sent).
    Chunk caching keys on these numbers, so they must match the pages actually sent."""
    import pymupdf
    d = pymupdf.open(path)
    keep = [i for i, p in enumerate(d) if not ENGLISH_ONLY or hindi_score(p) < 120]
    return d, keep


def page_images_and_numbers(path, dpi=110):
    """Page PNGs plus the 1-based PDF page number each image came from."""
    d, keep = select_pages(path)
    if ENGLISH_ONLY:
        skipped = [i + 1 for i in range(len(d)) if i not in keep]
        print(f"  sending {len(keep)} of {len(d)} pages (skipped Hindi-looking pages: {skipped})")
    imgs = [d[i].get_pixmap(dpi=dpi).tobytes("png") for i in keep]
    nums = [i + 1 for i in keep]
    d.close()
    return imgs, nums


def page_images(path, dpi=110):
    return page_images_and_numbers(path, dpi)[0]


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
    d.close()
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


# ---------- model health: session-level cooldown ----------
# Gemini reports three different failures that must not be mixed up:
#   503 UNAVAILABLE        the model is briefly overloaded: wait a little, never call it a daily quota
#   429 ...PerDay...       the free-tier daily quota is gone: retrying today cannot help
#   429 (anything else)    a short rate limit: honour the provider's retryDelay when it sends one
# The state lives for the whole process, so a 503 on the first chunk is not paid again for every
# later chunk, and it is saved to disk so a restart keeps it. It is scoped to the API key so one
# key's exhaustion cannot block another key.
COOLDOWN_FILE = Path(os.getenv("GEMINI_COOLDOWN_FILE", "data/model_cooldown.json"))
OVERLOAD_BASE = 30          # seconds before an overloaded model is tried again
COOLDOWN_MAX = 180          # cap for the overload backoff
COOLDOWN_MISSING = 24 * 3600
RATE_LIMIT_DEFAULT = 60
_HEALTH = {}                # model -> {"until": epoch, "kind": str, "strikes": int, "detail": str}
_LAST_GOOD = []             # most recently successful model first
_HEALTH_LOADED = False

_DAILY_RE = re.compile(r"per[\s_-]?day|perday|requests? per day|daily (?:limit|quota|allowance)", re.I)
_PER_DAY_RE = re.compile(r"per[\s_-]?day|perday|requests? per day", re.I)
_RATE_RE = re.compile(r"\b429\b|resource[_ ]?exhausted|rate limit|too many requests", re.I)
_OVERLOAD_RE = re.compile(r"\b(?:500|502|503|504)\b|unavailable|overloaded|over capacity|internal error|deadline exceeded|try again later", re.I)
_MISSING_RE = re.compile(r"\b404\b|not[ _-]?found|unsupported model|invalid model", re.I)
_RETRY_DELAY_RE = re.compile(r"retry[_ -]?delay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)\s*s", re.I)
_RETRY_IN_RE = re.compile(r"retry in (\d+(?:\.\d+)?)\s*s", re.I)
_RESET_ISO_RE = re.compile(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)")


def _now():
    return time.time()


def _api_key_fp():
    key = os.getenv("GEMINI_API_KEY") or ""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16] if key else ""


def _atomic_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _load_health():
    global _HEALTH, _LAST_GOOD, _HEALTH_LOADED
    if _HEALTH_LOADED:
        return
    _HEALTH_LOADED = True
    try:
        data = json.loads(Path(COOLDOWN_FILE).read_text(encoding="utf-8"))
    except Exception:
        return
    if data.get("api_key_sha256") not in (None, "", _api_key_fp()):
        return                      # another key's quota state says nothing about this one
    now = _now()
    for model, rec in (data.get("models") or {}).items():
        if isinstance(rec, dict) and float(rec.get("until") or 0) > now:
            _HEALTH[str(model)] = rec
    _LAST_GOOD = [str(m) for m in (data.get("last_good") or [])]


def _save_health():
    try:
        _atomic_json(COOLDOWN_FILE, {"api_key_sha256": _api_key_fp(), "models": _HEALTH,
                                     "last_good": _LAST_GOOD, "saved_at": _now()})
    except Exception as e:
        print(f"  (could not save model cooldown: {e})")


def model_cooldown(model, now=None):
    """The active cooldown record for a model, or None when it has expired."""
    if not _HEALTH_LOADED:
        _load_health()
    now = _now() if now is None else now
    rec = _HEALTH.get(model)
    if not rec:
        return None
    if float(rec.get("until") or 0) <= now:
        return None                 # expired, but keep the record so overload strikes still back off
    return rec


def cooldown_left(model, now=None):
    now = _now() if now is None else now
    rec = model_cooldown(model, now)
    return 0.0 if not rec else max(0.0, float(rec["until"]) - now)


def model_order(models):
    """The allowed models, the most recently successful one first (the rest keep their listed order)."""
    if not _HEALTH_LOADED:
        _load_health()
    good = [m for m in _LAST_GOOD if m in models]
    return list(dict.fromkeys(good + list(models)))


def record_model_success(model):
    if not _HEALTH_LOADED:
        _load_health()
    _HEALTH.pop(model, None)
    if model in _LAST_GOOD:
        _LAST_GOOD.remove(model)
    _LAST_GOOD.insert(0, model)
    del _LAST_GOOD[8:]
    _save_health()


def record_model_failure(model, kind, seconds, detail=""):
    if not _HEALTH_LOADED:
        _load_health()
    strikes = int((_HEALTH.get(model) or {}).get("strikes") or 0) + 1 if kind == "overload" else 1
    if kind == "overload":
        seconds = min(COOLDOWN_MAX, max(OVERLOAD_BASE, float(seconds)) * 2 ** (strikes - 1))
    _HEALTH[model] = {"until": _now() + max(1.0, float(seconds)), "kind": kind,
                      "strikes": strikes, "detail": str(detail)[:200]}
    _save_health()


def reset_model_health(clear_file=False):
    """Forget every cooldown (tests, or a deliberate clean start)."""
    global _HEALTH, _LAST_GOOD, _HEALTH_LOADED
    _HEALTH, _LAST_GOOD, _HEALTH_LOADED = {}, [], True
    if clear_file:
        try:
            Path(COOLDOWN_FILE).unlink()
        except FileNotFoundError:
            pass


def _next_daily_reset(now=None):
    """Gemini free-tier daily quotas reset at midnight Pacific Time."""
    now = datetime.now(timezone.utc) if now is None else datetime.fromtimestamp(now, timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("America/Los_Angeles")
    except Exception:                       # no tzdata: fall back to UTC midnight
        tz = timezone.utc
    local = now.astimezone(tz)
    return (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _reset_timestamp(msg):
    """An explicit reset time in the provider's message, when it sends one."""
    m = _RESET_ISO_RE.search(msg)
    if not m:
        return None
    text = m.group(1).replace(" ", "T").replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).timestamp()
    except Exception:
        return None


def _http_status(exc):
    """Best-effort structured HTTP status from an exception."""
    for attr in ("status_code", "status", "code", "http_status"):
        value = getattr(exc, attr, None)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.isdigit():
            return int(value)
    response = getattr(exc, "response", None)
    if response is not None:
        for attr in ("status_code", "status"):
            value = getattr(response, attr, None)
            if isinstance(value, int):
                return value
            if isinstance(value, str) and value.isdigit():
                return int(value)
    msg = str(exc)
    m = re.search(r"\b(40[0-9]|429|50[0-5])\b", msg)
    if m:
        return int(m.group(1))
    return None


def classify_model_error(exc):
    """Return (kind, cooldown_seconds); kind is 'overload', 'rate_limit', 'daily', 'missing',
    'auth' or 'other'. HTTP status codes are preferred over arbitrary text matching."""
    msg = str(exc)
    status = _http_status(exc)
    low = msg.lower()
    auth_markers = "unauthorized" in low or "invalid api key" in low or "invalid credentials" in low
    if status in (401, 403) or auth_markers:
        return "auth", COOLDOWN_MISSING
    missing_markers = "not found" in low or "unsupported model" in low or "invalid model" in low
    if status == 404 or (_MISSING_RE.search(msg) and not _OVERLOAD_RE.search(msg)) or missing_markers:
        return "missing", COOLDOWN_MISSING
    daily_markers = _PER_DAY_RE.search(msg) or (_DAILY_RE.search(msg) and not _OVERLOAD_RE.search(msg))
    if status == 429 and (daily_markers or "per day" in low or "perday" in low.replace(" ", "").replace("_", "")):
        reset = _reset_timestamp(msg)
        seconds = (reset - _now()) if reset else (_next_daily_reset() - _now())
        return "daily", max(60.0, seconds + 90)
    if status == 429 or _RATE_RE.search(msg):
        # Daily quota can also arrive as 429 with a per-day message.
        if daily_markers:
            reset = _reset_timestamp(msg)
            seconds = (reset - _now()) if reset else (_next_daily_reset() - _now())
            return "daily", max(60.0, seconds + 90)
        m = _RETRY_DELAY_RE.search(msg) or _RETRY_IN_RE.search(msg)
        return "rate_limit", float(m.group(1)) if m else RATE_LIMIT_DEFAULT
    if status in (500, 502, 503, 504) or _OVERLOAD_RE.search(msg):
        return "overload", OVERLOAD_BASE
    if _DAILY_RE.search(msg) and not _OVERLOAD_RE.search(msg):
        reset = _reset_timestamp(msg)
        seconds = (reset - _now()) if reset else (_next_daily_reset() - _now())
        return "daily", max(60.0, seconds + 90)
    return "other", OVERLOAD_BASE


def _exhausted_error(models, last):
    """DailyQuota only when every allowed model is waiting for a daily reset (or is gone for good)."""
    recs = [model_cooldown(m) for m in models]
    kinds = {rec["kind"] for rec in recs if rec}
    if recs and all(recs) and "daily" in kinds and not (kinds - {"daily", "missing"}):
        detail = str(last)[:150] if last else "daily quota already exhausted"
        return DailyQuota(f"daily free-tier limit reached ({detail})")
    detail = str(last)[:300] if last else "every model is resting after a temporary failure"
    return ExtractError(f"all models failed. Last error: {detail}")


def _new_client():
    from google import genai
    return genai.Client()


def call_gemini(contents, only=None):
    return call_gemini_ex(contents, only=only)[0]


def call_gemini_ex(contents, only=None, fallback=False, models=None, max_retries=None):
    """Send one request; return (text, model). Models are tried in model_order() order and a model
    that is cooling down is skipped, so an overloaded model is not retried for every page chunk.
    Token usage from the successful response is stored in LAST_TOKEN_USAGE."""
    global LAST_TOKEN_USAGE
    from google.genai import types
    if not os.getenv("GEMINI_API_KEY"):
        raise ExtractError("GEMINI_API_KEY is not set. In PowerShell:  $env:GEMINI_API_KEY = Read-Host 'Paste key'   (then run again in the same window)")
    client = _new_client()
    cfg = types.GenerateContentConfig(temperature=0, response_mime_type="application/json", max_output_tokens=60000)
    if models is None:
        if only is not None:
            if fallback:
                models = [only] + [m for m in MODELS if m != only]
            else:
                models = [only]
        else:
            models = list(dict.fromkeys(MODELS))
    else:
        models = list(dict.fromkeys(models))
    rounds = max(1, int(MAX_MODEL_RETRIES if max_retries is None else max_retries))
    last = None
    for rnd in range(rounds):
        tried = 0
        for model in model_order(models):
            if model_cooldown(model):
                continue
            tried += 1
            try:
                r = client.models.generate_content(model=model, contents=contents, config=cfg)
                if not r.text:
                    fr = ""
                    try:
                        fr = str(r.candidates[0].finish_reason)
                    except Exception:
                        pass
                    raise Recitation(f"empty response (finish_reason {fr or 'unknown'})")
                record_model_success(model)
                usage = {}
                um = getattr(r, "usage_metadata", None)
                if um is not None:
                    usage = {
                        "prompt": getattr(um, "prompt_token_count", 0) or 0,
                        "completion": getattr(um, "candidates_token_count", 0) or 0,
                        "total": getattr(um, "total_token_count", 0) or 0,
                    }
                LAST_TOKEN_USAGE = usage
                print(f"  model used: {model}")
                return r.text, model
            except Recitation:
                raise
            except Exception as e:
                last = e
                kind, secs = classify_model_error(e)
                record_model_failure(model, kind, secs, str(e))
                print(f"  {model}: {kind} ({str(e)[:60]}) ... trying next model")
                if kind == "auth":
                    raise ExtractError(f"authentication failed for {model}: {str(e)[:200]}")
        if tried == 0:
            break                       # nothing live: do not hammer the provider
        resting = [m for m in model_order(models) if model_cooldown(m)]
        if not resting:
            continue
        wait = min(cooldown_left(m) for m in resting)
        if wait > 90 or rnd == rounds - 1:
            break
        wait = max(1.0, wait, RETRY_SLEEP)
        print(f"  all live models resting, waiting {wait:.0f}s, then trying again")
        time.sleep(wait)
    raise _exhausted_error(models, last)

def _word_to_number(word):
    word = str(word).strip().lower()
    if word.isdigit():
        return int(word)
    return {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10}.get(word)


def derive_rules_from_steps(q):
    """Deterministic fallback: build validation rules from extracted scheme steps.

    This does not invent marks or steps; it only groups already-extracted
    value points and records any_n/cap when the scheme text states them.
    """
    steps = q.get("marking_scheme") or []
    if not steps or (q.get("rules") or []):
        return q.get("rules") or []
    text = " ".join([str(q.get("scheme_rule") or ""), str(q.get("question") or "")])
    m = re.search(r"any\s+(one|two|three|four|five|six|seven|eight|nine|ten|\d+)", text, re.I)
    any_n = _word_to_number(m.group(1)) if m else None

    groups = {}
    for s in steps:
        key = (str(s.get("choice") or ""), str(s.get("part") or ""))
        groups.setdefault(key, []).append(s)

    rules = []
    for (ch, pt), grp in groups.items():
        marks = [float(s.get("marks") or 0) for s in grp]
        per = marks[0] if marks and all(abs(x - marks[0]) < 1e-9 for x in marks) else None
        if any_n is not None and per:
            n = any_n
            cap = n * per
            rule_any = n
        else:
            rule_any = None
            cap = sum(marks)
        rules.append({"part": pt, "choice": ch, "any_n": rule_any, "cap": cap})
    return rules



# ---------- checking what came back ----------
def _part_matches(rule_part, step_part):
    """Normalize bracketed part labels such as A vs (A) and iii vs (iii)(A)."""
    rp = str(rule_part or "").strip()
    sp = str(step_part or "").strip()
    if rp == sp:
        return True
    if sp.startswith("(" + rp + ")"):
        return True
    if rp.strip("()") and rp.strip("()") == sp.strip("()"):
        return True
    return False


def _group(steps, ch, pt, sibling_parts=False):
    """Steps a rule covers. A rule with no part covers the whole branch, whatever part labels its steps carry (e.g. map items 19.1-19.4),
    unless other rules of the same branch name parts: then it covers only the steps that have no part label (e.g. a setup step before parts i and ii)."""
    if pt == "" and sibling_parts:
        return [s for s in steps if s["choice"] == ch and s["part"] == ""]
    return [s for s in steps if s["choice"] == ch and (pt == "" or _part_matches(pt, s["part"]))]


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

    if not (q.get("rules") or []) and (q.get("marking_scheme") or []):
        q.setdefault("original_rules", q.get("rules") if q.get("rules") is not None else [])
        derived = derive_rules_from_steps(q)
        q["derived_rules"] = derived
        q["derivation_reason"] = "rules missing; derived from marking_scheme steps and scheme text"
        q["rule_provenance"] = "derived_from_marking_scheme"
        q["rules"] = derived
        q.setdefault("auto_fixes", []).append("derived rules from marking_scheme steps")
    elif q.get("rules"):
        q.setdefault("rule_provenance", "extracted")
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
            if sel[0].get("cap") is not None:
                total = float(sel[0]["cap"])
            elif len(part_totals) >= n:
                total = fixed_total + sum(part_totals[:n])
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
def is_structurally_valid(q):
    """Return (valid, reasons) without mutating the original question."""
    import copy
    c = copy.deepcopy(q)
    try:
        reasons = check_question(c)
    except Exception as e:
        return False, [str(e)]
    return not bool(c.get("needs_review")), list(c.get("review_reasons") or reasons or [])


def quality_tier(q):
    """Classify a question without treating missing source verification as success."""
    if q.get("has_figure") is True or q.get("type") == "map_or_diagram":
        return "manual_review"
    valid, _ = is_structurally_valid(q)
    if not valid:
        return "raw"
    if q.get("source_verified") is True:
        if q.get("rule_provenance") in ("source_verified", "source_verified_correction"):
            return "source_verified"
        return "source_verified"
    return "structurally_valid"


def evaluation_ready(q):
    return (quality_tier(q) == "source_verified"
            and q.get("has_figure") is not True
            and q.get("type") != "map_or_diagram")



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
    at, unique = {}, []
    for q in qs:
        q["id"] = f"{year}-{subject}-s{series}-q{re.sub(r'[^0-9A-Za-z]', '', str(q['qno']))}"
        if q["id"] in at:
            print(f"  dropped duplicate question {q['id']} from this paper")
            if _richness(q) > _richness(unique[at[q["id"]]]):
                unique[at[q["id"]]] = q        # keep the fuller copy, in the original position
            continue
        at[q["id"]] = len(unique)
        unique.append(q)
    for q in unique:
        q.update(year=year, subject=subject, series=int(series), split=split, schema=3)
        check_question(q)
    return unique, data.get("paper_max_marks")


def out_path(row):
    return Path("data/questions") / f"{row['year']}_{row['subject']}_s{row['series']}.json"


# ---------- persistent extraction budget (Vercel / any paid provider) ----------
def _atomic_json_file(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _budget_lock_path(path):
    p = Path(path) if path is not None else BUDGET_FILE
    return p.with_name(p.name + ".lock")


class _BudgetLock:
    """Cross-process lock compatible with Windows/POSIX (reuses quota_limiter if available)."""
    def __init__(self, path, timeout=30.0):
        self.path = path
        self.timeout = float(timeout)
        self._lock = None
        try:
            from quota_limiter import _FileLock as _FL
            self._lock = _FL(Path(path), timeout=timeout)
        except Exception:
            self._lock = None
        self._fd = None
    def __enter__(self):
        if self._lock is not None:
            return self._lock.__enter__()
        import os, time as _t
        self._path = Path(self.path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._fd = os.open(str(self._path), os.O_RDWR | os.O_CREAT, 0o644)
        import sys
        deadline = _t.monotonic() + self.timeout
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (OSError, IOError):
                if _t.monotonic() >= deadline:
                    try:
                        os.close(self._fd)
                    except OSError:
                        pass
                    self._fd = None
                    raise TimeoutError("could not acquire budget lock")
                _t.sleep(0.05)
        return self
    def __exit__(self, *a):
        if self._lock is not None:
            return self._lock.__exit__(*a)
        if self._fd is not None:
            import os, sys
            try:
                if sys.platform == "win32":
                    import msvcrt
                    try:
                        msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
                else:
                    import fcntl
                    try:
                        fcntl.flock(self._fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
            except Exception:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        return False


def _budget_lock(path):
    return _BudgetLock(_budget_lock_path(path))


def load_extraction_budget(path=None):
    p = Path(path) if path is not None else BUDGET_FILE
    if not p.exists():
        data = {}
    else:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            # Fail closed: never treat unreadable/corrupt ledger as zero.
            raise ValueError("budget ledger is unreadable or corrupt: %s" % e)
        if not isinstance(data, dict):
            raise ValueError("budget ledger is not a JSON object")
    data = dict(data or {})
    data.setdefault("spent_usd", 0.0)
    data.setdefault("estimated_spent_usd", data.get("spent_usd", 0.0))
    data.setdefault("reserved_usd", 0.0)
    data.setdefault("input_tokens", 0)
    data.setdefault("output_tokens", 0)
    data.setdefault("reasoning_tokens", 0)
    data.setdefault("requests", 0)
    data.setdefault("reservations", [])
    data.setdefault("by_task", {})
    data.setdefault("updated_at", None)
    try:
        data["spent_usd"] = float(data["spent_usd"] or 0.0)
    except (TypeError, ValueError):
        raise ValueError("budget ledger spent_usd is invalid")
    try:
        data["reserved_usd"] = float(data["reserved_usd"] or 0.0)
    except (TypeError, ValueError):
        raise ValueError("budget ledger reserved_usd is invalid")
    for key in ("input_tokens", "output_tokens", "reasoning_tokens", "requests"):
        try:
            data[key] = int(data[key] or 0)
        except (TypeError, ValueError):
            raise ValueError("budget ledger %s is invalid" % key)
    if not isinstance(data.get("reservations"), list):
        data["reservations"] = []
    if not isinstance(data.get("by_task"), dict):
        data["by_task"] = {}
    return data


def save_extraction_budget(data, path=None):
    p = Path(path) if path is not None else BUDGET_FILE
    payload = dict(data or {})
    payload["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    with _budget_lock(path):
        _atomic_json_file(p, payload)
    return p


def extraction_budget_spent(path=None):
    return float(load_extraction_budget(path).get("spent_usd", 0.0))


def extraction_budget_reserved(path=None):
    return float(load_extraction_budget(path).get("reserved_usd", 0.0))


def extraction_budget_remaining(max_usd=None, path=None):
    limit = MAX_BUDGET_USD if max_usd is None else float(max_usd)
    data = load_extraction_budget(path)
    used = float(data.get("spent_usd", 0.0)) + float(data.get("reserved_usd", 0.0))
    return max(0.0, limit - used)


def _atomic_json_file(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def estimate_parts_tokens(parts):
    """Conservative token estimate for a list of prompt parts (text + images)."""
    total = 0
    for part in (parts or []):
        if isinstance(part, str):
            total += max(1, len(part) // 4)
        elif isinstance(part, (bytes, bytearray)):
            total += 258
        elif hasattr(part, "inline_data"):
            total += 258
        elif isinstance(part, dict):
            txt = part.get("text") or part.get("content") or ""
            total += max(1, len(str(txt)) // 4)
        else:
            total += max(1, len(str(part)) // 4)
    return max(1, total)


def estimate_request_cost(input_tokens, max_output_tokens, retries=1, price_input=None, price_output=None):
    pi = VERCEL_PRICE_INPUT_PER_1M if price_input is None else float(price_input)
    po = VERCEL_PRICE_OUTPUT_PER_1M if price_output is None else float(price_output)
    if pi is None or po is None:
        raise BudgetExceededError("pricing is not configured; failing closed")
    factor = max(1, int(retries or 1))
    return factor * ((float(input_tokens) / 1e6) * float(pi) + (float(max_output_tokens) / 1e6) * float(po))


def reserve_extraction_budget(estimated_cost, max_usd=None, path=None, task=None,
                             task_budget_usd=None, reservation_id=None):
    """Persist a conservative reservation before an outgoing API attempt.

    Returns a reservation id (truthy) on success; raises BudgetExceededError
    when the conservative cost would exceed the remaining authorized budget.
    """
    limit = MAX_BUDGET_USD if max_usd is None else float(max_usd)
    est = float(estimated_cost or 0.0)
    rid = reservation_id or ("r-" + str(int(time.time() * 1e6)))
    with _budget_lock(path):
        data = load_extraction_budget(path)
        spent = float(data.get("spent_usd", 0.0))
        reserved = float(data.get("reserved_usd", 0.0))
        if spent + reserved + est > limit + 1e-12:
            raise BudgetExceededError(
                "estimated cost %.6f would exceed remaining budget %.6f (spent %.6f, reserved %.6f, limit %.6f)"
                % (est, limit - spent - reserved, spent, reserved, limit)
            )
        # Optional task sub-limit (never increases global budget).
        if task is not None and task_budget_usd is not None:
            tlim = float(task_budget_usd)
            tdata = (data.get("by_task") or {}).get(str(task), {})
            tspent = float(tdata.get("spent_usd", 0.0))
            treserved = float(tdata.get("reserved_usd", 0.0))
            if tspent + treserved + est > tlim + 1e-12:
                raise BudgetExceededError(
                    "estimated cost %.6f would exceed task budget %.6f for %s"
                    % (est, tlim - tspent - treserved, task)
                )
        data["reserved_usd"] = reserved + est
        res_list = list(data.get("reservations") or [])
        res_list.append({"id": rid, "amount": est, "status": "reserved",
                        "task": task, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        data["reservations"] = res_list
        if task is not None:
            bt = dict(data.get("by_task") or {})
            td = dict(bt.get(str(task), {}))
            td["reserved_usd"] = float(td.get("reserved_usd", 0.0)) + est
            bt[str(task)] = td
            data["by_task"] = bt
        # atomic write inside lock
        p = Path(path) if path is not None else BUDGET_FILE
        payload = dict(data)
        payload["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        _atomic_json_file(p, payload)
    return rid


def record_extraction_budget(input_tokens=0, output_tokens=0, reasoning_tokens=0, reported_cost=None,
                            path=None, task=None, reservation_id=None, estimated_cost=None,
                            model=None, request_id=None, status="success"):
    p = Path(path) if path is not None else BUDGET_FILE
    with _budget_lock(path):
        data = load_extraction_budget(path)
        if reported_cost is not None:
            try:
                cost = float(reported_cost)
            except (TypeError, ValueError):
                cost = (float(input_tokens or 0) / 1e6) * VERCEL_PRICE_INPUT_PER_1M + (float(output_tokens or 0) / 1e6) * VERCEL_PRICE_OUTPUT_PER_1M
        else:
            cost = (float(input_tokens or 0) / 1e6) * VERCEL_PRICE_INPUT_PER_1M + (float(output_tokens or 0) / 1e6) * VERCEL_PRICE_OUTPUT_PER_1M
        data["spent_usd"] = float(data.get("spent_usd", 0.0)) + cost
        data["input_tokens"] = int(data.get("input_tokens", 0)) + int(input_tokens or 0)
        data["output_tokens"] = int(data.get("output_tokens", 0)) + int(output_tokens or 0)
        data["reasoning_tokens"] = int(data.get("reasoning_tokens", 0)) + int(reasoning_tokens or 0)
        data["requests"] = int(data.get("requests", 0)) + 1
        # Reconcile reservation: mark resolved and subtract estimated from reserved.
        res_list = list(data.get("reservations") or [])
        target_est = None
        if reservation_id is not None:
            for r in res_list:
                if r.get("id") == reservation_id and r.get("status") == "reserved":
                    target_est = float(r.get("amount") or 0.0)
                    r["status"] = "resolved"
                    r["resolved_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                    r["actual_cost_usd"] = cost
                    break
        if target_est is None and estimated_cost is not None:
            target_est = float(estimated_cost)
        if target_est is None:
            # Fall back: estimate from this request's max? Use cost as proxy.
            target_est = cost
        new_reserved = float(data.get("reserved_usd", 0.0)) - float(target_est or 0.0)
        if new_reserved < 0:
            new_reserved = 0.0
        data["reserved_usd"] = new_reserved
        data["reservations"] = res_list
        # task tracking
        if task is not None:
            bt = dict(data.get("by_task") or {})
            td = dict(bt.get(str(task), {}))
            td["spent_usd"] = float(td.get("spent_usd", 0.0)) + cost
            td["requests"] = int(td.get("requests", 0)) + 1
            td["input_tokens"] = int(td.get("input_tokens", 0)) + int(input_tokens or 0)
            td["output_tokens"] = int(td.get("output_tokens", 0)) + int(output_tokens or 0)
            # subtract reservation
            tr = float(td.get("reserved_usd", 0.0)) - float(target_est or 0.0)
            td["reserved_usd"] = tr if tr >= 0 else 0.0
            bt[str(task)] = td
            data["by_task"] = bt
        save_data = dict(data)
        save_data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        _atomic_json_file(p, save_data)
    return data


def reset_extraction_budget(path=None, clear_file=False):
    p = Path(path) if path is not None else BUDGET_FILE
    if clear_file:
        with _budget_lock(path):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
    return load_extraction_budget(p)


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


# ---------- chunk checkpointing ----------
# Every chunk Gemini answers is written to disk before the next chunk is sent, so a KeyboardInterrupt
# or an exhausted quota never throws away a paid answer. The paper itself is only written to
# data/questions/ by the caller once every chunk has been merged, so a partial paper never looks
# complete. The key covers the question-paper file, the marking-scheme file, the exact PDF pages in
# the chunk and the extraction prompt: replacing a PDF or editing the prompt starts a fresh set of
# chunks instead of reusing stale answers.
CHUNK_DIR = Path(os.getenv("CBSE_CHUNK_DIR", "data/chunks"))
CHUNK_PROTOCOL = 2                  # bump when the chunk note or the merge rules change
PROMPT_SHA = hashlib.sha256(PROMPT.encode("utf-8")).hexdigest()[:16]
_SHA_CACHE = {}


def _file_sha(path):
    key = str(path)
    if key not in _SHA_CACHE:
        h = hashlib.sha256()
        with open(key, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        _SHA_CACHE[key] = h.hexdigest()
    return _SHA_CACHE[key]


def paper_id(row):
    return f"{row['year']}_{row['subject']}_s{row['series']}"


def chunk_dir(row):
    return CHUNK_DIR / paper_id(row)


def chunk_key(row, page_numbers):
    """Stable key for one chunk; page_numbers are the 1-based PDF pages actually sent."""
    payload = {"protocol": CHUNK_PROTOCOL, "prompt": PROMPT_SHA,
               "qp": _file_sha(row["qp_file"]), "ms": _file_sha(row["ms_file"]),
               "pages": [int(p) for p in page_numbers]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:32]


def _chunk_records(row):
    """Chunk files written by the current prompt, protocol and files (older ones are simply ignored)."""
    d = chunk_dir(row)
    if not d.is_dir():
        return []
    qp, ms = _file_sha(row["qp_file"]), _file_sha(row["ms_file"])
    out = []
    for path in sorted(d.glob("*.json")):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if (rec.get("prompt_sha256") == PROMPT_SHA and rec.get("protocol") == CHUNK_PROTOCOL
                and rec.get("qp_sha256") == qp and rec.get("ms_sha256") == ms):
            out.append(rec)
    return out


def chunk_cache_exists(row):
    return bool(_chunk_records(row))


def chunk_count(row):
    """How many answered chunks are saved for this paper (0 when it has not started)."""
    return len(_chunk_records(row))


def load_chunk(row, page_numbers):
    path = chunk_dir(row) / f"{chunk_key(row, page_numbers)}.json"
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
        return rec, _loads(rec["raw"])
    except FileNotFoundError:
        return None, None
    except Exception as e:
        print(f"  ignoring unreadable chunk cache {path.name} ({e})")
        return None, None


def save_chunk(row, page_numbers, model, raw, tokens=None):
    pages = [int(p) for p in page_numbers]
    path = chunk_dir(row) / f"{chunk_key(row, pages)}.json"
    if tokens is None:
        tokens = LAST_TOKEN_USAGE
    tokens = tokens or {}
    gateway = EXTRACT_PROVIDER
    inference_provider = "google" if str(model).startswith("google/") or str(model).startswith("gemini") else None
    # cost
    if gateway == "vercel":
        _in = int(tokens.get("prompt") or 0)
        _out = int(tokens.get("completion") or 0)
        cost = (_in / 1e6) * VERCEL_PRICE_INPUT_PER_1M + (_out / 1e6) * VERCEL_PRICE_OUTPUT_PER_1M
    else:
        cost = 0.0
    rec = {"paper": paper_id(row), "pages": pages, "model": model,
           "gateway_provider": gateway,
           "actual_inference_provider": inference_provider,
           "requested_model": model,
           "returned_model": model,
           "qp_sha256": _file_sha(row["qp_file"]), "ms_sha256": _file_sha(row["ms_file"]),
           "prompt_sha256": PROMPT_SHA, "prompt_version": PROMPT_SHA,
           "protocol": CHUNK_PROTOCOL, "schema_version": CHUNK_PROTOCOL,
           "extracted_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "raw": raw,
           "tokens": tokens,
           "token_usage": tokens,
           "cost_usd": cost,
           "estimated_cost_usd": cost}
    try:
        _atomic_json(path, rec)
        return path
    except Exception as e:
        print(f"  (could not save chunk {path.name}: {e})")
        return None


def _qno_key(q):
    raw = q.get("qno")
    text = re.sub(r"\s+", "", "" if raw is None else str(raw)).rstrip(".")
    return text or None


def _merge_chunk(merged, order, data):
    """Merge one chunk, keeping a single copy per question number (the fuller one)."""
    for q in data.get("questions") or []:
        k = _qno_key(q)
        if k is None:
            k = f"__no_qno_{len(merged)}"
        if k not in merged:
            merged[k] = q
            order.append(k)
        elif _richness(q) > _richness(merged[k]):
            merged[k] = q          # keep the position, only replace the content


def extract_chunked(row):
    """Fallback for papers Gemini will not return whole. Sends a few pages at a time (with 1 page of overlap),
    asks for only the questions that START on those pages, then merges by question number (keeps the fuller copy).
    Answered chunks are cached, so an interrupted paper resumes instead of starting again."""
    ms_text = read_text(row["ms_file"])
    if row["qp_type"] == "text":
        import pymupdf
        d = pymupdf.open(row["qp_file"])
        pages = [f"[page {i+1}]\n{english_text(p)[0]}" for i, p in enumerate(d)]
        page_numbers = list(range(1, len(pages) + 1))
        unit = lambda chunk: "\n".join(chunk)
        n = len(pages)
    else:
        from google.genai import types
        pages, page_numbers = page_images_and_numbers(row["qp_file"])
        n = len(pages)
    step = max(1, CHUNK_PAGES - CHUNK_OVERLAP)
    sch = scheme_image_parts(row)
    merged, order, pmax = {}, [], None
    total_chunks = (n + step - 1) // step
    chunk_no = 0
    for start in range(0, n, step):
        chunk_no += 1
        end = min(start + CHUNK_PAGES, n)
        numbers = page_numbers[start:end]
        note = (f"(this is ONLY pages {start+1}-{end} of {n} of the question paper. Extract only the questions that START on these pages. "
                f"Skip a question that began on an earlier page and only continues here. If a question is cut off at the end of these pages, still include what you can see.)")
        rec, data = load_chunk(row, numbers)
        if data is not None:
            print(f"  Chunk: {chunk_no}/{total_chunks}")
            print(f"  chunk: pages {start+1}-{end} of {n} (cached, {rec.get('model') or 'unknown model'})")
            print("  Status: Successfully extracted (cached)")
            print(f"  Questions saved: {len(data.get('questions', []))}")
            print("  Checkpoint: Saved")
            if EXTRACT_PROVIDER == "vercel":
                try:
                    _tu = (rec or {}).get("tokens") or {}
                    _in = int(_tu.get("prompt") or 0); _out = int(_tu.get("completion") or 0)
                    _cost = (_in / 1e6) * VERCEL_PRICE_INPUT_PER_1M + (_out / 1e6) * VERCEL_PRICE_OUTPUT_PER_1M
                    print(f"  Input tokens: {_in}  Output tokens: {_out}  Request cost: ${_cost:.6f}")
                    print(f"  Cumulative extraction cost: ${extraction_budget_spent():.6f}  Remaining: ${extraction_budget_remaining():.6f}")
                except Exception:
                    pass
            print(f"  Paper progress: {int(end / n * 100)}%")
        else:
            if row["qp_type"] == "text":
                parts = [PROMPT.format(qp=note + "\n" + unit(pages[start:end]), ms=ms_text)]
            else:
                parts = [PROMPT.format(qp=note + " The pages are attached as images, in order.", ms=ms_text)]
                parts += [types.Part.from_bytes(data=b, mime_type="image/png") for b in pages[start:end]]
            parts += sch
            print(f"  Chunk: {chunk_no}/{total_chunks}")
            print(f"  chunk: pages {start+1}-{end} of {n}")
            try:
                raw, model = call_extraction_ex(parts)
                data = _loads(raw)
                save_chunk(row, numbers, model, raw)
            except Recitation as e:
                print(f"  chunk {start+1}-{end} refused ({e}); retrying that chunk as single pages")
                data = {"questions": []}
                for k in range(start, end):
                    prec, pdata = load_chunk(row, [page_numbers[k]])
                    if pdata is not None:
                        print(f"    page {k+1} (cached, {prec.get('model') or 'unknown model'})")
                        data["questions"] += pdata.get("questions", [])
                        continue
                    sub = [PROMPT.format(qp=note.replace(f"pages {start+1}-{end}", f"page {k+1}") + ("\n" + pages[k] if row["qp_type"] == "text" else " The page is attached as an image."), ms=ms_text)]
                    if row["qp_type"] != "text":
                        sub.append(types.Part.from_bytes(data=pages[k], mime_type="image/png"))
                    sub += sch
                    try:
                        praw, pmodel = call_extraction_ex(sub)
                        pdata = _loads(praw)
                    except Recitation:
                        print(f"    page {k+1} refused too; skipped (will show as a missing question / wrong total)")
                        continue
                    except json.JSONDecodeError as e:
                        print(f"    page {k+1} gave invalid JSON ({e}); skipped")
                        continue
                    save_chunk(row, [page_numbers[k]], pmodel, praw)
                    data["questions"] += pdata.get("questions", [])
            except json.JSONDecodeError as e:
                print(f"  chunk {start+1}-{end} gave invalid JSON ({e}); retrying as single pages")
                data = {"questions": []}
                for k in range(start, end):
                    prec, pdata = load_chunk(row, [page_numbers[k]])
                    if pdata is not None:
                        print(f"    page {k+1} (cached, {prec.get('model') or 'unknown model'})")
                        data["questions"] += pdata.get("questions", [])
                        continue
                    sub = [PROMPT.format(qp=note.replace(f"pages {start+1}-{end}", f"page {k+1}") + ("\n" + pages[k] if row["qp_type"] == "text" else " The page is attached as an image."), ms=ms_text)]
                    if row["qp_type"] != "text":
                        sub.append(types.Part.from_bytes(data=pages[k], mime_type="image/png"))
                    sub += sch
                    try:
                        praw, pmodel = call_extraction_ex(sub)
                        pdata = _loads(praw)
                    except Recitation:
                        print(f"    page {k+1} refused too; skipped (will show as a missing question / wrong total)")
                        continue
                    except json.JSONDecodeError as e2:
                        print(f"    page {k+1} gave invalid JSON ({e2}); skipped")
                        continue
                    save_chunk(row, [page_numbers[k]], pmodel, praw)
                    data["questions"] += pdata.get("questions", [])
            except DailyQuota:
                raise
            except KeyboardInterrupt:
                raise
            except Exception as e:
                print(f"  chunk {start+1}-{end} failed ({e}); skipped")
                continue
            print(f"  Status: Successfully extracted")
            print(f"  Questions saved: {len(data.get('questions', []))}")
            print("  Checkpoint: Saved")
            if EXTRACT_PROVIDER == "vercel":
                try:
                    _tu = LAST_TOKEN_USAGE or {}
                    _in = int(_tu.get("prompt") or 0); _out = int(_tu.get("completion") or 0)
                    _cost = (_in / 1e6) * VERCEL_PRICE_INPUT_PER_1M + (_out / 1e6) * VERCEL_PRICE_OUTPUT_PER_1M
                    print(f"  Input tokens: {_in}  Output tokens: {_out}  Request cost: ${_cost:.6f}")
                    print(f"  Cumulative extraction cost: ${extraction_budget_spent():.6f}  Remaining: ${extraction_budget_remaining():.6f}")
                except Exception:
                    pass
            print(f"  Paper progress: {int(end / n * 100)}%")
        if data.get("paper_max_marks"):
            pmax = max(pmax or 0, data["paper_max_marks"])
        _merge_chunk(merged, order, data)
        if end >= n:
            break
    if not merged:
        raise ExtractError("chunked extraction returned no questions")
    return json.dumps({"paper_max_marks": pmax, "questions": [merged[k] for k in order]})


def _read_once(row):
    if chunk_cache_exists(row):
        print("  saved chunks found: resuming in page chunks")
        return parse_and_tag(extract_chunked(row), row)
    models = list(dict.fromkeys(MODELS))
    if all(model_cooldown(m) for m in models):
        raise _exhausted_error(models, None)      # every model is resting: do not render pages for nothing
    parts = build_parts(row)
    print(f"  prompt size: {prompt_size(parts)}")
    last = None
    for model in model_order(models):
        cooling = model_cooldown(model)
        if cooling:
            print(f"  skipping {model} ({cooling['kind']}: resting)")
            continue
        try:
            raw, _used = call_extraction_ex(parts, only=model)
        except Recitation as e:
            print(f"  whole-paper call refused ({e}); switching to page chunks")
            raw = extract_chunked(row)
            return parse_and_tag(raw, row)
        except (ExtractError, DailyQuota) as e:
            last = e
            continue
        try:
            return parse_and_tag(raw, row)
        except ExtractError as e:
            print(f"  {model}: unusable reply ({str(e)[:60]}), trying next model")
            last = e
    raise _exhausted_error(models, last)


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


def _configure_model_selection(model, fallback, zero_budget, confirm_free_tier, provider=None,
                              allow_budgeted_api=False, max_budget_usd=None):
    global MODELS, EXTRACT_PROVIDER, ALLOW_BUDGETED_API, MAX_BUDGET_USD
    if provider is not None:
        EXTRACT_PROVIDER = str(provider).strip().lower() or EXTRACT_PROVIDER
    if EXTRACT_PROVIDER == "vercel":
        ALLOW_BUDGETED_API = bool(allow_budgeted_api)
        if not ALLOW_BUDGETED_API:
            raise ExtractError("vercel extraction requires --allow-budgeted-api")
        if max_budget_usd is not None:
            MAX_BUDGET_USD = float(max_budget_usd)
        if MAX_BUDGET_USD <= 0:
            raise ExtractError("max budget must be positive")
        if model:
            MODELS = [model]
        else:
            MODELS = list(VERCEL_MODELS)
        MODELS = list(dict.fromkeys(MODELS))
        return
    if model:
        if (zero_budget or confirm_free_tier) and model not in VERIFIED_FREE_GEMINI_MODELS:
            raise ExtractError(f"model not verified as free-tier: {model}")
        if fallback:
            MODELS = [model] + [m for m in VERIFIED_FREE_GEMINI_MODELS if m != model]
        else:
            MODELS = [model]
    else:
        MODELS = list(VERIFIED_FREE_GEMINI_MODELS)
    # Remove duplicates while preserving order.
    MODELS = list(dict.fromkeys(MODELS))


def main(argv=None):
    global ENGLISH_ONLY, CHUNK_PAGES, MAX_MODEL_RETRIES, RETRY_SLEEP, EXTRACT_PROVIDER, MAX_BUDGET_USD, ALLOW_BUDGETED_API, TASK_BUDGET_USD
    ap = argparse.ArgumentParser()
    ap.add_argument("--year", default="2026"); ap.add_argument("--subject", default="sst"); ap.add_argument("--series", default="4")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--all-pages", action="store_true", help="scanned papers: send every page, including Hindi ones")
    ap.add_argument("--provider", default=os.getenv("EXTRACT_PROVIDER", "gemini"), help="extraction provider: gemini or vercel")
    ap.add_argument("--model", default=None, help="model to use")
    ap.add_argument("--fallback", action="store_true", help="allow fallback to other verified free Gemini models")
    ap.add_argument("--resume", action="store_true", help="resume from saved chunks/output")
    ap.add_argument("--chunk-pages", type=int, default=None, help="pages per chunk")
    ap.add_argument("--max-retries", type=int, default=None, help="maximum retry rounds")
    ap.add_argument("--sleep", type=float, default=None, help="seconds to sleep between retries/papers")
    ap.add_argument("--zero-budget", action="store_true", help="use only verified free-tier models")
    ap.add_argument("--confirm-free-tier", action="store_true", help="confirm free-tier usage")
    ap.add_argument("--track-usage-only", action="store_true", help="track usage without local quota enforcement")
    ap.add_argument("--allow-budgeted-api", action="store_true", help="authorize paid Vercel extraction budget")
    ap.add_argument("--max-budget-usd", type=float, default=None, help="maximum cumulative extraction budget in USD")
    ap.add_argument("--task-budget-usd", type=float, default=None, help="optional task-specific sub-limit (USD)")
    a = ap.parse_args(argv)
    if a.all_pages:
        ENGLISH_ONLY = False
    if a.chunk_pages is not None:
        CHUNK_PAGES = max(1, int(a.chunk_pages))
    if a.max_retries is not None:
        MAX_MODEL_RETRIES = max(1, int(a.max_retries))
    if a.sleep is not None:
        RETRY_SLEEP = max(0.0, float(a.sleep))
    if a.zero_budget and not a.confirm_free_tier:
        sys.exit("FAILED: --zero-budget requires --confirm-free-tier")
    if (a.zero_budget or a.confirm_free_tier) and a.model and a.model not in VERIFIED_FREE_GEMINI_MODELS:
        sys.exit(f"FAILED: model not verified as free-tier: {a.model}")
    if a.max_budget_usd is not None:
        MAX_BUDGET_USD = float(a.max_budget_usd)
    if a.task_budget_usd is not None:
        TASK_BUDGET_USD = float(a.task_budget_usd)
    try:
        _configure_model_selection(a.model, a.fallback, a.zero_budget, a.confirm_free_tier,
                                  provider=a.provider, allow_budgeted_api=a.allow_budgeted_api,
                                  max_budget_usd=a.max_budget_usd)
    except ExtractError as e:
        sys.exit(f"FAILED: {e}")
    row = next((r for r in load_manifest() if r["year"] == a.year and r["subject"] == a.subject and r["series"] == a.series), None)
    if not row:
        sys.exit("paper not found in data/manifest.csv")
    print(f"paper: {a.year} {a.subject} series {a.series}  (question paper: {row['qp_type']}, {row['qp_pages']} pages)")
    if a.resume:
        print("  resume requested: using saved chunks/output where available")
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


def _parts_to_openai_content(parts):
    import base64
    out = []
    for part in (parts or []):
        if isinstance(part, str):
            out.append({"type": "text", "text": part})
        elif isinstance(part, (bytes, bytearray)):
            b64 = base64.b64encode(bytes(part)).decode("ascii")
            out.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}})
        elif hasattr(part, "inline_data") and getattr(part, "inline_data", None) is not None:
            inline = part.inline_data
            data = getattr(inline, "data", None)
            mime = getattr(inline, "mime_type", None) or "image/png"
            if isinstance(data, (bytes, bytearray)):
                b64 = base64.b64encode(bytes(data)).decode("ascii")
            else:
                b64 = str(data)
            out.append({"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}})
        elif isinstance(part, dict):
            out.append(part)
        else:
            text = getattr(part, "text", None)
            if text is not None:
                out.append({"type": "text", "text": str(text)})
            else:
                out.append({"type": "text", "text": str(part)})
    return out


def _vercel_http_error(exc):
    status = getattr(exc, "code", None)
    headers = getattr(exc, "headers", None)
    body = ""
    try:
        body = exc.read().decode("utf-8", errors="replace")
    except Exception:
        body = str(exc)
    retry_after = None
    if headers is not None and hasattr(headers, "get"):
        retry_after = headers.get("Retry-After") or headers.get("retry-after")
    err = ExtractError("HTTP %s: %s" % (status, body[:300]))
    err.status_code = status
    err.headers = headers
    err.retry_after = retry_after
    err.body = body
    return err


def _is_vercel_retryable(status, msg):
    if status in (408, 409, 425, 429, 500, 502, 503, 504):
        return True
    low = (msg or "").lower()
    return any(p in low for p in ("timeout", "timed out", "connection", "temporarily", "rate limit", "too many requests", "service unavailable", "internal server error"))


def call_vercel(contents, only=None):
    return call_vercel_ex(contents, only=only)[0]


def call_vercel_ex(contents, only=None, models=None, max_retries=None, max_output_tokens=60000):
    global LAST_TOKEN_USAGE
    import urllib.request, urllib.error, json as _json, random
    if not os.getenv("AI_GATEWAY_API_KEY"):
        raise ExtractError("AI_GATEWAY_API_KEY is not set. In PowerShell:  $env:AI_GATEWAY_API_KEY = Read-Host 'Paste key'   (then run again in the same window)")
    if models is None:
        if only is not None:
            models = [only]
        else:
            models = list(dict.fromkeys(MODELS))
    else:
        models = list(dict.fromkeys(models))
    rounds = max(1, int(MAX_MODEL_RETRIES if max_retries is None else max_retries))
    base_url = VERCEL_BASE_URL.rstrip("/")
    est_input = estimate_parts_tokens(contents)
    reservation_id = None
    last = None
    for rnd in range(rounds):
        for model in models:
            try:
                _est_cost = estimate_request_cost(est_input, max_output_tokens, 1)
                reservation_id = reserve_extraction_budget(
                    _est_cost,
                    max_usd=MAX_BUDGET_USD,
                    task="extraction",
                    task_budget_usd=TASK_BUDGET_USD,
                    path=BUDGET_FILE,
                )
            except BudgetExceededError as e:
                raise
            body = {
                "model": model,
                "messages": [{"role": "user", "content": _parts_to_openai_content(contents)}],
                "temperature": 0,
                "max_tokens": int(max_output_tokens),
                "response_format": {"type": "json_object"},
            }
            url = base_url + "/chat/completions"
            headers = {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + os.getenv("AI_GATEWAY_API_KEY"),
            }
            try:
                req = urllib.request.Request(url, data=_json.dumps(body).encode("utf-8"), headers=headers, method="POST")
                with _urlopen(req, timeout=120) as resp:
                    raw = resp.read().decode("utf-8")
                    status = getattr(resp, "status", 200)
                    request_id = None
                    try:
                        request_id = resp.headers.get("x-request-id") or resp.headers.get("request-id")
                    except Exception:
                        request_id = None
                payload = _json.loads(raw)
                choices = payload.get("choices") or []
                if not choices:
                    raise ExtractError("vercel returned no choices")
                message = choices[0].get("message") or {}
                text = message.get("content")
                if text is None:
                    text = ""
                finish_reason = choices[0].get("finish_reason")
                if not str(text).strip():
                    raise Recitation("empty response (finish_reason %s)" % (finish_reason or "unknown"))
                usage = payload.get("usage") or {}
                pt = usage.get("prompt_tokens")
                ct = usage.get("completion_tokens")
                tt = usage.get("total_tokens")
                details = usage.get("completion_tokens_details") or {}
                reasoning = details.get("reasoning_tokens")
                if tt is None and (pt is not None or ct is not None):
                    tt = (pt or 0) + (ct or 0)
                record_extraction_budget(
                    input_tokens=pt if pt is not None else est_input,
                    output_tokens=ct if ct is not None else 0,
                    reasoning_tokens=reasoning or 0,
                    reported_cost=None,
                    task="extraction",
                    reservation_id=reservation_id,
                    estimated_cost=_est_cost,
                )
                LAST_TOKEN_USAGE = {
                    "prompt": pt if pt is not None else est_input,
                    "completion": ct if ct is not None else 0,
                    "total": tt if tt is not None else (est_input + (ct or 0)),
                    "reasoning": reasoning,
                    "reasoning_tokens": reasoning,
                }
                returned_model = payload.get("model") or model
                print("  model used: %s" % returned_model)
                return text, returned_model
            except urllib.error.HTTPError as e:
                last = _vercel_http_error(e)
                status = getattr(last, "status_code", None)
                msg = str(last).lower()
                if status in (401,):
                    raise ExtractError("authentication failed for %s: %s" % (model, str(last)[:200]))
                if status in (403,):
                    raise ExtractError("permission denied for %s: %s" % (model, str(last)[:200]))
                if status == 429:
                    low = str(last).lower()
                    if any(x in low for x in ("per day", "daily", "perday")):
                        raise ExtractError("daily quota exhausted: %s" % str(last)[:200])
                retryable = _is_vercel_retryable(status, msg)
                if retryable and rnd < rounds - 1:
                    delay = None
                    ra = getattr(last, "retry_after", None)
                    try:
                        delay = float(ra) if ra is not None else None
                    except (TypeError, ValueError):
                        delay = None
                    if delay is None:
                        delay = min(30.0, 2.0 ** max(0, rnd))
                    delay = delay * (1.0 + random.uniform(0.0, 0.25))
                    time.sleep(max(0.0, delay))
                    continue
                raise ExtractError("vercel request failed: %s" % str(last)[:300])
            except Recitation:
                raise
            except Exception as e:
                last = e
                msg = str(e).lower()
                if rnd < rounds - 1 and _is_vercel_retryable(getattr(e, "status_code", None), msg):
                    time.sleep(min(30.0, 2.0 ** max(0, rnd)))
                    continue
                raise
        # end models
 
    raise ExtractError("all vercel models failed. Last error: %s" % (str(last)[:300] if last else "unknown"))


def call_extraction_ex(contents, only=None, fallback=False, models=None, max_retries=None):
    if EXTRACT_PROVIDER == "vercel":
        return call_vercel_ex(contents, only=only, models=models, max_retries=max_retries)
    return call_gemini_ex(contents, only=only, fallback=fallback, models=models, max_retries=max_retries)


def call_extraction(contents, only=None):
    if EXTRACT_PROVIDER == "vercel":
        return call_vercel_ex(contents, only=only)[0]
    return call_gemini(contents, only=only)


if __name__ == "__main__":
    main()
