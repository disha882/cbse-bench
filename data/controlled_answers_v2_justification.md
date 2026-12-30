# Corrected controlled dataset v2


Source: `data/controlled_answers.json` (unchanged).


| case_id | old expected | new expected | new variant | justification |


|---|---:|---:|---|---|
| 2026-maths-s1-q27__full_correct | 3.0 | 1.0 | final_answer_only | Candidate states only the final ratio and intersection point; official scheme awards 1.0 for the final result, while full 3.0 requires the derivation steps. |
| 2024-maths-s2-q35__full_correct | 5.0 | 1.0 | final_answer_only | Candidate states only the final area; official scheme awards 1.0 for the final result, while full 5.0 requires all derivation steps. |
| 2024-science-s4-q27__full_correct | 3.0 | 2.0 | partial_two_steps | Candidate provides name and preparation (2 steps) but omits the reaction equation; official scheme awards 2.0. |
| 2024-english-s4-q1__full_correct | 10.0 | 1.0 | partial_part_i_only | Candidate answers only part (i); official scheme awards 1.0 for part (i), not full 10.0. |
| 2026-english-s2-q3__incorrect | 0.0 | 1.0 | contains_correct_subanswer | Candidate includes the correct sub-answer 'Several' for part (ii); official scheme awards 1.0. |
