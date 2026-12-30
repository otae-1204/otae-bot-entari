"""Bounded, acknowledged delivery for background radar notifications.

No bot session is required. The image is handed over as bytes; the outbound
pipeline uploads it through the sending account or sends it inline. Image pushes
do not append raw URLs; instead, each acknowledged message ID is registered in
``otae_bot.messaging.link_book`` so users can quote the card and reply ``/link``.
A failed image render or send degrades to a readable text digest; neither path
advances a cursor without a message receipt.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence

from arclet.entari import MessageChain, Text
from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.delivery import DeliverySuppressed, Target, deliver
from otae_bot.messaging.link_book import LinkEntry, channel_key_from_target, extract_receipt_ids, link_book
from otae_bot.messaging.media import png as png_image

from .models import RadarAlertItem
from .rendering import format_alert_text


class DeliveryNotAcknowledged(RuntimeError):
    """An empty receipt can also mean a send hook intentionally cancelled it."""


async def _send(message: MessageChain, target: Target, bot, timeout: float) -> list[str]:
    result = await asyncio.wait_for(deliver(target, message, account=bot), timeout)
    result.raise_if_suppressed()
    result.raise_for_failure()
    receipt_ids = extract_receipt_ids(result.messages)
    if not receipt_ids:
        raise DeliveryNotAcknowledged("no message receipt; delivery cursor retained")
    return receipt_ids


def fallback_text(items: Sequence[RadarAlertItem], *, sensitivity_label: str = "") -> str:
    return format_alert_text(items, sensitivity_label=sensitivity_label)


def _alert_link_entries(items: Sequence[RadarAlertItem]) -> list[LinkEntry]:
    entries: list[LinkEntry] = []
    seen: set[str] = set()
    for item in items:
        url = item.url
        if not url or url in seen:
            continue
        seen.add(url)
        raw = ""
        if item.post:
            raw = item.post.translation or item.post.text
        elif item.event:
            raw = item.event.localized_summary or item.event.summary
        title = " ".join(str(raw or "").split())[:60] or f"Tibo 动态 {item.item_id}"
        entries.append(LinkEntry(title=title, url=url))
    return entries


async def deliver_alert_page(
    bot,
    target: Target,
    items: Sequence[RadarAlertItem],
    render: Callable[[], Awaitable[bytes]],
    links: Sequence[str] = (),
    *,
    sensitivity_label: str = "",
    timeout: float = 30,
) -> str:
    stage = "render"
    image_bytes = 0
    try:
        png = await asyncio.wait_for(render(), timeout)
        image_bytes = len(png)
        stage = "image_send"
        receipt_ids = await _send(MessageChain([png_image(png)]), target, bot, timeout)
        entries = _alert_link_entries(items)
        if not entries and links:
            entries = [LinkEntry(title="Tibo 原帖", url=u) for u in dict.fromkeys(links) if u]
        if entries:
            ch_key = channel_key_from_target(bot, target)
            for mid in receipt_ids:
                link_book.put(ch_key, mid, entries, owner="tibo_radar", heading="原帖链接：")
        return "image"
    except (ExitState, asyncio.CancelledError, DeliverySuppressed, DeliveryNotAcknowledged):
        # Do not bypass an intentional send cancellation with a second message.
        raise
    except Exception as exc:
        logger.warning(
            "[tibo_radar] image delivery degraded group={} stage={} error_type={} image_bytes={}",
            target.guild_id,
            stage,
            type(exc).__name__,
            image_bytes,
        )
    text_body = fallback_text(items, sensitivity_label=sensitivity_label)
    await _send(MessageChain([Text(text_body)]), target, bot, timeout)
    return "text"
