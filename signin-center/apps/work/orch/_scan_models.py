import re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
p = r"D:\WorkBuddy\versions\5.12.3\resources\app.asar"
data = open(p, "rb").read()
print("asar size", len(data))
for m in re.finditer(rb"models\.json", data):
    s = max(0, m.start()-500); e = min(len(data), m.end()+500)
    chunk = data[s:e].decode("utf-8", "replace")
    print("=" * 40, m.start())
    print(chunk.replace("\x00", " "))
    if m.start() > 0 and False: break
