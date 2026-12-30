p='auto_marker.py'
lines=open(p).read().splitlines()
start=next(i for i,l in enumerate(lines) if l.startswith('def call_groq_judge'))
old='                                        headers={"Content-Type": "application/json",\n\n                                                 "Authorization": "Bearer " + key}, method="POST")'
new='                                        headers={"Content-Type": "application/json",\n\n                                                 "Authorization": "Bearer " + key,\n\n                                                 "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}, method="POST")'
# find the occurrence in groq function
idx=start
found=None
for i in range(start,len(lines)):
    if lines[i].strip().startswith('headers={"Content-Type": "application/json",'):
        # check next lines
        found=i
        break
assert found is not None
# replace the single line? It's split across lines. Let's locate the line with Authorization in groq
for i in range(found,len(lines)):
    if '"Authorization": "Bearer " + key},' in lines[i] or '"Authorization": "Bearer " + key}, method="POST")' in lines[i]:
        # replace that line
        lines[i]=lines[i].replace('"Authorization": "Bearer " + key}, method="POST")',
                                  '"Authorization": "Bearer " + key,\n\n                                                 "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}, method="POST")')
        print('patched line', i+1)
        break
open(p,'w',newline='').write('\n'.join(lines)+'\n')
