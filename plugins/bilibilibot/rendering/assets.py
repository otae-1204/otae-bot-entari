"""卡片用到的远程图片：经共享素材通道一次取齐，再缩到显示尺寸嵌成 data URI。

整张卡共用一个时间预算；任何一张取不到或解不开都只是这一格缺图（显示占位），
不会让推送失败。B 站图床（hdslb.com）按显示宽度请求缩略图，省下载与解码。
"""

from __future__ import annotations

import base64
import time
from collections.abc import Mapping
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urlsplit

from arclet.letoderea import ExitState
from loguru import logger
from PIL import Image, ImageOps

from otae_bot.infrastructure.http.client import fetch_many_resilient

from ..models import BiliCard

ASSET_NAMESPACE = "bilibilibot-assets"
# 推送不赶时间，但整卡最多等这么久；没取到的显示占位，后台续传留给下次。
IMAGE_BUDGET_SECONDS = 8.0
IMAGE_READ_TIMEOUT_SECONDS = 8.0
IMAGE_MAX_BYTES = 12 * 1024 * 1024

# 向图床请求的宽度（设备像素，pixelRatio 2）。
AVATAR_FETCH_WIDTH = 128
COVER_FETCH_WIDTH = 1600
TILE_FETCH_WIDTH = 800
QUOTE_FETCH_WIDTH = 1460

# 单图封面缩到的最长边；takumi 出图时间随像素数增长。
COVER_MAX_PX = 1600
JPEG_QUALITY = 90
#: The original-URL retry only runs when at least this much of the image budget is left.
MIN_RETRY_SECONDS = 1.0

_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def sized_url(url: str, width: int) -> str:
    """hdslb 图床的按宽缩略图地址；其他主机或已带处理参数的地址原样返回。"""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not (host == "hdslb.com" or host.endswith(".hdslb.com")):
        return url
    if parts.query or parts.fragment or "@" in parts.path:
        return url
    if not parts.path.lower().endswith(_IMAGE_SUFFIXES):
        return url
    return f"{url}@{width}w.jpg"


def _normalized(url: str) -> str:
    url = str(url or "").strip()
    return "https:" + url if url.startswith("//") else url


def card_image_requests(card: BiliCard) -> dict[str, str]:
    """{卡片上的图片地址: 实际请求的地址}，按卡片要显示的内容挑选。"""
    requests: dict[str, str] = {}

    def want(url: str, width: int) -> None:
        url = _normalized(url)
        if url and url not in requests:
            requests[url] = sized_url(url, width)

    want(card.avatar_url, AVATAR_FETCH_WIDTH)
    images = [url for url in card.image_urls if url]
    if card.card_type == "dynamic" and len(images) >= 2:
        for url in images[:9]:
            want(url, TILE_FETCH_WIDTH)
    else:
        want(card.cover_url or (images[0] if images else ""), COVER_FETCH_WIDTH)
    forward = card.forward
    if forward is not None and not forward.deleted:
        want(forward.cover_url, QUOTE_FETCH_WIDTH)
    return requests


async def fetch_card_images(
    card: BiliCard, *, budget_seconds: float = IMAGE_BUDGET_SECONDS
) -> dict[str, bytes]:
    """{卡片上的图片地址: 字节}；取不到的不在结果里。"""
    requests = card_image_requests(card)
    if not requests:
        return {}
    started = time.monotonic()
    images = await _fetch_batch(requests, budget_seconds)
    # A path the thumbnail suffix doesn't work on: try the original once with what's left of the budget.
    originals = {url: url for url, fetched in requests.items() if url not in images and fetched != url}
    remaining = budget_seconds - (time.monotonic() - started)
    if originals and remaining > MIN_RETRY_SECONDS:
        images.update(await _fetch_batch(originals, remaining))
    return images


async def _fetch_batch(requests: Mapping[str, str], budget_seconds: float) -> dict[str, bytes]:
    try:
        resources, failures = await fetch_many_resilient(
            set(requests.values()),
            namespace=ASSET_NAMESPACE,
            timeout_seconds=IMAGE_READ_TIMEOUT_SECONDS,
            max_bytes=IMAGE_MAX_BYTES,
            budget_seconds=budget_seconds,
            log_prefix="[bilibilibot]",
        )
    except ExitState:
        raise
    except Exception as exc:  # noqa: BLE001 - images are optional; the card shows placeholders
        logger.warning(f"[bilibilibot] card image batch failed: {type(exc).__name__}: {exc}")
        return {}
    if failures:
        logger.debug(f"[bilibilibot] {len(failures)} card image(s) missing: {failures}")
    images: dict[str, bytes] = {}
    for url, fetched in requests.items():
        resource = resources.get(fetched)
        if resource is not None and resource.content:
            images[url] = resource.content
    return images


def lookup(images: Mapping[str, bytes], url: str) -> bytes | None:
    return images.get(_normalized(url)) if url else None


# --- 解码与缩放（同步，在线程里跑） ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PreparedImage:
    uri: str
    width: int  # 缩放后的像素尺寸，保持原始宽高比
    height: int


def decode(content: bytes | None) -> Image.Image | None:
    """按 EXIF 摆正，透明部分铺白；坏图返回 None。"""
    if not content:
        return None
    try:
        with Image.open(BytesIO(content)) as source:
            source.seek(0)
            oriented = ImageOps.exif_transpose(source).convert("RGBA")
        image = Image.new("RGB", oriented.size, (255, 255, 255))
        image.paste(oriented, mask=oriented.getchannel("A"))
        return image
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def _jpeg_uri(image: Image.Image) -> str:
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _png_uri(image: Image.Image) -> str:
    buffer = BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def prepare_full(content: bytes | None, *, max_px: int = COVER_MAX_PX) -> PreparedImage | None:
    """完整保留四边的图：只等比缩小，不裁切。"""
    image = decode(content)
    if image is None:
        return None
    if max(image.size) > max_px:
        scale = max_px / max(image.size)
        image = image.resize(
            (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
            Image.Resampling.LANCZOS,
        )
    return PreparedImage(_jpeg_uri(image), image.width, image.height)


def prepare_tile(
    content: bytes | None, width: int, height: int, *, scale: int = 2, scrim: bool = False
) -> str | None:
    """九宫格的一格：按格子比例居中裁切到 2 倍像素；``scrim`` 压暗用于「+N」。"""
    image = decode(content)
    if image is None:
        return None
    fitted = ImageOps.fit(image, (width * scale, height * scale), method=Image.Resampling.LANCZOS)
    if scrim:
        overlay = Image.new("RGBA", fitted.size, (24, 17, 28, 148))
        fitted = Image.alpha_composite(fitted.convert("RGBA"), overlay).convert("RGB")
    return _jpeg_uri(fitted)


def prepare_avatar(content: bytes | None, size: int = 128) -> str | None:
    image = decode(content)
    if image is None:
        return None
    return _png_uri(ImageOps.fit(image, (size, size), method=Image.Resampling.LANCZOS))
