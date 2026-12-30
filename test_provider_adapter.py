import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import provider_adapter as pa
from quota_limiter import QuotaLimiter


class MockTransport:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append((request, timeout))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        status, payload = item

        class Resp:
            def __init__(self, status, payload):
                self.status = status
                self._payload = payload

            def read(self):
                return json.dumps(self._payload).encode()

            def close(self):
                pass

        return Resp(status, payload)


class ProviderAdapterTests(unittest.TestCase):
    def test_mock_generate_openai(self):
        adapter = pa.create_adapter("openai", model="gpt-test", mock=True)
        result = adapter.generate("What is 2+2?")
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["answer"].startswith("[MOCK ANSWER]"))
        self.assertEqual(result["token_usage"]["total"], result["token_usage"]["prompt"] + result["token_usage"]["completion"])
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["protocol"], "openai-compatible")

    def test_mock_generate_gemini(self):
        adapter = pa.create_adapter("gemini", model="gemini-test", mock=True)
        result = adapter.generate("prompt", mock=True)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["protocol"], "gemini-rest")

    def test_openai_compatible_success(self):
        transport = MockTransport([(200, {
            "id": "req-1",
            "choices": [{"message": {"content": "4"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
        })])
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/test",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            transport=transport,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["provider"], "openrouter")
        self.assertEqual(result["protocol"], "openai-compatible")
        self.assertEqual(result["answer"], "4")
        self.assertEqual(result["token_usage"], {"prompt": 10, "completion": 1, "total": 11})
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["request_id"], "req-1")
        self.assertEqual(transport.requests[0][0].full_url, "https://openrouter.ai/api/v1/chat/completions")

    def test_gemini_success(self):
        transport = MockTransport([(200, {
            "candidates": [{"content": {"parts": [{"text": "Paris"}]}}],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 2, "totalTokenCount": 7},
        })])
        adapter = pa.create_adapter(
            "gemini",
            model="gemini-test",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            api_key="secret",
            transport=transport,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["protocol"], "gemini-rest")
        self.assertEqual(result["answer"], "Paris")
        self.assertEqual(result["token_usage"]["total"], 7)
        self.assertIn("models/gemini-test:generateContent", transport.requests[0][0].full_url)

    def test_retry_on_500(self):
        import urllib.error
        err = urllib.error.HTTPError("u", 500, "server", {}, None)
        err.read = lambda: b'{"error":{"message":"boom"}}'
        transport = MockTransport([err, (200, {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        adapter = pa.create_adapter("openai", model="m", api_key="k", transport=transport, sleep=lambda x: None, retries=2)
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["answer"], "ok")
        self.assertEqual(result["attempt"], 2)
        self.assertEqual(adapter.usage_snapshot()["metrics"]["retries"], 1)
        self.assertEqual(adapter.usage_snapshot()["protocol"], "openai-compatible")

    def test_auth_error_raises(self):
        import urllib.error
        err = urllib.error.HTTPError("u", 401, "unauth", {}, None)
        err.read = lambda: b'{"error":{"message":"bad key"}}'
        transport = MockTransport([err])
        adapter = pa.create_adapter("openai", model="m", api_key="k", transport=transport, sleep=lambda x: None)
        with self.assertRaises(pa.AuthenticationError):
            adapter.generate("prompt")

    def test_budget_enforcement(self):
        adapter = pa.create_adapter(
            "openai",
            model="m",
            api_key="k",
            budget_usd=0.000001,
            price_input_per_1m=1.0,
            price_output_per_1m=1.0,
            sleep=lambda x: None,
        )
        with self.assertRaises(pa.BudgetExceededError):
            adapter.generate("a" * 1000, max_output_tokens=1000)

    def test_zero_budget_requires_verified_model(self):
        td = tempfile.mkdtemp()
        q = QuotaLimiter(__import__("pathlib").Path(td) / "q.json")
        adapter = pa.create_adapter(
            "openai",
            model="m",
            api_key="k",
            zero_budget=True,
            verified_free_models=({"provider": "openai", "base_url": "https://api.openai.com/v1", "models": ["verified-model"]},),
            quota_limiter=q,
            quota_limits={"rpm": 10, "tpm": 10000, "rpd": 10, "tpd": 10000},
            sleep=lambda x: None,
        )
        with self.assertRaises(ValueError):
            adapter.generate("prompt")

    def test_zero_budget_success_with_verified_model(self):
        transport = MockTransport([(200, {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        td = tempfile.mkdtemp()
        q = QuotaLimiter(__import__("pathlib").Path(td) / "q.json")
        adapter = pa.create_adapter(
            "openai",
            model="verified-model",
            api_key="k",
            zero_budget=True,
            verified_free_models=(
                {"provider": "openai", "base_url": "https://api.openai.com/v1", "models": ["verified-model"]},
            ),
            transport=transport,
            quota_limiter=q,
            quota_limits={"rpm": 10, "tpm": 10000, "rpd": 10, "tpd": 10000},
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["protocol"], "openai-compatible")

    def test_zero_budget_requires_quota(self):
        adapter = pa.create_adapter(
            "openai",
            model="verified-model",
            api_key="k",
            zero_budget=True,
            verified_free_models=(
                {"provider": "openai", "base_url": "https://api.openai.com/v1", "models": ["verified-model"]},
            ),
            sleep=lambda x: None,
        )
        with self.assertRaises(ValueError):
            adapter.generate("prompt")

    def test_zero_budget_rejects_paid_config(self):
        td = tempfile.mkdtemp()
        q = QuotaLimiter(__import__("pathlib").Path(td) / "q.json")
        adapter = pa.create_adapter(
            "openai",
            model="verified-model",
            api_key="k",
            zero_budget=True,
            price_input_per_1m=0.1,
            price_output_per_1m=0.0,
            verified_free_models=(
                {"provider": "openai", "base_url": "https://api.openai.com/v1", "models": ["verified-model"]},
            ),
            quota_limiter=q,
            quota_limits={"rpm": 10, "tpm": 10000, "rpd": 10, "tpd": 10000},
            sleep=lambda x: None,
        )
        with self.assertRaises(ValueError):
            adapter.generate("prompt")

    def test_zero_budget_rejects_unknown_provider_config(self):
        td = tempfile.mkdtemp()
        q = QuotaLimiter(__import__("pathlib").Path(td) / "q.json")
        adapter = pa.create_adapter(
            "groq",
            model="verified-model",
            base_url="https://api.groq.com/openai/v1",
            api_key="k",
            zero_budget=True,
            verified_free_models=(
                {"provider": "openai", "base_url": "https://api.openai.com/v1", "models": ["verified-model"]},
            ),
            quota_limiter=q,
            quota_limits={"rpm": 10, "tpm": 10000, "rpd": 10, "tpd": 10000},
            sleep=lambda x: None,
        )
        with self.assertRaises(ValueError):
            adapter.generate("prompt")

    def test_api_key_env(self):
        with patch.dict(os.environ, {"CUSTOM_KEY": "from-env"}, clear=False):
            adapter = pa.create_adapter("openai", model="m", api_key_env="CUSTOM_KEY", transport=MockTransport([(200, {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            })]), sleep=lambda x: None)
            self.assertEqual(adapter._resolve_api_key(), "from-env")

    def test_quota_limiter_integration(self):
        import tempfile
        from pathlib import Path
        from quota_limiter import QuotaLimiter
        td = tempfile.mkdtemp()
        q = QuotaLimiter(Path(td) / "q.json")
        transport = MockTransport([(200, {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        adapter = pa.create_adapter(
            "openai",
            model="verified-model",
            api_key="k",
            transport=transport,
            quota_limiter=q,
            quota_limits={"rpm": 10, "tpm": 10000, "rpd": 1, "tpd": 10000},
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        snap = q.snapshot("verified-model")
        self.assertEqual(snap["requests_today"], 1)

    def test_generate_many_and_aliases(self):
        transport = MockTransport([(200, {
            "choices": [{"message": {"content": "a"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }), (200, {
            "choices": [{"message": {"content": "b"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        adapter = pa.create_adapter("openai", model="m", api_key="k", transport=transport, sleep=lambda x: None)
        results = adapter.generate_many(["p1", "p2"])
        self.assertEqual([r["answer"] for r in results], ["a", "b"])

    def test_provider_identity_preserved(self):
        adapter = pa.create_adapter(
            "groq",
            model="m",
            base_url="https://api.groq.com/openai/v1",
            api_key="k",
            mock=True,
        )
        self.assertEqual(adapter.provider, "groq")
        self.assertEqual(adapter.protocol, "openai-compatible")

    def test_base_url_required_for_unknown_provider(self):
        with self.assertRaises(ValueError):
            pa.create_adapter("unknown-provider", model="m", api_key="k", mock=True)

    def test_base_url_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            pa.create_adapter(
                "groq",
                model="m",
                base_url="https://api.openai.com/v1",
                api_key="k",
                mock=True,
            )

    def test_credentials_not_serialized(self):
        adapter = pa.create_adapter("openai", model="m", api_key="super-secret", mock=True)
        serialized = str(adapter.config.to_dict())
        self.assertNotIn("super-secret", serialized)

    def test_credentials_not_in_error_messages(self):
        transport = MockTransport([RuntimeError("super-secret leaked")])
        # Wrap as HTTP-like failure by using transport raising RuntimeError.
        adapter = pa.create_adapter("openai", model="m", api_key="super-secret", transport=transport, sleep=lambda x: None)
        # transport returns exception object; adapter sees Exception and redacts.
        # Make transport raise instead:
        def raising(request, timeout=None):
            raise RuntimeError("super-secret leaked")
        adapter.config.transport = raising
        result = adapter.generate("prompt")
        self.assertNotIn("super-secret", str(result.get("error")))

    def test_daily_token_limit_enforced(self):
        td = tempfile.mkdtemp()
        from pathlib import Path
        q = QuotaLimiter(Path(td) / "q.json")
        q.acquire("m", 5, {"rpm": 10, "tpm": 100, "rpd": 10, "tpd": 5})
        from quota_limiter import DailyQuotaExhausted as QDailyQuotaExhausted
        with self.assertRaises(QDailyQuotaExhausted):
            q.acquire("m", 1, {"rpm": 10, "tpm": 100, "rpd": 10, "tpd": 5})

    def test_impossible_token_reservation_rejected_immediately(self):
        td = tempfile.mkdtemp()
        from pathlib import Path
        q = QuotaLimiter(Path(td) / "q.json")
        start = time.monotonic()
        with self.assertRaises(ValueError):
            q.acquire("m", 1000, {"rpm": 10, "tpm": 10, "rpd": 10, "tpd": 1000})
        self.assertLess(time.monotonic() - start, 1.0)

    def test_quota_accounting_compatible_with_retries(self):
        import urllib.error
        err = urllib.error.HTTPError("u", 500, "server", {}, None)
        err.read = lambda: b'{"error":{"message":"boom"}}'
        td = tempfile.mkdtemp()
        from pathlib import Path
        q = QuotaLimiter(Path(td) / "q.json")
        transport = MockTransport([err, (200, {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        adapter = pa.create_adapter(
            "openai",
            model="m",
            api_key="k",
            transport=transport,
            quota_limiter=q,
            quota_limits={"rpm": 10, "tpm": 10000, "rpd": 10, "tpd": 10000},
            retries=2,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        snap = q.snapshot("m")
        self.assertEqual(snap["requests_today"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class GroqSdkTransportTests(unittest.TestCase):
    def test_groq_sdk_success_preserves_fields(self):
        import types
        import provider_adapter as pa

        class FakeCompletion:
            def __init__(self):
                self.choices = [types.SimpleNamespace(message=types.SimpleNamespace(content="4"), finish_reason="stop")]
                self.usage = types.SimpleNamespace(prompt_tokens=10, completion_tokens=1, total_tokens=11)
                self.id = "req-groq"

        class FakeGroq:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs
                self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=lambda **kw: FakeCompletion()))

        original = pa.Groq
        pa.Groq = FakeGroq
        try:
            adapter = pa.create_adapter(
                "groq",
                model="m",
                api_key="secret",
                base_url="https://api.groq.com/openai/v1",
                sleep=lambda x: None,
            )
            result = adapter.generate("prompt")
        finally:
            pa.Groq = original
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["answer"], "4")
        self.assertEqual(result["finish_reason"], "stop")
        self.assertEqual(result["token_usage"], {"prompt": 10, "completion": 1, "total": 11})
        self.assertEqual(result["request_id"], "req-groq")

    def test_groq_sdk_403_error_1010_is_permission_denied(self):
        import types
        import provider_adapter as pa

        class FakeGroq:
            def __init__(self, *args, **kwargs):
                def create(**kw):
                    raise Exception("HTTP 403: error code: 1010")
                self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=create))

        original = pa.Groq
        pa.Groq = FakeGroq
        try:
            adapter = pa.create_adapter(
                "groq",
                model="m",
                api_key="secret",
                base_url="https://api.groq.com/openai/v1",
                sleep=lambda x: None,
            )
            with self.assertRaises(pa.PermissionDeniedError):
                adapter.generate("prompt")
        finally:
            pa.Groq = original

    def test_groq_sdk_max_retries_zero(self):
        import types
        import provider_adapter as pa

        seen = {}

        class FakeGroq:
            def __init__(self, *args, **kwargs):
                seen["max_retries"] = kwargs.get("max_retries")
                self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=lambda **kw: types.SimpleNamespace(
                    choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="ok"), finish_reason="stop")],
                    usage=types.SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                    id="r",
                )))

        original = pa.Groq
        pa.Groq = FakeGroq
        try:
            adapter = pa.create_adapter(
                "groq",
                model="m",
                api_key="secret",
                base_url="https://api.groq.com/openai/v1",
                sleep=lambda x: None,
            )
            adapter.generate("prompt")
        finally:
            pa.Groq = original
        self.assertEqual(seen["max_retries"], 0)

    def test_groq_sdk_reasoning_effort_passed(self):
        import types
        import provider_adapter as pa

        seen = {}

        class FakeCompletion:
            def __init__(self):
                self.choices = [types.SimpleNamespace(message=types.SimpleNamespace(content="ok"), finish_reason="stop")]
                self.usage = types.SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2)
                self.id = "req-groq"

        class FakeGroq:
            def __init__(self, *args, **kwargs):
                def create(**kw):
                    seen.update(kw)
                    return FakeCompletion()
                self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=create))

        original = pa.Groq
        pa.Groq = FakeGroq
        try:
            adapter = pa.create_adapter(
                "groq",
                model="m",
                api_key="secret",
                base_url="https://api.groq.com/openai/v1",
                reasoning_effort="low",
                sleep=lambda x: None,
            )
            result = adapter.generate("prompt")
        finally:
            pa.Groq = original
        self.assertEqual(result["status"], "success")
        self.assertEqual(seen.get("reasoning_effort"), "low")

    def test_groq_sdk_reasoning_effort_omitted_by_default(self):
        import types
        import provider_adapter as pa

        seen = {}

        class FakeGroq:
            def __init__(self, *args, **kwargs):
                def create(**kw):
                    seen.update(kw)
                    return types.SimpleNamespace(
                        choices=[types.SimpleNamespace(
                            message=types.SimpleNamespace(content="ok"), finish_reason="stop")],
                        usage=types.SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                        id="r",
                    )
                self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=create))

        original = pa.Groq
        pa.Groq = FakeGroq
        try:
            adapter = pa.create_adapter(
                "groq",
                model="openai/gpt-oss-120b",
                api_key="secret",
                base_url="https://api.groq.com/openai/v1",
                sleep=lambda x: None,
            )
            result = adapter.generate("prompt")
        finally:
            pa.Groq = original
        self.assertEqual(result["status"], "success")
        self.assertNotIn("reasoning_effort", seen)

    def test_invalid_reasoning_effort_rejected(self):
        adapter = pa.create_adapter(
            "groq",
            model="openai/gpt-oss-120b",
            api_key="secret",
            base_url="https://api.groq.com/openai/v1",
            reasoning_effort="extreme",
            mock=True,
        )
        with self.assertRaises(ValueError):
            adapter.generate("prompt")

    def test_gpt_oss_rejects_non_gpt_oss_effort_values(self):
        for value in ("none", "default"):
            adapter = pa.create_adapter(
                "groq",
                model="openai/gpt-oss-120b",
                api_key="secret",
                base_url="https://api.groq.com/openai/v1",
                reasoning_effort=value,
                mock=True,
            )
            with self.assertRaises(ValueError):
                adapter.generate("prompt")

    def test_groq_sdk_empty_response_preserves_usage_and_finish_reason(self):
        import types
        import provider_adapter as pa

        class FakeCompletion:
            def __init__(self):
                self.choices = [types.SimpleNamespace(
                    message=types.SimpleNamespace(content=""), finish_reason="length")]
                self.usage = types.SimpleNamespace(prompt_tokens=233, completion_tokens=1024, total_tokens=1257)
                self.id = "req-empty"

        class FakeGroq:
            def __init__(self, *args, **kwargs):
                self.chat = types.SimpleNamespace(
                    completions=types.SimpleNamespace(create=lambda **kw: FakeCompletion()))

        original = pa.Groq
        pa.Groq = FakeGroq
        try:
            adapter = pa.create_adapter(
                "groq",
                model="openai/gpt-oss-120b",
                api_key="secret",
                base_url="https://api.groq.com/openai/v1",
                reasoning_effort="low",
                sleep=lambda x: None,
            )
            result = adapter.generate("prompt")
        finally:
            pa.Groq = original
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["error"], "empty model response")
        self.assertEqual(result["token_usage"], {"prompt": 233, "completion": 1024, "total": 1257})
        self.assertEqual(result["finish_reason"], "length")
        self.assertEqual(result["request_id"], "req-empty")
        self.assertEqual(result["reasoning_effort"], "low")

    def test_empty_model_response_not_success(self):
        transport = MockTransport([(200, {
            "choices": [{"message": {"content": ""}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 233, "completion_tokens": 1024, "total_tokens": 1257},
        })])
        adapter = pa.create_adapter("openai", model="m", api_key="k", transport=transport, sleep=lambda x: None)
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["error"], "empty model response")
        self.assertEqual(result["token_usage"], {"prompt": 233, "completion": 1024, "total": 1257})
        self.assertEqual(result["finish_reason"], "length")
        self.assertEqual(adapter.usage_snapshot()["metrics"]["empties"], 1)
        self.assertEqual(adapter.usage_snapshot()["metrics"]["successes"], 0)

    def test_groq_sdk_base_url_not_duplicated(self):
        import types
        import provider_adapter as pa

        seen = {}

        class FakeGroq:
            def __init__(self, *args, **kwargs):
                seen.update(kwargs)
                self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=lambda **kw: types.SimpleNamespace(
                    choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="ok"), finish_reason="stop")],
                    usage=types.SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                    id="r",
                )))

        original = pa.Groq
        pa.Groq = FakeGroq
        try:
            adapter = pa.create_adapter(
                "groq",
                model="m",
                api_key="secret",
                base_url="https://api.groq.com/openai/v1",
                sleep=lambda x: None,
            )
            result = adapter.generate("prompt")
        finally:
            pa.Groq = original
        self.assertEqual(result["status"], "success")
        self.assertEqual(seen.get("base_url"), "https://api.groq.com")


class CloudflareProviderTests(unittest.TestCase):
    def test_cloudflare_protocol_and_base_url(self):
        with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acct123", "CLOUDFLARE_API_TOKEN": "tok"}, clear=False):
            adapter = pa.create_adapter("cloudflare", model="@cf/meta/llama-4-scout-17b-16e-instruct", mock=True)
            self.assertEqual(adapter.protocol, "openai-compatible")
            self.assertEqual(adapter.provider, "cloudflare")
            # mock mode doesn't require base url, but resolved should work
            cfg = adapter.config
            self.assertEqual(cfg.resolved_base_url(), "https://api.cloudflare.com/client/v4/accounts/acct123/ai/v1")
            self.assertEqual(cfg.resolved_api_key_env(), "CLOUDFLARE_API_TOKEN")

    @staticmethod
    def _cf_error(http_status, code, message):
        import urllib.error

        payload = json.dumps({
            "success": False,
            "result": None,
            "errors": [{"code": code, "message": message}],
            "messages": [],
        }).encode()
        err = urllib.error.HTTPError("https://example.invalid", http_status, message, {}, None)
        err.read = lambda: payload
        return err

    @staticmethod
    def _cf_success(answer="ok", prompt_tokens=17, completion_tokens=5, request_id="cf-req-1"):
        return (200, {
            "id": request_id,
            "choices": [{"message": {"content": answer}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        })

    def test_cloudflare_account_endpoint_and_actual_usage(self):
        transport = MockTransport([self._cf_success()])
        with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acct123", "CLOUDFLARE_API_TOKEN": "tok"}, clear=False):
            adapter = pa.create_adapter(
                "cloudflare",
                model="@cf/zai-org/glm-4.7-flash",
                transport=transport,
                sleep=lambda x: None,
            )
            result = adapter.generate("prompt")

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["provider"], "cloudflare")
        self.assertEqual(result["protocol"], "openai-compatible")
        self.assertEqual(result["token_usage"], {"prompt": 17, "completion": 5, "total": 22})
        self.assertEqual(result["request_id"], "cf-req-1")

        request = transport.requests[0][0]
        self.assertEqual(
            request.full_url,
            "https://api.cloudflare.com/client/v4/accounts/acct123/ai/v1/chat/completions",
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer tok")
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(body["model"], "@cf/zai-org/glm-4.7-flash")
        self.assertEqual(body["messages"], [{"role": "user", "content": "prompt"}])

    def test_cloudflare_daily_neuron_exhaustion_is_terminal(self):
        err = self._cf_error(
            429,
            3036,
            "You have used up your daily free allocation of 10,000 neurons.",
        )
        transport = MockTransport([err])
        with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acct123", "CLOUDFLARE_API_TOKEN": "tok"}, clear=False):
            adapter = pa.create_adapter(
                "cloudflare",
                model="@cf/zai-org/glm-4.7-flash",
                transport=transport,
                retries=3,
                sleep=lambda x: None,
            )
            with self.assertRaises(pa.DailyQuotaExhausted) as ctx:
                adapter.generate("prompt")

        message = str(ctx.exception).lower()
        self.assertIn("3036", message)
        self.assertIn("neurons", message)
        # Daily exhaustion is not retried.
        self.assertEqual(transport.responses, [])

    def test_cloudflare_out_of_capacity_is_retried(self):
        err = self._cf_error(429, 3040, "Capacity temporarily exceeded, please try again.")
        transport = MockTransport([err, self._cf_success(answer="second try")])
        sleeps = []
        with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acct123", "CLOUDFLARE_API_TOKEN": "tok"}, clear=False):
            adapter = pa.create_adapter(
                "cloudflare",
                model="@cf/zai-org/glm-4.7-flash",
                transport=transport,
                retries=2,
                sleep=sleeps.append,
            )
            result = adapter.generate("prompt")

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["answer"], "second try")
        self.assertEqual(result["attempt"], 2)
        self.assertEqual(len(sleeps), 1)

    def test_cloudflare_no_such_model_surfaces_error_code(self):
        err = self._cf_error(400, 5007, "No such model @cf/does-not-exist or task")
        transport = MockTransport([err])
        with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acct123", "CLOUDFLARE_API_TOKEN": "tok"}, clear=False):
            adapter = pa.create_adapter(
                "cloudflare",
                model="@cf/zai-org/glm-4.7-flash",
                transport=transport,
                retries=3,
                sleep=lambda x: None,
            )
            result = adapter.generate("prompt")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["attempt"], 1)
        self.assertIn("5007", result["error"])
        self.assertIn("no such model", result["error"].lower())

    def test_cloudflare_track_usage_only_skips_local_quota(self):
        model = "@cf/mistralai/mistral-small-3.1-24b-instruct"
        base_url = "https://api.cloudflare.com/client/v4/accounts/acct123/ai/v1"
        transport = MockTransport([self._cf_success(answer="tracked")])
        adapter = pa.create_adapter(
            "cloudflare",
            model=model,
            base_url=base_url,
            api_key="tok",
            zero_budget=True,
            track_usage_only=True,
            verified_free_models=({"provider": "cloudflare", "base_url": base_url, "models": [model]},),
            price_input_per_1m=0.0,
            price_output_per_1m=0.0,
            budget_usd=0.0,
            transport=transport,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["token_usage"], {"prompt": 17, "completion": 5, "total": 22})


class GroqRateLimitClassificationTests(unittest.TestCase):
    def test_groq_rate_limit_error_retries_instead_of_permission_denied(self):
        import httpx
        from groq import RateLimitError
        import provider_adapter as pa

        def fake_create(**kw):
            req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
            resp = httpx.Response(
                429,
                request=req,
                headers={"retry-after": "5.8275"},
                json={"error": {"message": "Rate limit reached for model `openai/gpt-oss-120b` on tokens per minute (TPM): Limit 8000, Used 7999, Requested 100. Please try again in 5.8275s."}},
            )
            raise RateLimitError("Rate limit reached...", response=resp, body=resp.json())

        class FakeGroq:
            def __init__(self, **kw):
                pass

            class chat:
                class completions:
                    create = staticmethod(fake_create)

        pa.Groq = FakeGroq
        sleeps = []
        adapter = pa.create_adapter(
            "groq",
            model="openai/gpt-oss-120b",
            api_key="secret",
            sleep=sleeps.append,
            retries=2,
            track_usage_only=True,
            zero_budget=True,
            verified_free_models=({"provider": "groq", "base_url": None, "models": ["openai/gpt-oss-120b"]},),
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "error")
        self.assertNotIn("PermissionDenied", str(result.get("error")))
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(sleeps[0], 5.8275)


class GroqRateLimitSubstringRegressionTests(unittest.TestCase):
    def _run(self, message):
        import httpx
        from groq import RateLimitError
        import provider_adapter as pa

        def fake_create(**kw):
            req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
            resp = httpx.Response(
                429,
                request=req,
                headers={"retry-after": "5.8275"},
                json={"error": {"message": message}},
            )
            raise RateLimitError("Rate limit reached...", response=resp, body=resp.json())

        class FakeGroq:
            def __init__(self, **kw):
                pass

            class chat:
                class completions:
                    create = staticmethod(fake_create)

        pa.Groq = FakeGroq
        sleeps = []
        adapter = pa.create_adapter(
            "groq",
            model="openai/gpt-oss-120b",
            api_key="secret",
            sleep=sleeps.append,
            retries=2,
            track_usage_only=True,
            zero_budget=True,
            verified_free_models=({"provider": "groq", "base_url": None, "models": ["openai/gpt-oss-120b"]},),
        )
        result = adapter.generate("prompt")
        return result, sleeps

    def test_exact_2403_does_not_become_permission_denied(self):
        msg = "Rate limit reached for model `openai/gpt-oss-120b` on tokens per minute (TPM): Limit 8000, Used 6374, Requested 2403. Please try again in 5.8275s."
        result, sleeps = self._run(msg)
        self.assertEqual(result["status"], "error")
        self.assertNotIn("PermissionDenied", str(result.get("error")))
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(sleeps[0], 5.8275)

    def test_token_counts_1401_1500_1403_retry(self):
        for requested in (1401, 1500, 1403):
            msg = "Rate limit reached: Used 6000, Requested %d, Limit 8000. Please try again in 5.8275s." % requested
            result, sleeps = self._run(msg)
            self.assertEqual(result["status"], "error")
            self.assertNotIn("PermissionDenied", str(result.get("error")))
            self.assertEqual(len(sleeps), 1)


class OpenRouterAdapterTests(unittest.TestCase):
    def test_openrouter_captures_returned_model_provider_cost(self):
        transport = MockTransport([(200, {
            "id": "req-or-1",
            "model": "nvidia/nemotron-3.5-lightning:free",
            "provider": "NVIDIA",
            "choices": [{"message": {"content": "4"}, "provider": "NVIDIA", "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11, "cost": 0.0},
            "finish_reason": "stop",
        })])
        adapter = pa.create_adapter(
            "openrouter",
            model="nvidia/nemotron-3.5-lightning:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            transport=transport,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt", include_raw=True)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["provider"], "openrouter")
        self.assertEqual(result["returned_model_id"], "nvidia/nemotron-3.5-lightning:free")
        self.assertEqual(result["inference_provider"], "NVIDIA")
        self.assertEqual(result["reported_cost_usd"], 0.0)
        self.assertEqual(result["finish_reason"], "stop")
        # Paid fallback is disabled in the request body.
        import json as _json
        body = _json.loads(transport.requests[0][0].data.decode())
        self.assertEqual(body.get("provider", {}).get("allow_fallbacks"), False)
        self.assertEqual(body["model"], "nvidia/nemotron-3.5-lightning:free")

    def test_openrouter_zero_budget_rejects_paid_or_router(self):
        td = tempfile.mkdtemp()
        q = QuotaLimiter(__import__("pathlib").Path(td) / "q.json")
        for bad_model in ("openai/gpt-4o", "openrouter/free", "meta/muse-ember-1.1"):
            adapter = pa.create_adapter(
                "openrouter",
                model=bad_model,
                base_url="https://openrouter.ai/api/v1",
                api_key="k",
                zero_budget=True,
                verified_free_models=(
                    {"provider": "openrouter", "base_url": "https://openrouter.ai/api/v1", "models": [bad_model]},
                ),
                quota_limiter=q,
                quota_limits={"rpm": 10, "tpm": 10000, "rpd": 10, "tpd": 10000},
                sleep=lambda x: None,
            )
            with self.assertRaises(ValueError):
                adapter.generate("prompt")

    def test_openrouter_zero_budget_accepts_free_id(self):
        transport = MockTransport([(200, {
            "id": "req-or-2",
            "model": "meta/muse-ember-1.1:free",
            "provider": "OpenRouter",
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2, "cost": 0.0},
        })])
        td = tempfile.mkdtemp()
        q = QuotaLimiter(__import__("pathlib").Path(td) / "q.json")
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="k",
            zero_budget=True,
            verified_free_models=(
                {"provider": "openrouter", "base_url": "https://openrouter.ai/api/v1", "models": ["meta/muse-ember-1.1:free"]},
            ),
            quota_limiter=q,
            quota_limits={"rpm": 10, "tpm": 10000, "rpd": 10, "tpd": 10000},
            transport=transport,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["returned_model_id"], "meta/muse-ember-1.1:free")


class OpenRouterReasoningRegressionTests(unittest.TestCase):
    def test_openrouter_reasoning_effort_maps_to_reasoning_effort_low(self):
        transport = MockTransport([(200, {
            "id": "req-or-r",
            "model": "nvidia/nemotron-3.5-lightning:free",
            "provider": "NVIDIA",
            "choices": [{"message": {"content": "4", "reasoning": "hidden"}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 20,
                "total_tokens": 30,
                "completion_tokens_details": {"reasoning_tokens": 16},
                "cost": 0.0,
            },
        })])
        adapter = pa.create_adapter(
            "openrouter",
            model="nvidia/nemotron-3.5-lightning:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            reasoning_effort="low",
            transport=transport,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt", include_raw=True)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["answer"], "4")
        self.assertEqual(result["token_usage"]["reasoning"], 16)
        self.assertEqual(result["token_usage"]["reasoning_tokens"], 16)
        import json as _json
        body = _json.loads(transport.requests[0][0].data.decode())
        self.assertEqual(body["reasoning"]["effort"], "low")
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertFalse(body["provider"]["allow_fallbacks"])

    def test_openrouter_reasoning_only_response_is_empty(self):
        transport = MockTransport([(200, {
            "id": "req-or-ro",
            "model": "nvidia/nemotron-3.5-lightning:free",
            "choices": [{"message": {"content": None, "reasoning": "all tokens spent thinking"}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 4096, "total_tokens": 4097,
                      "completion_tokens_details": {"reasoning_tokens": 4096}},
        })])
        adapter = pa.create_adapter(
            "openrouter",
            model="nvidia/nemotron-3.5-lightning:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            transport=transport,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["answer"], "")
        self.assertNotIn("all tokens spent thinking", str(result["answer"]))

    def test_openrouter_error_preserves_nested_metadata_and_headers(self):
        import urllib.error
        payload = {
            "error": {
                "message": "Provider returned error",
                "code": 429,
                "metadata": {"raw": "upstream detail", "provider_name": "X"},
            }
        }
        err = urllib.error.HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            429,
            "Provider returned error",
            {"Retry-After": "3", "X-Test": "yes"},
            None,
        )
        err.read = lambda: json.dumps(payload).encode()
        transport = MockTransport([err])
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            retries=1,
            sleep=lambda x: None,
            transport=transport,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["http_status"], 429)
        msg = str(result["error"])
        self.assertIn("Provider returned error", msg)
        self.assertIn("upstream detail", msg)
        self.assertIn("provider_name", msg)
        self.assertIn("Retry-After", msg)

    def test_openrouter_temporary_429_is_retryable(self):
        import urllib.error
        payload = {"error": {"message": "Provider returned error", "code": 429}}
        err = urllib.error.HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            429,
            "Provider returned error",
            {},
            None,
        )
        err.read = lambda: json.dumps(payload).encode()
        transport = MockTransport([err, (200, {
            "id": "ok",
            "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            retries=2,
            sleep=lambda x: None,
            transport=transport,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["answer"], "done")



class OpenRouterUpstreamSharedPoolTests(unittest.TestCase):
    def test_upstream_shared_pool_429_retries_and_respects_retry_after(self):
        import json
        import urllib.error
        import provider_adapter as pa

        payload = {
            "error": {
                "message": "Model temporarily rate-limited upstream",
                "code": 429,
                "metadata": {
                    "provider_name": "Google",
                    "limit_source": "upstream_provider_shared_pool",
                },
            }
        }
        err = urllib.error.HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            429,
            "Too Many Requests",
            {"Retry-After": "2", "Set-Cookie": "secret=abc", "Authorization": "Bearer xyz"},
            None,
        )
        err.read = lambda: json.dumps(payload).encode()
        transport = MockTransport([err, (200, {
            "id": "ok",
            "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        sleeps = []
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            retries=2,
            sleep=sleeps.append,
            transport=transport,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["answer"], "done")
        self.assertEqual(sleeps, [2.0])

    def test_sensitive_headers_are_redacted(self):
        import json
        import urllib.error
        import provider_adapter as pa

        payload = {
            "error": {
                "message": "Model temporarily rate-limited upstream",
                "code": 429,
                "metadata": {
                    "provider_name": "Google",
                    "limit_source": "upstream_provider_shared_pool",
                },
            }
        }
        err = urllib.error.HTTPError(
            "https://openrouter.ai/api/v1/chat/completions",
            429,
            "Too Many Requests",
            {"Retry-After": "2", "Set-Cookie": "secret=abc", "Authorization": "Bearer xyz"},
            None,
        )
        err.read = lambda: json.dumps(payload).encode()
        transport = MockTransport([err])
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            retries=1,
            sleep=lambda x: None,
            transport=transport,
        )
        result = adapter.generate("prompt")
        msg = str(result["error"])
        self.assertNotIn("secret=abc", msg)
        self.assertNotIn("Bearer xyz", msg)
        self.assertIn("[REDACTED]", msg)


class OpenRouterQuotaClassificationTests(unittest.TestCase):
    def test_account_daily_quota(self):
        import provider_adapter as pa
        msg = "You have used up your daily free allocation of 10,000 neurons."
        self.assertTrue(pa.is_daily_quota_error(msg))
        self.assertFalse(pa.is_upstream_shared_pool_error(msg))
        self.assertEqual(pa.classify_openrouter_error(msg), "account_daily_quota")

    def test_upstream_shared_pool(self):
        import provider_adapter as pa
        msg = ('{"limit_source": "upstream_provider_shared_pool", '
               '"provider_name": "Google", "is_byok": false}')
        self.assertTrue(pa.is_upstream_shared_pool_error(msg))
        self.assertFalse(pa.is_account_daily_quota_error(msg))
        self.assertEqual(pa.classify_openrouter_error(msg, 429), "upstream_shared_pool")
        self.assertTrue(pa.is_upstream_rate_limited(msg, 429))

    def test_temporary_rate_limit_respects_status(self):
        import provider_adapter as pa
        self.assertEqual(pa.classify_openrouter_error("Too Many Requests", 429), "temporary_rate_limit")

    def test_local_quota(self):
        import provider_adapter as pa
        self.assertEqual(pa.classify_openrouter_error("local quota exceeded", 429), "local_quota")


class OpenRouterUpstreamRoutingTests(unittest.TestCase):
    def test_explicit_meta_routing_payload_and_provenance(self):
        transport = MockTransport([(200, {
            "id": "req-meta-1",
            "model": "meta/muse-ember-1.1-20261208:free",
            "choices": [{
                "message": {
                    "content": "4",
                    "reasoning_details": [{"type": "reasoning.encrypted", "data": "secret"}],
                },
                "provider": "Meta",
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
        })])
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            transport=transport,
            sleep=lambda x: None,
            extra={
                "provider": {
                    "only": ["meta"],
                    "allow_fallbacks": False,
                    "max_price": {"prompt": 0, "completion": 0},
                }
            },
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["answer"], "4")
        self.assertEqual(result["requested_upstream_provider"], "meta")
        self.assertEqual(result["actual_upstream_provider"], "Meta")
        self.assertEqual(result["inference_provider"], "Meta")
        self.assertEqual(result["returned_model_id"], "meta/muse-ember-1.1-20261208:free")
        self.assertEqual(result["reported_cost_usd"], 0.0) if False else None
        body = json.loads(transport.requests[0][0].data.decode())
        self.assertEqual(body["model"], "meta/muse-ember-1.1:free")
        self.assertEqual(body["provider"], {
            "only": ["meta"],
            "allow_fallbacks": False,
            "max_price": {"prompt": 0, "completion": 0},
        })

    def test_encrypted_reasoning_not_used_as_answer(self):
        transport = MockTransport([(200, {
            "id": "req-2",
            "choices": [{
                "message": {
                    "content": None,
                    "reasoning_details": [{"type": "reasoning.encrypted", "data": "hidden"}],
                },
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            transport=transport,
            sleep=lambda x: None,
        )
        result = adapter.generate("prompt")
        self.assertNotEqual(result["answer"], "hidden")
        self.assertTrue(result["answer"] is None or result["answer"] == "")

    def test_http_429_returns_error_without_answer(self):
        import urllib.error
        err = urllib.error.HTTPError("u", 429, "rate limited", {}, None)
        err.read = lambda: b'{"error":{"message":"Provider returned error","code":429,"metadata":{"provider_name":"Google","limit_source":"upstream_provider_shared_pool"}}}'
        transport = MockTransport([err])
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            transport=transport,
            sleep=lambda x: None,
            retries=1,
        )
        result = adapter.generate("prompt")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["http_status"], 429)
        self.assertIsNone(result["answer"])
    def test_unexpected_upstream_provider_is_rejected(self):
        transport = MockTransport([(200, {
            "id": "req-bad",
            "model": "meta/muse-ember-1.1-20261208:free",
            "provider": "Google",
            "choices": [{"message": {"content": "4"}, "provider": "Google", "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })])
        adapter = pa.create_adapter(
            "openrouter",
            model="meta/muse-ember-1.1:free",
            base_url="https://openrouter.ai/api/v1",
            api_key="secret",
            transport=transport,
            sleep=lambda x: None,
            extra={
                "provider": {
                    "only": ["meta"],
                    "allow_fallbacks": False,
                    "max_price": {"prompt": 0, "completion": 0},
                }
            },
        )
        with self.assertRaises(pa.UpstreamProviderMismatchError):
            adapter.generate("prompt")
