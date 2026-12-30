"""Minecraft 服务器 Ping 插件 - Alconna 版本，前缀与跨平台兼容。"""

import asyncio
import base64
import re
from typing import Dict, Optional, Any

from arclet.entari import Event, MessageChain, Session, command
from arclet.entari.command import Match
from arclet.alconna import Alconna, Args, MultiVar
from nepattern import AnyString

from arclet.letoderea import ExitState

from otae_bot.accounts.ready import on_ready
from otae_bot.delivery import Target, subscription_block_reason
from otae_bot.messaging.inbound import event_user_id, get_rest
from otae_bot.infrastructure.rendering.afterglow import RenderError, RenderUnavailable
from otae_bot.messaging.media import png

from otae_bot.config.settings import Config
from plugins.minecraft_plugin.config import minecraft_settings
from plugins.minecraft_plugin.data_source import MinecraftDataManager, BroadcastManager
from plugins.minecraft_plugin.broadcast import init_broadcast, broadcast
from otae_bot.infrastructure.lazy import make_lazy_loader as _make_lazy_loader

_LAZY_IMPORTS = {
    'draw_player_leaderboard': ('plugins.minecraft_plugin.rendering', 'draw_player_leaderboard'),
    'draw_server_list': ('plugins.minecraft_plugin.rendering', 'draw_server_list'),
    'draw_server_players': ('plugins.minecraft_plugin.rendering', 'draw_server_players'),
    'ping': ('plugins.minecraft_plugin.ping', 'ping'),
}
__getattr__, _ensure = _make_lazy_loader(globals(), __package__, _LAZY_IMPORTS)

MC_BROADCAST_INTERVAL = minecraft_settings().broadcast_interval



data_manager = MinecraftDataManager()
broadcast_manager = BroadcastManager(data_manager)

# 广播播报子系统
@on_ready
async def _on_bot_connect():
    await init_broadcast(broadcast_manager)


# helpers

def _get_group_id(event: Event) -> str:
    guild = getattr(event, "guild", None)
    return str(guild.id) if (guild and guild.id) else str(event_user_id(event))


async def _get_group_name(event: Event, group_id: str, bot) -> str:
    """Group name from the event, else asked through ``bot``, the account that got the command."""
    guild = getattr(event, "guild", None)
    guild_name = str(getattr(guild, "name", "") or "").strip() if guild else ""
    if guild_name:
        return guild_name

    try:
        guild_get = getattr(bot, "guild_get", None)
        if callable(guild_get):
            full_guild = await asyncio.wait_for(guild_get(guild_id=str(group_id)), timeout=5)
            full_name = str(getattr(full_guild, "name", "") or "").strip()
            if full_name:
                return full_name
    except ExitState:
        raise
    except Exception:
        pass

    return "本群"


async def _render_ping_result(info: dict) -> bytes:
    _ensure('draw_server_list', 'draw_server_players')
    if info.get("status") == "success":
        return await draw_server_players(info)
    return await draw_server_list([info], "Ping")


async def _send_rendered_card(session: Session, render_coro) -> None:
    try:
        image_bytes = await render_coro
    except RenderUnavailable:
        await session.send("出图服务暂不可用，请稍后再试。")
        return
    except RenderError:
        await session.send("卡片渲染失败，请稍后再试。")
        return
    await session.send(MessageChain([png(image_bytes)]))


def _format_interval(seconds: int | None) -> str:
    if seconds is None:
        return "未设置"
    seconds = int(seconds)
    if seconds % 3600 == 0:
        return f"{seconds // 3600}小时"
    if seconds % 60 == 0:
        return f"{seconds // 60}分钟"
    return f"{seconds}秒"


def _parse_interval_seconds(raw: str) -> int | None:
    text = (raw or "").strip().lower()
    match = re.fullmatch(r"(\d+)\s*(s|m|h|秒|分|分钟|小时)?", text)
    if not match:
        return None
    value = int(match.group(1))
    unit = match.group(2)
    if unit in {None, "m", "分", "分钟"}:
        return value * 60
    if unit in {"s", "秒"}:
        return value
    if unit in {"h", "小时"}:
        return value * 3600
    return None


# 命令定义，用户消息仍使用 entari.yml 中配置的 / 前缀



server_ping = Alconna(["ping", "Ping", "PING", "p", "P"], Args["rest;?", MultiVar(AnyString)])
add_server = Alconna(["addserver", "Addserver", "add_server", "as", "添加服务器"], Args["rest;?", MultiVar(AnyString)])
add_server_nickname = Alconna(["addservernickname", "asnn", "asn", "添加服务器昵称"], Args["rest;?", MultiVar(AnyString)])
remove_server = Alconna(["removeserver", "Removeserver", "remove_server", "rs", "delserver", "del_server", "ds", "删除服务器"], Args["rest;?", MultiVar(AnyString)])
remove_server_nickname = Alconna(["removeservernickname", "rsnn", "rsn", "删除服务器昵称"], Args["rest;?", MultiVar(AnyString)])
update_server_nickname = Alconna(["updateservername", "Updateservername", "update_server_name", "usn", "USN", "update_name", "updatename", "un", "editname", "edit_name", "en", "修改服务器名称"], Args["rest;?", MultiVar(AnyString)])
update_server_address = Alconna(["updateserveraddress", "Updateserveraddress", "update_server_address", "usa", "USA", "updateaddress", "update_address", "ua", "UA", "editaddress", "edit_address", "ea", "修改服务器地址"], Args["rest;?", MultiVar(AnyString)])
ping_list = Alconna(["pinglist", "Pinglist", "ping_list", "pl", "PL", "服务器列表"], Args["rest;?", MultiVar(AnyString)])
add_broadcast = Alconna(["addbroadcast", "Addbroadcast", "add_broadcast", "ab", "添加播报服务器"], Args["rest;?", MultiVar(AnyString)])
remove_broadcast = Alconna(["removebroadcast", "Removebroadcast", "remove_broadcast", "rb", "删除播报服务器"], Args["rest;?", MultiVar(AnyString)])
update_broadcast_address = Alconna(["updatebroadcastaddress", "Updatebroadcastaddress", "update_broadcast_address", "uba", "UBA", "updatebroadcast", "Updatebroadcast", "ub", "UB", "editbroadcastaddress", "edit_broadcast_address", "eba", "修改播报服务器地址"], Args["rest;?", MultiVar(AnyString)])
update_broadcast_name = Alconna(["updatebroadcastname", "Updatebroadcastname", "update_broadcast_name", "ubn", "UBN", "updatebroadcastnickname", "ubnn", "editbroadcastname", "edit_broadcast_name", "ebn", "修改播报服务器名称"], Args["rest;?", MultiVar(AnyString)])
broadcast_list = Alconna(["broadcastlist", "Broadcastlist", "broadcast_list", "bl", "BL", "播报服务器列表"], Args["rest;?", MultiVar(AnyString)])
broadcast_interval = Alconna(["broadcastinterval", "Broadcastinterval", "broadcast_interval", "bi", "BI", "播报间隔"], Args["rest;?", MultiVar(AnyString)])
online_rank = Alconna(["online", "Online", "ol", "在线", "排行榜", "rank"], Args["rest;?", MultiVar(AnyString)])



# 命令处理

# helpers

@command.on(server_ping)
async def handle_ping_command(session: Session, rest: Match[tuple[str, ...]]):
    _ensure('draw_server_list', 'draw_server_players', 'ping')
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args:
        server_list = data_manager.get_group_serverlist(group_id) or []
        if not server_list:
            await session.send("当前群尚未添加任何服务器，可发送 /addserver <名称> <地址> 进行添加。")
            return

        async def _ping_one(s):
            r = await ping(s.get("address"), "java")
            return {"status": r.get("status"), "address": s.get("address"),
                    "data": r.get("data", {}), "name": s.get("name", "未知"),
                    "nickname": s.get("nickname")}

        responses = await asyncio.gather(*[_ping_one(s) for s in server_list])
        if len(responses) == 1:
            # draw_server_players 会处理离线状态
            await _send_rendered_card(session, draw_server_players(responses[0]))
            return

        # 多个服务器全部传入，draw_server_list 会处理离线状态
        group_name = await _get_group_name(event, group_id, session.account)
        await _send_rendered_card(session, draw_server_list(responses, group_name))
        return

    # 优先按已保存的地址、名称或昵称查找
    server = data_manager.get_server_by_identifier(group_id, command_args)

    if server:
        r = await ping(server.get("address"), "java")
        info = {"status": r.get("status"), "address": server.get("address"),
                "data": r.get("data", {}), "name": server.get("name", "未知"),
                "nickname": server.get("nickname")}
        await _send_rendered_card(session, draw_server_players(info))
        return

    # 直接按地址 ping
    r = await ping(command_args, "java")
    info = {"status": r.get("status"), "address": command_args,
            "data": r.get("data", {}), "name": "Unknown Server", "nickname": None}
    await _send_rendered_card(session, _render_ping_result(info))


# ── add_server

@command.on(add_server)
async def handle_add_server_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args or " " not in command_args:
        await session.send("用法：/addserver <服务器昵称> <服务器地址>")
        return

    parts = command_args.split(" ", 1)
    if len(parts) < 2:
        await session.send("用法：/addserver <服务器昵称> <服务器地址>")
        return

    server_name, server_address = parts[0], parts[1]
    result = data_manager.add_group_server(group_id, server_name, server_address)

    if result:
        await session.send(f"服务器添加成功：{server_name}（{server_address}）")
    else:
        await session.send("添加失败：服务器已存在或地址格式有误。")


# add_server_nickname

@command.on(add_server_nickname)
async def handle_add_server_nickname_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args or " " not in command_args:
        await session.send("用法：/addservernickname <服务器名称> <服务器昵称>")
        return

    parts = command_args.split(" ", 1)
    result = data_manager.update_server_nickname(group_id, parts[0], parts[1])
    if result:
        await session.send(f"已成功为服务器 {parts[0]} 设置昵称：{parts[1]}")
    else:
        await session.send("设置昵称失败：未找到对应的服务器名称。")


# remove_server

@command.on(remove_server)
async def handle_remove_server_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args:
        await session.send("用法：/removeserver <服务器名称>")
        return

    result = data_manager.remove_group_server(group_id, command_args)
    if result:
        await session.send(f"已成功删除服务器：{command_args}")
    else:
        await session.send("删除失败：未找到指定的服务器。")


# remove_server_nickname

@command.on(remove_server_nickname)
async def handle_remove_server_nickname_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args:
        await session.send("用法：/removeservernickname <服务器名称>")
        return

    result = data_manager.remove_server_nickname(group_id, command_args)
    if result:
        await session.send(f"已成功清除服务器 {command_args} 的昵称。")
    else:
        await session.send("清除昵称失败：未找到指定的服务器。")


# update_server_nickname

@command.on(update_server_nickname)
async def handle_update_server_nickname_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args or " " not in command_args:
        await session.send("用法：/updateservername <服务器名称> <新名称>")
        return

    parts = command_args.split(" ", 1)
    result = data_manager.update_server_name(group_id, parts[0], parts[1])
    if result:
        await session.send("服务器名称更新成功。")
    else:
        await session.send("更新失败：未找到指定的服务器。")


# update_server_address

@command.on(update_server_address)
async def handle_update_server_address_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args or " " not in command_args:
        await session.send("用法：/updateserveraddress <服务器名称> <新地址>")
        return

    parts = command_args.split(" ", 1)
    success = data_manager.update_server_address(group_id, parts[0], parts[1])
    if success:
        await session.send("服务器地址更新成功。")
    else:
        await session.send("更新失败：未找到指定的服务器。")


# ping_list

@command.on(ping_list)
async def handle_ping_list_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    group_id = _get_group_id(event)
    server_list = data_manager.get_group_serverlist(group_id) or []

    if not server_list:
        await session.send("当前群尚未保存任何服务器。")
        return

    lines = ["本群已保存的服务器列表："]
    for s in server_list:
        name = s.get("name", "未知")
        addr = s.get("address", "未知")
        nicks = s.get("nickname") or []
        nick_str = f" ({'、'.join(nicks)})" if nicks else ""
        lines.append(f"  {name}{nick_str} - {addr}")
    await session.send("\n".join(lines))


# add_broadcast

@command.on(add_broadcast)
async def handle_add_broadcast_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args:
        await session.send("用法：/addbroadcast <服务器名称> [服务器地址]\n（若服务器尚未保存，需同时提供地址）")
        return

    parts = command_args.split(" ")
    server_name = parts[0]
    server_address = " ".join(parts[1:]) if len(parts) > 1 else ""

    reason = await subscription_block_reason(session.account, Target.from_event(session.account, event), shared_group=True)
    if reason:
        await session.send(reason)
        return

    # 先查本地已有服务器
    existing = data_manager.get_server_by_name(group_id, server_name)
    if not existing:
        existing = data_manager.get_server_by_nickname(group_id, server_name)

    if existing:
        await broadcast_manager.add_broadcast_server_by_name(group_id, existing["name"], server_name)
        await session.send(f"已成功将 {existing['name']} 加入播报名单。")
    elif server_address:
        await broadcast_manager.add_broadcast_server_by_address(group_id, server_address, server_name)
        await session.send(f"已成功将 {server_name}（{server_address}）添加到播报名单。")
    else:
        await session.send(f"未在已存列表中找到 {server_name}，请附带地址：/addbroadcast <名称> <地址>")


# remove_broadcast

@command.on(remove_broadcast)
async def handle_remove_broadcast_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args:
        await session.send("用法：/removebroadcast <服务器名称>")
        return

    await broadcast_manager.remove_broadcast_server(group_id, command_args)
    await session.send(f"已成功将 {command_args} 从播报名单中移除。")


# update_broadcast_address

@command.on(update_broadcast_address)
async def handle_update_broadcast_address_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args or " " not in command_args:
        await session.send("用法：/updatebroadcastaddress <服务器名称> <新地址>")
        return

    parts = command_args.split(" ", 1)
    await broadcast_manager.update_broadcast_server_address(group_id, parts[0], parts[1])
    await session.send(f"播报服务器 {parts[0]} 的地址已更新。")


# update_broadcast_name

@command.on(update_broadcast_name)
async def handle_update_broadcast_name_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    if not command_args or " " not in command_args:
        await session.send("用法：/updatebroadcastname <服务器名称> <新播报名称>")
        return

    parts = command_args.split(" ", 1)
    await broadcast_manager.update_broadcast_server_name(group_id, parts[0], parts[1])
    await session.send("播报服务器名称已成功更新。")


# broadcast_list

@command.on(broadcast_list)
async def handle_broadcast_list_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    group_id = _get_group_id(event)
    servers = await broadcast_manager.get_group_broadcast_servers(group_id) or {}

    if not servers:
        await session.send("当前群尚未开启任何服务器的播报。")
        return

    lines = ["本群启用的播报服务器列表："]
    current_interval = data_manager.get_group_broadcast_interval(group_id, MC_BROADCAST_INTERVAL)
    lines.append(f"当前轮询间隔：{_format_interval(current_interval)}")
    for name, info in servers.items():
        addr = info.get("address", "未知") if isinstance(info, dict) else str(info)
        lines.append(f"  {name} - {addr}")
    await session.send("\n".join(lines))


# online 排行榜

@command.on(broadcast_interval)
async def handle_broadcast_interval_command(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    command_args = get_rest(rest).strip()
    group_id = _get_group_id(event)
    current = data_manager.get_group_broadcast_interval(group_id, MC_BROADCAST_INTERVAL)

    if not command_args:
        await session.send(
            f"当前群播报间隔：{_format_interval(current)}\n"
            f"全局预设间隔：{_format_interval(MC_BROADCAST_INTERVAL)}"
        )
        return

    if command_args.lower() in {"reset", "default", "默认", "重置"}:
        data_manager.reset_group_broadcast_interval(group_id)
        await session.send(
            f"已恢复为全局默认播报间隔：{_format_interval(MC_BROADCAST_INTERVAL)}"
        )
        return

    seconds = _parse_interval_seconds(command_args)
    if seconds is None:
        await session.send("无法识别该时间，支持 60s、5m、1h 或纯数字（单位：分钟）。")
        return

    if seconds < 60 or seconds > 24 * 3600:
        await session.send("播报间隔范围须在 60 秒至 24 小时之间。")
        return

    data_manager.set_group_broadcast_interval(group_id, seconds)
    await session.send(f"本群播报间隔已调整为：{_format_interval(seconds)}")


@command.on(online_rank)
async def handle_online_command(session: Session, rest: Match[tuple[str, ...]]):
    _ensure('draw_player_leaderboard', 'ping')
    event = session.event
    """Show historical online-time leaderboard."""
    command_args = get_rest(rest)
    group_id = _get_group_id(event)

    # 解析 -a 参数
    show_all = False
    if command_args.endswith(" -a"):
        show_all = True
        command_args = command_args[:-3].strip()
    limit = 0 if show_all else 10

    if command_args:
        server = data_manager.get_server_by_identifier(group_id, command_args)
        if not server:
            await session.send(f"未查询到服务器：{command_args}")
            return
        top_players = data_manager.get_top_players(group_id, server["address"], limit=limit)
        total_count = len(data_manager.get_server_player_gametimes(group_id, server["address"]))
        server_name = server["name"]
        addr = server["address"]
        # 尝试 ping 获取 favicon/version，离线也不影响历史排行榜
        try:
            r = await ping(addr, "java")
            _rdata = r.get("data", {})
            if not isinstance(_rdata, dict):
                _rdata = {}
            favicon = _rdata.get("favicon")
            version = _rdata.get("game_version", "")
            max_players = _rdata.get("max_players", 0)
        except Exception:
            favicon, version, max_players = None, "", 0
    else:
        top_players = data_manager.get_top_players_all_servers(group_id, limit=limit)
        total_count = len(data_manager.get_all_servers_player_gametimes(group_id))
        guild = getattr(event, 'guild', None)
        server_name = "全部服务器"
        addr = ""
        version = ""
        max_players = 0
        favicon = None
        if guild:
            try:
                bot = session.account  # The account that got the command is in this group.
                full_guild = await asyncio.wait_for(bot.guild_get(guild_id=str(guild.id)), timeout=5)
                server_name = full_guild.name or server_name
                avatar_url = full_guild.avatar
                if avatar_url:
                    data = await bot.download(avatar_url)
                    favicon = base64.b64encode(data).decode()
            except ExitState:
                raise
            except Exception:
                server_name = guild.name or server_name
        if len(server_name) > 20:
            server_name = server_name[:19] + "..."

    if not top_players:
        await session.send("暂无玩家时长记录。\n（数据将在玩家断开连接离开服务器时自动统计）")
        return

    player_names = [p["player_id"] for p in top_players]
    playtimes = {p["player_id"]: p["formatted_time"] for p in top_players}

    server_info = {
        "name": server_name,
        "address": addr,
        "status": "success",
        "data": {
            "players": player_names,
            "playtimes": playtimes,
            "online_players": total_count,
            "max_players": max_players,
            "favicon": favicon,
            "game_version": version,
            "latency": 0,
        },
    }

    await _send_rendered_card(session, draw_player_leaderboard(server_info))
