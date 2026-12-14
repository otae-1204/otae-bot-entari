"""终末地插件各功能共用的回复与发送辅助（图片、合并转发、分页异常、权限判断）。"""

from __future__ import annotations

import asyncio

from arclet.entari import MessageChain, Text
from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.config.settings import Config
from otae_bot.messaging.forward import send_forward
from otae_bot.messaging.media import png, send_image_pages


_FORWARD_SENDER_NAME = "Endfield"


def _is_endfield_superuser(user_id: str) -> bool:
    configured = Config.SUPERUSERS or ()
    if isinstance(configured, str):
        configured = [configured]
    return str(user_id) in {str(value) for value in configured}


async def _send_forward_pngs(
    session,
    bot,
    pngs: tuple[bytes, ...],
    *,
    sender_name: str = _FORWARD_SENDER_NAME,
    log_tag: str = "endfield-challenge",
) -> str:
    """Send PNG pages as one merged forward; returns the path used (``satori`` / ``images``).

    The standard ``<message forward>`` element is tried first.  If it raises (or
    there is no session), the pages go out as ordinary image messages, one per
    message in the same order; an error from that propagates to the caller.
    """
    uin = str(getattr(bot, "self_id", "") or getattr(bot, "id", "") or "") or None
    images = [png(page) for page in pngs]
    try:
        await send_forward(session, images, name=sender_name, uin=uin)
        return "satori"
    except (ExitState, asyncio.CancelledError):
        raise
    except Exception as exc:
        logger.warning("[{}] forward unavailable, sending {} pages individually: {}", log_tag, len(images), type(exc).__name__)

    await send_image_pages(session, images)
    return "images"


async def _one_page(page) -> tuple[bytes, ...]:
    return (await page,)


class _IncompletePages(Exception):
    def __init__(self, pages: tuple[bytes, ...]):
        self.pages = pages


INTERACTION_REFRESH_NOTE = "注：当前机器人无法获取完整群成员列表，本次仅刷新本群内曾互动过的成员。"


def interaction_note(command: str) -> str:
    return f"注：当前机器人无法获取完整群成员列表，本图仅统计本群内曾互动过的成员；发送「/ef {command} 全局」查看全局统计。"


def no_interaction_roles(command: str, *, refresh_label: str = "") -> str:
    message = "当前机器人无法获取群成员列表，本群暂未找到曾互动且已绑定终末地账号的成员"
    if refresh_label:
        return f"{message}，无法刷新本群{refresh_label}快照。"
    return f"{message}。发送「/ef {command} 全局」查看全局统计。"


async def _finish_png(session, png: bytes) -> None:
    return await _finish_pngs(session, (png,))


async def _finish_pngs(session, pngs: tuple[bytes, ...], *, note: str = "") -> None:
    message = MessageChain([png(page) for page in pngs])
    if note and message:
        message.append(Text(note))
    await session.send(message)
