"""活动公告推送卡 as an Afterglow document: style_audit C·25 ``after_announcement_r2``.

1280 wide (more than eight cards: 1600 in two columns). The §5 header (ENDFIELD / OFFICIAL, watermark NEWS) with
the number of cards on the right; one card per activity with a 7px left bar in the kind's colour: the index, the
kind pill, the reasons and the state pill on top; the 16:9 artwork (356 wide) beside the title and summary, or the
text across the full width when there is no artwork; the start / end / countdown cells (countdown tinted: ongoing
teal, starting soon warm gold, maintenance and ending within 24 h red); the publication time and the source link.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from functools import lru_cache
from time import perf_counter

from afterglow_frame import PortableDocument
from afterglow_frame import builders as b
from loguru import logger

from ..announcements.models import KINDS, ActivityCard, AnnouncementDigest, local_time
from ..announcements.presentation import activity_state, remaining
from . import challenge_common as cc
from . import shell as ef
from . import stage_common as sc
from .stage_common import MEDIUM, text

WIDTH, WIDE = 1280, 1600
COLUMNS_FROM = 9                                  # more than eight cards: two columns
WATERMARK = "NEWS"
CARD_PAD = (18, 24, 16, 22)                       # .an-card, inside the 7px bar
ART = (356, 200)                                  # 16:9
ART_GAP = 22
SUMMARY_LIMIT = 150
PHASE_LABELS = {
    "news": "新公告",
    "updated": "公告更新",
    "start": "开始提醒",
    "started": "活动开启",
    "end": "结束提醒",
    "maintenance": "维护提醒",
}
#: kind → (left bar, pill ground, pill text)
KIND_THEME = {
    "activity": ("#2e7da8", "#e8f3fa", "#1f6185"),
    "banner": ("#e0a814", "#fdf5d7", "#8f6500"),
    "maintenance": ("#c84b44", "#fceceb", "#a8322c"),
    "signin": ("#2b9170", "#e7f6f0", "#1e6e54"),
    "notice": ("#4c5864", "#eef1f4", "#3d4650"),
}
#: state → (ground, text, dot)
STATE_THEME = {
    "live": ("#e8f6ef", "#1b7a54", "#22a06b"),
    "soon": ("#fff6df", "#9c6d00", "#e0a814"),
    "alert": ("#fdeceb", "#b8322c", "#d6453e"),
    "end": ("#eef1f4", "#7a828a", "#9aa2aa"),
}
#: countdown tone → (ground, label, value)
COUNTDOWN_THEME = {
    "live": ("#e8f6ef", "#2b7a5b", "#166546"),
    "warm": ("#fdf6de", "#9c7408", "#7a5700"),
    "urgent": ("#fceceb", "#b8423c", "#a82822"),
    "neutral": ("block", "text3", "text"),
}
ART_GROUND = (0x1D, 0x22, 0x28, 255)
ART_TIMEOUT = 35.0
BLOCK_GAP = 18                                    # .x-page gap: header, list and footer (ef.page itself gives 16)


def lift(name: str) -> float:
    return 0


# --- data -----------------------------------------------------------------------------------------------------------


def state_tone(state: str) -> str:
    return {"进行中": "live", "维护中": "alert", "已结束": "end"}.get(state, "soon")


def countdown_tone(card: ActivityCard, now: int) -> str:
    """Red only for real alerts (maintenance, or ending within 24 h), warm gold for an upcoming start, teal for an
    ongoing activity with time left, neutral otherwise (ended, no known end)."""
    starting = bool(card.start_at and now < card.start_at)
    ending = bool(not starting and card.end_at and now < card.end_at)
    if card.kind == "maintenance" or (ending and card.end_at - now <= 86400):
        return "urgent"
    if starting:
        return "warm"
    return "live" if ending else "neutral"


def summary_text(card: ActivityCard) -> str:
    summary = card.summary or "活动内容详见官方公告。"
    return summary if len(summary) <= SUMMARY_LIMIT else summary[: SUMMARY_LIMIT - 1] + "…"


def heading(digest: AnnouncementDigest) -> tuple[str, str, str]:
    """(title, subtitle, figure label): one opening wave reads 「活动开启提醒」 with its start time."""
    opening = all(card.phases == ("started",) for card in digest.cards)
    starts = {card.start_at for card in digest.cards}
    subtitle = (f"{local_time(digest.cards[0].start_at)} 开启 · 北京时间" if opening and len(starts) == 1
                else f"截至 {local_time(digest.generated_at)} · 北京时间")
    return ("活动开启提醒" if opening else "活动公告推送"), subtitle, ("项开启" if opening else "项推送")


# --- art ------------------------------------------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _art(content: bytes, width: int, height: int, focus_y: float) -> str:
    """``.an-art``: radius 12, #1d2228 ground, the artwork covering it with its focus ``focus_y`` from the top."""
    from PIL import Image, ImageChops

    k = ef.PIXEL_RATIO
    w, h = width * k, height * k
    source = cc._open(content)
    scale = max(w / source.width, h / source.height)
    resized = source.resize((max(w, round(source.width * scale)), max(h, round(source.height * scale))),
                            Image.LANCZOS)
    left = (resized.width - w) // 2
    top = round((resized.height - h) * focus_y)
    result = Image.new("RGBA", (w, h), ART_GROUND)
    result.alpha_composite(resized.crop((left, top, left + w, top + h)))
    result.putalpha(ImageChops.multiply(result.getchannel("A"), cc._rounded_mask((w, h), 12 * k)))
    return cc._encode(result)


def art_src(art: cc.ChallengeArt, card: ActivityCard, width: int, height: int) -> str | None:
    content = art.get(card.image_url)
    if content is None:
        return None
    try:
        # Banner art is a character portrait: keep the face (16 % from the top); posters sit at 22 %.
        return _art(content, width, height, 0.16 if card.kind == "banner" else 0.22)
    except cc._art_errors():
        logger.debug("[endfield-announcements] artwork skipped: {}", card.image_url, exc_info=True)
        return None


# --- parts ----------------------------------------------------------------------------------------------------------


def pill(content: str, *, ground: str, color: str, dot: str | None = None, radius: float = 7,
         padding: Sequence[float] = (3, 10, 4, 10)):
    parts = [b.stack(style={"width": 7, "height": 7, "radius": 4, "background": dot, "shrink": 0})] if dot else []
    parts.append(text(content, 14, weight=700, color=color, line=1, wrap=False, lift=lift("pill")))
    return ef.row(*parts, gap=6, padding=list(padding), radius=radius, background=ground, shrink=0)


def card_head(index: int, card: ActivityCard, now: int):
    """``.an-head``: the index 19/700 in the kind's colour, the kind pill, the reasons 15/500 --text-2; the state
    pill on the right; a 1px --line-soft line 12 under it."""
    bar, ground, ink = KIND_THEME.get(card.kind, KIND_THEME["notice"])
    state = activity_state(card, now)
    s_ground, s_ink, s_dot = STATE_THEME[state_tone(state)]
    reasons = " / ".join(PHASE_LABELS.get(phase, phase) for phase in card.phases)
    return ef.row(
        text(f"{index:02d}", 19, weight=700, color=bar, line=1, wrap=False, lift=lift("num")),
        pill(KINDS.get(card.kind, "公告"), ground=ground, color=ink),
        text(reasons, 15, weight=MEDIUM, color="text2", max_lines=1, shrink=1, minWidth=0, lift=lift("reason"))
        if reasons else None,
        ef.spacer(),
        pill(state, ground=s_ground, color=s_ink, dot=s_dot, radius=999, padding=(4, 11, 5, 11)),
        gap=10, padding=[0, 0, 12, 0], border={"bottom": {"width": 1, "color": "lineSoft"}},
    )


def copy(card: ActivityCard, *, title_size: float):
    """``.an-copy``: the title 25/700 at 1.32, 10 above the summary 17/400 at 1.68 --text-2."""
    return ef.column(text(card.title, title_size, weight=700, line=1.32, lift=lift("title")),
                     text(summary_text(card), 17, weight=400, color="text2", line=1.68, lift=lift("summary")),
                     gap=10, grow=1, minWidth=0)


def body(card: ActivityCard, art: cc.ChallengeArt, *, art_width: int, title_size: float):
    src = art_src(art, card, art_width, round(art_width * 9 / 16))
    if src is None:
        return copy(card, title_size=title_size)
    image = b.image(src, alt="", fit="fill", style={"width": art_width, "height": round(art_width * 9 / 16),
                                                     "shrink": 0})
    return ef.row(image, copy(card, title_size=title_size), gap=ART_GAP)


def time_cell(label: str, value: str, *, ground: str = "block", label_color: str = "text3",
              value_color: str = "text", weight: float = 1.15):
    """``.tm-cell``: radius 12, padded 12 / 16, the label 14/500 at 1, 5 above the value 19/700 at 1.2."""
    return ef.column(text(label, 14, weight=MEDIUM, color=label_color, line=1, wrap=False, lift=lift("tm_label")),
                     text(value, 19, weight=700, color=value_color, line=1.2, max_lines=1, lift=lift("tm_value")),
                     gap=5, padding=[12, 16], radius=12, background=ground, grow=weight, width=0, minWidth=0)


def times(card: ActivityCard, now: int):
    """``.an-times``: 1.15fr / 1.15fr / 1fr, 10 apart: start, end and the tinted countdown."""
    start = local_time(card.start_at) if card.start_at else (card.start_hint or "未公布具体时间")
    end = local_time(card.end_at) if card.end_at else (card.end_hint or "未公布具体时间")
    label, value = remaining(card, now)
    ground, label_color, value_color = COUNTDOWN_THEME[countdown_tone(card, now)]
    return ef.row(time_cell("开始时间", start), time_cell("结束时间", end),
                  time_cell(label, value, ground=ground, label_color=label_color, value_color=value_color,
                            weight=1.0),
                  gap=10, align="stretch")


def source_line(card: ActivityCard):
    url = card.url.replace("https://", "").replace("http://", "")
    return ef.row(text(f"公告发布 {local_time(card.published_at)}", 14, weight=MEDIUM, color="text3", wrap=False,
                       lift=lift("src")),
                  ef.spacer(),
                  text(url, 14, weight=MEDIUM, color="text3", max_lines=1, shrink=1, minWidth=0, textAlign="end",
                       lift=lift("src")) if url else None,
                  gap=16)


def activity_card(index: int, card: ActivityCard, now: int, art: cc.ChallengeArt, *, columns: bool):
    """``.an-card``: white, radius 18, a 7px left bar in the kind's colour, padded 18 / 24 / 16 / 22, 15 apart."""
    bar = KIND_THEME.get(card.kind, KIND_THEME["notice"])[0]
    return b.stack(
        card_head(index, card, now),
        body(card, art, art_width=270 if columns else ART[0], title_size=22 if columns else 25),
        times(card, now),
        source_line(card),
        style={"background": "panel", "radius": 18, "shadow": "panel", "padding": list(CARD_PAD), "gap": 15,
               "border": {"left": {"width": 7, "color": bar}}, "minWidth": 0},
    )


def card_list(digest: AnnouncementDigest, art: cc.ChallengeArt, width: int):
    columns = len(digest.cards) >= COLUMNS_FROM
    cards = [activity_card(index, card, digest.generated_at, art, columns=columns)
             for index, card in enumerate(digest.cards, 1)]
    if not columns:
        return ef.column(*cards, gap=16)
    half = (width - 2 * sc.PADDING - 16) / 2
    return ef.row(ef.column(*cards[0::2], gap=16, width=half, shrink=0),
                  ef.column(*cards[1::2], gap=16, width=half, shrink=0), gap=16, align="start")


def figure(value: str, label: str):
    """``.kpi``: the count 42/700 at 1 in --accent, 4 above the label 14/500 white 64 %."""
    return ef.column(text(value, 42, weight=700, color="accent", line=1, wrap=False, lift=lift("kpi")),
                     text(label, 14, weight=MEDIUM, color="rgba(255,255,255,0.64)", wrap=False,
                          lift=lift("kpi_label")),
                     gap=4, align="end")


def digest_document(digest: AnnouncementDigest, art: cc.ChallengeArt | None = None) -> PortableDocument:
    if not digest.cards:
        raise ValueError("Cannot render an empty announcement digest")
    art = art or cc.ChallengeArt()
    width = card_width(digest)
    title, subtitle, label = heading(digest)
    header = ef.header(title, source="OFFICIAL", watermark=WATERMARK, subtitle=subtitle,
                       side=figure(str(len(digest.cards)), label), width=width, align="center")
    return ef.page(
        b.stack(card_list(digest, art, width), style={"margin": [BLOCK_GAP - 16, 0, 0, 0], "gap": 0}),
        b.stack(sc.footer(["日期以官方公告为准 · 未明确的时间不推算倒计时"], "OFFICIAL", size=14, lift=lift("footer")),
                style={"margin": [BLOCK_GAP - 16, 0, 0, 0], "gap": 0}),
        header=header, title=title,
    )


def card_width(digest: AnnouncementDigest) -> int:
    return WIDE if len(digest.cards) >= COLUMNS_FROM else WIDTH


async def draw_digest(digest: AnnouncementDigest) -> bytes:
    started = perf_counter()
    try:
        art = await asyncio.wait_for(cc.load_art(card.image_url for card in digest.cards), ART_TIMEOUT)
    except TimeoutError:
        logger.warning("[endfield-announcements] artwork timeout; rendering without art")
        art = cc.ChallengeArt()
    document = await asyncio.to_thread(digest_document, digest, art)
    image = await sc.render(document, width=card_width(digest), label="announcements")
    logger.info(f"[endfield] draw kind=announcements cards={len(digest.cards)} total={perf_counter() - started:.3f}s")
    return image


__all__ = [
    "COLUMNS_FROM",
    "PHASE_LABELS",
    "countdown_tone",
    "digest_document",
    "draw_digest",
    "heading",
    "state_tone",
]
