# -*- coding: utf-8 -*-
"""切换 WorkBuddy 桌面端当前登录账号。

原理：signin.py 的 bind 把客户端凭据文件原样复制成 accounts/<hash>.info 快照，
其中 auth/account/accounts/allAccounts 一应俱全，且所有快照的加密 keyId 一致
（机器级密钥，不随账号变化）。因此把目标账号的快照写回客户端凭据文件后重启
客户端，即可恢复该账号的登录态。

流程（保证原子与安全）：
  1. 校验目标账号、凭据快照、uid 与客户端路径
  2. 备份当前凭据到 accounts/.switch-backup-<原uid>.info（供 --restore）
  3. 退出客户端（先 CloseMainWindow，超时再 Stop-Process -Force）
  4. 等待所有 WorkBuddy 进程结束（否则客户端可能把内存态写回覆盖）
  5. 把目标快照原子写入客户端凭据文件
  6. 重启客户端
  7. 回读凭据 uid，确认已切换

用法：
  python switch.py <账号名>            # 切换（会重启客户端，当前会话中断）
  python switch.py <账号名> --dry-run  # 只检查并显示计划，不改动
  python switch.py --status            # 显示当前客户端登录 uid
  python switch.py --restore           # 从最近备份恢复凭据并重启客户端

本脚本不打印、不外传任何令牌，只输出 uid 前缀等安全信息。
"""
import json
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import signin  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ACCOUNTS = signin.accounts_dir()
BACKUP_PREFIX = ".switch-backup-"

POWERSHELL = "powershell.exe"


def _out(result, report, **extra):
    d = {"result": result, "report": report, "needs_attention": result in ("ERROR", "SWITCH_FAILED")}
    d.update(extra)
    return d


def emit(d):
    print(json.dumps(d, ensure_ascii=False))
    return d


def auth_path():
    path, _ = signin.find_auth_file()
    return path


def runtime_path():
    """返回 (exe_or_None, error_or_None)，兼容 find_workbuddy_runtime 抛异常的行为。"""
    try:
        return signin.find_workbuddy_runtime(), None
    except Exception as exc:
        code = getattr(exc, "code", None) or type(exc).__name__
        return None, str(code)


def uid_of(info_path):
    try:
        d = json.load(open(info_path, encoding="utf-8"))
        return (d.get("account") or {}).get("uid") or ""
    except Exception:
        return ""


def keyid_of(info_path):
    try:
        d = json.load(open(info_path, encoding="utf-8"))
        env = ((d.get("auth") or {}).get("accessToken") or {}).get("envelope") or ""
        if env:
            import base64
            meta = base64.b64decode(env).decode("utf-8", "ignore")
            return json.loads(meta.split("}")[0] + "}").get("keyId", "") if meta.startswith("{") else ""
    except Exception:
        pass
    return ""


def ps(script):
    """执行 PowerShell，返回 (stdout, returncode)。"""
    try:
        proc = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, creationflags=FLAGS,
        )
        return proc.stdout.strip(), proc.returncode
    except Exception as exc:
        return "%s: %s" % (type(exc).__name__, exc), -1


def client_pids():
    out, _ = ps("@(Get-Process -Name WorkBuddy -ErrorAction SilentlyContinue).Id")
    nums = [int(x) for x in out.replace("\r", "").split("\n") if x.strip().isdigit()]
    return nums


def quit_client():
    """先优雅关闭主窗口，超时则强制结束所有 WorkBuddy 进程。"""
    pids = client_pids()
    if not pids:
        return True, "客户端未在运行"
    ps("Get-Process -Name WorkBuddy -ErrorAction SilentlyContinue | "
       "ForEach-Object { $_.CloseMainWindow() | Out-Null }")
    for _ in range(10):
        if not client_pids():
            return True, "已优雅退出 %d 个进程" % len(pids)
        time.sleep(0.5)
    ps("Stop-Process -Name WorkBuddy -Force -ErrorAction SilentlyContinue")
    for _ in range(10):
        if not client_pids():
            return True, "已强制结束 %d 个进程" % len(pids)
        time.sleep(0.5)
    return False, "仍无法结束进程：%s" % client_pids()


def start_client(exe):
    subprocess.Popen([exe], cwd=os.path.dirname(exe),
                     creationflags=subprocess.DETACHED_PROCESS |
                     getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                     close_fds=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.8)
    return bool(client_pids())


def backup_current(path):
    if not path or not os.path.isfile(path):
        return None, "无当前凭据可备份"
    uid = uid_of(path) or "unknown"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = os.path.join(ACCOUNTS, "%s%s-%s.info" % (BACKUP_PREFIX, uid[:8], stamp))
    try:
        shutil.copy2(path, bak)
        return bak, uid
    except Exception as exc:
        return None, "备份失败：%s: %s" % (type(exc).__name__, exc)


def atomic_write(src, dst):
    tmp = dst + ".switch-tmp"
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def status_cmd():
    path = auth_path()
    if not path:
        return emit(_out("NO_AUTH", "未找到客户端凭据文件"))
    uid = uid_of(path)
    return emit(_out("STATUS", "当前客户端登录 uid：%s" % (uid[:8] if uid else "(空)"),
                     uid_prefix=uid[:8], running=bool(client_pids())))


def restore_cmd():
    path = auth_path()
    if not path:
        return emit(_out("NO_AUTH", "未找到客户端凭据文件"))
    backups = sorted([f for f in os.listdir(ACCOUNTS)
                      if f.startswith(BACKUP_PREFIX) and f.endswith(".info")],
                     key=lambda f: os.path.getmtime(os.path.join(ACCOUNTS, f)), reverse=True)
    if not backups:
        return emit(_out("ERROR", "没有可恢复的备份"))
    bak = os.path.join(ACCOUNTS, backups[0])
    ok, msg = quit_client()
    if not ok:
        return emit(_out("SWITCH_FAILED", "退出客户端失败：" + msg))
    try:
        atomic_write(bak, path)
    except Exception as exc:
        return emit(_out("SWITCH_FAILED", "写回备份失败：%s: %s" % (type(exc).__name__, exc)))
    exe, err = runtime_path()
    if exe:
        start_client(exe)
    return emit(_out("RESTORED", "已从 %s 恢复凭据并重启客户端" % backups[0],
                     uid_prefix=uid_of(path)[:8], restart_error=err))


def switch(name, dry_run=False):
    # 1. 校验账号与快照
    try:
        entry = signin.find_account(name)
    except signin.AccountsError as exc:
        return emit(exc.output())
    snap = signin.credential_path(entry)
    if not os.path.isfile(snap):
        return emit(_out("ERROR", "账号「%s」的凭据快照不存在：%s" % (name, snap)))
    target_uid = uid_of(snap)
    if entry.get("uid") and target_uid and target_uid != entry["uid"]:
        return emit(_out("ERROR", "快照 uid 与账号记录不符，请 bind %s --force 后重试" % name,
                         snapshot_uid=target_uid[:8], registry_uid=entry["uid"][:8]))

    path = auth_path()
    exe, err = runtime_path()
    cur_uid = uid_of(path) if path else ""
    key_src, key_dst = keyid_of(snap), keyid_of(path) if path else ""

    plan = {
        "account": name,
        "target_uid": target_uid[:8],
        "current_uid": cur_uid[:8],
        "snapshot": os.path.basename(snap),
        "auth_file": path,
        "client_exe": exe,
        "keyid_match": bool(key_src and key_src == key_dst),
    }

    if not exe:
        return emit(_out("RUNTIME_NOT_FOUND", "未找到客户端：" + str(err), **plan))
    if key_src and key_dst and key_src != key_dst:
        return emit(_out("KEY_MISMATCH", "快照加密密钥与当前客户端不一致，不能用本客户端切换该账号", **plan))
    if cur_uid and target_uid and cur_uid == target_uid:
        return emit(_out("ALREADY", "客户端当前已是账号「%s」，无需切换" % name, **plan))

    if dry_run:
        plan["steps"] = ["备份当前凭据", "退出客户端", "写入目标快照", "重启客户端", "校验 uid"]
        return emit(_out("DRY_RUN", "检查通过，可以切换（dry-run 未做任何改动）", **plan))

    # 2. 备份
    bak, bak_uid = backup_current(path)
    if bak is None:
        return emit(_out("ERROR", "备份失败，已中止：" + str(bak_uid)))

    # 3. 退出客户端
    ok, msg = quit_client()
    if not ok:
        return emit(_out("SWITCH_FAILED", "退出客户端失败，凭据未改动：" + msg,
                         backup=os.path.basename(bak)))

    # 4+5. 写入目标快照（原子写）
    try:
        atomic_write(snap, path)
    except Exception as exc:
        # 尝试把备份写回，尽量恢复原状
        try:
            atomic_write(bak, path)
        except Exception:
            pass
        return emit(_out("SWITCH_FAILED", "写入凭据失败，已尝试回滚：%s: %s" %
                         (type(exc).__name__, exc), backup=os.path.basename(bak)))

    # 6. 重启（尽力而为）
    # 凭据已经原子写入，切号在这里就已经成功。客户端进程是否立刻可被检测到，
    # 取决于进程名/启动器/清场配置，跟"切换账号"本身无关 —— 旧版因为
    # 检测不到 WorkBuddy-app.exe 就返回 SWITCH_FAILED，导致界面误报
    # "切换未完成"。现在只尝试启动，绝不因为启动检测失败而否定已完成的切换。
    start_client(exe)

    # 7. 校验凭据 uid（这是切换是否成功的唯一标准）
    final_uid = uid_of(path)
    if final_uid and final_uid == target_uid:
        return emit(_out("SWITCHED", "已切到账号「%s」（uid %s）" %
                         (name, final_uid[:8]), uid_prefix=final_uid[:8],
                         backup=os.path.basename(bak), **{k: plan[k] for k in ("account", "target_uid", "current_uid")}))
    # uid 对不上才是真失败 —— 凭据没写对，需要复核
    return emit(_out("SWITCH_FAILED", "凭据 uid 校验异常（读到 %s，期望 %s），请运行 --status 复核" %
                     (final_uid[:8] if final_uid else "(空)", target_uid[:8]),
                     backup=os.path.basename(bak), uid_prefix=(final_uid or "")[:8]))


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if args[0] == "--status":
        status_cmd()
        return 0
    if args[0] == "--restore":
        restore_cmd()
        return 0
    name = args[0]
    dry = "--dry-run" in args
    switch(name, dry_run=dry)
    return 0


if __name__ == "__main__":
    sys.exit(main())
