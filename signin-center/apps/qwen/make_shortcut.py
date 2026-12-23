# -*- coding: utf-8 -*-
"""创建桌面快捷方式。

用法：
    python make_shortcut.py
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.path.join(HERE, "dist", "千问办公签到.exe")
LNK_NAME = "千问办公签到.lnk"


def main():
    if not os.path.isfile(EXE):
        print("找不到 exe：%s" % EXE)
        print("请先运行：python build_exe.py")
        return 1

    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(desktop):
        desktop = os.path.join(os.environ.get("USERPROFILE", ""), "Desktop")
    lnk = os.path.join(desktop, LNK_NAME)

    py = r"""
import sys
from win32com.client import Dispatch
""" if False else None

    # 用 PowerShell 创建，避免依赖 pywin32
    ps = r'''
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut("%s")
$sc.TargetPath = "%s"
$sc.WorkingDirectory = "%s"
$sc.IconLocation = "%s,0"
$sc.Description = "千问办公签到挂件"
$sc.Save()
''' % (lnk, EXE, HERE, EXE)

    import subprocess
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        print("创建失败:", (r.stderr or r.stdout)[:300])
        return 1

    if os.path.isfile(lnk):
        print("快捷方式已创建：%s" % lnk)
        return 0
    print("没有生成快捷方式，请检查权限")
    return 1


if __name__ == "__main__":
    sys.exit(main())
