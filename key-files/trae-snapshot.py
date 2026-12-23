# -*- coding: utf-8 -*-
"""刷新凭据时的完整数据快照（一次保存，缺一不可）。

为什么单独做一个模块：
  「刷新凭据」是用户唯一的手动动作，必须一次性把**所有后续要用的数据**
  都准备好，否则就会像之前那样：刷新成功但签到失败（缺设备号）、
  OpenCode 显示 UUID（缺 profile）、倍率不对（缺模型信息）。

保存清单：
  token.json            请求头（含完整设备指纹）+ 过期时间 + user_id
  cloudide.json         客户端原始凭据（refreshToken 等，续期依赖）
  device_key.json       设备私钥对（续期签名依赖）
  device_identity.json  aha 设备号 + install_id
  device_fp.json        设备指纹（cpu/os/brand/machine_id）
  renew_policy.json     该账号的随机续期阈值
  accounts.json         profile（手机号/昵称）、user_id、device_id、exp
  model_info.json       客户端真实模型信息（倍率/上下文/推理档位）
  conversations.json    会话映射（续接上下文用，按会话惰性写入）
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import trae_api as API   # noqa: E402


# 每项：文件名 -> 说明。缺了就记进 missing，方便排查。
REQUIRED = {
    "token.json": "请求头 + 过期时间",
    "cloudide.json": "客户端原始凭据（含 refreshToken）",
    "device_key.json": "设备私钥对（续期签名）",
    "device_identity.json": "aha 设备身份",
    "device_fp.json": "设备指纹",
    "renew_policy.json": "续期阈值",
}

# token.json 里必不可少的请求头
REQUIRED_HEADERS = (
    "Authorization", "x-device-id", "x-device-brand",
    "x-device-type", "x-device-cpu", "x-os-version",
)


def audit(name: str) -> dict:
    """检查该账号的数据完整度。返回 {ok, missing, headers_missing, ...}"""
    d = API.account_dir(name)
    missing = [f for f in REQUIRED if not (d / f).exists()]
    headers_missing = []
    header_count = 0
    try:
        h = API.load_auth(name).get("headers") or {}
        header_count = len(h)
        low = {k.lower(): v for k, v in h.items()}
        for k in REQUIRED_HEADERS:
            if not low.get(k.lower()):
                headers_missing.append(k)
    except Exception:
        headers_missing = list(REQUIRED_HEADERS)
    return {
        "name": name,
        "ok": not missing and not headers_missing,
        "missing_files": missing,
        "headers_missing": headers_missing,
        "header_count": header_count,
        "profile_ok": bool((API.entry(name).get("profile") or {}).get("mobile")),
        "user_id": API.entry(name).get("user_id") or "",
        "device_id": API.entry(name).get("device_id") or "",
        "days_left": round(API.days_left(name), 2),
    }


def save_all(name: str, refresh: bool = True) -> dict:
    """刷新账号凭据，并把所有必需数据一次写全。

    refresh=True 时先真正续期（拿新 token），否则只做数据补全。
    返回明细，调用方可以直接显示给用户。
    """
    out = {"name": name, "at": time.strftime("%Y-%m-%d %H:%M:%S")}

    # 1) 设备指纹（本地读取，毫秒级）
    fp = {}
    try:
        import trae_device as DEV
        fp = DEV.fingerprint(name) or {}
        out["fp"] = len(fp)
        if fp:
            (API.account_dir(name) / "device_fp.json").write_text(
                json.dumps(fp, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:
        out["fp_error"] = str(exc)[:100]

    # 2) 续期（拿新 token；失败也继续，后面的补全仍然有价值）
    if refresh:
        try:
            import trae_refresh as R
            r = R.refresh(name, prefer="node", allow_client=False)
            out["via"] = r.get("via")
            out["exp"] = r.get("exp")
        except Exception as exc:
            out["refresh_error"] = str(exc)[:120]

    # 3) 规范化并补齐请求头（设备类头强制补全）
    try:
        cur = API.load_auth(name)
        doc = API.save_auth(name, cur.get("headers") or {},
                            {"user_id": cur.get("user_id") or "",
                             "exp": cur.get("exp")})
        out["headers"] = len(doc.get("headers") or {})
    except Exception as exc:
        out["headers_error"] = str(exc)[:100]

    # 4) 账号资料（OpenCode 显示名依赖手机号）
    try:
        import trae_names as N
        pr = N.sync_profile(name) or {}
        out["profile"] = bool(pr.get("ok"))
    except Exception as exc:
        out["profile_error"] = str(exc)[:100]

    # 5) 续期策略（随机阈值，10~14 天）
    try:
        import trae_refresh as R
        out["threshold"] = R.renew_threshold(name)
    except Exception:
        pass

    # 5.5) 连签归零：刷新凭据 = 这个号重新登记，T 从 0 开始
    try:
        import trae_streak as SK
        out["streak"] = SK.reset(name).get("streak")
    except Exception as exc:
        out["streak_error"] = str(exc)[:100]

    # 6) 客户端真实模型信息（倍率/上下文/档位）
    try:
        import trae_modelinfo as MI
        mi = MI.save(str(API.entry(name).get("user_id") or ""))
        out["models"] = len(mi)
    except Exception as exc:
        out["models_error"] = str(exc)[:100]

    # 7) 复查一遍，把还缺的明确列出来
    out["audit"] = audit(name)
    out["ok"] = bool(out["audit"]["ok"])
    return out


if __name__ == "__main__":
    who = sys.argv[1] if len(sys.argv) > 1 else ""
    names = [who] if who else API.account_names()
    for n in names:
        r = save_all(n)
        print(json.dumps(r, ensure_ascii=False, indent=1))
