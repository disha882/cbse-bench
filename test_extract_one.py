"""Offline regression tests for the Gemini extraction pipeline.

No network, no real API key, no real PDFs from data/: every provider reply is faked and every
temporary file lives in a temp directory.

Covers:
  * session-level model cooldown (503 overload vs rate limit vs daily quota, model preference)
  * chunk-level checkpointing (atomic saves, resume, keys, duplicate-free merging)
  * partial papers never being written as complete

Run: python -m unittest test_extract_one -v
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import extract_one as eo


class _Response:
    def __init__(self, text):
        self.text = text
        self.candidates = [SimpleNamespace(finish_reason="STOP")]


class _Client:
    """Stands in for google.genai.Client and records every request."""

    def __init__(self, script):
        self.calls = []
        self._script = script
        self.models = SimpleNamespace(generate_content=self._generate)

    def _generate(self, model, contents, config):
        self.calls.append(model)
        prompt = contents[0] if isinstance(contents, list) else contents
        action = self._script(model, prompt, len(self.calls))
        if isinstance(action, BaseException):
            raise action
        return _Response(action)


def _make_pdf(path, page_texts):
    import pymupdf
    doc = pymupdf.open()
    for text in page_texts:
        page = doc.new_page()
        page.insert_text((72, 72), text or " ")
    doc.save(str(path))
    doc.close()


def _chunk_pages(prompt):
    """(first, last) page numbers a chunk prompt asks for, or None for a whole-paper prompt."""
    m = re.search(r"ONLY pages (\d+)-(\d+) of", prompt)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"ONLY page (\d+) of", prompt)
    if m:
        return int(m.group(1)), int(m.group(1))
    return None


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.td = Path(self._tmp.name)

        self._saved = (eo.COOLDOWN_FILE, eo.CHUNK_DIR, eo.MODELS, dict(eo._SHA_CACHE))
        eo.COOLDOWN_FILE = self.td / "state" / "model_cooldown.json"
        eo.CHUNK_DIR = self.td / "chunks"
        eo.MODELS = ["model-a", "model-b", "model-c"]
        eo._SHA_CACHE.clear()
        eo.reset_model_health()

        env = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
        env.start()
        self.addCleanup(env.stop)
        sleep = mock.patch.object(eo.time, "sleep", lambda seconds: None)
        sleep.start()
        self.addCleanup(sleep.stop)

    def tearDown(self):
        eo.COOLDOWN_FILE, eo.CHUNK_DIR, eo.MODELS, sha = self._saved
        eo._SHA_CACHE.clear()
        eo._SHA_CACHE.update(sha)
        eo.reset_model_health()

    # -- fixtures ---------------------------------------------------------
    def row(self, pages=6, qp_type="text", tag="one"):
        qp = self.td / f"qp_{tag}.pdf"
        ms = self.td / f"ms_{tag}.pdf"
        _make_pdf(qp, [f"question paper page {i + 1}" for i in range(pages)])
        _make_pdf(ms, ["marking scheme"])
        return {"year": "2026", "subject": "maths", "series": "9", "qp_type": qp_type,
                "qp_file": str(qp), "ms_file": str(ms), "qp_pages": str(pages)}

    def question(self, qno, text, marks=40):
        return {"qno": qno, "section": "A", "marks": marks, "type": "mcq",
                "question": text, "has_figure": False,
                "marking_scheme": [{"part": "", "choice": "", "step": "(a) x", "marks": marks}],
                "rules": [{"part": "", "choice": "", "any_n": None, "cap": marks}],
                "scheme_rule": "", "accepts_other_relevant": False, "reference_answer": "(a)"}

    def chunk_json(self, items):
        return json.dumps({"paper_max_marks": 80, "questions": [self.question(*it) for it in items]})

    def script(self, responses, calls, whole="recitation"):
        """Fake provider: a per-chunk action table keyed by (first_page, last_page)."""
        def run(model, prompt, n):
            key = _chunk_pages(prompt)
            if key is None:
                if whole == "recitation":
                    raise eo.Recitation("empty response (finish_reason RECITATION)")
                raise AssertionError("unexpected whole-paper request")
            calls.append((key, model))
            action = responses.get(key)
            if action is None:
                raise AssertionError(f"chunk {key} was requested again")
            if isinstance(action, BaseException):
                raise action
            return action
        return run

    def chunk_files(self, row):
        d = eo.chunk_dir(row)
        return sorted(d.glob("*.json")) if d.is_dir() else []


# ---------------------------------------------------------------------------
# 1. model cooldown
# ---------------------------------------------------------------------------
class ModelCooldownTests(_Base):
    def test_503_is_overload_never_daily_quota(self):
        def script(model, prompt, n):
            return RuntimeError("503 UNAVAILABLE. The model is currently overloaded.")
        client = _Client(script)
        with mock.patch.object(eo, "_new_client", return_value=client):
            with self.assertRaises(eo.ExtractError) as caught:
                eo.call_gemini(["prompt"])
        self.assertNotIsInstance(caught.exception, eo.DailyQuota)
        for model in eo.MODELS:
            rec = eo.model_cooldown(model)
            self.assertIsNotNone(rec)
            self.assertEqual(rec["kind"], "overload")
        # one round only: a resting model is not hammered again inside the same call
        self.assertEqual(len(client.calls), len(eo.MODELS))

    def test_503_context_mentioning_quota_is_still_overload(self):
        kind, _ = eo.classify_model_error(RuntimeError("503 UNAVAILABLE: quota service temporarily unavailable"))
        self.assertEqual(kind, "overload")
        kind, _ = eo.classify_model_error(RuntimeError("503 UNAVAILABLE: daily limit check is unavailable"))
        self.assertEqual(kind, "overload")

    def test_overloaded_model_is_not_retried_for_the_next_chunk(self):
        def script(model, prompt, n):
            if model == "model-a":
                return RuntimeError("503 Service Unavailable")
            return json.dumps({"questions": []})
        client = _Client(script)
        with mock.patch.object(eo, "_new_client", return_value=client):
            text, used = eo.call_gemini_ex(["prompt"])
        self.assertEqual(used, "model-b")
        self.assertEqual(text, json.dumps({"questions": []}))

        client.calls.clear()
        with mock.patch.object(eo, "_new_client", return_value=client):
            with self.assertRaises(eo.ExtractError):
                eo.call_gemini(["prompt"], only="model-a")
        self.assertEqual(client.calls, [])          # cooling down: no request at all

    def test_recent_success_is_tried_first_and_list_is_preserved(self):
        def script(model, prompt, n):
            if model == "model-a":
                return RuntimeError("503 unavailable")
            return json.dumps({"questions": []})
        client = _Client(script)
        with mock.patch.object(eo, "_new_client", return_value=client):
            eo.call_gemini(["prompt"])
        self.assertEqual(eo.model_order(["model-a", "model-b", "model-c"]),
                         ["model-b", "model-a", "model-c"])
        self.assertEqual(set(eo.model_order(["model-a", "model-b", "model-c"])), set(eo.MODELS))

    def test_rate_limit_honours_provider_retry_delay(self):
        def script(model, prompt, n):
            if model == "model-a":
                return RuntimeError("429 RESOURCE_EXHAUSTED. rate limit. {'retryDelay': '17s'}")
            return json.dumps({"questions": []})
        client = _Client(script)
        with mock.patch.object(eo, "_new_client", return_value=client):
            eo.call_gemini(["prompt"])
        rec = eo.model_cooldown("model-a")
        self.assertEqual(rec["kind"], "rate_limit")
        self.assertGreater(eo.cooldown_left("model-a"), 10)
        self.assertLessEqual(eo.cooldown_left("model-a"), 18)

    def test_daily_quota_waits_for_provider_reset(self):
        message = ("429 RESOURCE_EXHAUSTED. You exceeded your current quota. "
                   "quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier")

        def script(model, prompt, n):
            return RuntimeError(message)
        client = _Client(script)
        fixed_now = 1_700_000_000.0
        with mock.patch.object(eo, "_now", return_value=fixed_now):
            with mock.patch.object(eo, "_next_daily_reset", return_value=fixed_now + 7200):
                with mock.patch.object(eo, "_new_client", return_value=client):
                    with self.assertRaises(eo.DailyQuota):
                        eo.call_gemini(["prompt"])
                rec = eo.model_cooldown("model-a")
                self.assertEqual(rec["kind"], "daily")
                self.assertGreater(eo.cooldown_left("model-a"), 3600)
                self.assertLess(eo.cooldown_left("model-a"), 25 * 3600)

    def test_cooldown_survives_a_restart_and_is_scoped_to_the_key(self):
        eo.record_model_failure("model-a", "overload", 30, "503")
        eo._HEALTH, eo._HEALTH_LOADED = {}, False
        self.assertIsNotNone(eo.model_cooldown("model-a"))
        eo._HEALTH, eo._HEALTH_LOADED = {}, False
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "a-different-key"}):
            self.assertIsNone(eo.model_cooldown("model-a"))

    def test_missing_model_is_not_retried(self):
        kind, _ = eo.classify_model_error(RuntimeError("404 NOT_FOUND: models/gemini-x is not found"))
        self.assertEqual(kind, "missing")
        eo.record_model_failure("model-a", kind, 10, "404")
        self.assertEqual(eo.model_cooldown("model-a")["kind"], "missing")

    def test_repeated_overload_backs_off_and_success_clears_it(self):
        eo.record_model_failure("model-a", "overload", 30, "503")
        first = eo.cooldown_left("model-a")
        eo.record_model_failure("model-a", "overload", 30, "503")
        second = eo.cooldown_left("model-a")
        self.assertGreater(second, first)
        self.assertLessEqual(second, eo.COOLDOWN_MAX + 1)
        eo.record_model_success("model-a")
        self.assertIsNone(eo.model_cooldown("model-a"))


# ---------------------------------------------------------------------------
# 2. chunk checkpointing
# ---------------------------------------------------------------------------
class ChunkCheckpointTests(_Base):
    def test_every_successful_chunk_is_saved_immediately_with_provenance(self):
        row = self.row(pages=6)                     # 5 pages per chunk, 1 overlap -> (1,5), (5,6)
        calls = []
        responses = {(1, 5): self.chunk_json([("1", "first")]),
                     (5, 6): self.chunk_json([("2", "second")])}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client):
            merged = json.loads(eo.extract_chunked(row))
        self.assertEqual([q["qno"] for q in merged["questions"]], ["1", "2"])
        files = [json.loads(p.read_text(encoding="utf-8")) for p in self.chunk_files(row)]
        self.assertEqual(len(files), 2)
        rec = next(r for r in files if r["pages"] == [1, 2, 3, 4, 5])
        self.assertEqual(rec["model"], "model-a")
        self.assertEqual(rec["prompt_sha256"], eo.PROMPT_SHA)
        self.assertEqual(rec["paper"], "2026_maths_s9")

    def test_resume_after_keyboardinterrupt_does_not_repeat_chunks(self):
        row = self.row(pages=6)
        calls = []
        responses = {(1, 5): self.chunk_json([("1", "first")]),
                     (5, 6): KeyboardInterrupt()}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client):
            with self.assertRaises(KeyboardInterrupt):
                eo.extract_chunked(row)
        self.assertEqual(len(self.chunk_files(row)), 1)

        calls.clear()
        responses = {(5, 6): self.chunk_json([("2", "second")])}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client):
            merged = json.loads(eo.extract_chunked(row))
        self.assertEqual([k for k, _ in calls], [(5, 6)])
        self.assertEqual([q["qno"] for q in merged["questions"]], ["1", "2"])

    def test_quota_exhaustion_mid_paper_resumes_after_reset(self):
        row = self.row(pages=6)
        per_day = RuntimeError("429 RESOURCE_EXHAUSTED. GenerateRequestsPerDayPerProjectPerModel-FreeTier")
        calls = []
        responses = {(1, 5): self.chunk_json([("1", "first")]), (5, 6): per_day}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client):
            with self.assertRaises(eo.DailyQuota):
                eo.extract_chunked(row)
        self.assertEqual(len(self.chunk_files(row)), 1)

        eo.reset_model_health(clear_file=True)      # next day: provider quota has reset
        calls.clear()
        responses = {(5, 6): self.chunk_json([("2", "second")])}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client):
            merged = json.loads(eo.extract_chunked(row))
        self.assertEqual([k for k, _ in calls], [(5, 6)])
        self.assertEqual(sum(q["marks"] for q in merged["questions"]), 80)

    def test_merging_keeps_one_copy_of_each_question_number(self):
        row = self.row(pages=6)
        calls = []
        responses = {(1, 5): self.chunk_json([("5", "short")]),
                     (5, 6): self.chunk_json([("5", "a much longer and fuller version")])}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client):
            merged = json.loads(eo.extract_chunked(row))
        self.assertEqual(len(merged["questions"]), 1)
        self.assertEqual(merged["questions"][0]["question"], "a much longer and fuller version")

    def test_chunk_key_covers_pdfs_pages_and_prompt(self):
        row = self.row(pages=6)
        key = eo.chunk_key(row, [1, 2, 3])
        self.assertEqual(key, eo.chunk_key(row, [1, 2, 3]))
        self.assertNotEqual(key, eo.chunk_key(row, [2, 3, 4]))

        _make_pdf(Path(row["ms_file"]), ["a different marking scheme"])
        eo._SHA_CACHE.clear()
        self.assertNotEqual(key, eo.chunk_key(row, [1, 2, 3]))

        _make_pdf(Path(row["qp_file"]), ["different question paper"])
        eo._SHA_CACHE.clear()
        self.assertNotEqual(key, eo.chunk_key(row, [1, 2, 3]))

        with mock.patch.object(eo, "PROMPT_SHA", "0000000000000000"):
            self.assertNotEqual(key, eo.chunk_key(row, [1, 2, 3]))

    def test_saved_chunks_for_a_replaced_pdf_are_not_resumed(self):
        row = self.row(pages=6)
        eo.save_chunk(row, [1, 2, 3], "model-a", self.chunk_json([("1", "first")]))
        self.assertTrue(eo.chunk_cache_exists(row))
        self.assertEqual(eo.chunk_count(row), 1)

        _make_pdf(Path(row["qp_file"]), ["a replacement question paper"])
        eo._SHA_CACHE.clear()
        self.assertFalse(eo.chunk_cache_exists(row))
        self.assertEqual(eo.chunk_count(row), 0)
        self.assertEqual(eo.load_chunk(row, [1, 2, 3]), (None, None))

    def test_scanned_chunks_are_keyed_by_real_pdf_pages(self):
        row = self.row(pages=3, qp_type="scanned")
        calls = []
        responses = {(1, 2): self.chunk_json([("1", "first")]),
                     (2, 3): self.chunk_json([("2", "second")])}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client), \
                mock.patch.object(eo, "CHUNK_PAGES", 2), mock.patch.object(eo, "CHUNK_OVERLAP", 1):
            merged = json.loads(eo.extract_chunked(row))
        self.assertEqual([k for k, _ in calls], [(1, 2), (2, 3)])
        pages = sorted(rec["pages"] for rec in map(json.loads,
                                                   [p.read_text(encoding="utf-8") for p in self.chunk_files(row)]))
        self.assertEqual(pages, [[1, 2], [2, 3]])
        self.assertEqual(len(merged["questions"]), 2)


# ---------------------------------------------------------------------------
# 3. paper level: completeness, merge, marks
# ---------------------------------------------------------------------------
class PaperLevelTests(_Base):
    def out_path(self):
        return self.td / "questions" / "2026_maths_s9.json"

    def test_full_paper_is_merged_and_saved_with_the_expected_total(self):
        row = self.row(pages=6)
        out = self.out_path()
        calls = []
        responses = {(1, 5): self.chunk_json([("1", "first")]),
                     (5, 6): self.chunk_json([("2", "second")])}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client), \
                mock.patch.object(eo, "out_path", lambda r: out):
            questions, _pmax, written = eo.extract_paper(row)
        self.assertTrue(out.exists())
        self.assertEqual(written, out)
        self.assertEqual(len(questions), 2)
        self.assertEqual(sum(q["marks"] for q in questions), eo.expected_total(row["year"]))
        ids = [q["id"] for q in questions]
        self.assertEqual(len(ids), len(set(ids)))

    def test_interrupted_paper_is_not_written_and_resumes(self):
        row = self.row(pages=6)
        out = self.out_path()
        calls = []
        responses = {(1, 5): self.chunk_json([("1", "first")]),
                     (5, 6): KeyboardInterrupt()}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client), \
                mock.patch.object(eo, "out_path", lambda r: out):
            with self.assertRaises(KeyboardInterrupt):
                eo.extract_paper(row)
        self.assertFalse(out.exists())                 # a partial paper never looks complete
        self.assertEqual(len(self.chunk_files(row)), 1)

        eo.reset_model_health(clear_file=True)
        calls.clear()
        responses = {(5, 6): self.chunk_json([("2", "second")])}
        client = _Client(self.script(responses, calls))
        with mock.patch.object(eo, "_new_client", return_value=client), \
                mock.patch.object(eo, "out_path", lambda r: out):
            questions, _pmax, _written = eo.extract_paper(row)
        self.assertEqual([k for k, _ in calls], [(5, 6)])   # no whole-paper call, no chunk 1
        self.assertTrue(out.exists())
        self.assertEqual(sum(q["marks"] for q in questions), eo.expected_total(row["year"]))

    def test_duplicate_question_ids_are_dropped(self):
        raw = json.dumps({"questions": [self.question("21", "one"), self.question("21.", "two")]})
        questions, _pmax = eo.parse_and_tag(raw, {"year": "2024", "subject": "maths", "series": "1"})
        self.assertEqual(len(questions), 1)
        self.assertEqual(questions[0]["id"], "2024-maths-s1-q21")


if __name__ == "__main__":
    unittest.main(verbosity=2)
