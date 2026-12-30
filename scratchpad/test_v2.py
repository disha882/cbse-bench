# Append to test_ea465_vercel.py

def test_low_v2_config_payload_and_sha():
    import ea465_live as live
    config = "boundless_reasoning_low_v2"
    assert gateway.resolve_config(config) == config
    assert gateway.resolve_config("reasoning_low_v2") == config
    body = {"messages": [{"role": "user", "content": "x"}], "max_tokens": 4096}
    original = gateway.payload(body)
    assert original["max_tokens"] == 4096
    low = gateway.payload_for(body, config)
    assert low["reasoning_effort"] == "low"
    assert low["max_tokens"] == 4096
    assert gateway.config_sha(config) != gateway.config_sha("boundless_reasoning_low_v1")
    assert gateway.config_sha(config) == gateway.CONFIG_SHA[config]


def test_prompt_version_compatible():
    import production_v6 as prod
    import auto_marker as marker
    assert marker.PROMPT_VERSION == "auto_marker_v7_figure_and_grouped_credit"
    assert marker.PROMPT_VERSION in prod.COMPATIBLE_PROMPT_VERSIONS


def test_prompt_contains_figure_and_grouped_credit_rules():
    import auto_marker as marker
    scheme = {"marks": 4, "marking_scheme": [{"step": "x", "marks": 1}], "rules": []}
    question = {"question": "q", "marks": 4}
    prompt = marker.build_judge_prompt(question, scheme, "ans", marker.build_items(scheme))
    assert "Do not award a figure, diagram, construction" in prompt
    assert "grouped marking-scheme components" in prompt
    batch_prompt = marker.build_batch_judge_prompt([{"question": question, "scheme": scheme, "candidate": "ans", "items": marker.build_items(scheme)}])
    assert "Do not award a figure, diagram, construction" in batch_prompt
    assert "grouped marking-scheme components" in batch_prompt
