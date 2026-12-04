"""B 站卡片（Afterglow）：文档结构、图片处理、文字规则与出图失败的文字兜底。

结构测试不需要 render-server；最后一组真出图的测试在 render-server 不可达时跳过。
"""

from __future__ import annotations

import asyncio
import base64
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from PIL import Image, ImageChops, ImageDraw

from otae_bot.infrastructure.http.client import HttpResource
from tests.support.loaders import _load_bili_new_module, _load_bili_subpackage

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def bili():
    models = _load_bili_new_module("models")
    package = models.__name__.rsplit(".", 1)[0]
    rendering = _load_bili_subpackage(package, "rendering")
    return SimpleNamespace(
        models=models,
        rendering=rendering,
        cards=sys.modules[package + ".rendering.cards"],
        assets=sys.modules[package + ".rendering.assets"],
        text=sys.modules[package + ".rendering.text"],
        palette=sys.modules[package + ".rendering.palette"],
    )


def _png(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _cover(size=(1280, 720), color=(100, 120, 140)) -> bytes:
    return _png(Image.new("RGB", size, color))


def _wire(bili, card, images=None) -> dict:
    document = bili.cards.bili_card_document(card, images or {})
    return document.model_dump(by_alias=True, exclude_none=True)


def _nodes(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from _nodes(item)


def _texts(wire: dict) -> list[str]:
    return [node["content"] for node in _nodes(wire) if node.get("type") == "Text" and node.get("content")]


def _spans(wire: dict) -> list[dict]:
    return [span for node in _nodes(wire) if node.get("type") == "Text" for span in node.get("spans") or []]


def _images(wire: dict) -> list[dict]:
    return [node for node in _nodes(wire) if node.get("type") == "Image"]


def _photos(wire: dict) -> list[dict]:
    """Image nodes carrying raster pictures (covers, tiles, avatars), not the SVG icons."""
    return [node for node in _images(wire) if not node["src"].startswith("data:image/svg+xml")]


def _has_background(wire: dict, color: str) -> bool:
    return any((node.get("style") or {}).get("background") == color for node in _nodes(wire))


def _card(bili, kind="video", title="同一位主播的同一张封面", **kwargs):
    return bili.models.BiliCard(kind, title, **kwargs)


COVER = "https://i0.hdslb.com/bfs/archive/cover.jpg"


# --- 顶栏：状态由 card_type 决定 ---------------------------------------------------------


@pytest.mark.parametrize(
    "kind,label",
    [("video", "视频"), ("live_on", "已开播"), ("live_off", "已下播"), ("live_idle", "未开播"), ("dynamic", "动态")],
)
def test_status_word_is_large_and_not_controlled_by_badge(bili, kind, label):
    wire = _wire(bili, _card(bili, kind, badge="INCORRECT LEGACY BADGE"))
    status = [node for node in _nodes(wire) if node.get("type") == "Text" and node.get("content") == label]
    assert status and status[0]["style"]["fontSize"] == 32
    assert "INCORRECT LEGACY BADGE" not in _texts(wire)
    assert "BILIBILI" in _texts(wire)


def test_five_status_icons_are_distinct_shapes(bili):
    icons = {bili.palette.status_icon(kind, "#000000") for kind in bili.palette.PALETTES}
    assert len(icons) == 5


def test_status_colours(bili):
    palettes = bili.palette.PALETTES
    assert palettes["video"].rail == palettes["dynamic"].rail == "#FB7299"
    assert palettes["live_on"].rail == "#FF4778"
    assert palettes["live_off"].rail == palettes["live_idle"].rail == "#8993A4"


@pytest.mark.parametrize(
    "seconds,text",
    [
        (None, "本次直播时长未知"),
        (-1, "本次直播时长未知"),
        (59, "本次直播不足 1 分钟"),
        (60, "本次直播约 1 分钟"),
        (3599, "本次直播约 59 分钟"),
        (3600, "本次直播约 1 小时"),
        (90061, "本次直播约 25 小时 1 分钟"),
    ],
)
def test_live_off_header_pill_shows_the_duration(bili, seconds, text):
    wire = _wire(bili, _card(bili, "live_off", live_duration_seconds=seconds))
    assert text in _texts(wire)


@pytest.mark.parametrize("kind", ["video", "live_on", "live_idle", "dynamic"])
def test_other_card_types_do_not_show_a_duration(bili, kind):
    texts = " ".join(_texts(_wire(bili, _card(bili, kind, live_duration_seconds=8280))))
    assert "时长" not in texts and "小时" not in texts


def test_live_on_pill_shows_the_real_start_time_only(bili):
    assert not any(text.startswith("开播于") for text in _texts(_wire(bili, _card(bili, "live_on"))))
    card = _card(bili, "live_on", live_started_at=1_800_000_000)
    assert any(text.startswith("开播于") for text in _texts(_wire(bili, card)))


# --- 单图：完整保留四边 ---------------------------------------------------------------------


@pytest.mark.parametrize("size", [(1280, 720), (540, 960), (1600, 400), (4000, 1), (1, 4000)])
def test_cover_keeps_all_four_corners_and_aspect_ratio(bili, size):
    width, height = size
    source = Image.new("RGB", size, (210, 220, 230))
    draw = ImageDraw.Draw(source)
    colors = [(241, 20, 20), (20, 201, 20), (20, 20, 241), (241, 201, 20)]
    mark = max(1, min(40, width // 4, height // 4))
    for (x, y), color in zip(((0, 0), (width - mark, 0), (0, height - mark), (width - mark, height - mark)), colors):
        draw.rectangle((x, y, x + mark - 1, y + mark - 1), fill=color)
    prepared = bili.assets.prepare_full(_png(source))
    assert max(prepared.width, prepared.height) <= bili.assets.COVER_MAX_PX
    if min(size) >= 40:
        assert abs(prepared.width / prepared.height - width / height) <= 0.02 * width / height
    decoded = Image.open(BytesIO(base64.b64decode(prepared.uri.split(",", 1)[1]))).convert("RGB")
    assert decoded.size == (prepared.width, prepared.height)
    if min(size) >= 40:
        # Corners survive the downscale: no crop.
        for (x, y), color in zip(((2, 2), (decoded.width - 3, 2), (2, decoded.height - 3), (decoded.width - 3, decoded.height - 3)), colors):
            assert all(abs(a - b) <= 40 for a, b in zip(decoded.getpixel((x, y)), color))

    wire = _wire(bili, _card(bili, cover_url=COVER), {COVER: _png(source)})
    cover = [node for node in _photos(wire) if node["src"] == prepared.uri]
    assert len(cover) == 1
    node = cover[0]
    assert node["fit"] == "contain"
    style = node["style"]
    assert style["width"] == bili.cards.COVER_WIDTH
    assert bili.cards.COVER_MIN_HEIGHT <= style["height"] <= bili.cards.COVER_MAX_HEIGHT
    # No rounded clip on the picture itself; the mat around it carries the radius.
    assert "radius" not in style


def test_decode_honors_orientation_and_transparency(bili):
    source = Image.new("RGB", (40, 80), "red")
    exif = source.getexif()
    exif[274] = 6
    buffer = BytesIO()
    source.save(buffer, format="JPEG", exif=exif)
    assert bili.assets.decode(buffer.getvalue()).size == (80, 40)
    transparent = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
    assert bili.assets.decode(_png(transparent)).getpixel((0, 0)) == (255, 255, 255)
    assert bili.assets.decode(b"bad image") is None


def test_failed_cover_shows_a_placeholder_but_text_only_dynamic_does_not(bili):
    failed = _texts(_wire(bili, _card(bili, "dynamic", title="标题", description="正文", cover_url=COVER)))
    assert "封面暂不可用" in failed
    broken = _texts(_wire(bili, _card(bili, cover_url=COVER), {COVER: b"bad image"}))
    assert "封面暂不可用" in broken
    for description in ("纯文字正文", ""):
        text_only = _texts(_wire(bili, _card(bili, "dynamic", title="标题", description=description)))
        assert "封面暂不可用" not in text_only


def test_dynamic_cover_bytes_render_as_the_single_image(bili):
    card = _card(bili, "dynamic", title="标题", description="正文", cover_url=COVER)
    wire = _wire(bili, card, {COVER: _cover()})
    assert "封面暂不可用" not in _texts(wire)
    assert any(node.get("fit") == "contain" for node in _photos(wire))


def test_missing_avatar_falls_back_to_the_initial(bili):
    wire = _wire(bili, _card(bili, author="花园电台", avatar_url="https://x/a.jpg"), {"https://x/a.jpg": b"bad"})
    assert "花" in _texts(wire)


# --- 文字 ---------------------------------------------------------------------------------


def test_prefix_truncated_and_generic_titles_are_hidden(bili):
    body = "【本周直播安排更新】大家久等啦！这周稍微调整了一下开播节奏：\n\n周四 20:00 开荒"

    def titles(title):
        wire = _wire(bili, _card(bili, "dynamic", title=title, description=body))
        return [
            node["content"] for node in _nodes(wire)
            if node.get("type") == "Text" and (node.get("style") or {}).get("fontSize") == 25
        ]

    for title in (body.splitlines()[0][:40], body.splitlines()[0][:12] + "…", "发布了新动态", "", "【本周直播安排"):
        assert titles(title) == []
    assert titles("提弗洛斯首发攻略") == ["提弗洛斯首发攻略"]


def test_paragraphs_keep_line_breaks_and_one_blank_line(bili):
    assert bili.text.paragraphs("一\n二\n\n\n三", max_chars=100, max_paras=10) == ["一", "二", "", "三"]
    long = bili.text.paragraphs("\n".join("段落" * 30 for _ in range(40)), max_chars=700, max_paras=16)
    assert sum(1 for item in long if item) <= 16
    assert sum(len(item) for item in long) <= 701
    assert long[-1].endswith("…")
    assert bili.text.paragraphs("-", max_chars=10, max_paras=2) == []


def test_topics_mentions_and_brackets_are_highlighted(bili):
    body = "【预告】今晚 #明日方舟终末地# 开荒，感谢 @电台房管"
    spans = _spans(_wire(bili, _card(bili, "dynamic", title="", description=body)))
    by_text = {span["text"]: span for span in spans}
    assert by_text["#明日方舟终末地#"]["color"] == "#0095C8"
    assert by_text["@电台房管"]["color"] == "#0095C8"
    assert by_text["【预告】"]["fontWeight"] == 700


def test_text_only_dynamic_sits_on_paper_and_a_forward_does_not(bili):
    paper = bili.palette.PAPER_BG
    assert _has_background(_wire(bili, _card(bili, "dynamic", title="", description="纯文字")), paper)
    forward = bili.models.BiliForward(author="原作者", kind="原动态", text="原文")
    wire = _wire(bili, _card(bili, "dynamic", title="", description="评论", forward=forward))
    assert not _has_background(wire, paper)
    assert "@原作者" in _texts(wire) and "原动态" in _texts(wire)


def test_legacy_forward_text_is_split_into_a_quote(bili):
    card = _card(bili, "dynamic", title="今晚冲", description="今晚冲\n\n// 转发：原动态正文")
    wire = _wire(bili, card)
    texts = _texts(wire)
    assert "转发原动态" in texts
    assert not any("// 转发" in text for text in texts)
    assert any(span["text"] == "原动态正文" for span in _spans(wire))


def test_forward_of_a_deleted_dynamic(bili):
    forward = bili.models.BiliForward(deleted=True)
    texts = _texts(_wire(bili, _card(bili, "dynamic", title="", description="可惜", forward=forward)))
    assert "原动态已失效或作者已删除" in texts


def test_forward_cover_is_shown_inside_the_quote(bili):
    forward = bili.models.BiliForward(author="官方", kind="投稿视频", title="PV 公开", cover_url=COVER)
    wire = _wire(bili, _card(bili, "dynamic", title="", description="看", forward=forward), {COVER: _cover()})
    assert "PV 公开" in _texts(wire) and "投稿视频" in _texts(wire)
    widths = [node["style"]["width"] for node in _photos(wire)]
    assert bili.cards.QUOTE_COVER_WIDTH in widths


# --- 多图 ---------------------------------------------------------------------------------


@pytest.mark.parametrize("count,columns", [(2, 2), (3, 3), (4, 2), (5, 3), (6, 3), (9, 3)])
def test_grid_columns(bili, count, columns):
    assert bili.cards.grid_shape(count)[0] == columns
    urls = [f"https://i0.hdslb.com/bfs/{index}.jpg" for index in range(count)]
    images = {url: _cover((400, 300), (index * 20, 80, 120)) for index, url in enumerate(urls)}
    card = _card(bili, "dynamic", title="", description="返图", image_urls=urls, image_count=count, cover_url=urls[0])
    wire = _wire(bili, card, images)
    tiles = [node for node in _photos(wire) if node.get("fit") == "cover" and node["style"].get("width", 0) > 100]
    assert len(tiles) == count
    rows = [
        node for node in _nodes(wire)
        if node.get("type") == "Stack" and node.get("direction") == "row"
        and node.get("children") and all(child.get("type") == "Image" and child.get("fit") == "cover" for child in node["children"])
    ]
    assert max(len(row["children"]) for row in rows) == columns
    assert f"共 {count} 张图" in " ".join(_texts(wire))


def test_more_than_nine_images_end_with_a_counter(bili):
    urls = [f"https://i0.hdslb.com/bfs/{index}.jpg" for index in range(9)]
    images = {url: _cover((400, 300)) for url in urls}
    card = _card(bili, "dynamic", title="", description="返图", image_urls=urls, image_count=12, cover_url=urls[0])
    texts = _texts(_wire(bili, card, images))
    assert "+3" in texts
    assert any("共 12 张图" in text for text in texts)
    # A failed tile is a placeholder, never a missing push.
    texts = _texts(_wire(bili, card, {}))
    assert "+3" in texts


# --- 附加条目 ------------------------------------------------------------------------------


def test_reservation_and_vote_strips(bili):
    reserve = bili.models.BiliAttachment("reserve", tag="直播预约", title="前瞻陪看", meta="预计 19:30 直播")
    wire = _wire(bili, _card(bili, "dynamic", title="", description="来", attachment=reserve))
    assert {"直播预约", "前瞻陪看", "预计 19:30 直播"} <= set(_texts(wire))
    assert bili.palette.bell_icon("#FB7299") in [node["src"] for node in _images(wire)]
    vote = bili.models.BiliAttachment("vote", tag="动态投票", title="开场曲", options=["甲", "乙"])
    wire = _wire(bili, _card(bili, "dynamic", title="", description="投", attachment=vote))
    assert {"1. 甲", "2. 乙"} <= set(_texts(wire))
    assert bili.palette.poll_icon("#0095C8") in [node["src"] for node in _images(wire)]
    goods = bili.models.BiliAttachment("goods", tag="UP主的推荐", title="立牌", meta="¥39")
    wire = _wire(bili, _card(bili, "dynamic", title="", description="买", attachment=goods))
    assert {"UP主的推荐", "立牌", "¥39"} <= set(_texts(wire))


# --- 健壮性 --------------------------------------------------------------------------------


def test_whitespace_and_huge_fields_still_build(bili):
    _wire(bili, _card(bili, title="   ", author="\n ", subtitle="\t "))
    card = _card(
        bili,
        title="超长标题中英混排 LONG TITLE " * 40,
        author="非常长的主播名字" * 40,
        description="简介也很长，需要自动换行和截断。" * 50,
        uid="1234567890" * 8,
        url="https://www.bilibili.com/video/" + "A" * 200,
    )
    wire = _wire(bili, card, {COVER: b"bad"})
    titles = [node for node in _nodes(wire) if node.get("type") == "Text" and node.get("maxLines")]
    assert titles, "long single-line fields are clamped"


# --- 文字兜底 ------------------------------------------------------------------------------


def test_card_text_carries_the_essentials(bili):
    card_text = bili.rendering.card_text
    live = _card(bili, "live_off", title="晚风电台", author="花园电台", url="https://live.bilibili.com/1", live_duration_seconds=3600)
    text = card_text(live)
    assert text.splitlines()[0] == "【B站已下播】花园电台（本次直播约 1 小时）"
    assert "晚风电台" in text and text.endswith("https://live.bilibili.com/1")
    forward = bili.models.BiliForward(author="官方", title="PV 公开", text="正文")
    dynamic = _card(bili, "dynamic", title="看", description="看", forward=forward, url="https://t.bilibili.com/1", image_count=4)
    text = card_text(dynamic)
    assert "// 转发：@官方 PV 公开 正文" in text
    assert "（共 4 张图）" in text
    deleted = _card(bili, "dynamic", title="", description="可惜", forward=bili.models.BiliForward(deleted=True))
    assert "原动态已失效或作者已删除" in card_text(deleted)


# --- 取图 ---------------------------------------------------------------------------------


def test_sized_url_only_rewrites_plain_hdslb_images(bili):
    sized = bili.assets.sized_url
    assert sized("https://i0.hdslb.com/bfs/a.jpg", 800) == "https://i0.hdslb.com/bfs/a.jpg@800w.jpg"
    assert sized("https://i0.hdslb.com/bfs/a.jpg@100w.jpg", 800).endswith("@100w.jpg")
    assert sized("https://i0.hdslb.com/bfs/a.jpg?x=1", 800).endswith("?x=1")
    assert sized("https://example.com/a.jpg", 800) == "https://example.com/a.jpg"


def test_card_images_come_in_one_budgeted_batch_and_failures_are_just_missing(bili):
    image = _cover((32, 32))
    calls = []

    async def fake_batch(urls, **kwargs):
        urls = list(urls)
        calls.append((urls, kwargs))
        return (
            {url: (None if "avatar" in url else HttpResource(image, "image/png", 200, url)) for url in urls},
            {url: "timeout" for url in urls if "avatar" in url},
        )

    card = _card(bili, cover_url="https://i0.hdslb.com/bfs/cover.png", avatar_url="https://i0.hdslb.com/bfs/avatar.png")
    with patch.object(bili.assets, "fetch_many_resilient", fake_batch):
        images = asyncio.run(bili.assets.fetch_card_images(card))
    assert calls[0][1]["budget_seconds"] == bili.assets.IMAGE_BUDGET_SECONDS
    # The missing thumbnail is retried once at its original address, within what's left of the budget.
    assert [urls for urls, _ in calls[1:]] == [["https://i0.hdslb.com/bfs/avatar.png"]]
    assert calls[1][1]["budget_seconds"] < bili.assets.IMAGE_BUDGET_SECONDS
    assert images == {"https://i0.hdslb.com/bfs/cover.png": image}

    async def broken_batch(urls, **kwargs):
        raise RuntimeError("asset lane down")

    with patch.object(bili.assets, "fetch_many_resilient", broken_batch):
        assert asyncio.run(bili.assets.fetch_card_images(card)) == {}



def test_a_thumbnail_the_image_host_rejects_falls_back_to_the_original(bili):
    image = _cover((32, 32))

    async def thumbnails_rejected(urls, **kwargs):
        urls = list(urls)
        return ({url: (None if "@" in url else HttpResource(image, "image/png", 200, url)) for url in urls},
                {url: "HTTP 404" for url in urls if "@" in url})

    card = _card(bili, cover_url="https://i0.hdslb.com/bfs/cover.png", avatar_url="")
    with patch.object(bili.assets, "fetch_many_resilient", thumbnails_rejected):
        images = asyncio.run(bili.assets.fetch_card_images(card))
    assert images == {"https://i0.hdslb.com/bfs/cover.png": image}

# --- 真出图（需要 render-server） ------------------------------------------------------------


def _render_server_up() -> bool:
    from otae_bot.config.settings import core_settings

    url = core_settings().render.url.strip().rstrip("/")
    if not url:
        return False
    try:
        return httpx.get(f"{url}/health", timeout=1.0, trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


needs_render_server = pytest.mark.skipif(not _render_server_up(), reason="render-server is not reachable")


@needs_render_server
@pytest.mark.parametrize("kind", ["video", "live_on", "live_off", "live_idle", "dynamic"])
def test_cards_render_at_twice_the_logical_width(bili, kind):
    card = _card(bili, kind, author="花园电台", description="正文 #话题#", cover_url=COVER, live_started_at=1_800_000_000)
    png = asyncio.run(bili.cards.render_bili_card(card, {COVER: _cover()}))
    with Image.open(BytesIO(png)) as image:
        assert image.width == bili.cards.CANVAS_WIDTH * bili.cards.PIXEL_RATIO


@needs_render_server
def test_documentation_figure_is_reproducible_by_the_preview_script(tmp_path):
    """docs/images/bilibili-cards-sakura.png must be the script's own output.

    The figure is generated, so a hand-edited or stale copy would silently
    disagree with the card renderer. Regenerate with:
        python scripts/preview/preview_bilibili_cards.py --write-doc-figure
    The script pins the timezone to UTC+8 like the production host. A different
    render-server version may shift pixels; regenerate the figure then.
    """
    regenerated = tmp_path / "bilibili-cards-sakura.png"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/preview/preview_bilibili_cards.py"),
            "--only",
            "video",
            "--output",
            str(tmp_path / "cards"),
            "--write-doc-figure",
            "--doc-figure",
            str(regenerated),
        ],
        check=True,
        cwd=ROOT,
        capture_output=True,
        timeout=180,
    )
    generated = Image.open(regenerated).convert("RGB")
    committed = Image.open(ROOT / "docs/images/bilibili-cards-sakura.png").convert("RGB")
    hint = "regenerate it with scripts/preview/preview_bilibili_cards.py --write-doc-figure"
    assert generated.size == committed.size, f"documentation figure size differs; {hint}"
    assert ImageChops.difference(generated, committed).getbbox() is None, (
        f"documentation figure differs from the preview script output; {hint}"
    )
