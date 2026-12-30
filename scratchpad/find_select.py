import re, os
base='D:/ai_ready_school/aireadyschool/CBSE-Bench/scratchpad/pdfpages'
out=open('D:/ai_ready_school/aireadyschool/CBSE-Bench/scratchpad/select_rules.txt','w',encoding='utf-8')
for fn in sorted(os.listdir(base)):
    path=os.path.join(base,fn)
    txt=open(path,encoding='utf-8').read()
    pages=re.split(r'===== PAGE (\d+) =====', txt)
    for i in range(1,len(pages),2):
        pageno=pages[i]
        content=pages[i+1]
        for line in content.splitlines():
            low=line.lower()
            if ('any five' in low or 'any six' in low or 'any ten' in low or 'any four' in low or 'any two' in low or 'any seven' in low or 'any three' in low or 'any twelve' in low):
                if ('attempt' in low or 'marked' in low or 'following' in low or 'out of' in low or 'to be' in low or 'questions' in low):
                    # exclude pure value-point lines
                    if not (low.strip().startswith('(') and 'point' in low):
                        out.write(f"{fn} | PAGE {pageno} | {line.strip()[:140]}\n")
out.close()
print('done')
