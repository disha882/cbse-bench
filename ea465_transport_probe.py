"""One non-streaming diagnostic. Never starts a pilot or writes benchmark grades."""
import http.client
import io
import json
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid

TIMEOUT = 300
MAX_BYTES = 2 * 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def probe(body, key, *, opener=None, deadline=TIMEOUT, directory=None):
    from ea465_live import ROOT, URL, PIN, prod, atomic
    if body.get("model") != prod.JUDGE or body.get("stream", False):
        raise ValueError("unexpected diagnostic payload")
    request = urllib.request.Request(URL, data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    transport = opener or urllib.request.build_opener(NoRedirect()).open
    path = (directory or ROOT / "transport" / PIN) / (uuid.uuid4().hex + ".json")
    start = time.monotonic()
    trace = dict(request=prod.digest(body), endpoint=URL, model=prod.JUDGE, stream=False,
                 timeout_seconds=deadline, phase="before_headers", received_bytes=0)
    results = queue.Queue(maxsize=1)

    def elapsed():
        return round(time.monotonic() - start, 3)

    def read():
        try:
            with transport(request, timeout=deadline) as response:
                trace.update(phase="waiting_first_body_byte", status=response.status,
                             headers_seconds=elapsed(), request_id=response.headers.get("x-request-id"))
                first = response.read(1)
                if not first:
                    raise ValueError("empty NVIDIA response")
                trace.update(phase="reading_body", first_byte_seconds=elapsed(), received_bytes=1)
                chunks = [first]
                while True:
                    chunk = response.read(16384)
                    if not chunk:
                        break
                    trace["received_bytes"] += len(chunk)
                    if trace["received_bytes"] > MAX_BYTES:
                        raise ValueError("response too large")
                    chunks.append(chunk)
                trace.update(phase="decoding", body_seconds=elapsed())
                result = json.loads(b"".join(chunks))
                trace.update(phase="body_received")
                results.put(result)
        except urllib.error.HTTPError as error:
            trace.update(phase="http_error", status=error.code, headers_seconds=elapsed())
            # Read error bodies within the same deadline, including 429 evidence.
            try:
                detail = error.read(4096)
            except OSError:
                detail = b""
            finally:
                error.close()
            results.put(urllib.error.HTTPError(URL, error.code, "NVIDIA HTTP error", {}, io.BytesIO(detail)))
        except Exception as error:
            results.put(error)

    # urllib socket timeouts alone do not bound DNS or a trickling body.
    # This worker has no retry, file access or grade/quota mutation.
    threading.Thread(target=read, daemon=True).start()
    try:
        result = results.get(timeout=max(0, deadline - elapsed()))
    except queue.Empty:
        result = TimeoutError("diagnostic wall deadline reached")
    receipt = dict(trace, elapsed_seconds=elapsed(),
                   error=type(result).__name__ if isinstance(result, Exception) else None)
    atomic(path, receipt)
    print("Diagnostic transport", path, receipt["phase"], receipt["elapsed_seconds"], flush=True)
    if isinstance(result, http.client.HTTPException):
        raise OSError("incomplete HTTP response") from result
    if isinstance(result, Exception):
        raise result
    return result
