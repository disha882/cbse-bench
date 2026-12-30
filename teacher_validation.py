"""Teacher-validation module for CBSE-Bench."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

MIN_GRADED_FOR_PASS = 50
TARGET_WITHIN_ONE = 0.9

REVIEW_COLUMNS = [
    "review_id", "question_id", "subject", "year", "question_type",
    "max_marks", "question", "candidate_answer", "marking_scheme",
    "teacher_marks", "teacher_comments", "marking_scheme_issues",
]


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path: Path, rows: List[Dict[str, Any]]) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def load_benchmark(path: Path) -> List[Dict[str, Any]]:
    return read_jsonl(path)


def load_marking_schemes(path: Path) -> List[Dict[str, Any]]:
    return read_jsonl(path)


def load_answers(path: Path) -> List[Dict[str, Any]]:
    return read_jsonl(path)


def detect_duplicate_question_ids(rows: List[Dict[str, Any]]) -> None:
    seen = set()
    dups = []
    for r in rows:
        qid = r.get("question_id") or r.get("id")
        if qid in seen:
            dups.append(qid)
        seen.add(qid)
    if dups:
        raise ValueError("duplicate question_id in answers: " + ", ".join(sorted(set(dups))))


def index_by_id(rows: List[Dict[str, Any]], key: str = "id") -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        k = r.get(key) or r.get("question_id")
        if k is not None:
            out[str(k)] = r
    return out


def _qid_of_answer(row: Dict[str, Any]) -> Optional[str]:
    return row.get("question_id") or row.get("id")


def _is_mock_answer(row: Dict[str, Any]) -> bool:
    if row.get("mock") is True:
        return True
    if str(row.get("model_id", "")).lower().startswith("mock"):
        return True
    if row.get("run_id") == "mock":
        return True
    return False


def format_marking_scheme(scheme: Dict[str, Any]) -> str:
    lines: List[str] = []
    steps = scheme.get("marking_scheme", []) or []
    choices = sorted({str(s.get("choice", "")) for s in steps if s.get("choice", "") not in (None, "")})
    if choices:
        lines.append("Internal choices/branches present: " + ", ".join(choices) + " (only the best branch is counted).")
    for i, st in enumerate(steps):
        parts = []
        part = st.get("part", "")
        choice = st.get("choice", "")
        if part not in (None, ""):
            parts.append(f"part={part}")
        if choice not in (None, ""):
            parts.append(f"choice={choice}")
        head = f"[{i}] " + " ".join(parts)
        if head.strip() == f"[{i}]":
            head = f"[{i}]"
        lines.append(f"{head} marks={st.get('marks')}: {st.get('step', '')}")
    rules = scheme.get("rules", []) or []
    rubrics = [r for r in rules if r.get("kind") == "rubric"]
    for r in rubrics:
        lines.append(f"RUBRIC marks={r.get('marks', r.get('cap', 0))}: {r.get('label', '')}")
    normal_rules = [r for r in rules if r.get("kind") != "rubric"]
    if normal_rules:
        lines.append("Marking rules (caps/any_n/select_n):")
        for r in normal_rules:
            lines.append("  " + json.dumps(r, ensure_ascii=False, sort_keys=True))
    if rubrics:
        lines.append("Rubric rules:")
        for r in rubrics:
            lines.append("  " + json.dumps(r, ensure_ascii=False, sort_keys=True))
    if scheme.get("accepts_other_relevant"):
        lines.append("Other relevant points may be credited (accepts_other_relevant=true).")
    lines.append(f"Maximum marks: {scheme.get('marks')}")
    return "\n".join(lines)


def eligible_candidates(
    answers: List[Dict[str, Any]],
    benchmark_by_id: Dict[str, Dict[str, Any]],
    marking_by_id: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    detect_duplicate_question_ids(answers)
    out: List[Dict[str, Any]] = []
    for row in answers:
        qid = _qid_of_answer(row)
        if not qid:
            continue
        if _is_mock_answer(row):
            continue
        status = str(row.get("status", "")).lower()
        if status != "success":
            continue
        bench = benchmark_by_id.get(qid)
        scheme = marking_by_id.get(qid)
        if not bench or not scheme:
            continue
        answer_text = row.get("answer", "")
        if answer_text is None:
            answer_text = ""
        subject = str(bench.get("subject", "")).lower()
        qtype = str(bench.get("type") or scheme.get("type") or "unknown")
        year = bench.get("year")
        max_marks = float(scheme.get("marks", bench.get("marks", 0)))
        marking_text = format_marking_scheme(scheme)
        out.append({
            "question_id": qid,
            "subject": subject,
            "type": qtype,
            "year": year,
            "max_marks": max_marks,
            "question": bench.get("question", ""),
            "answer": answer_text,
            "marking_scheme": scheme,
            "marking_scheme_text": marking_text,
            "model_id": row.get("model_id"),
        })
    return out


def select_sample(pool: List[Dict[str, Any]], n: int, seed: int = 42) -> List[Dict[str, Any]]:
    """Greedy diversity sampling across subject, type, year and mark value."""
    if n <= 0 or not pool:
        return []
    rng = random.Random(seed)
    items = list(pool)
    rng.shuffle(items)

    selected: List[Dict[str, Any]] = []
    selected_ids: set = set()
    cov_subject: set = set()
    cov_type: set = set()
    cov_year: set = set()
    cov_marks: set = set()

    def gain(cand: Dict[str, Any]) -> int:
        g = 0
        if cand["subject"] not in cov_subject:
            g += 1
        if cand["type"] not in cov_type:
            g += 1
        if cand["year"] not in cov_year:
            g += 1
        if cand["max_marks"] not in cov_marks:
            g += 1
        return g

    while len(selected) < n and len(selected) < len(items):
        best = None
        best_gain = -1
        for cand in items:
            if cand["question_id"] in selected_ids:
                continue
            g = gain(cand)
            if g > best_gain:
                best_gain = g
                best = cand
        if best is None:
            break
        selected.append(best)
        selected_ids.add(best["question_id"])
        cov_subject.add(best["subject"])
        cov_type.add(best["type"])
        cov_year.add(best["year"])
        cov_marks.add(best["max_marks"])

    return selected[:n]


def _load_scores_map(scores_path: Optional[Path]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not scores_path:
        return out
    if not Path(scores_path).exists():
        return out
    for r in read_jsonl(Path(scores_path)):
        qid = r.get("question_id") or r.get("id")
        if qid:
            out[str(qid)] = r
    return out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _answer_run_id(answer_row: Dict[str, Any]) -> Optional[str]:
    return answer_row.get("run_id")


def prepare_review(
    benchmark_path: Path,
    marking_path: Path,
    answers_path: Path,
    out_dir: Path,
    sample_size: int = 50,
    seed: int = 42,
    scores_path: Optional[Path] = None,
    force: bool = False,
) -> Dict[str, Path]:
    bench_rows = load_benchmark(benchmark_path)
    mark_rows = load_marking_schemes(marking_path)
    answers = load_answers(answers_path)
    answer_by_id = {str(_qid_of_answer(r) or r.get("id")): r for r in answers}

    bench_by_id = index_by_id(bench_rows, "id")
    mark_by_id = index_by_id(mark_rows, "id")

    pool = eligible_candidates(answers, bench_by_id, mark_by_id)
    sample = select_sample(pool, sample_size, seed)

    scores_map = _load_scores_map(scores_path)

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    review_csv = out_dir / "teacher_review.csv"
    key_json = out_dir / "validation_key.json"
    summary_json = out_dir / "sample_summary.json"
    html_path = out_dir / "teacher_review.html"

    if not force and (review_csv.exists() or key_json.exists() or html_path.exists()):
        raise FileExistsError(f"output already exists in {out_dir}; use --force to overwrite")

    review_rows: List[Dict[str, Any]] = []
    key_rows: List[Dict[str, Any]] = []

    EXPECTED_PROMPT = "auto_marker_v3"

    for idx, cand in enumerate(sample, start=1):
        review_id = f"R{idx:03d}"
        score_row = scores_map.get(cand["question_id"], {})
        answer_row = answer_by_id.get(str(cand["question_id"]), {})
        identity = {
            "evaluated_model_id": score_row.get("evaluated_model_id"),
            "answer_model_id": cand.get("model_id"),
            "answer_run_id": _answer_run_id(answer_row),
            "judge_model_id": score_row.get("judge_model_id"),
            "judge_prompt_version": score_row.get("judge_prompt_version"),
        }
        identity_ok = (
            identity["evaluated_model_id"] is not None
            and identity["evaluated_model_id"] == identity["answer_model_id"]
            and identity["judge_prompt_version"] == EXPECTED_PROMPT
        )
        review_rows.append({
            "review_id": review_id,
            "question_id": cand["question_id"],
            "subject": cand["subject"],
            "year": cand["year"],
            "question_type": cand["type"],
            "max_marks": cand["max_marks"],
            "question": cand["question"],
            "candidate_answer": cand["answer"],
            "marking_scheme": cand["marking_scheme_text"],
            "teacher_marks": "",
            "teacher_comments": "",
            "marking_scheme_issues": "",
        })
        key_rows.append({
            "review_id": review_id,
            "question_id": cand["question_id"],
            "subject": cand["subject"],
            "type": cand["type"],
            "year": cand["year"],
            "max_marks": cand["max_marks"],
            "auto_marker_awarded_marks": score_row.get("awarded_marks"),
            "auto_marker_review_status": score_row.get("review_status"),
            "auto_marker_scoring_method": score_row.get("scoring_method"),
            "score_identity": identity,
            "score_identity_ok": identity_ok,
        })

    with open(review_csv, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=REVIEW_COLUMNS, quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        for r in review_rows:
            writer.writerow(r)

    key_json.write_text(json.dumps(key_rows, indent=2, ensure_ascii=False), encoding="utf-8")

    # coverage limitations
    all_subjects = sorted(set(x["subject"] for x in pool))
    all_types = sorted(set(x["type"] for x in pool))
    all_years = sorted(set(x["year"] for x in pool))
    all_marks = sorted(set(x["max_marks"] for x in pool))
    sample_subjects = set(x["subject"] for x in sample)
    sample_types = set(x["type"] for x in sample)
    sample_years = set(x["year"] for x in sample)
    sample_marks = set(x["max_marks"] for x in sample)
    limitations = []
    if sample_subjects != set(all_subjects):
        limitations.append("Not all subjects covered: missing " + ", ".join(sorted(set(all_subjects) - sample_subjects)))
    if sample_types != set(all_types):
        limitations.append("Not all question types covered: missing " + ", ".join(sorted(set(all_types) - sample_types)))
    if sample_years != set(all_years):
        limitations.append("Not all years covered: missing " + ", ".join(str(y) for y in sorted(set(all_years) - sample_years)))
    if sample_marks != set(all_marks):
        limitations.append("Not all mark values covered: missing " + ", ".join(str(m) for m in sorted(set(all_marks) - sample_marks)))
    if len(sample) < sample_size:
        limitations.append(f"Only {len(sample)} of {sample_size} requested answers were available.")

    input_hashes = {
        "benchmark": _sha256_file(benchmark_path),
        "marking_schemes": _sha256_file(marking_path),
        "answers": _sha256_file(answers_path),
    }
    if scores_path and Path(scores_path).exists():
        input_hashes["scores"] = _sha256_file(Path(scores_path))

    summary = {
        "sample_size_requested": sample_size,
        "sample_size_actual": len(sample),
        "seed": seed,
        "eligible_pool_size": len(pool),
        "sample_question_ids": [x["question_id"] for x in sample],
        "input_hashes": input_hashes,
        "by_subject": _count_by(sample, "subject"),
        "by_type": _count_by(sample, "type"),
        "by_year": _count_by(sample, "year"),
        "by_marks": _count_by(sample, "max_marks"),
        "coverage_limitations": limitations,
        "passed_validation_possible": len(sample) >= MIN_GRADED_FOR_PASS,
    }
    summary_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    # HTML review document (interactive, offline)
    _write_review_html(html_path, review_rows)

    return {
        "review_csv": review_csv,
        "validation_key": key_json,
        "summary": summary_json,
        "review_html": html_path,
    }


def _write_review_html(path: Path, review_rows: List[Dict[str, Any]]) -> None:
    data = []
    for r in review_rows:
        data.append({
            "review_id": r["review_id"],
            "question_id": r["question_id"],
            "subject": r["subject"],
            "year": r["year"],
            "question_type": r["question_type"],
            "max_marks": r["max_marks"],
            "question": r["question"],
            "candidate_answer": r["candidate_answer"],
            "marking_scheme": r["marking_scheme"],
        })
    data_json = json.dumps(data, ensure_ascii=True).replace("<", "\u003c")

    html_template = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CBSE-Bench Teacher Review</title>
<style>
body { font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; margin: 0; background:#f6f7f9; color:#1f2937; }
.container { max-width: 900px; margin: 0 auto; padding: 20px; }
.card { background:#fff; border-radius:12px; box-shadow:0 2px 8px rgba(0,0,0,.08); padding:20px; margin-bottom:16px; }
h1 { font-size:22px; margin:0 0 8px; }
h2 { font-size:18px; margin:12px 0 6px; }
h3 { font-size:15px; margin:10px 0 4px; color:#374151; }
.meta { color:#6b7280; font-size:14px; margin-bottom:8px; }
.section { margin-bottom:12px; }
.pre { white-space: pre-wrap; background:#f3f4f6; padding:12px; border-radius:8px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size:13px; }
.rendered { font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; font-size:15px; line-height:1.6; color:#1f2937; }
.rendered h1,.rendered h2,.rendered h3 { margin:10px 0 6px; }
.rendered p { margin:6px 0; }
.rendered ul,.rendered ol { margin:6px 0 6px 20px; }
.rendered table { border-collapse:collapse; margin:8px 0; }
.rendered th,.rendered td { border:1px solid #d1d5db; padding:6px 10px; }
button { padding:8px 14px; border:0; border-radius:8px; background:#2563eb; color:#fff; cursor:pointer; margin-right:8px; }
button.secondary { background:#6b7280; }
button:disabled { opacity:.5; cursor:not-allowed; }
input, textarea { width:100%; padding:8px; border:1px solid #d1d5db; border-radius:8px; font-size:14px; box-sizing:border-box; }
input.invalid { border:2px solid #dc2626 !important; background:#fef2f2; }
.popup-overlay { position:fixed; inset:0; background:rgba(0,0,0,.45); display:none; align-items:center; justify-content:center; z-index:9999; }
.popup-box { background:#fff; border-radius:12px; padding:20px; max-width:420px; box-shadow:0 10px 30px rgba(0,0,0,.25); }
.popup-box p { margin:0 0 12px; font-size:15px; color:#1f2937; }
textarea { min-height:80px; resize:vertical; }
.progress { font-weight:600; margin-bottom:12px; }
.error { color:#dc2626; font-size:13px; margin-top:4px; }
.row { display:flex; gap:8px; align-items:center; }
</style>
<link rel="stylesheet" href="../assets/vendor/katex/0.19.1/katex.min.css">
</head>
<body>
<div class="container">
  <h1>CBSE-Bench Teacher Review</h1>
  <p class="meta">Offline review. One question at a time. Progress is saved in this browser.</p>
  <div class="progress" id="progress"></div>
  <div class="card" id="content"></div>
  <div class="row">
    <button id="prevBtn" class="secondary">Previous</button>
    <button id="nextBtn">Next</button>
    <button id="exportBtn" class="secondary">Export CSV</button>
  </div>
  <div class="error" id="fatal"></div>
</div>
<div class="popup-overlay" id="popupOverlay">
  <div class="popup-box">
    <p id="popupMessage"></p>
    <button id="popupClose">OK</button>
  </div>
</div>
<script src="../assets/vendor/dompurify/3.5.1/purify.min.js"></script>
<script src="../assets/vendor/marked/18.4.0/marked.umd.js"></script>
<script src="../assets/vendor/katex/0.19.1/katex.min.js"></script>
<script src="../assets/vendor/katex/0.19.1/auto-render.min.js"></script>
<script>
const DATA = __DATA__;
const STORAGE_KEY = "cbse_teacher_review_progress_v1";
let idx = 0;
let state = {};
try { state = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}") || {}; }
catch (e) { state = {}; }


function formatMarkingScheme(text){
  return String(text===null||text===undefined?"":text).split(/\n/).map(function(line){
    const t = line.trim();
    if (t.charAt(0) === "{" && t.charAt(t.length-1) === "}") {
      try {
        const o = JSON.parse(t);
        const bits = [];
        if (o.select_n !== null && o.select_n !== undefined && o.of !== null && o.of !== undefined) {
          bits.push("Complete " + o.select_n + " of " + o.of + " tasks.");
        }
        if (o.part !== null && o.part !== undefined && o.part !== "") {
          let partText = "Part " + o.part;
          if (o.cap !== null && o.cap !== undefined) {
            partText += ": maximum " + o.cap + " mark" + (o.cap === 1 ? "" : "s");
          }
          if (o.any_n !== null && o.any_n !== undefined) {
            partText += " (any " + o.any_n + ")";
          }
          if (o.choice !== null && o.choice !== undefined && o.choice !== "") {
            partText += " (branch " + o.choice + ")";
          }
          if (o.kind !== null && o.kind !== undefined && o.kind !== "") {
            partText += " (" + o.kind + ")";
          }
          bits.push(partText + ".");
        } else {
          if (o.cap !== null && o.cap !== undefined) bits.push("Maximum " + o.cap + " mark" + (o.cap === 1 ? "" : "s") + ".");
          if (o.any_n !== null && o.any_n !== undefined) bits.push("Any " + o.any_n + ".");
          if (o.choice !== null && o.choice !== undefined && o.choice !== "") bits.push("Branch " + o.choice + ".");
          if (o.kind !== null && o.kind !== undefined && o.kind !== "") bits.push("Kind " + o.kind + ".");
        }
        return bits.length ? bits.join(" ") : line;
      } catch (e) {
        return line;
      }
    }
    if (/Marking rules \(caps\/any_n\/select_n\):/i.test(t)) return "Marking rules:";
    return line;
  }).join("\n");
}

function esc(s){ return String(s===null||s===undefined?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;"); }

function protectMath(text){
  const blocks = [];
  let out = String(text||"");
  out = out.replace(/\$\$([\s\S]+?)\$\$/g, function(_, expr){
    const id = blocks.length;
    blocks.push({type:"block", expr:expr});
    return "[[MATHBLOCK"+id+"]]";
  });
  const inlineRegex = new RegExp("\\$([^$\\n]+?)\\$", "g");
  out = out.replace(inlineRegex, function(_, expr){
    const id = blocks.length;
    blocks.push({type:"inline", expr:expr});
    return "[[MATHINLINE"+id+"]]";
  });
  return {text: out, blocks: blocks};
}

function renderContent(text){
  try {
    const mathProtected = protectMath(text);
    let html = (typeof marked !== "undefined" && marked.parse) ? marked.parse(mathProtected.text, {gfm:true, breaks:true}) : esc(mathProtected.text);
    mathProtected.blocks.forEach(function(b, i){
      const token = b.type === "block" ? "[[MATHBLOCK"+i+"]]" : "[[MATHINLINE"+i+"]]";
      let rendered = "";
      try {
        rendered = katex.renderToString(String(b.expr||"").trim(), {throwOnError:false, trust:false, strict:"warn", displayMode: b.type==="block", output:"html"});
      } catch (e) {
        rendered = "<code>" + esc(b.expr) + "</code>";
      }
      html = html.split(token).join(rendered);
    });
    if (typeof DOMPurify !== "undefined") {
      html = DOMPurify.sanitize(html, {USE_PROFILES: {html: true}});
    }
    return html;
  } catch (e) {
    return "<pre>" + esc(text) + "</pre>";
  }
}

function showPopup(msg){
  const overlay = document.getElementById("popupOverlay");
  const message = document.getElementById("popupMessage");
  if (message) message.textContent = msg;
  if (overlay) overlay.style.display = "flex";
}

function hidePopup(){
  const overlay = document.getElementById("popupOverlay");
  if (overlay) overlay.style.display = "none";
}

function isValidMarksString(v, max){
  if (v === "") return true;
  if (!/^-?\d*\.?\d+$/.test(v)) return false;
  const n = Number(v);
  if (!isFinite(n)) return false;
  if (n < 0 || n > max) return false;
  return true;
}

function saveState(){
  try {
    const item = DATA[idx];
    if (!item) return;
    const input = document.getElementById("marks");
    const v = input ? input.value.trim() : "";
    const valid = isValidMarksString(v, Number(item.max_marks));
    const marksToSave = valid ? v : "";
    state[item.review_id] = {
      marks: marksToSave,
      comments: document.getElementById("comments").value,
      issues: document.getElementById("issues").value,
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch (e) { }
}

function validateMarks(showPopupFlag){
  const item = DATA[idx];
  const input = document.getElementById("marks");
  const err = document.getElementById("markError");
  if (!item || !input) return true;
  const max = Number(item.max_marks);
  const v = input.value.trim();
  input.classList.remove("invalid");
  if (err) err.textContent = "";
  if (v === "") return true;
  if (!isValidMarksString(v, max)) {
    input.classList.add("invalid");
    const msg = "Invalid marks! Please enter a value between 0 and " + item.max_marks + ".";
    if (err) err.textContent = msg;
    if (showPopupFlag) showPopup(msg);
    return false;
  }
  return true;
}

function render(){
  try {
    const item = DATA[idx];
    if (!item) throw new Error("No question data");
    const saved = (state && state[item.review_id]) ? state[item.review_id] : {};
    const total = DATA.length;
    const completed = DATA.filter(d => { const ss = state[d.review_id]; if (!ss || ss.marks === "" || ss.marks === undefined || ss.marks === null) return false; return isValidMarksString(String(ss.marks), Number(d.max_marks)); }).length;
    document.getElementById("progress").textContent = "Question " + (idx+1) + " of " + total + " | Completed: " + completed + "/" + total;
    const c = document.getElementById("content");
    c.innerHTML = `
      <div class="meta">Review ID: ${esc(item.review_id)} | Question ID: ${esc(item.question_id)} | Subject: ${esc(item.subject)} | Year: ${esc(item.year)} | Type: ${esc(item.question_type)}</div>
      <div class="section"><h2>Maximum marks: ${esc(item.max_marks)}</h2></div>
      <div class="section"><h3>Question</h3><div class="rendered">${renderContent(item.question)}</div></div>
      <div class="section"><h3>Candidate answer</h3><div class="rendered">${renderContent(item.candidate_answer)}</div></div>
      <div class="section"><h3>Official marking scheme</h3><div class="rendered">${renderContent(formatMarkingScheme(item.marking_scheme))}</div></div>
      <div class="section"><h3>Teacher-awarded marks (max ${esc(item.max_marks)})</h3>
        <input type="number" step="0.5" min="0" max="${esc(item.max_marks)}" id="marks" value="${esc(saved.marks||"")}">
        <div class="error" id="markError"></div>
      </div>
      <div class="section"><h3>Comments</h3><textarea id="comments">${esc(saved.comments||"")}</textarea></div>
      <div class="section"><h3>Marking-scheme issues</h3><textarea id="issues">${esc(saved.issues||"")}</textarea></div>
    `;
    document.getElementById("prevBtn").disabled = idx === 0;
    document.getElementById("nextBtn").disabled = idx === DATA.length-1;
    const marksInput = document.getElementById("marks");
    marksInput.addEventListener("input", function(){ validateMarks(false); });
    marksInput.addEventListener("blur", function(){ validateMarks(false); });
    marksInput.addEventListener("change", function(){ validateMarks(true); });
    document.getElementById("comments").addEventListener("input", saveState);
    document.getElementById("issues").addEventListener("input", saveState);
    validateMarks(false);
  } catch (e) {
    const fatal = document.getElementById("fatal");
    if (fatal) fatal.textContent = "Rendering error: " + e.message;
    const c = document.getElementById("content");
    if (c) c.textContent = "Unable to render this question. Please check the HTML file.";
  }
}

document.getElementById("prevBtn").addEventListener("click", function(){ if (!validateMarks(true)) return; saveState(); if(idx>0){ idx--; render(); } });
document.getElementById("nextBtn").addEventListener("click", function(){ if (!validateMarks(true)) return; saveState(); if(idx<DATA.length-1){ idx++; render(); } });

document.getElementById("exportBtn").addEventListener("click", function(){
  if (!validateMarks(true)) return;
  saveState();
  const hasInvalid = DATA.some(function(d){
    const ss = state[d.review_id];
    if (!ss || ss.marks === "" || ss.marks === undefined || ss.marks === null) return false;
    return !isValidMarksString(String(ss.marks), Number(d.max_marks));
  });
  if (hasInvalid) { showPopup("Invalid marks remain. Please correct them before exporting."); return; }
  const lines = ["review_id,question_id,subject,year,question_type,max_marks,teacher_marks,teacher_comments,marking_scheme_issues"];
  for (const d of DATA) {
    const s = state[d.review_id] || {};
    const marks = (s.marks === undefined || s.marks === null) ? "" : s.marks;
    const comments = (s.comments||"").replace(/"/g, '""');
    const issues = (s.issues||"").replace(/"/g, '""');
    const q = String.fromCharCode(34);
    lines.push(d.review_id + "," + d.question_id + "," + d.subject + "," + d.year + "," + d.question_type + "," + d.max_marks + "," + q + marks + q + "," + q + comments + q + "," + q + issues + q);
  }
  const blob = new Blob([lines.join("\n")], {type:"text/csv"});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = "teacher_marks_export.csv"; a.click();
  URL.revokeObjectURL(url);
});

setInterval(function(){
  const marksEl = document.getElementById("marks");
  if (marksEl) {
    validateMarks(false);
    saveState();
  }
}, 1000);

document.getElementById("popupClose").addEventListener("click", hidePopup);

render();
</script>
</body></html>
'''

    html = html_template.replace("__DATA__", data_json)
    path.write_text(html, encoding="utf-8")


def _count_by(items: List[Dict[str, Any]], field: str) -> Dict[str, int]:
    out: Dict[str, int] = defaultdict(int)
    for it in items:
        out[str(it.get(field))] += 1
    return dict(sorted(out.items()))


def import_teacher_marks(
    csv_path: Path,
    max_marks_by_id: Optional[Dict[str, float]] = None,
    valid_question_ids: Optional[set] = None,
    valid_review_ids: Optional[set] = None,
    expected_review_id_by_question: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    max_marks_by_id = max_marks_by_id or {}
    valid_question_ids = valid_question_ids or None
    valid_review_ids = valid_review_ids or None
    expected_review_id_by_question = expected_review_id_by_question or {}
    with open(csv_path, encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None or "question_id" not in reader.fieldnames:
            raise ValueError("CSV must contain a 'question_id' column")
        if "teacher_marks" not in reader.fieldnames:
            raise ValueError("CSV must contain a 'teacher_marks' column")
        rows = list(reader)

    # duplicate detection
    qids = [ (r.get("question_id") or "").strip() for r in rows if (r.get("question_id") or "").strip() ]
    if len(qids) != len(set(qids)):
        raise ValueError("duplicate question_id in imported teacher marks")
    if "review_id" in (reader.fieldnames or []):
        rids = [ (r.get("review_id") or "").strip() for r in rows if (r.get("review_id") or "").strip() ]
        if len(rids) != len(set(rids)):
            raise ValueError("duplicate review_id in imported teacher marks")

    out: List[Dict[str, Any]] = []
    errors: List[str] = []
    for r in rows:
        qid = (r.get("question_id") or "").strip()
        if not qid:
            continue
        if valid_question_ids is not None and qid not in valid_question_ids:
            errors.append(f"{qid}: unknown question_id")
            continue
        rid = (r.get("review_id") or "").strip()
        if valid_review_ids is not None and rid and rid not in valid_review_ids:
            errors.append(f"{qid}: unknown review_id {rid}")
            continue
        if expected_review_id_by_question and qid in expected_review_id_by_question:
            exp = expected_review_id_by_question[qid]
            if rid and exp and rid != exp:
                errors.append(f"{qid}: review_id {rid} does not match expected {exp}")
                continue
        raw = (r.get("teacher_marks") or "").strip()
        if raw == "":
            out.append({
                "question_id": qid,
                "review_id": r.get("review_id", ""),
                "teacher_marks": None,
                "teacher_comments": r.get("teacher_comments", "") or "",
                "marking_scheme_issues": r.get("marking_scheme_issues", "") or "",
            })
            continue
        try:
            mark = float(raw)
        except ValueError:
            errors.append(f"{qid}: teacher_marks is not a number: {raw!r}")
            continue
        if math.isnan(mark) or math.isinf(mark):
            errors.append(f"{qid}: teacher_marks is not finite")
            continue
        maxm = None
        if qid in max_marks_by_id:
            maxm = max_marks_by_id[qid]
        elif r.get("max_marks"):
            try:
                maxm = float(r["max_marks"])
            except ValueError:
                maxm = None
        if maxm is None:
            errors.append(f"{qid}: max_marks unknown")
            continue
        if mark < 0 or mark > maxm + 1e-9:
            errors.append(f"{qid}: teacher_marks {mark} exceeds max_marks {maxm}")
            continue
        out.append({
            "question_id": qid,
            "review_id": r.get("review_id", ""),
            "teacher_marks": mark,
            "teacher_comments": r.get("teacher_comments", "") or "",
            "marking_scheme_issues": r.get("marking_scheme_issues", "") or "",
        })
    if errors:
        raise ValueError("invalid teacher marks:\n" + "\n".join(errors))
    return out


EXCLUDED_AUTO_STATUSES = {
    "mock_answer", "failed_request", "invalid_judge_response", "judge_error",
    "manual_review", "missing_scheme", "missing_answer", "blank_answer",
}


def _auto_score_usable(kr: Dict[str, Any]) -> Tuple[bool, str]:
    """Return (usable, reason)."""
    status = str(kr.get("auto_marker_review_status") or "").lower()
    if status in EXCLUDED_AUTO_STATUSES:
        return False, status or "excluded_status"
    if kr.get("auto_marker_awarded_marks") is None:
        return False, "missing_auto_score"
    if kr.get("score_identity_ok") is False:
        return False, "identity_mismatch"
    # counts_toward_performance not stored; infer from status ok
    if status not in ("ok", ""):
        return False, status
    return True, "ok"


def build_graded_items(review_csv_path: Path, key_path: Path) -> List[Dict[str, Any]]:
    key_rows = json.loads(Path(key_path).read_text(encoding="utf-8"))
    key_by_qid = {str(r["question_id"]): r for r in key_rows}
    max_marks_by_id = {qid: float(r["max_marks"]) for qid, r in key_by_qid.items()}
    valid_qids = set(key_by_qid.keys())
    valid_rids = set(r.get("review_id") for r in key_rows if r.get("review_id"))
    expected_map = {str(r["question_id"]): r.get("review_id") for r in key_rows}

    imported = import_teacher_marks(
        review_csv_path,
        max_marks_by_id=max_marks_by_id,
        valid_question_ids=valid_qids,
        valid_review_ids=valid_rids,
        expected_review_id_by_question=expected_map,
    )

    items: List[Dict[str, Any]] = []
    for imp in imported:
        qid = imp["question_id"]
        kr = key_by_qid.get(qid, {})
        usable, reason = _auto_score_usable(kr)
        auto = kr.get("auto_marker_awarded_marks") if usable else None
        auto_val = None if auto is None else float(auto)
        items.append({
            "question_id": qid,
            "review_id": imp["review_id"],
            "subject": kr.get("subject", "unknown"),
            "type": kr.get("type", "unknown"),
            "year": kr.get("year"),
            "max_marks": float(kr.get("max_marks", 0)),
            "teacher_marks": imp["teacher_marks"],
            "auto_marks": auto_val,
            "auto_exclusion_reason": (None if usable else reason),
            "teacher_comments": imp["teacher_comments"],
            "marking_scheme_issues": imp["marking_scheme_issues"],
        })
    return items


def _group_metrics(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    graded = [x for x in items if x["teacher_marks"] is not None and x["auto_marks"] is not None]
    n = len(graded)
    if n == 0:
        return {
            "n": 0,
            "exact_agreement_pct": 0.0,
            "within_one_pct": 0.0,
            "mae": 0.0,
            "rmse": 0.0,
            "mean_auto_minus_teacher": 0.0,
        }
    exact = sum(1 for x in graded if abs(x["teacher_marks"] - x["auto_marks"]) < 1e-9)
    within = sum(1 for x in graded if abs(x["teacher_marks"] - x["auto_marks"]) <= 1.0 + 1e-9)
    diffs = [x["auto_marks"] - x["teacher_marks"] for x in graded]
    mae = sum(abs(d) for d in diffs) / n
    rmse = math.sqrt(sum(d * d for d in diffs) / n)
    mean_diff = sum(diffs) / n
    return {
        "n": n,
        "exact_agreement_pct": round(100.0 * exact / n, 2),
        "within_one_pct": round(100.0 * within / n, 2),
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "mean_auto_minus_teacher": round(mean_diff, 4),
    }


def calculate_metrics(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    graded_all = [x for x in items if x["teacher_marks"] is not None]
    n_graded = len(graded_all)
    n_total = len(items)
    n_with_auto = sum(1 for x in items if x["auto_marks"] is not None)
    exclusion_counts: Dict[str, int] = {}
    for x in items:
        r = x.get("auto_exclusion_reason")
        if r:
            exclusion_counts[r] = exclusion_counts.get(r, 0) + 1

    overall = _group_metrics(items)

    subjects = sorted(set(x.get("subject", "unknown") for x in items))
    subject_wise = {}
    for subj in subjects:
        subject_wise[subj] = _group_metrics([x for x in items if x.get("subject") == subj])

    types = sorted(set(x.get("type", "unknown") for x in items))
    type_wise = {}
    for t in types:
        type_wise[t] = _group_metrics([x for x in items if x.get("type") == t])

    # one-mark questions: exact agreement is informative, within-one is not.
    one_mark_items = [x for x in items if float(x.get("max_marks", 0)) == 1.0]
    one_mark_graded = [x for x in one_mark_items if x["teacher_marks"] is not None and x["auto_marks"] is not None]
    one_mark_exact = 0
    if one_mark_graded:
        one_mark_exact = sum(1 for x in one_mark_graded if abs(x["teacher_marks"] - x["auto_marks"]) < 1e-9)
    one_mark_report = {
        "n": len(one_mark_graded),
        "exact_agreement_pct": round(100.0 * one_mark_exact / len(one_mark_graded), 2) if one_mark_graded else 0.0,
    }

    discrepancies = []
    for x in items:
        if x["teacher_marks"] is None or x["auto_marks"] is None:
            continue
        diff = x["auto_marks"] - x["teacher_marks"]
        discrepancies.append({
            "question_id": x["question_id"],
            "review_id": x.get("review_id"),
            "subject": x.get("subject"),
            "type": x.get("type"),
            "max_marks": x.get("max_marks"),
            "teacher_marks": x["teacher_marks"],
            "auto_marks": x["auto_marks"],
            "difference_auto_minus_teacher": round(diff, 4),
            "within_one": abs(diff) <= 1.0 + 1e-9,
            "exact": abs(diff) < 1e-9,
        })
    discrepancies.sort(key=lambda d: abs(d["difference_auto_minus_teacher"]), reverse=True)

    passed = (
        n_graded >= MIN_GRADED_FOR_PASS
        and n_with_auto >= MIN_GRADED_FOR_PASS
        and overall["n"] >= MIN_GRADED_FOR_PASS
        and overall["within_one_pct"] >= TARGET_WITHIN_ONE * 100.0
    )

    return {
        "n_total_items": n_total,
        "n_graded_teacher": n_graded,
        "n_with_auto_scores": n_with_auto,
        "n_auto_excluded": sum(exclusion_counts.values()),
        "auto_exclusion_reasons": exclusion_counts,
        "n_compared": overall["n"],
        "passed": passed,
        "target_within_one_pct": TARGET_WITHIN_ONE * 100.0,
        "min_graded_required": MIN_GRADED_FOR_PASS,
        "overall": overall,
        "subject_wise": subject_wise,
        "type_wise": type_wise,
        "one_mark_questions": one_mark_report,
        "discrepancies": discrepancies,
    }


def _cmd_prepare(args: argparse.Namespace) -> int:
    paths = prepare_review(
        benchmark_path=Path(args.benchmark),
        marking_path=Path(args.marking_schemes),
        answers_path=Path(args.answers),
        out_dir=Path(args.out_dir),
        sample_size=args.sample_size,
        seed=args.seed,
        scores_path=Path(args.scores) if args.scores else None,
        force=args.force,
    )
    print("prepared review package:")
    for k, v in paths.items():
        print(f"  {k}: {v}")
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    max_marks_by_id = {}
    valid_qids = None
    valid_rids = None
    expected_map = {}
    if args.key:
        key_rows = json.loads(Path(args.key).read_text(encoding="utf-8"))
        for r in key_rows:
            max_marks_by_id[str(r["question_id"])] = float(r["max_marks"])
        valid_qids = set(str(r["question_id"]) for r in key_rows)
        valid_rids = set(r.get("review_id") for r in key_rows if r.get("review_id"))
        expected_map = {str(r["question_id"]): r.get("review_id") for r in key_rows}
    imported = import_teacher_marks(
        Path(args.csv),
        max_marks_by_id=max_marks_by_id,
        valid_question_ids=valid_qids,
        valid_review_ids=valid_rids,
        expected_review_id_by_question=expected_map,
    )
    out = Path(args.out) if args.out else None
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(imported, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {len(imported)} imported marks to {out}")
    else:
        print(json.dumps(imported, indent=2, ensure_ascii=False))
    return 0



def _cmd_metrics(args: argparse.Namespace) -> int:
    items = build_graded_items(Path(args.review_csv), Path(args.key))
    metrics = calculate_metrics(items)
    out_path = Path(args.out) if args.out else None
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(metrics, indent=2, ensure_ascii=False))
    if metrics["passed"]:
        print("VALIDATION STATUS: PASSED")
    else:
        print("VALIDATION STATUS: NOT PASSED")
    return 0


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Teacher validation module for CBSE-Bench auto-marker")
    sub = ap.add_subparsers(dest="command", required=True)

    p_prep = sub.add_parser("prepare", help="prepare a teacher review package")
    p_prep.add_argument("--benchmark", default="data/benchmark/v1/benchmark.jsonl")
    p_prep.add_argument("--marking-schemes", default="data/benchmark/v1/marking_schemes.jsonl")
    p_prep.add_argument("--answers", required=True)
    p_prep.add_argument("--scores", default=None)
    p_prep.add_argument("--out-dir", default="data/teacher_validation/review")
    p_prep.add_argument("--sample-size", type=int, default=50)
    p_prep.add_argument("--seed", type=int, default=42)
    p_prep.add_argument("--force", action="store_true")
    p_prep.set_defaults(func=_cmd_prepare)

    p_imp = sub.add_parser("import", help="import completed teacher marks from CSV")
    p_imp.add_argument("--csv", required=True)
    p_imp.add_argument("--key", default=None)
    p_imp.add_argument("--out", default=None)
    p_imp.set_defaults(func=_cmd_import)

    p_met = sub.add_parser("metrics", help="calculate validation metrics")
    p_met.add_argument("--review-csv", required=True)
    p_met.add_argument("--key", required=True)
    p_met.add_argument("--out", default=None)
    p_met.set_defaults(func=_cmd_metrics)

    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
