import json, ea465_live as live, ea465_vercel as g
name = "2023-sst-s2-q34__full_correct"
release = live.Release().routed("vercel")
base = live.LIVE
root = live.route_root(release, base)
prepared = release.prepare("pilot", name)
body = prepared[2]
binding = live.receipt("pilot", name, prepared)
inflight_path = root / "pilot/inflight" / (name + ".json")
print("inflight exists:", inflight_path.is_file())
if inflight_path.is_file():
    saved = json.loads(inflight_path.read_bytes())
    print("binding match:", saved == binding)
print("request digest:", __import__("production_v6", fromlist=["prod"]).digest(body))
# check response evidence
resp = json.loads((root / "pilot/responses" / (name + ".json")).read_bytes())
choice = resp["choices"][0]; msg = choice["message"]; u = resp["usage"]; d = u["completion_tokens_details"]
print("evidence:", choice.get("finish_reason"), repr(msg.get("content")), d.get("reasoning_tokens"), u["completion_tokens"], body["max_tokens"])
print("charge:", g.usage_cost(resp, body))
# ledger
ledger = g.load_budget()
ticket = f"{live.PIN}/{g.VERSION}/pilot/{name}"
print("ledger entry:", json.dumps(ledger.get(ticket), indent=2)[:500])