import json, ea465_live as live, ea465_vercel as g
release = live.Release().routed("vercel")
for name in ["2023-maths-s1-q32__full_correct", "2023-sst-s2-q34__full_correct"]:
    prepared = release.prepare("pilot", name)
    body0 = prepared[2]
    print("case:", name, "base max_tokens:", body0["max_tokens"], "prompt chars:", len(body0["messages"][0]["content"]))
    for cfg in ["boundless_reasoning_low_v1", "boundless_output8192_v1"]:
        body, est = g.retry_body(prepared, cfg)
        print("  ", cfg, "max_tokens:", body["max_tokens"], "reasoning_effort:", body.get("reasoning_effort"), "reserved_nanodollars:", g.reserve_cost(body), "estimated_tokens:", est)