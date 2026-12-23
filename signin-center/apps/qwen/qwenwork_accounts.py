# -*- coding: utf-8 -*-
"""千问办公 · 多账号管理。

## 设计

千问办公客户端同一时刻只登录一个账号，所以「多账号」靠**凭据快照**实现：

    accounts/
      qwen-accounts.json          账号清单
      acct-<uid前12>-<随机>.dat   每个账号的 auth-v2.dat 副本

绑定逻辑（`bind`）：
  1. 读当前客户端的 auth-v2.dat（就要它的原始字节，不解密不改写）
  2. 解出来拿 uid / 昵称
  3. 原样复制到 accounts/acct-xxx.dat
  4. 在 qwen-accounts.json 里登记

运行逻辑（`run_all`）：
  逐个账号解密它自己的快照 → 各自签发 maas token → 各自查余额。

## 命令

    python qwenwork_accounts.py list              列出账号
    python qwenwork_accounts.py bind <名字>       把当前登录的账号绑成 <名字>
    python qwenwork_accounts.py bind <名字> --force
    python qwenwork_accounts.py unbind <名字>
    python qwenwork_accounts.py balance           所有账号余额（并行）
"""

import json
import os
import shutil
import sys
import time
import uuid

import qwenwork_auth as A


def _app_dir() -> str:
    """程序数据目录。

    打包成 onefile exe 后，__file__ 指向临时解包目录（_MEIxxxx），
    账号/配置必须放在 exe 旁边或它的上一级，否则读不到已有数据。
    """
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        # exe 在 dist\ 里时，数据在上一级（源码目录）
        if os.path.isdir(os.path.join(exe_dir, "accounts")):
            return exe_dir
        parent = os.path.dirname(exe_dir)
        if os.path.isdir(os.path.join(parent, "accounts")):
            return parent
        return exe_dir
    return os.path.dirname(os.path.abspath(__file__))


HERE = _app_dir()
ACCOUNTS_DIR = os.path.join(HERE, "accounts")
REGISTRY = os.path.join(ACCOUNTS_DIR, "qwen-accounts.json")
AUTH_V2_NAME = "auth-v2.dat"


# ---------------------------------------------------------------------------
# 清单读写
# ---------------------------------------------------------------------------
def _ensure_dir():
    os.makedirs(ACCOUNTS_DIR, exist_ok=True)


def load_registry() -> dict:
    try:
        with open(REGISTRY, encoding="utf-8") as f:
            doc = json.load(f)
        if isinstance(doc, dict) and isinstance(doc.get("accounts"), list):
            return doc
    except (OSError, ValueError):
        pass
    return {"version": 1, "accounts": []}


def save_registry(doc: dict):
    _ensure_dir()
    tmp = REGISTRY + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, REGISTRY)


def save_balance_snapshot(name: str, balance):
    """把最近一次查到的余额写回清单，挂件下次启动直接用（秒开）。"""
    try:
        doc = load_registry()
        for a in doc.get("accounts", []):
            if a.get("name") == name:
                a["balance_last"] = balance
                a["balance_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
                break
        save_registry(doc)
    except Exception:
        pass


def find_account(name: str) -> dict | None:
    """按名字或英文别名找账号。"""
    name = (name or "").strip()
    if not name:
        return None
    for a in load_registry()["accounts"]:
        if a.get("name") == name or a.get("alias") == name:
            return a
    return None


def credential_path(entry: dict) -> str:
    return os.path.join(ACCOUNTS_DIR, entry.get("credential") or "")


# ---------------------------------------------------------------------------
# 解密「任意一份凭据文件」（不只是当前客户端那份）
# ---------------------------------------------------------------------------
def load_identity_from(path: str, master_key: bytes | None = None) -> dict:
    """解一份 auth-v2.dat（快照或当前）。

    主密钥来自 Local State —— 同一台机器同一用户下所有账号共用一个主密钥，
    所以快照不用额外存密钥。
    """
    key = master_key or A._read_master_key(A.data_dir())
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:3] != b"v10":
        raise A.AuthError("凭据格式未知：%r" % raw[:3])
    ident = json.loads(A.aes_gcm_decrypt(key, raw[3:15], raw[15:]).decode("utf-8"))
    if not ident.get("token"):
        raise A.AuthError("凭据里没有 token")
    ident["_auth_dir"] = os.path.dirname(path)
    ident["_key"] = key
    return ident


def load_account_identity(entry: dict) -> dict:
    p = credential_path(entry)
    if not os.path.isfile(p):
        raise A.AuthError("账号「%s」的凭据快照丢失：%s" % (entry.get("name"), p))
    return load_identity_from(p)


def _guess_name(ident: dict) -> str:
    """从凭据里自动取账号名：优先手机号后 4 位。"""
    import re
    user = ident.get("user") or {}
    for cand in (user.get("name"), user.get("username"),
                 user.get("email"), ident.get("email")):
        digits = "".join(re.findall(r"\d+", str(cand or "")))
        if len(digits) >= 4:
            return digits[-4:]
    return (user.get("id") or uid_safe(ident))[:8]


def uid_safe(ident: dict) -> str:
    return (ident.get("user") or {}).get("id") or ""


def sync_current() -> dict:
    """用客户端当前登录的凭据自动识别账号。

    uid 已经在清单里 → 刷新它的快照；没在 → 自动新增（名字取手机号后 4 位）。
    这样就不再需要手动「添加账号 / 起名字」。
    """
    src = os.path.join(A.data_dir(), AUTH_V2_NAME)
    if not os.path.isfile(src):
        raise RuntimeError("客户端还没登录：找不到 %s" % src)
    with open(src, "rb") as f:
        raw = f.read()

    ident = A.load_identity()
    uid = uid_safe(ident)
    if not uid:
        raise RuntimeError("凭据里没有用户 id，先确认客户端已登录")

    _ensure_dir()
    doc = load_registry()
    entry = next((a for a in doc["accounts"] if a.get("uid") == uid), None)
    action = "updated" if entry else "added"

    if entry:
        name = entry.get("name") or _guess_name(ident)
        old_cred = credential_path(entry)
    else:
        name = _guess_name(ident)
        taken = {a.get("name") for a in doc["accounts"]}
        base, n = name, 2
        while name in taken:
            name = "%s-%d" % (base, n)
            n += 1
        old_cred = ""

    cred_name = "acct-%s-%s.dat" % (uid[:12], time.strftime("%Y%m%d-%H%M%S"))
    dst = os.path.join(ACCOUNTS_DIR, cred_name)
    with open(dst, "wb") as f:
        f.write(raw)

    user = ident.get("user") or {}
    fields = {
        "uid": uid,
        "nickname": user.get("name") or "",
        "tier": user.get("tier") or "",
        "plan": user.get("planName") or "",
        "credential": cred_name,
        "bound_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "token_expires": ident.get("expiresAt") or "",
    }
    if entry:
        entry.update(fields)
    else:
        entry = {"name": name, "alias": _auto_alias(name, uid), "last_result": "",
                 "last_run_at": ""}
        entry.update(fields)
        doc["accounts"].append(entry)
    doc["active"] = name
    save_registry(doc)

    if entry and old_cred and os.path.abspath(old_cred) != os.path.abspath(dst):
        try:
            if os.path.isfile(old_cred):
                os.remove(old_cred)
        except OSError:
            pass
    return {"action": action, "name": name, "entry": entry}


# ---------------------------------------------------------------------------
# 绑定
# ---------------------------------------------------------------------------
def _auto_alias(name: str, uid: str) -> str:
    """给账号取一个纯 ASCII 的英文/数字名。

    HTTP 头只能 latin-1，中文名不能直接放进 `Authorization: Bearer acct<名字>`，
    所以统一用 <前缀><uid 前 4 位>，如 6309 → qw6309。
    """
    import re
    base = re.sub(r"[^0-9a-zA-Z_-]", "", name or "")
    if base:
        return "qw" + base[:16]
    return "qw" + (uid or "")[:8]


def bind(name: str, force: bool = False) -> dict:
    _ensure_dir()
    name = (name or "").strip()
    if not name:
        raise ValueError("账号名不能为空")
    if len(name) > 32:
        raise ValueError("账号名最长 32 字符")

    # 1) 读当前客户端的凭据（要原始字节）
    src = os.path.join(A.data_dir(), AUTH_V2_NAME)
    if not os.path.isfile(src):
        raise RuntimeError("找不到当前登录凭据：%s（请先登录千问办公）" % src)
    with open(src, "rb") as f:
        raw = f.read()

    # 2) 解出来拿 uid
    ident = A.load_identity()
    user = ident.get("user") or {}
    uid = user.get("id") or ident.get("user_id") or ""

    # 3) 检查重名 / 重复 uid
    doc = load_registry()
    existing = find_account(name)
    if existing and not force:
        raise RuntimeError("账号「%s」已存在，加 --force 覆盖" % name)
    same_uid = next((a for a in doc["accounts"]
                     if a.get("uid") == uid and a.get("name") != name), None)
    if same_uid and not force:
        raise RuntimeError("该登录身份已绑成「%s」，加 --force 才能重复绑定"
                           % same_uid.get("name"))

    # 4) 存快照
    stamp = time.strftime("%Y%m%d-%H%M%S")
    cred_name = "acct-%s-%s.dat" % (uid[:12], stamp)
    dst = os.path.join(ACCOUNTS_DIR, cred_name)
    with open(dst, "wb") as f:
        f.write(raw)

    # 5) 更新清单
    entry = {
        "name": name,
        "alias": _auto_alias(name, uid),
        "uid": uid,
        "nickname": user.get("name") or "",
        "tier": user.get("tier") or "",
        "plan": user.get("planName") or "",
        "credential": cred_name,
        "bound_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "token_expires": ident.get("expiresAt") or "",
        "last_result": "",
        "last_run_at": "",
    }

    if existing:
        old = credential_path(existing)
        doc["accounts"] = [a for a in doc["accounts"] if a.get("name") != name]
    doc["accounts"].append(entry)
    doc.setdefault("active", name)
    save_registry(doc)

    # 覆盖成功后再删旧快照，避免中途失败丢数据
    if existing:
        try:
            if os.path.isfile(old) and os.path.abspath(old) != os.path.abspath(dst):
                os.remove(old)
        except OSError:
            pass

    return entry


def unbind(name: str) -> dict:
    doc = load_registry()
    entry = find_account(name)
    if not entry:
        raise RuntimeError("没有账号「%s」" % name)
    doc["accounts"] = [a for a in doc["accounts"] if a.get("name") != name]
    if doc.get("active") == name:
        doc["active"] = doc["accounts"][0]["name"] if doc["accounts"] else ""
    save_registry(doc)
    try:
        p = credential_path(entry)
        if os.path.isfile(p):
            os.remove(p)
    except OSError:
        pass
    return entry


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------
def list_accounts_light() -> list:
    """只读清单，不解密凭据（UI 启动用，避免卡顿）。"""
    out = []
    for a in load_registry()["accounts"]:
        row = dict(a)
        row["credential_exists"] = os.path.isfile(credential_path(a))
        out.append(row)
    return out


def list_accounts() -> list:
    """列出账号，附带凭据是否还在、是否过期。"""
    out = []
    now = time.time()
    for a in load_registry()["accounts"]:
        row = dict(a)
        p = credential_path(a)
        row["credential_exists"] = os.path.isfile(p)
        row["expired"] = False
        if row["credential_exists"]:
            try:
                ident = load_account_identity(a)
                exp = ident.get("expiresAt") or ""
                row["token_expires"] = exp
                # 简单判断：ISO 时间
                import datetime
                if exp:
                    try:
                        dt = datetime.datetime.strptime(exp[:19], "%Y-%m-%dT%H:%M:%S")
                        row["expired"] = dt.timestamp() < now
                    except ValueError:
                        pass
            except Exception as e:
                row["error"] = str(e)[:120]
        out.append(row)
    return out


def query_balance(name_or_entry):
    """查单个账号余额（支持名字或 entry）。"""
    if isinstance(name_or_entry, str):
        entry = find_account(name_or_entry)
        if not entry:
            return {"ok": False, "error": "没有账号「%s」" % name_or_entry}
    else:
        entry = name_or_entry
    try:
        ident = load_account_identity(entry)
        r = A.query_balance(ident)
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    if r.get("ok"):
        doc = load_registry()
        for a in doc["accounts"]:
            if a.get("name") == entry.get("name"):
                a["last_result"] = "OK"
                a["last_run_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
                a["last_balance"] = r["balance"]
        save_registry(doc)
    return r


# ---------------------------------------------------------------------------
def _main(argv):
    cmd = (argv[0] if argv else "list").lower()
    args = argv[1:]

    if cmd == "bind":
        name = args[0] if args else ""
        force = "--force" in args
        try:
            e = bind(name, force)
        except (RuntimeError, ValueError) as ex:
            print("绑定失败：%s" % ex)
            return 1
        print("已绑定：%s" % e["name"])
        print("  uid   : %s" % e["uid"])
        print("  昵称  : %s" % e["nickname"])
        print("  套餐  : %s" % e["plan"] or e["tier"])
        print("  快照  : %s" % e["credential"])
        return 0

    if cmd == "unbind":
        name = args[0] if args else ""
        try:
            e = unbind(name)
        except RuntimeError as ex:
            print("解绑失败：%s" % ex)
            return 1
        print("已解绑：%s" % e.get("name"))
        return 0

    if cmd == "balance":
        rows = list_accounts()
        if not rows:
            print("还没有绑定任何账号。先执行：python qwenwork_accounts.py bind <名字>")
            return 1
        print("%-12s %-10s %12s  %s" % ("账号", "套餐", "余额", "状态"))
        print("-" * 60)
        for a in rows:
            r = query_balance(a)
            bal = ("%.2f" % r["balance"]) if r.get("ok") else "-"
            st = "OK" if r.get("ok") else (r.get("error") or "失败")[:24]
            print("%-12s %-10s %12s  %s"
                  % (a.get("name"), (a.get("plan") or a.get("tier") or "")[:10], bal, st))
        return 0

    if cmd == "list":
        rows = list_accounts()
        if not rows:
            print("还没有绑定任何账号。")
            print("用法：先在千问办公登录，然后 python qwenwork_accounts.py bind <名字>")
            return 0
        print("共 %d 个账号：\n" % len(rows))
        for a in rows:
            flags = []
            if not a["credential_exists"]:
                flags.append("凭据丢失")
            if a.get("expired"):
                flags.append("已过期")
            print("  %-12s %s（%s）%s"
                  % (a.get("name"), a.get("nickname") or "-",
                     a.get("plan") or a.get("tier") or "-",
                     "  ⚠ " + ", ".join(flags) if flags else ""))
            print("       uid=%s  绑定=%s" % ((a.get("uid") or "")[:16], a.get("bound_at", "")))
        return 0

    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
