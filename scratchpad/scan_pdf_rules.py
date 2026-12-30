import sys, re, pymupdf
kw=re.compile(r'(internal choice|overall choice|attempt any|any one|either|alternative|compulsory|question paper contains|section|note|instruction|attempted|attempt)', re.I)
for path in sys.argv[1:]:
    doc=pymupdf.open(path)
    print('\n###', path, 'pages', doc.page_count)
    shown=0
    for i in range(min(8, doc.page_count)):
        lines=[ln.strip() for ln in doc[i].get_text().splitlines() if ln.strip()]
        hits=[]
        for j,ln in enumerate(lines):
            if kw.search(ln):
                hits.append((j,ln))
        if hits:
            print(f'-- page {i+1} --')
            for j,ln in hits[:12]:
                print(f'{j}: {ln}')
            shown+=1
            if shown>=6: break
