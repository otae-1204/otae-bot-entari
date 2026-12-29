"""Help cards: page specs + an art gallery -> themed PNGs shipped under ``assets/image/help``.

Page text lives in ``scripts/help_pages.json``; artworks and their crop focus live in
``assets/image/help/art/gallery.json``. Adding art or pages is a data change: edit the two
JSON files, then run ``scripts/render/render_help_cards.py --write`` (needs the render-server, see
``docs/operations/render_server.md``). See ``docs/development/help_cards.md``.

Layout: blue title banner, then a card whose backdrop is the artwork (blurred), a frosted
panel with the commands, and a sharp "standee" window showing the same artwork. Artwork is
only ever scaled uniformly and cropped around its focus point, never stretched.

The frame, theme, gallery and artwork choice live in ``art_frame`` so other cards on the
same template share them; they are re-exported here for existing callers.
"""

from __future__ import annotations

import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from afterglow_frame import builders as b

from otae_bot.infrastructure.rendering import art_panel as ap
from otae_bot.infrastructure.rendering.afterglow import render_png
from otae_bot.infrastructure.rendering.art_frame import (  # noqa: F401
    ART_DIR,
    CARD_HEIGHT_INSET,
    CARD_WIDTH_INSET,
    GALLERY_PATH,
    PANEL_HEIGHT_INSET,
    PIXEL_RATIO,
    WINDOW_VISIBILITY_FLOOR,
    Artwork,
    Gallery,
    HelpSpecError,
    HelpTheme,
    afterglow_profile,
    afterglow_theme,
    backdrop_ratio,
    candidates,
    frame_document,
    load_gallery,
    window_ratio,
)
from otae_bot.infrastructure.rendering.executor import run_image_render
from otae_bot.infrastructure.rendering.help_images import VARIANT_DIR_NAME

PROJECT_ROOT = Path(__file__).resolve().parents[3]
HELP_IMAGE_DIR = PROJECT_ROOT / "assets/image/help"
PAGES_PATH = PROJECT_ROOT / "scripts/help_pages.json"

DIGEST_KEY = "otae-help-digest"
# Bump when the panel below changes the output, so shipped images are reported stale.
# 5: Afterglow render-server instead of the browser. 6: banner ornament drawn at its own size.
# 7: bold accent commands with em-dash separator so English descriptions never look like subcommands.
TEMPLATE_VERSION = 7


@dataclass(frozen=True)
class HelpItem:
    command: str
    description: str = ""
    badge: str = ""
    example: str = ""


@dataclass(frozen=True)
class HelpSection:
    heading: str
    items: tuple[HelpItem, ...]
    access: str = ""
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class HelpPage:
    id: str
    file: str
    title: str
    columns: tuple[tuple[HelpSection, ...], ...]
    subtitle: str = ""
    footnote: str = ""
    art: tuple[str, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)


@dataclass(frozen=True)
class RenderTarget:
    page: HelpPage
    art: Artwork
    path: Path
    digest: str
    primary: bool


# ---------------------------------------------------------------------------
# Spec loading


def _text(value: Any) -> str:
    return str(value or "").strip()


def parse_item(raw: Any) -> HelpItem:
    """Accept ``"命令  说明"`` strings (two spaces) or ``{"cmd", "desc", "badge"}`` objects."""
    if isinstance(raw, str):
        command, _, description = raw.partition("  ")
        item = HelpItem(command.strip(), description.strip())
    elif isinstance(raw, dict):
        item = HelpItem(
            _text(raw.get("cmd") or raw.get("command")),
            _text(raw.get("desc") or raw.get("description")),
            _text(raw.get("badge")),
            _text(raw.get("example") or raw.get("eg")),
        )
    else:
        raise HelpSpecError(f"help item must be a string or object: {raw!r}")
    if not item.command:
        raise HelpSpecError(f"help item has no command: {raw!r}")
    return item


def parse_section(raw: dict[str, Any]) -> HelpSection:
    heading = _text(raw.get("heading"))
    if not heading:
        raise HelpSpecError(f"help section has no heading: {raw!r}")
    return HelpSection(
        heading=heading,
        items=tuple(parse_item(item) for item in raw.get("items") or ()),
        access=_text(raw.get("access")),
        notes=tuple(_text(note) for note in raw.get("notes") or () if _text(note)),
    )


def parse_page(raw: dict[str, Any]) -> HelpPage:
    page_id, file = _text(raw.get("id")), _text(raw.get("file"))
    if not page_id or not file.endswith(".png"):
        raise HelpSpecError(f"help page needs an id and a .png file: {raw!r}")
    columns = tuple(tuple(parse_section(section) for section in column) for column in raw.get("columns") or ())
    if not any(columns):
        raise HelpSpecError(f"help page {page_id!r} has no sections")
    art = raw.get("art") or ()
    return HelpPage(
        id=page_id,
        file=file,
        title=_text(raw.get("title")),
        columns=columns,
        subtitle=_text(raw.get("subtitle")),
        footnote=_text(raw.get("footnote")),
        art=(art,) if isinstance(art, str) else tuple(art),
        raw=raw,
    )


def load_pages(path: Path = PAGES_PATH) -> list[HelpPage]:
    pages = [parse_page(raw) for raw in json.loads(path.read_text(encoding="utf-8"))["pages"]]
    for key in ("id", "file"):
        seen: set[str] = set()
        for page in pages:
            value = getattr(page, key)
            if value in seen:
                raise HelpSpecError(f"duplicate help page {key}: {value!r}")
            seen.add(value)
    return pages


# ---------------------------------------------------------------------------
# Artwork choice by aspect ratio

def page_height(page: HelpPage, theme: HelpTheme = HelpTheme()) -> int:
    """Rendered height of a page, read from its shipped PNG.

    The layout does not depend on which artwork is used, so the shipped primary is a
    reliable proxy for the height of any artwork on the same page.
    """
    path = HELP_IMAGE_DIR / page.file
    if path.is_file():
        from PIL import Image

        with Image.open(path) as image:
            return image.height
    return theme.min_card_height + CARD_HEIGHT_INSET


def ratio_candidates(
    page: HelpPage,
    gallery: Gallery,
    theme: HelpTheme = HelpTheme(),
) -> tuple[Artwork, ...]:
    """Every gallery artwork this page may use, closest backdrop match first.

    The whole gallery is eligible: the backdrop is blurred and sits behind a frosted
    panel, so cropping it hard costs nothing, while the standee window keeps the subject
    in frame because every crop is centred on the artwork's focus point.
    `WINDOW_VISIBILITY_FLOOR` is the single gate - it drops only artwork that would leave
    the window showing almost nothing, and falls back to the whole gallery when a page is
    so extreme that nothing clears it, so a send can always produce an image.

    The order is by backdrop match so the result is deterministic and the best-fitting
    artwork comes first; the caller draws uniformly from the pool.
    """
    return candidates(page_height(page, theme), gallery, theme)


# ---------------------------------------------------------------------------
# Targets and staleness


def spec_digest(page: HelpPage, art: Artwork, theme: HelpTheme = HelpTheme()) -> str:
    page_fields = {key: value for key, value in page.raw.items() if key != "art"}
    payload = {
        "template": TEMPLATE_VERSION,
        "theme": theme.digest_fields(),
        "page": page_fields,
        "art": art.raw,
        "art_sha256": art.sha256(),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def plan_targets(
    pages: Iterable[HelpPage],
    gallery: Gallery,
    help_dir: Path = HELP_IMAGE_DIR,
    theme: HelpTheme = HelpTheme(),
) -> list[RenderTarget]:
    """One target per page: the first artwork ships as ``<file>``.

    Variants are no longer pre-rendered. The artwork actually sent is picked by
    :func:`ratio_candidates` and rendered on demand by
    ``otae_bot.infrastructure.rendering.help_runtime``, so the shipped PNG only has to
    cover the case where no browser is available.
    """
    targets = []
    for page in pages:
        art = gallery.resolve(page)[0]
        path = help_dir / page.file
        targets.append(RenderTarget(page, art, path, spec_digest(page, art, theme), True))
    return targets


def read_digest(path: Path) -> str | None:
    from PIL import Image

    if not path.is_file():
        return None
    with Image.open(path) as image:
        return (getattr(image, "text", None) or {}).get(DIGEST_KEY)


def stale_targets(targets: Iterable[RenderTarget]) -> list[RenderTarget]:
    return [target for target in targets if read_digest(target.path) != target.digest]


def orphan_variants(targets: Sequence[RenderTarget], help_dir: Path = HELP_IMAGE_DIR) -> list[Path]:
    """Variant PNGs on disk that no page asks for any more."""
    wanted = {target.path.resolve() for target in targets}
    return sorted(
        path for path in (help_dir / VARIANT_DIR_NAME).glob("*/*.png") if path.resolve() not in wanted
    )


# ---------------------------------------------------------------------------
# Panel (Afterglow nodes)

PANEL_WIDTH = 894
COLUMN_GAP = 28
ITEM_SIZE = 18
ITEM_LINE = 25


def _description(item: HelpItem) -> str:
    """The description without a copy of the example (the example gets its own line)."""
    desc_text = item.description
    if item.example and desc_text == item.example:
        return ""
    if item.example and (desc_text.startswith("例:") or desc_text.startswith("例：")):
        return desc_text[3:].strip()
    if item.example and desc_text.strip() == "2腐蚀 200":
        return ""
    return desc_text


COMMAND_COLOR = "#2f4f7f"
PIPE_COLOR = "#8da9cf"


def _command_spans(command: str) -> list[Any]:
    parts = [part.strip() for part in command.split("|")]
    if len(parts) <= 1:
        return [b.span(command, font_weight=700, color=COMMAND_COLOR)]
    spans: list[Any] = []
    for index, part in enumerate(parts):
        if index:
            spans.append(b.span(" | ", font_weight=500, color=PIPE_COLOR))
        if part:
            spans.append(b.span(part, font_weight=700, color=COMMAND_COLOR))
    return spans


def _item_nodes(item: HelpItem, theme: HelpTheme) -> list[Any]:
    description = _description(item)
    style = {"fontSize": ITEM_SIZE, "fontWeight": 500, "color": theme.body_color, "lineHeight": ap.line_height(ITEM_LINE, ITEM_SIZE)}
    if item.badge:
        line = ap.row(
            b.text(spans=_command_spans(item.command), style={**style, "shrink": 0}),
            ap.text(item.badge, 13, color=theme.accent, line_height=18, background="#e3ecf8", radius=8, padding=[0, 6], shrink=0),
            b.text(description, style={**style, "shrink": 1, "minWidth": 0}) if description else None,
            gap=7,
        )
    elif description:
        line = b.text(
            spans=[
                *_command_spans(item.command),
                b.span(" — ", color=theme.accent_soft),
                b.span(description, color=theme.body_color),
            ],
            style=style,
        )
    else:
        line = b.text(item.command, style=style)
    nodes = [line]
    if item.example:
        nodes.append(ap.row(
            ap.text("例", 12, weight=700, color=theme.accent, line_height=16, background="#e2ebf6", radius=4, padding=[0, 5], shrink=0),
            ap.text(item.example, 15, weight=700, color="#434343", line_height=20, background="rgba(0,0,0,0.04)", radius=4,
                    padding=[0, 5], shrink=1, minWidth=0),
            gap=6,
            align="baseline",
            margin=[2, 0, 3, 14],
        ))
    return nodes


def _section_node(section: HelpSection, theme: HelpTheme):
    return ap.column(
        ap.heading(section.heading, section.access),
        *(node for item in section.items for node in _item_nodes(item, theme)),
        *(
            b.text(note, style={
                "fontSize": 17, "fontWeight": 500, "color": "#6b6b6b", "lineHeight": ap.line_height(24, 17),
                "padding": [0, 0, 0, 10], "margin": [6, 0, 0, 0],
                "border": {"left": {"width": 3, "color": theme.accent_soft}},
            })
            for note in section.notes
        ),
    )


def page_panel(page: HelpPage, theme: HelpTheme = HelpTheme()):
    """The page's commands as the frame's panel content."""
    count = max(1, len(page.columns))
    width = (PANEL_WIDTH - COLUMN_GAP * (count - 1)) / count
    return ap.column(
        ap.row(
            *(ap.column(*(_section_node(section, theme) for section in column), gap=20, width=width, shrink=0)
              for column in page.columns),
            gap=COLUMN_GAP,
            align="start",
        ),
        ap.spacer(),
        ap.text(page.footnote, 18, color=theme.body_color, line_height=22, textAlign="end", padding=[12, 0, 0, 0])
        if page.footnote else None,
        grow=1,
    )


def page_document(page: HelpPage, art: Artwork, theme: HelpTheme = HelpTheme()):
    return frame_document(page.title, page.subtitle, art, page_panel(page, theme), theme,
                          expected_height=page_height(page, theme))


# ---------------------------------------------------------------------------
# Rendering and layout checks


async def render_page(page: HelpPage, art: Artwork, theme: HelpTheme = HelpTheme()) -> tuple[bytes, dict[str, Any]]:
    """Render one page with one artwork on the render-server; raw PNG bytes and a size report."""
    from PIL import Image

    png = await render_png(
        await run_image_render(page_document, page, art, theme),
        theme=afterglow_theme(),
        profile=afterglow_profile(theme),
        label=f"help {page.id}.{art.id}",
    )
    with Image.open(io.BytesIO(png)) as image:
        width, height = image.size
    scale = PIXEL_RATIO or 1
    return png, {"width": round(width / scale), "height": round(height / scale)}


def layout_problems(report: dict[str, Any], theme: HelpTheme = HelpTheme()) -> list[str]:
    """Size checks: text that would not fit is clamped (title) or wraps inside its column."""
    problems = []
    if report.get("width") != theme.page_width:
        problems.append(f"width {report.get('width')} != {theme.page_width}")
    if (report.get("height") or 0) > theme.max_height:
        problems.append(f"height {report.get('height')} > {theme.max_height}; trim the text or split the page")
    return problems


def finalize_png(content: bytes, digest: str) -> bytes:
    from PIL import Image, PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text(DIGEST_KEY, digest)
    with Image.open(io.BytesIO(content)) as image:
        buffer = io.BytesIO()
        # 不用 optimize=True：它只省约 6% 体积，却让每张多花近 2 秒。
        image.convert("RGB").save(buffer, format="PNG", pnginfo=info, compress_level=3)
    return buffer.getvalue()


def iter_sections(page: HelpPage) -> Iterator[HelpSection]:
    for column in page.columns:
        yield from column
