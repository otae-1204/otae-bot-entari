"""Afterglow Frame render-server client: one ``AsyncRenderClient`` per event loop.

The render-server (``apps/render-server`` of Afterglow-Frame, ``backend: takumi``) runs as its own
long-lived process, like LLBot: fonts parsed once, caches warm across bot restarts and hot reloads.
Its address is ``otae.render.url`` in ``entari.yml``; see ``docs/operations/render_server.md``.

Cards build a ``PortableDocument`` with ``afterglow_frame.builders`` and call :func:`render_png`.
Images reach the server one of two ways, never as a filesystem path of this machine:

- files shipped in this repository (``assets/``, ``plugins/<名字>/assets/``): :func:`local_src`,
  which the server reads from its ``localRoot`` (the repository root) and caches;
- everything else, remote images included: bytes as :func:`data_uri`. Remote images are fetched
  by the bot's own asset lane (breaker, proxy fallback, card deadline, stale copies) and scaled to
  display size first; the server's ``allowHosts`` stays empty, it never goes to the network.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

import httpx
from loguru import logger

from otae_bot.config.settings import core_settings
from otae_bot.infrastructure.rendering.render_stats import AFTERGLOW, record_render

if TYPE_CHECKING:
    from afterglow_frame import AsyncRenderClient

# libvips logs a worker count for every image at INFO.
logging.getLogger("pyvips").setLevel(logging.WARNING)

REPO_ROOT = Path(__file__).resolve().parents[3]
# A request body above this is logged as a warning: the trigger to move remote images from
# data: URIs to a content-addressed mirror under the server's localRoot.
LARGE_BODY_BYTES = 4 * 1024 * 1024

_LOCAL_TOP_DIRS = ("assets",)
_LOCAL_PLUGIN_ASSETS = ("plugins", "assets")


class RenderError(Exception):
    """A card could not be rendered by the render-server. ``__cause__`` is the SDK error."""


class RenderUnavailable(RenderError):
    """The render-server is not configured, not reachable, busy or too slow: try again later."""


@dataclass(slots=True)
class _Holder:
    loop: asyncio.AbstractEventLoop
    url: str
    http: httpx.AsyncClient
    client: AsyncRenderClient


@dataclass(slots=True, eq=False)
class _Call:
    """One :func:`render_png` in flight. The SDK retries a busy server itself; the hooks see each try."""

    sent: float = 0.0  # perf_counter of the latest try
    tries: int = 0
    busy: bool = False  # turned away (503) and waiting to try again


_holder: _Holder | None = None
_request_bytes: ContextVar[int] = ContextVar("afterglow_request_bytes", default=0)
_call: ContextVar[_Call | None] = ContextVar("afterglow_call", default=None)
_calls: set[_Call] = set()
#: ``maxConcurrent`` the server reported at startup; ``None`` until a probe succeeds.
_server_capacity: int | None = None


async def _record_request_size(request: httpx.Request) -> None:
    _request_bytes.set(int(request.headers.get("content-length") or 0))
    call = _call.get()
    if call is not None:
        call.sent = time.perf_counter()
        call.tries += 1
        call.busy = False


async def _record_response(response: httpx.Response) -> None:
    call = _call.get()
    if call is not None:
        call.busy = response.status_code == 503


def _client() -> AsyncRenderClient:
    """The client of the running loop; scripts and tests run several loops one after another."""
    global _holder
    settings = core_settings().render
    url = settings.url.strip().rstrip("/")
    if not url:
        raise RenderUnavailable("出图服务未配置（otae.render.url 为空）")
    loop = asyncio.get_running_loop()
    holder = _holder
    if holder is not None and holder.loop is loop and holder.url == url and not holder.http.is_closed:
        return holder.client
    # trust_env=False: a loopback service must never go through HTTP(S)_PROXY.
    http = httpx.AsyncClient(
        timeout=httpx.Timeout(settings.timeout, connect=settings.connect_timeout),
        trust_env=False,
        event_hooks={"request": [_record_request_size], "response": [_record_response]},
    )
    from afterglow_frame import AsyncRenderClient

    _holder = _Holder(loop, url, http, AsyncRenderClient(url, http_client=http))
    # A client left behind by a finished loop cannot be closed from this one; its sockets go with it.
    return _holder.client


async def render_png(
    document: Any,
    *,
    theme: Any = None,
    profile: Any = None,
    width: float | None = None,
    pixel_ratio: float | None = None,
    label: str = "",
) -> bytes:
    """Render ``document`` to PNG bytes; ``label`` names the card in logs.

    Raises :class:`RenderUnavailable` when the server cannot take the render now, and
    :class:`RenderError` for a document the server refuses (a bug in the card).
    """
    from afterglow_frame import (
        AfterglowError,
        PageTooLargeError,
        RenderBusyError,
        RenderNetworkError,
        RenderValidationError,
    )

    client = _client()
    name = label or "card"
    started = time.perf_counter()
    call = _Call(sent=started)
    token = _call.set(call)
    _calls.add(call)
    ok = False
    try:
        result = await client.render_png(
            document, theme=theme, profile=profile, width=width, pixel_ratio=pixel_ratio
        )
        ok = True
    except (RenderNetworkError, RenderBusyError) as error:
        logger.warning(f"[afterglow] {name}: render-server unavailable: {error}")
        raise RenderUnavailable("出图服务暂时不可用") from error
    except RenderValidationError as error:
        logger.error(f"[afterglow] {name}: document refused:\n{error}")
        raise RenderError("卡片数据无效") from error
    except PageTooLargeError as error:
        logger.error(f"[afterglow] {name}: too large ({_request_bytes.get()} request bytes): {error}")
        raise RenderError("卡片过大") from error
    except AfterglowError as error:
        logger.error(f"[afterglow] {name}: render failed: {error}")
        raise RenderError("出图失败") from error
    finally:
        _calls.discard(call)
        _call.reset(token)
        record_render(AFTERGLOW, time.perf_counter() - started, ok)
    size = _request_bytes.get()
    retried = f"retries={call.tries - 1} waited={(call.sent - started) * 1000:.0f}ms " if call.tries > 1 else ""
    stages = " ".join(f"{key}={value:.0f}" for key, value in result.timings.items())
    message = (
        f"[afterglow] {name}: {result.width}x{result.height} in {result.elapsed * 1000:.0f}ms "
        f"{retried}"
        f"request={size / 1024:.0f}KiB {stages}".rstrip()
    )
    if size > LARGE_BODY_BYTES:
        logger.warning(message + " (large request: consider a localRoot mirror for its images)")
    else:
        logger.debug(message)
    return result.content


def render_queue_snapshot() -> dict:
    """Renders of this process in flight on the render-server, those waiting to retry a busy server,
    and the server's ``maxConcurrent`` (``None`` while unknown)."""
    return {
        "inflight": len(_calls),
        "waiting": sum(1 for call in _calls if call.busy),
        "concurrency": _server_capacity,
    }


def local_src(path: str | Path) -> str:
    """The document ``src`` of a file shipped in this repository (``/plugins/x/assets/a.png``).

    Only ``assets/…`` and ``plugins/<名字>/assets/…`` are served: the server's ``localRoot`` is the
    repository root, and this keeps documents from naming anything else (``data/``, ``.env``).
    """
    candidate = Path(path)
    absolute = candidate if candidate.is_absolute() else REPO_ROOT / candidate
    try:
        relative = absolute.resolve().relative_to(REPO_ROOT)
    except ValueError:
        raise ValueError(f"not a file of this repository: {path}") from None
    parts = PurePosixPath(*relative.parts).parts
    allowed = (len(parts) >= 2 and parts[0] in _LOCAL_TOP_DIRS) or (
        len(parts) >= 4 and parts[0] == _LOCAL_PLUGIN_ASSETS[0] and parts[2] == _LOCAL_PLUGIN_ASSETS[1]
    )
    if not allowed:
        raise ValueError(f"not under assets/ or plugins/<名字>/assets/: {path}")
    if relative.suffix.lower() in (".svg", ".svgz"):
        raise ValueError("Afterglow assets must be raster images")
    return "/" + "/".join(parts)


_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def sniff_image_type(content: bytes) -> str | None:
    for signature, media_type in _SIGNATURES:
        if content.startswith(signature):
            return media_type
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    head = content[:512].lstrip()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return "image/svg+xml"
    return None


def data_uri(content: bytes, media_type: str | None = None) -> str:
    """Inline a raster image. Only card builders may supply SVG, through ``svg_uri``."""
    kind = sniff_image_type(content)
    if kind in (None, "image/svg+xml") or (media_type and media_type != kind):
        raise ValueError("not a PNG, JPEG, GIF or WebP image")
    return f"data:{kind};base64,{base64.b64encode(content).decode('ascii')}"


def _rasterize_svg(svg: str, pixel_ratio: float) -> str:
    import pyvips

    image = pyvips.Image.svgload_buffer(svg.encode("utf-8"), scale=pixel_ratio)
    return data_uri(image.pngsave_buffer(compression=2, keep=pyvips.enums.ForeignKeep.NONE), "image/png")

# Medal walls contain up to ten embedded PNGs. Limit how many of those large keys and
# results stay resident without evicting the frequently reused tiles and icons.
_small_svg = lru_cache(maxsize=128)(_rasterize_svg)
_large_svg = lru_cache(maxsize=8)(_rasterize_svg)

def svg_uri(svg: str, *, pixel_ratio: float = 2) -> str:
    """Rasterize a card's self-contained SVG to an inline PNG in the document builder's worker."""
    render = _large_svg if len(svg) > 32 * 1024 else _small_svg
    return render(svg, pixel_ratio)


async def probe_render_server() -> None:
    """``GET /health`` once at startup, logged. Never raises: a missing server only costs a warning."""
    global _server_capacity
    url = core_settings().render.url.strip()
    if not url:
        logger.info("[afterglow] otae.render.url is empty: the Afterglow render pipeline is off")
        return
    from afterglow_frame import AfterglowError

    try:
        health = await _client().health()
    except AfterglowError as error:
        logger.warning(
            f"[afterglow] render-server {url} is not reachable ({error}); cards that use it fail until it is up"
        )
        return
    capacity = health.get("maxConcurrent")
    _server_capacity = capacity if isinstance(capacity, int) else None
    logger.info(
        f"[afterglow] render-server {url}: backend={health.get('backend')} warm={health.get('warm')} "
        f"fonts={health.get('fonts')} maxConcurrent={health.get('maxConcurrent')}"
    )


async def close_render_client() -> None:
    global _holder
    holder, _holder = _holder, None
    if holder is None or holder.http.is_closed:
        return
    if holder.loop is not asyncio.get_running_loop():
        return
    await holder.client.aclose()
    await holder.http.aclose()
