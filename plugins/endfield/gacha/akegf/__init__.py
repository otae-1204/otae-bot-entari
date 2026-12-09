"""AKEGF（终末地抽卡记录交换格式）导出，标准见 https://www.akedata.wiki/?plugin=akegf 。

方案与签名说明：``docs/features/endfield_gacha_akegf_plan.md``。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from functools import lru_cache
from typing import Any

from cryptography.hazmat.primitives.asymmetric import rsa

from . import signing, v1
from .signing import SigningKeyError
from .v1 import RoleExport

APP = "otae-bot"
PROVIDER = "otae-bot"  # AKEGF 公钥目录登记的提供方 ID
HOMEPAGE = "https://www.akedata.wiki/?plugin=akegf"


@lru_cache(maxsize=2)
def _signing_key(text: str) -> rsa.RSAPrivateKey:
    return signing.load_private_key(text)


def export_document(
    exports: Iterable[RoleExport], *, signing_key: str, app_version: str, timestamp_ms: int,
) -> dict[str, Any]:
    """配置了私钥时签成 v1.2，否则为 v1.1。私钥配置有误时抛 ``SigningKeyError``，不静默降级。"""
    doc = v1.build(exports, app=APP, app_version=app_version, timestamp_ms=timestamp_ms)
    if not signing_key.strip():
        return doc
    return signing.sign(doc, _signing_key(signing_key), provider=PROVIDER, version=v1.SIGNED)


def dumps(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


__all__ = ["APP", "HOMEPAGE", "PROVIDER", "RoleExport", "SigningKeyError", "dumps", "export_document"]
