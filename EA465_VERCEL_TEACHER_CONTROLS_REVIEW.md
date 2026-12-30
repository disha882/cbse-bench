# Vercel EA-465 Teacher Validation Controls

This file supports genuine independent teacher approval. It does not contain an approval.

## Controls

### 1. 2022-maths-s3-q12__full_correct

Question ID: `2022-maths-s3-q12`  
Maximum marks: 4  
Candidate answer: `Correct figure. tan30 = h/(x+y) = 1/sqrt3, so x+y = sqrt3 h. tan60 = h/y = sqrt3, so h = sqrt3 y. Thus x = 2y. Since x is covered in 10 s, y is covered in 5 s. Time to reach foot = 5 s.`

Official marking scheme:

1. Correct Figure - 1 mark
2. tan 30 = h/(x + y) = 1/sqrt3 => x + y = sqrt3 h - 1 mark
3. tan 60 = h/y = sqrt3 => h = sqrt3 y - 1 mark
4. Using (i) and (ii), (x + y)/sqrt3 = sqrt3 y => x = 2y - 0.5 mark
5. Distance x is covered in 10 sec. Therefore distance y is covered in 5 sec. Time taken by car to reach the foot of the tower is 5 sec - 0.5 mark

Reference answer: `5 seconds`

### 2. 2023-maths-s1-q32__full_correct

Question ID: `2023-maths-s1-q32`  
Maximum marks: 5  
Candidate answer: `Given triangle ABC with DE parallel BC. To prove: AD/DB = AE/EC. Construction and figure as required. Proof: angle ADE = angle ABC and angle AED = angle ACB, so triangle ADE ~ triangle ABC, hence AD/AB = AE/AC, which gives AD/DB = AE/EC.`

Official marking scheme:

1. Correct Given, to prove, figure, construction - 2 marks
2. Correct proof - 3 marks

Reference answer: `Proof`

## Recording Genuine Independent Teacher Approval

1. Run `python -B ea465_vercel.py prepare`. This creates `teacher_template_v1.json` in the Vercel route directory.
2. An independent teacher, not the assistant or model author, reviews both controls using this file and the official marking schemes above.
3. For each control, the teacher fills all fields:
   - `approved_marks`: a number from 0 to the maximum marks
   - `teacher`: teacher name or identifier
   - `rationale`: reason tied to the official scheme
   - `approval_reference`: a signature, approval number, or other traceable reference
4. Save the completed file as `teacher_approved_v1.json` in the same directory. Do not rename the unapproved template.
5. Run `python -B ea465_vercel.py revalidate`. It must print `Vercel pilot passed`.
6. Do not fabricate approvals, edit frozen data, or create `teacher_approved_v1.json` without independent teacher review.

## Current State

- `teacher_approved_v1.json` is missing.
- The failed pilot case `2023-maths-s1-q32__full_correct` is terminal `billed_failed` and remains eligible only for a separately versioned retry configuration.
- No live API call was made by this fix.