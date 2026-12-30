"""Render a card on the shared illustrated frame with a random artwork.

``art_frame`` owns the frame, theme and gallery; this module renders a card on it through the
Afterglow render-server, for every card on that template except /help (which caches per page
on disk):

* the panel is an Afterglow node (``art_panel`` parts); the artwork goes to the render-server as
  a repository path under its ``localRoot``;
* the artwork is drawn at random like /help. How much of it the standee shows depends on
  the card height, which is only known after rendering, so the first draw is from the whole
  gallery; when the rendered height leaves that artwork below the standee floor, the card
  is rendered once more with a fitting one. The height is remembered per card content, so
  the same card picks from fitting artwork straight away next time.
"""

from __future__ import annotations

import hashlib
import io
import json
import random
from dataclasses import dataclass
from typing import Any

from otae_bot.infrastructure.rendering import art_frame
from otae_bot.infrastructure.rendering.afterglow import render_png
from otae_bot.infrastructure.rendering.executor import run_image_render

THEME = art_frame.HelpTheme()
CARD_WIDTH = THEME.page_width
CARD_MAX_HEIGHT = 6000
#: Same as /help.
DEVICE_SCALE_FACTOR = art_frame.PIXEL_RATIO
#: /help's minimum height is sized for a full command table; data cards are often shorter.
DEFAULT_MIN_CARD_HEIGHT = 460

_HEIGHT_MEMORY = 256
_heights: dict[str, int] = {}


@dataclass(frozen=True)
class ArtCard:
    """One card. ``title`` / ``subtitle`` are plain text; ``panel`` is an Afterglow node."""

    title: str
    subtitle: str
    panel: Any
    min_card_height: int = DEFAULT_MIN_CARD_HEIGHT
    document_title: str = ""

    @property
    def key(self) -> str:
        payload = f"{self.title}\0{self.subtitle}\0{_panel_json(self.panel)}\0{self.min_card_height}"
        return hashlib.sha1(payload.encode()).hexdigest()


def _panel_json(panel: Any) -> str:
    wire = panel.to_dict() if hasattr(panel, "to_dict") else panel
    return json.dumps(wire, ensure_ascii=False, sort_keys=True)


def candidates(height: int | None) -> tuple[art_frame.Artwork, ...]:
    """Artwork whose subject the standee still shows at this height; all when unknown."""
    return art_frame.candidates(height, art_frame.shared_gallery(), THEME)


def _remember(key: str, height: int) -> None:
    if len(_heights) >= _HEIGHT_MEMORY and key not in _heights:
        _heights.clear()
    _heights[key] = height


def card_document(card: ArtCard, art: art_frame.Artwork, *, expected_height: int | None = None):
    """The Afterglow document of a card on ``art``."""
    return art_frame.frame_document(
        card.title,
        card.subtitle,
        art,
        card.panel,
        THEME,
        min_card_height=card.min_card_height,
        expected_height=expected_height,
        document_title=card.document_title,
    )


async def _shoot(card: ArtCard, art: art_frame.Artwork) -> bytes:
    return await render_png(
        await run_image_render(card_document, card, art, expected_height=_heights.get(card.key)),
        theme=art_frame.afterglow_theme(),
        profile=art_frame.afterglow_profile(THEME),
        label=f"art-card {card.document_title or card.title}",
    )


def _png_height(png: bytes) -> int:
    from PIL import Image

    with Image.open(io.BytesIO(png)) as image:
        return image.height


async def render_card(card: ArtCard, *, rng: random.Random | None = None) -> bytes:
    """Render to PNG with a random artwork that fits the card's height."""
    rng = rng or random
    art = rng.choice(candidates(_heights.get(card.key)))
    png = await _shoot(card, art)
    height = round(_png_height(png) / art_frame.PIXEL_RATIO)
    _remember(card.key, height)
    fitting = candidates(height)
    if art not in fitting:
        png = await _shoot(card, rng.choice(fitting))
    return png


__all__ = [
    "CARD_MAX_HEIGHT",
    "CARD_WIDTH",
    "DEFAULT_MIN_CARD_HEIGHT",
    "DEVICE_SCALE_FACTOR",
    "THEME",
    "ArtCard",
    "candidates",
    "card_document",
    "render_card",
]
