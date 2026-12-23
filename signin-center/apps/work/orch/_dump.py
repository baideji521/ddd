import re, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
data = open(r"D:\WorkBuddy\versions\5.12.3\resources\app.asar","rb").read()
i = data.find(b"function isApiKeyCharacterSetValid")
seg = data[i-40000:i].decode("utf-8","replace")
for m in re.finditer(r"Q\s*=\s*/\^?\[?[^;]{0,120}", seg):
    print("Q=", m.group(0)[:140])
