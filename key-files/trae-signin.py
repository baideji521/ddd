# -*- coding: utf-8 -*-
"""TRAE CN 签到引擎（命令行，多账号）。

对齐 WorkBuddy 的 signin.py 形状：

  python _internal/trae_signin.py accounts                # 已绑定账号
  python _internal/trae_signin.py bind work               # 把客户端当前账号绑成 work
  python _internal/trae_signin.py bind work --force       # 重新绑定/更新凭据
  python _internal/trae_signin.py use work                # 切当前账号
  python _internal/trae_signin.py unbind work             # 解绑

  python _internal/trae_signin.py status   [--account work]
  python _internal/trae_signin.py quota    [--account work]
  python _internal/trae_signin.py auto     [--account work]      # 全部账号签到
  python _internal/trae_signin.py silent                        # 同 auto，只写日志
  python _internal/trae_signin.py silent-poll                   # 同 auto（计划任务轮询）
  python _internal/trae_signin.py doctor
"""
from __future__ import annotations

import argparse
import json
import sys
import time

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = ((sys.executable.rsplit("\\", 1)[0] + "\\_internal")
        if getattr(sys, "frozen", False) else __file__.rsplit("\\", 1)[0])
if not getattr(sys, "frozen", False):
    sys.path.insert(0, HERE)

import trae_api as API  # noqa: E402

LOG_DIR = API.LOGS
LOG_FILE = LOG_DIR / "signin.log"


def log(msg: str) -> None:
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        print(line, flush=True)
    except Exception:
        pass
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _ensure_fresh(name: str, allow: bool = True) -> str:
    """用前检查，快到期就自动续期。返回 '' 表示正常，否则返回错误文本。"""
    try:
        left = API.days_left(name)
        if left < 0 or left > 3.0:
            return ""
        if not allow:
            return "凭据仅剩 %.1f 天，请点「续期」" % left
        import trae_refresh as R
        log("[%s] 凭据剩 %.1f 天，自动续期…" % (name, left))
        r = R.refresh(name)
        log("[%s] 续期完成（%s），剩 %.1f 天" % (name, r.get("via"), r.get("days_left") or 0))
        return ""
    except Exception as exc:
        return str(exc)


def do_status(name: str, allow_renew: bool = False) -> dict:
    note = _ensure_fresh(name, allow_renew)
    c = API.TraeClient(name)
    st = c.status()
    try:
        ent = c.entitlements()
        st["balance"] = ent.get("total_balance")
    except Exception as exc:
        st["balance_error"] = str(exc)
    st.update({"name": name, "user_id": c.user_id(),
               "days_left": round(API.days_left(name), 2)})
    # 连签天数：上游不提供，用本地记录（T+1 递增）
    streak_n = 0
    try:
        import trae_streak as SK
        streak_n = SK.streak(name)
    except Exception:
        pass
    return {"result": "OK", "body": {"data": {
        "today_checked_in": st["checked_in"],
        "device_checked_in": bool(st.get("did_checked_in")),
        "streak_days": streak_n,
        "today_credit": (st["credits"] + st["extra_credits"]) if st["checked_in"] else 0,
        "credits": st["credits"],
        "extra_credits": st["extra_credits"],
        "balance": st.get("balance"),
        "user_id": st["user_id"],
        "days_left": st["days_left"],
        "enable": st["enable"],
    }}}


def do_quota(name: str) -> dict:
    err = _ensure_fresh(name, allow=False)
    if err:
        return {"result": "ERROR", "report": "续期失败：%s" % err}
    c = API.TraeClient(name)
    ent = c.entitlements()
    total = ent.get("total_balance")
    return {"result": "BALANCE", "account": name, "user_id": c.user_id(),
            "total_credits": total,
            "is_pay_freshman": ent.get("is_pay_freshman"),
            "usage": ent.get("usage_summary")}


def checkin_one(name: str) -> dict:
    label = "TRAE(%s)" % name
    err = _ensure_fresh(name)
    if err:
        log("%s 续期失败，跳过：%s" % (label, err))
        return {"name": name, "result": "ERROR", "report": err}

    c = API.TraeClient(name)
    st = c.status()
    log("%s 签到状态：%s（设备今日已签=%s），奖励 %s + %s"
        % (label, "已签" if st["checked_in"] else "未签",
           "是" if st.get("did_checked_in") else "否", st["credits"], st["extra_credits"]))

    out = {"name": name, "user_id": c.user_id(), "before": st, "claimed": False,
           "device_claimed": bool(st.get("did_checked_in")), "error": ""}

    if st["checked_in"]:
        log("%s 这个账号今天已经签过，不重复领" % label)
        # 补记连签：可能是在别的客户端签的，本地还没记
        try:
            import trae_streak as SK
            mk = SK.mark(name)
            out["streak"] = mk.get("streak")
        except Exception:
            pass
    elif st.get("did_checked_in"):
        # 同一台设备每天只算一次：别的账号今天已经在这台机器上签过了
        log("%s 本设备今日已被其他账号签到（9095），这个账号只能等明天" % label)
    elif not st["enable"]:
        log("%s 签到活动当前不可用（enable=false）" % label)
        out["error"] = "checkin disabled"
    else:
        # 9004 = 订单参数异常。曾经以为是"连续签到太快"的时序问题，
        # 实测加了 5 秒间隔重试仍然失败，说明是账号侧状态问题
        # （通常是该账号的签到权益/设备绑定异常，需要重新登录客户端刷新）。
        # 所以不重试，直接把原因写清楚，避免无意义等待。
        r = c.claim()
        for _wait in (5, 10, 15, 20):
            if r.get("code") != 9074:
                break
            log("%s 签到拥堵（9074），%d 秒后重试" % (label, _wait))
            time.sleep(_wait)
            r = c.claim()
        if r["ok"]:
            log("%s 签到成功，得到 %s credits" % (label, r.get("credits") or st["credits"]))
            out["claimed"] = True
            # 本地记连签（T+1 递增）：TRAE 上游不提供这个数据
            try:
                import trae_streak as SK
                mk = SK.mark(name)
                out["streak"] = mk.get("streak")
                log("%s 连签 %d 天" % (label, mk.get("streak") or 0))
            except Exception:
                pass
        elif r.get("code") == 9095:
            log("%s 本设备今日已经签到过了（9095），跳过" % label)
            out["device_claimed"] = True
        elif r.get("code") == 9004:
            log("%s 签到失败（9004 订单参数异常）：该账号签到权益异常，"
                "建议在 TRAE 客户端重新登录该账号后再试" % label)
            out["error"] = "9004 订单参数异常（账号侧权益问题，建议重新登录该账号）"
        else:
            log("%s 签到失败：code=%s %s" % (label, r.get("code"), r.get("message")))
            out["error"] = "%s %s" % (r.get("code"), r.get("message"))

    after = c.status()
    out["after"] = after
    try:
        ent = c.entitlements()
        out["balance"] = ent.get("total_balance")
        log("%s 当前余额：%s credits" % (label, out["balance"]))
    except Exception as exc:
        out["balance_error"] = str(exc)
        log("%s 查额度失败：%s" % (label, exc))

    out["result"] = "ERROR" if out["error"] else "OK"
    API.update_entry(name, last_run_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                     last_result=out["result"])
    return out


def target_names(account: str | None) -> list:
    if account:
        return [API.resolve(account)]
    names = API.account_names()
    if not names:
        raise API.TraeError("还没有绑定账号。先登录 TRAE，再运行："
                            "python _internal/trae_signin.py bind <名字>")
    # 轮转：上次跑得最早的排前面（没跑过的优先），保证每天第一个签的不是同一个号
    def key(n):
        return (API.entry(n).get("last_run_at") or "", n)
    return sorted(names, key=key)


def do_auto(account: str | None = None) -> list:
    """逐个账号签到。

    账号之间留间隔：同一台设备连续签到多个账号时，服务端设备维度
    状态还没落盘就发下一个，会返回 9004（订单参数异常）。
    这里顺带做一次间隔，配合 checkin_one 内部的重试。
    """
    results = []
    names = target_names(account)
    for i, name in enumerate(names):
        if i > 0:
            time.sleep(3)          # 给服务端一点时间落盘
        try:
            results.append(checkin_one(name))
        except Exception as exc:
            log("[%s] 异常：%s" % (name, exc))
            results.append({"name": name, "result": "ERROR", "report": str(exc)})
    return results


def do_doctor() -> dict:
    out = {"root": str(API.ROOT), "accounts": [], "registry": str(API.REGISTRY)}
    for name in API.account_names():
        item = {"name": name, "user_id": API.entry(name).get("user_id")}
        try:
            auth = API.load_auth(name)
            item["exp"] = auth.get("exp")
            item["days_left"] = round(API.days_left(name), 2)
            item["headers"] = sorted((auth.get("headers") or {}).keys())
            item["probe"] = API.probe(name)
        except Exception as exc:
            item["error"] = str(exc)
        out["accounts"].append(item)
    if not out["accounts"]:
        out["hint"] = "还没有绑定账号，先 bind"
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="TRAE CN 签到引擎")
    sub = ap.add_subparsers(dest="cmd")
    for c in ("accounts", "auto", "silent", "silent-poll", "silent-growth",
              "status", "quota", "doctor"):
        p = sub.add_parser(c)
        p.add_argument("--account", default=None)
    p = sub.add_parser("bind")
    p.add_argument("name")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("use")
    p.add_argument("name")
    p = sub.add_parser("unbind")
    p.add_argument("name")
    p = sub.add_parser("clear")
    p.add_argument("--no-restart", action="store_true")
    p.add_argument("--keep-device", action="store_true", help="不换设备码")
    p = sub.add_parser("switch")
    p.add_argument("name")
    p.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    try:
        if a.cmd in ("accounts", None):
            names = API.account_names()
            active = API.load_registry().get("active")
            print(json.dumps({
                "active": active,
                "accounts": [{"name": n, "user_id": API.entry(n).get("user_id"),
                              "days_left": round(API.days_left(n), 2),
                              "last_run_at": API.entry(n).get("last_run_at", ""),
                              "last_result": API.entry(n).get("last_result", "")}
                             for n in names],
            }, ensure_ascii=False, indent=1))
            return 0

        if a.cmd == "bind":
            import trae_accounts as A
            print(json.dumps(A.bind(a.name, force=a.force), ensure_ascii=False, indent=1))
            return 0

        if a.cmd == "use":
            import trae_accounts as A
            print(json.dumps(A.use(a.name), ensure_ascii=False, indent=1))
            return 0

        if a.cmd == "unbind":
            import trae_accounts as A
            print(json.dumps(A.unbind(a.name), ensure_ascii=False, indent=1))
            return 0

        if a.cmd == "clear":
            import trae_accounts as A
            print(json.dumps(A.clear_local(restart=not a.no_restart,
                                           rotate_device=not a.keep_device),
                             ensure_ascii=False, indent=1))
            return 0

        if a.cmd == "switch":
            import trae_switch as S
            print(json.dumps(S.switch(a.name, dry_run=a.dry_run),
                             ensure_ascii=False, indent=1))
            return 0

        if a.cmd == "status":
            name = API.resolve(a.account)
            out = do_status(name)
            print(json.dumps(out, ensure_ascii=False))
            return 0 if out.get("result") == "OK" else 1

        if a.cmd == "quota":
            name = API.resolve(a.account)
            print(json.dumps(do_quota(name), ensure_ascii=False))
            return 0

        if a.cmd in ("auto", "silent", "silent-poll", "silent-growth"):
            res = do_auto(a.account)
            print(json.dumps({"result": "OK", "accounts": res}, ensure_ascii=False))
            return 0 if all(r.get("result") == "OK" for r in res) else 1

        if a.cmd == "doctor":
            print(json.dumps(do_doctor(), ensure_ascii=False, indent=1))
            return 0
    except Exception as exc:
        log("失败：%s" % exc)
        print(json.dumps({"result": "ERROR", "report": str(exc)}, ensure_ascii=False))
        return 1

    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
