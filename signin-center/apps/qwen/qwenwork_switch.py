# -*- coding: utf-8 -*-
"""千问办公 · 账号切换（挂件自带的最小客户端能力）。

客户端同一时刻只认 `auth-v2.dat` 里的那一份身份，所以「切换账号」就是：

    1. 备份当前 auth-v2.dat
    2. 退出客户端（QwenWorkCN.exe + qwenworkhelper.exe）
    3. 把目标账号的快照原子写进 auth-v2.dat
    4. 带 --remote-debugging-port 重启客户端
    5. 回读登录状态校验；**如果客户端拒绝了目标凭据，就停在登录页
       不回滚**，等用户在客户端里手动登录（登录后点「刷新当前账号」同步快照）。
       只有连快照文件都写不进去、客户端起不来的情况才回滚原账号。

不依赖 CDP 做中转：中转按 `accounts/` 快照逐号签 token。
CDP 只用于「用客户端自己的会话签到」，因为签到网关不认 OAuth token。

## 命令

    python qwenwork_switch.py --status          看当前登录 / 客户端是否在跑
    python qwenwork_switch.py --dry-run 6309    只演示会做什么
    python qwenwork_switch.py 6309              切到 6309
    python qwenwork_switch.py --restore         回滚到最近一次自动备份
    python qwenwork_switch.py --clear-credential 清除本地登录态 + 换设备码（重新登录用）
"""

import glob
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid

import qwenwork_accounts as ACC
import qwenwork_auth as A

CLIENT_EXE = r"D:\QwenWorkCN\2.5.1-26120807\QwenWorkCN.exe"
LAUNCHER_EXE = r"D:\QwenWorkCN\Launcher.exe"
PROC_NAMES = ("QwenWorkCN.exe", "qwenworkhelper.exe")
DEBUG_PORT = 9444

BACKUP_DIR = os.path.join(ACC.ACCOUNTS_DIR, "switch-backups")

NO_WIN = 0x08000000
DETACHED = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


# ---------------------------------------------------------------------------
# 基础查询
# ---------------------------------------------------------------------------
def auth_path() -> str:
    return os.path.join(A.data_dir(), "auth-v2.dat")


def auth_file_present() -> bool:
    return os.path.isfile(auth_path())


def client_running() -> bool:
    """有没有 QwenWorkCN.exe 在跑。

    tasklist 在中文系统上输出 GBK，进程不存在时还会打印本地化提示；
    这里按字节读再解码，避免 utf-8 解码异常。
    """
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq QwenWorkCN.exe", "/NH"],
            capture_output=True, timeout=15, creationflags=NO_WIN)
        text = (out.stdout or b"").decode("mbcs", "replace")
        return "QwenWorkCN.exe" in text
    except Exception:
        return False


def current_state() -> dict:
    """当前客户端登录的账号 + 进程状态。"""
    st = {"ok": True, "uid": "", "name": "", "alias": "",
          "client_running": client_running(),
          "auth_file": auth_path(), "auth_exists": auth_file_present(),
          "error": ""}
    try:
        ident = A.load_identity()
    except Exception as e:
        st["ok"] = False
        st["error"] = "%s: %s" % (type(e).__name__, e)
        return st
    user = ident.get("user") or {}
    st["uid"] = user.get("id") or ""
    st["nickname"] = user.get("name") or ""
    st["expires_at"] = ident.get("expiresAt") or ""
    # 客户端在 refresh 失败后会把 phase 写成 reauth_required，此时界面停在登录页，
    # 虽然 auth-v2.dat 里的 uid 还是旧账号，但不能算「已登录」。
    st["needs_relogin"] = ((ident.get("webIdentitySession") or {}).get("phase")
                           == "reauth_required")
    for a in ACC.list_accounts_light():
        if a.get("uid") == st["uid"]:
            st["name"] = a.get("name") or ""
            st["alias"] = a.get("alias") or ""
            break
    return st


def _uid_of_file(path: str) -> str:
    """解任意一份快照/当前凭据的 uid。"""
    ident = ACC.load_identity_from(path)
    return (ident.get("user") or {}).get("id") or ""


def _iso_epoch(s: str):
    if not s:
        return None
    try:
        import datetime
        return datetime.datetime.fromisoformat(str(s).strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 凭据保鲜 / 体检
# ---------------------------------------------------------------------------
def credential_health(entry: dict) -> dict:
    """体检一份账号快照：能不能解、什么时候过期、是否被要求重登。"""
    h = {"ok": False, "access_at": "", "refresh_at": "", "access_expired": False,
         "refresh_expired": False, "needs_relogin": False, "error": ""}
    try:
        ident = ACC.load_account_identity(entry)
    except Exception as e:
        h["error"] = "%s: %s" % (type(e).__name__, e)
        return h
    h["ok"] = bool(ident.get("token"))
    h["access_at"] = ident.get("expiresAt") or ""
    h["refresh_at"] = ident.get("refreshTokenExpiresAt") or ""
    now = time.time()
    acc = _iso_epoch(h["access_at"])
    ref = _iso_epoch(h["refresh_at"])
    h["access_expired"] = bool(acc and acc <= now)
    h["refresh_expired"] = bool(ref and ref <= now)
    h["needs_relogin"] = ((ident.get("webIdentitySession") or {}).get("phase")
                          == "reauth_required")
    return h


def capture_current_account() -> dict:
    """把客户端当前的 auth-v2.dat 回写进它所属账号的快照。

    客户端每次启动都会刷新并**轮换** refreshToken；快照不跟着更新，
    下次切回这个账号就会被服务端 invalid_grant 拒掉 —— 这正是「来回切不了」的根因。
    """
    try:
        st = current_state()
    except Exception:
        return {}
    if not st.get("uid"):
        return {}
    entry = next((a for a in ACC.list_accounts_light()
                  if a.get("uid") == st["uid"]), None)
    src = auth_path()
    if not entry or not os.path.isfile(src):
        return {}
    with open(src, "rb") as f:
        raw = f.read()
    dst = ACC.credential_path(entry)
    if os.path.isfile(dst):
        with open(dst, "rb") as f:
            if f.read() == raw:
                return {"name": entry.get("name"), "changed": False}
    try:
        _write_bytes_atomic(dst, raw)
    except Exception:
        return {}
    doc = ACC.load_registry()
    for a in doc["accounts"]:
        if a.get("uid") == st["uid"]:
            a["token_expires"] = st.get("expires_at") or a.get("token_expires")
            a["credential_synced_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    ACC.save_registry(doc)
    return {"name": entry.get("name"), "changed": True}


def refresh_snapshot(entry: dict) -> dict:
    """用 refreshToken 续期，并把新 token 写回快照。"""
    ident = ACC.load_account_identity(entry)
    new = A.refresh_tokens(ident)
    if not A.query_balance(new).get("ok"):
        raise RuntimeError("续期拿到的 token 不可用")
    _write_bytes_atomic(ACC.credential_path(entry), A.dumps_identity_bytes(new))
    doc = ACC.load_registry()
    for a in doc["accounts"]:
        if a.get("name") == entry.get("name"):
            a["token_expires"] = new.get("expiresAt") or ""
            a["credential_refreshed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    ACC.save_registry(doc)
    return {"ok": True, "expires_at": new.get("expiresAt") or ""}


def ensure_usable(entry: dict) -> dict:
    """切换前准备目标凭据：能续期就续期；续不上不拦路，交给启动后校验判定。

    注意 refreshTokenExpiresAt 只是客户端登录时写的临时标记（登录 +1h 左右），
    刷新成功后会变成 null，并不等于 refreshToken 真的失效，所以不能据此硬拦。
    """
    name = entry.get("name")
    h = credential_health(entry)
    if not h["ok"]:
        raise RuntimeError("「%s」的凭据读不出来：%s" % (name, h["error"] or "未知原因"))
    if h["needs_relogin"] or h["access_expired"] or h["refresh_expired"]:
        try:
            refresh_snapshot(entry)
            h = credential_health(entry)
            h["refreshed"] = True
        except Exception as e:
            h["refresh_error"] = str(e)[:200]
    return h


# ---------------------------------------------------------------------------
# 备份
# ---------------------------------------------------------------------------
def backup_current() -> str:
    """把当前 auth-v2.dat 原样复制一份到 accounts/switch-backups/。"""
    src = auth_path()
    if not os.path.isfile(src):
        return ""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    uid = ""
    try:
        uid = _uid_of_file(src)[:8]
    except Exception:
        pass
    name = "auto-%s-%s.dat" % (uid or "unknown", stamp)
    dst = os.path.join(BACKUP_DIR, name)
    shutil.copy2(src, dst)
    # 只留最近 10 份，别无限涨
    try:
        files = sorted(
            (os.path.join(BACKUP_DIR, f) for f in os.listdir(BACKUP_DIR)
             if f.endswith(".dat")),
            key=os.path.getmtime, reverse=True)
        for p in files[10:]:
            os.remove(p)
    except OSError:
        pass
    return dst


def latest_backup() -> str:
    if not os.path.isdir(BACKUP_DIR):
        return ""
    files = [os.path.join(BACKUP_DIR, f) for f in os.listdir(BACKUP_DIR)
             if f.endswith(".dat")]
    if not files:
        return ""
    return max(files, key=os.path.getmtime)


# ---------------------------------------------------------------------------
# 退出 / 启动
# ---------------------------------------------------------------------------
def _kill_tree(force: bool) -> None:
    for pname in PROC_NAMES:
        cmd = ["taskkill", "/IM", pname, "/T"]
        if force:
            cmd.append("/F")
        try:
            subprocess.run(cmd, capture_output=True, timeout=20, creationflags=NO_WIN)
        except Exception:
            pass


def quit_client(timeout: int = 25) -> bool:
    """优雅退出 → 等不到就强杀。返回是否已全部退出。"""
    if not client_running():
        return True
    _kill_tree(force=False)
    t0 = time.time()
    while time.time() - t0 < max(6, timeout // 2):
        if not client_running():
            return True
        time.sleep(0.4)
    _kill_tree(force=True)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not client_running():
            return True
        time.sleep(0.4)
    return not client_running()


def start_client(debug_port: int | None = DEBUG_PORT, exe: str | None = None) -> bool:
    """启动客户端（默认带调试端口，方便挂件用客户端会话签到）。"""
    target = exe or CLIENT_EXE
    if not os.path.isfile(target):
        target = LAUNCHER_EXE
    if not os.path.isfile(target):
        raise RuntimeError("找不到千问办公客户端：%s" % CLIENT_EXE)
    args = [target]
    if debug_port:
        args.append("--remote-debugging-port=%d" % debug_port)
    subprocess.Popen(args, cwd=os.path.dirname(target),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True,
                     creationflags=(DETACHED) | 0x08000000)
    # 等主进程起来（Electron 起窗要几秒）
    t0 = time.time()
    while time.time() - t0 < 40:
        if client_running():
            return True
        time.sleep(0.5)
    return client_running()


def wait_client_ready(timeout: int = 45) -> bool:
    """等客户端进程 + 调试端口都就绪（签到前的准备）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if client_running():
            try:
                import qwenwork_cdp as CDP
                if CDP.available():
                    return True
            except Exception:
                pass
        time.sleep(1.0)
    return False


# ---------------------------------------------------------------------------
# 写凭据
# ---------------------------------------------------------------------------
def _write_bytes_atomic(dst: str, raw: bytes, retries: int = 40) -> None:
    """先写临时文件再 os.replace；客户端刚退出时句柄可能还没释放，所以要重试。"""
    last = None
    tmp = dst + ".switchtmp"
    for _ in range(retries):
        try:
            with open(tmp, "wb") as f:
                f.write(raw)
            os.replace(tmp, dst)
            return
        except OSError as e:
            last = e
            time.sleep(0.3)
    raise RuntimeError("写入凭据失败（文件被占用？）：%s" % last)


def apply_snapshot(path: str, expect_uid: str = "", verify_timeout: int = 15) -> dict:
    """把一份快照写进当前 auth-v2.dat，并回读校验 uid。"""
    if not os.path.isfile(path):
        raise RuntimeError("快照不存在：%s" % path)
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:3] != b"v10":
        raise RuntimeError("快照格式不对（前缀 %r）" % raw[:3])

    target_uid = expect_uid or _uid_of_file(path)
    dst = auth_path()
    _write_bytes_atomic(dst, raw)

    # 客户端可能同时写这个文件，给一小段时间等它稳定
    t0 = time.time()
    last_uid = ""
    while time.time() - t0 < verify_timeout:
        try:
            last_uid = (A.load_identity().get("user") or {}).get("id") or ""
        except Exception:
            last_uid = ""
        if last_uid == target_uid:
            return {"ok": True, "uid": last_uid, "written": dst}
        time.sleep(0.5)
    raise RuntimeError("回读 uid 不一致：期望 %s，实际 %s"
                       % (target_uid[:8], (last_uid or "空")[:8]))


# ---------------------------------------------------------------------------
# 本地清除凭证（换号 / 重新登录）
# ---------------------------------------------------------------------------
def current_device_id() -> str:
    """设备码：优先读凭据里的 loginDeviceId，读不到就查同步表。"""
    try:
        d = A.load_identity().get("loginDeviceId") or ""
        if d:
            return d
    except Exception:
        pass
    try:
        conn = sqlite3.connect(os.path.join(A.data_dir(), "data", "agents.db"))
        row = conn.execute(
            "SELECT device_id FROM desktop_metadata_v2_sync_bootstrap LIMIT 1").fetchone()
        conn.close()
        if row and row[0]:
            return str(row[0]).split(":")[0]
    except Exception:
        pass
    return ""


def _replace_in_db(db_path: str, old: str, new: str) -> int:
    """把库里所有文本列中的旧设备码替换掉（客户端必须先退出）。"""
    if not os.path.isfile(db_path):
        return 0
    conn = sqlite3.connect(db_path)
    n = 0
    try:
        tabs = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        for t in tabs:
            for c in conn.execute('PRAGMA table_info("%s")' % t).fetchall():
                name, ctype = c[1], (c[2] or "").upper()
                if not any(x in ctype for x in ("TEXT", "CHAR", "CLOB")):
                    continue
                cur = conn.execute(
                    'UPDATE "%s" SET "%s" = REPLACE("%s", ?, ?) WHERE "%s" LIKE ?'
                    % (t, name, name, name), (old, new, "%" + old + "%"))
                n += cur.rowcount or 0
        conn.commit()
    finally:
        conn.close()
    return n


def _replace_in_file(path: str, old: str, new: str) -> bool:
    try:
        with open(path, "rb") as f:
            raw = f.read()
        if old.encode() not in raw:
            return False
        with open(path, "wb") as f:
            f.write(raw.replace(old.encode(), new.encode()))
        return True
    except OSError:
        return False


def clear_local_credentials(randomize_device: bool = True,
                            relaunch: bool = True) -> dict:
    """退出客户端 → 删掉本地登录态 → 换一个新设备码 → 重新拉起（停在登录页）。

    只清客户端那份登录身份，accounts/ 里的账号快照不动（中转/查询照常）。
    """
    root = A.data_dir()
    old_dev = current_device_id()
    rep = {"ok": True, "old_device": old_dev, "new_device": "",
           "removed": [], "touched": [], "relaunched": False}

    if not quit_client():
        raise RuntimeError("客户端退不掉，先手动关掉千问办公再试")

    # 0) 先把当前账号的最新凭据存进快照，别把还能用的 refresh 链跟着删没了
    saved = capture_current_account()
    if saved.get("name"):
        rep["touched"].append("快照已同步：%s" % saved["name"])

    # 1) 备份 + 删除登录态
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for name in ("auth-v2.dat", "auth.dat"):
        p = os.path.join(root, name)
        if not os.path.isfile(p):
            continue
        os.makedirs(BACKUP_DIR, exist_ok=True)
        try:
            shutil.copy2(p, os.path.join(BACKUP_DIR,
                                         "cleared-%s-%s" % (stamp, name)))
        except OSError:
            pass
        try:
            os.remove(p)
            rep["removed"].append(name)
        except OSError as e:
            raise RuntimeError("删不掉 %s：%s" % (name, e))

    # 2) 换设备码（同步库 + 遥测缓存 + 安装来源 + 媒体盐）
    if randomize_device:
        new_dev = str(uuid.uuid4())
        rep["new_device"] = new_dev
        if old_dev:
            n = _replace_in_db(os.path.join(root, "data", "agents.db"),
                               old_dev, new_dev)
            if n:
                rep["touched"].append("agents.db(%d 行)" % n)
            targets = [os.path.join(root, "diagnostics", "crash-upload",
                                    "crash-context.json")]
            targets += glob.glob(os.path.join(root, "growth", "*.json"))
            for p in targets:
                if _replace_in_file(p, old_dev, new_dev):
                    rep["touched"].append(os.path.relpath(p, root))
        p = os.path.join(root, "browser-connector-install-source.json")
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            doc["installSourceId"] = str(uuid.uuid4())
            with open(p, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False)
            rep["touched"].append("browser-connector-install-source.json")
        except (OSError, ValueError):
            pass
        p = os.path.join(root, "Preferences")
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            media = doc.setdefault("electron", {}).setdefault("media", {})
            media["device_id_salt"] = uuid.uuid4().hex.upper()
            with open(p, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False)
            rep["touched"].append("Preferences")
        except (OSError, ValueError):
            pass

    # 3) 重新拉起（会停在登录页）
    if relaunch:
        try:
            rep["relaunched"] = start_client(DEBUG_PORT)
        except Exception:
            rep["relaunched"] = False

    rep["report"] = "已清除本地凭证%s；客户端%s，请重新登录" % (
        "，设备码已换新（%s…）" % rep["new_device"][:8] if rep["new_device"] else "",
        "已重启" if rep["relaunched"] else "没起来")
    return rep


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def _log_dirs() -> set:
    try:
        return set(os.listdir(os.path.join(A.data_dir(), "logs")))
    except OSError:
        return set()


def _new_log_text(before: set) -> str:
    """本轮启动产生的客户端日志（用来判断到底有没有登录成功）。"""
    root = os.path.join(A.data_dir(), "logs")
    chunks = []
    for d in sorted(_log_dirs() - before):
        p = os.path.join(root, d, "main.log")
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    chunks.append(f.read())
            except OSError:
                pass
    return "\n".join(chunks)


def start_and_verify(target_uid: str, debug_port: int = DEBUG_PORT,
                     timeout: int = 75) -> dict:
    """启动客户端，并确认真的进了主界面（而不是停在登录页）。

    只比对 auth-v2.dat 里的 uid 不够：refresh 失败时客户端会把文件里
    webIdentitySession.phase 改成 reauth_required 并弹回登录页。日志里的
    `no authenticated user` 是这一步最可靠的信号。
    """
    before = _log_dirs()
    if not start_client(debug_port):
        raise RuntimeError("客户端没能启动（QwenWorkCN.exe 一直没出现）")
    ok_mark = 'Status snapshot written {"loggedIn":true,"userId":"%s"' % target_uid
    started = time.time()
    deadline = started + timeout
    grace_until = 0.0
    while time.time() < deadline:
        text = _new_log_text(before)
        if "no authenticated user" in text:
            raise RuntimeError(
                "客户端拒绝了这份凭据，停在登录页。\n"
                "请在客户端里用该账号重新登录一次，"
                "再点挂件「刷新当前账号（自动识别）」覆盖旧快照。")
        if not grace_until and ok_mark in text:
            grace_until = time.time() + 6
        if grace_until and time.time() >= grace_until:
            return {"ok": True}
        if time.time() - started > 10 and not client_running():
            raise RuntimeError("客户端启动后立刻退出了")
        time.sleep(1)
    if grace_until:
        return {"ok": True}
    raise RuntimeError("等了 %d 秒，客户端还没完成登录" % timeout)


def _rollback(backup: str, debug_port: int) -> None:
    if not backup:
        return
    try:
        quit_client()
        with open(backup, "rb") as f:
            _write_bytes_atomic(auth_path(), f.read())
        start_client(debug_port)
    except Exception:
        pass


def switch(name: str, dry_run: bool = False, debug_port: int = DEBUG_PORT) -> dict:
    """切换到 name 账号（名字或 alias）。"""
    entry = ACC.find_account(name)
    if not entry:
        raise RuntimeError("没有账号「%s」" % name)
    target = ACC.credential_path(entry)
    if not os.path.isfile(target):
        raise RuntimeError("「%s」的凭据快照丢失：%s" % (entry.get("name"), target))

    target_uid = entry.get("uid") or _uid_of_file(target)
    cur = current_state()
    if (cur.get("uid") == target_uid and cur.get("client_running")
            and not cur.get("needs_relogin")):
        # 顺手把客户端最新凭据同步回快照（客户端可能自己轮换过）
        capture_current_account()
        doc = ACC.load_registry()
        doc["active"] = entry.get("name")
        ACC.save_registry(doc)
        return {"ok": True, "skipped": True, "name": entry.get("name"),
                "uid": target_uid, "report": "已经是「%s」，无需切换" % entry.get("name")}

    if dry_run:
        h = credential_health(entry)
        return {"ok": True, "dry_run": True, "name": entry.get("name"),
                "uid": target_uid,
                "from": cur.get("name") or cur.get("uid") or "(未知)",
                "snapshot": target, "health": h,
                "report": "会先保存当前账号的最新凭据 → 退出客户端 → 写入 %s → "
                          "带调试端口 %s 重启并校验登录；目标凭据 access=%s refresh=%s"
                          % (os.path.basename(target), debug_port,
                             h["access_at"] or "-", h["refresh_at"] or "-")}

    # 1) 先把现在登录的账号的最新凭据存回快照（客户端轮换过 token）
    captured = capture_current_account()
    # 2) 目标凭据体检：过期能续就续，续不了直接报「需要重新登录」
    ensure_usable(entry)

    backup = backup_current()
    if not quit_client():
        raise RuntimeError("客户端退不掉（QwenWorkCN.exe / qwenworkhelper.exe 仍在跑）")

    try:
        apply_snapshot(target, target_uid)
    except Exception:
        # 连文件都没写进去，客户端也没有可用登录态 —— 这种才回滚
        _rollback(backup, debug_port)
        raise

    try:
        start_and_verify(target_uid, debug_port)
    except Exception as e:
        # 凭据没被客户端接受（常见：access/refresh 都过期，客户端停在登录页）。
        # 此时**不要**切回原来的账号 —— 把客户端留在登录页，等用户手动登录。
        if not client_running():
            try:
                start_client(debug_port)
            except Exception:
                pass
        if client_running():
            try:
                doc = ACC.load_registry()
                doc["active"] = entry.get("name")
                ACC.save_registry(doc)
            except Exception:
                pass
            return {
                "ok": False, "needs_login": True,
                "name": entry.get("name"), "uid": target_uid,
                "from": cur.get("name") or cur.get("uid") or "",
                "backup": backup,
                "report": ("「%s」的凭据没被客户端接受，已停在登录页，没有切回原账号。\n\n"
                           "请在这个登录窗口手动登录「%s」；登录成功后点挂件菜单里的"
                           "「刷新当前账号（自动识别）」，凭据会自动更新，之后就正常了。\n\n"
                           "原因：%s"
                           % (entry.get("name"), entry.get("name"), str(e)[:400])),
            }
        # 客户端实在起不来：退回原账号，至少留一个能用的环境
        _rollback(backup, debug_port)
        raise

    doc = ACC.load_registry()
    doc["active"] = entry.get("name")
    ACC.save_registry(doc)
    # 客户端这次启动又会轮换 refreshToken，等它落盘后再抓一次，
    # 否则快照会永远落后一代，下次切回来就 invalid_grant
    time.sleep(1.5)
    synced = capture_current_account()
    return {"ok": True, "name": entry.get("name"), "uid": target_uid,
            "from": cur.get("name") or cur.get("uid") or "",
            "captured": captured, "synced": synced, "backup": backup,
            "report": "已切换到「%s」" % entry.get("name")}



def restore_latest() -> dict:
    """回滚到最近一次自动备份。"""
    p = latest_backup()
    if not p:
        raise RuntimeError("没有可用的自动备份")
    uid = _uid_of_file(p)
    quit_client()
    apply_snapshot(p, uid)
    start_client(DEBUG_PORT)
    return {"ok": True, "uid": uid, "from": p,
            "report": "已回滚到 %s" % os.path.basename(p)}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _main(argv) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    if argv[0] == "--status":
        st = current_state()
        print("客户端运行: %s" % ("是" if st["client_running"] else "否"))
        print("当前账号  : %s（%s）uid=%s"
              % (st.get("name") or "-", st.get("nickname") or "-",
                 (st.get("uid") or "-")[:8]))
        if st.get("needs_relogin"):
            print("登录状态  : 需重新登录（客户端停在登录页）")
        if st.get("error"):
            print("读取失败  : %s" % st["error"])
        for a in ACC.list_accounts_light():
            mark = " ←当前" if a.get("uid") == st.get("uid") else ""
            h = credential_health(a)
            if h["needs_relogin"] or not h["ok"]:
                mark += "  ⚠ 凭据失效，需重登"
            print("  %-10s %-8s %s%s"
                  % (a.get("name"), a.get("alias") or "-",
                     (a.get("uid") or "")[:8], mark))
        return 0

    if argv[0] in ("--clear-credential", "--clear"):
        try:
            r = clear_local_credentials()
        except Exception as e:
            print("清除失败：%s" % e)
            return 1
        print(r["report"])
        return 0

    if argv[0] == "--restore":
        try:
            r = restore_latest()
        except Exception as e:
            print("回滚失败：%s" % e)
            return 1
        print(r["report"])
        return 0

    dry = "--dry-run" in argv
    names = [a for a in argv if not a.startswith("-")]
    if not names:
        print(__doc__)
        return 2
    try:
        r = switch(names[0], dry_run=dry)
    except Exception as e:
        print("切换失败：%s" % e)
        return 1
    print(r["report"])
    return 0 if r.get("ok", True) else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(_main(sys.argv[1:]))
