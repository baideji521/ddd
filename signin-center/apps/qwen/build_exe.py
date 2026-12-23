# -*- coding: utf-8 -*-
"""把千问办公挂件打包成单文件 exe。

用 WorkBuddy 自带的那份 Python（含 PyInstaller + PyQt5），无需另装。

用法：
    & "D:\\wb-runtime\\cur\\resources\\vendor\\python\\python.exe" build_exe.py

产出：
    dist\\千问办公签到.exe
"""

import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ICON = os.path.join(HERE, "assets", "qwen-signin.ico")
NAME = "千问办公签到"

# 必须打进包里的本地模块
HIDDEN = [
    "qwenwork_auth",
    "qwenwork_accounts",
    "qwenwork_relay",
    "qwenwork_cdp",
    "qwenwork_poja",
    "qwenwork_tasks",
    "qwenwork_pool",
    "qwen_pool_ui",
    "qwen_quota",
    "qwenwork_balance",
]

# 排除无用的大包
EXCLUDE = [
    "tkinter", "matplotlib", "numpy", "scipy", "pandas",
    "PIL", "cv2", "IPython", "jupyter", "notebook",
]


def main():
    # 注意：这个运行时里的 Scripts\pyinstaller.exe 是坏的（找不到 PyInstaller 模块），
    # 必须用 `python -m PyInstaller`。
    cmd = [sys.executable, "-m", "PyInstaller"]

    cmd += [
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", NAME,
        "--distpath", os.path.join(HERE, "dist"),
        "--workpath", os.path.join(HERE, "build"),
        "--specpath", os.path.join(HERE, "build"),
    ]
    if os.path.isfile(ICON):
        cmd += ["--icon", ICON]

    # 图标必须随包带上：挂件运行时用 _MEIPASS/assets/qwen-signin.ico
    DATA = os.path.join(HERE, "assets")
    if os.path.isdir(DATA):
        cmd += ["--add-data", DATA + os.pathsep + "assets"]

    for m in HIDDEN:
        cmd += ["--hidden-import", m]
    for m in EXCLUDE:
        cmd += ["--exclude-module", m]

    cmd.append(os.path.join(HERE, "qwen_work_widget.py"))

    print("=" * 70)
    print("打包:", NAME)
    print("Python:", sys.version.split()[0])
    print("=" * 70)
    print(" ".join('"%s"' % c if " " in c else c for c in cmd))
    print()

    r = subprocess.run(cmd, cwd=HERE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        print("\n打包失败，退出码 %d" % r.returncode)
        return r.returncode

    exe = os.path.join(HERE, "dist", NAME + ".exe")
    if not os.path.isfile(exe):
        print("\n没找到产物:", exe)
        return 1

    size = os.path.getsize(exe)
    print("\n" + "=" * 70)
    print("打包成功：%s（%.1f MB）" % (exe, size / 1024 / 1024))
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
