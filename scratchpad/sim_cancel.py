import sys, tempfile, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_model as rm

td = tempfile.mkdtemp()
bench = Path(td)/"b.jsonl"
bench.write_text(json.dumps({"id":"q1","marks":1,"question":"hi"})+"\n", encoding="utf-8")
out = Path(td)/"out"
calls={"n":0}
def fake_provider(*a, **k):
    calls["n"]+=1
    return {"provider":"groq","protocol":"openai-compatible","model_id":"m","answer":None,"latency_ms":None,
            "token_usage":{"prompt":None,"completion":None,"total":None},"status":"error","error":"Rate limit reached TPM","attempt":1,
            "finish_reason":None,"http_status":429,"request_id":None,"base_url":None,"reasoning_effort":None}
rm.run_one_provider = fake_provider
def boom(x):
    raise KeyboardInterrupt
rm.time.sleep = boom
try:
    rc = rm.main(["--benchmark",str(bench),"--out-dir",str(out),"--provider","groq","--model","m",
                  "--auto-rate-limit-recovery","--max-retries","1","--sleep","0",
                  "--budget-usd","1","--price-input-per-1m","0","--price-output-per-1m","0"])
    print("rc",rc)
except KeyboardInterrupt:
    print("KeyboardInterrupt propagated")
print("calls",calls["n"])
