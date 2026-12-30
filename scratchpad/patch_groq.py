p='auto_marker.py'
lines=open(p).read().splitlines()
start=next(i for i,l in enumerate(lines) if l.startswith('def call_groq_judge'))
idx=None
for i in range(start,len(lines)):
    if lines[i].strip()=='for attempt in range(max(1, max_retries)):':
        idx=i
        break
t=None
for i in range(idx+1,len(lines)):
    if lines[i]=='        try:':
        t=i
        break
block=[
'        if quota_limiter is not None and limits is not None:',
'',
'            est_tokens = max(1, len(prompt) // 4 + max_output_tokens)',
'',
'            try:',
'',
'                quota_limiter.acquire(model, est_tokens, limits)',
'',
'            except Exception as e:',
'',
'                if "daily" in str(e).lower():',
'',
'                    try:',
'',
'                        quota_limiter.mark_provider_daily_exhausted(model)',
'',
'                    except Exception:',
'',
'                        try:',
'',
'                            quota_limiter.mark_daily_exhausted(model, provider_daily=True)',
'',
'                        except Exception:',
'',
'                            pass',
'',
'                    raise RuntimeError(f"daily quota exhausted: {e}")',
'',
'                raise',
'',
]
lines[t:t]=block
open(p,'w',newline='').write('\n'.join(lines)+'\n')
print('done', t)
