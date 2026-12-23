# -*- coding: utf-8 -*-
"""本地快照：今天已签/任务做完后，下次启动直接用缓存，不再联网查询。"""
import json
import os
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(HERE, "cache")


def today():
    return time.strftime("%Y-%m-%d")


def _path(key):
    return os.path.join(CACHE_DIR, key + ".json")


def load(key):
    try:
        with open(_path(key), encoding="utf-8") as f:
            doc = json.load(f)
        if doc.get("date") != today():
            return None
        return doc
    except Exception:
        return None


def save(key, data, complete):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        doc = {"date": today(), "complete": bool(complete),
               "saved_at": time.strftime("%H:%M:%S"), "data": data}
        path = _path(key)
        # 先写临时文件再原子替换：中途被结束也不会留下半截 JSON
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass