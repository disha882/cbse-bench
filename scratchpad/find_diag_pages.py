import re, os, json
BS=chr(92)
base='D:/ai_ready_school/aireadyschool/CBSE-Bench/scratchpad/diagpages3'
# map qid -> (file, qnum)
entries=[
 ("2022-science-s1-q6","2022__31-1-1_Science.pdf.txt",6),
 ("2022-science-s1-q9","2022__31-1-1_Science.pdf.txt",9),
 ("2022-science-s1-q15","2022__31-1-1_Science.pdf.txt",15),
 ("2022-science-s3-q2","2022__31-3-1_Science.pdf.txt",2),
 ("2022-science-s3-q11","2022__31-3-1_Science.pdf.txt",11),
 ("2023-science-s2-q24","2023__31_2_1_Science.pdf.txt",24),
 ("2023-science-s2-q34","2023__31_2_1_Science.pdf.txt",34),
 ("2023-science-s2-q36","2023__31_2_1_Science.pdf.txt",36),
 ("2023-science-s5-q39","2023__31_5_1_Science.pdf.txt",39),
 ("2025-science-s1-q22","2025__31-1-1_Science.pdf.txt",22),
 ("2025-science-s1-q31","2025__31-1-1_Science.pdf.txt",31),
 ("2025-science-s1-q34","2025__31-1-1_Science.pdf.txt",34),
 ("2025-science-s2-q32","2025__31-2-1_Science.pdf.txt",32),
]
for qid,fn,qnum in entries:
    path=os.path.join(base,fn)
    txt=open(path,encoding='utf-8').read()
    pages=re.split(r'===== PAGE (\d+) =====', txt)
    # find pages where qnum appears as a question heading AND contains Draw/diagram/structure
    cand=[]
    for i in range(1,len(pages),2):
        pageno=int(pages[i]); content=pages[i+1]
        # check if this page contains the question number at start of line
        if re.search(r'(?m)^%d\.\s*$' % qnum, content) or re.search(r'(?m)^%d\.\s' % qnum, content):
            # check for diagram-related keywords
            low=content.lower()
            if any(k in low for k in ['draw','diagram','structure','ray diagram','electron dot']):
                cand.append(pageno)
    print(qid, '-> candidate pages:', cand)
PYEOF