# -*- coding: utf-8 -*-
"""TRAE 多账号管理（对齐 WorkBuddy 的 bind / use / accounts / unbind）。

每个账号一份独立快照：
    accounts/<name>/device_key.json   设备密钥对 + deviceId
    accounts/<name>/cloudide.json     refreshToken / token / userId
    accounts/<name>/token.json        认证头 + exp
账号清单：accounts/accounts.json

桌面端同一时间只登录一个账号，所以 bind 就是把**当前登录**的那份快照复制下来；
之后签到/续期都按快照独立跑，不需要在客户端里来回切。
"""
from __future__ import annotations

import json
import pathlib
import shutil
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402
import trae_refresh as R  # noqa: E402


def list_accounts() -> list:
    return API.load_registry().get("accounts", [])


def active_name() -> str | None:
    reg = API.load_registry()
    names = [a.get("name") for a in reg.get("accounts", [])]
    if reg.get("active") in names:
        return reg["active"]
    return names[0] if names else None


def bind(name: str, force: bool = False) -> dict:
    if not name or name in ("current", "client"):
        raise ValueError("账号名不能用 current / client")
    loc = R.read_live_into(name)
    user_id = str(loc["cloudide"].get("userId") or "")
    reg = API.load_registry()
    names = [a.get("name") for a in reg.get("accounts", [])]

    if name in names and not force:
        raise ValueError("账号「%s」已存在；要覆盖请加 --force" % name)

    # 把当前的设备身份（密钥对已在 read_live_into 里，这里补 aha 设备号）
    dev_id = str(loc["device"].get("deviceId") or "")
    identity = {}
    try:
        import trae_switch as S
        identity = S.save_identity(name)
    except Exception:
        identity = {}

    entry = {
        "name": name,
        "user_id": user_id,
        "device_id": dev_id,
        "bound_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "last_run_at": "",
        "last_result": "",
        "exp": None,
    }
    reg = API.load_registry()
    accs = [a for a in reg.get("accounts", []) if a.get("name") != name]
    accs.append(entry)
    reg["accounts"] = accs
    if not reg.get("active"):
        reg["active"] = name
    API.save_registry(reg)      # 先登记，后面 _apply_token 才能 resolve 到它

    # 尽量抓一次真实头；抓不到就用 cloudide 里的 token 兜底。
    # 注意：这里**只复用已在运行的客户端**，绝不主动拉起 TRAE。
    # 以前调 ensure_port() 会在挂件启动/绑定时把客户端一起拉起来，
    # 用户只是打开挂件却被强开客户端，很不礼貌。
    exp = None
    try:
        import trae_token as T
        if T.port_alive(T.DEFAULT_PORT):
            r = T.asyncio.run(T.capture_async(T.DEFAULT_PORT, timeout=25,
                                              save=True, name=name))
            exp = r.get("exp")
        else:
            raise RuntimeError("客户端没开调试端口，跳过实时抓头")
    except Exception:
        tok = loc["cloudide"].get("token") or ""
        if tok:
            doc = R._apply_token(name, tok)
            exp = doc.get("exp")

    if exp:
        API.update_entry(name, exp=exp)
        entry["exp"] = exp
    return entry


def use(name: str, restart: bool = True) -> dict:
    """把客户端切到该账号：凭据 + 设备身份一起还原（见 trae_switch）。

    和 WorkBuddy 的 switch.py 同流程：备份 → 退客户端 → 原子写 → 重启 → 校验。
    """
    import trae_switch as S
    r = S.switch(name, restart=restart)
    if not r.get("ok"):
        raise ValueError(r.get("error") or "切换失败")
    return r


def _kill_trae(wait: float = 20.0) -> bool:
    """杀掉客户端并等它真的退出（否则 storage.json 被占用，写不进去）。"""
    import subprocess
    subprocess.run(["taskkill", "/F", "/IM", "Trae CN.exe"], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.time() + wait
    while time.time() < deadline:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Trae CN.exe", "/NH"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if "Trae CN" not in (out.stdout or ""):
            return True
        time.sleep(0.8)
    return False


def _write_storage(doc: dict) -> None:
    """写回 storage.json，失败给出明确错误。"""
    try:
        R.TRAE_STORAGE.write_text(json.dumps(doc, ensure_ascii=False, indent=4), encoding="utf-8")
    except PermissionError as exc:
        raise ValueError("storage.json 被客户端占用，请先完全退出 TRAE（%s）" % exc)


def apply_to_client(name: str, restart: bool = True) -> dict:
    """把某账号快照写回客户端存储（先杀客户端，再写，再启动）。"""
    import trae_crypto as CR

    _, cloud_p = R._account_files(name)
    if not cloud_p.exists():
        raise ValueError("账号「%s」没有 cloudide 快照，先 bind" % name)
    cloud = json.loads(cloud_p.read_text(encoding="utf-8"))

    storage = R.TRAE_STORAGE
    if not storage.exists():
        raise ValueError("找不到客户端存储：%s" % storage)

    _kill_trae()
    time.sleep(1.5)

    doc = json.loads(storage.read_text(encoding="utf-8"))
    key = next((k for k in doc if str(k).endswith("icube.cloudide")), None)
    if not key:
        raise ValueError("storage.json 里没有 icube.cloudide")

    bak = storage.with_suffix(".json.bak-switch")
    if not bak.exists():
        try:
            bak.write_bytes(storage.read_bytes())
        except Exception:
            pass

    doc[key] = CR.encrypt_text(json.dumps(cloud, ensure_ascii=False, separators=(",", ":")))
    # 机器码+aha 一起换回该账号快照（切回155就用155的机器码）
    try:
        import trae_switch as S
        _ident = json.loads((API.account_dir(name) / "device_identity.json")
                            .read_text(encoding="utf-8"))
        S.apply_machine_identity(doc, _ident)
        _aha = _ident.get("aha_device") or {}
        if _aha:
            S._write_tiny_device(_aha)
    except Exception:
        pass
    _write_storage(doc)

    # 回读校验
    chk = json.loads(storage.read_text(encoding="utf-8"))
    got = json.loads(CR.decrypt_text(chk[key]))
    if str(got.get("userId")) != str(cloud.get("userId")):
        raise ValueError("写回校验失败（uid 不一致）")

    started = False
    if restart:
        import subprocess
        if pathlib.Path(API.TRAE_EXE).exists():
            subprocess.Popen([API.TRAE_EXE, "--remote-debugging-port=9333"],
                             cwd=str(pathlib.Path(API.TRAE_EXE).parent), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            started = True

    return {"ok": True, "name": name, "user_id": str(cloud.get("userId") or ""),
            "restarted": started, "note": "客户端已重启并载入该账号" if started else "下次启动客户端生效"}


def unbind(name: str) -> dict:
    reg = API.load_registry()
    _entry = next((a for a in reg.get("accounts", [])
                   if a.get("name") == name), {})
    accs = [a for a in reg.get("accounts", []) if a.get("name") != name]
    if len(accs) == len(reg.get("accounts", [])):
        raise ValueError("未绑定账号「%s」" % name)
    reg["accounts"] = accs
    if reg.get("active") == name:
        reg["active"] = accs[0]["name"] if accs else None
    API.save_registry(reg)
    # 删快照目录
    d = API.account_dir(name)
    if d.is_dir():
        for p in sorted(d.rglob("*"), reverse=True):
            try:
                p.unlink() if p.is_file() else p.rmdir()
            except Exception:
                pass
        try:
            d.rmdir()
        except Exception:
            pass
    return {"ok": True, "name": name}


def _storage_uids(path) -> list:
    """读 storage 备份里 cloudide 的 userId 列表（只读 uid，不碰 token）。"""
    try:
        import trae_crypto as CR
        doc = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        out = []
        for k, v in doc.items():
            if str(k).endswith("icube.cloudide"):
                try:
                    out.append(str(json.loads(CR.decrypt_text(v)).get("userId") or ""))
                except Exception:
                    pass
        return out
    except Exception:
        return []


def delete_account(name: str, restart_client: bool = True) -> dict:
    """用户点删除：该账号全部本地凭证删干净，不保留。

    删：registry 条目、快照目录、.replaced 里该账号全部旧快照、
    .switch-backup 里该 uid 的备份、
    last_rows 里该账号一行。若客户端当前正登录该账号，连客户端本地登录
    凭证一起清掉（不备份），并删掉含该 uid 的 storage.json 备份，
    这样刷新时没有凭证可自动加回来。重新登录是新凭证，照常添加。
    """
    reg = API.load_registry()
    entry = next((a for a in reg.get("accounts", []) if a.get("name") == name), {})
    uid = str(entry.get("user_id") or "").strip()
    if not uid:
        for cand in [API.account_dir(name) / "cloudide.json"] + sorted(
                (API.ACCOUNTS / ".replaced").glob(name + "-*/cloudide.json")):
            try:
                uid = str(json.loads(cand.read_text(encoding="utf-8")).get("userId") or "").strip()
            except Exception:
                uid = ""
            if uid:
                break

    cleared_live = False
    restarted = False
    live_uid = ""
    try:
        import trae_names as N
        live_uid = N.uid_from_live()
    except Exception:
        live_uid = ""
    if uid and live_uid == uid:
        import trae_switch as S
        ok, msg = S.quit_client()
        if not ok:
            raise ValueError("退出客户端失败，凭证未删：%s" % msg)
        time.sleep(1.2)
        doc = json.loads(R.TRAE_STORAGE.read_text(encoding="utf-8"))
        for k in [k for k in doc if "icube.cloudide" in str(k) or "icube-dc:" in str(k)]:
            doc.pop(k, None)
        _write_storage(doc)
        chk = json.loads(R.TRAE_STORAGE.read_text(encoding="utf-8"))
        if any("icube.cloudide" in str(k) for k in chk):
            raise ValueError("客户端凭证清除失败：storage.json 里仍有 cloudide 条目")
        cleared_live = True
        # 含该 uid 的 storage 备份一并删，不保留
        for bak in R.TRAE_STORAGE.parent.glob("storage.json.bak*"):
            if uid in _storage_uids(bak):
                try:
                    bak.unlink()
                except Exception:
                    pass
        if restart_client:
            restarted = S.start_client(ports=False)

    accs = [a for a in reg.get("accounts", []) if a.get("name") != name]
    reg["accounts"] = accs
    if reg.get("active") == name:
        reg["active"] = accs[0]["name"] if accs else None
    API.save_registry(reg)

    purged = []
    d = API.account_dir(name)
    if d.is_dir():
        shutil.rmtree(str(d), ignore_errors=True)
        purged.append(str(d))
    replaced = API.ACCOUNTS / ".replaced"
    if replaced.is_dir():
        for child in list(replaced.iterdir()):
            if child.name.startswith(name + "-") or (uid and child.name.startswith(uid + "-")):
                if child.is_dir():
                    shutil.rmtree(str(child), ignore_errors=True)
                else:
                    try:
                        child.unlink()
                    except Exception:
                        pass
                purged.append(str(child))
    switch_bak = API.ACCOUNTS / ".switch-backup"
    if uid and switch_bak.is_dir():
        for child in list(switch_bak.glob(".switch-backup-*.json")):
            try:
                if str(json.loads(child.read_text(encoding="utf-8")).get("user_id") or "") == uid:
                    child.unlink()
                    purged.append(str(child))
            except Exception:
                pass
    # last_rows 缓存里该账号一行删掉，界面不再残留
    try:
        lr = API.ROOT / "data" / "last_rows.json"
        rows = json.loads(lr.read_text(encoding="utf-8"))
        if isinstance(rows, list):
            rows = [r for r in rows if not (isinstance(r, dict) and r.get("name") == name)]
            lr.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    return {"ok": True, "name": name, "user_id": uid,
            "cleared_live": cleared_live, "restarted": restarted,
            "purged": purged}


def clear_local(restart: bool = True, rotate_device: bool = True) -> dict:
    """清除客户端本地登录态，但**不吊销**服务端 refreshToken。

    和客户端里点「退出登录」的区别：
      - 点退出登录：客户端调 ClearRefreshToken，服务端吊销 refreshToken → 快照作废
      - 这里：只删本地 iCubeAuthInfo，服务端毫不知情 → 旧快照仍可切回来

    rotate_device=True 时同时换一套全新的设备身份（密钥对 + 设备号 + 机器码 + aha），
    这样下一个登录的账号在服务端看来是「另一台机器」，两个账号的签到/额度互不影响。
    """
    storage = R.TRAE_STORAGE
    if not storage.exists():
        raise ValueError("找不到客户端存储：%s" % storage)

    # 1) 先把当前状态整份备份（切回来时用）
    import trae_switch as S
    bak = None
    try:
        bak = S.backup_current(tag="clear")
    except Exception:
        pass

    ok, msg = S.quit_client()
    if not ok:
        raise ValueError("退出客户端失败：%s" % msg)
    time.sleep(1.2)

    doc = json.loads(storage.read_text(encoding="utf-8"))
    had = any(str(k).endswith("icube.cloudide") for k in doc)
    for k in [k for k in doc if str(k).endswith("icube.cloudide")]:
        doc.pop(k, None)

    # 2) 换设备身份
    new_dev = ""
    if rotate_device:
        ident = S.new_device_identity()
        new_dev = ident["deviceId"]
        for k in [k for k in doc if "icube-dc:" in str(k)]:
            doc.pop(k, None)
        doc["iCubeAuthInfo://icube-dc:" + ident["deviceId"]] = CR_encrypt(
            json.dumps({"privateKeyPEM": ident["privateKeyPEM"],
                        "publicKeyPEM": ident["publicKeyPEM"]},
                       ensure_ascii=False, separators=(",", ":")))
        S.apply_machine_identity(doc, ident)
        try:
            S._write_tiny_device(ident["aha"])
        except Exception:
            pass

    _write_storage(doc)

    chk = json.loads(storage.read_text(encoding="utf-8"))
    if any("icube.cloudide" in str(k) for k in chk):
        raise ValueError("清除失败：storage.json 里仍有 cloudide 条目")

    started = False
    if restart:
        started = S.start_client(ports=False)

    return {"ok": True, "cleared": had, "restarted": started,
            "device_id": new_dev, "backup": bak.name if bak else None,
            "note": ("本地凭据已清除（未吊销 refreshToken）"
                     + ("，设备码已更换、机器码已随机更换" if new_dev else "")
                     + "；客户端已重启到登录页" if started else "")}


def CR_encrypt(text: str) -> str:
    import trae_crypto as CR
    return CR.encrypt_text(text)


def bind_current_as(name: str) -> dict:
    """把客户端当前登录的账号绑成 name（已存在则覆盖）。"""
    return bind(name, force=True)
