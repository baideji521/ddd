# -*- coding: utf-8 -*-
import json, re
d = json.load(open(r"D:\签到中心\apps\web\data\last-request.json", encoding="utf-8"))
s = d["messages"][0]["content"]
# 工具名 + 紧随其后的首行描述
tools = re.findall(r"### `([^`]+)`\n([^\n]+)", s)
print("工具数量:", len(tools))
for name, desc in tools:
    print("- %-22s %s" % (name, desc.strip()[:60]))
