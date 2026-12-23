# -*- coding: utf-8 -*-
"""真正可靠的凭据续期（不依赖 CDP 抓取时机）。

原理（已实测）：
  把目标账号切到客户端 → 把 expiredAt 改成过去 → 重启客户端
  → 客户端自己用 refreshToken 调 ExchangeToken 成功（日志可见）
  → 新 token 会落盘到 storage.json
  → 直接从 storage.json 解密出 token，写回账号快照

这样完全绕开了「CDP 抓取时机」问题——token 已经在磁盘上了。
"""
from __future__ import annotations

import base64
import json
import time

import trae_api as API
import trae_auth as A
import trae_crypto as CR
import trae_refresh as R
import trae_switch as S


def _exp_of(token: str) -> int:
    try:
        p = token.split(".")[1]
        p += "=" * (-len(p) % 4)
        return int(json.loads(base64.urlsafe_b64decode(p)).get("exp") or 0)
    except Exception:
        return 0


def refresh_account(name: str, timeout: float = 180.0) -> dict:
    old_exp = int(API.entry(name).get("exp") or 0)
    bak = S.backup_current(tag="refresh-" + name)

    try:
        # 1) 把目标账号完整身份写入客户端（不启动）
        S.apply_snapshot(name, restart=False, with_device=True)

        # 2) 把 expiredAt 改成过去，逼客户端刷新
        st_doc = json.loads(R.TRAE_STORAGE.read_text(encoding="utf-8"))
        ck = next((k for k in st_doc if str(k).startswith("iCubeAuthInfo://")
                   and str(k).endswith("cloudide")), None)
        if not ck:
            raise RuntimeError("storage.json 没有 icube.cloudide")
        ci = json.loads(CR.decrypt_text(st_doc[ck]))
        ci["tokenReleaseAt"] = "2020-01-01T00:00:00.000Z"
        ci["expiredAt"] = "2020-01-01T00:00:00.000Z"
        st_doc[ck] = CR.encrypt_text(json.dumps(ci, ensure_ascii=False, separators=(",", ":")))
        S._atomic(R.TRAE_STORAGE, json.dumps(st_doc, ensure_ascii=False, indent=4))

        # 3) 启动客户端，等它自己刷新并落盘
        S.start_client(ports=False)

        deadline = time.time() + timeout
        new_tok, new_exp = "", 0
        while time.time() < deadline:
            time.sleep(3)
            try:
                st = A.state()["cloudide"]
                tok = st.get("token") or ""
                exp = _exp_of(tok)
                if tok and exp > old_exp + 60:
                    new_tok, new_exp = tok, exp
                    break
            except Exception:
                continue

        if not new_tok:
            raise RuntimeError("客户端未在 %ds 内签发新 token" % int(timeout))

        # 4) 写回账号快照（保留完整 userInfo）
        R._apply_token(name, new_tok)
        return {"action": "refreshed", "via": "client-disk", "name": name,
                "exp": new_exp, "old_exp": old_exp,
                "days_left": round(API.days_left(name), 2)}
    finally:
        # 5) 恢复客户端原状态
        try:
            payload = json.loads(bak.read_text(encoding="utf-8"))
            S._atomic(R.TRAE_STORAGE,
                      json.dumps(payload.get("storage") or {}, ensure_ascii=False, indent=4))
            if payload.get("aha"):
                S._write_tiny_device(payload["aha"])
        except Exception:
            pass


if __name__ == "__main__":
    import sys
    who = sys.argv[1] if len(sys.argv) > 1 else (API.load_registry().get("active") or "")
    try:
        print(json.dumps(refresh_account(who), ensure_ascii=False, indent=1))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=1))
