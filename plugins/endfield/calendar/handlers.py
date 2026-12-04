"""终末地 /ef 版本日历出图（由 handlers 的指令派发调用）。只用官网版本日历。"""

from __future__ import annotations

from .. import caches
from ..caches import _CALENDAR_CACHE
from ..state import official_calendar_source
from .official_draw import draw_official_version_calendar


async def _render_current_version_calendar() -> bytes:
    generation = caches._ASSET_GENERATION
    official = await official_calendar_source.current()
    return await _CALENDAR_CACHE.get_or_create(
        f"{generation}:official:{official.revision}",
        lambda: draw_official_version_calendar(official),
    )
