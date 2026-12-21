"""更新日志的命令面。

职责边界与 ``plugins/radar/handlers.py`` 一致——这里只做四件事：

1. 解析参数（子命令 → 数据查询）；
2. 从 ``otae_bot.infrastructure.changelog.load_changelog()`` 取数据（本地 JSON，无网络）；
3. 调 ``formatters`` / ``presentation``；
4. 发送图片卡片，渲染或图片发送失败时回退到分段文本。

**不做**：不在 import 期读 ``.env``、不发网络请求、不注册定时任务
（``tests/test_architecture.py`` 会在无 ``.env`` 的临时沙箱里 import 本模块）。
"""

from __future__ import annotations

import asyncio

from arclet.alconna import Alconna, Args, MultiVar
from arclet.entari import Session, command
from arclet.entari.command import Match
from arclet.letoderea import ExitState
from loguru import logger
from nepattern import AnyString

from otae_bot.infrastructure.changelog import Changelog, ChangelogDataError, Release, load_changelog
from otae_bot.messaging import media
from otae_bot.messaging.inbound import get_rest

from otae_bot.infrastructure.lazy import make_lazy_loader as _make_lazy_loader

_LAZY_IMPORTS = {
    'formatters': ('.formatters', ''),
    'views': ('.presentation', ''),
    'render_page': ('.rendering', 'render_page'),
}
__getattr__, _ensure = _make_lazy_loader(globals(), __package__, _LAZY_IMPORTS)

#: 单段回复上限（与 radar / hyw 一致）。
CHUNK_SIZE = 2000

#: 目录每页版本数。
PAGE_SIZE = 12

#: 子命令别名 → 内部键。
_SUBCOMMANDS: dict[str, str] = {
    "列表": "list",
    "目录": "list",
    "list": "list",
    "全部": "list",
    "统计": "stats",
    "stats": "stats",
    "帮助": "help",
    "help": "help",
    "?": "help",
}

#: 允许的命令别名。
ROOT_ALIASES = {"更新", "changelog", "版本"}

changelog_cmd = Alconna(["更新日志", *ROOT_ALIASES], Args["rest;?", MultiVar(AnyString)])


def _chunks(text: str, size: int = CHUNK_SIZE) -> list[str]:
    """按行切段，不把一行劈成两半。"""
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    buffer = ""
    for line in text.split("\n"):
        if buffer and len(buffer) + len(line) + 1 > size:
            chunks.append(buffer)
            buffer = line
        else:
            buffer = f"{buffer}\n{line}" if buffer else line
    if buffer:
        chunks.append(buffer)
    return chunks


async def _reply(session: Session, reply: list[str]) -> None:
    """Fall back to the full text only before the first image has gone out."""
    _ensure('render_page', 'views')
    if isinstance(reply, views.ChangelogReply) and reply.pages:
        try:
            images = [await render_page(page) for page in reply.pages]
            await media.send_image_pages(session, (media.png(image) for image in images))
            return
        except (ExitState, asyncio.CancelledError):
            raise
        except media.PartialPageDelivery as error:
            logger.warning("[changelog] stopped after {} of {} pages: {}",
                           error.sent, len(reply.pages), type(error.__cause__).__name__)
            return
        except Exception as error:
            logger.warning("[changelog] card delivery fell back to text: {}", type(error).__name__)
    for chunk in _chunks("\n".join(reply)):
        await session.send(chunk)


def _release_number(changelog: Changelog, release: Release) -> int:
    return changelog.releases.index(release) + 1


def _detail(changelog: Changelog, release: Release) -> views.ChangelogReply:
    _ensure('formatters', 'views')
    number = _release_number(changelog, release)
    lines = formatters.format_release(release, number=number, total=len(changelog.releases))
    pages = views.release_pages(release, number=number, total=len(changelog.releases))
    return views.ChangelogReply(lines, pages)


def _index(changelog: Changelog, page: int) -> views.ChangelogReply:
    _ensure('formatters', 'views')
    lines = formatters.format_index(changelog, page=page, page_size=PAGE_SIZE)
    pages = views.index_pages(changelog, page=page, page_size=PAGE_SIZE)
    return views.ChangelogReply(lines, pages)


def _search(changelog: Changelog, query: str) -> views.ChangelogReply:
    _ensure('formatters', 'views')
    results = changelog.search(query)
    # 唯一命中且不是序号时，直接给详情比给列表更有用。
    if len(results) == 1 and not query.strip().isdigit():
        return _detail(changelog, results[0])
    lines = formatters.format_search(results, query)
    pages = views.search_pages(results, query)
    return views.ChangelogReply(lines, pages)


@command.on(changelog_cmd)
async def handle_changelog(rest: Match[tuple[str, ...]], session: Session) -> None:
    """``/更新日志`` 总入口：默认给最新版本。"""
    _ensure('formatters', 'views')
    try:
        changelog = load_changelog()
    except ChangelogDataError as error:
        logger.warning("[changelog] data unavailable: {}", error)
        await session.send("更新日志暂不可用，请稍后再试。")
        return

    tokens = [token for token in (get_rest(rest) or "").split() if token]
    if not tokens:
        lines = formatters.format_latest(changelog)
        await _reply(session, views.ChangelogReply(lines, views.latest_pages(changelog)))
        return

    head, *args = tokens
    key = _SUBCOMMANDS.get(head.casefold())
    if key == "help":
        await _reply(session, views.ChangelogReply(formatters.format_help(), views.help_pages()))
        return
    if key == "stats":
        await _reply(
            session,
            views.ChangelogReply(formatters.format_stats(changelog), views.stats_pages(changelog)),
        )
        return
    if key == "list":
        page = 1
        if args and args[0].isdigit():
            page = max(1, int(args[0]))
        await _reply(session, _index(changelog, page))
        return

    await _reply(session, _search(changelog, " ".join(tokens)))


__all__ = [
    "CHUNK_SIZE",
    "PAGE_SIZE",
    "ROOT_ALIASES",
    "changelog_cmd",
    "handle_changelog",
]
