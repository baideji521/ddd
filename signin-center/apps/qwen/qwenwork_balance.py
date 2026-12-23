# -*- coding: utf-8 -*-
"""千问办公余额查询（命令行入口）。

用法：
    python qwenwork_balance.py            # 打印一次
    python qwenwork_balance.py --json     # 输出 JSON（方便别的脚本调）
    python qwenwork_balance.py --watch 60 # 每 60 秒刷新一次（Ctrl+C 停）

退出码：0 成功；1 查询失败；2 凭据读取失败。
"""

import json
import sys
import time

import qwenwork_auth as A


def one(as_json=False):
    try:
        ident = A.load_identity()
    except A.AuthError as e:
        if as_json:
            print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        else:
            print("凭据读取失败：%s" % e)
        return 2

    u = ident.get("user") or {}
    bal = A.query_balance(ident)

    if as_json:
        out = {
            "ok": bal.get("ok", False),
            "user": u.get("name"),
            "tier": u.get("tier"),
            "plan": u.get("planName"),
            "balance": bal.get("balance"),
            "freeze": bal.get("freeze"),
            "token_expires": ident.get("expiresAt"),
        }
        if not bal.get("ok"):
            out["http"] = bal.get("status")
            out["raw"] = bal.get("raw")
        print(json.dumps(out, ensure_ascii=False))
        return 0 if bal.get("ok") else 1

    if bal.get("ok"):
        print("账号    : %s（%s）" % (u.get("name"), u.get("tier")))
        print("余额    : %.4f" % bal["balance"])
        if bal.get("freeze"):
            print("冻结    : %.4f" % bal["freeze"])
        print("查询于  : %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
        return 0

    print("查询失败（HTTP %s）" % bal.get("status"))
    print("响应：%s" % str(bal.get("raw"))[:300])
    return 1


def main(argv):
    as_json = "--json" in argv
    watch = None
    if "--watch" in argv:
        try:
            i = argv.index("--watch")
            watch = int(argv[i + 1])
        except (ValueError, IndexError):
            watch = 60

    if watch:
        try:
            while True:
                one(as_json)
                if not as_json:
                    print("-" * 40)
                time.sleep(max(5, watch))
        except KeyboardInterrupt:
            print("\n已停止")
            return 0

    return one(as_json)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
