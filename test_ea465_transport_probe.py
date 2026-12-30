import io
import json
import time
import urllib.error
from unittest.mock import Mock

import pytest

import ea465_live as live
from ea465_transport_probe import probe


class Response(io.BytesIO):
    status = 200
    headers = {"x-request-id": "trace-example"}

    def __init__(self, stage):
        super().__init__(b'{"ok":true}')
        self.stage = stage

    def read(self, n=-1):
        if self.stage == "first" and n == 1 or self.stage == "body" and n != 1:
            raise TimeoutError()
        return super().read(n)


@pytest.mark.parametrize("stage,expected", [
    ("open", "before_headers"), ("first", "waiting_first_body_byte"),
    ("body", "reading_body"), ("ok", "body_received"), ("slow", "before_headers"),
    ("429", "http_error")])
def test_probe(stage, expected, tmp_path):
    body = {"model": live.prod.JUDGE, "messages": [{"role": "user", "content": "private prompt"}]}

    def open_fake(request, timeout):
        assert json.loads(request.data) == body
        assert request.full_url == live.URL
        if stage == "open":
            raise TimeoutError()
        if stage == "slow":
            time.sleep(0.2)
        if stage == "429":
            raise urllib.error.HTTPError(live.URL, 429, "busy", {}, io.BytesIO(b"daily quota"))
        return Response(stage)

    opener = Mock(side_effect=open_fake)
    def run():
        return probe(body, "secret-key", directory=tmp_path, opener=opener,
                     deadline=0.05 if stage == "slow" else 300)

    if stage == "ok":
        assert run() == {"ok": True}
    else:
        with pytest.raises(urllib.error.HTTPError if stage == "429" else TimeoutError):
            run()
    opener.assert_called_once()
    log, = tmp_path.glob("*.json")
    trace = json.loads(log.read_bytes())
    assert trace["phase"] == expected
    assert ("headers_seconds" in trace) == (expected != "before_headers")
    assert "secret-key" not in log.read_text() and "private prompt" not in log.read_text()


def test_request_identical_to_failed_diagnostic():
    release = live.Release()
    name, = release.jobs["diagnostic"]
    x, a, body, _ = release.prepare("diagnostic", name)
    assert live.receipt("diagnostic", name, release.prepare("diagnostic", name))["request"] == (
        "5b27affaddcfdeb688de70c6af123e9437bd8821b74db38f2082ee15c896999b")
    assert "Never use your explanation, a rubric quote, or inferred work as evidence" in body["messages"][0]["content"]
    assert "one short sentence" in body["messages"][0]["content"]
    assert body == release.prepare("pilot", name)[2]
    assert live.diagnostic.TIMEOUT == 300
