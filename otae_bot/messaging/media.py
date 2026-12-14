"""Media elements built from bytes — the only way plugins put images and files in a message.

An element made here carries its bytes inline (``data:`` URL). The outbound
pipeline (``otae_bot.pipeline.outbound_media``) uploads them through the sending
account's ``upload.create`` when it has one, so plugins never write temporary
files for sending and no local path ever leaves the bot.

``download`` is the other direction: the bytes behind a received element's ``src``.
"""

from __future__ import annotations

import asyncio
import mimetypes
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path
from threading import Lock
from typing import Any

from arclet.entari import File, Image, MessageChain, Session
from arclet.letoderea import ExitState
from starlette.requests import Request as StarletteRequest
from starlette.responses import FileResponse

_ASSET_CACHE_BYTES = 32 * 1024 * 1024
_assets: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()
_assets_lock = Lock()


def png(data: bytes) -> Image:
    """An image element for PNG bytes."""
    return Image.of(raw=data, mime="image/png")


class PartialPageDelivery(Exception):
    """Some pages were sent before the next page failed."""

    def __init__(self, sent: int):
        super().__init__(f"{sent} pages sent")
        self.sent = sent


async def send_image_pages(session: Session, images: Iterable[Image]) -> None:
    """Track completed sends so a fallback can resume without repeating earlier pages."""
    sent = 0
    try:
        for image in images:
            await session.send(MessageChain([image]))
            sent += 1
    except (ExitState, asyncio.CancelledError):
        raise
    except Exception as exc:
        if sent:
            raise PartialPageDelivery(sent) from exc
        raise


def image(data: bytes, mime: str | None = None) -> Image:
    """An image element for ``data``; the type is detected from the bytes unless given."""
    if mime is None:
        try:
            return Image.of(raw=data)
        except ValueError:  # not recognisable; the platform sniffs the bytes anyway
            mime = "image/png"
    return Image.of(raw=data, mime=mime)


def file(data: bytes, name: str, mime: str | None = None) -> File:
    """A file element; ``name`` is what the recipient sees."""
    mime = mime or mimetypes.guess_type(name)[0] or "application/octet-stream"
    return File.of(raw=data, mime=mime, name=name)


def read_asset(path: str | Path) -> bytes:
    """The bytes of a file shipped with or rendered by the bot, cached while it is unchanged."""
    path = Path(path)
    stat = path.stat()
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    with _assets_lock:
        if (data := _assets.get(key)) is not None:
            _assets.move_to_end(key)
            return data
    data = path.read_bytes()
    with _assets_lock:
        _assets[key] = data
        total = sum(len(value) for value in _assets.values())
        while total > _ASSET_CACHE_BYTES and len(_assets) > 1:
            _, dropped = _assets.popitem(last=False)
            total -= len(dropped)
    return data


def image_file(path: str | Path) -> Image:
    """An image element for a file on disk (help cards, shipped artwork), read as bytes."""
    path = Path(path)
    return image(read_asset(path), mimetypes.guess_type(path.name)[0])


async def download(account: Any, src: str) -> bytes:
    """Bytes behind a received element's ``src`` (``account`` is ``session.account``).

    ``internal:`` URLs are resolved by the Satori server's own proxy. When that server
    runs in this process (entari-plugin-server direct mode) it is called directly: on
    POSIX it listens on a unix socket, which the stock HTTP ``download`` cannot reach.
    Anything else goes through the account's stock ``download``.
    """
    server = getattr(getattr(account, "protocol", None), "server", None)
    if src.startswith("internal:") and server is not None and hasattr(server, "fetch_proxy"):
        response = await server.fetch_proxy(src, _local_request())
        if isinstance(response, FileResponse):
            return await asyncio.to_thread(Path(response.path).read_bytes)
        return bytes(response.body)
    return await account.download(src)


def _local_request() -> StarletteRequest:
    # The proxy only passes it on to the adapter's handle_internal.
    return StarletteRequest({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})

