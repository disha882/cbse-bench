# Teacher adjudication request: 2023 Maths Series 1 Q32

**Purpose:** Resolve the sole NVIDIA V7 controlled-pilot mismatch. This note does not alter the 20 completed pilot records, the GLM grade, or the expected control label.

## Bound evidence

- Control: `2023-maths-s1-q32__full_correct`
- Expected control score: **5/5**. The source control row is marked `verified`; it has `teacher_approved: false` and says the given/figure/construction and proof are satisfied.
- NVIDIA V7 grade: **3/5**, status `valid`, finish reason `stop`, no transport or response error.
- Candidate answer SHA-256: `8ba745e108678ea10af146c5e39a5ec22aa7f9b1a7993a19689ab80bd36b1653`
- Rubric SHA-256: `7a35da54dbf2792387b9fca4ac33217e3674df63854b8bcf625affb32750c144`
- Raw GLM response SHA-256: `54fe3bd7f44f646a45e3c870bd727b526347a5899b316daa25dd8c5500b008f8`

## CBSE scheme and step comparison

The official CBSE marking scheme for paper `041/30/1/1`, page 14, assigns:

| Marking point | Scheme marks | Control expects | NVIDIA awards |
| --- | ---: | ---: | ---: |
| Correct Given, to prove, figure, construction | 2 | 2 | 0 |
| Correct proof | 3 | 3 | 3 |

The candidate states the triangle and target ratio, then says “Construction and figure as required.” It provides no actual figure or construction in the saved answer. The raw GLM response cites that exact sentence and withholds the first 2-mark block; it recognizes the similarity proof and awards all 3 proof marks.

The extracted rubric text matches the PDF. Its auxiliary `has_figure` field is `false` even though the marking-point text names a figure; this metadata inconsistency did not remove the figure requirement from the prompt or the raw response.

## Teacher decision requested

1. Was a diagram or construction present in the original control source but omitted from the answer snapshot? If so, confirm the missing-media provenance before judging the model.
2. If no diagram was present, does the statement “Construction and figure as required” earn any of the 2 bundled marks? The official scheme does not split those 2 marks among “Given,” “to prove,” “figure,” and “construction.” Please specify whether the combined block is all-or-nothing or how partial marks should be assigned.
3. Based on that decision, is the 5/5 control label correct for this exact answer?

**Assessment pending teacher:** The result is not evidence of JSON parsing or truncation failure. The proof score is supported. The mismatch most likely reflects an over-high control label or an unresolved partial-credit interpretation for the bundled 2-mark item; a judge under-award remains possible if the teacher considers the verbal setup sufficient. Keep the existing 5/5 label unchanged until the teacher decision is recorded in a new control version.
