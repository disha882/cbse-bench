# Teacher decision: 2023 Mathematics Q32

## Bound answer

> Given triangle ABC with DE parallel BC. To prove: AD/DB = AE/EC. Construction and figure as required. Proof: angle ADE = angle ABC and angle AED = angle ACB, so triangle ADE ~ triangle ABC, hence AD/AB = AE/AC, which gives AD/DB = AE/EC.

This is the exact text bound to the completed NVIDIA record. The saved candidate has no diagram or construction attachment. The phrase “Construction and figure as required” does not itself show a figure.

## Official marking scheme

CBSE Mathematics Standard, paper 041/30/1/1, question 32, marking-scheme page 14:

| Official marking point | Marks |
| --- | ---: |
| Correct Given, to prove, figure, construction | 2 |
| Correct proof | 3 |

The official scheme provides no sub-allocation for the first 2-mark point.

## Saved NVIDIA result

| Marking point | NVIDIA award | Saved evidence/reason |
| --- | ---: | --- |
| Given, to prove, figure, construction | 0/2 | Quotes the given/target/“Construction and figure as required” text; reason: no actual figure or construction is shown. |
| Proof | 3/3 | Quotes the similarity proof and accepts the resulting ratio. |
| **Total** | **3/5** | Valid, complete JSON response; no transport error or truncation. |

## Required teacher decision

1. Confirm that you reviewed the exact bound answer above and that no diagram/construction is present in this candidate snapshot.
2. Award a score from 0 to 2 for the combined setup/figure/construction marking point. If awarding partial marks, explain the division using the official scheme; the source does not provide one.
3. Confirm the proof score (the saved NVIDIA response awards 3/3) and total the two official points.
4. Sign and date the versioned `teacher_decision_v1_1.json` record. This is an approval of an independent human score, not an instruction to make the pilot pass.

### Likely evidence-based outcome

If you judge that the missing figure/construction earns no credit and the proof earns all 3 marks, approve **0/2 + 3/3 = 3/5**. That would establish that the original 5/5 expected control label was too high for this exact text-only answer. Offline revalidation can then pass against the teacher-approved 3/5 score while preserving the original 5/5 control and saved 3/5 NVIDIA grade.

If you award 4/5 or 5/5, the unchanged NVIDIA score remains a mismatch and production stays blocked. If a figure existed in the source but was dropped before this exact candidate snapshot, mark the source candidate invalid; the existing grade cannot be accepted for the missing media.

## Hash binding

The JSON approval template binds the decision to the V7 snapshot, control, answer, rubric, completed record, and raw judge response. The offline command replays all 20 saved V7 responses through the existing strict V7 parser and evidence validator. It makes no API request and writes no grade or label overlay.
