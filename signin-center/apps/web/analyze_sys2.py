# -*- coding: utf-8 -*-
import json
d = json.load(open(r"D:\签到中心\apps\web\data\last-request.json", encoding="utf-8"))
s = d["messages"][0]["content"]
print("=== <instructions> 段 (18964 起) 前 2500 字 ===")
print(s[18964:18964+2500])
