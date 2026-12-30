import json
from pathlib import Path
PIN="92d32e01997818321516b3ec71106d42edde2de7d79cbcaffa134097ea3e7d22"
target="gemini-3.5-flash-lite__2022-science-s2-q5"
for d in (Path("data/grades/ea465_v7_live")/PIN/"vercel").glob("*/main/completed"):
    f=d/(target+".json")
    if f.exists():
        print(d.parent.parent.name)
