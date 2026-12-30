# Teacher adjudication request — V2 control v1

**Control:** `2022-maths-s3-q12__full_correct`  
**Question:** 2022 Maths Series 3, Q12  
**Control label:** 4/4 (verified V5 label; unchanged)  
**V2 GLM result:** 3/4, `manual_review`; pilot mismatch.

## Official question and scheme

A car approaches the foot of a tower at uniform speed. From the tower top its angle of depression changes from 30° to 60° after 10 seconds. Find the time from the second observation until it reaches the tower.

The 4-mark scheme allocates 1 mark for a correct figure; 1 mark each for the tan 30° and tan 60° relations; 0.5 for deriving x = 2y; and 0.5 for the 5-second conclusion.

## Control answer as stored

> Correct figure. tan30 = h/(x+y) = 1/sqrt3, so x+y = sqrt3 h. tan60 = h/y = sqrt3, so h = sqrt3 y. Thus x = 2y. Since x is covered in 10 s, y is covered in 5 s. Time to reach foot = 5 s.

The saved answer contains a textual claim that the figure is correct, but no figure/image payload is present in the control answer.

## Judge evidence

The saved raw GLM response awards 0 for “Correct Figure” and flags review because the figure is claimed but not shown; it awards all other steps, totaling 3/4. The grade is `manual_review` and the pilot mismatch is preserved. Raw response and accepted record remain untouched in the V2 pilot directory.

## Decision requested

Please determine whether the verified 4/4 control label assumes a figure omitted from the stored answer, whether the figure mark is available from another original control artifact, or whether the control should be marked ambiguous for a future version. Do not infer a figure from the text claim. Any approved correction must be a new versioned control record; do not edit the existing label or pilot result.
