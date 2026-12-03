"""正版玩家的皮肤头像：按 UUID 从 mc-heads.net 取 8×8 头像（含帽子层）。

只给正版服（UUID 第 4 版）的玩家取；离线 / 盗版服（第 3 版或缺 UUID）、基岩版经
Floodgate 进来的（第 0 版）、名字不合正版规则的一律不取，卡片沿用本地像素头像。

走共享的素材通道（``fetch_many_resilient``）：内存与磁盘缓存、按主机熔断、整批软截止。
整张卡最多等 ``AVATAR_BUDGET_SECONDS``，没取到的照常回退本地头像；没下完的在后台续传，
下次查询就是热的。
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping

from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.infrastructure.http.client import fetch_many_resilient

AVATAR_NAMESPACE = "minecraft-avatars"
HEAD_URL = "https://mc-heads.net/avatar/{uuid}/8"
# 整卡等头像的上限；冷启动时也只多等这么久。
AVATAR_BUDGET_SECONDS = 1.2
# 单次请求的读超时；软截止到点后续传仍按它算。
AVATAR_READ_TIMEOUT_SECONDS = 5.0
# mc-heads.net 自己给 max-age=21600，磁盘副本按同样的 6 小时算新鲜，过期后带 ETag 重新校验。
AVATAR_TTL_SECONDS = 6 * 3600.0
AVATAR_MAX_BYTES = 64 * 1024
MAX_AVATARS = 120

_PREMIUM_NAME = re.compile(r"[A-Za-z0-9_]{1,16}")


def online_uuid(raw: object) -> str | None:
    """32 位小写十六进制的正版 UUID；不是第 4 版（离线服、Floodgate、全零）时为 None。"""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = uuid.UUID(raw.strip())
    except ValueError:
        return None
    if parsed.variant != uuid.RFC_4122 or parsed.version != 4:
        return None
    return parsed.hex


def avatar_targets(player_uuids: Mapping[str, object] | None) -> dict[str, str]:
    """{玩家名: 头像 URL}，只含值得去取的正版玩家。"""
    targets: dict[str, str] = {}
    for name, raw in (player_uuids or {}).items():
        if len(targets) >= MAX_AVATARS:
            break
        if not isinstance(name, str) or not _PREMIUM_NAME.fullmatch(name):
            continue
        if (hexed := online_uuid(raw)) is not None:
            targets[name] = HEAD_URL.format(uuid=hexed)
    return targets


async def fetch_player_heads(
    player_uuids: Mapping[str, object] | None,
    *,
    budget_seconds: float = AVATAR_BUDGET_SECONDS,
) -> dict[str, bytes]:
    """{玩家名: 头像 PNG 字节}；取不到的玩家不在结果里，任何失败都只是少几张图。"""
    targets = avatar_targets(player_uuids)
    if not targets:
        return {}
    try:
        resources, _failures = await fetch_many_resilient(
            targets.values(),
            namespace=AVATAR_NAMESPACE,
            timeout_seconds=AVATAR_READ_TIMEOUT_SECONDS,
            ttl_seconds=AVATAR_TTL_SECONDS,
            max_bytes=AVATAR_MAX_BYTES,
            attempts=1,
            budget_seconds=budget_seconds,
            log_prefix="[minecraft]",
        )
    except ExitState:
        raise
    except Exception as exc:  # noqa: BLE001 - avatars are optional; the card falls back to pixel heads
        logger.debug(f"[minecraft] avatar batch failed: {type(exc).__name__}")
        return {}
    heads: dict[str, bytes] = {}
    for name, url in targets.items():
        resource = resources.get(url)
        if resource is not None and resource.content:
            heads[name] = resource.content
    return heads
