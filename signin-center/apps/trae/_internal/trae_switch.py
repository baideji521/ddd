# -*- coding: utf-8 -*-
"""TRAE 客户端账号切换（1:1 对齐 WorkBuddy 的 switch.py）。

WorkBuddy 的做法：备份当前凭据 → 退出客户端 → 原子写入目标快照 → 重启 → 回读校验。
TRAE 的「凭据」比 WorkBuddy 多一层**设备身份**（设备密钥对 + 设备号），
所以这里要一起搬，否则切过去服务端会认为换了设备。

设备身份包含三处：
  1. storage.json 的 "iCubeAuthInfo://icube-dc:<deviceId>"   ← 设备密钥对（加密）
  2. storage.json 的 "iCubeAuthInfo://icube.cloudide"          ← refreshToken / token /
  3. aha/TinyStorage 的 "aha.device.device_id"                ← 客户端原生层设备号

命令：
    python trae_switch.py <账号>              # 切换（重启客户端）
    python trae_switch.py <账号> --dry-run    # 只检查，不改动
    python trae_switch.py --status            # 当前客户端登录的账号/设备号
    python trae_switch.py --restore           # 从最近一次切换备份恢复
    python trae_switch.py --rotate-device     # 只换设备身份（清凭据时用）
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import time

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402
import trae_crypto as CR  # noqa: E402
import trae_refresh as R  # noqa: E402

ACCOUNTS = API.ACCOUNTS
BACKUP_DIR = ACCOUNTS / ".switch-backup"
TINY = API.TRAE_HOME / "aha" / "TinyStorage"
CLOUD_KEY_SUFFIX = "icube.cloudide"
DC_PREFIX = "icube-dc:"


class SwitchError(RuntimeError):
    pass


# ------------------------------------------------------------------ 读现状
def _storage() -> tuple[dict, pathlib.Path]:
    p = R.TRAE_STORAGE
    if not p.exists():
        raise SwitchError("找不到客户端存储：%s" % p)
    return json.loads(p.read_text(encoding="utf-8")), p


def _cloud_key(doc: dict):
    """只要 iCubeAuthInfo://icube.cloudide（iCubeServerData:// 是另一份缓存，别动）。"""
    return next((k for k in doc
                 if str(k).startswith("iCubeAuthInfo://") and str(k).endswith("icube.cloudide")),
                None)


def _dc_key(doc: dict):
    return next((k for k in doc if DC_PREFIX in str(k)), None)


def current_state() -> dict:
    """读客户端当前的 uid / 设备号 / refreshToken 摘要。"""
    doc, _ = _storage()
    ck, dk = _cloud_key(doc), _dc_key(doc)
    uid, exp = "", ""
    if ck and isinstance(doc.get(ck), str):
        try:
            info = json.loads(CR.decrypt_text(doc[ck]))
            uid = str(info.get("userId") or "")
            exp = str(info.get("expiredAt") or "")
        except Exception:
            pass
    dev_id = ""
    if dk:
        dev_id = str(dk).split(DC_PREFIX, 1)[-1]
    return {"user_id": uid, "device_id": dev_id,
            "expired_at": exp,
            "has_cloudide": bool(ck), "has_device_key": bool(dk),
            "storage": str(R.TRAE_STORAGE)}


def _tiny_read() -> dict:
    try:
        return json.loads(TINY.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}


def _tiny_device() -> dict:
    """解出 aha 里的设备信息（明文 JSON）。"""
    doc = _tiny_read()
    data = doc.get("tiny_storage_data") or {}
    raw = data.get("aha.device.device_id")
    if isinstance(raw, str):
        plain = CR.decrypt_text(raw)
        if plain:
            try:
                return json.loads(plain)
            except Exception:
                pass
    return {}


# ------------------------------------------------------------------ 取快照
def snapshot(name: str) -> dict:
    """把某账号的「设备身份 + 凭据」完整取出来（含 aha 设备号）。"""
    dev_p, cloud_p = R._account_files(name)
    if not cloud_p.exists():
        raise SwitchError("账号「%s」没有凭据快照，先 bind" % name)
    out = {
        "device_key": json.loads(dev_p.read_text(encoding="utf-8")) if dev_p.exists() else {},
        "cloudide": json.loads(cloud_p.read_text(encoding="utf-8")),
        "aha": {},
    }
    ident = API.account_dir(name) / "device_identity.json"
    if ident.exists():
        try:
            _id = json.loads(ident.read_text(encoding="utf-8"))
            out["aha"] = _id
            for _k in ("machine_id", "machine_uuid", "sqm_id", "dev_device_id"):
                if _id.get(_k):
                    out[_k] = _id[_k]
        except Exception:
            pass
    return out


def save_identity(name: str) -> dict:
    """把客户端当前的 aha 设备信息存进账号目录（bind 时调用）。"""
    info = _tiny_device()
    st = current_state()
    doc = {"aha_device": info, "device_id": st["device_id"],
           "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    doc.update(current_machine_identity())
    API.account_dir(name).mkdir(parents=True, exist_ok=True)
    (API.account_dir(name) / "device_identity.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return doc


# ------------------------------------------------------------------ 进程控制
def _pids() -> list:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Trae CN.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return []
    ids = []
    for line in (out.stdout or "").splitlines():
        cols = [c.strip('"') for c in line.split('","')]
        if len(cols) >= 2 and cols[0].lower() == "trae cn.exe" and cols[1].isdigit():
            ids.append(int(cols[1]))
    return ids


def quit_client(wait: float = 25.0) -> tuple[bool, str]:
    pids = _pids()
    if not pids:
        return True, "客户端未在运行"
    subprocess.run(["taskkill", "/F", "/IM", "Trae CN.exe"], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.time() + wait
    while time.time() < deadline:
        if not _pids():
            return True, "已结束 %d 个进程" % len(pids)
        time.sleep(0.6)
    return False, "仍无法结束：%s" % _pids()


def start_client(ports: bool = True) -> bool:
    """启动客户端；已有实例在跑就直接复用，不叠加新窗口。"""
    exe = pathlib.Path(API.TRAE_EXE)
    if not exe.exists():
        return False
    if _pids():
        # 已有实例：单实例机制会把它唤到前台，不会再起一个
        return True
    args = [str(exe)]
    if ports:
        args += ["--remote-debugging-port=9333"]
    try:
        subprocess.Popen(args, cwd=str(exe.parent),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return False
    for _ in range(30):
        time.sleep(0.6)
        if _pids():
            return True
    return False


# ------------------------------------------------------------------ 写回复原
def _atomic(path: pathlib.Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".sw-tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _prune_windows(doc: dict) -> int:
    """只保留一个窗口记录，避免客户端每次启动都恢复出多个空窗口。

    windowsState.openedWindows / backupWorkspaces.emptyWindows 会随每次
    「切账号后重启」累积，客户端启动时全量还原 → 越切换越多。
    """
    removed = 0
    try:
        ws = doc.get("windowsState")
        if isinstance(ws, dict):
            opened = ws.get("openedWindows")
            if isinstance(opened, list) and len(opened) > 1:
                removed += len(opened) - 1
                ws["openedWindows"] = opened[:1]
                if opened:
                    ws["lastActiveWindow"] = opened[0]
        bw = doc.get("backupWorkspaces")
        if isinstance(bw, dict):
            empties = bw.get("emptyWindows")
            if isinstance(empties, list) and len(empties) > 1:
                removed += len(empties) - 1
                bw["emptyWindows"] = empties[-1:]
    except Exception:
        pass
    return removed


def apply_snapshot(name: str, restart: bool = True, ports: bool = True,
                    with_device: bool = True) -> dict:
    """把账号快照（凭据 + 设备身份）写回客户端。"""
    snap = snapshot(name)
    cloud = snap["cloudide"]
    dev = snap["device_key"]
    if not cloud.get("refreshToken"):
        raise SwitchError("账号「%s」快照里没有 refreshToken" % name)

    ok, msg = quit_client()
    if not ok:
        raise SwitchError("退出客户端失败：%s" % msg)
    time.sleep(1.2)

    doc, path = _storage()

    # 1) 凭据 / userInfo（没有就新建这个 key）
    ck = _cloud_key(doc) or "iCubeAuthInfo://" + CLOUD_KEY_SUFFIX
    doc[ck] = CR.encrypt_text(json.dumps(cloud, ensure_ascii=False, separators=(",", ":")))

    # 2) 设备密钥对（连 key 名里的设备号一起换）
    new_dev_id = str(dev.get("deviceId") or "")
    if with_device and dev.get("privateKeyPEM") and new_dev_id:
        for k in [k for k in doc if DC_PREFIX in str(k)]:
            doc.pop(k, None)
        doc["iCubeAuthInfo://" + DC_PREFIX + new_dev_id] = CR.encrypt_text(
            json.dumps({"privateKeyPEM": dev["privateKeyPEM"],
                        "publicKeyPEM": dev.get("publicKeyPEM") or ""},
                       ensure_ascii=False, separators=(",", ":")))

    if with_device and snap.get("machine_id"):
        apply_machine_identity(doc, snap)
    _prune_windows(doc)
    _atomic(path, json.dumps(doc, ensure_ascii=False, indent=4))

    # 3) aha 设备号
    aha_note = ""
    try:
        aha = (snap.get("aha") or {}).get("aha_device") or {}
        if with_device and not aha and new_dev_id:
            # 快照里没有 aha 记录（早期手工 bind 的），按设备号补一份
            aha = {"device_id_str": new_dev_id,
                   "install_id_str": str(new_dev_id)[-15:],
                   "uuid": __import__("uuid").uuid4().__str__(),
                   "version": "1.2"}
        if with_device and aha:
            _write_tiny_device(aha)
            aha_note = "已还原 aha 设备号 %s" % aha.get("device_id_str")
    except Exception as exc:
        aha_note = "aha 写入失败：%s" % exc

    # 4) 回读校验
    chk, _ = _storage()
    got = json.loads(CR.decrypt_text(chk[ck]))
    got_uid = str(got.get("userId") or "")
    want_uid = str(cloud.get("userId") or "")
    if got_uid != want_uid:
        raise SwitchError("写回校验失败：uid=%s，期望 %s" % (got_uid, want_uid))
    if with_device and snap.get("machine_id") and \
            chk.get("telemetry.machineId") != snap["machine_id"]:
        raise SwitchError("写回校验失败：机器码没换回该账号快照")

    started = start_client(ports) if restart else False
    return {"ok": True, "name": name, "user_id": got_uid,
            "device_id": new_dev_id, "restarted": started,
            "machine_id_hash": (hashlib.sha256(
                str(snap.get("machine_id") or "").encode()).hexdigest()[:8]
                if snap.get("machine_id") else ""),
            "note": ("客户端已重启并载入该账号" if started else "下次启动生效")
                    + "；机器码已换回该账号快照"
                    + ("；" + aha_note if aha_note else "")}


def _write_tiny_device(aha: dict) -> None:
    """把 aha 设备信息加密写回 TinyStorage。"""
    if not TINY.exists():
        return
    payload = json.dumps(aha, ensure_ascii=False, separators=(",", ":"))
    doc = _tiny_read()
    data = doc.setdefault("tiny_storage_data", {})
    data["aha.device.device_id"] = CR.encrypt_text(payload)
    _atomic(TINY, json.dumps(doc, ensure_ascii=False, separators=(",", ":")))



# ------------------------------------------------------------------ 机器码
def new_machine_identity() -> dict:
    """按 VSCode/TRAE 标准随机生成一套机器码（每号独立）。

    telemetry.machineId  64 位小写 hex（sha256）
    telemetry.sqmId      {大写 UUID}
    telemetry.devDeviceId 小写 UUID
    machineid 文件       小写 UUID
    aha uuid             小写 UUID
    """
    import hashlib
    import uuid

    machine_uuid = str(uuid.uuid4())
    return {
        "machine_id": hashlib.sha256(machine_uuid.encode()).hexdigest(),
        "machine_uuid": machine_uuid,
        "sqm_id": "{" + str(uuid.uuid4()).upper() + "}",
        "dev_device_id": str(uuid.uuid4()),
        "uuid": str(uuid.uuid4()),
    }


def current_machine_identity() -> dict:
    """读客户端当前机器码（bind 时存进该账号快照）。"""
    out = {}
    try:
        doc, _ = _storage()
        if doc.get("telemetry.machineId"):
            out["machine_id"] = str(doc["telemetry.machineId"])
        if doc.get("telemetry.sqmId"):
            out["sqm_id"] = str(doc["telemetry.sqmId"])
        if doc.get("telemetry.devDeviceId"):
            out["dev_device_id"] = str(doc["telemetry.devDeviceId"])
    except Exception:
        pass
    try:
        mid = (API.TRAE_HOME / "machineid").read_text(
            encoding="utf-8").strip()
        if mid:
            out["machine_uuid"] = mid
    except Exception:
        pass
    return out


def apply_machine_identity(doc: dict, ident: dict) -> None:
    """把机器码写进 storage.json 的 telemetry.* 和 machineid 文件。"""
    if ident.get("machine_id"):
        doc["telemetry.machineId"] = ident["machine_id"]
    if ident.get("sqm_id"):
        doc["telemetry.sqmId"] = ident["sqm_id"]
    if ident.get("dev_device_id"):
        doc["telemetry.devDeviceId"] = ident["dev_device_id"]
    if ident.get("machine_uuid"):
        try:
            _atomic(API.TRAE_HOME / "machineid", ident["machine_uuid"])
        except Exception:
            pass

# ------------------------------------------------------------------ 换设备身份
def new_device_identity(device_id: str | None = None) -> dict:
    """生成一套全新的设备身份（密钥对 + 设备号 + 机器码 + aha 记录）。"""
    import random

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    priv = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode()
    pub = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo).decode()

    if not device_id:
        device_id = str(random.randint(1, 9)) + "".join(
            str(random.randint(0, 9)) for _ in range(15))
    install_id = "".join(str(random.randint(0, 9)) for _ in range(15))
    machine = new_machine_identity()
    aha = {
        "device_id_str": device_id,
        "install_id_str": install_id,
        "uuid": machine["uuid"],
        "version": "1.2",
    }
    return {"privateKeyPEM": priv, "publicKeyPEM": pub,
            "deviceId": device_id, "aha": aha, **machine}


def rotate_device(restart: bool = True, ports: bool = True) -> dict:
    """只换设备身份，不动登录态（清凭据前的可选步骤）。"""
    ident = new_device_identity()
    ok, msg = quit_client()
    if not ok:
        raise SwitchError("退出客户端失败：%s" % msg)
    time.sleep(1.0)

    doc, path = _storage()
    for k in [k for k in doc if DC_PREFIX in str(k)]:
        doc.pop(k, None)
    doc["iCubeAuthInfo://" + DC_PREFIX + ident["deviceId"]] = CR.encrypt_text(
        json.dumps({"privateKeyPEM": ident["privateKeyPEM"],
                    "publicKeyPEM": ident["publicKeyPEM"]},
                   ensure_ascii=False, separators=(",", ":")))
    apply_machine_identity(doc, ident)
    _atomic(path, json.dumps(doc, ensure_ascii=False, indent=4))
    _write_tiny_device(ident["aha"])

    started = start_client(ports) if restart else False
    return {"ok": True, "device_id": ident["deviceId"], "restarted": started,
            "machine_id_hash": __import__("hashlib").sha256(ident["machine_id"].encode()).hexdigest()[:8],
            "note": "设备身份已更换（密钥对 + 设备号 + 机器码）"}


# ------------------------------------------------------------------ 备份/恢复
def backup_current(tag: str = "") -> pathlib.Path:
    doc, path = _storage()
    ck = _cloud_key(doc)
    uid = ""
    if ck and isinstance(doc.get(ck), str):
        try:
            uid = str(json.loads(CR.decrypt_text(doc[ck])).get("userId") or "")
        except Exception:
            pass
    dk = _dc_key(doc)
    dev_id = str(dk).split(DC_PREFIX, 1)[-1] if dk else ""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = ".switch-backup-%s-%s%s.json" % (
        (uid or "unknown")[:10], stamp, ("-" + tag) if tag else "")
    payload = {"user_id": uid, "device_id": dev_id,
               "storage": doc,
               "machine": current_machine_identity(),
               "aha": _tiny_device(),
               "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    _atomic(BACKUP_DIR / name, json.dumps(payload, ensure_ascii=False, indent=1))
    return BACKUP_DIR / name


def restore_latest(restart: bool = True, ports: bool = True) -> dict:
    if not BACKUP_DIR.is_dir():
        raise SwitchError("没有可恢复的备份")
    files = sorted(BACKUP_DIR.glob(".switch-backup-*.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        raise SwitchError("没有可恢复的备份")
    bak = files[0]
    payload = json.loads(bak.read_text(encoding="utf-8"))

    ok, msg = quit_client()
    if not ok:
        raise SwitchError("退出客户端失败：%s" % msg)
    time.sleep(1.0)

    _, path = _storage()
    _doc = payload.get("storage") or {}
    if payload.get("machine"):
        apply_machine_identity(_doc, payload["machine"])
    _atomic(path, json.dumps(_doc, ensure_ascii=False, indent=4))
    if payload.get("aha"):
        try:
            _write_tiny_device(payload["aha"])
        except Exception:
            pass

    started = start_client(ports) if restart else False
    return {"ok": True, "backup": bak.name,
            "user_id": payload.get("user_id"), "device_id": payload.get("device_id"),
            "restarted": started,
            "note": "已从 %s 恢复凭据、设备码与机器码" % bak.name}


# ------------------------------------------------------------------ 切换
def switch(name: str, dry_run: bool = False, restart: bool = True) -> dict:
    reg = API.load_registry()
    names = [a.get("name") for a in reg.get("accounts", [])]
    if name not in names:
        raise SwitchError("未绑定账号「%s」；已有：%s" % (name, ", ".join(names) or "无"))

    snap = snapshot(name)
    cur = current_state()
    target_uid = str(snap["cloudide"].get("userId") or "")
    target_dev = str((snap.get("device_key") or {}).get("deviceId") or "")

    if cur["user_id"] and target_uid and cur["user_id"] == target_uid:
        _cur_m = current_machine_identity().get("machine_id") or ""
        _want_m = str(snap.get("machine_id") or "")
        if (not _want_m or _cur_m == _want_m) and \
                (not target_dev or cur["device_id"] == target_dev):
            return {"ok": True, "action": "already", "name": name,
                    "user_id": target_uid, "device_id": cur["device_id"],
                    "machine_id_hash": hashlib.sha256(
                        _cur_m.encode()).hexdigest()[:8] if _cur_m else "",
                    "note": "客户端当前已是该账号，机器码也是该账号快照，无需切换"}
        # 同账号但机器码/设备码对不上：继续走 apply_snapshot 换回快照

    plan = {"account": name, "target_uid": target_uid,
            "target_device": target_dev,
            "current_uid": cur["user_id"], "current_device": cur["device_id"],
            "has_aha": bool((snap.get("aha") or {}).get("aha_device"))}

    if dry_run:
        plan.update({"ok": True, "action": "dry-run",
                     "steps": ["备份当前凭据+设备码+机器码", "退出客户端",
                               "写入目标凭据+设备码+机器码快照", "重启客户端", "回读校验"]})
        return plan

    bak = backup_current(tag=name)
    plan["backup"] = bak.name
    try:
        r = apply_snapshot(name, restart=restart, with_device=True)
        r["action"] = "switched"
        r["backup"] = bak.name
        r["target_uid"] = target_uid
        reg["active"] = name
        API.save_registry(reg)
        return r
    except Exception as exc:
        # 回滚
        try:
            payload = json.loads(bak.read_text(encoding="utf-8"))
            _doc = payload.get("storage") or {}
            if payload.get("machine"):
                apply_machine_identity(_doc, payload["machine"])
            _atomic(R.TRAE_STORAGE,
                    json.dumps(_doc, ensure_ascii=False, indent=4))
        except Exception:
            pass
        raise SwitchError("切换失败，已尝试回滚：%s" % exc)


# ------------------------------------------------------------------ CLI
def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    try:
        if args[0] == "--status":
            st = current_state()
            st["aha_device"] = _tiny_device()
            print(json.dumps(st, ensure_ascii=False, indent=1))
            return 0
        if args[0] == "--restore":
            print(json.dumps(restore_latest(), ensure_ascii=False, indent=1))
            return 0
        if args[0] == "--rotate-device":
            print(json.dumps(rotate_device(restart="--no-restart" not in args),
                             ensure_ascii=False, indent=1))
            return 0
        name = args[0]
        print(json.dumps(switch(name, dry_run="--dry-run" in args),
                         ensure_ascii=False, indent=1))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=1))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
