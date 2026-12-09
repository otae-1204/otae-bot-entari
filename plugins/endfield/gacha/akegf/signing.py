"""AKEGF vx.2 档案的 RSA-PSS 签名与验签（标准「导出提供方与 RSA 签名」一节）。

签名内容：去掉 ``info.rsa_signature`` 的整份档案做 RFC 8785 JCS，前缀 ``AKEGF-RSA-PSS-v1\\n``，
PS256（MGF1-SHA-256，盐 32 字节）。``kid`` 是 DER SubjectPublicKeyInfo 的 SHA-256，无填充 Base64url。
AKEGF 字段只有字符串、整数、布尔，JCS 这里不处理浮点数。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

PREFIX = b"AKEGF-RSA-PSS-v1\n"
ALLOWED_KEY_SIZES = frozenset({2048, 3072, 4096})
_PSS = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32)


class SigningKeyError(ValueError):
    """签名私钥缺失、格式不对或位数不符合标准。"""


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def jcs(value: Any) -> str:
    """RFC 8785 规范化（不含浮点数）。"""
    if isinstance(value, dict):
        items = sorted(value.items(), key=lambda item: item[0].encode("utf-16-be"))
        return "{" + ",".join(_string(key) + ":" + jcs(item) for key, item in items) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(jcs(item) for item in value) + "]"
    if isinstance(value, str):
        return _string(value)
    if value is None or isinstance(value, (bool, int)):
        return json.dumps(value)
    raise ValueError(f"AKEGF 签名不支持 {type(value).__name__} 类型的值")


def _string(text: str) -> str:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:  # 孤立代理项
        raise ValueError("字符串含孤立代理项") from error
    return json.dumps(text, ensure_ascii=False)


def signing_message(doc: dict[str, Any]) -> bytes:
    body = dict(doc)
    info = dict(body["info"])
    info.pop("rsa_signature", None)
    body["info"] = info
    return PREFIX + jcs(body).encode("utf-8")


def kid_of(public_key: rsa.RSAPublicKey) -> str:
    der = public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return b64u(hashlib.sha256(der).digest())


def load_private_key(text: str) -> rsa.RSAPrivateKey:
    """读 PEM 文本，或 DER 的 Base64（便于放进单行的 ``.env``）。"""
    raw = text.strip().replace("\\n", "\n")
    if not raw:
        raise SigningKeyError("未配置签名私钥")
    try:
        if "-----BEGIN" in raw:
            key = serialization.load_pem_private_key(raw.encode("ascii"), password=None)
        else:
            key = serialization.load_der_private_key(base64.b64decode("".join(raw.split()), validate=True), password=None)
    except (ValueError, TypeError, binascii.Error) as error:
        raise SigningKeyError(f"签名私钥无法解析：{type(error).__name__}") from error
    if not isinstance(key, rsa.RSAPrivateKey):
        raise SigningKeyError("签名私钥不是 RSA 密钥")
    if key.key_size not in ALLOWED_KEY_SIZES:
        raise SigningKeyError(f"签名私钥为 {key.key_size} 位，标准只接受 2048、3072、4096 位")
    return key


def sign(doc: dict[str, Any], private_key: rsa.RSAPrivateKey, *, provider: str, version: str) -> dict[str, Any]:
    """返回签好的新档案：``info`` 写入 ``version``、``export_provider`` 与 ``rsa_signature``。"""
    signed = dict(doc)
    info = {key: value for key, value in doc["info"].items() if key != "rsa_signature"}
    info.update(version=version, export_provider=provider)
    signed["info"] = info
    signature = private_key.sign(signing_message(signed), _PSS, hashes.SHA256())
    signed["info"] = {**info, "rsa_signature": f"{kid_of(private_key.public_key())}.{b64u(signature)}"}
    return signed


def verify(doc: dict[str, Any], public_key: rsa.RSAPublicKey) -> bool:
    """本地验签：``kid`` 与公钥指纹一致且签名匹配时为真。公钥目录的查询与状态判断由调用方负责。"""
    kid, _, signature = str(doc.get("info", {}).get("rsa_signature") or "").partition(".")
    if not signature or kid != kid_of(public_key):
        return False
    try:
        public_key.verify(unb64u(signature), signing_message(doc), _PSS, hashes.SHA256())
    except (InvalidSignature, ValueError, binascii.Error):
        return False
    return True
