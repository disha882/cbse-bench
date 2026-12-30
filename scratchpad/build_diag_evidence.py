import json, os
BS=chr(92)
base='D:/ai_ready_school/aireadyschool/CBSE-Bench'
os.chdir(base)
d=json.load(open('data/proposed_frozen_benchmark_corrections.json',encoding='utf-8'))
excl=d['diagram_exclusions_for_verification']

# question text snippets requiring diagram (from questions json or pdf)
snippets={
 "2022-science-s1-q6":"Q6 OR branch (b)(ii): 'Draw the pattern of magnetic field lines of a solenoid...' (also (a)(ii) not diagram; but (b) requires drawing). Official Q6(a)(i)/(ii) text-only; OR (b)(ii) requires drawing magnetic field pattern. Excluded because a branch requires diagram output.",
 "2022-science-s1-q9":"Q9: 'Draw two different possible structures of a saturated hydrocarbon...' and OR (b)(i) 'Write the molecular formula of benzene and draw its structure.' Requires drawing structures.",
 "2022-science-s1-q15":"Q15: (a) 'Draw a diagram to show this pattern of iron filings.' (b) 'Draw the magnetic field lines of a bar magnet...' (c)(ii) 'Draw one magnetic field line each on both sides of the magnet.' Requires drawing diagrams.",
 "2022-science-s3-q2":"Q2: 'Draw the electron dot structure of the following: (a) Cyclohexane (b) Butane.' Requires drawing electron dot structures.",
 "2022-science-s3-q11":"Q11: 'What is a Solenoid? Draw the pattern of the magnetic field lines around a current carrying solenoid. Mark on the pattern the region where the magnetic field is uniform.' Requires drawing.",
 "2023-science-s2-q24":"Q24: (a) 'Draw a labelled ray diagram to show its formation.' (rainbow). Requires drawing ray diagram.",
 "2023-science-s2-q34":"Q34: branch (b)(i) 'Name the simplest saturated hydrocarbon. Draw its electron dot structure.' Requires drawing electron dot structure.",
 "2023-science-s2-q36":"Q36: (a) 'draw a ray diagram to show the formation of the image.' Requires drawing ray diagram.",
 "2023-science-s5-q39":"Q39: (c) 'Draw a ray diagram to show the nature and position of an image formed by a convex lens...' Requires drawing ray diagram.",
 "2025-science-s1-q22":"Q22: 'Draw labelled diagrams to show different stages of budding in Hydra.' Requires drawing diagrams.",
 "2025-science-s1-q31":"Q31: 'Draw ray diagrams to show the nature, position and relative size of the image formed by a convex mirror...' Requires drawing ray diagrams.",
 "2025-science-s1-q34":"Q34: (a)(i) 'Draw two isomeric structures of Butene (C4H8).' Requires drawing structures.",
 "2025-science-s2-q32":"Q32: 'Draw the arrangements of the resistors...' Requires drawing circuit arrangements.",
}

# source pdf page mapping
pages={
 "2022-science-s1-q6":(5,"data/raw/question_paper/2022/Science/31-1-1 Science.pdf"),
 "2022-science-s1-q9":(7,"data/raw/question_paper/2022/Science/31-1-1 Science.pdf"),
 "2022-science-s1-q15":(15,"data/raw/question_paper/2022/Science/31-1-1 Science.pdf"),
 "2022-science-s3-q2":(3,"data/raw/question_paper/2022/Science/31-3-1 Science.pdf"),
 "2022-science-s3-q11":(9,"data/raw/question_paper/2022/Science/31-3-1 Science.pdf"),
 "2023-science-s2-q24":(15,"data/raw/question_paper/2023/SCIENCE/31_2_1_Science.pdf"),
 "2023-science-s2-q34":(19,"data/raw/question_paper/2023/SCIENCE/31_2_1_Science.pdf"),
 "2023-science-s2-q36":(23,"data/raw/question_paper/2023/SCIENCE/31_2_1_Science.pdf"),
 "2023-science-s5-q39":(27,"data/raw/question_paper/2023/SCIENCE/31_5_1_Science.pdf"),
 "2025-science-s1-q22":(13,"data/raw/question_paper/2025/Science/31-1-1_Science.pdf"),
 "2025-science-s1-q31":(17,"data/raw/question_paper/2025/Science/31-1-1_Science.pdf"),
 "2025-science-s1-q34":(19,"data/raw/question_paper/2025/Science/31-1-1_Science.pdf"),
 "2025-science-s2-q32":(17,"data/raw/question_paper/2025/Science/31-2-1_Science.pdf"),
}
# has_figure from questions json
hasfig={}
for fn in ['2022_science_s1.json','2022_science_s3.json','2023_science_s2.json','2023_science_s5.json','2025_science_s1.json','2025_science_s2.json']:
    data=json.load(open('data/questions/'+fn,encoding='utf-8'))
    for q in data:
        hasfig[q.get('id')]=q.get('has_figure')

out=[]
for x in excl:
    qid=x['question_id']
    pg,pdf=pages[qid]
    rec={
      "question_id":qid,
      "source_question_paper_pdf":pdf,
      "pdf_page":pg,
      "extracted_type":x['type'],
      "extracted_has_figure":x['has_figure'],
      "extracted_reason":x['reason'],
      "question_json_has_figure":hasfig.get(qid),
      "official_question_requires_diagram_output":True,
      "diagram_requirement_evidence":snippets[qid],
      "result":"verified",
    }
    out.append(rec)

with open('data/diagram_exclusion_verification_results.jsonl','w',encoding='utf-8') as f:
    for r in out:
        f.write(json.dumps(r,ensure_ascii=False)+'\n')
print('wrote',len(out))
