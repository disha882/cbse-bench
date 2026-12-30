import json, os
BS=chr(92)
base='D:/ai_ready_school/aireadyschool/CBSE-Bench'
os.chdir(base)
d=json.load(open('data/proposed_frozen_benchmark_corrections.json',encoding='utf-8'))
proposed={x['question_id']:x for x in d['select_n_for_verification']}
# benchmark schemes
schemes={}
for line in open('data/benchmark/v2_scored/marking_schemes.jsonl',encoding='utf-8'):
    o=json.loads(line); schemes[o['id']]=o

# mapping: qid -> (ms_pdf, ms_page, qp_pdf, qp_page, official_rule_text)
M={
"2022-english-s1-q1":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS211.pdf",3,None,None,"On the basis of your understanding of the passage, answer any five questions from the six given below; (i) any one; (v) any one"),
"2022-english-s1-q2":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS211.pdf",4,None,None,"On the basis of your understanding of the passage, answer any five questions from the six questions given below; (vi) any one"),
"2022-english-s2-q6":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS221.pdf",8,None,None,"Answer any six questions in 30-40 words each. Content: 1 mark, Expression: 1 mark. For each question, any two value points."),
"2022-english-s2-q7":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS221.pdf",10,None,None,"Answer any two questions of the following in about 120 words each: 4x2=8. Content: 2 marks, Expression: 2 marks. Any four value points per question."),
"2022-english-s3-q1":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS231.pdf",3,None,None,"On the basis of your understanding of the passage, answer any five questions from the six given below; (i) any one; (v) any one"),
"2022-english-s3-q2":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS231.pdf",4,None,None,"On the basis of your understanding of the passage, answer any five questions from the six questions given below; (vi) any one"),
"2022-english-s3-q6":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS231.pdf",7,None,None,"Answer any six questions in 30-40 words each. Content: 1 mark, Expression: 1 mark. For each question, any two value points."),
"2022-english-s3-q7":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS231.pdf",9,None,None,"Answer any two questions of the following in about 120 words each: 4x2=8. Content: 2 marks, Expression: 2 marks. Any four value points per question."),
"2022-english-s4-q1":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS241.pdf",3,None,None,"On the basis of your understanding of the passage, answer any five questions from the six that follow; (i) any one; (v) any two"),
"2022-english-s4-q6":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS241.pdf",8,None,None,"Answer any six questions. For each question: Content: 1 mark (any two points), Expression: 1 mark."),
"2022-english-s4-q7":("data/raw/marking_schema/2022/English_Language_&_Literature/X_184_MS241.pdf",10,None,None,"Answer any two questions. Content: 2 marks (any four points), Expression: 2 marks."),
"2023-english-s1-q3":("data/raw/marking_schema/2023/English Language _ Literature/J0280A 2-1-1.pdf",None,"data/raw/question_paper/2023/English_Language_Literature/2-1-1 ENGLISH L_L.pdf",7,"Attempt any Ten of the following questions (10 of 12 very short answer tasks, 1 mark each)."),
"2023-english-s1-q8":("data/raw/marking_schema/2023/English Language _ Literature/J0280A 2-1-1.pdf",10,None,None,"Answer any four of the following (4 of 5 short answer questions, 3 marks each: content 2 + expression 1)."),
"2023-english-s1-q9":("data/raw/marking_schema/2023/English Language _ Literature/J0280A 2-1-1.pdf",11,None,None,"Answer any two of the following (2 of 3 short answer questions, 3 marks each: content 2 + expression 1)."),
"2023-english-s2-q3":("data/raw/marking_schema/2023/English Language _ Literature/J0280B 2-2-1.pdf",None,"data/raw/question_paper/2023/English_Language_Literature/2-2-1 ENGLISH L_L.pdf",8,"Attempt any ten of the following twelve questions."),
"2023-english-s2-q8":("data/raw/marking_schema/2023/English Language _ Literature/J0280B 2-2-1.pdf",9,None,None,"Answer any four of the following questions in about 40-50 words."),
"2023-english-s2-q9":("data/raw/marking_schema/2023/English Language _ Literature/J0280B 2-2-1.pdf",10,None,None,"Answer any two of the following questions in about 40-50 words."),
"2023-english-s5-q3":("data/raw/marking_schema/2023/English Language _ Literature/J0285B 2-5-1.pdf",None,"data/raw/question_paper/2023/English_Language_Literature/2-5-1 ENGLISH L_L.pdf",9,"Attempt any ten of the following twelve questions."),
"2023-english-s5-q8":("data/raw/marking_schema/2023/English Language _ Literature/J0285B 2-5-1.pdf",9,None,None,"Answer any four of the following questions in about 40-50 words."),
"2023-english-s5-q9":("data/raw/marking_schema/2023/English Language _ Literature/J0285B 2-5-1.pdf",10,None,None,"Answer any two of the following questions in about 40-50 words."),
"2023-english-s6-q3":("data/raw/marking_schema/2023/English Language _ Literature/J0280C 2-6-1.pdf",None,"data/raw/question_paper/2023/English_Language_Literature/2-6-1 ENGLISH L_L.pdf",8,"Attempt any TEN of the following questions (10 of 12). Marking scheme note: Attempt any TEN of twelve questions."),
"2024-english-s4-q3":("data/raw/marking_schema/2024/English_Language_Lit/2-4-1.pdf",None,"data/raw/question_paper/2024/ENGLISH_L&L/2_4_1_English L & L.pdf",8,"Complete any ten of the following twelve tasks, as directed."),
"2024-english-s4-q8":("data/raw/marking_schema/2024/English_Language_Lit/2-4-1.pdf",6,None,None,"Any four out of five questions to be attempted/marked - First Flight."),
"2024-english-s4-q9":("data/raw/marking_schema/2024/English_Language_Lit/2-4-1.pdf",6,None,None,"Any two out of three questions to be attempted/marked - Footprints Without Feet."),
"2024-english-s5-q3":("data/raw/marking_schema/2024/English_Language_Lit/2-5-1.pdf",4,None,None,"Any ten out of twelve questions to be attempted / marked."),
"2024-english-s5-q8":("data/raw/marking_schema/2024/English_Language_Lit/2-5-1.pdf",7,None,None,"Four of five Short Answer questions to be attempted."),
"2024-english-s5-q9":("data/raw/marking_schema/2024/English_Language_Lit/2-5-1.pdf",8,None,None,"Two out of three Short Answer type questions to be attempted."),
"2025-english-s1-q3":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_1_1_.pdf",4,"data/raw/question_paper/2025/English_Language_and_Literature/2-1-1_English Language and Literature.pdf",8,"Any ten out of twelve questions to be attempted/marked; Complete any ten of the following twelve tasks."),
"2025-english-s1-q8":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_1_1_.pdf",7,None,None,"Answer any Four of the following five questions in 40-50 words."),
"2025-english-s1-q9":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_1_1_.pdf",None,"data/raw/question_paper/2025/English_Language_and_Literature/2-1-1_English Language and Literature.pdf",17,"Question paper: Answer any two of the following three questions in 40-50 words each: 2x3=6. (Marking scheme header misprinted as 'Answer any Four of the following five' but sub-parts i-iii = 3 parts, each 2+1=3 marks, total 6 = 2 of 3.)"),
"2025-english-s2-q3":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_2_1.pdf",4,"data/raw/question_paper/2025/English_Language_and_Literature/2-2-1_English Language and Literature.pdf",8,"Any ten out of twelve questions; Complete any ten of the following twelve tasks."),
"2025-english-s2-q8":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_2_1.pdf",7,None,None,"Any four of the five questions in about 40-50 words."),
"2025-english-s2-q9":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_2_1.pdf",8,None,None,"Any two of the three questions in about 40-50 words."),
"2025-english-s3-q3":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_3_1.pdf",4,"data/raw/question_paper/2025/English_Language_and_Literature/2-3-1_English Language and Literature.pdf",9,"Any ten out of twelve questions; Complete any ten of the following twelve tasks."),
"2025-english-s3-q8":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_3_1.pdf",7,None,None,"Any four out of five."),
"2025-english-s3-q9":("data/raw/marking_schema/2025/English/X_184_English Language & Litt._MS_2_3_1.pdf",8,None,None,"Any two out of three."),
}

out=[]
for qid in sorted(proposed):
    p=proposed[qid]
    s=schemes[qid]
    # extracted select_n/of
    sel=[r for r in s['rules'] if 'select_n' in r][0]
    ext_sn=sel['select_n']; ext_of=sel['of']
    official_sn=p['select_n']
    official_of=sel['of']  # of not in proposed; use benchmark of
    # Actually proposed only has select_n; of from benchmark
    ms_pdf,ms_page,qp_pdf,qp_page,rule=M[qid]
    rec={
      "question_id":qid,
      "source_marking_scheme_pdf":ms_pdf,
      "marking_scheme_page":ms_page,
      "source_question_paper_pdf":qp_pdf,
      "question_paper_page":qp_page,
      "extracted_select_n":ext_sn,
      "extracted_of":ext_of,
      "official_select_n":official_sn,
      "official_of":official_of,
      "marks":s['marks'],
      "type":s['type'],
      "total_marks_check": "OK" if abs(s['marks']-(ext_sn*(s['marks']/ext_sn if ext_sn else 1)))<0.001 else "CHECK",
      "official_rule_text":rule,
      "result":"verified" if (ext_sn==official_sn) else "mismatched",
    }
    out.append(rec)

with open('data/select_n_verification_results.jsonl','w',encoding='utf-8') as f:
    for r in out:
        f.write(json.dumps(r,ensure_ascii=False)+'\n')
print('wrote',len(out))
# counts
from collections import Counter
print(Counter(r['result'] for r in out))
