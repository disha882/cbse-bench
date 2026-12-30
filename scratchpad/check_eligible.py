import sys; sys.path.insert(0,'D:/ai_ready_school/aireadyschool/CBSE-Bench')
import validate_dataset as vd
r = vd.validate_dataset('data/questions', 'data/manifest.csv')
cands=[q for q in r.questions if q.eligible]
def rec(q): return getattr(q,'record',{}) or {}
print('eligible total', len(cands))
nv=[q for q in cands if not (rec(q).get('has_figure') is True)]
print('non-visual eligible', len(nv))
from collections import Counter
print('by year non-visual', dict(sorted(Counter(str(rec(q).get('year')) for q in nv).items())))
print('by subject non-visual', dict(sorted(Counter(rec(q).get('subject') for q in nv).items())))
print('by split non-visual', dict(sorted(Counter(rec(q).get('split') for q in nv).items())))
PYEOF