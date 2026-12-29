"""Unified Afterglow Frame renderer for Tibo Radar cards and plain-text fallbacks.

Replaces the three legacy Pillow renderers with one cohesive Obsidian Telemetry
design system rendered through ``otae_bot.infrastructure.rendering.afterglow``.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence
from zoneinfo import ZoneInfo

from afterglow_frame import BrandTheme, PortableDocument
from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering.afterglow import local_src, render_png, svg_uri

from .client import TIBO_HANDLE
from .models import (
    EVENT_CONFIRMED,
    EVENT_EXPECTED_WINDOW,
    EVENT_OBSERVED,
    EVENT_OFFICIAL_ANNOUNCEMENT,
    EVENT_REJECTED,
    EVENT_SUSPECTED,
    RELEVANCE_DIRECT,
    RELEVANCE_INDIRECT,
    RadarAlertItem,
    ResetEvent,
    SourceState,
    TiboPost,
)
from .service import RadarStatus, TiboRadarService


CARD_WIDTH = 1040
PIXEL_RATIO = 2
REPO_ROOT = Path(__file__).resolve().parents[2]
AVATAR_REL = Path("assets/image/tibo/tibo-x-avatar.jpg")

# Obsidian Telemetry palette
BG_CANVAS = "#0b1017"
BG_SURFACE = "#111824"
BG_ELEVATED = "#162030"
BG_INSET = "#0e1520"
BORDER_SUBTLE = "#1f2c3f"
BORDER_STRONG = "#2a3b54"
TEXT_PRIMARY = "#edf3fa"
TEXT_SECONDARY = "#a6bad0"
TEXT_MUTED = "#6d8299"

TONE_PALETTE: dict[str, dict[str, str]] = {
    "ok": {
        "fg": "#34d399",
        "bg": "rgba(52, 211, 153, 0.14)",
        "border": "rgba(52, 211, 153, 0.34)",
        "glow": "#10b981",
    },
    "warn": {
        "fg": "#fbbf24",
        "bg": "rgba(251, 191, 36, 0.15)",
        "border": "rgba(251, 191, 36, 0.36)",
        "glow": "#f59e0b",
    },
    "info": {
        "fg": "#38bdf8",
        "bg": "rgba(56, 189, 248, 0.14)",
        "border": "rgba(56, 189, 248, 0.34)",
        "glow": "#0ea5e9",
    },
    "bad": {
        "fg": "#f87171",
        "bg": "rgba(248, 113, 113, 0.14)",
        "border": "rgba(248, 113, 113, 0.34)",
        "glow": "#ef4444",
    },
    "idle": {
        "fg": "#94a3b8",
        "bg": "rgba(148, 163, 184, 0.13)",
        "border": "rgba(148, 163, 184, 0.28)",
        "glow": "#64748b",
    },
}


@lru_cache(maxsize=1)
def _theme() -> BrandTheme:
    return BrandTheme.model_validate(
        {
            "version": 1,
            "id": "tibo-obsidian-telemetry",
            "tokens": {
                "colors": {
                    "background": BG_CANVAS,
                    "surface": BG_SURFACE,
                    "surfaceMuted": BG_ELEVATED,
                    "text": TEXT_PRIMARY,
                    "textMuted": TEXT_MUTED,
                    "border": BORDER_SUBTLE,
                    "primary": "#38bdf8",
                    "label": BG_ELEVATED,
                    "onLabel": TEXT_PRIMARY,
                    "info": "#38bdf8",
                    "success": "#34d399",
                    "warning": "#fbbf24",
                    "danger": "#f87171",
                },
                "spaces": {"none": 0, "xs": 4, "sm": 8, "md": 16, "lg": 24, "xl": 32},
                "radii": {"none": 0, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 20, "full": 999},
                "shadows": {"none": "none", "sm": "none", "md": "none", "lg": "none"},
                "fonts": {
                    "families": {
                        "body": "HarmonyOS Sans SC",
                        "heading": "HarmonyOS Sans SC",
                        "number": "HarmonyOS Sans SC",
                        "mono": "HarmonyOS Sans SC",
                        "code": "HarmonyOS Sans SC",
                    },
                    "sizes": {"xs": 12, "sm": 14, "md": 16, "lg": 20, "xl": 28},
                    "weights": {"normal": 400, "medium": 500, "bold": 700},
                    "lineHeights": {"tight": 1.15, "normal": 1.4, "loose": 1.6},
                },
            },
        }
    )


def _profile(width: int = CARD_WIDTH) -> dict[str, Any]:
    return {
        "id": "tibo-radar",
        "logicalWidth": width,
        "maxWidth": width,
        "contentPadding": 0,
        "typographyScale": 1,
        "spacingScale": 1,
        "pixelRatio": PIXEL_RATIO,
    }


def _tz(name: str):
    try:
        return ZoneInfo(name)
    except Exception:
        try:
            import pytz

            return pytz.timezone(name)
        except Exception:
            return timezone.utc


def _bjt() -> Any:
    return _tz("Asia/Shanghai")


def _pt() -> Any:
    return _tz("America/Los_Angeles")


def fmt_bjt(value: datetime | None, *, with_year: bool = False) -> str:
    if value is None:
        return "--"
    local = value.astimezone(_bjt())
    return local.strftime("%Y-%m-%d %H:%M" if with_year else "%m-%d %H:%M")


def fmt_pt_now(now: datetime | None = None) -> tuple[str, str]:
    current = (now or datetime.now(timezone.utc)).astimezone(_pt())
    hour = current.hour
    phase = "休息时段" if hour < 7 or hour >= 23 else ("工作时段" if hour < 18 else "晚间时段")
    return current.strftime("%H:%M %Z"), phase


def _clip(text: str, limit: int) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip() + "…"


def _tone_for_event(status: str) -> str:
    return {
        EVENT_CONFIRMED: "ok",
        EVENT_OBSERVED: "info",
        EVENT_EXPECTED_WINDOW: "warn",
        EVENT_OFFICIAL_ANNOUNCEMENT: "warn",
        EVENT_SUSPECTED: "info",
        EVENT_REJECTED: "bad",
    }.get(status, "idle")


def _tone_for_relevance(relevance: str) -> str:
    if relevance == RELEVANCE_DIRECT:
        return "warn"
    if relevance == RELEVANCE_INDIRECT:
        return "info"
    return "idle"


@lru_cache(maxsize=1)
def _avatar_src() -> str | None:
    if (REPO_ROOT / AVATAR_REL).is_file():
        try:
            return local_src(AVATAR_REL)
        except ValueError:
            return None
    return None


def _style(**values: Any) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v is not None}


def _row(*children: Any, gap: float = 0, align: str = "center", wrap: bool | None = None, **style: Any):
    valid = [c for c in children if c is not None]
    return b.stack(*valid, direction="row", wrap=wrap, style=_style(gap=gap, align=align, **style))


def _col(*children: Any, gap: float = 0, align: str | None = None, **style: Any):
    valid = [c for c in children if c is not None]
    return b.stack(*valid, direction="column", style=_style(gap=gap, align=align, **style))


def _spacer():
    return b.stack(style={"grow": 1})


def _pill(
    label: str,
    *,
    tone: str = "idle",
    font_size: float = 12,
    weight: int = 700,
    px: float = 10,
    py: float = 4,
):
    pal = TONE_PALETTE.get(tone, TONE_PALETTE["idle"])
    return b.stack(
        b.text(
            label,
            max_lines=1,
            style={
                "font_size": font_size,
                "font_weight": weight,
                "color": pal["fg"],
                "line_height": 1.15,
            },
        ),
        style={
            "background": pal["bg"],
            "border": {"width": 1, "color": pal["border"]},
            "radius": 999,
            "padding": [py, px],
            "shrink": 0,
        },
    )


def _dot(color: str, size: float = 8):
    return b.stack(style={"width": size, "height": size, "radius": size / 2, "background": color, "shrink": 0})


def _section_head(title: str, trailing: str = "", *, dot_tone: str | None = None):
    left_parts: list[Any] = []
    if dot_tone:
        left_parts.append(_dot(TONE_PALETTE.get(dot_tone, TONE_PALETTE["idle"])["fg"], 8))
    left_parts.append(
        b.text(title, style={"font_size": 16, "font_weight": 700, "color": TEXT_PRIMARY, "line_height": 1.2})
    )
    right = (
        b.text(trailing, style={"font_size": 12, "font_weight": 500, "color": TEXT_MUTED, "line_height": 1.2})
        if trailing
        else None
    )
    return _row(_row(*left_parts, gap=8), _spacer(), right, align="center", margin=[0, 0, 10, 0])


def _radar_scope_svg(tone: str, *, active_count: int = 0) -> str:
    pal = TONE_PALETTE.get(tone, TONE_PALETTE["idle"])
    accent = pal["fg"]
    # Deterministic blip coordinates on concentric rings
    blips_spec = [
        (78, 36, 4.2, 1.0),
        (38, 44, 3.2, 0.72),
        (72, 78, 2.8, 0.50),
        (44, 82, 2.4, 0.35),
    ]
    shown = blips_spec[: max(1, min(len(blips_spec), active_count or 1))]
    blip_nodes = []
    for cx, cy, r, op in shown:
        blip_nodes.append(f'<circle cx="{cx}" cy="{cy}" r="{r * 2.1:.1f}" fill="{accent}" fill-opacity="{op * 0.22:.2f}"/>')
        blip_nodes.append(f'<circle cx="{cx}" cy="{cy}" r="{r:.1f}" fill="{accent}" fill-opacity="{op:.2f}"/>')
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="112" height="112" viewBox="0 0 112 112">'
        "<defs>"
        '<radialGradient id="g" cx="50%" cy="50%" r="50%">'
        f'<stop offset="0%" stop-color="{accent}" stop-opacity="0.22"/>'
        f'<stop offset="100%" stop-color="{accent}" stop-opacity="0"/>'
        "</radialGradient>"
        "</defs>"
        '<circle cx="56" cy="56" r="52" fill="#0d1520" stroke="#243449" stroke-width="1.5"/>'
        '<circle cx="56" cy="56" r="50" fill="url(#g)"/>'
        '<circle cx="56" cy="56" r="36" fill="none" stroke="#223246" stroke-width="1" stroke-dasharray="3 3"/>'
        '<circle cx="56" cy="56" r="20" fill="none" stroke="#223246" stroke-width="1"/>'
        '<line x1="56" y1="6" x2="56" y2="106" stroke="#1c2a3b" stroke-width="1"/>'
        '<line x1="6" y1="56" x2="106" y2="56" stroke="#1c2a3b" stroke-width="1"/>'
        f'<path d="M56 56 L56 8 A48 48 0 0 1 97 32 Z" fill="{accent}" fill-opacity="0.16"/>'
        f'<line x1="56" y1="56" x2="97" y2="32" stroke="{accent}" stroke-width="1.6" stroke-opacity="0.75"/>'
        + "".join(blip_nodes)
        + f'<circle cx="56" cy="56" r="3.5" fill="{accent}"/>'
        "</svg>"
    )
    return svg_uri(svg)


def _heatmap_28d_svg(daily_28d: Sequence[dict[str, Any]]) -> str:
    """28-day reset rhythm strip (4 weeks x 7 days) in crisp SVG."""

    cols = 7
    rows = 4
    cell = 26
    gap = 6
    pad_l = 6
    pad_t = 20
    w = pad_l * 2 + cols * cell + (cols - 1) * gap
    h = pad_t + rows * cell + (rows - 1) * gap + 24

    items = list(daily_28d[-28:])
    while len(items) < 28:
        items.insert(0, {"date": "", "count": 0, "confirmed": 0, "observed": 0})

    rects: list[str] = []
    # Week labels at top
    first_date = items[0]["date"][5:] if items[0]["date"] else ""
    last_date = items[-1]["date"][5:] if items[-1]["date"] else ""
    rects.append(
        f'<text x="{pad_l}" y="12" fill="#6d8299" font-size="10" font-family="HarmonyOS Sans SC">{first_date}</text>'
    )
    rects.append(
        f'<text x="{w - pad_l}" y="12" text-anchor="end" fill="#9cb1c9" font-size="10" font-family="HarmonyOS Sans SC">{last_date}（今日）</text>'
    )

    for idx, day in enumerate(items):
        r = idx // cols
        c = idx % cols
        x = pad_l + c * (cell + gap)
        y = pad_t + r * (cell + gap)
        cnt = int(day.get("count") or 0)
        confirmed = int(day.get("confirmed") or 0)
        if cnt == 0:
            fill = "#162030"
            stroke = "#202e42"
            text_fill = "#4c627a"
        elif confirmed > 0:
            fill = "#10b981" if cnt == 1 else "#34d399"
            stroke = "#34d399"
            text_fill = "#042016"
        else:
            fill = "#0ea5e9" if cnt == 1 else "#38bdf8"
            stroke = "#38bdf8"
            text_fill = "#061b29"
        is_today = idx == len(items) - 1
        if is_today and cnt == 0:
            stroke = "#fbbf24"
        day_num = day["date"][-2:] if day.get("date") else ""
        rects.append(
            f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="6" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>'
        )
        if day_num:
            rects.append(
                f'<text x="{x + cell / 2:.1f}" y="{y + 16.5:.1f}" text-anchor="middle" fill="{text_fill}" '
                f'font-size="10" font-weight="{"700" if cnt else "500"}" font-family="HarmonyOS Sans SC">{day_num}</text>'
            )

    ly = h - 6
    rects.append(f'<rect x="{pad_l}" y="{ly - 8}" width="10" height="10" rx="3" fill="#10b981"/>')
    rects.append(
        f'<text x="{pad_l + 15}" y="{ly}" fill="#8ba2ba" font-size="10" font-family="HarmonyOS Sans SC">官方确认</text>'
    )
    rects.append(f'<rect x="{pad_l + 70}" y="{ly - 8}" width="10" height="10" rx="3" fill="#0ea5e9"/>')
    rects.append(
        f'<text x="{pad_l + 85}" y="{ly}" fill="#8ba2ba" font-size="10" font-family="HarmonyOS Sans SC">实测重置</text>'
    )
    rects.append(f'<rect x="{pad_l + 140}" y="{ly - 8}" width="10" height="10" rx="3" fill="#162030" stroke="#243449"/>')
    rects.append(
        f'<text x="{pad_l + 155}" y="{ly}" fill="#8ba2ba" font-size="10" font-family="HarmonyOS Sans SC">无记录</text>'
    )

    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">{"".join(rects)}</svg>'
    return svg_uri(svg)


def _hours_bar_svg(beijing_hour_counts: dict[int, int]) -> str:
    """24-hour Beijing time distribution bar chart in SVG."""

    w = 640
    h = 166
    pad_l = 12
    pad_r = 12
    pad_t = 18
    pad_b = 26
    chart_w = w - pad_l - pad_r
    chart_h = h - pad_t - pad_b
    max_cnt = max(beijing_hour_counts.values(), default=0)
    bar_slot = chart_w / 24.0
    bar_w = max(8.0, bar_slot - 4.5)

    nodes: list[str] = []
    # Horizontal baseline & mid guide
    base_y = pad_t + chart_h
    mid_y = pad_t + chart_h * 0.5
    nodes.append(f'<line x1="{pad_l}" y1="{mid_y:.1f}" x2="{w - pad_r}" y2="{mid_y:.1f}" stroke="#1c2a3b" stroke-width="1" stroke-dasharray="3 3"/>')
    nodes.append(f'<line x1="{pad_l}" y1="{base_y:.1f}" x2="{w - pad_r}" y2="{base_y:.1f}" stroke="#26364c" stroke-width="1"/>')

    for hour in range(24):
        cnt = int(beijing_hour_counts.get(hour, 0) or 0)
        x = pad_l + hour * bar_slot + (bar_slot - bar_w) / 2
        if max_cnt > 0 and cnt > 0:
            bh = max(6.0, (cnt / max_cnt) * (chart_h - 6))
            y = base_y - bh
            ratio = cnt / max_cnt
            fill = "#fbbf24" if ratio >= 0.8 else ("#34d399" if ratio >= 0.45 else "#38bdf8")
            nodes.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="3" fill="{fill}"/>')
            if ratio >= 0.75 or cnt == max_cnt:
                nodes.append(
                    f'<text x="{x + bar_w / 2:.1f}" y="{y - 4:.1f}" text-anchor="middle" fill="{fill}" '
                    f'font-size="9.5" font-weight="700" font-family="HarmonyOS Sans SC">{cnt}</text>'
                )
        else:
            nodes.append(f'<rect x="{x:.1f}" y="{base_y - 3:.1f}" width="{bar_w:.1f}" height="3" rx="1.5" fill="#1b2636"/>')

        if hour in (0, 6, 12, 18, 23):
            nodes.append(
                f'<text x="{x + bar_w / 2:.1f}" y="{h - 7}" text-anchor="middle" fill="#6d8299" '
                f'font-size="10" font-family="HarmonyOS Sans SC">{hour:02d}</text>'
            )

    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">{"".join(nodes)}</svg>'
    return svg_uri(svg)


def _header_banner(
    *,
    kicker: str,
    title: str,
    subtitle: str,
    tone: str,
    status_pill: str,
    right_extra: Any = None,
    active_blips: int = 1,
):
    pal = TONE_PALETTE.get(tone, TONE_PALETTE["idle"])
    avatar = _avatar_src()
    avatar_node = (
        b.image(avatar, alt="Tibo", fit="cover", style={"width": 44, "height": 44, "radius": 22})
        if avatar
        else b.stack(
            b.text("T", style={"font_size": 20, "font_weight": 700, "color": TEXT_PRIMARY}),
            style={"width": 44, "height": 44, "radius": 22, "background": "#1f2e42", "align": "center", "justify": "center"},
        )
    )
    kicker_row = _row(
        _dot(pal["fg"], 7),
        b.text(kicker, style={"font_size": 12, "font_weight": 700, "color": pal["fg"], "letter_spacing": 1.2}),
        _pill(status_pill, tone=tone, font_size=11.5, px=9, py=2.5),
        gap=8,
        align="center",
    )
    left = _col(
        kicker_row,
        b.text(title, style={"font_size": 28, "font_weight": 700, "color": TEXT_PRIMARY, "line_height": 1.18}),
        b.text(subtitle, style={"font_size": 13.5, "font_weight": 500, "color": TEXT_SECONDARY, "line_height": 1.35})
        if subtitle
        else None,
        gap=8,
        min_width=0,
        grow=1,
    )
    right = _row(
        right_extra,
        b.image(_radar_scope_svg(tone, active_count=active_blips), fit="contain", style={"width": 92, "height": 92, "shrink": 0}),
        gap=14,
        align="center",
        shrink=0,
    )
    return b.stack(
        _row(
            b.stack(
                avatar_node,
                style={
                    "padding": 2,
                    "radius": 25,
                    "border": {"width": 1.5, "color": pal["border"]},
                    "background": BG_INSET,
                    "shrink": 0,
                },
            ),
            left,
            right,
            gap=16,
            align="center",
        ),
        style={
            "padding": [24, 28, 22, 28],
            "border": {"bottom": {"width": 1, "color": BORDER_SUBTLE}},
        },
        background=[
            b.gradient_layer([{"color": "#111c2b", "at": 0}, {"color": "#0b1017", "at": 1}], angle=135),
        ],
    )


def _kpi_tile(label: str, value: str, *, note: str = "", tone: str = "idle"):
    pal = TONE_PALETTE.get(tone, TONE_PALETTE["idle"])
    return _col(
        b.text(label, style={"font_size": 12, "font_weight": 500, "color": TEXT_MUTED, "line_height": 1.2}),
        b.text(
            value,
            max_lines=1,
            style={
                "font_size": 22,
                "font_weight": 700,
                "color": pal["fg"] if tone != "idle" else TEXT_PRIMARY,
                "line_height": 1.2,
                "tabular_numbers": True,
            },
        ),
        b.text(note, max_lines=1, style={"font_size": 11.5, "font_weight": 500, "color": TEXT_MUTED, "line_height": 1.25})
        if note
        else None,
        gap=5,
        grow=1,
        width=0,
        min_width=0,
        padding=[14, 16],
        radius=12,
        background=BG_SURFACE,
        border={"width": 1, "color": BORDER_SUBTLE},
    )


def _source_pills(source_names: Iterable[str]) -> list[Any]:
    return [
        b.stack(
            b.text(
                TiboRadarService.source_label(name),
                max_lines=1,
                style={"font_size": 11, "font_weight": 500, "color": TEXT_SECONDARY, "line_height": 1.1},
            ),
            style={
                "padding": [2.5, 8],
                "radius": 6,
                "background": "rgba(148,163,184,0.10)",
                "border": {"width": 1, "color": BORDER_SUBTLE},
                "shrink": 0,
            },
        )
        for name in source_names
    ]


def _post_card(post: TiboPost, *, compact: bool = False, event: ResetEvent | None = None):
    rel_tone = _tone_for_relevance(post.relevance)
    accent = TONE_PALETTE[_tone_for_event(event.status) if event else rel_tone]["fg"]

    badges: list[Any] = [_pill(TiboRadarService.relevance_label(post.relevance), tone=rel_tone, font_size=11.5, px=9, py=2.5)]
    if event is not None:
        badges.append(
            _pill(
                TiboRadarService.event_label(event.status),
                tone=_tone_for_event(event.status),
                font_size=11.5,
                px=9,
                py=2.5,
            )
        )

    head = _row(
        _row(*badges, gap=6, align="center"),
        b.text(
            f"@{TIBO_HANDLE} · {fmt_bjt(post.source_time or post.first_seen_at)} 北京时间",
            max_lines=1,
            style={"font_size": 12, "font_weight": 500, "color": TEXT_MUTED, "tabular_numbers": True},
        ),
        _spacer(),
        _row(*_source_pills(post.source_names), gap=6, align="center"),
        gap=10,
        align="center",
    )

    body_nodes: list[Any] = []
    if post.translation:
        body_nodes.append(
            b.text(
                _clip(post.translation, 220 if compact else 420),
                style={"font_size": 15.5 if not compact else 14.5, "font_weight": 600, "color": TEXT_PRIMARY, "line_height": 1.48},
            )
        )
    if post.text:
        original_box = b.stack(
            b.text(
                _clip(post.text, 220 if compact else 420),
                style={
                    "font_size": 13.5 if post.translation else 15,
                    "font_weight": 400 if post.translation else 600,
                    "color": TEXT_SECONDARY if post.translation else TEXT_PRIMARY,
                    "line_height": 1.45,
                },
            ),
            style={
                "padding": [9, 12],
                "radius": 8,
                "background": BG_INSET,
                "border": {"left": {"width": 2.5, "color": accent}},
            },
        )
        body_nodes.append(original_box)

    if post.analysis:
        body_nodes.append(
            _row(
                b.text("解读", style={"font_size": 11.5, "font_weight": 700, "color": "#38bdf8", "shrink": 0}),
                b.text(
                    _clip(post.analysis, 160 if compact else 280),
                    style={"font_size": 13, "font_weight": 400, "color": TEXT_SECONDARY, "line_height": 1.45, "grow": 1, "min_width": 0},
                ),
                gap=8,
                align="start",
                padding=[8, 12],
                radius=8,
                background="rgba(56, 189, 248, 0.06)",
                border={"width": 1, "color": "rgba(56, 189, 248, 0.16)"},
            )
        )

    if event is not None and (event.window_label or event.window_end):
        win_parts = [event.window_label] if event.window_label else []
        if event.window_start and event.window_end:
            win_parts.append(f"北京时间 {fmt_bjt(event.window_start)} – {fmt_bjt(event.window_end)}")
        elif event.window_end:
            win_parts.append(f"预计截止 {fmt_bjt(event.window_end)} 北京时间")
        body_nodes.append(
            _row(
                b.text("预计窗口", style={"font_size": 11.5, "font_weight": 700, "color": "#fbbf24", "shrink": 0}),
                b.text(" · ".join(win_parts), style={"font_size": 12.5, "font_weight": 500, "color": TEXT_PRIMARY}),
                gap=8,
                align="center",
                padding=[7, 12],
                radius=8,
                background="rgba(251, 191, 36, 0.08)",
                border={"width": 1, "color": "rgba(251, 191, 36, 0.24)"},
            )
        )

    if not compact and post.phrases:
        chips = [item.strip() for item in post.phrases.split("·") if item.strip()][:5]
        if chips:
            body_nodes.append(
                _row(
                    *[
                        b.stack(
                            b.text(chip, style={"font_size": 11.5, "font_weight": 500, "color": "#fbbf24"}),
                            style={
                                "padding": [2.5, 8],
                                "radius": 6,
                                "background": "rgba(251, 191, 36, 0.09)",
                                "border": {"width": 1, "color": "rgba(251, 191, 36, 0.22)"},
                            },
                        )
                        for chip in chips
                    ],
                    gap=6,
                    wrap=True,
                )
            )

    return _col(
        head,
        *body_nodes,
        gap=10,
        padding=[15, 18],
        radius=14,
        background=BG_SURFACE,
        border={
            "top": {"width": 1, "color": BORDER_SUBTLE},
            "right": {"width": 1, "color": BORDER_SUBTLE},
            "bottom": {"width": 1, "color": BORDER_SUBTLE},
            "left": {"width": 3, "color": accent},
        },
    )


def _event_row_card(event: ResetEvent, *, now: datetime):
    tone = _tone_for_event(event.status)
    pal = TONE_PALETTE[tone]
    at = event.effective_at or event.announced_at
    headline = event.localized_summary or event.summary or "暂无摘要"

    meta_parts = [fmt_bjt(at, with_year=True) + " 北京时间"]
    if at:
        meta_parts.append(f"{TiboRadarService.duration_since(event, now=now)}前")
    scope_map = {"global": "全局", "plus": "Plus", "pro": "Pro", "team": "Team"}
    source_map = {
        "Live radar feed": "实时信号",
        "Operator observation": "站长实测",
        "Operator observed": "站长实测",
        "Verified archive": "官方归档",
        "Official confirmed": "官方确认",
    }
    if event.scope:
        meta_parts.append(scope_map.get(event.scope.lower(), event.scope))
    if event.source_label:
        meta_parts.append(source_map.get(event.source_label, event.source_label))

    rows: list[Any] = [
        _row(
            _pill(TiboRadarService.event_label(event.status), tone=tone, font_size=11.5, px=9, py=2.5),
            b.text(" · ".join(meta_parts), max_lines=1, style={"font_size": 12, "color": TEXT_MUTED, "tabular_numbers": True}),
            gap=10,
            align="center",
        ),
        b.text(
            _clip(headline, 240),
            style={"font_size": 14.5, "font_weight": 600, "color": TEXT_PRIMARY, "line_height": 1.45},
        ),
    ]
    if event.localized_summary and event.summary and event.localized_summary != event.summary:
        rows.append(
            b.text(
                _clip(event.summary, 200),
                style={"font_size": 12.5, "font_weight": 400, "color": TEXT_MUTED, "line_height": 1.4},
            )
        )
    if event.window_label or event.window_end:
        win = event.window_label or ""
        if event.window_end:
            win = f"{win}（截止 {fmt_bjt(event.window_end)} 北京时间）" if win else f"截止 {fmt_bjt(event.window_end)} 北京时间"
        rows.append(
            b.text(f"预计窗口：{win}", style={"font_size": 12, "font_weight": 500, "color": "#fbbf24"})
        )

    return _col(
        *rows,
        gap=7,
        padding=[13, 16],
        radius=12,
        background=BG_SURFACE,
        border={
            "top": {"width": 1, "color": BORDER_SUBTLE},
            "right": {"width": 1, "color": BORDER_SUBTLE},
            "bottom": {"width": 1, "color": BORDER_SUBTLE},
            "left": {"width": 3, "color": pal["fg"]},
        },
    )


def _footer_bar(source_states: Sequence[SourceState], *, hint: str = "", page: str = ""):
    dots: list[Any] = []
    for state in source_states:
        ok = state.last_success_at is not None and not state.last_error
        partial = state.last_success_at is not None and bool(state.last_error or state.stale)
        tone = "ok" if ok else ("warn" if partial else "bad")
        dots.append(
            _row(
                _dot(TONE_PALETTE[tone]["fg"], 7),
                b.text(
                    TiboRadarService.source_label(state.source_name),
                    style={"font_size": 11.5, "font_weight": 500, "color": TEXT_SECONDARY},
                ),
                gap=5,
                align="center",
            )
        )
    if not dots:
        dots.append(b.text("尚无数据源记录", style={"font_size": 11.5, "color": TEXT_MUTED}))

    right_parts: list[Any] = []
    if hint:
        right_parts.append(b.text(hint, style={"font_size": 11.5, "color": TEXT_MUTED}))
    if page:
        right_parts.append(_pill(f"第 {page} 页", tone="idle", font_size=11, px=8, py=2))

    return _row(
        _row(*dots, gap=14, align="center"),
        _spacer(),
        _row(*right_parts, gap=10, align="center"),
        align="center",
        padding=[14, 28, 18, 28],
        border={"top": {"width": 1, "color": BORDER_SUBTLE}},
        background=BG_INSET,
    )


def _wrap_document(title: str, *sections: Any) -> PortableDocument:
    root = _col(*sections, gap=0, background=BG_CANVAS)
    return b.document(root, title=title, locale="zh-CN", background=[b.color_layer(BG_CANVAS)])


# ---------------------------------------------------------------------------
# Card 1: Overview
# ---------------------------------------------------------------------------

def build_overview_document(
    *,
    status: RadarStatus,
    latest_completed: ResetEvent | None,
    stats: dict[str, Any],
    posts: Sequence[TiboPost],
    source_states: Sequence[SourceState],
    now: datetime | None = None,
) -> PortableDocument:
    now = now or datetime.now(timezone.utc)
    pt_time, pt_phase = fmt_pt_now(now)

    online_count = sum(1 for s in source_states if s.last_success_at is not None and not s.last_error)
    total_sources = len(source_states)

    hero_subtitle_parts = [status.detail]
    if status.event and (status.event.localized_summary or status.event.summary):
        hero_subtitle_parts.append(_clip(status.event.localized_summary or status.event.summary, 90))
    hero_subtitle = " · ".join(p for p in hero_subtitle_parts if p)

    pt_badge = _col(
        b.text("Tibo 当地时间", style={"font_size": 11, "color": TEXT_MUTED}),
        b.text(pt_time, style={"font_size": 15, "font_weight": 700, "color": TEXT_PRIMARY, "tabular_numbers": True}),
        b.text(pt_phase, style={"font_size": 11.5, "color": TEXT_SECONDARY}),
        gap=2,
        align="end",
    )

    header = _header_banner(
        kicker="TIBO RESET RADAR",
        title=status.label,
        subtitle=hero_subtitle,
        tone=status.tone,
        status_pill="活跃信号" if status.active else "静默值守",
        right_extra=pt_badge,
        active_blips=max(1, len(posts)),
    )

    # KPI Strip
    since_text = TiboRadarService.duration_since(latest_completed, now=now) if latest_completed else "--"
    since_note = (
        f"{TiboRadarService.event_label(latest_completed.status)} · {fmt_bjt(latest_completed.effective_at or latest_completed.announced_at)}"
        if latest_completed
        else "暂无已完成记录"
    )
    count_30d = int(stats.get("count_30d") or 0)
    count_7d = int(stats.get("count_7d") or 0)
    median_h = stats.get("median_interval_hours")
    latest_h = stats.get("latest_interval_hours")
    interval_val = f"{median_h:.1f} 小时" if isinstance(median_h, (int, float)) else "--"
    interval_note = f"最近间隔 {latest_h:.1f} 小时" if isinstance(latest_h, (int, float)) else "样本不足"
    src_val = f"{online_count} / {total_sources}" if total_sources else "--"
    src_tone = "ok" if total_sources and online_count == total_sources else ("warn" if online_count > 0 else "bad")
    src_note = "多源在线" if src_tone == "ok" else ("部分源降级/待恢复" if online_count > 0 else "暂无可用源")

    kpi_row = _row(
        _kpi_tile("距上次完成重置", since_text, note=since_note, tone="ok" if latest_completed else "idle"),
        _kpi_tile("近 30 天重置", f"{count_30d} 次", note=f"近 7 天 {count_7d} 次 · 累计 {stats.get('sample_count', 0)} 次", tone="info"),
        _kpi_tile("中位重置间隔", interval_val, note=interval_note, tone="warn" if median_h else "idle"),
        _kpi_tile("采集源健康", src_val, note=src_note, tone=src_tone),
        gap=12,
        align="stretch",
    )

    # Active Window Callout if applicable
    window_callout = None
    if status.event and (status.event.window_label or status.event.window_end):
        ev = status.event
        win_desc = ev.window_label or "预计重置窗口"
        if ev.window_start and ev.window_end:
            win_range = f"北京时间 {fmt_bjt(ev.window_start)} 至 {fmt_bjt(ev.window_end)}"
        elif ev.window_end:
            win_range = f"预计截止：北京时间 {fmt_bjt(ev.window_end)}"
        else:
            win_range = ""
        window_callout = _row(
            _pill(TiboRadarService.event_label(ev.status), tone=_tone_for_event(ev.status), font_size=12, px=10, py=3),
            _col(
                b.text(f"{win_desc} · {win_range}" if win_range else win_desc, style={"font_size": 14, "font_weight": 700, "color": TEXT_PRIMARY}),
                b.text(_clip(ev.localized_summary or ev.summary, 140), style={"font_size": 12.5, "color": TEXT_SECONDARY}),
                gap=3,
                min_width=0,
                grow=1,
            ),
            gap=12,
            align="center",
            padding=[13, 16],
            radius=12,
            background="rgba(251, 191, 36, 0.08)",
            border={"width": 1, "color": "rgba(251, 191, 36, 0.30)"},
        )

    # Analytics Row: 28-day Rhythm Heatmap + 24h Beijing Distribution
    heatmap_panel = _col(
        _section_head("近 28 天重置节奏", "北京时间", dot_tone="ok"),
        b.image(_heatmap_28d_svg(stats.get("daily_28d") or []), fit="contain", style={"width": 230, "height": 166}),
        padding=[16, 18],
        radius=14,
        background=BG_SURFACE,
        border={"width": 1, "color": BORDER_SUBTLE},
        shrink=0,
    )
    hours_panel = _col(
        _section_head("重置高发时段分布", "北京时间 00–23 时", dot_tone="warn"),
        b.image(_hours_bar_svg(stats.get("beijing_hour_counts") or {}), fit="contain", style={"width": 640, "height": 166}),
        padding=[16, 18],
        radius=14,
        background=BG_SURFACE,
        border={"width": 1, "color": BORDER_SUBTLE},
        grow=1,
        min_width=0,
    )
    analytics_row = _row(heatmap_panel, hours_panel, gap=14, align="stretch")

    # Latest Reset-Related Posts
    if posts:
        post_nodes = [_post_card(post, compact=True) for post in posts[:3]]
    else:
        post_nodes = [
            b.stack(
                b.text("本地暂未收录与重置相关的最新动态，可发送 /tibo 刷新 立即拉取。", style={"font_size": 13.5, "color": TEXT_MUTED}),
                style={"padding": [18, 18], "radius": 12, "background": BG_SURFACE, "border": {"width": 1, "color": BORDER_SUBTLE}},
            )
        ]

    posts_section = _col(
        _section_head("近期重置相关信号", f"展示最新 {len(posts[:3])} 条", dot_tone="warn"),
        *post_nodes,
        gap=10,
    )

    body = _col(
        kpi_row,
        window_callout,
        analytics_row,
        posts_section,
        gap=18,
        padding=[20, 28, 22, 28],
    )
    footer = _footer_bar(source_states, hint="/tibo 动态 · 历史 · 刷新 · 订阅")
    return _wrap_document("Tibo 重置雷达总览", header, body, footer)


# ---------------------------------------------------------------------------
# Card 2: Feed (Posts)
# ---------------------------------------------------------------------------

def build_feed_document(
    *,
    posts: Sequence[TiboPost],
    mode_label: str,
    source_states: Sequence[SourceState],
    page: str = "",
) -> PortableDocument:
    header = _header_banner(
        kicker="TIBO X FEED",
        title="Tibo 重置动态",
        subtitle=f"筛选范围：{mode_label} · 共展示 {len(posts)} 条 · 按北京时间倒序",
        tone="warn" if any(p.relevance == RELEVANCE_DIRECT for p in posts) else "info",
        status_pill=mode_label,
        active_blips=len(posts),
    )
    if posts:
        cards = [_post_card(post, compact=False) for post in posts]
    else:
        cards = [
            b.stack(
                b.text("当前筛选条件下暂无动态，可尝试 /tibo 动态 全部 或 /tibo 刷新。", style={"font_size": 14, "color": TEXT_MUTED}),
                style={"padding": [24, 20], "radius": 14, "background": BG_SURFACE, "border": {"width": 1, "color": BORDER_SUBTLE}},
            )
        ]
    body = _col(*cards, gap=12, padding=[20, 28, 22, 28])
    footer = _footer_bar(source_states, hint="/tibo 动态 直接 · 全部", page=page)
    return _wrap_document("Tibo 重置动态", header, body, footer)


# ---------------------------------------------------------------------------
# Card 3: Status & Recent Reset
# ---------------------------------------------------------------------------

def build_status_document(
    *,
    status: RadarStatus,
    latest_completed: ResetEvent | None,
    latest_confirmed: ResetEvent | None,
    source_states: Sequence[SourceState],
    now: datetime | None = None,
) -> PortableDocument:
    now = now or datetime.now(timezone.utc)
    header = _header_banner(
        kicker="RESET STATUS",
        title=status.label,
        subtitle=status.detail,
        tone=status.tone,
        status_pill="进行中" if status.active else "当前静默",
        active_blips=2 if status.active else 1,
    )

    sections: list[Any] = []
    if status.event:
        sections.append(_col(_section_head("当前焦点事件", "实时状态", dot_tone=status.tone), _event_row_card(status.event, now=now), gap=0))
    if latest_completed:
        sections.append(
            _col(
                _section_head("最近一次完成重置", f"距今 {TiboRadarService.duration_since(latest_completed, now=now)}", dot_tone="ok"),
                _event_row_card(latest_completed, now=now),
                gap=0,
            )
        )
    if latest_confirmed and (latest_completed is None or latest_confirmed.event_id != latest_completed.event_id):
        sections.append(
            _col(
                _section_head("最近一次官方确认重置", f"距今 {TiboRadarService.duration_since(latest_confirmed, now=now)}", dot_tone="info"),
                _event_row_card(latest_confirmed, now=now),
                gap=0,
            )
        )
    if not sections:
        sections.append(
            b.stack(
                b.text("本地暂未记录重置事件，可发送 /tibo 刷新 拉取最新数据。", style={"font_size": 14, "color": TEXT_MUTED}),
                style={"padding": [22, 20], "radius": 14, "background": BG_SURFACE, "border": {"width": 1, "color": BORDER_SUBTLE}},
            )
        )

    body = _col(*sections, gap=16, padding=[20, 28, 22, 28])
    footer = _footer_bar(source_states, hint="/tibo 历史 · /tibo 刷新")
    return _wrap_document("Tibo 重置状态", header, body, footer)


# ---------------------------------------------------------------------------
# Card 4: History Timeline
# ---------------------------------------------------------------------------

def build_history_document(
    *,
    events: Sequence[ResetEvent],
    stats: dict[str, Any],
    source_states: Sequence[SourceState],
    page: str = "",
    now: datetime | None = None,
) -> PortableDocument:
    now = now or datetime.now(timezone.utc)
    header = _header_banner(
        kicker="RESET TIMELINE",
        title="Codex 重置历史",
        subtitle=f"累计完成 {stats.get('sample_count', 0)} 次（官方确认 {stats.get('confirmed_count', 0)} · 实测 {stats.get('observed_count', 0)}）",
        tone="info",
        status_pill=f"近 30 天 {stats.get('count_30d', 0)} 次",
        active_blips=min(4, max(1, len(events))),
    )
    if events:
        items = [_event_row_card(ev, now=now) for ev in events]
    else:
        items = [
            b.stack(
                b.text("本地暂无历史重置记录。", style={"font_size": 14, "color": TEXT_MUTED}),
                style={"padding": [22, 20], "radius": 14, "background": BG_SURFACE, "border": {"width": 1, "color": BORDER_SUBTLE}},
            )
        ]
    body = _col(*items, gap=10, padding=[20, 28, 22, 28])
    footer = _footer_bar(source_states, hint="/tibo 状态 · /tibo 动态", page=page)
    return _wrap_document("Codex 重置历史", header, body, footer)


# ---------------------------------------------------------------------------
# Card 5: Reset-Only Group Subscription Alert
# ---------------------------------------------------------------------------

def build_alert_document(
    *,
    items: Sequence[RadarAlertItem],
    sensitivity_label: str,
    source_states: Sequence[SourceState],
    page: str = "",
    now: datetime | None = None,
) -> PortableDocument:
    now = now or datetime.now(timezone.utc)
    has_completed = any(it.event and it.event.status in {EVENT_CONFIRMED, EVENT_OBSERVED} for it in items)
    has_direct = any(
        (it.post and it.post.relevance == RELEVANCE_DIRECT)
        or (it.event and it.event.status in {EVENT_EXPECTED_WINDOW, EVENT_OFFICIAL_ANNOUNCEMENT})
        for it in items
    )
    tone = "ok" if has_completed else ("warn" if has_direct else "info")
    if has_completed:
        title = "检测到 Codex 重置完成"
    elif has_direct:
        title = "检测到 Tibo 重置信号"
    else:
        title = "检测到疑似重置信号"

    header = _header_banner(
        kicker="RESET ALERT PUSH",
        title=title,
        subtitle=f"本群订阅档位：{sensitivity_label} · 本次推送 {len(items)} 条",
        tone=tone,
        status_pill="仅重置相关",
        active_blips=len(items),
    )

    cards: list[Any] = []
    for item in items:
        if item.post is not None:
            cards.append(_post_card(item.post, compact=False, event=item.event))
        elif item.event is not None:
            cards.append(_event_row_card(item.event, now=now))

    body = _col(*cards, gap=12, padding=[20, 28, 22, 28])
    footer = _footer_bar(source_states, hint="/tibo 灵敏度 直接 · /tibo 取消订阅", page=page)
    return _wrap_document("Tibo 重置推送", header, body, footer)


# ---------------------------------------------------------------------------
# Async Render Entrypoints (Afterglow)
# ---------------------------------------------------------------------------

async def _render_doc(document: PortableDocument, *, label: str) -> bytes:
    return await render_png(document, theme=_theme(), profile=_profile(), label=f"tibo {label}")


async def render_overview_card(**kwargs: Any) -> bytes:
    return await _render_doc(build_overview_document(**kwargs), label="overview")


async def render_feed_card(**kwargs: Any) -> bytes:
    return await _render_doc(build_feed_document(**kwargs), label="feed")


async def render_status_card(**kwargs: Any) -> bytes:
    return await _render_doc(build_status_document(**kwargs), label="status")


async def render_history_card(**kwargs: Any) -> bytes:
    return await _render_doc(build_history_document(**kwargs), label="history")


async def render_alert_card(**kwargs: Any) -> bytes:
    return await _render_doc(build_alert_document(**kwargs), label="alert")


# ---------------------------------------------------------------------------
# Clean Plain-Text Fallbacks (when render-server is unavailable)
# ---------------------------------------------------------------------------

def format_overview_text(
    *,
    status: RadarStatus,
    latest_completed: ResetEvent | None,
    stats: dict[str, Any],
    posts: Sequence[TiboPost],
    source_health_lines: Sequence[str],
    now: datetime | None = None,
) -> str:
    now = now or datetime.now(timezone.utc)
    pt_time, pt_phase = fmt_pt_now(now)
    lines = [
        f"Tibo 重置雷达总览：{status.label}",
        status.detail,
        f"Tibo 当地时间：{pt_time}（{pt_phase}）",
    ]
    if latest_completed:
        at = latest_completed.effective_at or latest_completed.announced_at
        lines.append(
            f"最近完成重置：{TiboRadarService.event_label(latest_completed.status)} · "
            f"{fmt_bjt(at, with_year=True)}（距今 {TiboRadarService.duration_since(latest_completed, now=now)}）"
        )
    lines.append(
        f"统计：累计 {stats.get('sample_count', 0)} 次 · 近 30 天 {stats.get('count_30d', 0)} 次 · 近 7 天 {stats.get('count_7d', 0)} 次"
    )
    if posts:
        lines.append("")
        lines.append("近期重置相关动态：")
        for post in posts[:3]:
            summary = _clip(post.translation or post.text, 140)
            lines.append(f"- [{TiboRadarService.relevance_label(post.relevance)}] {fmt_bjt(post.source_time)} {summary}")
    if source_health_lines:
        lines.append("")
        lines.append("数据源：" + "；".join(source_health_lines))
    return "\n".join(lines)


def format_feed_text(posts: Sequence[TiboPost], *, mode_label: str) -> str:
    if not posts:
        return f"Tibo 动态（{mode_label}）：当前暂无记录，可发送 /tibo 刷新 拉取最新数据。"
    lines = [f"Tibo 动态（{mode_label}，共 {len(posts)} 条）："]
    for post in posts:
        lines.append("")
        lines.append(f"[{TiboRadarService.relevance_label(post.relevance)}] {fmt_bjt(post.source_time or post.first_seen_at)}")
        if post.translation:
            lines.append("译文：" + _clip(post.translation, 220))
        lines.append("原文：" + _clip(post.text, 220))
        if post.analysis:
            lines.append("解读：" + _clip(post.analysis, 160))
        if post.url:
            lines.append(post.url)
    return "\n".join(lines)


def format_status_text(
    *,
    status: RadarStatus,
    latest_completed: ResetEvent | None,
    now: datetime | None = None,
) -> str:
    now = now or datetime.now(timezone.utc)
    lines = [f"当前重置状态：{status.label}", status.detail]
    if status.event:
        lines.append("事件摘要：" + _clip(status.event.localized_summary or status.event.summary, 200))
        if status.event.url:
            lines.append("原帖：" + status.event.url)
    if latest_completed:
        at = latest_completed.effective_at or latest_completed.announced_at
        lines.append(
            f"最近完成重置：{TiboRadarService.event_label(latest_completed.status)} · "
            f"{fmt_bjt(at, with_year=True)}（距今 {TiboRadarService.duration_since(latest_completed, now=now)}）"
        )
    return "\n".join(lines)


def format_history_text(events: Sequence[ResetEvent], *, now: datetime | None = None) -> str:
    if not events:
        return "Codex 重置历史：暂无记录。"
    now = now or datetime.now(timezone.utc)
    lines = [f"Codex 重置历史（最近 {len(events)} 条）："]
    for ev in events:
        at = ev.effective_at or ev.announced_at
        lines.append(
            f"- [{TiboRadarService.event_label(ev.status)}] {fmt_bjt(at, with_year=True)} "
            f"{_clip(ev.localized_summary or ev.summary, 140)}"
        )
    return "\n".join(lines)


def format_alert_text(items: Sequence[RadarAlertItem], *, sensitivity_label: str = "") -> str:
    header = "Tibo 重置信号推送"
    if sensitivity_label:
        header += f"（{sensitivity_label}）"
    lines = [header]
    for item in items:
        lines.append("")
        tags: list[str] = []
        if item.post:
            tags.append(TiboRadarService.relevance_label(item.post.relevance))
        if item.event:
            tags.append(TiboRadarService.event_label(item.event.status))
        tag_str = " / ".join(dict.fromkeys(tags)) or "重置信号"
        lines.append(f"[{tag_str}] {fmt_bjt(item.timestamp)}")
        if item.post:
            if item.post.translation:
                lines.append("译文：" + _clip(item.post.translation, 240))
            lines.append("原文：" + _clip(item.post.text, 260))
            if item.post.analysis:
                lines.append("解读：" + _clip(item.post.analysis, 160))
        elif item.event:
            lines.append("摘要：" + _clip(item.event.localized_summary or item.event.summary, 240))
        if item.event and (item.event.window_label or item.event.window_end):
            win = item.event.window_label or ""
            if item.event.window_end:
                win = f"{win}（截止 {fmt_bjt(item.event.window_end)} 北京时间）" if win else f"截止 {fmt_bjt(item.event.window_end)} 北京时间"
            lines.append("预计窗口：" + win)
        if item.url:
            lines.append(item.url)
    return "\n".join(lines)
