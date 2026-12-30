import math
import time
import unittest
from datetime import datetime, timezone, timedelta

import provider_adapter as pa
import run_model as rm


class RateLimitTimestampParsingTests(unittest.TestCase):
    def test_relative_seconds(self):
        self.assertEqual(pa.parse_retry_delay(5), 5.0)
        self.assertEqual(pa.parse_retry_delay("Retry-After: 12"), 12.0)

    def test_milliseconds(self):
        self.assertAlmostEqual(pa.parse_retry_delay("retry in 750ms"), 0.75)

    def test_unix_epoch_seconds(self):
        future = time.time() + 30
        self.assertAlmostEqual(pa.parse_retry_delay(int(future)), 30.0, delta=2.0)

    def test_unix_epoch_milliseconds(self):
        future = (time.time() + 30) * 1000
        self.assertAlmostEqual(pa.parse_retry_delay(int(future)), 30.0, delta=2.0)

    def test_iso_timestamp(self):
        future = datetime.now(timezone.utc) + timedelta(seconds=45)
        val = future.isoformat()
        self.assertAlmostEqual(pa.parse_retry_delay(val), 45.0, delta=2.0)

    def test_http_date(self):
        future = datetime.now(timezone.utc) + timedelta(seconds=45)
        val = future.strftime("%a, %d %b %Y %H:%M:%S GMT")
        self.assertAlmostEqual(pa.parse_retry_delay(val), 45.0, delta=2.0)

    def test_expired_timestamp_returns_zero(self):
        past = time.time() - 100
        self.assertEqual(pa.parse_retry_delay(int(past)), 0.0)

    def test_malformed_returns_none(self):
        self.assertIsNone(pa.parse_retry_delay("not a time"))
        self.assertIsNone(pa.parse_retry_delay(None))
        self.assertIsNone(pa.parse_retry_delay(float("nan")))

    def test_implausibly_distant_returns_none(self):
        self.assertIsNone(pa.parse_retry_delay(time.time() + 100 * 24 * 3600))

    def test_2083_epoch_bug_not_relative(self):
        # This epoch is "now-ish" in 2026, not 1.8 billion seconds.
        val = 1797070520
        delay = rm._parse_retry_delay_from_text(str(val))
        self.assertIsNotNone(delay)
        self.assertLess(delay, 86400)

    def test_cloudflare_reset_is_utc_midnight(self):
        import run_model as rm
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        nxt = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        expected = (nxt - now).total_seconds()
        got = rm._daily_reset_seconds("cloudflare")
        self.assertAlmostEqual(got, expected, delta=2.0)

    def test_google_reset_is_pacific_midnight(self):
        import run_model as rm
        from datetime import datetime
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("America/Los_Angeles")
        now = datetime.now(tz)
        nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        expected = (nxt - now).total_seconds()
        got = rm._daily_reset_seconds("gemini")
        self.assertAlmostEqual(got, expected, delta=2.0)

    def test_unknown_provider_reset_is_none(self):
        import run_model as rm
        self.assertIsNone(rm._daily_reset_seconds("openrouter"))

    def test_recovery_wait_seconds_basic(self):
        args = type("A", (), {
            "recovery_backoff_base": 2.0,
            "recovery_backoff_cap": 60.0,
            "recovery_jitter": 0.0,
        })()
        w = rm.recovery_wait_seconds("upstream", 429, "upstream_shared_pool", 0, args, retry_after=5)
        self.assertGreaterEqual(w, 5.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)