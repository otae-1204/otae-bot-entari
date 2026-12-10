"""AKEGF v1.2 导入验签：查公钥目录，本地验 PS256（标准「导出提供方与 RSA 签名」「导入档案的信任状态」）。

目录响应禁止缓存，每次导入都查；撤销、未登记、目录不可用、签名不符分别报告，均不视为已验证。
"""

from __future__ import annotations

import binascii
from typing import Any
from urllib.parse import quote

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from loguru import logger

from otae_bot.infrastructure.http.client import DEFAULT_USER_AGENT
from otae_bot.infrastructure.http.tls import ashared_ssl_context

from . import signing

DIRECTORY = "https://verify.akedata.wiki/v1/providers/{provider}/keys/{kid}.json"
EXAMPLE_PROVIDER = "akegf-example"  # 标准规定只能用于测试


class VerificationError(Exception):
    """验签不通过；``str(exc)`` 是给用户看的原因与处理办法。"""


async def verify_document(doc: dict[str, Any], *, client: httpx.AsyncClient | None = None) -> str:
    """通过时返回提供方 ID；不通过抛 ``VerificationError``。"""
    info = doc.get("info") or {}
    provider = str(info.get("export_provider") or "")
    kid, _, signature = str(info.get("rsa_signature") or "").partition(".")
    if not provider or not kid or not signature:
        raise VerificationError("文件缺少签名信息，无法确认来源。请用导出工具重新导出 v1.2 文件。")
    if provider == EXAMPLE_PROVIDER:
        raise VerificationError("这是 AKEGF 官方示例文件，只能用于测试，不能导入。")
    entry = await _directory_entry(provider, kid, client)
    if entry.get("status") == "revoked":
        raise VerificationError(f"导出工具「{provider}」的签名公钥已被撤销，这份文件不再可信。请用该工具重新导出。")
    if (
        entry.get("provider") != provider or entry.get("kid") != kid
        or entry.get("alg") != "PS256" or entry.get("status") != "active"
    ):
        raise VerificationError("签名公钥目录返回的信息与文件不符，无法确认来源。")
    public_key = _public_key(str(entry.get("public_key") or ""))
    if public_key is None or signing.kid_of(public_key) != kid:
        raise VerificationError("签名公钥目录返回的公钥无效，无法确认来源。")
    if not signing.verify(doc, public_key):
        raise VerificationError("签名与文件内容不符，文件可能在导出后被改动过。请重新导出原文件再导入。")
    return provider


async def _directory_entry(provider: str, kid: str, client: httpx.AsyncClient | None) -> dict[str, Any]:
    url = DIRECTORY.format(provider=quote(provider, safe=""), kid=quote(kid, safe=""))
    response = None
    for attempt in (1, 2):  # 网络类错误重试一次
        try:
            if client is None:
                verify = await ashared_ssl_context(trust_env=False)
                async with httpx.AsyncClient(
                    timeout=10, trust_env=False, verify=verify,
                    headers={"User-Agent": DEFAULT_USER_AGENT},
                ) as owned:
                    response = await owned.get(url)
            else:
                response = await client.get(url)
            break
        except httpx.HTTPError as error:
            logger.warning(f"[endfield-akegf] key directory attempt={attempt} {url}: {type(error).__name__}: {error!r}")
            if attempt == 2:
                raise VerificationError("暂时连不上 AKEGF 签名公钥目录，请稍后再试。") from error
    assert response is not None
    if response.status_code != 200:
        logger.warning(f"[endfield-akegf] key directory {url}: HTTP {response.status_code}")
    if response.status_code == 404:
        raise VerificationError(f"导出工具「{provider}」的签名公钥没有在 AKEGF 登记，无法确认来源。")
    if response.status_code != 200:
        raise VerificationError("AKEGF 签名公钥目录暂时不可用，请稍后再试。")
    try:
        entry = response.json()
    except ValueError as error:
        raise VerificationError("AKEGF 签名公钥目录暂时不可用，请稍后再试。") from error
    if not isinstance(entry, dict):
        raise VerificationError("AKEGF 签名公钥目录暂时不可用，请稍后再试。")
    return entry


def _public_key(encoded: str) -> rsa.RSAPublicKey | None:
    try:
        key = serialization.load_der_public_key(signing.unb64u(encoded))
    except (ValueError, TypeError, binascii.Error):
        return None
    return key if isinstance(key, rsa.RSAPublicKey) else None
