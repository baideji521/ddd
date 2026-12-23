# -*- coding: utf-8 -*-
"""在 app.asar 里定位 sash 接口的真实 base URL 与签到相关常量。"""
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ASAR = r"D:\QwenWorkCN\2.5.1-26120807\resources\app.asar"

with open(ASAR, "rb") as f:
    data = f.read()
print("asar size:", len(data))


def ctx(pat, before=200, after=320, limit=20):
    out, seen = [], set()
    b = pat.encode("utf-8")
    start = 0
    while True:
        i = data.find(b, start)
        if i < 0:
            break
        s = data[max(0, i - before): i + after]
        txt = re.sub(r"\s+", " ", s.decode("utf-8", "replace"))
        if txt not in seen:
            seen.add(txt)
            out.append((i, txt))
        start = i + 1
        if len(out) >= limit:
            break
    return out


for pat in ("getSashApiBaseUrl", "sashApiBaseUrl", "SASH_API", "/sash"):
    hits = ctx(pat)
    print("\n===== %s  (%d) =====" % (pat, len(hits)))
    for i, t in hits:
        print("[%d] %s" % (i, t))
