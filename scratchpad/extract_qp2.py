import fitz, os
BS=chr(92)
# 2024 and 2025 english question papers
qp_map={
 "2024-s4":"data/raw/question_paper/2024/ENGLISH_L&L/2_4_1_English L & L.pdf",
 "2024-s5":"data/raw/question_paper/2024/ENGLISH_L&L/2_5_1_English L & L.pdf",
 "2025-s1":"data/raw/question_paper/2025/English_Language_and_Literature/2-1-1_English Language and Literature.pdf",
 "2025-s2":"data/raw/question_paper/2025/English_Language_and_Literature/2-2-1_English Language and Literature.pdf",
 "2025-s3":"data/raw/question_paper/2025/English_Language_and_Literature/2-3-1_English Language and Literature.pdf",
}
outd='D:/ai_ready_school/aireadyschool/CBSE-Bench/scratchpad/qppages'
os.makedirs(outd,exist_ok=True)
for k,v in qp_map.items():
    full=v.replace(BS,'/')
    doc=fitz.open(full)
    lines=[]
    for i,page in enumerate(doc,1):
        lines.append("===== PAGE %d =====" % i)
        lines.append(page.get_text())
    name='qp_'+k+'.txt'
    with open(outd+'/'+name,'w',encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print('wrote',k,doc.page_count)
