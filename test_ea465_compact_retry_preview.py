import ea465_compact_retry_preview as compact
import ea465_live as live
import pytest


def test_compact_request_preserves_question_rubric_and_candidate():
    release = live.Release().routed('beatapi')
    name = compact.CASE
    job, candidate, original, _ = release.prepare('pilot', name)
    prompt = compact.compact_prompt(release, name)
    assert release.audit.questions[job['question_id']]['question'] in prompt
    for step in release.audit.schemes[job['question_id']]['marking_scheme']:
        assert step['step'] in prompt
        assert f"{step['marks']} marks" in prompt
    assert candidate['answer'] in prompt
    assert 'exact substring of the candidate answer' in prompt
    assert 'do not infer an unseen diagram' in prompt
    assert 'chain-of-thought' in prompt
    assert len(prompt) < len(original['messages'][0]['content'])


def test_compact_body_is_free_route_only_and_does_not_change_v2():
    release = live.Release().routed('beatapi')
    body = compact.compact_body(release)
    assert compact.CONFIG_VERSION != live.beat.CONFIG_VERSION
    assert body['model'] == live.beat.MODEL
    assert body['temperature'] == 0 and body['stream'] is False
    assert body['max_tokens'] == 4096
    assert set(body) == {'model', 'messages', 'temperature', 'max_tokens', 'stream'}
    assert live.route_root(release, live.LIVE).name == live.beat.CONFIG_VERSION


def test_compact_preview_rejects_other_pilot_controls():
    release = live.Release().routed('beatapi')
    other = next(name for name in release.jobs['pilot'] if name != compact.CASE)
    with pytest.raises(ValueError, match='only the exhausted V2 control'):
        compact.compact_prompt(release, other)
