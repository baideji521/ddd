# -*- coding: utf-8 -*-
"""图片资源上传（对齐原生客户端的 ImageX/TOS 链路）。

抓包实录（21:43:58 / 21:44:01）：
  1) POST /api/ide/v1/get_resource_upload_url
     body {"targets":["<ms>_<rand6>_<ext>_<w>x<h>"],"biz_type":"image"}
     resp {"session_key":"<base64 JWT>"}
     JWT 载荷里有 storeInfos=[{StoreUri, Auth, UploadID, BatchID}]、
     uploadHost="tos-d-lf.bytedancevod.com"、uri="tos-cn-i-xxx/cn/<uid>/image/<name>"
  2) PUT https://<uploadHost>/<StoreUri>，头 Authorization: <Auth>（volc TOS 协议）
  3) POST /api/ide/v1/commit_resource_upload_result
     body {"session_key":..., "success_oids":[StoreUri], "biz_type":"image"}
  4) 之后引用 uri（形如 tos-cn-i-xxx/cn/uid/image/xxx_png_160x650），
     放在 tool result 的 images=[{url, detail, size}] 里。

中转要做的就是把 OpenAI 传来的图片走完这四步，拿到 uri。
"""
import base64
import json
import os
import struct
import time
import uuid

import trae_api as API

HOST = "https://api5-normal.mchost.guru"
P_GET = HOST + "/api/ide/v1/get_resource_upload_url"
P_COMMIT = HOST + "/api/ide/v1/commit_resource_upload_result"


def image_size(raw: bytes):
    """只认 PNG / JPEG / GIF，返回 (w, h)；认不出就 (0, 0)。"""
    try:
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", raw[16:24])
            return int(w), int(h)
        if raw[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(raw):
                if raw[i] != 0xFF:
                    i += 1
                    continue
                m = raw[i + 1]
                if m in (0xC0, 0xC1, 0xC2, 0xC3):
                    h, w = struct.unpack(">HH", raw[i + 5:i + 9])
                    return int(w), int(h)
                seg = struct.unpack(">H", raw[i + 2:i + 4])[0]
                i += 2 + seg
        if raw[:6] in (b"GIF87a", b"GIF89a"):
            w, h = struct.unpack("<HH", raw[6:10])
            return int(w), int(h)
    except Exception:
        pass
    return 0, 0


def _jwt_payload(session_key: str) -> dict:
    """session_key 是 base64(JSON)（不是标准 JWT，里面没有点）。"""
    body = session_key.split(".")[1] if session_key.count(".") == 2 else session_key
    body += "=" * (-len(body) % 4)
    raw = base64.urlsafe_b64decode(body).decode("utf-8")
    doc = json.loads(raw)
    infos = doc.get("storeInfoS") or doc.get("storeInfos")
    if isinstance(infos, str):
        doc["storeInfoS"] = json.loads(infos)
    return doc


def upload(account: str, raw: bytes, ext: str = "png"):
    """上传一张图，返回 (uri, w, h)；失败返回 ("", 0, 0)。

    TOS 节点偶尔会在 TLS 阶段直接断连（UNEXPECTED_EOF），换一次
    session_key 重试即可，所以这里带 3 次重试。
    """
    last = None
    for i in range(3):
        try:
            return _upload_once(account, raw, ext)
        except Exception as exc:
            last = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(str(last)[:200])


def _upload_once(account: str, raw: bytes, ext: str = "png"):
    hdr = dict((API.load_auth(account).get("headers") or {}))
    ext = (ext or "png").lower().lstrip(".")
    w, h = image_size(raw)
    name = "%d_%s_%s_%dx%d" % (int(time.time() * 1000),
                               uuid.uuid4().hex[:6], ext, w, h)
    st, txt = API.http_post_json(P_GET, hdr,
                                 {"targets": [name], "biz_type": "image"},
                                 timeout=20)
    if st != 200:
        raise RuntimeError("get_resource_upload_url %s %s" % (st, txt[:120]))
    session_key = (json.loads(txt) or {}).get("session_key") or ""
    info = _jwt_payload(session_key)
    store = (info.get("storeInfoS") or [{}])[0]
    store_uri = store.get("StoreUri") or info.get("uri") or ""
    auth = store.get("Auth") or ""
    host = info.get("uploadHost") or ""
    if not (store_uri and auth and host):
        raise RuntimeError("session_key 结构不认识：%s" % txt[:160])

    import binascii
    import httpx
    url = "https://%s/%s" % (host, store_uri)
    # volc 的 PUT 认 Content-CRC32（十六进制小写）；MD5 / sha256 都会被回
    # 400 MismatchChecksum（实测）。
    crc = binascii.crc32(raw) & 0xFFFFFFFF
    with httpx.Client(timeout=60, trust_env=False, http2=False) as c:
        r = c.put(url, content=raw, headers={
            "Authorization": auth,
            "Content-Type": "image/%s" % ext,
            "Content-CRC32": "%08x" % crc,
        })
    if r.status_code not in (200, 201, 204):
        raise RuntimeError("PUT 失败 %s %s" % (r.status_code, r.text[:120]))

    st2, txt2 = API.http_post_json(P_COMMIT, hdr, {
        "session_key": session_key,
        "success_oids": [store_uri],
        "biz_type": "image",
    }, timeout=20)
    if st2 != 200:
        raise RuntimeError("commit_resource_upload_result %s %s"
                           % (st2, txt2[:120]))
    return store_uri, w, h
