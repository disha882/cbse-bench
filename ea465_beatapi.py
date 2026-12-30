"""BeatAPI free-only transport for V7. No model discovery or automatic fallback."""
import json
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime

from ea465_transport_probe import NoRedirect
from quota_limiter import QuotaLimiter

MODEL = "glm-5.3-flash-free"
ENDPOINT = "https://direct.beatapi.io/v1/chat/completions"
CONFIG_VERSION = "beatapi_free_v2_no_unsupported_reasoning_controls"
# Only RPM is published. TPM is the existing V7 local safety budget.
LIMITS = {"rpm": 1, "tpm": 6000}


def payload(original):
    # Free-tier reasoning controls and native JSON mode are not guaranteed.
    # V7's prompt already requests JSON and its strict parser is mandatory.
    return dict(model=MODEL, messages=original["messages"], temperature=0,
                max_tokens=original["max_tokens"], stream=False)


def retry_delay(error):
    value = (error.headers or {}).get("Retry-After", "")
    try:
        return max(60, int(value))
    except ValueError:
        try:
            return max(60, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            return 3600


class FreeTransport:
    def __init__(self, key, folder):
        self.key = key
        self.cooldown = folder / "next_request.json"
        self.quota = QuotaLimiter(str(folder / "quota.json"), provider="beatapi",
                                  project="ea465-v7", api_key=key)

    def acquire(self, model, tokens, limits):
        if model != MODEL or limits != LIMITS:
            raise ValueError("unregistered BeatAPI model or limits")
        if self.cooldown.exists():
            wait = json.loads(self.cooldown.read_bytes())["until"] - time.time()
            if wait > 62:
                raise TimeoutError("BeatAPI cooldown active")
            if wait > 0:
                time.sleep(wait)
        self.quota.acquire(model, tokens, limits)

    def reconcile(self, *args, **kwargs):
        self.quota.reconcile(*args, **kwargs)

    def send(self, body):
        from ea465_live import atomic
        if body.get("model") != MODEL or body != payload(body):
            raise ValueError("only the exact free Chat Completions route is allowed")
        request = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        delay = 61
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=180) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 429:
                delay = retry_delay(error)
                print("BeatAPI rate limit. Retry after", round(delay), "seconds.")
            raise
        finally:
            # Pace from completion, including failures. The shared writer lock
            # serializes this file across diagnostic, pilot and both splits.
            atomic(self.cooldown, {"until": time.time() + delay})
