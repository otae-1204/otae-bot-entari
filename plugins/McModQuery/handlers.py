"""Minecraft 模组查询 — Modrinth 官方 API + MCIM 中文摘要/CurseForge + Afterglow 卡片。"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable

from arclet.alconna import Alconna, Args, MultiVar
from arclet.entari import MessageChain, Session, Text, command
from arclet.entari.command import Match
from arclet.letoderea import ExitState
from loguru import logger
from nepattern import AnyString

from otae_bot.infrastructure.rendering.afterglow import RenderError, RenderUnavailable
from otae_bot.messaging import media
from otae_bot.messaging.inbound import get_rest

from otae_bot.infrastructure.lazy import make_lazy_loader as _make_lazy_loader

_LAZY_IMPORTS = {
    'load_alias_index': ('.catalog', 'load_alias_index'),
    'ModQueryError': ('.client', 'ModQueryError'),
    'query_mods': ('.client', 'query_mods'),
    'mcmod_settings': ('.config', 'mcmod_settings'),
    'format_result_text': ('.rendering', 'format_result_text'),
    'render_mod_query_card': ('.rendering', 'render_mod_query_card'),
}
__getattr__, _ensure = _make_lazy_loader(globals(), __package__, _LAZY_IMPORTS)

mod = Alconna(["mod", "模组"], Args["rest;?", MultiVar(AnyString)])

_INT_TOKEN_RE = re.compile(r"^[+-]?\d+$")
USAGE_TEXT = "用法：/mod <模组名> [数量（1–10）]"


def parse_mod_args(
    raw: str,
    *,
    is_exact_name: Callable[[str], bool] | None = None,
) -> tuple[str, int | None]:
    """解析 `/mod <模组名> [数量]`，支持带空格的模组名与末尾可选数量。

    若完整字符串本身精确命中别名（如 ``Applied Energistics 2``），不会误把末尾数字拆成数量。
    """
    text = raw.strip()
    if not text:
        return "", None
    if is_exact_name is not None and is_exact_name(text):
        return text, None
    parts = text.split()
    if len(parts) >= 2 and _INT_TOKEN_RE.match(parts[-1]):
        count = max(1, min(10, int(parts[-1])))
        name = " ".join(parts[:-1]).strip()
        if name:
            return name, count
    return text, None


async def _send_text(session: Session, text: str) -> None:
    await session.send(MessageChain([Text(text)]))


@command.on(mod)
async def handle_mod(session: Session, rest: Match[tuple[str, ...]]):
    _ensure('ModQueryError', 'format_result_text', 'load_alias_index', 'mcmod_settings', 'query_mods', 'render_mod_query_card')
    raw = get_rest(rest)
    if not raw:
        await _send_text(session, USAGE_TEXT)
        return

    cfg = mcmod_settings()
    index = await asyncio.to_thread(load_alias_index, tuple(cfg.alias_files))
    name, explicit_count = parse_mod_args(raw, is_exact_name=lambda s: index.exact_match(s) is not None)
    if not name:
        await _send_text(session, USAGE_TEXT)
        return

    try:
        result = await query_mods(name, explicit_count=explicit_count, settings=cfg)
    except ExitState:
        raise
    except asyncio.CancelledError:
        raise
    except ModQueryError as exc:
        if exc.timeout:
            await _send_text(session, "模组查询请求超时，请稍后再试。")
        else:
            await _send_text(session, "模组查询服务暂时不可用，请稍后重试。")
        return
    except Exception as exc:
        logger.warning(f"[mcmod] 查询异常 ({name})：{exc}")
        await _send_text(session, "模组查询失败，请稍后重试。")
        return

    if result.is_empty:
        await _send_text(session, "未找到相关模组，建议换用英文原名或常见简称重试。")
        return

    try:
        png_bytes = await render_mod_query_card(result)
    except ExitState:
        raise
    except asyncio.CancelledError:
        raise
    except (RenderUnavailable, RenderError) as exc:
        logger.warning(f"[mcmod] 卡片渲染降级为文字 ({name})：{exc}")
        await _send_text(session, format_result_text(result))
        return
    except Exception as exc:
        logger.warning(f"[mcmod] 卡片渲染异常，降级为文字 ({name})：{exc}")
        await _send_text(session, format_result_text(result))
        return

    await session.send(MessageChain([media.png(png_bytes)]))
