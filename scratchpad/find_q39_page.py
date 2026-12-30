import re
path='scratchpad/diagpages3/2023__31_5_1_Science.pdf.txt'
lines=open(path,encoding='utf-8').read().splitlines()
p=0; pages_of_39=[]
for i,l in enumerate(lines,1):
    if '===== PAGE' in l: p=int(l.split()[2])
    if re.search(r'^39\.\s*$', l) or re.search(r'^39\.\s', l):
        pages_of_39.append((i,p))
print('q39 line/page:', pages_of_39[:5])
PYEOF