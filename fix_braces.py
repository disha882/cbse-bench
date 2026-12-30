s = open("extract_one.py", encoding="utf-8").read()
a = s.index("\nRULES\n")
b = s.index("=== QUESTION PAPER ===")
seg = s[a:b]
seg = seg.replace("{{", "\0a").replace("}}", "\0b").replace("{", "{{").replace("}", "}}").replace("\0a", "{{").replace("\0b", "}}")
open("extract_one.py", "w", encoding="utf-8").write(s[:a] + seg + s[b:])
print("done")