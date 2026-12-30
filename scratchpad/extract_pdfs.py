import json, fitz, os
os.chdir('D:/ai_ready_school/aireadyschool/CBSE-Bench')
d=json.load(open('data/proposed_frozen_benchmark_corrections.json',encoding='utf-8'))
pdfs=sorted(set(x['source_pdf'] for x in d['select_n_for_verification']))
BS=chr(92)
for p in pdfs:
    full=p.replace(BS,'/')
    doc=fitz.open(full)
    lines=[]
    for i,page in enumerate(doc,1):
        t=page.get_text()
        lines.append("===== PAGE %d =====" % i)
        lines.append(t)
    name=p.split(BS)[-1].replace(' ','_').replace('&','and')
    outdir='D:/ai_ready_school/aireadyschool/CBSE-Bench/scratchpad/pdfpages'
    os.makedirs(outdir,exist_ok=True)
    with open(outdir+'/'+name+'.txt','w',encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print('wrote',name,'pages',doc.page_count)
