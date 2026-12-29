"""Unified Afterglow Frame renderer for Tibo Radar cards and plain-text fallbacks.

Calm Graphite Monitoring design system:
- Low-glare matte charcoal canvas (#15181e) with elevated graphite panels (#1c2028)
- 1px hairline structure (#282e3a), zero heavy nested boxes, zero explanatory filler
- Monitoring-grade semantic color coding:
    * Confirmed / Completed -> Emerald (#34d399)
    * Direct Reset Signal   -> Teal-Mint (#2dd4bf)
    * Window / Observed     -> Calm Signal Blue (#60a5fa / #38bdf8)
    * Suspected / Indirect  -> Muted Amber (#d4a054)
    * Rejected / Offline    -> Muted Rose (#e06c75)
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import re
from pathlib import Path
from typing import Any, Mapping, Sequence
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

# Calm Graphite Monitoring palette (low-glare, Linear/telemetry inspired)
BG_CANVAS = "#15181e"
BG_PANEL = "#1c2028"
BG_INSET = "#222731"
BG_CHIP = "#252b36"
LINE = "#282e3a"
LINE_SOFT = "#232833"

TEXT_PRIMARY = "#e6eaf0"
TEXT_SECONDARY = "#9aa4b2"
TEXT_MUTED = "#6d7787"

# Monitoring semantic palette (restrained saturation, zero neon glare)
TONE_PALETTE: dict[str, dict[str, str]] = {
    "ok": {  # Confirmed / completed
        "fg": "#34d399",
        "bg": "rgba(52, 211, 153, 0.12)",
        "border": "rgba(52, 211, 153, 0.28)",
    },
    "direct": {  # Direct reset signal -> Teal-Mint (positive, high clarity, NOT yellow)
        "fg": "#2dd4bf",
        "bg": "rgba(45, 212, 191, 0.12)",
        "border": "rgba(45, 212, 191, 0.28)",
    },
    "window": {  # Expected window / official announcement -> Calm Signal Blue
        "fg": "#60a5fa",
        "bg": "rgba(96, 165, 250, 0.13)",
        "border": "rgba(96, 165, 250, 0.30)",
    },
    "info": {  # Operator observed -> Crisp Sky
        "fg": "#38bdf8",
        "bg": "rgba(56, 189, 248, 0.12)",
        "border": "rgba(56, 189, 248, 0.28)",
    },
    "warn": {  # Suspected / indirect / unverified -> Muted Warm Amber
        "fg": "#d4a054",
        "bg": "rgba(212, 160, 84, 0.13)",
        "border": "rgba(212, 160, 84, 0.28)",
    },
    "bad": {  # Rejected / source offline -> Muted Rose
        "fg": "#e06c75",
        "bg": "rgba(224, 108, 117, 0.13)",
        "border": "rgba(224, 108, 117, 0.28)",
    },
    "idle": {  # Neutral / quiet
        "fg": "#8b95a5",
        "bg": "rgba(139, 149, 165, 0.12)",
        "border": "rgba(139, 149, 165, 0.22)",
    },
}

_SCOPE_ZH = {"global": "全局", "plus": "Plus", "pro": "Pro", "team": "Team"}
_SOURCE_ZH = {
    "Live radar feed": "实时信号",
    "Operator observation": "站长实测",
    "Operator observed": "站长实测",
    "Verified archive": "官方归档",
    "Official confirmed": "官方确认",
}


@lru_cache(maxsize=1)
def _theme() -> BrandTheme:
    return BrandTheme.model_validate(
        {
            "version": 1,
            "id": "tibo-calm-graphite",
            "tokens": {
                "colors": {
                    "background": BG_CANVAS,
                    "surface": BG_PANEL,
                    "surfaceMuted": BG_INSET,
                    "text": TEXT_PRIMARY,
                    "textMuted": TEXT_MUTED,
                    "border": LINE,
                    "primary": "#2dd4bf",
                    "label": BG_CHIP,
                    "onLabel": TEXT_PRIMARY,
                    "info": "#60a5fa",
                    "success": "#34d399",
                    "warning": "#d4a054",
                    "danger": "#e06c75",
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
    phase = "夜间" if hour < 7 or hour >= 23 else ("工作时段" if hour < 18 else "晚间")
    return current.strftime("%H:%M %Z"), phase


_TCO_RE = re.compile(r"\s*https?://t\.co/\S+", re.I)


def _clip(text: str, limit: int) -> str:
    cleaned = " ".join(_TCO_RE.sub("", str(text or "")).split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip() + "…"


def _tone_for_event(status: str) -> str:
    return {
        EVENT_CONFIRMED: "ok",
        EVENT_OBSERVED: "info",
        EVENT_EXPECTED_WINDOW: "window",
        EVENT_OFFICIAL_ANNOUNCEMENT: "window",
        EVENT_SUSPECTED: "warn",
        EVENT_REJECTED: "bad",
    }.get(status, "idle")


def _tone_for_status(status: RadarStatus) -> str:
    if status.event is not None:
        return _tone_for_event(status.event.status)
    return status.tone if status.tone in TONE_PALETTE else "idle"


def _tone_for_relevance(relevance: str) -> str:
    if relevance == RELEVANCE_DIRECT:
        return "direct"
    if relevance == RELEVANCE_INDIRECT:
        return "warn"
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


def _dot(color: str, size: float = 7):
    return b.stack(style={"width": size, "height": size, "radius": size / 2, "background": color, "shrink": 0})


def _tag(label: str, *, tone: str = "idle", font_size: float = 12, px: float = 9, py: float = 3):
    pal = TONE_PALETTE.get(tone, TONE_PALETTE["idle"])
    return b.stack(
        b.text(
            label,
            max_lines=1,
            style={"font_size": font_size, "font_weight": 700, "color": pal["fg"], "line_height": 1.15},
        ),
        style={
            "background": pal["bg"],
            "border": {"width": 1, "color": pal["border"]},
            "radius": 6,
            "padding": [py, px],
            "shrink": 0,
        },
    )


def _chip(label: str, *, font_size: float = 11.5):
    return b.stack(
        b.text(
            label,
            max_lines=1,
            style={"font_size": font_size, "font_weight": 500, "color": TEXT_SECONDARY, "line_height": 1.15},
        ),
        style={
            "background": BG_CHIP,
            "radius": 6,
            "padding": [2.5, 8],
            "shrink": 0,
        },
    )


def _section_label(title: str, trailing: str = "", *, tone: str = "direct"):
    pal = TONE_PALETTE.get(tone, TONE_PALETTE["idle"])
    left = _row(
        _dot(pal["fg"], 7),
        b.text(title, style={"font_size": 15.5, "font_weight": 700, "color": TEXT_PRIMARY, "line_height": 1.2}),
        gap=8,
        align="center",
    )
    right = (
        b.text(trailing, style={"font_size": 12.5, "font_weight": 500, "color": TEXT_MUTED, "line_height": 1.2})
        if trailing
        else None
    )
    return _row(left, _spacer(), right, align="center")


def _radar_scope_svg(tone: str, *, active_count: int = 1) -> str:
    pal = TONE_PALETTE.get(tone, TONE_PALETTE["idle"])
    accent = pal["fg"]
    blips_spec = [
        (68, 30, 3.5, 0.95),
        (34, 38, 2.6, 0.65),
        (62, 66, 2.2, 0.44),
        (38, 70, 1.9, 0.30),
    ]
    shown = blips_spec[: max(1, min(len(blips_spec), active_count or 1))]
    blip_nodes = []
    for cx, cy, r, op in shown:
        blip_nodes.append(f'<circle cx="{cx}" cy="{cy}" r="{r * 2.1:.1f}" fill="{accent}" fill-opacity="{op * 0.20:.2f}"/>')
        blip_nodes.append(f'<circle cx="{cx}" cy="{cy}" r="{r:.1f}" fill="{accent}" fill-opacity="{op:.2f}"/>')
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96">'
        '<circle cx="48" cy="48" r="44" fill="#181c23" stroke="#2c3340" stroke-width="1.2"/>'
        '<circle cx="48" cy="48" r="30" fill="none" stroke="#262c37" stroke-width="1" stroke-dasharray="2.5 3"/>'
        '<circle cx="48" cy="48" r="16" fill="none" stroke="#262c37" stroke-width="1"/>'
        '<line x1="48" y1="6" x2="48" y2="90" stroke="#222731" stroke-width="1"/>'
        '<line x1="6" y1="48" x2="90" y2="48" stroke="#222731" stroke-width="1"/>'
        f'<path d="M48 48 L48 8 A40 40 0 0 1 83 28 Z" fill="{accent}" fill-opacity="0.14"/>'
        f'<line x1="48" y1="48" x2="83" y2="28" stroke="{accent}" stroke-width="1.4" stroke-opacity="0.72"/>'
        + "".join(blip_nodes)
        + f'<circle cx="48" cy="48" r="2.8" fill="{accent}"/>'
        "</svg>"
    )
    return svg_uri(svg)


def _heatmap_28d_svg(daily_28d: Sequence[dict[str, Any]]) -> str:
    """28-day reset rhythm grid (4x7) tuned for low-glare graphite surface."""

    cols = 7
    rows = 4
    cell = 30
    gap = 6
    pad_l = 2
    pad_t = 22
    w = pad_l * 2 + cols * cell + (cols - 1) * gap
    h = pad_t + rows * cell + (rows - 1) * gap + 26

    items = list(daily_28d[-28:])
    while len(items) < 28:
        items.insert(0, {"date": "", "count": 0, "confirmed": 0, "observed": 0})

    rects: list[str] = []
    first_date = items[0]["date"][5:] if items[0]["date"] else ""
    last_date = items[-1]["date"][5:] if items[-1]["date"] else ""
    rects.append(
        f'<text x="{pad_l}" y="13" fill="#6d7787" font-size="11" font-family="HarmonyOS Sans SC">{first_date}</text>'
    )
    rects.append(
        f'<text x="{w - pad_l}" y="13" text-anchor="end" fill="#9aa4b2" font-size="11" font-weight="600" font-family="HarmonyOS Sans SC">{last_date}</text>'
    )

    for idx, day in enumerate(items):
        r = idx // cols
        c = idx % cols
        x = pad_l + c * (cell + gap)
        y = pad_t + r * (cell + gap)
        cnt = int(day.get("count") or 0)
        is_today = idx == len(items) - 1
        if cnt == 0:
            fill = "#232833"
            stroke = "#60a5fa" if is_today else "#2c3340"
            sw = "1.4" if is_today else "1"
            text_fill = "#6d7787"
        elif cnt >= 2:
            fill = "#2dd4bf"
            stroke = "#5eead4"
            sw = "1"
            text_fill = "#042f2e"
        else:
            fill = "#1f9d74"
            stroke = "#34d399"
            sw = "1"
            text_fill = "#ecfdf5"
        day_num = day["date"][-2:] if day.get("date") else ""
        rects.append(
            f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="7" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
        )
        if day_num:
            rects.append(
                f'<text x="{x + cell / 2:.1f}" y="{y + 19:.1f}" text-anchor="middle" fill="{text_fill}" '
                f'font-size="11" font-weight="{"700" if cnt else "500"}" font-family="HarmonyOS Sans SC">{day_num}</text>'
            )

    ly = h - 5
    rects.append(f'<rect x="{pad_l}" y="{ly - 9}" width="10" height="10" rx="3" fill="#1f9d74"/>')
    rects.append(
        f'<text x="{pad_l + 15}" y="{ly}" fill="#8b95a5" font-size="11" font-family="HarmonyOS Sans SC">已重置</text>'
    )
    rects.append(f'<rect x="{pad_l + 68}" y="{ly - 9}" width="10" height="10" rx="3" fill="#232833" stroke="#323a48"/>')
    rects.append(
        f'<text x="{pad_l + 83}" y="{ly}" fill="#8b95a5" font-size="11" font-family="HarmonyOS Sans SC">无记录</text>'
    )

    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">{"".join(rects)}</svg>'
    return svg_uri(svg)


def _hours_bar_svg(beijing_hour_counts: dict[int, int]) -> str:
    """24-hour distribution bar chart in calm teal/slate gradient (no harsh yellow)."""

    w = 604
    h = 186
    pad_l = 8
    pad_r = 8
    pad_t = 22
    pad_b = 26
    chart_w = w - pad_l - pad_r
    chart_h = h - pad_t - pad_b
    max_cnt = max(beijing_hour_counts.values(), default=0)
    bar_slot = chart_w / 24.0
    bar_w = max(12.0, bar_slot - 6.0)

    nodes: list[str] = []
    base_y = pad_t + chart_h
    mid_y = pad_t + chart_h * 0.5
    nodes.append(
        f'<line x1="{pad_l}" y1="{mid_y:.1f}" x2="{w - pad_r}" y2="{mid_y:.1f}" stroke="#252b36" stroke-width="1" stroke-dasharray="3 3"/>'
    )
    nodes.append(f'<line x1="{pad_l}" y1="{base_y:.1f}" x2="{w - pad_r}" y2="{base_y:.1f}" stroke="#2e3543" stroke-width="1"/>')

    for hour in range(24):
        cnt = int(beijing_hour_counts.get(hour, 0) or 0)
        x = pad_l + hour * bar_slot + (bar_slot - bar_w) / 2
        if max_cnt > 0 and cnt > 0:
            bh = max(7.0, (cnt / max_cnt) * (chart_h - 6))
            y = base_y - bh
            ratio = cnt / max_cnt
            # Peak hours: calm teal-mint; mid: muted steel blue; low: quiet slate
            fill = "#2dd4bf" if ratio >= 0.8 else ("#4a86c8" if ratio >= 0.45 else "#3e4859")
            nodes.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="4" fill="{fill}"/>')
            if ratio >= 0.8 or cnt == max_cnt:
                nodes.append(
                    f'<text x="{x + bar_w / 2:.1f}" y="{y - 5:.1f}" text-anchor="middle" fill="#2dd4bf" '
                    f'font-size="11" font-weight="700" font-family="HarmonyOS Sans SC">{cnt}</text>'
                )
        else:
            nodes.append(f'<rect x="{x:.1f}" y="{base_y - 3:.1f}" width="{bar_w:.1f}" height="3" rx="1.5" fill="#252b36"/>')

        if hour in (0, 6, 12, 18, 23):
            nodes.append(
                f'<text x="{x + bar_w / 2:.1f}" y="{h - 7}" text-anchor="middle" fill="#6d7787" '
                f'font-size="11" font-family="HarmonyOS Sans SC">{hour:02d}</text>'
            )

    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">{"".join(nodes)}</svg>'
    return svg_uri(svg)


def _header_band(
    *,
    kicker: str,
    title: str,
    meta: str = "",
    tone: str = "idle",
    right_stat: tuple[str, str] | None = None,
    active_blips: int = 1,
):
    pal = TONE_PALETTE.get(tone, TONE_PALETTE["idle"])
    avatar = _avatar_src()
    avatar_node = (
        b.image(avatar, alt="Tibo", fit="cover", style={"width": 46, "height": 46, "radius": 23})
        if avatar
        else b.stack(
            b.text("T", style={"font_size": 20, "font_weight": 700, "color": TEXT_PRIMARY}),
            style={"width": 46, "height": 46, "radius": 23, "background": BG_CHIP, "align": "center", "justify": "center"},
        )
    )

    left = _col(
        _row(
            _dot(pal["fg"], 7),
            b.text(
                kicker,
                style={"font_size": 12, "font_weight": 700, "color": TEXT_MUTED, "letter_spacing": 1.4, "line_height": 1.1},
            ),
            gap=7,
            align="center",
        ),
        b.text(title, style={"font_size": 28, "font_weight": 700, "color": TEXT_PRIMARY, "line_height": 1.18}),
        b.text(meta, style={"font_size": 13.5, "font_weight": 500, "color": pal["fg"], "line_height": 1.25, "tabular_numbers": True})
        if meta
        else None,
        gap=6,
        min_width=0,
        grow=1,
    )

    right_parts: list[Any] = []
    if right_stat:
        val, sub = right_stat
        right_parts.append(
            _col(
                b.text(val, style={"font_size": 21, "font_weight": 700, "color": TEXT_PRIMARY, "line_height": 1.1, "tabular_numbers": True}),
                b.text(sub, style={"font_size": 12, "font_weight": 500, "color": TEXT_MUTED, "line_height": 1.2}) if sub else None,
                gap=3,
                align="end",
            )
        )
    right_parts.append(
        b.image(_radar_scope_svg(tone, active_count=active_blips), fit="contain", style={"width": 74, "height": 74, "shrink": 0})
    )

    return _row(
        b.stack(
            avatar_node,
            style={
                "padding": 2,
                "radius": 25,
                "border": {"width": 1.2, "color": LINE},
                "background": BG_PANEL,
                "shrink": 0,
            },
        ),
        left,
        _row(*right_parts, gap=14, align="center", shrink=0),
        gap=16,
        align="center",
        padding=[4, 4, 6, 4],
    )


def _panel(*children: Any, padding: list[float] | None = None, gap: float = 0):
    return _col(
        *children,
        gap=gap,
        padding=padding or [18, 22],
        radius=14,
        background=BG_PANEL,
        border={"width": 1, "color": LINE},
    )


def _kpi_cell(label: str, value: str, *, note: str = "", value_color: str = TEXT_PRIMARY, divider: bool = False):
    return _col(
        b.text(label, style={"font_size": 12.5, "font_weight": 500, "color": TEXT_MUTED, "line_height": 1.2}),
        b.text(
            value,
            max_lines=1,
            style={
                "font_size": 25,
                "font_weight": 700,
                "color": value_color,
                "line_height": 1.18,
                "tabular_numbers": True,
            },
        ),
        b.text(note, max_lines=1, style={"font_size": 12, "font_weight": 500, "color": TEXT_MUTED, "line_height": 1.25})
        if note
        else None,
        gap=5,
        grow=1,
        width=0,
        min_width=0,
        padding=[2, 18, 2, 18 if divider else 4],
        border={"left": {"width": 1, "color": LINE_SOFT}} if divider else None,
    )


def _post_row(post: TiboPost, *, compact: bool = False, event: ResetEvent | None = None, divider: bool = False):
    rel_tone = _tone_for_relevance(post.relevance)
    tags: list[Any] = [_tag(TiboRadarService.relevance_label(post.relevance), tone=rel_tone)]
    if event is not None:
        tags.append(_tag(TiboRadarService.event_label(event.status), tone=_tone_for_event(event.status)))

    source_chips = [_chip(TiboRadarService.source_label(s)) for s in post.source_names]
    head = _row(
        _row(*tags, gap=6, align="center"),
        b.text(
            f"@{TIBO_HANDLE} · {fmt_bjt(post.source_time or post.first_seen_at)}",
            max_lines=1,
            style={"font_size": 12.5, "font_weight": 500, "color": TEXT_MUTED, "tabular_numbers": True},
        ),
        _spacer(),
        _row(*source_chips, gap=6, align="center"),
        gap=10,
        align="center",
    )

    blocks: list[Any] = [head]
    if post.translation:
        blocks.append(
            b.text(
                _clip(post.translation, 220 if compact else 420),
                style={"font_size": 15.5, "font_weight": 600, "color": TEXT_PRIMARY, "line_height": 1.48},
            )
        )
    if post.text:
        blocks.append(
            b.text(
                _clip(post.text, 220 if compact else 420),
                style={
                    "font_size": 13.5 if post.translation else 15.5,
                    "font_weight": 400 if post.translation else 600,
                    "color": TEXT_MUTED if post.translation else TEXT_PRIMARY,
                    "line_height": 1.45,
                },
            )
        )
    if post.analysis:
        blocks.append(
            b.stack(
                b.text(
                    _clip(post.analysis, 180 if compact else 280),
                    style={"font_size": 13, "font_weight": 400, "color": TEXT_SECONDARY, "line_height": 1.45},
                ),
                style={
                    "padding": [9, 13],
                    "radius": 9,
                    "background": BG_INSET,
                },
            )
        )
    if event is not None:
        if event.effective_at is not None:
            land_label = "实测落地" if event.status == EVENT_OBSERVED else "落地时间"
            land_tone = "info" if event.status == EVENT_OBSERVED else "ok"
            land_color = "#7dd3fc" if event.status == EVENT_OBSERVED else "#6ee7b7"
            land_bg = "rgba(56, 189, 248, 0.08)" if event.status == EVENT_OBSERVED else "rgba(52, 211, 153, 0.08)"
            blocks.append(
                _row(
                    _tag(land_label, tone=land_tone, font_size=11.5, px=8, py=2),
                    b.text(
                        fmt_bjt(event.effective_at),
                        style={"font_size": 13, "font_weight": 600, "color": land_color, "tabular_numbers": True},
                    ),
                    gap=8,
                    align="center",
                    padding=[7, 12],
                    radius=9,
                    background=land_bg,
                )
            )
        elif event.window_label or event.window_end:
            win_parts = []
            if event.window_start and event.window_end:
                win_parts.append(f"{fmt_bjt(event.window_start)} – {fmt_bjt(event.window_end)}")
            elif event.window_end:
                win_parts.append(f"截止 {fmt_bjt(event.window_end)}")
            if event.window_label:
                win_parts.append(event.window_label)
            blocks.append(
                _row(
                    _tag("预计落地", tone="window", font_size=11.5, px=8, py=2),
                    b.text(" · ".join(win_parts), style={"font_size": 13, "font_weight": 600, "color": "#93c5fd", "tabular_numbers": True}),
                    gap=8,
                    align="center",
                    padding=[7, 12],
                    radius=9,
                    background="rgba(96, 165, 250, 0.08)",
                )
            )
    if not compact and post.phrases:
        chips = [item.strip() for item in post.phrases.split("·") if item.strip()][:5]
        if chips:
            blocks.append(_row(*[_chip(c) for c in chips], gap=6, wrap=True))

    return _col(
        *blocks,
        gap=8,
        padding=[16 if divider else 0, 0, 0, 0],
        border={"top": {"width": 1, "color": LINE_SOFT}} if divider else None,
    )


def _event_row(
    event: ResetEvent,
    *,
    now: datetime,
    linked_post: TiboPost | None = None,
    divider: bool = False,
):
    tone = _tone_for_event(event.status)
    headline = event.localized_summary or event.summary or "--"
    post_at = linked_post.source_time if linked_post and linked_post.source_time else None

    if event.effective_at is not None:
        primary_label = "实测落地" if event.status == EVENT_OBSERVED else "落地"
        primary_time = f"{primary_label} {fmt_bjt(event.effective_at, with_year=True)}"
    elif event.status == EVENT_CONFIRMED and event.announced_at is not None:
        primary_time = f"确认 {fmt_bjt(event.announced_at, with_year=True)}"
    elif event.window_start or event.window_end:
        primary_time = f"预告 {fmt_bjt(event.announced_at, with_year=True)}"
    else:
        primary_time = f"发帖 {fmt_bjt(event.announced_at, with_year=True)}"

    meta_parts = [primary_time]
    if event.effective_at or event.announced_at:
        meta_parts.append(f"{TiboRadarService.duration_since(event, now=now)}前")
    if event.scope:
        meta_parts.append(_SCOPE_ZH.get(event.scope.lower(), event.scope))
    if event.source_label:
        meta_parts.append(_SOURCE_ZH.get(event.source_label, event.source_label))

    rows: list[Any] = [
        _row(
            _tag(TiboRadarService.event_label(event.status), tone=tone),
            b.text(" · ".join(meta_parts), max_lines=1, style={"font_size": 12.5, "color": TEXT_MUTED, "tabular_numbers": True}),
            gap=10,
            align="center",
        ),
        b.text(
            _clip(headline, 240),
            style={"font_size": 15, "font_weight": 600, "color": TEXT_PRIMARY, "line_height": 1.45},
        ),
    ]
    if event.localized_summary and event.summary and event.localized_summary != event.summary:
        rows.append(
            b.text(_clip(event.summary, 200), style={"font_size": 13, "color": TEXT_MUTED, "line_height": 1.4})
        )
    if event.effective_at is not None and post_at is not None and abs((event.effective_at - post_at).total_seconds()) >= 120:
        rows.append(
            _row(
                _tag("实测落地" if event.status == EVENT_OBSERVED else "落地时间", tone=tone, font_size=11.5, px=8, py=2),
                b.text(
                    f"{fmt_bjt(event.effective_at)}（发帖 {fmt_bjt(post_at)}）",
                    style={"font_size": 12.5, "font_weight": 600, "color": TONE_PALETTE[tone]["fg"], "tabular_numbers": True},
                ),
                gap=8,
                align="center",
            )
        )
    elif event.window_label or event.window_end:
        win_parts = []
        if event.window_start and event.window_end:
            win_parts.append(f"{fmt_bjt(event.window_start)} – {fmt_bjt(event.window_end)}")
        elif event.window_end:
            win_parts.append(f"截止 {fmt_bjt(event.window_end)}")
        if event.window_label:
            win_parts.append(event.window_label)
        rows.append(
            _row(
                _tag("预计落地", tone="window", font_size=11.5, px=8, py=2),
                b.text(" · ".join(win_parts), style={"font_size": 12.5, "font_weight": 600, "color": "#93c5fd", "tabular_numbers": True}),
                gap=8,
                align="center",
            )
        )

    return _col(
        *rows,
        gap=7,
        padding=[15 if divider else 0, 0, 0, 0],
        border={"top": {"width": 1, "color": LINE_SOFT}} if divider else None,
    )


def _footer_strip(source_states: Sequence[SourceState], *, page: str = "", has_links: bool = False):
    items: list[Any] = []
    for state in source_states:
        ok = state.last_success_at is not None and not state.last_error
        partial = state.last_success_at is not None and bool(state.last_error or state.stale)
        dot_color = "#34d399" if ok else ("#d4a054" if partial else "#e06c75")
        items.append(
            _row(
                _dot(dot_color, 6.5),
                b.text(TiboRadarService.source_label(state.source_name), style={"font_size": 12, "color": TEXT_MUTED}),
                gap=5,
                align="center",
            )
        )
    right_parts: list[str] = []
    if has_links:
        right_parts.append("引用回复 /link 取链接")
    if page:
        right_parts.append(f"第 {page} 页")
    right_parts.append("UTC+8")
    right_text = " · ".join(right_parts)
    return _row(
        _row(*items, gap=14, align="center") if items else b.text("--", style={"font_size": 12, "color": TEXT_MUTED}),
        _spacer(),
        b.text(right_text, style={"font_size": 12, "color": TEXT_MUTED, "tabular_numbers": True}),
        align="center",
        padding=[2, 4, 0, 4],
    )


def _wrap_page(title: str, *blocks: Any) -> PortableDocument:
    root = _col(*blocks, gap=14, padding=[24, 28, 20, 28])
    return b.document(
        root,
        title=title,
        locale="zh-CN",
        background=[b.color_layer(BG_CANVAS)],
    )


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
    events_by_id: Mapping[str, ResetEvent] | None = None,
    now: datetime | None = None,
) -> PortableDocument:
    now = now or datetime.now(timezone.utc)
    pt_time, pt_phase = fmt_pt_now(now)
    header_tone = _tone_for_status(status)

    header_meta = ""
    if status.event and (status.event.window_label or status.event.window_end):
        ev = status.event
        if ev.window_start and ev.window_end:
            header_meta = (
                f"预计落地 {fmt_bjt(ev.window_start)} – {fmt_bjt(ev.window_end)} · {ev.window_label}"
                if ev.window_label
                else f"{fmt_bjt(ev.window_start)} – {fmt_bjt(ev.window_end)}"
            )
        elif ev.window_end:
            header_meta = f"{ev.window_label} · 截止 {fmt_bjt(ev.window_end)}" if ev.window_label else f"截止 {fmt_bjt(ev.window_end)}"
    elif status.active and status.detail:
        header_meta = status.detail

    header = _header_band(
        kicker="TIBO / RESET RADAR",
        title=status.label,
        meta=header_meta,
        tone=header_tone,
        right_stat=(pt_time, pt_phase),
        active_blips=max(1, len(posts)),
    )

    since_text = TiboRadarService.duration_since(latest_completed, now=now) if latest_completed else "--"
    since_note = (
        f"{TiboRadarService.event_label(latest_completed.status)} · {fmt_bjt(latest_completed.effective_at or latest_completed.announced_at)}"
        if latest_completed
        else "--"
    )
    count_30d = int(stats.get("count_30d") or 0)
    count_7d = int(stats.get("count_7d") or 0)
    median_h = stats.get("median_interval_hours")
    latest_h = stats.get("latest_interval_hours")
    interval_val = f"{median_h:.1f} 小时" if isinstance(median_h, (int, float)) else "--"
    interval_note = f"最近 {latest_h:.1f} 小时" if isinstance(latest_h, (int, float)) else "--"

    online_names = [
        TiboRadarService.source_label(s.source_name)
        for s in source_states
        if s.last_success_at is not None and not s.last_error
    ]
    src_val = f"{len(online_names)} / {len(source_states)}" if source_states else "--"
    src_note = " · ".join(online_names) if online_names else "--"

    kpi_panel = _panel(
        _row(
            _kpi_cell("距上次重置", since_text, note=since_note, value_color="#34d399" if latest_completed else TEXT_MUTED),
            _kpi_cell("近 30 天", f"{count_30d} 次", note=f"7 天 {count_7d} · 累计 {stats.get('sample_count', 0)}", divider=True),
            _kpi_cell("中位间隔", interval_val, note=interval_note, divider=True),
            _kpi_cell("数据源", src_val, note=src_note, divider=True),
            align="stretch",
        ),
        padding=[16, 22],
    )

    rhythm_panel = _panel(
        _row(
            _col(
                _section_label("近 28 天重置节奏", tone="ok"),
                b.image(_heatmap_28d_svg(stats.get("daily_28d") or []), fit="contain", style={"width": 250, "height": 186}),
                gap=12,
                shrink=0,
            ),
            b.stack(style={"width": 1, "background": LINE_SOFT}),
            _col(
                _section_label("高发时段", "00–23 时", tone="direct"),
                b.image(_hours_bar_svg(stats.get("beijing_hour_counts") or {}), fit="contain", style={"width": 604, "height": 186}),
                gap=12,
                grow=1,
                min_width=0,
            ),
            gap=22,
            align="stretch",
        ),
        padding=[18, 22],
    )

    if posts:
        ev_map = events_by_id or {}
        feed_rows = [_post_row(post, compact=True, event=ev_map.get(post.post_id), divider=(idx > 0)) for idx, post in enumerate(posts[:3])]
    else:
        feed_rows = [b.text("暂无重置相关动态", style={"font_size": 14, "color": TEXT_MUTED})]

    signals_panel = _panel(
        _section_label("近期信号", tone="direct"),
        _col(*feed_rows, gap=14),
        gap=14,
        padding=[18, 22],
    )

    return _wrap_page(
        "Tibo 重置雷达",
        header,
        kpi_panel,
        rhythm_panel,
        signals_panel,
        _footer_strip(source_states, has_links=bool(posts or (status.event and status.event.url))),
    )


# ---------------------------------------------------------------------------
# Card 2: Feed (Posts)
# ---------------------------------------------------------------------------

def build_feed_document(
    *,
    posts: Sequence[TiboPost],
    mode_label: str,
    source_states: Sequence[SourceState],
    events_by_id: Mapping[str, ResetEvent] | None = None,
    page: str = "",
) -> PortableDocument:
    tone = "direct" if any(p.relevance == RELEVANCE_DIRECT for p in posts) else "warn"
    header = _header_band(
        kicker=f"TIBO / {mode_label}",
        title="Tibo 动态",
        tone=tone,
        right_stat=(f"{len(posts)} 条", f"@{TIBO_HANDLE}"),
        active_blips=len(posts),
    )
    if posts:
        ev_map = events_by_id or {}
        rows = [_post_row(post, compact=False, event=ev_map.get(post.post_id), divider=(idx > 0)) for idx, post in enumerate(posts)]
    else:
        rows = [b.text("暂无记录", style={"font_size": 14, "color": TEXT_MUTED})]

    return _wrap_page(
        "Tibo 动态",
        header,
        _panel(*rows, gap=16, padding=[20, 24]),
        _footer_strip(source_states, page=page, has_links=bool(posts)),
    )


# ---------------------------------------------------------------------------
# Card 3: Status & Recent Reset
# ---------------------------------------------------------------------------

def build_status_document(
    *,
    status: RadarStatus,
    latest_completed: ResetEvent | None,
    latest_confirmed: ResetEvent | None,
    source_states: Sequence[SourceState],
    posts_by_id: Mapping[str, TiboPost] | None = None,
    now: datetime | None = None,
) -> PortableDocument:
    now = now or datetime.now(timezone.utc)
    header_tone = _tone_for_status(status)
    header = _header_band(
        kicker="TIBO / STATUS",
        title=status.label,
        meta=status.detail if status.active else "",
        tone=header_tone,
        right_stat=(TiboRadarService.duration_since(latest_completed, now=now), "距上次重置") if latest_completed else None,
        active_blips=2 if status.active else 1,
    )

    panels: list[Any] = []
    p_map = posts_by_id or {}
    if status.event:
        panels.append(
            _panel(
                _section_label("当前事件", tone=header_tone),
                _event_row(status.event, now=now, linked_post=p_map.get(status.event.event_id)),
                gap=12,
                padding=[18, 22],
            )
        )

    history_rows: list[Any] = []
    if latest_completed:
        history_rows.append(_event_row(latest_completed, now=now, linked_post=p_map.get(latest_completed.event_id), divider=False))
    if latest_confirmed and (latest_completed is None or latest_confirmed.event_id != latest_completed.event_id):
        history_rows.append(_event_row(latest_confirmed, now=now, linked_post=p_map.get(latest_confirmed.event_id), divider=bool(history_rows)))
    if history_rows:
        panels.append(
            _panel(
                _section_label("最近完成", tone="ok"),
                _col(*history_rows, gap=14),
                gap=12,
                padding=[18, 22],
            )
        )
    if not panels:
        panels.append(_panel(b.text("暂无重置事件记录", style={"font_size": 14, "color": TEXT_MUTED}), padding=[20, 22]))

    return _wrap_page("Tibo 重置状态", header, *panels, _footer_strip(source_states, has_links=bool(status.event or latest_completed or latest_confirmed)))


# ---------------------------------------------------------------------------
# Card 4: History Timeline
# ---------------------------------------------------------------------------

def build_history_document(
    *,
    events: Sequence[ResetEvent],
    stats: dict[str, Any],
    source_states: Sequence[SourceState],
    posts_by_id: Mapping[str, TiboPost] | None = None,
    page: str = "",
    now: datetime | None = None,
) -> PortableDocument:
    now = now or datetime.now(timezone.utc)
    header = _header_band(
        kicker="TIBO / TIMELINE",
        title="重置历史",
        meta=f"确认 {stats.get('confirmed_count', 0)} · 实测 {stats.get('observed_count', 0)}",
        tone="info",
        right_stat=(f"{stats.get('sample_count', 0)} 次", f"近 30 天 {stats.get('count_30d', 0)} 次"),
        active_blips=min(4, max(1, len(events))),
    )
    if events:
        p_map = posts_by_id or {}
        rows = [_event_row(ev, now=now, linked_post=p_map.get(ev.event_id), divider=(idx > 0)) for idx, ev in enumerate(events)]
    else:
        rows = [b.text("暂无历史记录", style={"font_size": 14, "color": TEXT_MUTED})]

    return _wrap_page(
        "Codex 重置历史",
        header,
        _panel(*rows, gap=15, padding=[20, 24]),
        _footer_strip(source_states, page=page, has_links=bool(events)),
    )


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
    has_window = any(
        it.event and it.event.status in {EVENT_EXPECTED_WINDOW, EVENT_OFFICIAL_ANNOUNCEMENT} for it in items
    )
    has_direct = any(it.post and it.post.relevance == RELEVANCE_DIRECT for it in items)

    if has_completed:
        tone, title = "ok", "Codex 重置完成"
    elif has_direct:
        tone, title = "direct", "Tibo 重置信号"
    elif has_window:
        tone, title = "window", "Codex 重置预告"
    else:
        tone, title = "warn", "疑似重置信号"

    short_sens = "仅直接" if "仅直接" in sensitivity_label else "含疑似"
    header = _header_band(
        kicker="TIBO / ALERT",
        title=title,
        tone=tone,
        right_stat=(f"{len(items)} 条", short_sens),
        active_blips=len(items),
    )

    rows: list[Any] = []
    for idx, item in enumerate(items):
        if item.post is not None:
            rows.append(_post_row(item.post, compact=False, event=item.event, divider=(idx > 0)))
        elif item.event is not None:
            rows.append(_event_row(item.event, now=now, divider=(idx > 0)))

    return _wrap_page(
        "Tibo 重置推送",
        header,
        _panel(*rows, gap=16, padding=[20, 24]),
        _footer_strip(source_states, page=page, has_links=bool(items)),
    )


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
                win = f"{win}（截止 {fmt_bjt(item.event.window_end)}）" if win else f"截止 {fmt_bjt(item.event.window_end)}"
            lines.append("预计窗口：" + win)
        if item.url:
            lines.append(item.url)
    return "\n".join(lines)
