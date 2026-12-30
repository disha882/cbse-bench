# V3 Pilot Controls — Independent Teacher Review Pack

**Config:** `boundless_reasoning_low_v3_spans_v1`  
**Snapshot:** `92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22`  
**Instructions:** Review each of the 4 controls below independently. Do **not** treat judge marks or template defaults as pre-approved. Once reviewed, record your decisions in `teacher_review_approved_v1.json` (using `teacher_review_template_v1.json` as the schema).

---
## Control 1: `2022-maths-s3-q12__full_correct`

- **Question ID:** `2022-maths-s3-q12` | **Subject:** `maths` | **Type:** `long` | **Max Marks:** `4`
- **Control SHA-256:** `da2711bd9985c45609b636f273a9cce9e8304b1c3170e03f884eac9e5605c41e`
- **Response SHA-256:** `8429ce64ebd9a44a204ac6416ef881533e208f03c4f7ad4aeae5ca8895a0a404`

### Complete Question

A straight highway leads to the foot of a tower. A man standing at the top of the tower observes a car at an angle of depression of 30^\circ, which is approaching the foot of the tower with a uniform speed. Ten seconds later, the angle of depression of the car is found to be 60^\circ. Find the time taken by the car to reach the foot of the tower from this point.

### Official Marking Scheme

**Reference Answer:** 5 seconds

1. **[1.0 mark(s)]** \text{Correct Figure}
2. **[1.0 mark(s)]** \tan 30^\circ = \frac{h}{x + y} = \frac{1}{\sqrt{3}} \implies x + y = \sqrt{3}h \dots (i)
3. **[1.0 mark(s)]** \tan 60^\circ = \frac{h}{y} = \sqrt{3} \implies h = \sqrt{3}y \dots (ii)
4. **[0.5 mark(s)]** \text{Using (i) and (ii), } \frac{x + y}{\sqrt{3}} = \sqrt{3}y \implies x = 2y
5. **[0.5 mark(s)]** \text{Distance } x \text{ is covered in 10 sec. } \therefore \text{Distance } y \text{ is covered in 5 sec.} \therefore \text{Time taken by car to reach the foot of the tower is 5 sec}

**Scheme Rules:** [{'part': '', 'choice': '', 'any_n': None, 'cap': 4, 'kind': ''}]

### Full Candidate Answer

```text
Correct figure. tan30 = h/(x+y) = 1/sqrt3, so x+y = sqrt3 h. tan60 = h/y = sqrt3, so h = sqrt3 y. Thus x = 2y. Since x is covered in 10 s, y is covered in 5 s. Time to reach foot = 5 s.
```

### Judge Result (`zai/glm-5.3-flash`, `boundless_reasoning_low_v3_spans_v1`)

- **Review Status:** `manual_review`
- **Awarded Marks:** `3.0 / 4.0`
- **Per-Step Evaluation:**
  - Step 0: awarded=`False` (`0.0/1.0`) — \text{Correct Figure} | evidence: ``
  - Step 1: awarded=`True` (`1.0/1.0`) — \tan 30^\circ = \frac{h}{x + y} = \frac{1}{\sqrt{3}} \implies x + y = \sqrt{3}h \dots (i) | evidence: ``
  - Step 2: awarded=`True` (`1.0/1.0`) — \tan 60^\circ = \frac{h}{y} = \sqrt{3} \implies h = \sqrt{3}y \dots (ii) | evidence: ``
  - Step 3: awarded=`True` (`0.5/0.5`) — \text{Using (i) and (ii), } \frac{x + y}{\sqrt{3}} = \sqrt{3}y \implies x = 2y | evidence: ``
  - Step 4: awarded=`True` (`0.5/0.5`) — \text{Distance } x \text{ is covered in 10 sec. } \therefore \text{Distance } y \text{ is covered in 5 sec.} \therefore \text{Time taken by car to reach the foot of the tower is 5 sec} | evidence: ``

### Independent Reviewer Decision (Fill In)

- **Approved Marks:** `_____`
- **Approved Review Status (`valid` / `manual_review`):** `_____`
- **Reviewer Name:** `_____`
- **Approval Reference:** `_____`
- **Rationale:**

> _[Write independent rationale here]_

---
## Control 2: `2022-sst-s1-q7__incorrect`

- **Question ID:** `2022-sst-s1-q7` | **Subject:** `sst` | **Type:** `short` | **Max Marks:** `3`
- **Control SHA-256:** `7ab67f24c8cda370f9f3542e205f08c362bd7114308f3c1f6f9aa3f79b103878`
- **Response SHA-256:** `c1a4e33f5a5d05122ade3d7f1ee8b679b835288e252bb24394009d9960fbf93f`

### Complete Question

“It was essential to preserve folk tradition in order to discover one’s national identity and restore a sense of pride in one’s past.” Support the statement in reference to India.

### Official Marking Scheme

**Reference Answer:** Preserving folklore revived national identity, with leaders like Rabindranath Tagore and Natesa Sastri collecting tales to restore pride in India's heritage.

1. **[1.0 mark(s)]** Idea of Nationalism was based on the revival of Indian folk lore.
2. **[1.0 mark(s)]** Folk tales, folk songs and legends were sung by bards.
3. **[1.0 mark(s)]** Rabindernath Tagore collected ballads, rhymes and myths.
4. **[1.0 mark(s)]** In Madras, Natesa Shastri published massive four volume collection of Tamil folk tales (The Folklore of Southern India).
5. **[1.0 mark(s)]** Folklore was considered as manifestation of people’s real thought and characteristics.
6. **[1.0 mark(s)]** Many Indian tried to instil a sense of pride in the Indian folk history.

**Scheme Rules:** [{'part': '', 'choice': '', 'any_n': 3, 'cap': 3.0, 'kind': ''}]

### Full Candidate Answer

```text
Folk traditions were discouraged during colonial rule.
```

### Judge Result (`zai/glm-5.3-flash`, `boundless_reasoning_low_v3_spans_v1`)

- **Review Status:** `manual_review`
- **Awarded Marks:** `0.0 / 3.0`
- **Per-Step Evaluation:**
  - Step 0: awarded=`False` (`0.0/1.0`) — Idea of Nationalism was based on the revival of Indian folk lore. | evidence: ``
  - Step 1: awarded=`False` (`0.0/1.0`) — Folk tales, folk songs and legends were sung by bards. | evidence: ``
  - Step 2: awarded=`False` (`0.0/1.0`) — Rabindernath Tagore collected ballads, rhymes and myths. | evidence: ``
  - Step 3: awarded=`False` (`0.0/1.0`) — In Madras, Natesa Shastri published massive four volume collection of Tamil folk tales (The Folklore of Southern India). | evidence: ``
  - Step 4: awarded=`False` (`0.0/1.0`) — Folklore was considered as manifestation of people’s real thought and characteristics. | evidence: ``
  - Step 5: awarded=`False` (`0.0/1.0`) — Many Indian tried to instil a sense of pride in the Indian folk history. | evidence: ``

### Independent Reviewer Decision (Fill In)

- **Approved Marks:** `_____`
- **Approved Review Status (`valid` / `manual_review`):** `_____`
- **Reviewer Name:** `_____`
- **Approval Reference:** `_____`
- **Rationale:**

> _[Write independent rationale here]_

---
## Control 3: `2023-maths-s1-q32__full_correct`

- **Question ID:** `2023-maths-s1-q32` | **Subject:** `maths` | **Type:** `long` | **Max Marks:** `5`
- **Control SHA-256:** `fd3071f3c7473ee31e134af0c8fcae6c1d35f065fe49e30cf2cc28692f66de34`
- **Response SHA-256:** `5f2416a66f288b9b3ccee06e3dd25d3155119293f974676f5dad8a24dcc68579`

### Complete Question

If a line is drawn parallel to one side of a triangle to intersect the other two sides at distinct points, prove that the other two sides are divided in the same ratio.

### Official Marking Scheme

**Reference Answer:** Proof

1. **[2.0 mark(s)]** Correct Given, to prove, figure, construction
2. **[3.0 mark(s)]** Correct proof

**Scheme Rules:** [{'part': '', 'choice': '', 'any_n': None, 'cap': 5, 'kind': ''}]

### Full Candidate Answer

```text
Given triangle ABC with DE parallel BC. To prove: AD/DB = AE/EC. Construction and figure as required. Proof: angle ADE = angle ABC and angle AED = angle ACB, so triangle ADE ~ triangle ABC, hence AD/AB = AE/AC, which gives AD/DB = AE/EC.
```

### Judge Result (`zai/glm-5.3-flash`, `boundless_reasoning_low_v3_spans_v1`)

- **Review Status:** `manual_review`
- **Awarded Marks:** `4.0 / 5.0`
- **Per-Step Evaluation:**
  - Step 0: awarded=`True` (`1.0/2.0`) — Correct Given, to prove, figure, construction | evidence: ``
  - Step 1: awarded=`False` (`0.0/3.0`) — Correct proof | evidence: ``

### Independent Reviewer Decision (Fill In)

- **Approved Marks:** `_____`
- **Approved Review Status (`valid` / `manual_review`):** `_____`
- **Reviewer Name:** `_____`
- **Approval Reference:** `_____`
- **Rationale:**

> _[Write independent rationale here]_

---
## Control 4: `2024-science-s4-q27__incorrect`

- **Question ID:** `2024-science-s4-q27` | **Subject:** `science` | **Type:** `short` | **Max Marks:** `3`
- **Control SHA-256:** `c395c913cf40466a25c145b34387146a1f670e115f1d612b4a1a74f162f64a46`
- **Response SHA-256:** `1453b2401dcfbab53b7792ebd3c48d7f3949b2dc33b757f907536257b14ea1f3`

### Complete Question

Write the common name and the chemical name of the compound $\text{CaSO}_4 \cdot \frac{1}{2}\text{H}_2\text{O}$. Write the method of its preparation. Give chemical equation for the reaction, when water reacts with $\text{CaSO}_4 \cdot \frac{1}{2}\text{H}_2\text{O}$.

### Official Marking Scheme

**Reference Answer:** Plaster of Paris / Calcium sulphate hemihydrate; prepared by heating gypsum at 373K; reaction with water forms gypsum.

1. **[1.0 mark(s)]** Plaster of Paris; Calcium sulphate hemihydrate
2. **[1.0 mark(s)]** Prepared from gypsum ($\text{CaSO}_4 \cdot 2\text{H}_2\text{O}$) by heating it at 373K
3. **[1.0 mark(s)]** $\text{CaSO}_4 \cdot \frac{1}{2}\text{H}_2\text{O} + 1\frac{1}{2}\text{H}_2\text{O} \rightarrow \text{CaSO}_4 \cdot 2\text{H}_2\text{O}$

**Scheme Rules:** [{'part': '', 'choice': '', 'any_n': None, 'cap': 3.0, 'kind': ''}]

### Full Candidate Answer

```text
Plaster of Paris; Calcium sulphate dihydrate; prepared by heating gypsum at 500 K.
```

### Judge Result (`zai/glm-5.3-flash`, `boundless_reasoning_low_v3_spans_v1`)

- **Review Status:** `manual_review`
- **Awarded Marks:** `0.0 / 3.0`
- **Per-Step Evaluation:**
  - Step 0: awarded=`False` (`0.0/1.0`) — Plaster of Paris; Calcium sulphate hemihydrate | evidence: ``
  - Step 1: awarded=`False` (`0.0/1.0`) — Prepared from gypsum ($\text{CaSO}_4 \cdot 2\text{H}_2\text{O}$) by heating it at 373K | evidence: ``
  - Step 2: awarded=`False` (`0.0/1.0`) — $\text{CaSO}_4 \cdot \frac{1}{2}\text{H}_2\text{O} + 1\frac{1}{2}\text{H}_2\text{O} \rightarrow \text{CaSO}_4 \cdot 2\text{H}_2\text{O}$ | evidence: ``

### Independent Reviewer Decision (Fill In)

- **Approved Marks:** `_____`
- **Approved Review Status (`valid` / `manual_review`):** `_____`
- **Reviewer Name:** `_____`
- **Approval Reference:** `_____`
- **Rationale:**

> _[Write independent rationale here]_
