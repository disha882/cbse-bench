"""Additive, offline deterministic MCQ recovery for V7 manual_review objective pairs.

Read-only on all original datasets, answers, V7 ledgers, checkpoints, and billing records.
Writes only data/consolidated/mcq_deterministic_recovery_v1.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import cbse_leaderboard as cl
import ea465_objective as obj

DEFAULT_OUT_PATH = Path("data/consolidated/mcq_deterministic_recovery_v1.json")

_DISQUALIFY_TEXT = re.compile(
    r"(?i)\b(?:corrected to|actually|neither|also option|not option|not the answer|"
    r"uncertain|cannot determine|none of the options|both [a-d] and [a-d]|but wrong)\b"
)
_DISQUALIFY_TAIL = re.compile(
    r"(?i)(?:\b(?:option\s+)?\(?[a-d]\)?\s+is\s+(?:incorrect|wrong|not correct)\b|"
    r"\b(?:but|instead|however)\b|"
    r"\b[A-D]\)?\s*(?:,|and|or|/)\s*\(?[A-D]\b)"
)
_FINAL_CONCLUSION_PAT = re.compile(
    r"(?i)(?:\b(?:the\s+best\s+answer\s+is|final\s+answer\s*(?:is)?|"
    r"(?:the\s+)?correct\s+(?:option|answer|choice)\s*(?:is)?|"
    r"therefore,?\s*(?:the\s+)?(?:correct\s+)?(?:option|answer)\s*(?:is)?)"
    r"\s*[:\-]?\s*(?:option\s*)?\(?\s*([A-D])\s*\)?(?=$|[.\s,:;)])|"
    r"\banswer\s*[:\-]\s*(?:option\s*)?\(?\s*([A-D])\s*\)?(?=$|[.\s,:;)])|"
    r"\\boxed\{\s*(?:\\text\{\s*)?\(?\s*([A-D])\s*\)?)"
)
_STANDALONE_LAST_LINE_PAT = re.compile(r"^(?:option\s*)?\(?\s*([A-D])\s*\)?\.?$", re.I)
_NONE_CORRECT_PAT = re.compile(
    r"(?i)\b(?:none\s+of\s+(?:the\s+)?(?:given\s+)?options\s+(?:is|are)\s+correct|"
    r"no\s+(?:given\s+)?option\s+is\s+correct)\b"
)


def extract_final_mcq_option(answer: str) -> str | None:
    """Conservatively extract a single unambiguous final MCQ option A-D (or NONE_CORRECT) from the conclusion."""
    text = (answer or "").replace("*", "").strip()
    if not text or _DISQUALIFY_TEXT.search(text):
        return None
    if re.search(r"(?i)\b(?:both\s+)?\(?A\)?\s+and\s+\(?R\)?\s+are\s+true\b", text):
        # Allow if an explicit final option letter is still given in tail, otherwise handled by prose matcher
        pass

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    tail = "\n".join(lines[-4:]) if lines else text[-350:]
    if _DISQUALIFY_TAIL.search(tail):
        return None

    if _NONE_CORRECT_PAT.search(tail):
        return "NONE_CORRECT"

    hits = {(m.group(1) or m.group(2) or m.group(3)).upper() for m in _FINAL_CONCLUSION_PAT.finditer(tail)}
    if not hits and lines:
        m_last = _STANDALONE_LAST_LINE_PAT.match(lines[-1])
        if m_last:
            hits = {m_last.group(1).upper()}
    if len(hits) != 1:
        return None
    return hits.pop()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_mcq_recovery(root: Path = Path(".")) -> dict:
    root = Path(root)
    scheme_path = root / "data" / "benchmark" / "v7_full2000" / "marking_schemes.jsonl"
    scheme_map: dict[str, dict] = {}
    if scheme_path.is_file():
        for line in scheme_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            s = json.loads(line)
            qid = s.get("id") or s.get("question_id")
            if qid:
                scheme_map[qid] = s

    reg_path = root / "data" / "project_tracking" / "model_registry.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8")) if reg_path.is_file() else {"models": []}
    ans_by_model: dict[str, dict[str, str]] = {}
    for m in reg.get("models", []):
        ap = m.get("answers_path")
        idx: dict[str, str] = {}
        if ap:
            p = root / ap.replace("\\", "/")
            if p.is_file():
                for line in p.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    qid = r.get("question_id")
                    if qid:
                        txt = r.get("answer_text") or r.get("response") or r.get("answer") or ""
                        if txt.strip():
                            idx[qid] = txt
        for rec_sub in ("20261221_v1", "20261226_vercel", "20261226_vercel_low", "20261226_vercel_4k"):
            for sp_sub in ("main", "heldout"):
                rp = root / "data" / "runs" / "ea465_v7_candidate_recovery" / rec_sub / m["key"] / sp_sub / "answers.jsonl"
                if rp.is_file():
                    for line in rp.read_text(encoding="utf-8").splitlines():
                        if not line.strip():
                            continue
                        r = json.loads(line)
                        if r.get("status") == "success" and r.get("question_id"):
                            txt = r.get("answer_text") or r.get("response") or r.get("answer") or ""
                            if txt.strip() and r["question_id"] not in idx:
                                idx[r["question_id"]] = txt
        ans_by_model[m["key"]] = idx

    exclusions = set(cl._load_comparison_exclusions(root).keys())

    def _scan_split(split_name: str, ledger_path: Path, is_heldout: bool) -> dict:
        items: list[dict] = []
        stats = Counter()
        by_model = Counter()
        if not ledger_path.is_file():
            return {"recovered_count": 0, "by_model": {}, "stats": {}, "recovered_items": []}
        rows, _ = cl._read_jsonl(ledger_path)
        for r in rows:
            if r.get("status") not in ("manual_review", "missing_candidate"):
                continue
            model = r.get("model")
            qid = r.get("question_id")
            if not model or not qid:
                continue
            if is_heldout != str(qid).startswith("2026-"):
                stats["wrong_split_skipped"] += 1
                continue
            if qid in exclusions:
                stats["excluded_defective_skipped"] += 1
                continue
            sc = scheme_map.get(qid, {})
            if not obj.objective(sc, sc):
                continue
            key = obj.reference(sc)
            if not key:
                stats["no_single_key"] += 1
                continue
            ans = ans_by_model.get(model, {}).get(qid, "")
            if not ans.strip():
                stats["missing_answer_text"] += 1
                continue
            if sc.get("type") == "assertion_reason":
                neg = r"(?i)not (?:logically related|the correct explanation|a correct explanation)"
                if re.search(neg, ans) and not re.search(neg, sc["marking_scheme"][0]["step"]):
                    stats["assertion_reason_guarded"] += 1
                    continue
            chosen = obj.option(ans) or extract_final_mcq_option(ans)
            if not chosen:
                stats["abstained"] += 1
                continue
            max_marks = float(sc.get("marks") or r.get("max_marks") or 1.0)
            awarded = 0.0 if chosen == "NONE_CORRECT" else (max_marks if chosen == key else 0.0)
            items.append({
                "name": f"{model}__{qid}",
                "model": model,
                "question_id": qid,
                "awarded_marks": awarded,
                "max_marks": max_marks,
                "selected_option": chosen,
                "reference_key": key,
                "answer_sha256": _sha256_text(ans),
                "evidence": f"final conclusion {chosen}, key {key}",
                "method": "deterministic_final_conclusion_v1",
            })
            by_model[model] += 1
            stats["recovered"] += 1
        return {
            "recovered_count": len(items),
            "by_model": dict(sorted(by_model.items())),
            "stats": dict(sorted(stats.items())),
            "recovered_items": items,
        }

    main_ledger = root / "data" / "results" / "ea465_v7" / cl.PIN / "main" / "ledger.jsonl"
    held_ledger = root / "data" / "results" / "ea465_v7" / cl.PIN / "heldout" / "ledger.jsonl"
    return {
        "version": "mcq_deterministic_recovery_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "main_2022_2025": _scan_split("main", main_ledger, is_heldout=False),
        "heldout_2026": _scan_split("heldout", held_ledger, is_heldout=True),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline deterministic MCQ recovery (read-only on V7 ledgers)")
    ap.add_argument("--out", default=str(DEFAULT_OUT_PATH))
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    out = build_mcq_recovery(Path("."))
    if args.write:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, indent=2), encoding="utf-8")
        print(f"Wrote {p}")
    print(json.dumps({
        "version": out["version"],
        "main_recovered": out["main_2022_2025"]["recovered_count"],
        "main_by_model": out["main_2022_2025"]["by_model"],
        "heldout_recovered": out["heldout_2026"]["recovered_count"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
