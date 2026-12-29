"""只统计 OEM 故障机器人。点位分类变化时，不能按宝箱总数做差。"""
from __future__ import annotations

import asyncio
import itertools

from otae_bot.infrastructure.http.client import fetch_json

from .fetch import fetch_retry

BASE = "https://data.opendfieldmap.org"


async def _fetch(path: str, ttl: int = 604800):
    return await fetch_retry(fetch_json,
        f"{BASE}/{path.lstrip('/')}", namespace="endfield-oem", ttl_seconds=ttl,
        read_only=True, timeout_seconds=20,
    )


async def channels() -> dict[str, str]:
    history = await _fetch("/channels/history.json", ttl=600)
    manifests = {}
    for entry in sorted(history["versions"], key=lambda entry: entry["generatedAt"], reverse=True):
        version = ".".join(entry["gameVersion"].split("_")[:2])
        manifests.setdefault(version, entry["manifestPath"])
    if not manifests:
        raise ValueError("OEM 没有可用版本")
    return manifests


async def robot_counts(manifests: dict[str, str], cached: dict[str, int]) -> dict[str, int]:
    limit = asyncio.Semaphore(4)

    async def count_points(path: str) -> int:
        async with limit:
            points = await _fetch(path)
        return sum(
            (point[5] if isinstance(point, list) else point["type"]) == "delta_bot"
            for point in points
        )

    async def count_map(path: str) -> int:
        if path in cached:
            return cached[path]
        manifest = await _fetch(path)
        paths = {p["path"] for region in manifest["regions"] for p in region["points"]}
        if not paths:
            raise ValueError("OEM 点位目录为空")
        return sum(await asyncio.gather(*(count_points(p) for p in paths)))

    paths = tuple(manifests.values())
    counts = await asyncio.gather(*(count_map(path) for path in paths))
    return dict(zip(paths, counts, strict=True))


def robot_deltas(versions: tuple[str, ...], manifests: dict[str, str],
                 counts: dict[str, int]) -> dict[str, int]:
    result = {}
    for previous, current in itertools.pairwise(versions):
        if previous in manifests and current in manifests:
            result[current] = max(0, counts[manifests[current]] - counts[manifests[previous]])
    return result
