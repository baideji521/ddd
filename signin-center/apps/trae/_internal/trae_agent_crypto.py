# -*- coding: utf-8 -*-
"""TRAE agent 请求体加密（AES-256-GCM）。

算法来源：TRAE 客户端 resources/app/extensions/ai-completion/resource/
         aiserver/server.js，公开实现见 ruoxhub/magpie-traecode lib/crypto.mjs。

    BASE_KEY = 32 字节常量
    salt8    = random(8)              → 请求头 x-request-pin（hex）
    nonce    = random(12)
    requestedAt = unix_seconds 字符串 → 请求头 x-requested-at
    key      = BASE_KEY 前 8 字节 ^= salt8
    aad      = ascii(requestedAt)
    ct||tag  = AES-256-GCM(key, nonce, plaintext, aad)
    body     = base64_std(nonce || ct || tag)

上游换密钥时，用环境变量 TRAE_BASE_KEY 覆盖即可，不用改代码。
"""
from __future__ import annotations

import base64
import os
import secrets
import time

DEFAULT_BASE_KEY_HEX = (
    "<REDACTED>")

KEY_LEN = 32
SALT_LEN = 8
NONCE_LEN = 12
TAG_LEN = 16


def base_key(hex_str: str | None = None) -> bytes:
    src = (hex_str or os.environ.get("TRAE_BASE_KEY") or "").strip() \
        or DEFAULT_BASE_KEY_HEX
    try:
        key = bytes.fromhex(src)
    except ValueError as exc:
        raise ValueError("BASE_KEY 必须是 hex：%s" % exc) from exc
    if len(key) != KEY_LEN:
        raise ValueError("BASE_KEY 必须是 %d 字节（当前 %d）" % (KEY_LEN, len(key)))
    return key


def derive_key(key: bytes, salt: bytes) -> bytes:
    """BASE_KEY 前 8 字节与 salt8 异或，得到本次请求密钥。"""
    if len(key) != KEY_LEN:
        raise ValueError("invalid base key length: %d" % len(key))
    if len(salt) != SALT_LEN:
        raise ValueError("invalid salt length: %d" % len(salt))
    k = bytearray(key)
    for i in range(SALT_LEN):
        k[i] ^= salt[i]
    return bytes(k)


def encrypt_body(plaintext: bytes, key: bytes | None = None,
                 at: int | str | None = None) -> tuple[str, str, str]:
    """加密请求体。

    返回 (body_base64, request_pin_hex, requested_at)。
    后两个必须作为 x-request-pin / x-requested-at 一起发给上游。
    """
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = key if key is not None else base_key()
    salt = secrets.token_bytes(SALT_LEN)
    nonce = secrets.token_bytes(NONCE_LEN)
    requested_at = str(at if at is not None else int(time.time()))

    ct = AESGCM(derive_key(key, salt)).encrypt(
        nonce, bytes(plaintext), requested_at.encode("utf-8"))
    body = base64.b64encode(nonce + ct).decode("ascii")
    return body, salt.hex(), requested_at


def decrypt_body(body_base64: str, request_pin_hex: str, requested_at,
                 key: bytes | None = None) -> bytes:
    """解密上游密文（当前对话响应不加密，留作兜底）。"""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = key if key is not None else base_key()
    blob = base64.b64decode(str(body_base64), validate=False)
    if len(blob) < NONCE_LEN + TAG_LEN:
        raise ValueError("encrypted blob too short")
    salt = bytes.fromhex(str(request_pin_hex))
    return AESGCM(derive_key(key, salt)).decrypt(
        blob[:NONCE_LEN], blob[NONCE_LEN:], str(requested_at).encode("utf-8"))


if __name__ == "__main__":
    demo = encrypt_body(b'{"hello":"world"}')
    print("body_len=%d pin=%s at=%s" % (len(demo[0]), demo[1], demo[2]))
    back = decrypt_body(*demo)
    print("往返:", back)
