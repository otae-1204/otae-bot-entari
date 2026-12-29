"""Bounded, acknowledged delivery for background radar notifications.

No bot session is required. The image is handed over as bytes; the outbound
pipeline uploads it through the sending account or sends it inline. A failed
image render or send degrades to a readable text digest; neither path advances
a cursor without a message receipt. Exception bodies are deliberately not logged.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence

from arclet.entari import MessageChain, Text
from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.delivery import DeliverySuppressed, Target, deliver
from otae_bot.messaging.media import png as png_image

from .models import RadarAlertItem
from .rendering import format_alert_text


class DeliveryNotAcknowledged(RuntimeError):
    """An empty receipt can also mean a send hook intentionally cancelled it."""


async def _send(message: MessageChain, target: Target, bot, timeout: float) -> None:
    result = await asyncio.wait_for(deliver(target, message, account=bot), timeout)
    result.raise_if_suppressed()
    result.raise_for_failure()
    if not any(getattr(receipt, "id", None) for receipt in result.messages):
        raise DeliveryNotAcknowledged("no message receipt; delivery cursor retained")


def fallback_text(items: Sequence[RadarAlertItem], *, sensitivity_label: str = "") -> str:
    return format_alert_text(items, sensitivity_label=sensitivity_label)


async def deliver_alert_page(
    bot,
    target: Target,
    items: Sequence[RadarAlertItem],
    render: Callable[[], Awaitable[bytes]],
    links: Sequence[str],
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
        segments = [png_image(png)]
        deduped_links = list(dict.fromkeys(link for link in links if link))
        if deduped_links:
            segments.append(Text("原帖链接：\n" + "\n".join(deduped_links)))
        await _send(MessageChain(segments), target, bot, timeout)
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
