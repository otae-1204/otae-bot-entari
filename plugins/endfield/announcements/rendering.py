"""Activity digest PNGs: the Afterglow card in ``rendering.announcement`` (style_audit C·25)."""

from __future__ import annotations

from .models import AnnouncementDigest


async def draw_digest(digest: AnnouncementDigest) -> bytes:
    from ..rendering.announcement import draw_digest as draw

    return await draw(digest)


__all__ = ["draw_digest"]
