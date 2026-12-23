# -*- coding: utf-8 -*-
"""TRAE 本地加密存储的解密器（复刻 byteCrypto.js）。

算法（逆向自 main.js byteCrypto 模块）：
    加密 stt(t):
      随机 r[32]
      h1 = SHA512(r)                              # 64
      salt = Nme[0:64] XOR Lme[0:64]              # 64
      h2 = SHA512(h1 + salt)                      # 64
      aesKey = h2[0:16]; iv = h2[16:32]
      body = SHA512(t)[0:64] + t                  # 64 + len
      head = [116,99,5,16,0,0] + r                # 6 + 32
      out  = head + AES128CBC_encrypt(body, aesKey, iv)
    存储 = base64(out)

    解密 ett(t):
      key = t[6:38]; 密文 = t[38:]
      aesKey/iv 同派生
      body = AES128CBC_decrypt(密文)
      校验 SHA512(body[64:])[0:64] == body[0:64]
      返回 body[64:]

    qb(b64) = utf8(ett(base64decode(b64)))
    Nm(text) = base64(stt(utf8(text)))
"""
from __future__ import annotations

import base64
import hashlib

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

Nme = bytes([82, 9, 106, 213, 48, 54, 165, 56, 191, 64, 163, 158, 129, 243, 215, 251,
             124, 227, 57, 130, 155, 47, 255, 135, 52, 142, 67, 68, 196, 222, 233, 203,
             84, 123, 148, 50, 166, 194, 35, 61, 238, 76, 149, 11, 66, 250, 195, 78,
             8, 46, 161, 102, 40, 217, 36, 178, 118, 91, 162, 73, 109, 139, 209, 37])
Lme = bytes([31, 221, 168, 51, 136, 7, 199, 49, 177, 18, 16, 89, 39, 128, 236, 95,
             96, 81, 127, 169, 25, 181, 74, 13, 45, 229, 122, 159, 147, 201, 156, 239,
             160, 224, 59, 77, 174, 42, 245, 176, 200, 235, 187, 60, 131, 83, 153, 97,
             23, 43, 4, 126, 186, 119, 214, 38, 225, 105, 20, 99, 85, 33, 12, 125])

HEAD = bytes([116, 99, 5, 16, 0, 0])   # IU AU DU PU RU xU
VB = 32        # 随机 key 长度
AP = 64        # 校验长度
TU = 64        # salt 长度
OV = 6         # 头部长度
KEYLEN = 16    # AES128


def _sha512(b: bytes) -> bytes:
    return hashlib.sha512(b).digest()


def _salt() -> bytes:
    return bytes(a ^ b for a, b in zip(Nme, Lme))


def _derive(key32: bytes) -> tuple[bytes, bytes]:
    h1 = _sha512(key32)
    h2 = _sha512(h1 + _salt()[:TU])
    return h2[:KEYLEN], h2[KEYLEN:KEYLEN * 2]


def _aes_cbc(data: bytes, key: bytes, iv: bytes, encrypt: bool) -> bytes:
    c = Cipher(algorithms.AES(key), modes.CBC(iv))
    if encrypt:
        # PKCS7
        pad = 16 - len(data) % 16
        data = data + bytes([pad] * pad)
        e = c.encryptor()
        return e.update(data) + e.finalize()
    d = c.decryptor()
    out = d.update(data) + d.finalize()
    if out and 1 <= out[-1] <= 16:
        out = out[:-out[-1]]
    return out


def decrypt_raw(t: bytes) -> bytes:
    """ett：输入解码后的字节串，返回明文 bytes（校验失败返回 b""）。"""
    if len(t) < OV + VB:
        return b""
    if t[0] != HEAD[0] or t[1] != HEAD[1]:
        return b""
    if t[2:6] != HEAD[2:6]:
        return b""
    key32 = t[OV:OV + VB]
    if len(key32) != VB:
        return b""
    aes_key, iv = _derive(key32)
    body = _aes_cbc(t[VB + OV:], aes_key, iv, encrypt=False)
    if not body or len(body) <= AP:
        return b""
    chk, payload = body[:AP], body[AP:]
    if _sha512(payload)[:AP] != chk:
        return b""
    return payload


def decrypt_text(b64: str) -> str:
    """qb：base64 字符串 → 明文 str。"""
    try:
        raw = base64.b64decode(b64)
    except Exception:
        return ""
    return decrypt_raw(raw).decode("utf-8", "replace")


def encrypt_text(text: str) -> str:
    """Nm：str → base64 字符串（用于验证解密器正确性）。"""
    import os
    payload = text.encode("utf-8")
    r = os.urandom(VB)
    aes_key, iv = _derive(r)
    body = _sha512(payload)[:AP] + payload
    ct = _aes_cbc(body, aes_key, iv, encrypt=True)
    return base64.b64encode(HEAD + r + ct).decode()


if __name__ == "__main__":
    # 自测：加密再解密
    for s in ["hello", "私钥测试", '{"a":1,"b":"中文"}']:
        e = encrypt_text(s)
        d = decrypt_text(e)
        print("%-22s -> %s  %s" % (s, "OK" if d == s else "FAIL(%r)" % d, e[:30]))