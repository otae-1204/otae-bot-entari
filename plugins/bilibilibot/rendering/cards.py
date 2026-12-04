"""B 站推送 / 链接预览卡片（Afterglow Frame）。

版式：880 逻辑宽、2 倍像素。外圈 18px 浅樱粉（下播 / 未开播为冷灰）渐变，里面一张圆角 20 的
白卡；卡内顶栏是同心圆角 13 的状态条：4px 状态色竖条、46px 状态图标、32px 状态字，
只放真实数据的胶囊（开播时间、直播时长），右侧小电视与「BILIBILI」。

- 单图（视频、直播、单图动态）完整保留四边：contain + 6px 衬底，不裁切、不圆角遮罩、
  不叠字；有封面地址但取图失败显示「封面暂不可用」，纯文字动态不占封面位。
- 多图：2 / 4 张两列，3、5–9 张三列；超过 9 张时第 9 格压暗写「+N」，底栏写「共 N 张图」。
- 文字：只显示真正的标题；保留换行与空行分段；#话题# 与 @某人 用 #0095C8，【…】 加粗。
  非转发的纯文字动态放在浅粉信纸上；转发把评论放白底，下面另起引用卡。
- 附加条目：直播预约（粉、铃铛）、投票（蓝、选项）、通用卡片 / 商品 / 附带视频（浅色条）。
"""

from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from afterglow_frame import BrandTheme, PortableDocument
from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering.afterglow import render_png

from ..models import BiliAttachment, BiliCard, BiliForward
from . import assets
from .palette import (
    BILI_SKY,
    CARD_BG,
    DELETED_BG,
    DELETED_BORDER,
    DELETED_RAIL,
    INK_BODY,
    INK_MUTED,
    INK_PRIMARY,
    INK_SECONDARY,
    PAPER_BG,
    PAPER_BORDER,
    QUOTE_BG,
    QUOTE_BORDER,
    QUOTE_COVER_BORDER,
    QUOTE_RAIL,
    TILE_BORDER,
    Palette,
    bell_icon,
    missing_image_icon,
    palette_for,
    poll_icon,
    quote_icon,
    status_icon,
    strip_style,
    tv_icon,
)
from .text import (
    is_real_title,
    live_duration_label,
    live_start_label,
    format_time,
    one_line,
    paragraphs,
    rich_tokens,
    split_legacy_forward,
)

THEME_PATH = Path(__file__).with_name("bili_theme.json")

CANVAS_WIDTH = 880
PIXEL_RATIO = 2
OUTER_PADDING = 18
CONTENT_PADDING_X = 32
# 卡内正文宽度：880 − 外圈 18×2 − 卡片边框 1×2 − 内边距 32×2。
CONTENT_WIDTH = CANVAS_WIDTH - OUTER_PADDING * 2 - 2 - CONTENT_PADDING_X * 2
# 单图衬底：1px 边框 + 6px 内边距。
COVER_WIDTH = CONTENT_WIDTH - 2 * (1 + 6)
COVER_MIN_HEIGHT = 220
COVER_MAX_HEIGHT = 500
MISSING_COVER_HEIGHT = 176
# 引用卡里的封面：引用卡左 4 右 1 边框、18 内边距，封面衬底 1px 边框 + 5px 内边距。
QUOTE_COVER_WIDTH = CONTENT_WIDTH - 4 - 1 - 18 * 2 - 2 * (1 + 5)
QUOTE_COVER_MIN_HEIGHT = 150
QUOTE_COVER_MAX_HEIGHT = 410
GRID_GAP = 8
GRID_MAX_CELLS = 9

_theme: BrandTheme | None = None


def theme() -> BrandTheme:
    global _theme
    if _theme is None:
        _theme = BrandTheme.model_validate(json.loads(THEME_PATH.read_text(encoding="utf-8")))
    return _theme


def profile() -> dict[str, Any]:
    return {
        "id": "bilibili-card",
        "logicalWidth": CANVAS_WIDTH,
        "maxWidth": CANVAS_WIDTH,
        "contentPadding": 0,
        "typographyScale": 1,
        "spacingScale": 1,
        "pixelRatio": PIXEL_RATIO,
    }


def _lh(px: int, size: int) -> float:
    """整像素行高：takumi 的行盒向上取整到设备像素。"""
    return math.floor(px / size * 10000) / 10000


def _side_borders(left_width: float, left_color: str, other: str) -> dict[str, Any]:
    return {
        "left": {"width": left_width, "color": left_color},
        "top": {"width": 1, "color": other},
        "right": {"width": 1, "color": other},
        "bottom": {"width": 1, "color": other},
    }


def _pill(text: str, *, background: str, color: str, size: int = 14, padding=(6, 14), radius=999):
    return b.stack(
        b.text(text, style={"fontSize": size, "fontWeight": 500, "color": color, "wrap": False}),
        style={"background": background, "radius": radius, "padding": list(padding)},
    )


def _rich_text(line: str, *, size: int, line_px: int, color: str, rich: bool):
    style = {"fontSize": size, "lineHeight": _lh(line_px, size), "color": color}
    if not rich:
        return b.text(line, style=style)
    spans = []
    for kind, token in rich_tokens(line):
        if kind == "link":
            spans.append(b.span(token, color=BILI_SKY, font_size=size, font_weight=500))
        elif kind == "strong":
            spans.append(b.span(token, color=INK_PRIMARY, font_size=size, font_weight=700))
        else:
            spans.append(b.span(token, color=color, font_size=size))
    return b.text(spans=spans, style=style)


def _paragraph_nodes(
    text: str, *, size: int, line_px: int, color: str, max_chars: int, max_paras: int, rich: bool = True
) -> list:
    nodes = []
    for paragraph in paragraphs(text, max_chars=max_chars, max_paras=max_paras):
        if not paragraph:
            nodes.append(b.stack(style={"height": 6}))
        else:
            nodes.append(_rich_text(paragraph, size=size, line_px=line_px, color=color, rich=rich))
    return nodes


def _title(text: str, *, size: int = 25, line_px: int = 35, max_lines: int = 3):
    return b.text(
        one_line(text),
        max_lines=max_lines,
        style={"fontSize": size, "fontWeight": 700, "lineHeight": _lh(line_px, size), "color": INK_PRIMARY},
    )


# --- 顶栏与作者行 ------------------------------------------------------------------------


def _header_pill_text(card: BiliCard, now: datetime | None) -> str:
    if card.card_type == "live_off":
        return live_duration_label(card.live_duration_seconds)
    if card.card_type == "live_on":
        return live_start_label(card.live_started_at, now)
    return ""


def _header(card: BiliCard, palette: Palette, now: datetime | None):
    pill_text = _header_pill_text(card, now)
    return b.stack(
        b.stack(
            b.image(status_icon(card.card_type, palette.accent_badge), fit="contain", style={"width": 46, "height": 46}),
            b.text(
                palette.label,
                style={
                    "fontSize": 32,
                    "fontWeight": 700,
                    "lineHeight": _lh(38, 32),
                    "color": palette.accent_text,
                    "wrap": False,
                },
            ),
            _pill(pill_text, background=palette.pill_bg, color=palette.pill_text) if pill_text else None,
            direction="row",
            style={"align": "center", "gap": 14},
        ),
        b.stack(
            b.image(tv_icon(palette.accent_text), fit="contain", style={"width": 20, "height": 18}),
            b.text(
                "BILIBILI",
                style={
                    "fontSize": 13,
                    "fontWeight": 700,
                    "letterSpacing": 2.2,
                    "color": palette.accent_text,
                    "wrap": False,
                },
            ),
            direction="row",
            style={"align": "center", "gap": 7, "opacity": 0.85},
        ),
        direction="row",
        background=[
            b.gradient_layer(
                [{"color": palette.header_top, "at": 0}, {"color": palette.header_bot, "at": 1}], angle=180
            )
        ],
        style={
            "justify": "between",
            "align": "center",
            "margin": [14, 14, 0, 14],
            "padding": [14, 20, 14, 18],
            "radius": 13,
            "border": _side_borders(4, palette.rail, palette.header_border),
        },
    )


def _author_row(card: BiliCard, palette: Palette, avatar_uri: str | None):
    if avatar_uri:
        avatar = b.stack(
            b.image(avatar_uri, fit="cover", style={"width": 52, "height": 52, "radius": 26}),
            style={
                "width": 56,
                "shrink": 0,
                "height": 56,
                "radius": 28,
                "padding": 2,
                "background": palette.avatar_ring,
                "align": "center",
                "justify": "center",
            },
        )
    else:
        avatar = b.stack(
            b.text(
                (card.author.strip() or "B")[:1],
                style={"fontSize": 24, "fontWeight": 700, "color": palette.accent_text, "wrap": False},
            ),
            style={
                "width": 56,
                "shrink": 0,
                "height": 56,
                "radius": 28,
                "background": palette.avatar_bg,
                "border": {"width": 1.5, "color": palette.avatar_ring},
                "align": "center",
                "justify": "center",
            },
        )
    if card.card_type.startswith("live_"):
        detail = f"直播间 {card.room_id}" if card.room_id else ""
    else:
        detail = f"发布于 {format_time(card.published_at)}" if card.published_at else ""
    return b.stack(
        avatar,
        b.stack(
            b.text(
                one_line(card.author) or "Bilibili",
                max_lines=1,
                style={"fontSize": 22, "fontWeight": 700, "lineHeight": _lh(28, 22), "color": INK_PRIMARY},
            ),
            b.text(
                detail,
                max_lines=1,
                style={"fontSize": 15, "lineHeight": _lh(20, 15), "color": INK_MUTED},
            )
            if detail
            else None,
            style={"gap": 3, "grow": 1},
        ),
        direction="row",
        style={"align": "center", "gap": 14},
    )


# --- 图片 ------------------------------------------------------------------------------


def _missing_image(palette: Palette, *, height: int, label: str = "封面暂不可用", width: int | None = None):
    style: dict[str, Any] = {
        "height": height,
        "background": palette.mat_bg,
        "border": {"width": 1, "color": palette.mat_border},
        "radius": 12 if width is None else 10,
        "align": "center",
        "justify": "center",
        "gap": 10,
    }
    if width is not None:
        style["width"] = width
    return b.stack(
        b.image(missing_image_icon(INK_MUTED), fit="contain", style={"width": 36, "height": 36}),
        b.text(label, style={"fontSize": 16, "color": INK_MUTED}) if label else None,
        style=style,
    )


def _display_height(prepared: assets.PreparedImage, width: int, low: int, high: int) -> int:
    return max(low, min(high, round(width * prepared.height / prepared.width)))


def _single_cover(content: bytes | None, palette: Palette):
    prepared = assets.prepare_full(content)
    if prepared is None:
        return _missing_image(palette, height=MISSING_COVER_HEIGHT)
    height = _display_height(prepared, COVER_WIDTH, COVER_MIN_HEIGHT, COVER_MAX_HEIGHT)
    # 完整保留：contain，不裁切、不圆角、不叠加任何东西。
    return b.stack(
        b.image(prepared.uri, fit="contain", style={"width": COVER_WIDTH, "height": height}),
        style={
            "background": palette.mat_bg,
            "border": {"width": 1, "color": palette.mat_border},
            "radius": 12,
            "padding": 6,
            "align": "center",
            "justify": "center",
        },
    )


def grid_shape(count: int) -> tuple[int, int, int]:
    """(列数, 格宽, 格高)：2 / 4 张两列，3、5–9 张三列。"""
    if count in (2, 4):
        width = (CONTENT_WIDTH - GRID_GAP) // 2
        return 2, width, round(width * (0.72 if count == 2 else 0.66))
    width = (CONTENT_WIDTH - GRID_GAP * 2) // 3
    return 3, width, width


def _gallery(urls: list[str], total: int, images: Mapping[str, bytes], palette: Palette):
    shown = urls[:GRID_MAX_CELLS]
    count = len(shown)
    overflow = max(0, total - count)
    columns, width, height = grid_shape(count)
    cells = []
    for index, url in enumerate(shown):
        last_with_overflow = overflow > 0 and index == count - 1
        uri = assets.prepare_tile(assets.lookup(images, url), width, height, scrim=last_with_overflow)
        cell_style = {"width": width, "height": height, "radius": 10, "border": {"width": 1, "color": TILE_BORDER}}
        if uri is None:
            cell = _missing_image(palette, height=height, width=width, label="")
            if last_with_overflow:
                cell = b.stack(
                    b.text(f"+{overflow}", style={"fontSize": 44, "fontWeight": 700, "color": INK_MUTED, "wrap": False}),
                    style={**cell_style, "background": palette.mat_bg, "align": "center", "justify": "center"},
                )
        elif last_with_overflow:
            cell = b.stack(
                b.text(f"+{overflow}", style={"fontSize": 44, "fontWeight": 700, "color": "#FFFFFF", "wrap": False}),
                background=[b.image_layer(uri, fit="cover")],
                style={**cell_style, "align": "center", "justify": "center"},
            )
        else:
            cell = b.image(uri, fit="cover", style=cell_style)
        cells.append(cell)
    rows = [
        b.stack(*cells[start:start + columns], direction="row", style={"gap": GRID_GAP})
        for start in range(0, count, columns)
    ]
    return b.stack(*rows, style={"gap": GRID_GAP})


# --- 转发引用卡与附加条目 ------------------------------------------------------------------------


def _deleted_quote():
    return b.stack(
        b.stack(
            b.image(quote_icon(INK_MUTED), fit="contain", style={"width": 15, "height": 15}),
            b.text("原动态已失效或作者已删除", style={"fontSize": 16, "color": INK_MUTED}),
            direction="row",
            style={"align": "center", "gap": 8},
        ),
        style={
            "background": DELETED_BG,
            "border": _side_borders(3, DELETED_RAIL, DELETED_BORDER),
            "radius": 12,
            "padding": [14, 18],
        },
    )


def _quote_cover(content: bytes | None):
    prepared = assets.prepare_full(content, max_px=QUOTE_COVER_WIDTH * PIXEL_RATIO)
    if prepared is None:
        return None
    height = _display_height(prepared, QUOTE_COVER_WIDTH, QUOTE_COVER_MIN_HEIGHT, QUOTE_COVER_MAX_HEIGHT)
    return b.stack(
        b.image(prepared.uri, fit="contain", style={"width": QUOTE_COVER_WIDTH, "height": height}),
        style={
            "background": CARD_BG,
            "border": {"width": 1, "color": QUOTE_COVER_BORDER},
            "radius": 10,
            "padding": 5,
            "align": "center",
            "justify": "center",
        },
    )


def _quote(forward: BiliForward, images: Mapping[str, bytes], palette: Palette):
    if forward.deleted:
        return _deleted_quote()
    author = one_line(forward.author)
    header = b.stack(
        b.stack(
            b.image(quote_icon(palette.accent_text), fit="contain", style={"width": 15, "height": 15}),
            b.text(
                f"@{author}" if author else "转发原动态",
                max_lines=1,
                style={"fontSize": 16, "fontWeight": 700, "color": palette.accent_text},
            ),
            direction="row",
            style={"align": "center", "gap": 7, "shrink": 1},
        ),
        _pill(forward.kind, background=palette.pill_bg, color=palette.pill_text, size=12, padding=(3, 10))
        if forward.kind
        else None,
        direction="row",
        style={"justify": "between", "align": "center", "gap": 12},
    )
    title = one_line(forward.title)
    show_title = bool(title) and is_real_title(title, forward.text)
    cover = _quote_cover(assets.lookup(images, forward.cover_url)) if forward.cover_url else None
    return b.stack(
        header,
        _title(title, size=19, line_px=27, max_lines=2) if show_title else None,
        *_paragraph_nodes(forward.text, size=17, line_px=27, color=INK_SECONDARY, max_chars=260, max_paras=6),
        cover,
        style={
            "background": QUOTE_BG,
            "border": _side_borders(4, QUOTE_RAIL, QUOTE_BORDER),
            "radius": 12,
            "padding": [14, 18],
            "gap": 10,
        },
    )


def _attachment(attachment: BiliAttachment):
    style = strip_style(attachment.kind)
    icon = {"bell": bell_icon, "poll": poll_icon}.get(style.icon)
    options = [
        b.stack(
            b.text(f"{index}. {option}", max_lines=1, style={"fontSize": 15, "color": INK_BODY}),
            style={"background": CARD_BG, "border": {"width": 1, "color": style.border}, "radius": 8, "padding": [7, 12]},
        )
        for index, option in enumerate(attachment.options[:4], 1)
    ]
    tag = one_line(attachment.tag)
    meta = one_line(attachment.meta)
    return b.stack(
        b.stack(
            b.image(icon(style.accent), fit="contain", style={"width": 28, "height": 28}) if icon else None,
            b.stack(
                b.stack(
                    b.stack(
                        b.text(tag, style={"fontSize": 12, "fontWeight": 700, "color": style.accent_text, "wrap": False}),
                        style={"background": style.pill_bg, "radius": 6, "padding": [2, 8]},
                    )
                    if tag
                    else None,
                    b.text(
                        one_line(attachment.title),
                        max_lines=1,
                        style={"fontSize": 18, "fontWeight": 700, "color": INK_PRIMARY, "grow": 1, "shrink": 1},
                    ),
                    direction="row",
                    style={"align": "center", "gap": 8},
                ),
                b.text(meta, max_lines=1, style={"fontSize": 14, "color": INK_MUTED}) if meta else None,
                style={"gap": 4, "grow": 1, "shrink": 1},
            ),
            direction="row",
            style={"align": "center", "gap": 12},
        ),
        b.stack(*options, style={"gap": 6, "padding": [4, 0, 0, 0]}) if options else None,
        style={
            "background": style.background,
            "border": _side_borders(4, style.accent, style.border),
            "radius": 12,
            "padding": [14, 16],
            "gap": 8,
        },
    )


# --- 正文 ------------------------------------------------------------------------------


def _forward_of(card: BiliCard) -> tuple[str, BiliForward | None]:
    """(转发评论或正文, 引用的原动态)；旧队列行的转发原文从 description 里拆出来。"""
    if card.forward is not None:
        return card.description, card.forward
    main, legacy = split_legacy_forward(card.description)
    return main, (BiliForward(text=legacy) if legacy else None)


def _dynamic_body(card: BiliCard, images: Mapping[str, bytes], palette: Palette) -> list:
    main, forward = _forward_of(card)
    picture_urls = [url for url in card.image_urls if url]
    has_grid = len(picture_urls) >= 2
    cover_url = card.cover_url or (picture_urls[0] if picture_urls else "")
    quoted_text = forward.text if forward is not None else ""
    show_title = is_real_title(card.title, main, card.description, quoted_text)
    blocks: list = []

    if has_grid or not cover_url:
        # 先文字后图：多图动态、纯文字动态、转发与带附加条目的动态。
        paper = not has_grid and forward is None and card.attachment is None
        compact = has_grid or card.attachment is not None
        text_nodes = []
        if show_title:
            text_nodes.append(_title(card.title, size=24 if compact else 25, line_px=34 if compact else 35))
        if compact:
            body = _paragraph_nodes(main, size=20, line_px=33, color=INK_BODY, max_chars=520, max_paras=12)
        else:
            body = _paragraph_nodes(main, size=21, line_px=35, color=INK_BODY, max_chars=700, max_paras=16)
        if paper and show_title and body:
            text_nodes.append(b.divider(line={"color": "#EFE2E9", "width": 1}))
        text_nodes.extend(body)
        if text_nodes and not paper:
            blocks.append(b.stack(*text_nodes, style={"gap": 7}))
        if has_grid:
            blocks.append(_gallery(picture_urls, max(card.image_count, len(picture_urls)), images, palette))
        if paper and text_nodes:
            # 非转发的纯文字动态：浅粉信纸 + 左侧粉色竖条。
            blocks.append(
                b.stack(
                    *text_nodes,
                    style={
                        "background": PAPER_BG,
                        "border": _side_borders(4, palette.rail, PAPER_BORDER),
                        "radius": 12,
                        "padding": [18, 22],
                        "gap": 8,
                    },
                )
            )
    else:
        # 单图动态：先图后文字，与视频卡同一顺序。
        blocks.append(_single_cover(assets.lookup(images, cover_url), palette))
        if show_title:
            blocks.append(_title(card.title))
        body = _paragraph_nodes(
            main,
            size=17 if show_title else 20,
            line_px=27 if show_title else 33,
            color=INK_SECONDARY if show_title else INK_BODY,
            max_chars=360 if show_title else 520,
            max_paras=8 if show_title else 12,
        )
        if body:
            blocks.append(b.stack(*body, style={"gap": 6}))

    if forward is not None:
        blocks.append(_quote(forward, images, palette))
    if card.attachment is not None:
        blocks.append(_attachment(card.attachment))
    return blocks


def _media_body(card: BiliCard, images: Mapping[str, bytes], palette: Palette) -> list:
    """视频与直播：封面 → 标题 → 简介。"""
    body = _paragraph_nodes(
        card.description, size=17, line_px=27, color=INK_SECONDARY, max_chars=220, max_paras=4, rich=False
    )
    return [
        _single_cover(assets.lookup(images, card.cover_url), palette),
        _title(card.title or ("直播间" if card.card_type.startswith("live_") else "Bilibili")),
        b.stack(*body, style={"gap": 6}) if body else None,
    ]


def _footer(card: BiliCard, palette: Palette):
    left = [f"UID {card.uid}" if card.uid else "", card.item_id]
    total = max(card.image_count, len(card.image_urls))
    if card.card_type == "dynamic" and total >= 2:
        left.append(f"共 {total} 张图")
    meta_left = "  ·  ".join(part for part in left if part) or "哔哩哔哩"
    meta_right = (
        f"状态更新于 {format_time(card.published_at)}"
        if card.published_at and card.card_type.startswith("live_")
        else ""
    )
    url = card.url.strip()
    return b.stack(
        b.divider(line={"color": palette.divider, "width": 1}),
        b.stack(
            b.stack(
                b.text(meta_left, max_lines=1, style={"fontSize": 14, "color": INK_MUTED, "tabularNumbers": True, "shrink": 1}),
                b.text(meta_right, max_lines=1, style={"fontSize": 14, "color": INK_MUTED, "wrap": False})
                if meta_right
                else None,
                direction="row",
                style={"justify": "between", "align": "center", "gap": 12},
            ),
            b.text(url, max_lines=1, style={"fontSize": 14, "color": palette.link_color}) if url else None,
            style={"gap": 5, "padding": [12, 0, 0, 0]},
        ),
    )


def bili_card_document(
    card: BiliCard, images: Mapping[str, bytes] | None = None, *, now: datetime | None = None
) -> PortableDocument:
    """整张卡的文档；``images`` 是 {卡片上的图片地址: 字节}，缺的图显示占位。"""
    images = images or {}
    palette = palette_for(card.card_type)
    avatar_uri = assets.prepare_avatar(assets.lookup(images, card.avatar_url))
    body = (
        _dynamic_body(card, images, palette)
        if card.card_type == "dynamic"
        else _media_body(card, images, palette)
    )
    shell = b.stack(
        _header(card, palette, now),
        b.stack(
            _author_row(card, palette, avatar_uri),
            *body,
            _footer(card, palette),
            style={"padding": [22, CONTENT_PADDING_X, 24, CONTENT_PADDING_X], "gap": 18},
        ),
        style={
            "background": CARD_BG,
            "radius": 20,
            "border": {"width": 1, "color": palette.card_border},
            "shadow": "sm",
        },
    )
    return b.document(
        b.stack(shell, style={"padding": OUTER_PADDING}),
        title=f"Bilibili {card.card_type}",
        locale="zh-CN",
        background=[
            b.gradient_layer([{"color": palette.outer_top, "at": 0}, {"color": palette.outer_bot, "at": 1}], angle=165)
        ],
    )


async def render_bili_card(
    card: BiliCard, images: Mapping[str, bytes] | None = None, *, now: datetime | None = None
) -> bytes:
    """用给定的图片字节出图；图片的解码与缩放在线程里做。"""
    document = await asyncio.to_thread(bili_card_document, card, images or {}, now=now)
    return await render_png(document, theme=theme(), profile=profile(), label=f"bilibili {card.card_type}")


async def draw_bili_card(card: BiliCard) -> bytes:
    """取图并出图。图片缺失只显示占位；出图服务不可用时抛 ``RenderUnavailable`` / ``RenderError``。"""
    return await render_bili_card(card, await assets.fetch_card_images(card))
