# EA-465 control adjudication ? 22 December 2026 (v1)

Five saved pilot outcomes are presented below. No marks, labels, teacher decisions, responses, or grades were changed. The 2026 held-out split is not involved.

For each control, decide the official mark and whether the explicit manual-review concern can be resolved. Record teacher name, date, rationale and approval reference in a separate signed decision artifact; do not edit this evidence packet.

## Vercel V3: `2022-maths-s3-q12__full_correct`

- Question ID: `2022-maths-s3-q12`; split: main control; maximum: **4**
- Original expected: **4.0**; awarded: **3.0**; checkpoint status: **manual_review**; review status: **manual_review**
- Saved teacher decision: **approved marks 3**
- Exact review issue: Judge explicitly marks the claimed figure as REVIEW: claim only. Awarded 3/4; existing teacher decision approves 3/4. Confirm whether this remains a review case or may be accepted under the exact figure criterion.
- Checkpoint: `data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/vercel/boundless_reasoning_low_v3_spans_v1/pilot/completed/2022-maths-s3-q12__full_correct.json`
- Checkpoint SHA-256: `d5d8d62b7f50067819e61d83beff23343ed6e3171dab9b28851eeb539183f047`
- Original response SHA-256: `8429ce64ebd9a44a204ac6416ef881533e208f03c4f7ad4aeae5ca8895a0a404`
- Candidate answer SHA-256: `69923f4f7216c31174b52ccc35496982396a32efdb0e605e6b318cf0957f1765`
- Official rubric SHA-256: `e7e19a1a5c899aeb7433100f5950f476496d1b33554a6a9f126bc0e0e028ca6c`
- Request/prompt SHA-256: `de58ea8440fc3abd417cbcdd82bec5aaf7ecd14a95560b26651b88da4c5c9fff` / `915a892645a265c5ef991ed8c261422229896ae57df4765bedd594d3ad4c9162`

**Original question**

A straight highway leads to the foot of a tower. A man standing at the top of the tower observes a car at an angle of depression of 30^\circ, which is approaching the foot of the tower with a uniform speed. Ten seconds later, the angle of depression of the car is found to be 60^\circ. Find the time taken by the car to reach the foot of the tower from this point.

**Candidate answer**

Correct figure. tan30 = h/(x+y) = 1/sqrt3, so x+y = sqrt3 h. tan60 = h/y = sqrt3, so h = sqrt3 y. Thus x = 2y. Since x is covered in 10 s, y is covered in 5 s. Time to reach foot = 5 s.

**Official CBSE marking scheme (exact frozen text)**

1. **1.0 mark(s)** ? \text{Correct Figure}
2. **1.0 mark(s)** ? \tan 30^\circ = \frac{h}{x + y} = \frac{1}{\sqrt{3}} \implies x + y = \sqrt{3}h \dots (i)
3. **1.0 mark(s)** ? \tan 60^\circ = \frac{h}{y} = \sqrt{3} \implies h = \sqrt{3}y \dots (ii)
4. **0.5 mark(s)** ? \text{Using (i) and (ii), } \frac{x + y}{\sqrt{3}} = \sqrt{3}y \implies x = 2y
5. **0.5 mark(s)** ? \text{Distance } x \text{ is covered in 10 sec. } \therefore \text{Distance } y \text{ is covered in 5 sec.} \therefore \text{Time taken by car to reach the foot of the tower is 5 sec}

Rules: `[{"part": "", "choice": "", "any_n": null, "cap": 4, "kind": ""}]`
Reference answer: 5 seconds

**Judge output by marking item**

- Item 0: awarded=False, awarded_marks=None, attempted=True, evidence='E0001'; reason: Only claims 'Correct figure'; no actual figure shown. REVIEW: claim only.
- Item 1: awarded=True, awarded_marks=1.0, attempted=True, evidence='E0001'; reason: tan30 = h/(x+y) = 1/√3, x+y = √3h shown.
- Item 2: awarded=True, awarded_marks=1.0, attempted=True, evidence='E0001'; reason: tan60 = h/y = √3, h = √3y shown.
- Item 3: awarded=True, awarded_marks=0.5, attempted=True, evidence='E0001'; reason: Derives x = 2y from both equations.
- Item 4: awarded=True, awarded_marks=0.5, attempted=True, evidence='E0001'; reason: x in 10 s implies y in 5 s; answer 5 s.

**Original raw judge JSON**

```json
{
  "results": [
    {
      "question_id": "CASE_1",
      "evaluations": [
        {
          "item": 0,
          "awarded": false,
          "awarded_marks": null,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "Only claims 'Correct figure'; no actual figure shown. REVIEW: claim only"
        },
        {
          "item": 1,
          "awarded": true,
          "awarded_marks": 1.0,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "tan30 = h/(x+y) = 1/√3, x+y = √3h shown"
        },
        {
          "item": 2,
          "awarded": true,
          "awarded_marks": 1.0,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "tan60 = h/y = √3, h = √3y shown"
        },
        {
          "item": 3,
          "awarded": true,
          "awarded_marks": 0.5,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "Derives x = 2y from both equations"
        },
        {
          "item": 4,
          "awarded": true,
          "awarded_marks": 0.5,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "x in 10 s implies y in 5 s; answer 5 s"
        }
      ]
    }
  ]
}
```

**Teacher decision requested:** Final marks ___ / 4; accept as valid / keep manual review ___; rationale and official criterion ___; teacher/date/reference ___.

## Vercel V3: `2023-maths-s1-q32__full_correct`

- Question ID: `2023-maths-s1-q32`; split: main control; maximum: **5**
- Original expected: **5.0**; awarded: **4.0**; checkpoint status: **manual_review**; review status: **manual_review**
- Saved teacher decision: **approved marks 4**
- Exact review issue: Judge gives partial credit because a figure/construction is claimed but not shown, explicitly requests REVIEW. Awarded 4/5; existing teacher decision approves 4/5. Confirm figure/construction treatment and whether the review flag may be resolved.
- Checkpoint: `data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/vercel/boundless_reasoning_low_v3_spans_v1/pilot/completed/2023-maths-s1-q32__full_correct.json`
- Checkpoint SHA-256: `dbbe0742020a6e16070a1186c8c613b5ff0bd1f5cb1adf4a567aba0af73cbc57`
- Original response SHA-256: `5f2416a66f288b9b3ccee06e3dd25d3155119293f974676f5dad8a24dcc68579`
- Candidate answer SHA-256: `8ba745e108678ea10af146c5e39a5ec22aa7f9b1a7993a19689ab80bd36b1653`
- Official rubric SHA-256: `7a35da54dbf2792387b9fca4ac33217e3674df63854b8bcf625affb32750c144`
- Request/prompt SHA-256: `b426348e2e74f1bc2c458354919b324b639e2131e7193f10215db6da69839a92` / `bbd97ee1464833364c88e664a831e64a5700889d2bd9503154ff592b19d796b1`

**Original question**

If a line is drawn parallel to one side of a triangle to intersect the other two sides at distinct points, prove that the other two sides are divided in the same ratio.

**Candidate answer**

Given triangle ABC with DE parallel BC. To prove: AD/DB = AE/EC. Construction and figure as required. Proof: angle ADE = angle ABC and angle AED = angle ACB, so triangle ADE ~ triangle ABC, hence AD/AB = AE/AC, which gives AD/DB = AE/EC.

**Official CBSE marking scheme (exact frozen text)**

1. **2.0 mark(s)** ? Correct Given, to prove, figure, construction
2. **3.0 mark(s)** ? Correct proof

Rules: `[{"part": "", "choice": "", "any_n": null, "cap": 5, "kind": ""}]`
Reference answer: Proof

**Judge output by marking item**

- Item 0: awarded=True, awarded_marks=1.0, attempted=True, evidence='E0001'; reason: Given and to prove stated correctly; figure/construction only claimed, not shown. REVIEW: partial credit split.
- Item 1: awarded=True, awarded_marks=3.0, attempted=True, evidence='E0001'; reason: Valid proof via similarity of ADE and ABC leading to AD/DB=AE/EC.

**Original raw judge JSON**

```json
{
  "results": [
    {
      "question_id": "CASE_1",
      "evaluations": [
        {
          "item": 0,
          "awarded": true,
          "awarded_marks": 1.0,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "Given and to prove stated correctly; figure/construction only claimed, not shown. REVIEW: partial credit split"
        },
        {
          "item": 1,
          "awarded": true,
          "awarded_marks": 3.0,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "Valid proof via similarity of ADE and ABC leading to AD/DB=AE/EC"
        }
      ]
    }
  ]
}
```

**Teacher decision requested:** Final marks ___ / 5; accept as valid / keep manual review ___; rationale and official criterion ___; teacher/date/reference ___.

## Vercel V3: `2024-science-s4-q27__incorrect`

- Question ID: `2024-science-s4-q27`; split: main control; maximum: **3**
- Original expected: **0.0**; awarded: **0.0**; checkpoint status: **manual_review**; review status: **manual_review**
- Saved teacher decision: **no saved teacher decision for this control**
- Exact review issue: Judge gives 0 but explicitly flags REVIEW: partial credit possible for gypsum heating despite the candidate stating 500 K rather than the scheme temperature 373 K. Decide whether any mark is permitted by the official step.
- Checkpoint: `data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/vercel/boundless_reasoning_low_v3_spans_v1/pilot/completed/2024-science-s4-q27__incorrect.json`
- Checkpoint SHA-256: `4ecd874dbc9ae92f287a3614da23fed983a1e19bcd0dc721399d5e4df54f45cd`
- Original response SHA-256: `1453b2401dcfbab53b7792ebd3c48d7f3949b2dc33b757f907536257b14ea1f3`
- Candidate answer SHA-256: `de291b0a707311e4cccdf7d21977dbb829dcebce0b64bfad4ac4f32d13b1d395`
- Official rubric SHA-256: `7810c69dc5faa6e044bd5940682d93d58cadbe78204dd630113a6adc272214fe`
- Request/prompt SHA-256: `83a8785c32333ce43aba4c1a530477b82ed5d72e79e61608be6e4c0b15e8e29a` / `6ad066a070c58fdb88c38c7ce6387e85445b6d870d1d48a019b83de969c816f3`

**Original question**

Write the common name and the chemical name of the compound $\text{CaSO}_4 \cdot \frac{1}{2}\text{H}_2\text{O}$. Write the method of its preparation. Give chemical equation for the reaction, when water reacts with $\text{CaSO}_4 \cdot \frac{1}{2}\text{H}_2\text{O}$.

**Candidate answer**

Plaster of Paris; Calcium sulphate dihydrate; prepared by heating gypsum at 500 K.

**Official CBSE marking scheme (exact frozen text)**

1. **1.0 mark(s)** ? Plaster of Paris; Calcium sulphate hemihydrate
2. **1.0 mark(s)** ? Prepared from gypsum ($\text{CaSO}_4 \cdot 2\text{H}_2\text{O}$) by heating it at 373K
3. **1.0 mark(s)** ? $\text{CaSO}_4 \cdot \frac{1}{2}\text{H}_2\text{O} + 1\frac{1}{2}\text{H}_2\text{O} \rightarrow \text{CaSO}_4 \cdot 2\text{H}_2\text{O}$

Rules: `[{"part": "", "choice": "", "any_n": null, "cap": 3.0, "kind": ""}]`
Reference answer: Plaster of Paris / Calcium sulphate hemihydrate; prepared by heating gypsum at 373K; reaction with water forms gypsum.

**Judge output by marking item**

- Item 0: awarded=False, awarded_marks=None, attempted=True, evidence='E0001'; reason: Common name correct but chemical name given as dihydrate, not hemihydrate; both required for the mark..
- Item 1: awarded=False, awarded_marks=None, attempted=True, evidence='E0001'; reason: Heating gypsum stated but temperature given as 500 K, not 373 K; REVIEW: partial credit possible..
- Item 2: awarded=False, awarded_marks=None, attempted=False, evidence=None; reason: No equation for reaction with water provided..

**Original raw judge JSON**

```json
{
  "results": [
    {
      "question_id": "CASE_1",
      "evaluations": [
        {
          "item": 0,
          "awarded": false,
          "awarded_marks": null,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "Common name correct but chemical name given as dihydrate, not hemihydrate; both required for the mark."
        },
        {
          "item": 1,
          "awarded": false,
          "awarded_marks": null,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "Heating gypsum stated but temperature given as 500 K, not 373 K; REVIEW: partial credit possible."
        },
        {
          "item": 2,
          "awarded": false,
          "awarded_marks": null,
          "attempted": false,
          "evidence_id": null,
          "reason": "No equation for reaction with water provided."
        }
      ]
    }
  ]
}
```

**Teacher decision requested:** Final marks ___ / 3; accept as valid / keep manual review ___; rationale and official criterion ___; teacher/date/reference ___.

## Vercel V3: `2022-sst-s1-q7__incorrect`

- Question ID: `2022-sst-s1-q7`; split: main control; maximum: **3**
- Original expected: **0.0**; awarded: **0.0**; checkpoint status: **manual_review**; review status: **manual_review**
- Saved teacher decision: **no saved teacher decision for this control**
- Exact review issue: Judge gives 0 but explicitly flags REVIEW for a general statement about colonial discouragement against the scheme's specific folklore/nationalism points and other-relevant allowance. Decide whether the statement merits a scheme point.
- Checkpoint: `data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/vercel/boundless_reasoning_low_v3_spans_v1/pilot/completed/2022-sst-s1-q7__incorrect.json`
- Checkpoint SHA-256: `306cefbfcab23f1ab7ab0a757c73ebc7c2f6adda641c5f83e6d7897ab6b3b864`
- Original response SHA-256: `c1a4e33f5a5d05122ade3d7f1ee8b679b835288e252bb24394009d9960fbf93f`
- Candidate answer SHA-256: `e06e75ca91440d05ffe98c28ab5d1e520907d93c827d6ac548c96a341344f047`
- Official rubric SHA-256: `60fe2600323d234721eb8b5ef7c540b48dd298ec631f6db2a4178ae598125dde`
- Request/prompt SHA-256: `ceb7bb9a7269a60dce095a91a392470d3da24e176f6378c182b039f4551a6999` / `ad65dcb4a9307b20b44d74b85fba7703af99dec7a4cac5b03c76a73878aee579`

**Original question**

“It was essential to preserve folk tradition in order to discover one’s national identity and restore a sense of pride in one’s past.” Support the statement in reference to India.

**Candidate answer**

Folk traditions were discouraged during colonial rule.

**Official CBSE marking scheme (exact frozen text)**

1. **1.0 mark(s)** ? Idea of Nationalism was based on the revival of Indian folk lore.
2. **1.0 mark(s)** ? Folk tales, folk songs and legends were sung by bards.
3. **1.0 mark(s)** ? Rabindernath Tagore collected ballads, rhymes and myths.
4. **1.0 mark(s)** ? In Madras, Natesa Shastri published massive four volume collection of Tamil folk tales (The Folklore of Southern India).
5. **1.0 mark(s)** ? Folklore was considered as manifestation of people’s real thought and characteristics.
6. **1.0 mark(s)** ? Many Indian tried to instil a sense of pride in the Indian folk history.

Rules: `[{"part": "", "choice": "", "any_n": 3, "cap": 3.0, "kind": ""}]`
Reference answer: Preserving folklore revived national identity, with leaders like Rabindranath Tagore and Natesa Sastri collecting tales to restore pride in India's heritage.

**Judge output by marking item**

- Item 0: awarded=False, awarded_marks=None, attempted=False, evidence=None; reason: No mention of nationalism based on revival of folklore.
- Item 1: awarded=False, awarded_marks=None, attempted=False, evidence=None; reason: Bards singing folk tales/songs/legends not stated.
- Item 2: awarded=False, awarded_marks=None, attempted=False, evidence=None; reason: Tagore collecting ballads not mentioned.
- Item 3: awarded=False, awarded_marks=None, attempted=False, evidence=None; reason: Natesa Shastri not mentioned.
- Item 4: awarded=False, awarded_marks=None, attempted=False, evidence=None; reason: Folklore as manifestation of people's thoughts not stated.
- Item 5: awarded=False, awarded_marks=None, attempted=False, evidence=None; reason: Instilling pride in folk history not explained.
- Item 6: awarded=False, awarded_marks=None, attempted=True, evidence='E0001'; reason: REVIEW: Only a general claim about colonial discouragement; no scheme point explained.

**Original raw judge JSON**

```json
{
  "results": [
    {
      "question_id": "CASE_1",
      "evaluations": [
        {
          "item": 0,
          "awarded": false,
          "awarded_marks": null,
          "attempted": false,
          "evidence_id": null,
          "reason": "No mention of nationalism based on revival of folklore"
        },
        {
          "item": 1,
          "awarded": false,
          "awarded_marks": null,
          "attempted": false,
          "evidence_id": null,
          "reason": "Bards singing folk tales/songs/legends not stated"
        },
        {
          "item": 2,
          "awarded": false,
          "awarded_marks": null,
          "attempted": false,
          "evidence_id": null,
          "reason": "Tagore collecting ballads not mentioned"
        },
        {
          "item": 3,
          "awarded": false,
          "awarded_marks": null,
          "attempted": false,
          "evidence_id": null,
          "reason": "Natesa Shastri not mentioned"
        },
        {
          "item": 4,
          "awarded": false,
          "awarded_marks": null,
          "attempted": false,
          "evidence_id": null,
          "reason": "Folklore as manifestation of people's thoughts not stated"
        },
        {
          "item": 5,
          "awarded": false,
          "awarded_marks": null,
          "attempted": false,
          "evidence_id": null,
          "reason": "Instilling pride in folk history not explained"
        },
        {
          "item": 6,
          "awarded": false,
          "awarded_marks": null,
          "attempted": true,
          "evidence_id": "E0001",
          "reason": "REVIEW: Only a general claim about colonial discouragement; no scheme point explained"
        }
      ]
    }
  ]
}
```

**Teacher decision requested:** Final marks ___ / 3; accept as valid / keep manual review ___; rationale and official criterion ___; teacher/date/reference ___.

## NVIDIA V7: `2023-maths-s1-q32__full_correct`

- Question ID: `2023-maths-s1-q32`; split: main control; maximum: **5**
- Original expected: **5.0**; awarded: **3.0**; checkpoint status: **valid**; review status: **ok**
- Saved teacher decision: **awaiting_teacher**
- Exact review issue: Saved NVIDIA result is 3/5 against original control label 5/5. Judge did not award the figure/construction component because no figure is supplied. Teacher decision artifact remains awaiting_teacher; independently decide exact figure/construction credit.
- Checkpoint: `data/grades/ea465_v7_live/92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22/pilot/completed/2023-maths-s1-q32__full_correct.json`
- Checkpoint SHA-256: `2106798c3fa5f4a574ae377797878fce8858fa89050c6ddea7f346a69f7628af`
- Original response SHA-256: `df1fcd3da82babb19c5f51433ea64c5ca3c554c758c4efe38e8c47ac62b8447c`
- Candidate answer SHA-256: `8ba745e108678ea10af146c5e39a5ec22aa7f9b1a7993a19689ab80bd36b1653`
- Official rubric SHA-256: `7a35da54dbf2792387b9fca4ac33217e3674df63854b8bcf625affb32750c144`
- Request/prompt SHA-256: `589853b29afee64ac4222177d16d40b50b22c7bf7b716f7a8290b7d2f36251b0` / `655c0841a91f43d173e16f8bf7bdfb0160123bec202dad19f070c762d14a9360`

**Original question**

If a line is drawn parallel to one side of a triangle to intersect the other two sides at distinct points, prove that the other two sides are divided in the same ratio.

**Candidate answer**

Given triangle ABC with DE parallel BC. To prove: AD/DB = AE/EC. Construction and figure as required. Proof: angle ADE = angle ABC and angle AED = angle ACB, so triangle ADE ~ triangle ABC, hence AD/AB = AE/AC, which gives AD/DB = AE/EC.

**Official CBSE marking scheme (exact frozen text)**

1. **2.0 mark(s)** ? Correct Given, to prove, figure, construction
2. **3.0 mark(s)** ? Correct proof

Rules: `[{"part": "", "choice": "", "any_n": null, "cap": 5, "kind": ""}]`
Reference answer: Proof

**Judge output by marking item**

- Item 0: awarded=False, awarded_marks=0, attempted=True, evidence='Given triangle ABC with DE parallel BC. To prove: AD/DB = AE/EC. Construction and figure as required.'; reason: Given and to prove stated, but no actual figure or construction is shown, only an assertion..
- Item 1: awarded=True, awarded_marks=3, attempted=True, evidence='angle ADE = angle ABC and angle AED = angle ACB, so triangle ADE ~ triangle ABC, hence AD/AB = AE/AC, which gives AD/DB = AE/EC.'; reason: Valid similarity proof correctly deriving the Basic Proportionality Theorem..

**Original raw judge JSON**

```json
{
  "results": [
    {
      "question_id": "CASE_1",
      "evaluations": [
        {
          "item": 0,
          "awarded": false,
          "awarded_marks": 0,
          "attempted": true,
          "evidence": "Given triangle ABC with DE parallel BC. To prove: AD/DB = AE/EC. Construction and figure as required.",
          "reason": "Given and to prove stated, but no actual figure or construction is shown, only an assertion."
        },
        {
          "item": 1,
          "awarded": true,
          "awarded_marks": 3,
          "attempted": true,
          "evidence": "angle ADE = angle ABC and angle AED = angle ACB, so triangle ADE ~ triangle ABC, hence AD/AB = AE/AC, which gives AD/DB = AE/EC.",
          "reason": "Valid similarity proof correctly deriving the Basic Proportionality Theorem."
        }
      ]
    }
  ]
}
```

**Teacher decision requested:** Final marks ___ / 5; accept as valid / keep manual review ___; rationale and official criterion ___; teacher/date/reference ___.

