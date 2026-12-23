# -*- coding: utf-8 -*-
"""TRAE CN 签到 · 统一入口（源码运行 / exe 打包都用它）。

用法：
    python trae_launcher.py                      # 打开挂件
    python trae_launcher.py --cli signin auto    # 命令行跑签到
    python trae_launcher.py --cli refresh refresh main

打包后的 exe 同样支持 --cli。
"""
from __future__ import annotations

import pathlib
import sys

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))


def _cli(argv):
    if not argv:
        print("用法: --cli <signin|refresh|token|accounts> [参数…]")
        return 2
    out_path = None
    if "--out" in argv:
        i = argv.index("--out")
        out_path = argv[i + 1] if i + 1 < len(argv) else None
        argv = argv[:i] + argv[i + 2:]
    if out_path:
        # windowed exe 没有 stdout，把结果写文件
        try:
            import atexit
            f = open(out_path, "w", encoding="utf-8")
            sys.stdout = f
            sys.stderr = f
            atexit.register(f.flush)
        except Exception:
            pass

    mod, rest = argv[0], argv[1:]
    if mod == "signin":
        import trae_signin
        return trae_signin.main(rest)
    if mod == "refresh":
        import json
        import trae_refresh as R
        cmd = rest[0] if rest else "ensure"
        who = rest[1] if len(rest) > 1 else None
        try:
            if cmd == "ensure":
                print(json.dumps(R.ensure_fresh(who), ensure_ascii=False))
            elif cmd == "refresh":
                print(json.dumps(R.refresh(who), ensure_ascii=False))
            elif cmd == "read":
                loc = R.read_trae_state()
                print(json.dumps({"deviceId": loc["device"].get("deviceId"),
                                  "userId": loc["cloudide"].get("userId"),
                                  "refreshToken": (loc["cloudide"].get("refreshToken") or "")[:24]},
                                 ensure_ascii=False))
            else:
                print("用法: --cli refresh [ensure|refresh|read] [账号]")
                return 2
            return 0
        except Exception as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 1
    if mod == "token":
        import trae_token
        return trae_token.main(rest)
    print("未知模块：%s" % mod)
    return 2


def main():
    args = sys.argv[1:]
    if "--cli-relay" in args:
        import trae_relay
        sys.argv = ["trae_relay"] + [a for a in args if a != "--cli-relay"]
        trae_relay.main()
        return
    if args and args[0] == "--cli":
        raise SystemExit(_cli(args[1:]))

    # 单实例：先强制关掉所有旧的挂件进程（含旧 exe / 旧源码实例）。
    # 用户双击第二次时，"后开的赢"，避免两个挂件同时签同一批账号、
    # 同时抢 accounts.json 和 8480。
    try:
        import trae_singleton as SG
        killed = SG.kill_old_widgets()
        if killed:
            SG.log("挂件启动：已清理旧实例 %s" % killed)
    except Exception:
        pass

    try:
        import trae_hook
        trae_hook.on_widget_start()
    except Exception:
        pass
    try:
        import trae_relay_hook
        trae_relay_hook.on_widget_start()
    except Exception:
        pass
    import trae_widget
    try:
        trae_widget.main()
    finally:
        try:
            import trae_relay_hook
            trae_relay_hook.on_widget_exit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
