# -*- coding: utf-8 -*-
"""账号命名：UUID 为身份，备注（remark）为显示名。

规则（对齐你的要求）：
  - 账号默认用 UUID（userId）命名，例如 4413864582320996
  - 你可以改备注，改完后：
      * 挂件卡片显示备注
      * OpenCode 里的 provider 名 / 模型名前缀也用备注
  - 备注没及时写入时，能自己从客户端/快照里重新拿到 userId 补上

数据（accounts/accounts.json 每条）：
  name       稳定标识（目录名，默认 = userId）
  remark     备注（显示名，空则用 user_id）
  display    计算出来的显示名 = remark or user_id or name
  user_id    UUID
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import sys
import time

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402

UUID_RE = re.compile(r"^\d{12,20}$")

def refresh_profile(name: str) -> dict:
    """用该账号自己的 token 调 GetUserInfo，把真实的 account 资料写回快照。

    这样能修掉「快照里串了别的账号资料」的问题，也拿到最新的 username / mobile。
    """
    try:
        auth = API.load_auth(name)
    except Exception as exc:
        return {"ok": False, "error": "没有可用凭据：%s" % exc}
    tok = (auth.get("headers") or {}).get("Authorization", "").replace("Cloud-IDE-JWT ", "").strip()
    if not tok:
        return {"ok": False, "error": "缺少 Authorization"}
    headers = {"Content-Type": "application/json", "x-cloudide-token": tok,
               "User-Agent": API.DEFAULT_UA}
    try:
        st, txt = API.http_post_json(
            API.BASE + "/cloudide/api/v3/trae/GetUserInfo", headers,
            {"ReqSource": "IDE", "IDEVersion": "3.4.30", "GetUIDFusionInfo": True},
            timeout=25)
    except Exception as exc:
        return {"ok": False, "error": "请求失败：%s" % exc}
    if st != 200:
        return {"ok": False, "error": "HTTP %s" % st}
    try:
        res = json.loads(txt).get("Result") or {}
    except Exception:
        return {"ok": False, "error": "返回非 JSON"}
    if not res:
        return {"ok": False, "error": "Result 为空"}

    p = API.account_dir(name) / "cloudide.json"
    try:
        info = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        info = {}
    acc = dict(info.get("account") or {})
    # 用服务端返回的真实资料更新（保留快照里其它字段）
    acc["username"] = res.get("ScreenName") or acc.get("username") or ""
    acc["nonPlainTextMobile"] = res.get("NonPlainTextMobile") or acc.get("nonPlainTextMobile") or ""
    if res.get("AvatarUrl"):
        acc["avatar_url"] = res["AvatarUrl"]
    if res.get("TenantID"):
        acc["cloudIdeTenantId"] = res["TenantID"]
    if res.get("Region"):
        acc["storeRegion"] = res["Region"]
    info["account"] = acc
    # 快照 userId 是客户端身份（手动刷新靠它认人），资料接口的 UserID 可能是
    # 融合 id，不能覆盖；已有就保留，没有才补。
    if res.get("UserID") and not info.get("userId"):
        info["userId"] = str(res["UserID"])
    p.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")

    uid = str(res.get("UserID") or info.get("userId") or "")
    if uid:
        API.update_entry(name, user_id=uid)
    return {"ok": True, "user_id": uid,
            "username": acc.get("username"), "mobile": acc.get("nonPlainTextMobile")}


def mobile_tag(mobile: str, width: int = 5) -> str:
    """取手机号的「可见 5 位」，格式 3 位-2 位，如 <acct>。

    TRAE 只给 183******10（前 3 + 后 2 明文），中间 6 位服务端就脱敏了，
    任何地方都拿不到完整号码（已扫遍 storage/state.vscdb/TinyStorage/Cookies）。
    所以返回的是**真实可见的 5 位**：前 3 + "-" + 后 2。
    若某天服务端给了全明文，则直接取后 5 位，同样格式化为 3-2。
    """
    m = (mobile or "").strip()
    if not m:
        return ""
    if "*" not in m:
        digits = re.sub(r"\D", "", m)
        if len(digits) < 5:
            return digits
        d = digits[-width:]
    else:
        head = re.sub(r"\D", "", m.split("*", 1)[0])[:3]
        tail = re.sub(r"\D", "", m.rsplit("*", 1)[-1])
        d = head + tail
        if not d:
            return ""
        d = d[:width]
    if len(d) == 5:
        return "%s-%s" % (d[:3], d[3:])
    return d


def mobile_tail(mobile: str, keep: int = 4) -> str:
    """兼容旧调用：等于 mobile_tag。"""
    return mobile_tag(mobile, keep if keep > 0 else 5)


def default_name(entry: dict, prefer: str = "mobile") -> str:
    """默认显示名：手机号可见尾 + 用户名，拿不到就用 UUID。

    prefer="mobile" → "10·家有两宝"（手机号尾2）
    prefer="user"   → "家有两宝"
    prefer="uuid"   → "4413864582320996"
    """
    remark = str(entry.get("remark") or "").strip()
    if remark:
        return remark
    uid = str(entry.get("user_id") or "").strip()
    prof = entry.get("profile") or {}
    mobile = str(prof.get("mobile") or "")
    uname = str(prof.get("username") or "")
    if prefer == "uuid":
        return uid or uname or str(entry.get("name") or "")
    if prefer == "user":
        return uname or uid or str(entry.get("name") or "")
    tail = mobile_tag(mobile, 5)
    if tail and uname:
        return "%s·%s" % (tail, uname)
    if tail:
        return tail
    return uname or uid or str(entry.get("name") or "")


def display_of(entry: dict) -> str:
    """显示名：只用手机号的可见 5 位（<acct>）。

    按用户要求，不再拼接昵称、也不再使用备注。
    拿不到手机号时优先退回**账号名**（name 本身就是手机 5 位，如 <acct>），
    最后才退回 user_id —— 否则一旦 profile 缺失就会把 provider 显示成
    一串 UUID（4413864582320996），这是很典型的显示 bug。
    """
    prof = entry.get("profile") or {}
    tag = mobile_tag(str(prof.get("mobile") or ""), 5)
    if tag:
        return tag
    name = str(entry.get("name") or "").strip()
    if name and not name.isdigit():
        return name
    return (str(entry.get("user_id") or "").strip() or name)


def find_by_uid(uid: str) -> str:
    """按 user_id 找已绑定的账号名（account 名可能是手机尾号，不一定是 uid）。

    必须同时认三种身份，否则手动「刷新当前账号凭据」会把已有账号当新账号
    重建、名字落成 uid 串（2026-12-23 实测：客户端 uid=1009832590050700，
    注册表 user_id 却是资料接口写的另一个融合 id，只比 user_id 必然查不到）：
      1) 注册表 user_id；2) 账号名本身就是 uid；3) 快照 cloudide.json 的 userId。
    """
    if not uid:
        return ""
    uid = str(uid)
    entries = API.load_registry().get("accounts", [])
    for e in entries:
        if str(e.get("user_id") or "") == uid or str(e.get("name") or "") == uid:
            return str(e.get("name") or "")
    for e in entries:
        name = str(e.get("name") or "")
        if name and uid_from_snapshot(name) == uid:
            return name
    return ""


def _mobile_from_snapshot(name: str) -> str:
    """从账号快照 cloudide.json 读脱敏手机号（本地已有，不用联网）。"""
    try:
        p = API.account_dir(name) / "cloudide.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        acc = d.get("account") or {}
        return str(acc.get("nonPlainTextMobile") or acc.get("mobile") or "")
    except Exception:
        return ""


def _rename_digit_to_tag(name: str) -> str:
    """名字还是 uid 串、但手机号已知时，绑回手机 5 位名（如 <acct>）。"""
    if not str(name or "").isdigit():
        return name
    e = API.entry(name)
    tag = mobile_tag(str((e.get("profile") or {}).get("mobile") or ""))
    if not tag:
        tag = mobile_tag(_mobile_from_snapshot(name))
    if tag and tag != name and not find_by_name(tag):
        return rename(name, tag)
    return name


def find_by_name(name: str) -> str:
    """按账号名精确查是否已存在。"""
    if not name:
        return ""
    for e in API.load_registry().get("accounts", []):
        if str(e.get("name") or "") == str(name):
            return str(name)
    return ""


def rename(old: str, new: str) -> str:
    """把账号改名（目录 + 账号表 + 相关状态文件一起改）。"""
    old, new = str(old or ""), str(new or "")
    if not old or not new or old == new:
        return old or new
    src = API.account_dir(old)
    dst = API.account_dir(new)
    if not src.exists():
        raise ValueError("账号 %s 不存在" % old)
    if dst.exists():
        raise ValueError("账号 %s 已存在" % new)
    src.rename(dst)

    reg = API.load_registry()
    for e in reg.get("accounts", []):
        if str(e.get("name") or "") == old:
            e["name"] = new
    if str(reg.get("active") or "") == old:
        reg["active"] = new
    API.save_registry(reg)

    # 破甲档位、模型选择跟着改 key
    for path in (API.ROOT / "data" / "poja_map.json",
                 API.ACCOUNTS / "model_state.json"):
        try:
            if not path.exists():
                continue
            d = json.loads(path.read_text(encoding="utf-8") or "{}")
            if path.name == "poja_map.json":
                if old in d:
                    d[new] = d.pop(old)
            else:
                acc = d.get("accounts") or {}
                if old in acc:
                    acc[new] = acc.pop(old)
            path.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n",
                            encoding="utf-8")
        except Exception:
            pass
    return new


def _backup_account_dir(name: str) -> str:
    """删账号前把整个快照目录挪到 accounts/.replaced/ 备份。

    为什么必须备份：replace_account 会先删再建。如果此刻客户端存储恰好
    是坏的（比如登录态没写完），删掉就等于把该账号唯一一份 refreshToken
    扔了，只能重新登录。备份一份就能原地救回来。
    """
    src = API.account_dir(name)
    if not src.is_dir():
        return ""
    dst_root = API.ACCOUNTS / ".replaced"
    dst_root.mkdir(parents=True, exist_ok=True)
    dst = dst_root / ("%s-%s" % (name, time.strftime("%Y%m%d-%H%M%S")))
    try:
        shutil.move(str(src), str(dst))
        return str(dst)
    except Exception:
        return ""


def _prune_backups(keep: int = 10) -> None:
    try:
        root = API.ACCOUNTS / ".replaced"
        if not root.is_dir():
            return
        dirs = sorted((d for d in root.iterdir() if d.is_dir()),
                      key=lambda d: d.stat().st_mtime, reverse=True)
        for d in dirs[keep:]:
            shutil.rmtree(str(d), ignore_errors=True)
    except Exception:
        pass


def replace_account(uid: str) -> tuple[str, bool]:
    """把挂件里已有的这个账号**整个删掉**，再按客户端当前状态重新添加。

    和 bind_or_update 的区别：
      bind_or_update 是在原目录里覆盖文件。只要新版凭据少写了某个文件
      （device_fp / device_identity / renew_policy …），旧文件就会留下来，
      挂件显示的还是上一份数据 —— 这正是「刷新了但没变」的原因。
      replace_account 先把目录整体挪走，再走一遍全新 bind，
      保证挂件里的那份和客户端当前登录态**严格一致**。

    保留项：备注（用户手改的显示名）。其余一律以客户端为准。

    返回 (账号名, 是否「删后重建」)。新建账号时第二项是 False。
    """
    if not uid:
        raise ValueError("没有读到客户端当前登录账号")
    exist = find_by_uid(uid)
    if not exist:
        name, _created = bind_or_update(uid)
        return name, False

    _old_entry = API.entry(exist)
    remark = str(_old_entry.get("remark") or "").strip()
    _old_profile = dict(_old_entry.get("profile") or {})
    # 续期阈值是本地策略（10~14 天随机一次），不是客户端数据。
    # 重建时若跟着一起删，阈值会重新随机，续期节奏被意外改变。
    policy = ""
    try:
        pp = API.account_dir(exist) / "renew_policy.json"
        if pp.exists():
            policy = pp.read_text(encoding="utf-8")
    except Exception:
        policy = ""
    backup = _backup_account_dir(exist)
    if not backup:
        # 目录挪不走（被占用 / 权限），不敢直接删 —— 退回覆盖式更新。
        name, _created = bind_or_update(uid)
        return name, False

    import trae_accounts as A
    # active 指向被删账号时要记住，unbind 会把它挪到列表第一个
    was_active = str((API.load_registry() or {}).get("active") or "") == exist
    try:
        A.unbind(exist)          # 清 registry 条目（目录已被挪走，不会再删一遍）
    except Exception:
        pass
    try:
        name, _created = bind_or_update(uid)
    except Exception:
        # 重建失败（客户端存储读不到 / token 没写完）：把备份原样放回去，
        # 至少保证挂件里那个账号还在，不能因为一次刷新把账号弄丢。
        if backup:
            try:
                dst = API.account_dir(exist)
                if dst.is_dir():
                    shutil.rmtree(str(dst), ignore_errors=True)
                shutil.move(backup, str(dst))
                reg = API.load_registry()
                if not any(str(a.get("name")) == exist
                           for a in reg.get("accounts", [])):
                    reg.setdefault("accounts", []).append({
                        "name": exist, "user_id": uid,
                        "bound_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "last_run_at": "", "last_result": "", "exp": None,
                        "remark": remark})
                    API.save_registry(reg)
            except Exception:
                pass
        raise
    # 重建后名字若落成 uid 串：优先绑回重建前的名字，其次按手机号绑回；
    # profile 也恢复旧的，刷新一时识别不了手机号不能把显示名打回 uid。
    try:
        if not str((API.entry(name).get("profile") or {}).get("mobile") or "") \
                and _old_profile.get("mobile"):
            API.update_entry(name, profile=_old_profile)
        if str(name).isdigit() and not str(exist).isdigit() \
                and not find_by_name(exist):
            name = rename(name, exist)
        else:
            name = _rename_digit_to_tag(name)
    except Exception:
        pass
    if remark:
        try:
            API.update_entry(name, remark=remark)
        except Exception:
            pass
    if policy:
        try:
            pp = API.account_dir(name) / "renew_policy.json"
            if not pp.exists():
                pp.write_text(policy, encoding="utf-8")
        except Exception:
            pass
    # 设备指纹（本地读客户端文件，毫秒级）。删了重建后必须重新生成，
    # 否则 accounts/<name>/ 里会缺 device_fp.json，audit 报「文件缺」。
    try:
        import trae_device as DEV
        fp = DEV.fingerprint(name) or {}
        if fp:
            (API.account_dir(name) / "device_fp.json").write_text(
                json.dumps(fp, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    if was_active:
        try:
            reg = API.load_registry()
            reg["active"] = name
            API.save_registry(reg)
        except Exception:
            pass
    _prune_backups()
    return name, True


def bind_or_update(uid: str) -> tuple[str, bool]:
    """按 uid 添加或刷新账号；返回 (账号名, 是否新增)。

    规则：账号表里已有该 uid → 刷新它的快照与资料；
          没有 → 自动添加，并按手机号可见位命名（<acct>），
          拿不到手机号才退回 uid。

    注意：这个是「原地覆盖」。如果调用方要的是「删了重建」，
    用 replace_account —— 覆盖模式会留下上一次的残留文件。
    """
    if not uid:
        raise ValueError("没有读到客户端当前登录账号")
    exist = find_by_uid(uid)
    if exist:
        import trae_accounts as A
        # A.bind 会重建整条 entry（remark / profile 都会丢）。
        # 备注是用户手改的显示名，必须原样带过来，
        # 否则每 5 分钟一次的静默同步都会把它抹掉。
        _old = API.entry(exist)
        _remark = str(_old.get("remark") or "")
        _profile = dict(_old.get("profile") or {})
        A.bind(exist, force=True)     # 重建 entry 会清掉 profile，下面补回来
        if _remark:
            API.update_entry(exist, remark=_remark)
        try:
            sync_profile(exist)
        except Exception:
            pass
        e = API.entry(exist)
        if not str((e.get("profile") or {}).get("mobile") or ""):
            # 资料一时拉不到/手机号识别不了：恢复旧 profile，名字不被 uid 覆盖回去
            if _profile.get("mobile"):
                API.update_entry(exist, profile=_profile)
            elif _mobile_from_snapshot(exist):
                API.update_entry(exist, profile={
                    "username": str(_profile.get("username") or ""),
                    "mobile": _mobile_from_snapshot(exist),
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")})
        # 名字还是 uid 串而已知手机号：绑回手机 5 位名（以前只有新增路径改名，
        # 一旦落成 uid 就永远卡住）
        exist = _rename_digit_to_tag(exist)
        return exist, False

    import trae_accounts as A
    e = A.bind(uid)
    name = str(e.get("name") or uid)

    # 新增后立刻按手机号重命名（临时名 → <acct>）
    try:
        want = ""
        try:
            r = refresh_profile(name)
            if r.get("ok"):
                API.update_entry(name, profile={
                    "username": r.get("username") or "",
                    "mobile": r.get("mobile") or "",
                    "updated_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S")})
                want = mobile_tag(str(r.get("mobile") or ""))
        except Exception:
            want = ""
        if not want:
            # 联网资料没拿到手机号时，用快照里本地已有的脱敏手机号命名
            mob = _mobile_from_snapshot(name)
            if mob:
                API.update_entry(name, profile={
                    "username": "", "mobile": mob,
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")})
                want = mobile_tag(mob)
        if want and want != name and not find_by_name(want):
            name = rename(name, want)
            API.update_entry(name, user_id=uid)
    except Exception:
        pass
    return name, True


def uid_from_snapshot(name: str) -> str:
    """从账号快照里读 userId（备注丢失/未写入时兜底）。"""
    try:
        p = API.account_dir(name) / "cloudide.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        return str(d.get("userId") or "")
    except Exception:
        return ""


def uid_from_live() -> str:
    """从客户端当前登录态读 userId。"""
    try:
        import trae_auth as A
        if A.available():
            return str(A.state()["cloudide"].get("userId") or "")
    except Exception:
        pass
    try:
        import trae_crypto as CR
        import trae_refresh as R
        doc = json.loads(R.TRAE_STORAGE.read_text(encoding="utf-8"))
        k = next((x for x in doc if str(x).startswith("iCubeAuthInfo://")
                  and str(x).endswith("cloudide")), None)
        if k:
            return str(json.loads(CR.decrypt_text(doc[k])).get("userId") or "")
    except Exception:
        pass
    return ""


def ensure_user_id(name: str) -> str:
    """确保账号记录里有 user_id；没有就自己找回来。"""
    e = API.entry(name)
    uid = str(e.get("user_id") or "")
    if uid:
        return uid
    uid = uid_from_snapshot(name) or uid_from_live()
    if uid:
        API.update_entry(name, user_id=uid)
    return uid


def set_remark(name: str, remark: str) -> dict:
    """设置备注。空字符串表示清除，回到自动名（手机尾·昵称 / UUID）。"""
    remark = (remark or "").strip()
    if len(remark) > 32:
        raise ValueError("备注最多 32 个字符")
    ensure_user_id(name)
    API.update_entry(name, remark=remark)
    e = API.entry(name)
    e["display"] = display_of(e)
    return e


def sync_profile(name: str) -> dict:
    """拉取该账号真实资料并缓存到 accounts.json 的 profile 字段。

    新资料缺手机号/昵称时保留旧值：一次识别不了不能把已有显示名抹成 uid 串。
    """
    old = dict(API.entry(name).get("profile") or {})
    r = refresh_profile(name)
    if r.get("ok"):
        API.update_entry(name, profile={
            "username": r.get("username") or old.get("username") or "",
            "mobile": r.get("mobile") or old.get("mobile") or "",
            "updated_at": __import__("time").strftime("%Y-%m-%d %H:%M:%S")})
    return r


def sync_all_profiles() -> list:
    out = []
    for e in API.load_registry().get("accounts", []):
        n = e.get("name")
        if not n:
            continue
        r = sync_profile(n)
        r["name"] = n
        out.append(r)
    return out


def rename_to_uuid() -> int:
    """把所有账号的 name 统一成 userId（目录不重命名，只补字段）。"""
    n = 0
    for e in API.load_registry().get("accounts", []):
        name = e.get("name") or ""
        if not name:
            continue
        uid = str(e.get("user_id") or "") or uid_from_snapshot(name)
        if uid and e.get("user_id") != uid:
            API.update_entry(name, user_id=uid)
            n += 1
    return n


def opencode_prefix(entry: dict) -> str:
    """OpenCode provider 前缀：手机可见 5 位（<acct> 保留连字符）。

    与 display_of 同规则：拿不到手机号优先用账号名，不要用 user_id，
    否则 provider 会被叫成 trae4413864582320996。
    """
    prof = entry.get("profile") or {}
    tag = mobile_tag(str(prof.get("mobile") or ""), 5)
    if tag:
        return tag
    name = str(entry.get("name") or "").strip()
    if name and not name.isdigit():
        return name
    return (str(entry.get("user_id") or "").strip() or name or "trae")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="账号命名/备注")
    ap.add_argument("name", nargs="?", help="账号（目录名）")
    ap.add_argument("--remark", default=None, help="设置备注")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--sync-uuid", action="store_true", help="补齐 user_id")
    ap.add_argument("--sync-profile", action="store_true", help="拉取真实资料（昵称/手机）")
    a = ap.parse_args()

    if a.sync_uuid:
        print("补齐 %d 条 user_id" % rename_to_uuid())
    if a.sync_profile:
        for r in sync_all_profiles():
            if r.get("ok"):
                print("%-8s -> uid=%s 名=%s 手机=%s"
                      % (r["name"], r.get("user_id"),
                         r.get("username"), r.get("mobile")))
            else:
                print("%-8s -> 失败：%s" % (r["name"], r.get("error")))
    if a.remark is not None and a.name:
        print(json.dumps(set_remark(a.name, a.remark), ensure_ascii=False, indent=1))
    for e in API.load_registry().get("accounts", []):
        prof = e.get("profile") or {}
        print("%-8s  备注=%-8s  显示=%-20s  uid=%s  手机=%s"
              % (e.get("name"), e.get("remark") or "-", display_of(e),
                 e.get("user_id") or "(缺)", prof.get("mobile") or "-"))
