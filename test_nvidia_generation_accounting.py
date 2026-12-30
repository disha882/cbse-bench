import json
import socket
import urllib.error

import pytest

from provider_adapter import create_adapter
from quota_limiter import NVIDIA_LIMITS, QuotaLimiter, nvidia_limits
from test_provider_adapter import MockTransport


@pytest.mark.parametrize("reply,requests,tokens", [
    ({"total_tokens":27,"prompt_tokens":7,"completion_tokens":20,
      "completion_tokens_details":{"reasoning_tokens":15}}, 1, 27),
    ({"prompt_tokens":7,"completion_tokens":20}, 1, 27),
    ({"prompt_tokens":7}, 1, 107),
    (TimeoutError("read timeout"), 1, 107),
    (urllib.error.URLError(socket.gaierror("lookup failed")), 0, 0),
    (urllib.error.URLError(ConnectionRefusedError()), 0, 0),
    (RuntimeError("DNS failure as plain text"), 1, 107),
])
def test_generation_reservation(tmp_path, reply, requests, tokens):
    path = tmp_path / "quota.json"
    limiter = QuotaLimiter(str(path), provider="nvidia")
    if isinstance(reply, dict):
        reply = (200, {"choices":[{"message":{"content":"answer"}}], "usage":reply})
    transport = MockTransport([reply])
    adapter = create_adapter("nvidia",model="minimaxai/minimax-m3.1-flash",api_key="offline",
                             transport=transport, max_output_tokens=100)
    adapter.generate("prompt", retries=1, est_prompt_tokens=7, quota_limiter=limiter,quota_limits=NVIDIA_LIMITS)
    _scopes = json.loads(path.read_bytes())["scopes"]
    state = next(iter(_scopes.values()))
    assert len(transport.requests) == 1
    assert (state["requests_today"],state["tokens_today"]) == (requests,tokens)


def test_both_callers_apply_same_ceiling():
    assert nvidia_limits({"rpm":30,"tpm":6000,"rpd":1000}) == {"rpm":30,"tpm":6000,"rpd":1000,"tpd":6000000}
    assert nvidia_limits({"rpm":100,"tpm":8192,"rpd":10000,"tpd":50000})["rpm"] == NVIDIA_LIMITS["rpm"]
    assert nvidia_limits({"rpm":100,"tpm":8192,"rpd":10000,"tpd":50000})["tpm"] == 8192
    assert nvidia_limits({"rpm":100,"tpm":8192,"rpd":10000,"tpd":50000})["rpd"] == NVIDIA_LIMITS["rpd"]
