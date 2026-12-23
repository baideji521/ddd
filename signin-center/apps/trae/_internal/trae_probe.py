# -*- coding: utf-8 -*-
"""客户端探测（1:1 对齐 WorkBuddy 的 _probe_report / _detect_client_paths）。

输出格式完全一致：
  【TRAE 客户端】
    路径 / 版本目录 / 进程数
  【OpenCode】
    配置路径 / provider 数 / 模型数 / 修改时间 / 进程数
  【本地中转】
    健康检查 / 账号数 / 今日调用
"""
from __future__ import annotations

import glob
import json
import os
import pathlib
import sys
import time

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402

EXE_GLOBS = (
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Trae CN\Trae CN.exe"),
    r"C:\Program Files\Trae CN\Trae CN.exe",
    r"D:\Program Files\Trae CN\Trae CN.exe",
)

# Cherry Studio 现在装在 D 盘（用户 2026-12-13 指定）：自动探测要覆盖
# 便携目录、Program Files、LOCALAPPDATA 三种常见落点。
CHERRY_EXE_GLOBS = (
    r"D:\Cherry Studio\Cherry Studio.exe",
    r"C:\Cherry Studio\Cherry Studio.exe",
    r"C:\Program Files\Cherry Studio\Cherry Studio.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Cherry Studio\Cherry Studio.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\CherryStudio\Cherry Studio.exe"),
)
# 用户手动指定过的路径（自动探测不到时用它），跟 accounts/ 放一起持久化
CHERRY_HINT = os.path.join(str(API.ROOT), "data", "clients.json")


def _proc_count(name: str) -> int:
    import subprocess
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + name, "/NH"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (out.stdout or "").lower().count(name.lower())
    except Exception:
        return 0


def _load_hints() -> dict:
    """读「用户手动指定」的客户端路径（app 数据目录 data/clients.json）。"""
    try:
        with open(CHERRY_HINT, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_hint(key: str, path: str) -> bool:
    """记住用户手动指定的路径；写失败不抛异常（只影响下次自动探测）。"""
    path = (path or "").strip().strip('"')
    if not key or not path:
        return False
    try:
        d = _load_hints()
        d[key] = path
        os.makedirs(os.path.dirname(CHERRY_HINT), exist_ok=True)
        tmp = CHERRY_HINT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CHERRY_HINT)
        return True
    except Exception:
        return False


def cherry_exe() -> str:
    """Cherry Studio 可执行文件：先用手动指定的，再按常见落点探测。"""
    hint = (_load_hints().get("cherry") or "").strip()
    if hint and os.path.isfile(hint):
        return hint
    for pat in CHERRY_EXE_GLOBS:
        try:
            for p in glob.glob(pat):
                if os.path.isfile(p):
                    return p
        except Exception:
            pass
    return ""


def cherry_db() -> str:
    """Cherry Studio 的数据库路径（挂件现在的模型落点）。"""
    appdata = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(appdata, "CherryStudio", "Data", "cherrystudio.sqlite")


def detect_client_paths():
    """返回 (trae路径列表, CherryStudio 数据库路径列表)。"""
    trae = []
    for pat in EXE_GLOBS:
        try:
            trae += glob.glob(pat)
        except Exception:
            pass
    if API.TRAE_EXE and os.path.isfile(API.TRAE_EXE):
        trae.append(API.TRAE_EXE)

    db = cherry_db()
    return ([x for x in dict.fromkeys(trae) if os.path.exists(x)],
            [db] if os.path.isfile(db) else [])


def probe_report() -> str:
    trae, oc = detect_client_paths()
    lines = ["【TRAE 客户端】"]
    if trae:
        for p in trae:
            ver = os.path.basename(os.path.dirname(p))
            lines.append("  %s" % p)
            lines.append("    版本目录：%s" % ver)
    else:
        lines.append("  未检测到 Trae CN.exe")
    lines.append("  进程数：%d" % _proc_count("Trae CN.exe"))

    lines.append("")
    lines.append("【Cherry Studio】")
    cexe = cherry_exe()
    hint = (_load_hints().get("cherry") or "").strip()
    if cexe:
        lines.append("  %s" % cexe)
        lines.append("    %s"
                     % ("来源：手动指定" if (hint and os.path.normcase(hint) == os.path.normcase(cexe))
                        else "来源：自动探测"))
        # 便携版的数据目录可能在 exe 同级或 AppData；只报真实存在的那个
        cand = [os.path.join(os.path.dirname(cexe), "data"),
                os.path.join(os.environ.get("APPDATA") or "", "CherryStudio", "Data")]
        for c in cand:
            if c and os.path.isdir(c):
                lines.append("    数据目录：%s" % c)
                break
    else:
        lines.append("  未检测到 Cherry Studio.exe"
                     "（点「指定 Cherry Studio」手动选一次，以后会自动记住）")
    if oc:
        for p in oc:
            try:
                import sqlite3
                con = sqlite3.connect("file:%s?mode=ro" % p.replace("\\", "/"),
                                      uri=True, timeout=5)
                try:
                    provs = [r[0] for r in con.execute(
                        "select provider_id from user_provider "
                        "where provider_id like 'trae%'")]
                    ph = ",".join("?" * len(provs)) or "''"
                    models = con.execute(
                        "select count(*) from user_model where provider_id in (%s)"
                        % ph, provs).fetchone()[0]
                finally:
                    con.close()
                mtime = time.strftime("%Y-%m-%d %H:%M",
                                      time.localtime(os.path.getmtime(p)))
                lines.append("  %s" % p)
                lines.append("    trae provider：%d 个，模型：%d 个，修改：%s"
                             % (len(provs), models, mtime))
            except Exception as exc:
                lines.append("  %s（读取失败：%r）" % (p, exc))
    else:
        lines.append("  未检测到 CherryStudio 数据库")
    lines.append("  进程数：%d" % _proc_count("Cherry Studio.exe"))

    lines.append("")
    lines.append("【本地中转】")
    try:
        import urllib.request
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open("http://127.0.0.1:8480/healthz", timeout=4) as r:
            h = json.loads(r.read().decode("utf-8", "replace"))
        n = len(h.get("accounts") or [])
        lines.append("  健康：正常，账号：%d 个" % n)
    except Exception:
        lines.append("  健康：未运行（127.0.0.1:8480）")
    try:
        import urllib.request
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open("http://127.0.0.1:8480/usage", timeout=4) as r:
            u = json.loads(r.read().decode("utf-8", "replace"))
        calls = sum(int((v.get("calls") or 0))
                    for v in (u.get("by_account") or {}).values())
        lines.append("  今日调用：%d 次" % calls)
    except Exception:
        pass
    return "\n".join(lines)


if __name__ == "__main__":
    print(probe_report())
