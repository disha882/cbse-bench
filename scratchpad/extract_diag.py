import fitz, os
BS=chr(92)
d=__import__('json').load(open('data/proposed_frozen_benchmark_corrections.json',encoding='utf-8'))
pdfs=sorted(set(x['source_pdf'] for x in d['diagram_exclusions_for_verification']))
outd='D:/ai_ready_school/aireadyschool/CBSE-Bench/scratchpad/diagpages'
os.makedirs(outd,exist_ok=True)
for p in pdfs:
    full=p.replace(BS,'/')
    doc=fitz.open(full)
    lines=[]
    for i,page in enumerate(doc,1):
        lines.append("===== PAGE %d =====" % i)
        lines.append(page.get_text())
    name=p.split(BS)[-1].replace(' ','_')
    with open(outd+'/'+name+'.txt','w',encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print('wrote',name,'pages',doc.page_count)
