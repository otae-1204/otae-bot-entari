from mcstatus import JavaServer, BedrockServer
import asyncio
import logging
import re
import time
from dns.exception import DNSException


ANONYMOUS_PLAYER_NAMES = {"anonymous player"}
logger = logging.getLogger(__name__)


def _extract_player_sample(players_data: dict) -> tuple[list[str], bool]:
    """Extract visible player names and detect anonymized sample placeholders."""
    sample = players_data.get("sample") if isinstance(players_data, dict) else None
    if not isinstance(sample, list):
        return [], False

    players: list[str] = []
    seen = set()
    anonymous_count = 0
    for item in sample:
        if isinstance(item, dict):
            name = str(item.get("name", "")).strip()
        else:
            name = str(item or "").strip()
        if not name:
            continue
        if name.casefold() in ANONYMOUS_PLAYER_NAMES:
            anonymous_count += 1
            continue
        if name not in seen:
            players.append(name)
            seen.add(name)

    return players, bool(sample) and anonymous_count > 0 and not players


def _extract_player_uuids(players_data: dict) -> dict[str, str]:
    """{玩家名: sample 里给的 UUID 原文}，同名取第一个；是否正版由取头像时判断。"""
    sample = players_data.get("sample") if isinstance(players_data, dict) else None
    if not isinstance(sample, list):
        return {}
    uuids: dict[str, str] = {}
    for item in sample:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        raw_id = item.get("id")
        if not name or name.casefold() in ANONYMOUS_PLAYER_NAMES or not isinstance(raw_id, str):
            continue
        uuids.setdefault(name, raw_id.strip())
    return uuids


def _lookup_and_status(server_address: str, server_type: str) -> dict:
    """同步执行 mcstatus 查询（在 asyncio.to_thread 中运行）"""
    if server_type == "java":
        server = JavaServer.lookup(server_address)
    elif server_type == "bedrock":
        server = BedrockServer.lookup(server_address)
    else:
        return {"type": "typeError", "data": "服务器类型错误"}
    start_time = time.time()
    status = vars(server.status())["raw"]
    return {"server": server, "status": status, "latency": int((time.time() - start_time) * 1000)}


async def ping(server_address: str, server_type: str = "java") -> dict:
    try:
        raw = await asyncio.to_thread(_lookup_and_status, server_address, server_type)
        if raw.get("type") == "typeError":
            return raw
        status = raw["status"]
        latency = raw["latency"]

        # 判断是否为原版服务器
        vanilla_keys = {"version", "players", "description", "favicon", "enforcesSecureChat", "previewsChat"}
        flag = all(k in vanilla_keys for k in status)

        # 获取服务器图标
        favicon: str | None = status.get("favicon")
        if favicon is not None:
            favicon = re.sub("^data:image/.+;base64,", "", favicon)

        # 获取服务器版本信息
        game_ver = status.get('version', {}).get('name')

        # 获取在线玩家数量
        online_players = status.get('players', {}).get('online')

        # 获取最大玩家数量
        max_players = status.get('players', {}).get('max')

        players, players_hidden = _extract_player_sample(status.get("players", {}))
        players_hidden = players_hidden and bool(online_players)

        # 获取服务器Motd
        motd = status.get('description')
        if isinstance(motd, dict):
            motd = motd.get('text')

        server_info = {
            "game_version": game_ver if game_ver is not None else "未知版本",
            "is_vanilla": flag,
            "online_players": online_players if online_players is not None else 0,
            "max_players": max_players if max_players is not None else 0,
            "motd": motd if motd is not None else "未知格式MOTD",
            "favicon": favicon,
            "server_type": server_type,
            "players": players,
            "player_uuids": _extract_player_uuids(status.get("players", {})),
            "players_hidden": players_hidden,
            "latency": latency,
            "protocol": status.get('version', {}).get('protocol', 0),
        }
        return {"status": "success", "data": server_info}

    except DNSException:
        return {"status": "error", "data": "域名解析失败或请求超时，请核对服务器地址。"}
    except (OSError, ValueError):
        return {"status": "error", "data": "目标服务器尚未启动或地址填写错误。"}
    except Exception:
        logger.exception("Minecraft ping failed unexpectedly for %s", server_address)
        return {"status": "error", "data": "查询遇到未知异常，请稍后重试。"}
