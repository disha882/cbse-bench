import json
import os
import tempfile
import unittest
from pathlib import Path

from quota_limiter import QuotaLimiter, api_key_fingerprint, DailyQuotaExhausted, _today_pacific


class QuotaLimiterProjectTests(unittest.TestCase):
    def _limits(self):
        return {"rpm": 10, "tpm": 1000, "rpd": 10, "tpd": 1000}

    def test_api_key_fingerprint_is_non_reversible(self):
        key = "super-secret-api-key"
        fp = api_key_fingerprint(key)
        self.assertIsNotNone(fp)
        self.assertEqual(len(fp), 64)
        self.assertNotEqual(fp, key)
        self.assertEqual(fp, api_key_fingerprint(key))

    def test_credential_change_does_not_reset_usage(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            q = QuotaLimiter(st, provider="gemini", project="proj", api_key="key-one")
            q.acquire("m", 5, self._limits(), api_key="key-one")
            self.assertEqual(q.snapshot("m", api_key="key-one")["requests_today"], 1)

            # Credential changes, but project and usage are preserved.
            q2 = QuotaLimiter(st, provider="gemini", project="proj", api_key="key-two")
            q2.acquire("m", 5, self._limits(), api_key="key-two")
            snap = q2.snapshot("m", api_key="key-two")
            self.assertEqual(snap["requests_today"], 2)

            stored = st.read_text(encoding="utf-8")
            self.assertNotIn("key-one", stored)
            self.assertNotIn("key-two", stored)

    def test_shared_project_quota_across_keys(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            limits = self._limits()
            q = QuotaLimiter(st, provider="gemini", project="shared", api_key="a")
            q.acquire("m", 5, limits, api_key="a")
            q.acquire("m", 5, limits, api_key="b")
            snap = QuotaLimiter(st, provider="gemini", project="shared").snapshot("m")
            self.assertEqual(snap["requests_today"], 2)

    def test_separate_projects_are_independent(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            limits = self._limits()
            QuotaLimiter(st, provider="gemini", project="p1").acquire("m", 5, limits, api_key="k1")
            QuotaLimiter(st, provider="gemini", project="p2").acquire("m", 5, limits, api_key="k2")
            s1 = QuotaLimiter(st, provider="gemini", project="p1").snapshot("m")
            s2 = QuotaLimiter(st, provider="gemini", project="p2").snapshot("m")
            self.assertEqual(s1["requests_today"], 1)
            self.assertEqual(s2["requests_today"], 1)

    def test_separate_providers_are_independent(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            limits = self._limits()
            QuotaLimiter(st, provider="gemini", project="p").acquire("m", 5, limits)
            QuotaLimiter(st, provider="openai", project="p").acquire("m", 5, limits)
            g = QuotaLimiter(st, provider="gemini", project="p").snapshot("m")
            o = QuotaLimiter(st, provider="openai", project="p").snapshot("m")
            self.assertEqual(g["requests_today"], 1)
            self.assertEqual(o["requests_today"], 1)

    def test_migration_preserves_legacy_usage(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            legacy = {
                "date": _today_pacific(),
                "models": {
                    "m": {
                        "requests_today": 7,
                        "tokens_today": 70,
                        "minute_start": 0.0,
                        "requests_this_minute": 1,
                        "tokens_this_minute": 10,
                        "daily_exhausted": True,
                    }
                },
            }
            st.write_text(json.dumps(legacy), encoding="utf-8")
            q = QuotaLimiter(st)
            snap = q.snapshot("m")
            self.assertEqual(snap["requests_today"], 7)
            self.assertEqual(snap["tokens_today"], 70)
            self.assertTrue(snap["daily_exhausted"])
            # migrated state exposes project-aware containers
            raw = json.loads(st.read_text(encoding="utf-8"))
            self.assertIn("scopes", raw)

    def test_daily_reset_clears_usage(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            legacy = {
                "date": "2000-01-01",
                "models": {
                    "m": {
                        "requests_today": 7,
                        "tokens_today": 70,
                        "minute_start": 0.0,
                        "requests_this_minute": 1,
                        "tokens_this_minute": 10,
                        "daily_exhausted": True,
                    }
                },
            }
            st.write_text(json.dumps(legacy), encoding="utf-8")
            q = QuotaLimiter(st)
            snap = q.snapshot("m")
            self.assertEqual(snap["requests_today"], 0)
            self.assertEqual(snap["tokens_today"], 0)
            self.assertFalse(snap["daily_exhausted"])

    def test_exhausted_quota_preserved_across_instances(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            limits = {"rpm": 10, "tpm": 100, "rpd": 1, "tpd": 1000}
            q = QuotaLimiter(st, provider="gemini", project="proj")
            q.acquire("m", 5, limits)
            q2 = QuotaLimiter(st, provider="gemini", project="proj")
            with self.assertRaises(DailyQuotaExhausted):
                q2.acquire("m", 5, limits)
            q3 = QuotaLimiter(st, provider="gemini", project="proj")
            self.assertTrue(q3.is_daily_exhausted("m"))


def _concurrent_worker(state_path, count):
    from quota_limiter import QuotaLimiter
    from pathlib import Path
    q = QuotaLimiter(Path(state_path), provider="groq", project="shared")
    limits = {"rpm": 1000, "tpm": 1000000, "rpd": 1000, "tpd": 1000000}
    for _ in range(count):
        q.acquire("openai/gpt-oss-120b", 10, limits)


class QuotaLimiterConcurrencyTests(unittest.TestCase):
    def test_concurrent_processes_no_lost_updates(self):
        import multiprocessing
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            # seed file
            QuotaLimiter(st, provider="groq", project="shared")
            n = 20
            p1 = multiprocessing.Process(target=_concurrent_worker, args=(str(st), n))
            p2 = multiprocessing.Process(target=_concurrent_worker, args=(str(st), n))
            p1.start(); p2.start()
            p1.join(); p2.join()
            self.assertEqual(p1.exitcode, 0)
            self.assertEqual(p2.exitcode, 0)
            q = QuotaLimiter(st, provider="groq", project="shared")
            snap = q.snapshot("openai/gpt-oss-120b")
            self.assertEqual(snap["requests_today"], 2 * n)
            self.assertEqual(snap["tokens_today"], 2 * n * 10)
            session = json.loads((Path(td) / "session_usage.json").read_text(encoding="utf-8"))
            self.assertEqual(session["aggregate"]["requests"], 2 * n)
            self.assertEqual(session["aggregate"]["tokens"], 2 * n * 10)

    def test_interrupted_write_does_not_corrupt_state(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            q = QuotaLimiter(st, provider="gemini", project="p")
            q.acquire("m", 5, self._limits() if hasattr(self, "_limits") else {"rpm": 10, "tpm": 1000, "rpd": 10, "tpd": 1000})
            original = st.read_text(encoding="utf-8")
            from quota_limiter import _atomic_write
            import quota_limiter as ql
            orig_replace = os.replace if False else None
            import os as _os
            original_replace = _os.replace
            def boom(src, dst):
                raise KeyboardInterrupt("interrupted")
            # monkeypatch os.replace
            ql.os.replace = boom
            try:
                with self.assertRaises(KeyboardInterrupt):
                    _atomic_write(st, {"date": "2020-01-01", "scopes": {}})
            finally:
                # restore
                ql.os.replace = original_replace
            # original file intact
            self.assertEqual(st.read_text(encoding="utf-8"), original)
            # no leftover tmp files
            tmps = [p for p in Path(td).iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(tmps, [])

    def _limits(self):
        return {"rpm": 10, "tpm": 1000, "rpd": 10, "tpd": 1000}


if __name__ == "__main__":
    unittest.main(verbosity=2)


class OpenRouterSharedQuotaTests(unittest.TestCase):
    def test_shared_openrouter_quota_across_models(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            limits = {"rpm": 10, "tpm": 1000, "rpd": 2, "tpd": 1000}
            q = QuotaLimiter(st, provider="openrouter", project="shared")
            q.acquire("nvidia/nemotron-3.5-lightning:free", 5, limits)
            q.acquire("meta/muse-ember-1.1:free", 5, limits)
            snap = QuotaLimiter(st, provider="openrouter", project="shared").snapshot("nvidia/nemotron-3.5-lightning:free")
            self.assertEqual(snap["requests_today"], 2)
            # Third request should be blocked by the shared daily cap.
            with self.assertRaises(DailyQuotaExhausted):
                QuotaLimiter(st, provider="openrouter", project="shared").acquire("nvidia/nemotron-3.5-lightning:free", 5, limits)


class StaleDailyExhaustedTests(unittest.TestCase):
    def test_stale_local_daily_exhausted_cleared_when_below_limit(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            # Seed a stale exhausted flag with low usage.
            from quota_limiter import QuotaLimiter
            q = QuotaLimiter(st, provider="nvidia", project="default")
            q.mark_daily_exhausted("m")
            # Now acquire with a much higher rpd; should succeed and clear flag.
            q2 = QuotaLimiter(st, provider="nvidia", project="default")
            q2.acquire("m", 5, {"rpm": 40, "tpm": 20000, "rpd": 10000, "tpd": None})
            snap = q2.snapshot("m")
            self.assertFalse(snap["daily_exhausted"])
            self.assertEqual(snap["requests_today"], 1)

    def test_provider_daily_exhausted_not_cleared_by_local_logic(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            from quota_limiter import QuotaLimiter, DailyQuotaExhausted
            q = QuotaLimiter(st, provider="nvidia", project="default")
            q.mark_provider_daily_exhausted("m")
            q2 = QuotaLimiter(st, provider="nvidia", project="default")
            from quota_limiter import CachedProviderQuotaExhausted
            with self.assertRaises(CachedProviderQuotaExhausted):
                q2.acquire("m", 5, {"rpm": 40, "tpm": 20000, "rpd": 10000, "tpd": None})


class AdditionalQuotaScopeTests(unittest.TestCase):
    def test_same_account_multiple_keys_share_quota(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            limits = {"rpm": 10, "tpm": 1000, "rpd": 10, "tpd": 1000}
            q1 = QuotaLimiter(st, provider="nvidia", project="p", api_key="key-one", account="acct")
            q1.acquire("m", 5, limits, api_key="key-one")
            q2 = QuotaLimiter(st, provider="nvidia", project="p", api_key="key-two", account="acct")
            q2.acquire("m", 5, limits, api_key="key-two")
            snap = QuotaLimiter(st, provider="nvidia", project="p", account="acct").snapshot("m")
            self.assertEqual(snap["requests_today"], 2)

    def test_unknown_account_uses_shared_scope(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            limits = {"rpm": 10, "tpm": 1000, "rpd": 10, "tpd": 1000}
            QuotaLimiter(st, provider="nvidia", project="p", api_key="key-one").acquire("m", 5, limits, api_key="key-one")
            QuotaLimiter(st, provider="nvidia", project="p", api_key="key-two").acquire("m", 5, limits, api_key="key-two")
            snap = QuotaLimiter(st, provider="nvidia", project="p").snapshot("m")
            self.assertEqual(snap["requests_today"], 2)

    def test_daily_token_accounting_blocks_when_tpd_exceeded(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            limits = {"rpm": 10, "tpm": 1000, "rpd": 10, "tpd": 5}
            q = QuotaLimiter(st, provider="gemini", project="p")
            q.acquire("m", 3, limits)
            with self.assertRaises(DailyQuotaExhausted):
                q.acquire("m", 3, limits)

    def test_provider_exhaustion_flag_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            q = QuotaLimiter(st, provider="gemini", project="p")
            q.mark_provider_daily_exhausted("m")
            q2 = QuotaLimiter(st, provider="gemini", project="p")
            self.assertTrue(q2.is_provider_daily_exhausted("m"))

    def test_historical_migration_preserves_usage_and_flag(self):
        with tempfile.TemporaryDirectory() as td:
            st = Path(td) / "q.json"
            from quota_limiter import _today_pacific
            legacy = {
                "date": _today_pacific(),
                "models": {
                    "m": {
                        "requests_today": 7,
                        "tokens_today": 70,
                        "minute_start": 0.0,
                        "requests_this_minute": 1,
                        "tokens_this_minute": 10,
                        "daily_exhausted": True,
                        "provider_daily_exhausted": True,
                    }
                },
            }
            st.write_text(json.dumps(legacy), encoding="utf-8")
            q = QuotaLimiter(st, provider="gemini", project="default")
            snap = q.snapshot("m")
            self.assertEqual(snap["requests_today"], 7)
            self.assertEqual(snap["tokens_today"], 70)
            self.assertTrue(snap["provider_daily_exhausted"])
