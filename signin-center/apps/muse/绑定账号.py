# -*- coding: utf-8 -*-
"""把当前 Windows Muse 客户端登录态绑定成一个账号快照。

用法：
    python 绑定账号.py <账号别名>          # 如 6309
    python 绑定账号.py --list              # 列出已绑定账号

绑定后会在 accounts/<别名>/ 下保存解密后的 storage_state.json 和 session.json，
并马上做一次 bootstrap 验证；验证失败不会留下半成品。
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ACCOUNTS = HERE / "accounts"
LEGACY_SESSION = HERE / "session.json.default"


def run(cmd, env=None):
    r = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        print((r.stdout or "") + (r.stderr or ""), file=sys.stderr)
        raise RuntimeError("命令失败: " + " ".join(str(x) for x in cmd[:3]))
    return r


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if args[0] == "--list":
        if not ACCOUNTS.exists():
            print("尚未绑定账号")
        else:
            for d in sorted(ACCOUNTS.iterdir()):
                if d.is_dir() and (d / "session.json").exists():
                    print(d.name)
        return 0

    name = args[0].strip()
    if not name or not all(c.isalnum() or c in "-_" for c in name):
        print("账号别名只能是字母/数字/-/_", file=sys.stderr)
        return 2

    d = ACCOUNTS / name
    d.mkdir(parents=True, exist_ok=True)
    state = d / "storage_state.json"
    session = d / "session.json"

    # 从客户端 DPAPI 存储直接提取 cookie（不弹浏览器、不打印凭据）。
    run([sys.executable, str(HERE / "extract_cookies.py"), "--out", str(state)])
    try:
        os.chmod(state, 0o600)
    except Exception:
        pass

    # 用该账号的 cookie 换 Noise 会话；bootstrap 会读 .env，
    # 这里临时把 .env 的路径切到当前账号，结束后恢复。
    env = dict(os.environ)
    env["MUSE_STORAGE_STATE_PATH"] = str(state)
    env["MUSE_SESSION_PATH"] = str(session)
    env["MUSE_TZ"] = "Asia/Shanghai"
    # 用 tsx 直接跑内联脚本不优雅；临时改一份 .env 由 CLI 读取
    env_bak = HERE / ".env"
    tmp_env = HERE / ".env.bind-tmp"
    original = env_bak.read_text("utf-8") if env_bak.exists() else ""
    lines = [ln for ln in original.splitlines()
             if not ln.startswith(("MUSE_STORAGE_STATE_PATH=", "MUSE_SESSION_PATH="))]
    tmp_env.write_text("\n".join(lines) + f"\nMUSE_STORAGE_STATE_PATH={state}\nMUSE_SESSION_PATH={session}\n",
                       encoding="utf-8")
    try:
        shutil.copyfile(tmp_env, env_bak)
        run(["npx", "tsx", "src/cli/bootstrap.ts"], env=env)
    except Exception:
        if state.exists():
            state.unlink()
        if session.exists():
            session.unlink()
        raise
    finally:
        if original:
            env_bak.write_text(original, encoding="utf-8")
        else:
            env_bak.unlink(missing_ok=True)
        tmp_env.unlink(missing_ok=True)

    # 顺手把默认 session 也初始化好，用户绑定后直接“启动中转.cmd”即可。
    if not (HERE / "session.json").exists():
        shutil.copyfile(session, HERE / "session.json")
    if not (HERE / "storage_state.json").exists():
        shutil.copyfile(state, HERE / "storage_state.json")
    print(f"已绑定账号 {name}（{state.name} / {session.name}）")
    print("下一步：python 配置Cherry.py 把账号写进 Cherry Studio")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"错误: {e}", file=sys.stderr)
        sys.exit(1)
