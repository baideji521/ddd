# -*- coding: utf-8 -*-
"""查询账号真实积分余额（账户资源汇总），输出一行 JSON。

只读取 signin.py 已绑定的凭据快照并调用只读接口，不修改任何账号配置。
用法：python balance.py <账号名>
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import signin  # noqa: E402


def query(name):
    try:
        entry = signin.find_account(name)
        session = signin.load_session_retry(signin.credential_path(entry))
        signin._validate_session(session)
        session = signin.resolve_session(session)
        headers = dict(signin.build_headers(session))
        headers["Accept-Language"] = "zh"
        endpoint = ((session.get("auth") or {}).get("endpoint") or
                    signin.DEFAULT_ENDPOINT).rstrip("/")
        code, body = signin.post(
            endpoint + "/billing/meter/get-user-resource-summary",
            headers, {}, retry=True,
        )
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict) or code != 200:
            if isinstance(body, dict) and body.get("error"):
                # 直连失败时把原始异常带出来：TLS 证书 / DNS / 连接被拒 一眼可辨
                msg = "网络不可达（%s）" % str(body["error"])[:60]
            else:
                msg = (body.get("msg") if isinstance(body, dict) else "") or "HTTP %s" % code
            return {"result": "ERROR", "report": "余额查询失败：%s" % msg}
        return {
            "result": "BALANCE",
            "total_credits": data.get("TotalCredits", "0"),
            "plan": data.get("SubscriptionPackageName", ""),
            "is_paid": bool(data.get("IsPaidUser")),
        }
    except Exception as exc:
        return {"result": "ERROR", "report": "%s: %s" % (type(exc).__name__, exc)}


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    print(json.dumps(query(name)))
