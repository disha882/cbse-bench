import re, pymupdf, sys
from pathlib import Path
pat=re.compile(r'(internal choice|only one of the alternatives|one of the alternatives|both the|both options|any one of|any one from|has to be attempted|must be attempted|attempt any one|better of|higher of|first attempt|more than once|extra question)', re.I)
roots=[Path('data/raw/question_paper'), Path('data/raw/marking_schema')]
for root in roots:
    for p in sorted(root.rglob('*.pdf')):
        if not any(y in p.parts for y in ['2022','2023','2024','2025']): continue
        try: doc=pymupdf.open(p)
        except Exception: continue
        hits=[]
        for i in range(min(6,doc.page_count)):
            for ln in doc[i].get_text().splitlines():
                s=' '.join(ln.split())
                if pat.search(s): hits.append((i+1,s))
        if hits:
            print('\n###',p)
            for i,s in hits[:12]: print(f'p{i}: {s}')
