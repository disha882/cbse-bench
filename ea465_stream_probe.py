"""One opt-in, ungraded NVIDIA streaming request. Offline preview by default."""
import argparse
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid

from ea465_live import LIMITS, LIVE, PIN, ROOT, URL, marker, prod
from ea465_transport_probe import NoRedirect
from quota_limiter import QuotaLimiter, _FileLock

DEADLINE = 180
BODY = {
    "model": "z-ai/glm-5.3-flash",
    "messages": [{"role": "user", "content": "Reply only OK."}],
    "temperature": 0,
    "max_tokens": 64,
    "stream": True,
    "stream_options": {"include_usage": True},
    # The local NVIDIA GLM adapter supports low effort, not a verified off switch.
    "reasoning_effort": "low",
    "chat_template_kwargs": {"clear_thinking": True},
}


def events(response):
    parts = []
    remaining = 1024 * 1024
    while True:
        line = response.readline(65537)
        if not line:
            if parts:
                yield "\n".join(parts)
            return
        remaining -= len(line)
        if remaining < 0 or len(line) > 65536:
            raise ValueError("oversized stream")
        line = line.decode("utf-8").rstrip("\r\n")
        if not line and parts:
            yield "\n".join(parts)
            parts = []
        elif line.startswith("data:"):
            parts.append(line[5:].lstrip())


def measure(opener, key, deadline=DEADLINE):
    request = urllib.request.Request(URL, data=json.dumps(BODY).encode(), headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json",
        "Accept": "text/event-stream"})
    trace = dict(endpoint=URL, model=BODY["model"], request_sha256=prod.digest(BODY),
                 deadline_s=deadline, http_status=None, headers_s=None, first_event_s=None,
                 first_token_s=None, first_reasoning_s=None, first_content_s=None,
                 finish_reason=None, usage=None, phase="before_headers", done=False,
                 error=None, answer_ok=False)
    finished = queue.Queue(maxsize=1)
    start = time.monotonic()

    def elapsed():
        return round(time.monotonic() - start, 4)

    def headers(response):
        trace.update(http_status=response.status, headers_s=elapsed(),
                     content_type=response.headers.get("Content-Type", ""),
                     request_id=response.headers.get("x-request-id"), phase="waiting_for_stream")

    def read():
        answer = []
        try:
            with opener(request, timeout=deadline) as response:
                headers(response)
                if "text/event-stream" not in trace["content_type"].lower():
                    trace["error"] = "unexpected_content_type"
                    return
                for event in events(response):
                    now = elapsed()
                    if trace["first_event_s"] is None:
                        trace.update(first_event_s=now, phase="waiting_for_token")
                    if event.strip() == "[DONE]":
                        trace.update(done=True, phase="complete")
                        break
                    obj = json.loads(event)
                    if obj.get("error"):
                        trace["error"] = "provider_stream_error"
                        break
                    if obj.get("model"):
                        trace["returned_model"] = obj["model"]
                    usage = obj.get("usage")
                    if isinstance(usage, dict) and usage:
                        trace["usage"] = {k: usage[k] for k in
                            ("prompt_tokens", "completion_tokens", "total_tokens")
                            if type(usage.get(k)) is int and usage[k] >= 0}
                        details = usage.get("completion_tokens_details") or {}
                        if type(details.get("reasoning_tokens")) is int:
                            trace["usage"]["reasoning_tokens"] = details["reasoning_tokens"]
                    for choice in obj.get("choices") or []:
                        delta = choice.get("delta") or {}
                        reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                        text = delta.get("content")
                        if (reasoning or text) and trace["first_token_s"] is None:
                            trace.update(first_token_s=now, phase="generating")
                        if reasoning and trace["first_reasoning_s"] is None:
                            trace["first_reasoning_s"] = now
                        if text:
                            if trace["first_content_s"] is None:
                                trace["first_content_s"] = now
                            answer.append(text)
                        if choice.get("finish_reason"):
                            trace.update(finish_reason=choice["finish_reason"], phase="waiting_for_done")
                trace["answer_ok"] = "".join(answer).strip().upper() == "OK"
                if not trace["done"] and not trace["error"]:
                    trace["error"] = "incomplete_stream"
        except urllib.error.HTTPError as e:
            headers(e)
            trace.update(phase="http_error", error="HTTPError")
            with e:
                if e.code == 429:
                    trace["daily_limit"] = marker.is_daily_quota_error(e.read(4096).decode(errors="replace"))
        except Exception as e:
            trace["error"] = "timeout" if marker.is_timeout_error(e) else type(e).__name__
        finally:
            finished.put(dict(trace, total_s=elapsed()))

    # Socket timeouts alone do not bound DNS or streams with periodic keepalives.
    threading.Thread(target=read, daemon=True).start()
    try:
        return finished.get(timeout=max(0, deadline - elapsed()))
    except queue.Empty:
        return dict(trace, error="wall_timeout", total_s=elapsed())


def run(limiter, opener, key, destination):
    # Reserve a conservative allowance for the short message and chat template.
    reserved = 64 + BODY["max_tokens"]
    limiter.acquire(prod.JUDGE, reserved, LIMITS, timeout_seconds=10)
    result = measure(opener, key)
    path = destination / (uuid.uuid4().hex + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as f:
        json.dump(result, f, indent=2)
    print(path, json.dumps(result, indent=2), sep="\n")
    if result.get("daily_limit"):
        limiter.mark_provider_daily_exhausted(prod.JUDGE)
    usage = result["usage"] or {}
    actual = usage.get("total_tokens")
    if not actual and {"prompt_tokens", "completion_tokens"} <= usage.keys():
        actual = usage["prompt_tokens"] + usage["completion_tokens"]
    if actual and result["done"]:
        limiter.reconcile(prod.JUDGE, estimated_tokens=reserved, actual_tokens=actual, limits=LIMITS)
    return 0 if (result["http_status"] == 200 and result["done"] and not result["error"]
                 and result["finish_reason"] == "stop" and result["answer_ok"]
                 and result.get("returned_model", prod.JUDGE) == prod.JUDGE) else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-free-tier", action="store_true")
    args = parser.parse_args()
    if not args.live:
        print("Offline preview only", URL, json.dumps(BODY), DEADLINE, "seconds")
        return 0
    if not args.confirm_free_tier or BODY["model"] != prod.JUDGE or prod.JUDGE not in marker.FREE_TIER_MODELS:
        parser.error("Requires confirmed NVIDIA free-tier access to the pinned GLM judge")
    key = os.environ.get("NVIDIA_API_KEY")
    if not key:
        parser.error("NVIDIA_API_KEY is required")
    with _FileLock(LIVE / "writer.lock", timeout=0):
        limiter = QuotaLimiter(str(prod.ROOT / "data/quota_state_nvidia.json"), provider="nvidia",
                               project="default", api_key=key)
        return run(limiter, urllib.request.build_opener(NoRedirect()).open, key,
                   ROOT / "stream_probe" / PIN)


if __name__ == "__main__":
    raise SystemExit(main())
