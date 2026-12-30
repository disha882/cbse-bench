import json
import pytest
import ea465_vercel_batch as adapter
import ea465_live as live


def test_adaptive_pilot_strict_replay(tmp_path):
    release = live.Release().routed("vercel")
    batches = list(adapter.plan(release, "pilot", list(release.jobs["pilot"]), {1,2,3,4,5}))
    assert sum(len(b["entries"]) for b in batches) == 20
    for batch in batches:
        evaluations = []
        for label, entry in zip(batch["labels"], batch["entries"]):
            saved = json.loads((live.LIVE/"pilot"/"completed"/(entry["name"]+".json")).read_bytes())
            case = json.loads(saved["grade"]["raw_judge_response"])["results"][0]
            evaluations.append(dict(case, question_id=label))
        response = dict(model=adapter.gateway.MODEL, choices=[dict(finish_reason="stop",
                        message=dict(content=json.dumps({"results":evaluations})))],
                        usage=dict(prompt_tokens=100,completion_tokens=100,total_tokens=200),
                        provider_metadata={"gateway":{"routing":{"finalProvider":"boundless"},"cost":"0.00003"}})
        grades, statuses = adapter.batching.grade_batch(release, "pilot", batch, response)
        assert all(g["production"]["judge_config"]["batch_size"] == len(grades) for g in grades)
        path = tmp_path/"pilot"/"completed"/(batch["batch_id"]+".json")
        live.atomic(path,dict(binding=batch["binding"],response=response,grades=grades,statuses=statuses))
    rows, sizes = adapter.replay(release,tmp_path,"pilot")
    assert len(rows) == 20
    with pytest.raises(ValueError, match="unvalidated"):
        adapter.replay(release,tmp_path,"pilot",{1})
    with pytest.raises(ValueError, match="teacher_approved_v1.json is missing"):
        adapter.gate(release,tmp_path)
