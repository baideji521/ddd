# -*- coding: utf-8 -*-
"""Muse 客户端 · 账号快照与切换（照千问 qwenwork_switch 的思路）。

Muse 是 Store(MSIX) 打包应用：单实例、数据目录固定在
%LOCALAPPDATA%\\Packages\\Facebook.Muse_8xx8rvfyw5nnt\\LocalState，
所以「多开」做不到，「切换账号」就是：

    1. 把当前账号的登录态重新存一份快照（*先存再走*，令牌轮换后旧快照才不废）
    2. 备份当前本地状态
    3. 退出 Muse（Muse.Root.exe 整棵进程树 + Muse.ChromeHost.exe）
    4. 把目标账号快照写回固定数据目录
    5. 重新拉起客户端
    6. 回读校验（解密 NativeCredentials + defaults.json 的 userID）
       不一致就回滚到第 2 步的备份

不点「退出登录」、不删服务端会话；全程只是换本地文件。

命令：
    python muse_switch.py --status            看当前登录账号 / 客户端是否在跑
    python muse_switch.py --list              看已绑定的账号快照
    python muse_switch.py --sync              自动识别当前登录账号并保存（推荐）
    python muse_switch.py --bind 6309         把当前登录态绑定为账号 6309
    python muse_switch.py 6309                切到 6309
    python muse_switch.py --dry-run 6309      只演示，不动文件
    python muse_switch.py --restore           回滚到最近一次自动备份
    python muse_switch.py --clear-local       本地清凭据（不吊销快照）+ 换设备码 + 重启到登录页
    python muse_switch.py --clear-local --keep-device   同上，但不换设备码
    python muse_switch.py --device            看当前设备码
    python muse_switch.py --random-device     只换设备码（会重启客户端）
    python muse_switch.py --note 别名 "文字"    给账号写备注（比如邮箱）
    python muse_switch.py --sync              自动识别当前登录账号并保存（见过刷新，没见过新增）
    python muse_switch.py --remove 别名       删除账号快照
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

PKG = "Facebook.Muse_8xx8rvfyw5nnt"
PKG_FULL_HINT = "Facebook.Muse"
AUMID = PKG + "!App"

LOCALSTATE = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) \
    / "Packages" / PKG / "LocalState"

APPDIR = HERE / "client_accounts"          # 每个账号一个目录（与中转的 accounts/ 分开）
BACKUPS = HERE / "client_switch-backups"   # 切换前自动备份

# 相对 LOCALSTATE 的登录态清单（目录整体复制，文件单独复制）
SNAP_DIRS = [
    "auth/muse.auth.tokens",
    "WebView2/EBWebView/WV2Profile_muse-embed/Local Storage",
    "WebView2/EBWebView/WV2Profile_muse-embed/Session Storage",
]
SNAP_FILES = [
    "auth/defaults.json",
    "WebView2/EBWebView/WV2Profile_muse-embed/Network/Cookies",
    "WebView2/EBWebView/WV2Profile_muse-embed/Network/Cookies-journal",
    "WebView2/EBWebView/WV2Profile_muse-embed/Preferences",
    # 一号一码：设备码跟账号快照走，切号时连设备码一起换回该账号那一套
    "auth/device-id",
    "AuthRollout/device-v1.json",
    "install-id.txt",
    "node-id.txt",
    "WebView2/EBWebView/Local State",
]

PROC_ROOT = "Muse.Root.exe"
PROC_CHROME = "Muse.ChromeHost.exe"

# 设备码/设备标识文件（换设备码时整体重写）
DEVICE_FILES = {
    "device_id": "auth/device-id",
    "install_id": "install-id.txt",
    "node_id": "node-id.txt",
}
DEVICE_ROLLOUT = "AuthRollout/device-v1.json"
WEBVIEW_PREFS = "WebView2/EBWebView/WV2Profile_muse-embed/Preferences"
WEBVIEW_LOCAL_STATE = "WebView2/EBWebView/Local State"

NO_WIN = 0x08000000


# ---------------------------------------------------------------------------
# 凭据读取
# ---------------------------------------------------------------------------
def _decrypt_native() -> dict:
    """解密 auth/muse.auth.tokens 里的 NativeCredentials，返回 snapshot 字典。"""
    import extract_cookies as E
    p = LOCALSTATE / "auth" / "muse.auth.tokens"
    if not p.exists():
        p = E.LEGACY
    f = p / E.FILES["native"]
    if not f.exists():
        raise FileNotFoundError("找不到 Muse NativeCredentials: %s" % f)
    obj = E.decrypt_file(f)
    return obj.get("snapshot") or {}


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def current_identity() -> dict:
    """当前本机登录态里的账号标识（不打印任何令牌值）。"""
    st = {"ok": False, "user_id": "", "login_id": "", "account_id": "",
          "sign_in_at": "", "error": ""}
    try:
        snap = _decrypt_native()
        st["user_id"] = str(snap.get("abraUserID") or "")
        st["login_id"] = str(snap.get("loginID") or "")
        st["account_id"] = str(snap.get("abraMetaAccountID") or "")
        st["sign_in_at"] = str(snap.get("muse_sign_in_at") or "")
        st["ok"] = bool(st["user_id"] or st["login_id"])
    except Exception as e:
        st["error"] = "%s: %s" % (type(e).__name__, e)
        return st
    d = _read_json(LOCALSTATE / "auth" / "defaults.json")
    if d.get("muse_sign_in_at"):
        st["sign_in_at"] = str(d.get("muse_sign_in_at"))
    if d.get("muse_sign_in_user"):
        st["defaults_user"] = str(d.get("muse_sign_in_user"))
    return st


def client_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + PROC_ROOT, "/NH"],
                             capture_output=True, timeout=15, creationflags=NO_WIN)
        txt = (out.stdout or b"").decode("mbcs", "replace")
        return PROC_ROOT.lower() in txt.lower()
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 进程
# ---------------------------------------------------------------------------
def kill_client(timeout=12.0) -> list:
    """杀掉 Muse 整棵进程树 + ChromeHost，等它们真的退出。"""
    killed = []
    try:
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='%s' or Name='%s'\" | "
              "Select-Object -ExpandProperty ProcessId" % (PROC_ROOT, PROC_CHROME))
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                             capture_output=True, text=True, timeout=20,
                             creationflags=NO_WIN)
        pids = [int(x) for x in (out.stdout or "").split() if x.strip().isdigit()]
    except Exception:
        pids = []
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15, creationflags=NO_WIN)
            killed.append(pid)
        except Exception:
            pass
    # 兜底：还有残留就按名字再杀一遍
    for name in (PROC_ROOT, PROC_CHROME):
        try:
            subprocess.run(["taskkill", "/IM", name, "/F"],
                           capture_output=True, timeout=15, creationflags=NO_WIN)
        except Exception:
            pass
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not client_running():
            break
        time.sleep(0.4)
    return killed


def launch_client():
    """通过 AppsFolder 的 AUMID 拉起 Muse（和桌面快捷方式走同一条路）。"""
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + AUMID],
                     close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def wait_for_login(expected_user: str = "", timeout: float = 40.0) -> dict:
    """等客户端起来并回读校验。返回 {ok, user_id, running, error}。

    读到 user_id 且连续 3 次都不是期望的那个，就提前判定失败（不用傻等满 40 秒）。
    """
    t0 = time.time()
    last = {"ok": False, "user_id": "", "running": False, "error": ""}
    wrong = 0
    while time.time() - t0 < timeout:
        last["running"] = client_running()
        if last["running"]:
            try:
                ident = current_identity()
                if ident.get("ok"):
                    last["user_id"] = ident.get("user_id", "")
                    last["error"] = ident.get("error", "")
                    if not expected_user or ident.get("user_id") == expected_user:
                        last["ok"] = True
                        return last
                    wrong += 1
                    if wrong >= 3:
                        last["error"] = "客户端起来了，但读到的是另一个账号（user_id=%s）" % last["user_id"]
                        return last
                else:
                    last["error"] = ident.get("error", "")
            except Exception as e:
                last["error"] = str(e)
        time.sleep(0.8)
    if last["running"] and expected_user and last["user_id"] and last["user_id"] != expected_user:
        last["error"] = "客户端起来了，但读到的是另一个账号"
    elif not last["running"]:
        last["error"] = "客户端没有起来（进程不存在）"
    elif not last["error"]:
        last["error"] = "超时：没有读到登录态"
    return last


# ---------------------------------------------------------------------------
# 快照
# ---------------------------------------------------------------------------
def _copy_file_shared(src: Path, dst: Path):
    """带 FILE_SHARE_READ|WRITE|DELETE 复制单个文件。

    客户端在跑时 WebView2 的 Cookies/leveldb 是独占锁着的，shutil.copy2 会报
    WinError 32。这里用 Win32 CreateFileW 申请共享读，拿到字节再写出去。
    """
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    GENERIC_READ = 0x80000000
    FILE_SHARE_ALL = 0x00000007
    OPEN_EXISTING = 3
    INVALID_HANDLE = ctypes.c_void_p(-1).value
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    h = k32.CreateFileW(str(src), GENERIC_READ, FILE_SHARE_ALL, None,
                        OPEN_EXISTING, 0x80, None)
    if h == INVALID_HANDLE:
        err = ctypes.get_last_error()
        if err == 32:
            raise PermissionError(32, "文件被占用", str(src))
        raise OSError(err, "CreateFileW 失败", str(src))
    try:
        chunks = []
        buf = ctypes.create_string_buffer(1 << 20)
        nread = wintypes.DWORD(0)
        while k32.ReadFile(h, buf, len(buf), ctypes.byref(nread), None):
            if nread.value == 0:
                break
            chunks.append(bytes(buf.raw[:nread.value]))
    finally:
        k32.CloseHandle(h)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(b"".join(chunks))
    try:
        st = src.stat()
        os.utime(dst, (st.st_atime, st.st_mtime))
    except Exception:
        pass


def _copy_tree(src: Path, dst: Path):
    """复制目录：逐文件共享读复制（锁着的也能读），目标里多余的文件先清掉。"""
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    for cur, _dirs, files in os.walk(src):
        rel = Path(cur).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for f in files:
            s = Path(cur) / f
            try:
                _copy_file_shared(s, dst / rel / f)
            except Exception:
                pass


def _capture() -> Path:
    """把当前本地登录态抄到临时目录，返回该目录。"""
    tmp = HERE / "_snap_tmp"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for rel in SNAP_DIRS:
        src = LOCALSTATE / rel
        if src.is_dir():
            _copy_tree(src, tmp / rel)
    for rel in SNAP_FILES:
        src = LOCALSTATE / rel
        if src.is_file():
            try:
                _copy_file_shared(src, tmp / rel)
            except Exception:
                pass
    return tmp


def _restore(snap: Path):
    """把快照写回本地固定数据目录（调用前必须已杀掉客户端）。

    一号一码：设备码那几项也在 SNAP_FILES 里，所以切号会把设备码一起换回来；
    旧快照（没有设备码文件）则保持本机现值不动。
    """
    for rel in SNAP_DIRS:
        src = snap / rel
        if src.is_dir():
            _copy_tree(src, LOCALSTATE / rel)
    for rel in SNAP_FILES:
        src = snap / rel
        if src.is_file():
            dst = LOCALSTATE / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


def ensure_account_device(alias: str) -> dict:
    """保证某账号有自己的一套设备码：快照里没有就给它生成一套随机码写进快照。

    这样一号一码：切号时设备码跟着快照走。返回 {ok, created, device_id}。
    """
    d = APPDIR / (alias or "").strip()
    if not (d / "meta.json").exists():
        raise RuntimeError("没有账号快照「%s」" % alias)
    has = (d / "auth" / "device-id").is_file() and (d / "install-id.txt").is_file()
    if has:
        return {"ok": True, "created": False,
                "device_id": _read_text(d / "auth" / "device-id")}
    import uuid
    dev = str(uuid.uuid4()).upper()
    (d / "auth").mkdir(parents=True, exist_ok=True)
    (d / "auth" / "device-id").write_text(dev, encoding="utf-8")
    # AuthRollout/device-v1.json 里同一个 deviceID
    src_rp = LOCALSTATE / DEVICE_ROLLOUT
    doc = _read_json(src_rp)
    if doc:
        doc["deviceID"] = dev
        (d / DEVICE_ROLLOUT).parent.mkdir(parents=True, exist_ok=True)
        (d / DEVICE_ROLLOUT).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    for key in ("install_id", "node_id"):
        (d / DEVICE_FILES[key]).write_text(str(uuid.uuid4()), encoding="utf-8")
    # WebView2 的 Preferences：本账号快照里已有的 Preferences 先改 signin scoped device id
    pp = d / WEBVIEW_PREFS
    prefs = _read_json(pp)
    if prefs:
        try:
            (prefs.setdefault("edge", {}).setdefault("services", {}))["signin_scoped_device_id"] = str(uuid.uuid4())
            pp.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    # Local State 的指标 client id
    lp = d / WEBVIEW_LOCAL_STATE
    cur_ls = _read_json(lp)
    if cur_ls:
        try:
            em = cur_ls.setdefault("user_experience_metrics", {})
            cur_cid = str(em.get("client_id2") or "")
            if "}" in cur_cid and ":" in cur_cid:
                head, tail = cur_cid.split("}", 1)
                path_part, _old = tail.rsplit(":", 1)
                em["client_id2"] = head + "}" + path_part + ":" + str(uuid.uuid4()).upper()
            else:
                em["client_id2"] = str(uuid.uuid4()).upper()
            lp.write_text(json.dumps(cur_ls, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    m = _read_meta(d)
    m["device_id"] = dev
    (d / "meta.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "created": True, "device_id": dev}


def _copy_meta_files(src_root: Path, dst_root: Path):
    """把一份快照里的清单文件（目录+文件）复制到另一份目录。"""
    for rel in SNAP_DIRS:
        s = src_root / rel
        if s.is_dir():
            _copy_tree(s, dst_root / rel)
    for rel in SNAP_FILES:
        s = src_root / rel
        if s.is_file():
            try:
                _copy_file_shared(s, dst_root / rel)
            except Exception:
                pass


def _write_meta(dest: Path, alias: str, ident: dict, keep=None):
    meta = {
        "alias": alias,
        "user_id": ident.get("user_id", ""),
        "login_id": ident.get("login_id", ""),
        "account_id": ident.get("account_id", ""),
        "bound_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    # 同一 aliases 重新绑定时，把原来的备注（note）带过来
    old = keep if isinstance(keep, dict) else _read_json(dest / "meta.json")
    if old.get("note"):
        meta["note"] = old["note"]
        if old.get("note_at"):
            meta["note_at"] = old["note_at"]
    (dest / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                    encoding="utf-8")


def _read_meta(d: Path) -> dict:
    m = _read_json(d / "meta.json")
    if not m:
        m = {"alias": d.name}
    return m


def set_note(alias: str, note: str) -> dict:
    """给账号快照写/改备注（邮箱、用途等，纯本地，不碰任何凭据）。"""
    alias = (alias or "").strip()
    d = APPDIR / alias
    if not (d / "meta.json").exists():
        raise RuntimeError("没有账号快照「%s」" % alias)
    m = _read_meta(d)
    m["note"] = (note or "").strip()
    m["note_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    (d / "meta.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    return m


def get_note(alias: str) -> str:
    d = APPDIR / (alias or "").strip()
    return str(_read_meta(d).get("note") or "")


def _guess_alias(ident: dict) -> str:
    """自动识别时给账号起个默认别名：user_id 后 4 位（和千问「手机号后4位」同理）。"""
    uid = str(ident.get("user_id") or "")
    tail = uid[-4:] if len(uid) >= 4 else ""
    return ("muse" + tail) if tail else ("muse" + (uid[:8] or "1"))


def sync_current(force: bool = True) -> dict:
    """自动识别当前客户端登录的账号：见过就刷新它的快照，没见过就自动新增。

    对应千问 qwenwork_accounts.sync_current —— 用户不用手动起名字。
    """
    ident = current_identity()
    if not ident.get("ok") or not ident.get("user_id"):
        raise RuntimeError("读不到当前 Muse 登录态：%s" % (ident.get("error") or "未登录"))
    uid = ident.get("user_id", "")
    existing = next((a for a in list_accounts() if a.get("user_id") == uid), None)
    action = "updated" if existing else "added"
    alias = existing.get("alias") if existing else _guess_alias(ident)
    if not existing:
        taken = {a.get("alias") for a in list_accounts()}
        base, n = alias, 2
        while alias in taken:
            alias = "%s-%d" % (base, n)
            n += 1
    old_note = (existing or {}).get("note") or ""
    res = bind_current(alias, force=True, restart_if_needed=True)
    # 刷新快照会整份重写 meta.json，原备注要补回去
    if old_note:
        try:
            set_note(alias, old_note)
        except Exception:
            pass
    res.update({"action": action, "alias": alias})
    return res


def remove_account(alias: str) -> dict:
    """删除一个账号快照（只删本地快照，不动当前客户端登录态）。"""
    alias = (alias or "").strip()
    d = APPDIR / alias
    if not (d / "meta.json").exists():
        raise RuntimeError("没有账号快照「%s」" % alias)
    m = _read_meta(d)
    if current_identity().get("user_id") == m.get("user_id"):
        raise RuntimeError("「%s」就是客户端当前登录的账号，删了也还在客户端里；先切到别的号再删" % alias)
    shutil.rmtree(d, ignore_errors=True)
    return {"ok": True, "alias": alias, "removed": True}


def list_accounts() -> list:
    out = []
    if not APPDIR.exists():
        return out
    for d in sorted(APPDIR.iterdir(), key=lambda x: x.name.lower()):
        if d.is_dir() and (d / "meta.json").exists():
            m = _read_meta(d)
            m["_dir"] = str(d)
            out.append(m)
    return out


def _snapshot_files_intact(snap: Path) -> bool:
    """快照里最关键的两类文件是否都在（NativeCredentials + Cookies）。"""
    return ((snap / "auth" / "muse.auth.tokens" / "6E61746976655F63726564656E7469616C735F7631.bin").is_file()
            and (snap / "WebView2" / "EBWebView" / "WV2Profile_muse-embed" / "Network" / "Cookies").is_file())


def bind_current(alias: str, force: bool = False, restart_if_needed: bool = True) -> dict:
    """把当前客户端登录态保存为该别名的快照。

    客户端在跑时 WebView2 的 Cookies 是独占锁着的，读不了；所以先杀客户端，
    抄完再拉起来（只有「当前账号还没绑定过 / 强制覆盖」时才需要）。
    """
    alias = alias.strip()
    if not alias:
        raise ValueError("账号别名不能为空")
    ident = current_identity()
    if not ident.get("ok"):
        raise RuntimeError("读不到当前 Muse 登录态：%s" % (ident.get("error") or "未登录"))
    dest = APPDIR / alias
    keep_meta = _read_meta(dest) if (dest / "meta.json").exists() else {}
    if (dest / "meta.json").exists() and not force:
        old = keep_meta
        if old.get("user_id") and old.get("user_id") != ident.get("user_id"):
            raise RuntimeError(
                "别名 %s 已绑定另一个账号（%s），当前客户端是 %s；换个别名或加 --force 覆盖"
                % (alias, old.get("user_id"), ident.get("user_id")))
    was_running = client_running()
    if was_running:
        kill_client()
    try:
        snap = _capture()
        try:
            if not _snapshot_files_intact(snap):
                raise RuntimeError("快照不完整（Cookies 没读到，客户端可能还占着文件）")
            dest.mkdir(parents=True, exist_ok=True)
            for p in list(dest.iterdir()):
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink()
            _copy_meta_files(snap, dest)
        finally:
            shutil.rmtree(snap, ignore_errors=True)
    except Exception:
        if was_running and restart_if_needed:
            launch_client()
        raise
    _write_meta(dest, alias, ident, keep=keep_meta)
    if was_running and restart_if_needed:
        launch_client()
        wait_for_login(ident.get("user_id", ""), timeout=40.0)
    return {"alias": alias, "user_id": ident.get("user_id", ""), "restarted": was_running}


# ---------------------------------------------------------------------------
# 切换
# ---------------------------------------------------------------------------
def _auto_backup(tag: str) -> Path:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    dst = BACKUPS / ("%s-%s" % (tag, time.strftime("%Y%m%d-%H%M%S")))
    snap = _capture()
    try:
        _copy_meta_files(snap, dst)
        # 备份里也带上当时的设备码，回滚才能还原成"原账号原设备码"
        for rel in ("auth/device-id", "AuthRollout/device-v1.json",
                    "install-id.txt", "node-id.txt",
                    "WebView2/EBWebView/Local State"):
            s = LOCALSTATE / rel
            if s.is_file():
                d = dst / rel
                d.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(s, d)
    finally:
        shutil.rmtree(snap, ignore_errors=True)
    return dst


def latest_backup() -> Path | None:
    if not BACKUPS.exists():
        return None
    items = [d for d in BACKUPS.iterdir() if d.is_dir()]
    if not items:
        return None
    return max(items, key=lambda d: d.stat().st_mtime)


def switch_to(alias: str, dry_run: bool = False) -> dict:
    alias = alias.strip()
    src = APPDIR / alias
    if not (src / "meta.json").exists():
        raise RuntimeError("没有账号快照「%s」（先：自动识别并保存）" % alias)
    meta = _read_meta(src)
    target_uid = meta.get("user_id", "")

    # 一号一码：目标快照若还没有设备码，先给它生成一套（写进快照，切过去就带上）
    try:
        ensure_account_device(alias)
    except Exception:
        pass

    cur = current_identity()
    cur_uid = cur.get("user_id", "") if cur.get("ok") else ""

    # 如果当前登录的账号正好也有一个快照别名，先把它刷新一下再走
    if cur_uid and cur_uid != target_uid:
        for a in list_accounts():
            if a.get("user_id") == cur_uid and a.get("alias") != alias:
                try:
                    bind_current(a["alias"], force=True)
                except Exception:
                    pass
                break

    if cur_uid and target_uid and cur_uid == target_uid:
        return {"ok": True, "noop": True, "alias": alias, "user_id": target_uid,
                "msg": "客户端现在登录的就是「%s」" % alias}

    plan = {
        "alias": alias, "target_user": target_uid, "from_user": cur_uid,
        "backup": str(BACKUPS), "dry_run": dry_run,
    }
    if dry_run:
        plan["ok"] = True
        return plan

    bak = _auto_backup("auto")
    plan["backup"] = str(bak)

    kill_client()
    try:
        _restore(src)
    except Exception as e:
        _restore(bak)
        launch_client()
        raise RuntimeError("写快照失败，已回滚原账号：%s" % e)

    launch_client()
    res = wait_for_login(target_uid, timeout=45.0)
    if not res.get("ok"):
        # 客户端拒绝目标凭据或没起来：回滚到刚才的账号，保证不至于卡在别的号
        kill_client()
        try:
            _restore(bak)
            launch_client()
        except Exception:
            pass
        return {"ok": False, "alias": alias, "user_id": res.get("user_id", ""),
                "error": res.get("error", "校验失败"), "rolled_back": True,
                "backup": str(bak)}
    return {"ok": True, "alias": alias, "user_id": res.get("user_id", ""),
            "backup": str(bak)}


def clear_local_credentials(randomize_device: bool = True) -> dict:
    """退出客户端 → 删本地登录态 → 换新设备码 → 重启到登录页。

    照千问 qwenwork_switch.clear_local_credentials 的做法：不调服务端退出接口
    （所以已绑定快照不会被吊销），只清本地这份身份并换设备码。
    """
    bak = _auto_backup("before-clear")
    old_dev = current_device_codes()
    kill_client()
    removed = []
    for rel in SNAP_DIRS:
        p = LOCALSTATE / rel
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
            removed.append(rel)
    for rel in SNAP_FILES:
        p = LOCALSTATE / rel
        if p.is_file():
            try:
                p.unlink()
                removed.append(rel)
            except Exception:
                pass
    dev = {"ok": False}
    if randomize_device:
        dev = randomize_device_codes(relaunch=False)
    launch_client()
    return {"ok": True, "backup": str(bak), "removed": len(removed),
            "device_old": old_dev.get("device_id", ""),
            "device_new": (dev.get("new") or {}).get("device_id", ""),
            "device_changed": bool(randomize_device and dev.get("ok"))}


# ---------------------------------------------------------------------------
# 设备码（device-id 等）
# ---------------------------------------------------------------------------
def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return ""


def current_device_codes() -> dict:
    """当前本机的设备标识集合（只读）。"""
    out = {}
    for k, rel in DEVICE_FILES.items():
        out[k] = _read_text(LOCALSTATE / rel)
    try:
        d = _read_json(LOCALSTATE / DEVICE_ROLLOUT)
        out["rollout_device_id"] = str(d.get("deviceID") or "")
    except Exception:
        out["rollout_device_id"] = ""
    try:
        prefs = _read_json(LOCALSTATE / WEBVIEW_PREFS)
        out["webview_salt"] = str(
            ((prefs.get("edge") or {}).get("services") or {}).get("signin_scoped_device_id") or "")
        out["edge_profile_id"] = str((prefs.get("profile") or {}).get("edge_profile_id") or "")
        out["enterprise_profile_guid"] = str(prefs.get("enterprise_profile_guid") or "")
    except Exception:
        out["webview_salt"] = out["edge_profile_id"] = out["enterprise_profile_guid"] = ""
    try:
        ls = _read_json(LOCALSTATE / WEBVIEW_LOCAL_STATE)
        out["webview_metrics_client"] = str(
            ((ls.get("user_experience_metrics") or {}).get("client_id2") or ""))
    except Exception:
        out["webview_metrics_client"] = ""
    return out


def randomize_device_codes(relaunch: bool = True) -> dict:
    """换掉本机的设备标识（客户端必须先退出）。

    对应文件（2026-12-21 实测，全盘扫过 Muse LocalState，只有这几处）：
      auth/device-id                       ← AuthDurableDeviceID 落盘值
      AuthRollout/device-v1.json           ← deviceID 字段（同一个值）
      install-id.txt                       ← 安装 ID
      node-id.txt                          ← 本机 node id（电脑控制用）
      WebView2/.../Preferences             ← edge.services.signin_scoped_device_id
    """
    import uuid

    was_running = client_running()
    if was_running:
        kill_client()

    old = current_device_codes()
    new = {}
    touched = []

    new_dev = str(uuid.uuid4()).upper()
    new["device_id"] = new_dev
    p = LOCALSTATE / DEVICE_FILES["device_id"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(new_dev, encoding="utf-8")
    touched.append(DEVICE_FILES["device_id"])

    # AuthRollout/device-v1.json 里同一个 deviceID
    rp = LOCALSTATE / DEVICE_ROLLOUT
    doc = _read_json(rp)
    if doc:
        doc["deviceID"] = new_dev
        rp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        touched.append(DEVICE_ROLLOUT)

    for key in ("install_id", "node_id"):
        v = str(uuid.uuid4())
        new[key] = v
        p = LOCALSTATE / DEVICE_FILES[key]
        p.write_text(v, encoding="utf-8")
        touched.append(DEVICE_FILES[key])

    # WebView2 的 signin scoped device id
    pp = LOCALSTATE / WEBVIEW_PREFS
    prefs = _read_json(pp)
    if prefs:
        try:
            svc = (prefs.setdefault("edge", {}).setdefault("services", {}))
            svc["signin_scoped_device_id"] = str(uuid.uuid4())
            new["webview_salt"] = svc["signin_scoped_device_id"]
            pp.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
            touched.append(WEBVIEW_PREFS)
        except Exception:
            pass

    # WebView2 的用户体验指标 client id（Local State 里带路径前缀的串）
    lsp = LOCALSTATE / WEBVIEW_LOCAL_STATE
    ls = _read_json(lsp)
    if ls:
        try:
            em = ls.setdefault("user_experience_metrics", {})
            cur_cid = str(em.get("client_id2") or "")
            if "}" in cur_cid and ":" in cur_cid:
                head, tail = cur_cid.split("}", 1)
                prefix = head + "}"
                path_part, _old_uuid = tail.rsplit(":", 1)
                new_cid = prefix + path_part + ":" + str(uuid.uuid4()).upper()
            else:
                new_cid = str(uuid.uuid4()).upper()
            em["client_id2"] = new_cid
            new["webview_metrics_client"] = new_cid
            lsp.write_text(json.dumps(ls, ensure_ascii=False), encoding="utf-8")
            touched.append(WEBVIEW_LOCAL_STATE)
        except Exception:
            pass

    restarted = False
    if was_running and relaunch:
        launch_client()
        restarted = True
    return {"ok": True, "old": old, "new": new, "touched": touched,
            "restarted": restarted, "was_running": bool(was_running)}


def restore_device_codes(saved: dict) -> dict:
    """把之前读到的设备标识原样写回去（回滚用）。"""
    if not saved:
        return {"ok": False, "error": "没有可恢复的设备标识"}
    for k, rel in DEVICE_FILES.items():
        v = saved.get(k)
        if v:
            (LOCALSTATE / rel).write_text(str(v), encoding="utf-8")
    rp = LOCALSTATE / DEVICE_ROLLOUT
    doc = _read_json(rp)
    if doc and saved.get("rollout_device_id"):
        doc["deviceID"] = saved["rollout_device_id"]
        rp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    pp = LOCALSTATE / WEBVIEW_PREFS
    prefs = _read_json(pp)
    if prefs and saved.get("webview_salt"):
        try:
            (prefs.setdefault("edge", {}).setdefault("services", {}))["signin_scoped_device_id"] = saved["webview_salt"]
            pp.write_text(json.dumps(prefs, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    if saved.get("webview_metrics_client"):
        try:
            lsp = LOCALSTATE / WEBVIEW_LOCAL_STATE
            ls = _read_json(lsp)
            if ls:
                ls.setdefault("user_experience_metrics", {})["client_id2"] = saved["webview_metrics_client"]
                lsp.write_text(json.dumps(ls, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return {"ok": True}


def restore_backup(path: str = "") -> dict:
    bak = Path(path) if path else latest_backup()
    if not bak or not bak.exists():
        raise RuntimeError("没有可用的自动备份")
    kill_client()
    _restore(bak)
    launch_client()
    res = wait_for_login()
    return {"ok": bool(res.get("ok")), "backup": str(bak),
            "user_id": res.get("user_id", ""), "error": res.get("error", "")}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_status():
    cur = current_identity()
    print("客户端在跑：", "是" if client_running() else "否")
    if cur.get("ok"):
        print("当前账号：user_id=%s" % cur.get("user_id"))
        for a in list_accounts():
            if a.get("user_id") == cur.get("user_id"):
                print("  对应别名：", a.get("alias"))
    else:
        print("当前账号：读不到（%s）" % (cur.get("error") or "未登录"))
    print("已绑定账号：")
    accs = list_accounts()
    if not accs:
        print("  （还没有。先：python muse_switch.py --bind 别名）")
    for a in accs:
        mark = " ← 当前" if cur.get("ok") and a.get("user_id") == cur.get("user_id") else ""
        note = ("  note=" + a["note"]) if a.get("note") else ""
        print("  %-12s user_id=%s%s%s" % (a.get("alias"), a.get("user_id", ""), note, mark))


def main(argv=None):
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("alias", nargs="?", help="要切换到的账号别名")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--bind", metavar="ALIAS")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--clear-local", action="store_true",
                    help="本地清掉登录态（先自动备份）+ 换设备码并重启到登录页，用来登第二个号")
    ap.add_argument("--keep-device", action="store_true", help="配合 --clear-local：不换设备码")
    ap.add_argument("--device", action="store_true", help="看当前设备码")
    ap.add_argument("--random-device", action="store_true", help="只换设备码（会重启客户端）")
    ap.add_argument("--note", nargs=2, metavar=("ALIAS", "TEXT"), help="给账号写备注")
    ap.add_argument("--sync", action="store_true", help="自动识别当前登录账号并保存（见过就刷新，没见过就新增）")
    ap.add_argument("--remove", metavar="ALIAS", help="删除账号快照（不动客户端当前登录态）")
    ap.add_argument("--backup", default="")
    args = ap.parse_args(argv)

    if args.sync:
        r = sync_current()
        print("已%s账号 %s（user_id=%s）" % (
            "新增" if r.get("action") == "added" else "刷新", r["alias"], r["user_id"]))
        return 0
    if args.remove:
        r = remove_account(args.remove)
        print("已删除账号快照 %s" % r["alias"])
        return 0
    if args.device:
        print(json.dumps(current_device_codes(), ensure_ascii=False, indent=2))
        return 0
    if args.random_device:
        r = randomize_device_codes()
        print(json.dumps({"ok": r["ok"], "old": r["old"].get("device_id"),
                          "new": r["new"].get("device_id"), "touched": r["touched"]}, ensure_ascii=False))
        return 0
    if args.note:
        m = set_note(args.note[0], args.note[1])
        print("已写入备注 %s: %s" % (m.get("alias"), m.get("note", "")))
        return 0
    if args.status or (not args.alias and not args.bind and not args.list and not args.restore
                      and not args.clear_local and not args.sync and not args.remove):
        _print_status()
        return 0
    if args.list:
        for a in list_accounts():
            note = a.get("note") or ""
            print("%-12s user_id=%s bound_at=%s%s" % (
                a.get("alias"), a.get("user_id", ""), a.get("bound_at", ""),
                ("  note=" + note) if note else ""))
        return 0
    if args.bind:
        r = bind_current(args.bind, force=args.force)
        print("已绑定账号 %s（user_id=%s）" % (r["alias"], r["user_id"]))
        return 0
    if args.restore:
        r = restore_backup(args.backup)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1
    if args.clear_local:
        r = clear_local_credentials(randomize_device=not args.keep_device)
        print(json.dumps(r, ensure_ascii=False))
        return 0
    if args.alias:
        r = switch_to(args.alias, dry_run=args.dry_run)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        sys.exit(main())
    except Exception as e:
        print("错误: %s" % e, file=sys.stderr)
        sys.exit(1)
