"""公开资源卡无需读取个人账号。"""
from __future__ import annotations

import asyncio

from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import RenderUnavailable
from otae_bot.messaging.media import png, send_image_pages

from ..catalog.commands import ParsedEndfieldCommand
from ..rendering.resources import draw_resource_cards
from .calculator import UnknownVersion
from .service import resource_service


async def handle_resources(session, command: ParsedEndfieldCommand) -> None:
    try:
        if await resource_service.loading_required(permanent=command.query == "常驻"):
            await session.send("首次查询需要核算历次版本奖励，完成后会自动发送卡片。")
        view = await resource_service.query(command.query, command.args, tier=command.resource_tier)
        images = await draw_resource_cards(view, include_periodic=bool(command.args))
    except (ExitState, asyncio.CancelledError):
        raise
    except RenderUnavailable:
        await session.send("出图服务暂时不可用，请稍后再试。")
        return
    except UnknownVersion as exc:
        await session.send(str(exc))
        return
    except Exception:  # noqa: BLE001 - 只在指令边界统一处理上游和渲染错误。
        logger.exception("[endfield] 版本资源卡生成失败")
        await session.send("版本资源暂不可用，请稍后再试。")
        return
    await send_image_pages(session, [png(page) for page in images])


async def handle_budget(session, user_id: str, command: ParsedEndfieldCommand, *, group: bool) -> None:
    from ..account.handlers import fetch_card_detail
    from ..state import account_store, official_client
    from .budget_options import BudgetError, parse_budget
    from .budget_service import BudgetService

    try:
        options = parse_budget(command.args)
        service = BudgetService(resource_service, account_store, official_client, fetch_card_detail)
        if await resource_service.loading_required(budget=True):
            await session.send("首次查询需要核算历次版本奖励，完成后会自动发送卡片。")
        view = await service.query(user_id, options)
        extra = any(flag in options.flags for flag in ("--含额外", "--含信用", "--含月签"))
        images = await draw_resource_cards(view, reveal_uid=not group, include_periodic=extra)
    except BudgetError as exc:
        await session.send(str(exc))
        return
    except RenderUnavailable:
        await session.send("出图服务暂时不可用，请稍后再试。")
        return
    await send_image_pages(session, [png(page) for page in images])
