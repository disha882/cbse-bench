import io
import json
import time
import urllib.error
from unittest.mock import Mock

import pytest

import ea465_stream_probe as probe


class Stream(io.BytesIO):
    status = 200
    headers = {"Content-Type": "text/event-stream; charset=utf-8"}


def event(delta, finish=None):
    return ("data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]}) + "\n\n").encode()


def test_one_request_and_usage(tmp_path):
    packets = (b": heartbeat\r\n\r\n" + event({"role": "assistant"}) +
               event({"reasoning_content": "hidden"}) + event({"content": "OK"}) + event({}, "stop") +
               b'data: {"choices":[],"usage":{"prompt_tokens":8,"completion_tokens":6,"total_tokens":14}}\n\n'
               b"data: [DONE]\n\n")
    opener = Mock(return_value=Stream(packets))
    quota = Mock()
    assert probe.run(quota, opener, "test-secret", tmp_path) == 0
    opener.assert_called_once()
    req, = opener.call_args.args
    assert req.full_url == probe.URL and json.loads(req.data) == probe.BODY
    assert req.get_header("Accept") == "text/event-stream"
    quota.acquire.assert_called_once()
    assert quota.reconcile.call_args.kwargs["actual_tokens"] == 14
    f, = tmp_path.glob("*.json")
    result = json.loads(f.read_bytes())
    assert "test-secret" not in f.read_text() and "hidden" not in f.read_text()
    assert result["first_token_s"] == result["first_reasoning_s"]
    assert result["headers_s"] <= result["first_event_s"] <= result["first_token_s"]
    assert result["first_token_s"] <= result["first_content_s"] <= result["total_s"]
    assert result["finish_reason"] == "stop" and result["usage"]["total_tokens"] == 14


@pytest.mark.parametrize("kind", ["timeout", "role_only", "truncated", "http", "wall"])
def test_no_retry_or_false_success(kind):
    def fake(*args, **kwargs):
        if kind == "timeout":
            raise TimeoutError()
        if kind == "http":
            raise urllib.error.HTTPError(probe.URL, 400, "bad", {}, io.BytesIO())
        if kind == "wall":
            time.sleep(.15)
        if kind == "truncated":
            return Stream(event({"reasoning": "x"}, "length") + b"data: [DONE]\n\n")
        return Stream(event({"role": "assistant"}))
    opener = Mock(side_effect=fake)
    trace = probe.measure(opener, "fake", deadline=.04 if kind == "wall" else 1)
    opener.assert_called_once()
    assert not trace["answer_ok"]
    if kind == "http":
        assert trace["http_status"] == 400
    elif kind == "truncated":
        assert trace["finish_reason"] == "length" and trace["first_content_s"] is None
    else:
        assert trace["first_token_s"] is None
        assert trace["error"] == {"role_only": "incomplete_stream", "timeout": "timeout",
                                  "wall": "wall_timeout"}[kind]
