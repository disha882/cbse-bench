import fitz, os, json
BS=chr(92)
d=json.load(open('data/proposed_frozen_benchmark_corrections.json',encoding='utf-8'))
pdfs=sorted(set(x['source_pdf'] for x in d['diagram_exclusions_for_verification']))
outd='D:/ai_ready_school/aireadyschool/CBSE-Bench/scratchpad/diagpages3'
os.makedirs(outd,exist_ok=True)
for p in pdfs:
    full=p.replace(BS,'/')
    doc=fitz.open(full)
    lines=[]
    for i,page in enumerate(doc,1):
        lines.append("===== PAGE %d =====" % i)
        lines.append(page.get_text())
    parts=p.split(BS)
    year=parts[3]
    base=parts[-1].replace(' ','_')
    name=year+'__'+base+'.txt'
    with open(outd+'/'+name,'w',encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print('wrote',year,base,'pages',doc.page_count)
