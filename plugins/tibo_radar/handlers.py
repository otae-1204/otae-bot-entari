"""Tibo reset radar commands, reset-only group notifications, and lifecycle integration."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timezone

from arclet.alconna import Alconna, Args, MultiVar
from arclet.entari import Account as Bot, Cleanup, Event, MessageChain, Session, Text, command, listen
from arclet.entari.command import Match
from arclet.letoderea import ExitState
from loguru import logger
from nepattern import AnyString

from otae_bot.accounts.ready import get_bot, on_ready
from otae_bot.accounts.runtime import accepts_proactive
from otae_bot.delivery import DeliverySuppressed, Target, resolve_account, subscription_block_reason
from otae_bot.groups.features import scope_from_event
from otae_bot.groups.permissions import can_manage
from otae_bot.infrastructure.lazy import make_lazy_loader as _make_lazy_loader
from otae_bot.infrastructure.rendering.afterglow import RenderError, RenderUnavailable
from otae_bot.messaging.inbound import event_user_id, get_channel_id, get_group_id, get_rest
from otae_bot.messaging.link_book import (
    LinkEntry,
    channel_key_from_session,
    extract_receipt_ids,
    link_book,
    quoted_message_id,
)
from otae_bot.messaging.media import png as png_image
from otae_bot.pipeline.feature_gate import allow_group_delivery
from otae_bot.scheduling.jobs import timer

from plugins.tibo_radar.client import TiboRadarClient
from plugins.tibo_radar.config import tibo_radar_settings
from plugins.tibo_radar.llm import TiboLlmAnalyzer
from plugins.tibo_radar.models import (
    SENSITIVITY_ALL,
    SENSITIVITY_DIRECT,
    RadarAlertItem,
    ResetEvent,
    TiboPost,
    normalize_sensitivity,
)
from plugins.tibo_radar.service import TiboRadarService
from plugins.tibo_radar.store import TiboStore

_LAZY_IMPORTS = {
    "deliver_alert_page": ("plugins.tibo_radar.delivery", "deliver_alert_page"),
    "render_overview_card": ("plugins.tibo_radar.rendering", "render_overview_card"),
    "render_feed_card": ("plugins.tibo_radar.rendering", "render_feed_card"),
    "render_status_card": ("plugins.tibo_radar.rendering", "render_status_card"),
    "render_history_card": ("plugins.tibo_radar.rendering", "render_history_card"),
    "render_alert_card": ("plugins.tibo_radar.rendering", "render_alert_card"),
    "format_overview_text": ("plugins.tibo_radar.rendering", "format_overview_text"),
    "format_feed_text": ("plugins.tibo_radar.rendering", "format_feed_text"),
    "format_status_text": ("plugins.tibo_radar.rendering", "format_status_text"),
    "format_history_text": ("plugins.tibo_radar.rendering", "format_history_text"),
}
__getattr__, _ensure = _make_lazy_loader(globals(), __package__, _LAZY_IMPORTS)


def _clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, value))


_settings = tibo_radar_settings()
REFRESH_MINUTES = _clamp(_settings.refresh_minutes, 2, 1440)
TIMEOUT_SECONDS = _clamp(_settings.timeout_seconds, 3, 60)
CODEXRADAR_ENABLED = _settings.codexradar_enabled
RSS_FALLBACK_ENABLED = _settings.rss_fallback_enabled
RSS_FALLBACK_URL = _settings.rss_fallback_url
RSS_FALLBACK_ONLY_WHEN_STALE = _settings.rss_fallback_only_when_stale
MANUAL_REFRESH_COOLDOWN_SECONDS = _clamp(_settings.manual_refresh_cooldown_seconds, 10, 3600)
SUBSCRIPTION_BATCH = _clamp(_settings.subscription_batch, 1, 100)
SUBSCRIPTION_MAX_PAGES = _clamp(_settings.subscription_max_pages, 1, 10)

store = TiboStore()
client = TiboRadarClient(
    codexradar_url=_settings.codexradar_url,
    feed_url=_settings.feed_url,
    timeline_url=_settings.timeline_url,
    rss_fallback_url=RSS_FALLBACK_URL,
    timeout_seconds=TIMEOUT_SECONDS,
    ttl_seconds=REFRESH_MINUTES * 60,
    codexradar_enabled=CODEXRADAR_ENABLED,
    rss_fallback_enabled=RSS_FALLBACK_ENABLED,
    rss_fallback_only_when_stale=RSS_FALLBACK_ONLY_WHEN_STALE,
)
llm_analyzer = (
    TiboLlmAnalyzer(
        api_key=_settings.llm_api_key,
        base_url=_settings.llm_base_url,
        model=_settings.llm_model,
        timeout_seconds=_clamp(_settings.llm_timeout_seconds, 5, 60),
        max_per_refresh=_clamp(_settings.llm_max_per_refresh, 1, 30),
    )
    if _settings.llm_api_key.strip()
    else None
)
service = TiboRadarService(store, client, llm=llm_analyzer)

_notification_lock = asyncio.Lock()
_refresh_notify_lock = asyncio.Lock()
_delivery_accounts: dict[str, Bot] = {}
_last_manual_refresh_monotonic: float = 0.0


def _chunk(items: list, size: int = 3) -> list[list]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def _compact_links(urls: Iterable[str], *, limit: int = 5) -> list[str]:
    deduped = list(dict.fromkeys(str(url).strip() for url in urls if str(url or "").strip()))
    return deduped[:limit]


async def _is_subscription_manager(bot: Bot, event: Event, group_id: str, user_id: str) -> bool:
    scope = scope_from_event(bot, event)
    if not scope or scope.group_id != group_id or user_id != event_user_id(event):
        return False
    return await can_manage(bot, event, scope)


def _subscription_permission_text() -> str:
    return "仅群主、群管理员或超级管理员可管理本群的 Tibo 重置推送。"


def _post_cursor(post: TiboPost) -> tuple[str, str]:
    value = post.first_seen_at or post.last_seen_at or post.source_time
    if value is None:
        return "", post.post_id
    return value.astimezone(timezone.utc).isoformat(), post.post_id


def _account_key(bot: Bot) -> str:
    identity = str(getattr(bot, "self_id", "") or "")
    return f"{getattr(bot, 'platform', '')}:{identity}" if identity else ""


def _remember_account(bot: Bot) -> None:
    key = _account_key(bot)
    if key:
        _delivery_accounts[key] = bot


def _account_connected(bot: Bot | None) -> bool:
    if bot is None:
        return False
    connected = getattr(bot, "connected", None)
    return connected is None or connected.is_set()


async def _unbound_account(group_id: str, preferred: Bot | None) -> Bot | None:
    if preferred is not None:
        target = Target.group(
            group_id,
            self_id=getattr(preferred, "self_id", ""),
            platform=getattr(preferred, "platform", ""),
        )
    else:
        target = Target.group(group_id)
    return await resolve_account(target)


async def _notify_subscriptions(bot: Bot, *, initialize_baselines: bool = True) -> None:
    _remember_account(bot)
    if _notification_lock.locked():
        logger.debug("[tibo_radar] notification skipped: previous delivery still running")
        return
    async with _notification_lock:
        await _deliver_subscriptions(bot, initialize_baselines=initialize_baselines)


async def _deliver_subscriptions(bot: Bot, *, initialize_baselines: bool) -> None:
    """Deliver reset-related alerts after each group's persisted cursor and event marks."""

    _ensure("deliver_alert_page", "render_alert_card")
    if service.store is not store:
        service.store = store
    subscriptions = await asyncio.to_thread(store.subscriptions)
    if not subscriptions:
        return
    source_states = await asyncio.to_thread(service.source_states)
    limit = min(SUBSCRIPTION_BATCH, 3 * SUBSCRIPTION_MAX_PAGES)

    for subscription in subscriptions:
        if subscription.account_key:
            delivery_bot = _delivery_accounts.get(subscription.account_key)
        else:
            delivery_bot = await _unbound_account(subscription.group_id, bot)
            if delivery_bot is None:
                logger.warning(
                    "[tibo_radar] subscription deferred group={}: no online account in the group",
                    subscription.group_id,
                )
                continue
        if not _account_connected(delivery_bot):
            logger.debug("[tibo_radar] subscription deferred group={}: bound account unavailable", subscription.group_id)
            continue
        if not accepts_proactive(delivery_bot) or not allow_group_delivery(
            delivery_bot, subscription.group_id, "tibo_radar"
        ):
            continue
        if subscription.baseline_pending:
            if initialize_baselines:
                await asyncio.to_thread(store.mark_subscription_initialized, subscription.group_id)
                logger.info("[tibo_radar] subscription baseline initialized group={}", subscription.group_id)
            continue
        if subscription.retry_after and subscription.retry_after > datetime.now(timezone.utc):
            continue

        items, pending_posts, pending_events = await asyncio.to_thread(
            service.pending_alerts_for_subscription,
            subscription,
            limit=limit,
        )
        if not items:
            continue

        pending_post_map = {post.post_id: post for post in pending_posts}
        pending_event_map = {event.event_id: event for event in pending_events}
        sens_label = service.sensitivity_label(subscription.sensitivity)
        pages = _chunk(items, size=3)

        for page_index, page_items in enumerate(pages, 1):
            current = await asyncio.to_thread(store.subscription, subscription.group_id)
            if current is None or not current.enabled:
                break
            try:
                async def render(
                    batch: list[RadarAlertItem] = page_items,
                    idx: int = page_index,
                    total: int = len(pages),
                ) -> bytes:
                    return await render_alert_card(
                        items=batch,
                        sensitivity_label=sens_label,
                        source_states=source_states,
                        page=f"{idx}/{total}" if total > 1 else "",
                    )

                links = _compact_links(item.url for item in page_items)
                target = Target.group(subscription.group_id, channel_id=subscription.channel_id)
                mode = await deliver_alert_page(
                    delivery_bot,
                    target,
                    page_items,
                    render,
                    links,
                    sensitivity_label=sens_label,
                )
            except (ExitState, asyncio.CancelledError):
                raise
            except DeliverySuppressed:
                break
            except Exception as exc:
                await asyncio.to_thread(store.mark_subscription_failed, subscription.group_id, type(exc).__name__)
                logger.warning(
                    "[tibo_radar] subscription delivery failed group={} error_type={} cursor=retained retry=deferred",
                    subscription.group_id,
                    type(exc).__name__,
                )
                break

            page_posts = [pending_post_map[it.item_id] for it in page_items if it.item_id in pending_post_map]
            page_events = [pending_event_map[it.item_id] for it in page_items if it.item_id in pending_event_map]
            cursor_at, post_id = _post_cursor(page_posts[-1]) if page_posts else ("", "")
            await asyncio.to_thread(
                store.mark_subscription_delivered,
                subscription.group_id,
                cursor_at,
                post_id,
                mode=mode,
                account_key=_account_key(delivery_bot),
                events=page_events,
            )
            logger.info(
                "[tibo_radar] subscription delivered group={} mode={} alerts={} posts={} events={}",
                subscription.group_id,
                mode,
                len(page_items),
                len(page_posts),
                len(page_events),
            )


async def _ensure_fresh_cache() -> None:
    """Refresh on cold start or expired cache so interactive queries never stay empty."""

    stale = await asyncio.to_thread(service.is_cache_stale, REFRESH_MINUTES)
    if not stale:
        return
    try:
        await service.refresh()
    except (ExitState, asyncio.CancelledError):
        raise
    except Exception as exc:
        logger.warning("[tibo_radar] on-demand refresh failed error_type={}", type(exc).__name__)


def _entries_from_posts(posts: Iterable[TiboPost]) -> list[LinkEntry]:
    result: list[LinkEntry] = []
    seen: set[str] = set()
    for post in posts:
        if not post.url or post.url in seen:
            continue
        seen.add(post.url)
        raw = " ".join(str(post.translation or post.text or "").split())
        title = (raw[:56] + "…") if len(raw) > 56 else (raw or f"Tibo 动态 {post.post_id}")
        result.append(LinkEntry(title=title, url=post.url))
    return result


def _entries_from_events(events: Iterable[ResetEvent | None]) -> list[LinkEntry]:
    result: list[LinkEntry] = []
    seen: set[str] = set()
    for ev in events:
        if ev is None or not ev.url or ev.url in seen:
            continue
        seen.add(ev.url)
        raw = " ".join(str(ev.localized_summary or ev.summary or "").split())
        title = (raw[:56] + "…") if len(raw) > 56 else (raw or f"重置事件 {ev.event_id}")
        result.append(LinkEntry(title=title, url=ev.url))
    return result


def _merge_link_entries(*groups: Iterable[LinkEntry]) -> list[LinkEntry]:
    result: list[LinkEntry] = []
    seen: set[str] = set()
    for group in groups:
        for entry in group:
            if not entry.url or entry.url in seen:
                continue
            seen.add(entry.url)
            result.append(entry)
    return result


async def _send_card_or_text(
    session: Session,
    render_fn: Callable[[], Awaitable[bytes]],
    fallback_fn: Callable[[], str],
    *,
    link_entries: Iterable[LinkEntry] = (),
) -> None:
    try:
        png = await render_fn()
    except (ExitState, asyncio.CancelledError):
        raise
    except (RenderUnavailable, RenderError) as exc:
        logger.warning("[tibo_radar] afterglow card degraded to text error_type={}", type(exc).__name__)
        await session.send(fallback_fn())
        return
    except Exception as exc:
        logger.warning("[tibo_radar] unexpected render error error_type={}", type(exc).__name__)
        await session.send(fallback_fn())
        return

    receipts = await session.send(MessageChain([png_image(png)]))
    entries = list(link_entries)
    if entries:
        ch_key = channel_key_from_session(session)
        for mid in extract_receipt_ids(receipts):
            link_book.put(ch_key, mid, entries, owner="tibo_radar", heading="原帖链接：")


def _parse_count(value: str | None, default: int, maximum: int = 20) -> tuple[int | None, str | None]:
    if not value:
        return default, None
    try:
        parsed = int(value)
    except ValueError:
        return None, f"数量需为 1–{maximum} 的整数"
    if not 1 <= parsed <= maximum:
        return None, f"数量需在 1–{maximum} 之间"
    return parsed, None


def _parse_feed_args(args: list[str]) -> tuple[str, int | None, str | None]:
    mode = "relevant"
    count_token: str | None = None
    for token in args:
        low = token.lower()
        if low in {"直接", "direct", "strict"}:
            mode = "direct"
        elif low in {"全部", "all", "完整"}:
            mode = "all"
        elif low in {"相关", "relevant", "重置"}:
            mode = "relevant"
        elif count_token is None:
            count_token = token
        else:
            return mode, None, "参数过多；用法：/tibo 动态 [直接|全部] [数量]"
    count, err = _parse_count(count_token, default=5, maximum=20)
    if err:
        return mode, None, f"{err}；用法：/tibo 动态 [直接|全部] [数量]"
    return mode, count, None


def _parse_sensitivity_arg(token: str) -> str | None:
    low = token.strip().lower()
    if low in {"直接", "仅直接", "direct", "strict", "严格"}:
        return SENSITIVITY_DIRECT
    if low in {"全部", "含疑似", "间接", "疑似", "all", "default", "默认"}:
        return SENSITIVITY_ALL
    return None


def _help_text() -> str:
    return (
        "Tibo 重置雷达使用说明：\n"
        "/tibo 或 /雷达 —— 查看综合雷达总览（当前信号、重置节奏、高发时段与近期动态）\n"
        "/tibo 动态 [直接|全部] [数量] —— 查看 Tibo 动态（默认仅看重置相关，1–20 条）\n"
        "/tibo 状态 —— 查看当前重置预告、预计窗口与最近完成重置\n"
        "/tibo 最近 —— 查看最近一次已完成重置（区分官方确认与实测已重置）\n"
        "/tibo 历史 [数量] —— 查看重置事件时间线（默认 6 条，1–20 条）\n"
        "/tibo 刷新 —— 立即从各数据源拉取最新数据\n"
        "/tibo 订阅 [全部|直接] —— 开启本群重置推送（仅推送重置相关内容，默认含疑似/间接信号）\n"
        "/tibo 灵敏度 <全部|直接> —— 切换本群推送灵敏度（仅限群管理员或群主）\n"
        "/tibo 取消订阅 —— 关闭本群重置推送\n"
        "/tibo 订阅状态 —— 查看本群推送开关、灵敏度与投递状态\n"
        "引用任意雷达卡片并回复 /link —— 提取该卡片对应的 X 原帖链接"
    )


async def _send_overview(session: Session) -> None:
    _ensure("render_overview_card", "format_overview_text")
    now = datetime.now(timezone.utc)
    status = await asyncio.to_thread(service.status, now=now)
    latest_completed = await asyncio.to_thread(service.latest_completed)
    stats = await asyncio.to_thread(service.stats, now=now)
    posts = await asyncio.to_thread(service.latest_posts, 3, mode="relevant")
    events_by_id = await asyncio.to_thread(service.events_map, [p.post_id for p in posts])
    source_states = await asyncio.to_thread(service.source_states)
    health_lines = await asyncio.to_thread(service.source_health_lines)
    link_entries = _merge_link_entries(_entries_from_events([status.event]), _entries_from_posts(posts))

    await _send_card_or_text(
        session,
        lambda: render_overview_card(
            status=status,
            latest_completed=latest_completed,
            stats=stats,
            posts=posts,
            source_states=source_states,
            events_by_id=events_by_id,
            now=now,
        ),
        lambda: format_overview_text(
            status=status,
            latest_completed=latest_completed,
            stats=stats,
            posts=posts,
            source_health_lines=health_lines,
            now=now,
        ),
        link_entries=link_entries,
    )


tibo_cmd = Alconna(["tibo", "雷达"], Args["rest;?", MultiVar(AnyString)])


@command.on(tibo_cmd)
async def handle_tibo(rest: Match[tuple[str, ...]], session: Session):
    global _last_manual_refresh_monotonic
    _ensure(
        "render_overview_card",
        "render_feed_card",
        "render_status_card",
        "render_history_card",
        "format_overview_text",
        "format_feed_text",
        "format_status_text",
        "format_history_text",
    )
    event = session.event
    bot = session.account
    parts = [part for part in get_rest(rest).split() if part]
    action = parts[0].lower() if parts else "总览"
    action = {
        "overview": "总览",
        "概览": "总览",
        "最新": "动态",
        "feed": "动态",
        "reset": "状态",
        "重置": "状态",
        "last": "最近",
        "history": "历史",
        "refresh": "刷新",
        "更新": "刷新",
        "help": "帮助",
        "subscribe": "订阅",
        "sub": "订阅",
        "unsubscribe": "取消订阅",
        "unsub": "取消订阅",
        "退订": "取消订阅",
        "subscription": "订阅状态",
        "substatus": "订阅状态",
        "subscriptions": "订阅状态",
        "sensitivity": "灵敏度",
        "档位": "灵敏度",
    }.get(action, action)

    if action == "订阅" and len(parts) > 1:
        sub_arg = parts[1].lower()
        if sub_arg in {"状态", "status"}:
            action = "订阅状态"
        elif sub_arg in {"灵敏度", "sensitivity", "档位"}:
            action = "灵敏度"
            parts = ["灵敏度", *parts[2:]]
        elif sub_arg in {"关闭", "取消", "off"}:
            action = "取消订阅"

    if action in {"帮助", "?"}:
        await session.send(_help_text())
        return

    if action == "订阅":
        group_id = get_group_id(event)
        if not group_id:
            await session.send("Tibo 重置推送仅支持在群聊中配置。")
            return
        if not await _is_subscription_manager(bot, event, group_id, event_user_id(event)):
            await session.send(_subscription_permission_text())
            return
        requested_sensitivity: str | None = None
        if len(parts) > 1 and parts[1].lower() not in {"开启", "on"}:
            requested_sensitivity = _parse_sensitivity_arg(parts[1])
            if requested_sensitivity is None:
                await session.send("用法：/tibo 订阅 [全部|直接]（默认“全部”，包含疑似与间接重置信号）")
                return
        reason = await subscription_block_reason(bot, Target.group(group_id))
        if reason:
            await session.send(reason)
            return
        _remember_account(bot)
        already_enabled, sub = await asyncio.to_thread(
            store.subscribe,
            group_id,
            get_channel_id(event) or group_id,
            account_key=_account_key(bot),
            sensitivity=requested_sensitivity,
        )
        sens_desc = service.sensitivity_label(sub.sensitivity)
        if already_enabled:
            await session.send(
                f"本群已开启 Tibo 重置推送，当前灵敏度：{sens_desc}。\n"
                "如需切换档位，可发送 /tibo 灵敏度 直接 或 /tibo 灵敏度 全部。"
            )
        else:
            await session.send(
                f"已开启本群 Tibo 重置推送（仅推送重置相关内容）。\n"
                f"当前灵敏度：{sens_desc}。\n"
                "如需调整，可发送 /tibo 灵敏度 直接 或 /tibo 灵敏度 全部。"
            )
        return

    if action == "灵敏度":
        group_id = get_group_id(event)
        if not group_id:
            await session.send("推送灵敏度仅支持在群聊中配置。")
            return
        if not await _is_subscription_manager(bot, event, group_id, event_user_id(event)):
            await session.send(_subscription_permission_text())
            return
        if len(parts) < 2:
            sub = await asyncio.to_thread(store.subscription, group_id)
            current_desc = service.sensitivity_label(sub.sensitivity) if sub and sub.enabled else "尚未开启订阅"
            await session.send(
                f"当前本群灵敏度：{current_desc}\n"
                "用法：/tibo 灵敏度 <全部|直接>\n"
                "- 全部：推送直接信号、官方预告、预计窗口、实测/确认重置，以及疑似与间接信号（默认）\n"
                "- 直接：仅推送直接信号、官方预告、预计窗口与实测/确认重置"
            )
            return
        target_sens = _parse_sensitivity_arg(parts[1])
        if target_sens is None:
            await session.send("用法：/tibo 灵敏度 <全部|直接>")
            return
        updated = await asyncio.to_thread(store.set_subscription_sensitivity, group_id, target_sens)
        if updated is None:
            await session.send("本群尚未开启 Tibo 重置推送，请先发送 /tibo 订阅 开启。")
            return
        await session.send(f"已将本群 Tibo 推送灵敏度切换为：{service.sensitivity_label(updated.sensitivity)}。")
        return

    if action == "取消订阅":
        group_id = get_group_id(event)
        if not group_id:
            await session.send("Tibo 重置推送仅支持在群聊中配置。")
            return
        if not await _is_subscription_manager(bot, event, group_id, event_user_id(event)):
            await session.send(_subscription_permission_text())
            return
        if await asyncio.to_thread(store.unsubscribe, group_id):
            await session.send("已关闭本群的 Tibo 重置推送。")
        else:
            await session.send("本群当前未开启 Tibo 重置推送。")
        return

    if action == "订阅状态":
        group_id = get_group_id(event)
        if not group_id:
            await session.send("Tibo 重置推送仅支持在群聊中查询。")
            return
        subscription = await asyncio.to_thread(store.subscription, group_id)
        if subscription and subscription.enabled:
            cursor = (
                subscription.last_notified_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")
                if subscription.last_notified_at
                else "尚未推送"
            )
            mode = {"image": "图文卡片", "text": "纯文本降级"}.get(subscription.last_delivery_mode, "暂无")
            sens = service.sensitivity_label(subscription.sensitivity)
            retry = (
                f"\n退避状态：连续失败 {subscription.delivery_failures} 次，退避后自动重试"
                if subscription.delivery_failures
                else ""
            )
            await session.send(
                f"本群 Tibo 重置推送：已开启\n"
                f"推送灵敏度：{sens}\n"
                f"最近推送时间：{cursor}\n"
                f"最近投递方式：{mode}{retry}"
            )
        else:
            await session.send("本群尚未开启 Tibo 重置推送，发送 /tibo 订阅 即可开启。")
        return

    if action == "刷新":
        now_mono = time.monotonic()
        elapsed = now_mono - _last_manual_refresh_monotonic
        if _last_manual_refresh_monotonic > 0 and elapsed < MANUAL_REFRESH_COOLDOWN_SECONDS:
            remain = max(1, int(MANUAL_REFRESH_COOLDOWN_SECONDS - elapsed))
            await session.send(f"刚刚已刷新过，请 {remain} 秒后再试。")
            return
        _last_manual_refresh_monotonic = now_mono
        ok = await service.refresh(force=True)
        if not ok:
            health = await asyncio.to_thread(service.source_health_lines)
            await session.send("本次向各数据源拉取均未成功，已保留本地缓存。\n" + "\n".join(health))
            return
        await _send_overview(session)
        return

    if action == "总览":
        await _ensure_fresh_cache()
        await _send_overview(session)
        return

    if action == "动态":
        mode, count, error = _parse_feed_args(parts[1:])
        if error or count is None:
            await session.send(error or "用法：/tibo 动态 [直接|全部] [数量]")
            return
        await _ensure_fresh_cache()
        posts = await asyncio.to_thread(service.latest_posts, count, mode=mode)
        events_by_id = await asyncio.to_thread(service.events_map, [p.post_id for p in posts])
        source_states = await asyncio.to_thread(service.source_states)
        mode_label = {"relevant": "重置相关", "direct": "仅直接信号", "all": "全部动态"}[mode]
        if not posts:
            await session.send(f"当前筛选范围（{mode_label}）下暂无动态，可尝试 /tibo 动态 全部 或 /tibo 刷新。")
            return
        pages = _chunk(posts, size=5)
        for page_index, page_posts in enumerate(pages, 1):
            await _send_card_or_text(
                session,
                lambda batch=page_posts, idx=page_index, total=len(pages): render_feed_card(
                    posts=batch,
                    mode_label=mode_label,
                    source_states=source_states,
                    events_by_id=events_by_id,
                    page=f"{idx}/{total}" if total > 1 else "",
                ),
                lambda batch=page_posts: format_feed_text(batch, mode_label=mode_label),
                link_entries=_entries_from_posts(page_posts),
            )
        return

    if action in {"状态", "最近"}:
        await _ensure_fresh_cache()
        now = datetime.now(timezone.utc)
        current = await asyncio.to_thread(service.status, now=now)
        latest_completed = await asyncio.to_thread(service.latest_completed)
        latest_confirmed = await asyncio.to_thread(service.latest_confirmed)
        ev_ids = [ev.event_id for ev in (current.event, latest_completed, latest_confirmed) if ev is not None]
        posts_by_id = await asyncio.to_thread(service.posts_map, ev_ids)
        source_states = await asyncio.to_thread(service.source_states)
        link_entries = _entries_from_events([current.event, latest_completed, latest_confirmed])
        await _send_card_or_text(
            session,
            lambda: render_status_card(
                status=current,
                latest_completed=latest_completed,
                latest_confirmed=latest_confirmed,
                source_states=source_states,
                posts_by_id=posts_by_id,
                now=now,
            ),
            lambda: format_status_text(status=current, latest_completed=latest_completed, now=now),
            link_entries=link_entries,
        )
        return

    if action == "历史":
        count, error = _parse_count(parts[1] if len(parts) > 1 else None, default=6, maximum=20)
        if error or count is None:
            await session.send(f"{error}；用法：/tibo 历史 [数量]")
            return
        await _ensure_fresh_cache()
        now = datetime.now(timezone.utc)
        events = await asyncio.to_thread(service.history, count)
        posts_by_id = await asyncio.to_thread(service.posts_map, [ev.event_id for ev in events])
        stats = await asyncio.to_thread(service.stats, now=now)
        source_states = await asyncio.to_thread(service.source_states)
        if not events:
            await session.send("本地暂无历史重置记录，可发送 /tibo 刷新 拉取最新数据。")
            return
        pages = _chunk(events, size=6)
        for page_index, page_events in enumerate(pages, 1):
            await _send_card_or_text(
                session,
                lambda batch=page_events, idx=page_index, total=len(pages): render_history_card(
                    events=batch,
                    stats=stats,
                    source_states=source_states,
                    posts_by_id=posts_by_id,
                    page=f"{idx}/{total}" if total > 1 else "",
                    now=now,
                ),
                lambda batch=page_events: format_history_text(batch, now=now),
                link_entries=_entries_from_events(page_events),
            )
        return

    await session.send("未识别的子命令。\n\n" + _help_text())


tibo_link_cmd = Alconna("link")


@command.on(tibo_link_cmd)
async def handle_tibo_link(session: Session):
    quoted_id = quoted_message_id(session)
    if not quoted_id:
        return
    record = link_book.get(channel_key_from_session(session), quoted_id, owner="tibo_radar")
    if record is None:
        return
    lines = [record.heading]
    for index, item in enumerate(record.items, 1):
        lines.append(f"[{index}] {item.title}\n{item.url}")
    await session.send(MessageChain([Text("\n".join(lines))]))


_startup_started = False
_startup_task: asyncio.Task | None = None


async def _refresh_and_notify(bot: Bot | None = None):
    if _refresh_notify_lock.locked():
        logger.debug("[tibo_radar] cycle skipped: refresh/delivery still running")
        return False
    async with _refresh_notify_lock:
        if bot is not None:
            _remember_account(bot)
        try:
            success = await service.refresh()
        except (ExitState, asyncio.CancelledError):
            raise
        except Exception as exc:
            logger.warning("[tibo_radar] collection failed error_type={}", type(exc).__name__)
            success = False
        try:
            ready_bot = get_bot()
        except Exception:
            ready_bot = None
        if ready_bot is not None:
            _remember_account(ready_bot)
        if bot is None:
            bot = ready_bot or next(
                (account for account in _delivery_accounts.values() if _account_connected(account)),
                None,
            )
        elif _account_key(bot):
            bot = _delivery_accounts.get(_account_key(bot), bot)
        if bot is not None:
            await _notify_subscriptions(bot, initialize_baselines=success)
        else:
            logger.debug("[tibo_radar] delivery deferred: no connected account")
        return success


@on_ready
async def _warmup(_bot: Bot | None = None):
    global _startup_started, _startup_task
    if _bot is not None:
        _remember_account(_bot)
    if _startup_started:
        return
    _startup_started = True
    _startup_task = asyncio.create_task(_refresh_and_notify(_bot))


timer.add_job(
    _refresh_and_notify,
    "interval",
    minutes=REFRESH_MINUTES,
    id="tibo_radar_refresh",
    replace_existing=True,
    max_instances=1,
)


@listen(Cleanup)
async def _close_tibo_radar():
    if _startup_task is not None and not _startup_task.done():
        _startup_task.cancel()
        await asyncio.gather(_startup_task, return_exceptions=True)
    await asyncio.to_thread(store.close)
