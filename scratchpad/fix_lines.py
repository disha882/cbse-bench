p='auto_marker.py'
lines=open(p).read().splitlines()
out=[]
i=0
while i < len(lines):
    out.append(lines[i])
    if lines[i].rstrip().endswith(chr(92)):
        j=i+1
        while j < len(lines) and lines[j].strip()=='':
            j+=1
        i=j-1
    i+=1
open(p,'w',newline='\n').write('\n'.join(out)+'\n')
print('done')