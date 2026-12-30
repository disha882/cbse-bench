import fitz, os
BS=chr(92)
# map of question_id -> qp pdf
qp_map={
 "2023-english-s1-q3":"data/raw/question_paper/2023/English_Language_Literature/2-1-1 ENGLISH L_L.pdf",
 "2023-english-s2-q3":"data/raw/question_paper/2023/English_Language_Literature/2-2-1 ENGLISH L_L.pdf",
 "2023-english-s5-q3":"data/raw/question_paper/2023/English_Language_Literature/2-5-1 ENGLISH L_L.pdf",
 "2023-english-s6-q3":"data/raw/question_paper/2023/English_Language_Literature/2-6-1 ENGLISH L_L.pdf",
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
    name=k+'.txt'
    with open(outd+'/'+name,'w',encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print('wrote',k,doc.page_count)
