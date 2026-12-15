"""Private account linking commands."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from arclet.alconna import Alconna, Args, Arparma, MultiVar
from arclet.entari import MessageChain, Session, Text, command
from arclet.entari.command import Match
from arclet.letoderea import ExitState
from loguru import logger
from nepattern import AnyString
from satori import ChannelType

from otae_bot import identity
from otae_bot.command_usage import describe_command
from otae_bot.messaging.inbound import event_user_id, get_rest
from otae_bot.messaging.prompts import prompt
from otae_bot.pipeline.message_log import sensitive_input

from .store import Identity, IdentityKey, Link, LinkError

ALIASES = ["账号关联", "关联账号", "link"]
HELP = """私聊关联账号
/账号关联 —— 生成一次性口令，5 分钟内有效
/账号关联 <口令> —— 在另一端核对账号并确认合并
/账号关联 状态 —— 查看主账号、关联账号和绑定摘要
/账号关联 解除 [序号] —— 主账号按编号解除，副账号直接解除自身
解除后，已合并的数据保留在主账号。管理员权限各自独立。"""
_CONFIRM_WORDS = frozenset({"确认", "确定"})
_confirming: set[IdentityKey] = set()
_installed = False


def _masked(link: Link) -> str:
    external_id = link.key.external_id
    suffix = external_id[-4:] if len(external_id) > 4 else ""
    return f"{link.label} ****{suffix}"


def _summary(snapshot: Identity) -> str:
    return "、".join(snapshot.summaries) or "暂无绑定"


def _status(snapshot: Identity, key: IdentityKey) -> str:
    current = "（当前账号）" if snapshot.primary.key == key else ""
    lines = [f"主账号　{_masked(snapshot.primary)}{current}", _summary(snapshot)]
    for index, item in enumerate(snapshot.aliases, 1):
        current = "（当前账号）" if item.key == key else ""
        date = datetime.fromtimestamp(item.created_at).strftime("%Y-%m-%d %H:%M")
        lines.append(f"{index}. {_masked(item)}{current}　{date} 关联")
    if not snapshot.aliases:
        lines.append("尚未关联其他账号。")
    return "\n".join(lines)


async def _manage(session: Session, current: Link, args: list[str]) -> str:
    if not args:
        code = await asyncio.to_thread(identity.store.generate, current)
        return (
            f"已生成一次性关联口令（5 分钟内有效，仅可使用一次）：\n{code}\n\n"
            f"请使用另一端机器人私聊发送：/账号关联 {code}\n请勿在群聊中转发此口令。"
        )
    if args == ["帮助"]:
        return HELP
    if args == ["状态"]:
        snapshot = await asyncio.to_thread(identity.store.status, current)
        return _status(snapshot, current.key)
    if args[0] == "解除":
        if len(args) > 2 or (len(args) == 2 and (not args[1].isdecimal() or len(args[1]) > 9)):
            return "用法：/账号关联 解除 [序号]"
        number = int(args[1]) if len(args) == 2 else None
        if number is None:
            snapshot = await asyncio.to_thread(identity.store.status, current)
            if current.key == snapshot.primary.key:
                return _status(snapshot, current.key) + "\n用法：/账号关联 解除 <序号>"
        removed = await asyncio.to_thread(identity.store.unlink, current, number)
        return f"已解除 {_masked(removed)} 的关联。已合并的数据保留在主账号。"
    if len(args) != 1:
        return HELP
    if current.key in _confirming:
        return "请先回复「确认」或「取消」，结束当前关联操作。"
    _confirming.add(current.key)
    try:
        plan = await asyncio.to_thread(identity.store.preview, current, args[0])
        target, source = plan.target, plan.source
        message = (
            f"主账号　{_masked(target.primary)}\n{_summary(target)}\n"
            f"副账号　{_masked(source.primary)}\n{_summary(source)}\n\n"
            "副账号及其已关联账号将并入主账号。重复角色保留主账号记录，解除关联后数据仍在主账号。\n"
            "请回复「确认」完成关联，回复「取消」放弃。"
        )
        answer = await prompt(session, message, timeout=max(1, min(120, plan.expires_at - int(time.time()))))
        if answer is None or answer.extract_plain_text().strip() not in _CONFIRM_WORDS:
            return "已取消本次关联。"
        await asyncio.to_thread(identity.store.confirm, plan)
        return f"已关联到 {_masked(target.primary)}。发送「/账号关联 状态」查看绑定。"
    finally:
        _confirming.discard(current.key)


async def handle_identity(session: Session, rest: Match[tuple[str, ...]], result: Arparma):
    if result.header_result == "link" and session.event.quote and not rest.available:
        return  # Quoted /link is the HYW source lookup.
    if session.channel.type != ChannelType.DIRECT:
        await session.send("账号关联涉及绑定数据，请私聊机器人使用「/账号关联」。")
        return
    user_id = event_user_id(session.event)
    if not user_id:
        return
    with sensitive_input(user_id):
        try:
            reply = await _manage(session, identity.current_link(session.account, user_id), get_rest(rest).split())
        except (ExitState, asyncio.CancelledError):
            raise
        except LinkError as exc:
            reply = str(exc)
        except Exception as exc:
            logger.warning("[identity] account linking failed: {}", type(exc).__name__)
            reply = "账号关联暂时无法完成，请稍后重试。"
        await session.send(MessageChain([Text(reply)]))


def install_identity_commands() -> None:
    global _installed
    if _installed:
        return
    describe_command(ALIASES, display="/账号关联", subcommands={word: word for word in ("状态", "解除", "帮助")})
    command.on(Alconna(ALIASES, Args["rest;?", MultiVar(AnyString)]))(handle_identity)
    _installed = True
