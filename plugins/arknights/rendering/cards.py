"""Attendance card entry and text hygiene for the Arknights Skland plugin.

The card itself is the Afterglow one in :mod:`.attendance` (the Endfield attendance layout in the Arknights
colours). Reward icons come only from the approved bundled artwork; no remote URL is fetched or embedded from
API or user input, and every string the card shows goes through :func:`sanitize_text`.
"""

from __future__ import annotations

import re

from .icons import reward_icon_url

# Defence in depth: even though every card string comes from our own client,
# no URL-like token is allowed to reach the renderer as text.
_REMOTE_URL = re.compile(r"\b(?:https?|data|file|blob)\s*:[^\s\"'<>]*", re.IGNORECASE)
_URL_PLACEHOLDER = "[已省略链接]"


def sanitize_text(value: object) -> str:
    """Strip URL-like substrings so no remote resource can enter the document."""
    return _REMOTE_URL.sub(_URL_PLACEHOLDER, str(value if value is not None else ""))


# The card (it reads ``sanitize_text`` from here at call time, so this import is not circular).
from .attendance import MAX_CARD_ROWS, draw_attendance_card

__all__ = ["MAX_CARD_ROWS", "draw_attendance_card", "reward_icon_url", "sanitize_text"]
