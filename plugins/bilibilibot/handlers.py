from __future__ import annotations

from arclet.alconna import Alconna, Args, MultiVar
from arclet.entari import Cleanup, MessageChain, MessageCreatedEvent, Session, Text, command, listen
from arclet.entari.command import Match
from nepattern import AnyString
from otae_bot.accounts import runtime
from otae_bot.accounts.ready import get_bot, on_ready
from otae_bot.messaging import media
from otae_bot.messaging.inbound import event_plain_text, event_user_id, get_group_id, is_group
from otae_bot.scheduling.jobs import close_scheduled_jobs, timer
from arclet.entari import Account as Bot, Event
from arclet.letoderea import ExitState
from loguru import logger
from otae_bot.delivery import (
    FAILED, NO_ACCOUNT, DeliverySuppressed, Target, deliver, subscription_block_reason, suppressed_account,
)
from otae_bot.groups.features import scope_from_event
from otae_bot.groups.permissions import can_manage
from otae_bot.infrastructure.rendering.afterglow import RenderUnavailable

from plugins.bilibilibot.api import BiliApi
from otae_bot.infrastructure.lazy import make_lazy_loader as _make_lazy_loader

_LAZY_IMPORTS = {
    'has_bili_link_hint': ('plugins.bilibilibot.api.links', 'has_bili_link_hint'),
    'card_text': ('plugins.bilibilibot.rendering', 'card_text'),
    'draw_bili_card': ('plugins.bilibilibot.rendering', 'draw_bili_card'),
}
__getattr__, _ensure = _make_lazy_loader(globals(), __package__, _LAZY_IMPORTS)
from plugins.bilibilibot.config import bili_settings
from plugins.bilibilibot.models import BiliCard
from plugins.bilibilibot.notifier import Notifier, SenderUnavailable
from plugins.bilibilibot.poller import Poller
from plugins.bilibilibot.service import BiliService, expand_kinds
from plugins.bilibilibot.store import BiliStore


store = BiliStore()
_settings = bili_settings()
client = BiliApi(
    sessdata=_settings.sessdata,
    buvid3=_settings.buvid3,
    dm_img_list=_settings.dm_img_list,
    dm_img_str=_settings.dm_img_str,
    dm_cover_img_str=_settings.dm_cover_img_str,
    rsshub_base_urls=[item.strip() for item in _settings.rsshub_base_urls if item.strip()],
    rsshub_enabled=_settings.rsshub,
)
service = BiliService(store, client)


def _target(subscriber_type: str, subscriber_id: str) -> Target:
    if subscriber_type == "group":
        return Target.group(subscriber_id)
    return Target.private(subscriber_id)


async def _render(card: BiliCard) -> bytes:
    _ensure('draw_bili_card')
    return await draw_bili_card(card)


def _group_senders(group_id: str, default: Bot) -> list[Bot]:
    """Accounts known to be in the group, then those whose groups are unknown; default first.

    Accounts that take no proactive messages (``otae.accounts[].proactive: false``) are left out."""
    bots = [bot for bot in runtime.proactive_bots() if bot is not default]
    if runtime.accepts_proactive(default):
        bots.insert(0, default)
    members = [bot for bot in bots if group_id in (runtime.known_guilds(bot) or ())]
    return members + [bot for bot in bots if runtime.known_guilds(bot) is None]


def _account_ids(bots) -> str:
    return ", ".join(runtime.account_id(bot) or "?" for bot in bots) or "none"


async def _send(row, png: bytes | None) -> None:
    """Deliver one outbox row; raising SenderUnavailable leaves attempts intact.

    ``png`` is None when the card could not be rendered: the notification then
    goes out as plain text (which already carries the link) instead of being lost.

    A group row goes out through an account that is in that group. An account
    rejected as "not in the group" hands over to the next one within this same
    attempt, so switching accounts never uses up the row's retries; deliver()
    drops that group from the account's listing and lists its groups again.
    """
    _ensure('card_text')
    try:
        bot = get_bot()
    except ExitState:
        raise
    except Exception as exc:
        raise SenderUnavailable(str(exc)) from exc
    if bot is None:
        raise SenderUnavailable("bot is not connected")
    target = _target(row.subscriber_type, row.subscriber_id)
    senders = []
    if row.subscriber_type == "group":
        group = row.subscriber_id
        await runtime.refresh_guilds(max_age=runtime.GUILD_REFRESH_SECONDS)
        senders = _group_senders(group, bot)
        if not senders:
            # Invited since the last listing, or a listing went stale.
            await runtime.refresh_guilds(max_age=runtime.GUILD_RETRY_REFRESH_SECONDS)
            senders = _group_senders(group, bot)
        if not senders:
            if suppressed_account(target) is not None:
                raise DeliverySuppressed
            logger.error(
                f"[bilibilibot] no online account is in group {group}; "
                f"online accounts: {_account_ids(runtime.get_bots() or [bot])}"
            )
            raise LookupError(f"no online account is in group {group}")
    card = row.card()
    message = MessageChain([media.png(png)] if png is not None else [Text(card_text(card))])
    # The text fallback ends with the link already; only an image needs the extra link message.
    follow_link = png is not None and card.card_type == "live_on" and card.url.strip()
    if target.is_private:
        # The row does not record the user's platform: deliver tries the online
        # accounts in turn instead of pinning the latest login (maybe the Ir panel).
        result = await deliver(target, message)
        result.raise_if_suppressed()
        if result.status == NO_ACCOUNT:
            raise SenderUnavailable("no online account")
        result.raise_for_failure()
        if follow_link:
            link = await deliver(target, MessageChain([Text(card.url.strip())]), account=result.account)
            link.raise_if_suppressed()
            link.raise_for_failure()
        return
    rejected, last_error = [], None
    for sender in senders:
        # Bytes go straight to the adapter: no temporary file to clean up.
        result = await deliver(target, message, account=sender)
        result.raise_if_suppressed()
        if result.status == FAILED:
            if target.is_private or not result.not_in_group:
                result.raise_for_failure()
            rejected.append(sender)
            logger.warning(
                f"[bilibilibot] account {runtime.account_id(sender)} cannot send to group "
                f"{row.subscriber_id} ({type(result.exception).__name__}: {result.exception}); trying another account"
            )
            last_error = result.exception
            continue
        if follow_link:
            # Keep the image and the clickable link together, from the same account.
            link = await deliver(target, MessageChain([Text(card.url.strip())]), account=sender)
            link.raise_if_suppressed()
            link.raise_for_failure()
        break
    if last_error is not None and len(rejected) == len(senders):
        logger.error(
            f"[bilibilibot] no online account could send to group {row.subscriber_id}; "
            f"tried {_account_ids(rejected)}; online accounts: {_account_ids(runtime.get_bots() or [bot])}"
        )
        raise last_error


# A render-server that is down gets one retry before the push goes out as text.
notifier = Notifier(store, render=_render, send=_send, transient_render_errors=(RenderUnavailable,))
poller = Poller(client, store, notifier)


_JOB_IDS = ("bili_live_check", "bili_video_check", "bili_dynamic_check", "bili_wbi_refresh",
            "bili_risk_cookie_refresh")


@listen(Cleanup)
async def _close_bilibili():
    # Only this plugin's jobs: the others (MC broadcast, ...) are not bilibili's to stop.
    await close_scheduled_jobs(*_JOB_IDS)
    # Order matters: stop delivery first, then the transport, then the database.
    await notifier.stop()
    await client.aclose()
    await store.close()


def _subscriber(event: Event) -> tuple[str, str]:
    if is_group(event):
        return "group", get_group_id(event)
    return "user", event_user_id(event)


def _rest(match: Match) -> str:
    if not match.available:
        return ""
    val = match.result
    if isinstance(val, tuple):
        return " ".join(str(item) for item in val).strip()
    return str(val or "").strip()


def _parse_args(rest: str) -> list[str]:
    return [part for part in rest.split() if part]


async def _handle_result(session: Session, title: str, ok: list[str], failed: list[str]):
    lines = [title]
    if ok:
        lines.append("成功:")
        lines.extend(f"- {item}" for item in ok)
    if failed:
        lines.append("失败:")
        lines.extend(f"- {item}" for item in failed)
    await session.send(MessageChain([Text("\n".join(lines))]))


bili_cmd = Alconna(["bili"], Args["rest;?", MultiVar(AnyString)])


@command.on(bili_cmd)
async def handle_bili(session: Session, rest: Match[tuple[str, ...]]):
    event = session.event
    parts = _parse_args(_rest(rest))
    if not parts or parts[0] == "help":
        await session.send(
            "B站订阅指令指南：\n"
            "/bili follow <all|live|video|dynamic> <UID> [更多UID] - 关注 UP 主\n"
            "/bili follow <all|live> room:<直播间号> - 关注直播间（亦可直接发送直播间链接）\n"
            "/bili unfollow <all|live|video|dynamic> <UID 或 room:直播间号> - 取消关注\n"
            "/bili list [all|live|video|dynamic] - 查看当前订阅列表\n"
            "/bili refresh <all|live|video|dynamic> <UID 或 room:直播间号> - 立即刷新状态\n"
            "注：群内 follow/unfollow 仅限群主、群管理员或 SUPERUSER。\n"
            "注：输入纯数字默认按 UID 识别；若针对直播间号请加上 room: 前缀。\n"
            "注：动态订阅默认跳过抽奖发起与开奖结算；用 entari.yml 的 plugins.bilibilibot.lottery_filter_uids 可收窄或关闭。"
        )
        return

    action = parts[0].lower()
    subscriber_type, subscriber_id = _subscriber(event)

    if action in {"follow", "unfollow", "refresh"}:
        if len(parts) < 3:
            await session.send("参数不足：格式为 /bili <follow|unfollow|refresh> <类型> <目标>")
            return
        kind_arg = parts[1]
        values = parts[2:]
        try:
            expand_kinds(kind_arg)
        except ValueError:
            await session.send("订阅类型错误：仅支持 all、live、video 或 dynamic。")
            return
        if action in {"follow", "unfollow"}:
            scope = scope_from_event(session.account, event)
            # 私聊里管理的是自己的订阅；群里只有群主、管理员或 SUPERUSER 可增删。
            if scope is not None and not await can_manage(session.account, event, scope):
                await session.send("权限不足：仅群主、群管理员或 SUPERUSER 可以添加或取消本群的B站订阅。")
                return
        if action == "follow":
            reason = await subscription_block_reason(
                session.account, _target(subscriber_type, subscriber_id), shared_group=True,
            )
            if reason:
                await session.send(reason)
                return
            ok, failed = await service.follow(kind_arg, values, subscriber_type, subscriber_id)
            await _handle_result(session, "B站关注处理结果：", ok, failed)
            return
        if action == "unfollow":
            ok, failed = await service.unfollow(kind_arg, values, subscriber_type, subscriber_id)
            await _handle_result(session, "B站取消关注处理结果：", ok, failed)
            return
        ok, failed = await service.refresh(kind_arg, values)
        await _handle_result(session, "B站信息刷新结果：", ok, failed)
        return

    if action == "list":
        kind_arg = parts[1] if len(parts) > 1 else None
        try:
            lines = await service.list_subscriptions(subscriber_type, subscriber_id, kind_arg)
        except ValueError:
            await session.send("订阅类型错误：仅支持 all、live、video 或 dynamic。")
            return
        await session.send("\n".join(lines))
        return

    await session.send("未知子命令：请发送 /bili help 获取完整使用指南。")


async def _has_bili_link(event: Event) -> bool:
    _ensure('has_bili_link_hint')
    text = event_plain_text(event).strip()
    if not text or text.startswith("/"):
        return False
    return has_bili_link_hint(text)


def _preview_scope(session: Session) -> str:
    platform, self_id = runtime.account_key(getattr(session, "account", None))
    sub_type, sub_id = _subscriber(session.event)
    return f"{platform}:{self_id}:{sub_type}:{sub_id}"


@listen(MessageCreatedEvent)
async def handle_link_preview(session: Session):
    event = session.event
    if not await _has_bili_link(event):
        return
    text = event_plain_text(event)
    try:
        card = await service.preview_link(text, scope=_preview_scope(session))
        if card is None:
            return
        await session.send(MessageChain([await service.card_to_segment(card)]))
    except ExitState:
        raise
    except Exception as exc:
        logger.debug(f"[bilibilibot] link preview skipped: {exc}")


async def _startup():
    try:
        # The store must be open before the poller or notifier touch it.
        await store.open()
    except Exception as exc:
        logger.exception(f"[bilibilibot] store open failed: {exc}")
        return
    try:
        await client.ensure_risk_cookies()
        await client.ensure_wbi_keys()
    except Exception as exc:
        logger.warning(f"[bilibilibot] WBI warmup failed: {exc}")
    # start() first drains whatever the previous run left in the outbox.
    await notifier.start()


on_ready(_startup)


timer.add_job(poller.tick_live, "interval", minutes=1, id="bili_live_check", replace_existing=True, misfire_grace_time=90)
timer.add_job(poller.tick_video, "interval", minutes=2, id="bili_video_check", replace_existing=True, misfire_grace_time=90)
timer.add_job(poller.tick_dynamic, "interval", minutes=1, id="bili_dynamic_check", replace_existing=True, misfire_grace_time=90)
timer.add_job(client.refresh_wbi_keys, "interval", hours=1, id="bili_wbi_refresh", replace_existing=True, misfire_grace_time=90)
timer.add_job(client.refresh_risk_cookies, "interval", hours=6, id="bili_risk_cookie_refresh", replace_existing=True, misfire_grace_time=90)
