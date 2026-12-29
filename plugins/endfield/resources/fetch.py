"""历史快照依赖多页公告与多张表，单个请求超时仅重试该请求。"""
import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

import httpx

T = TypeVar("T")


async def fetch_retry(request: Callable[..., Awaitable[T]], *args, **kwargs) -> T:
    for delay in (0.5, 1.5):
        try:
            return await request(*args, **kwargs)
        except (httpx.TransportError, TimeoutError):
            await asyncio.sleep(delay)
    return await request(*args, **kwargs)
