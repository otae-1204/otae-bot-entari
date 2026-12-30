"""公共资源按需加载。首查等待完整结果，过期后单次后台刷新。"""
from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import httpx
from loguru import logger

from ..announcements.models import BEIJING, digest
from ..announcements.source import OfficialAnnouncementSource
from ..providers.akedata import (
    fetch_akedata_manifest,
    fetch_akedata_table,
    game_version_label,
    major_version_entries,
)
from ..rendering.resource_models import (
    PermanentResources,
    ResourceHistory,
    VersionResources,
)
from . import oem_client
from .akedata_extractor import VERSION_TABLES
from .budget_rules import BUDGET_TABLES, BudgetRules
from .bulletin_extractor import fetch_bulletins, releases
from .cache import SNAPSHOT_PATH, Snapshot, load_snapshot, save_snapshot
from .calculator import calculate_with_rules, select_view
from .checkins import CHECKIN_TABLES
from .fetch import fetch_retry
from .models import Tables
from .periodic import PASS_TABLES, PURCHASE_TABLES

REFRESH_SECONDS = 600


async def fetch_builds(entries: tuple[dict, ...]) -> tuple[Tables, ...]:
    limit = asyncio.Semaphore(4)

    async def table(path, name, *, historical):
        async with limit:
            try:
                return await fetch_retry(fetch_akedata_table, path, name)
            except (httpx.HTTPError, OSError, ValueError) as exc:
                if historical and name in CHECKIN_TABLES and (
                    isinstance(exc, ValueError)
                    or (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 404)
                ):
                    return {}
                if name not in BUDGET_TABLES:
                    raise
                logger.warning("[endfield] 个人估算缺少 {}，下次刷新重试", name)
                return {}

    async def build(index, entry) -> Tables:
        historical = index < len(entries) - 1
        names = VERSION_TABLES + (PURCHASE_TABLES if historical else PASS_TABLES + BUDGET_TABLES)
        rows = await asyncio.gather(*(table(entry["tableCfgPath"], name, historical=historical) for name in names))
        return dict(zip(names, rows, strict=True))

    return tuple(await asyncio.gather(*(build(i, entry) for i, entry in enumerate(entries))))


async def refresh_snapshot(previous: Snapshot | None) -> Snapshot:
    source = OfficialAnnouncementSource()
    manifest, first, channels = await asyncio.gather(
        fetch_retry(fetch_akedata_manifest, fresh=True), fetch_retry(source.fetch_page, 1), oem_client.channels(),
    )
    entries = major_version_entries(manifest)
    versions = tuple(game_version_label(entry["id"]) for entry in entries)
    revision = digest([
        BUDGET_TABLES,
        [entry["id"] for entry in entries], manifest.get("sharedRevision"),
        [(row["cid"], row["title"], row["displayTime"]) for row in first], channels,
    ])
    if previous and previous.budget and previous.permanent_details and previous.revision == revision:
        return replace(previous, checked_at=time.time())

    articles, builds, counts = await asyncio.gather(
        fetch_bulletins(source, first), fetch_builds(entries),
        oem_client.robot_counts(channels, previous.robot_counts if previous else {}),
    )
    timeline = releases(versions, articles)
    robots = oem_client.robot_deltas(versions, channels, counts)
    history, budget, details = await asyncio.to_thread(calculate_with_rules, timeline, builds, robots)
    if not all(builds[-1][name] for name in BUDGET_TABLES):
        revision = ""
    return Snapshot(revision, time.time(), history, counts, budget, details)


def _needs_refresh(snapshot: Snapshot | None, *, budget: bool, permanent: bool) -> bool:
    return (snapshot is None or (budget and snapshot.budget is None)
            or (permanent and snapshot.permanent_details is None))


class ResourceService:
    def __init__(self, path: Path = SNAPSHOT_PATH):
        self.path = path
        self.snapshot: Snapshot | None = None
        self._task: asyncio.Task | None = None
        self._loaded = False
        self._lock = asyncio.Lock()
        self._retry_at = 0.0

    async def cached(self) -> Snapshot | None:
        if not self._loaded:
            async with self._lock:
                if not self._loaded:
                    self.snapshot = await asyncio.to_thread(load_snapshot, self.path)
                    self._loaded = True
        return self.snapshot

    async def loading_required(self, *, budget: bool = False, permanent: bool = False) -> bool:
        snapshot = await self.cached()
        missing = _needs_refresh(snapshot, budget=budget, permanent=permanent)
        return missing and time.monotonic() >= self._retry_at

    async def _refresh(self) -> Snapshot:
        try:
            updated = await refresh_snapshot(self.snapshot)
        except Exception:
            self._retry_at = time.monotonic() + 60
            logger.exception("[endfield] 版本资源刷新失败")
            if self.snapshot is None:
                raise
            return self.snapshot
        self.snapshot = updated
        try:
            await asyncio.to_thread(save_snapshot, self.path, updated)
        except OSError as exc:
            logger.warning("[endfield] 资源快照写入失败，继续使用内存结果：{}", exc)
        return updated

    async def _current(self, *, budget: bool = False, permanent: bool = False) -> Snapshot:
        snapshot = await self.cached()
        missing = _needs_refresh(snapshot, budget=budget, permanent=permanent)
        if snapshot and not missing and time.time() - snapshot.checked_at < REFRESH_SECONDS:
            return snapshot
        if time.monotonic() < self._retry_at:
            if snapshot:
                return snapshot
            raise RuntimeError("版本资源正在等待重试")
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._refresh())
            self._task.add_done_callback(lambda task: task.cancelled() or task.exception())
        # 旧版快照只有合计。仅在查询需要新增字段时等待刷新，其余查询可继续使用已有数据。
        if snapshot and not missing:
            return snapshot
        return await asyncio.shield(self._task)

    async def history(self) -> ResourceHistory:
        return (await self._current()).history

    async def rules(self) -> BudgetRules:
        snapshot = await self._current(budget=True)
        if snapshot.budget is None:
            raise RuntimeError("尚未完成当期资源核算")
        return snapshot.budget

    async def query(
        self, version: str, flags: tuple[str, ...], *, tier: str = "零氪",
    ) -> VersionResources | ResourceHistory | PermanentResources:
        if version == "常驻":
            details = (await self._current(permanent=True)).permanent_details
            if details is None:
                raise RuntimeError("尚未完成常驻资源核算")
            return details
        history = await self.history()
        return select_view(
            history, version, datetime.now(BEIJING).date(), tier=tier,
            credit="--含额外" in flags or "--含信用" in flags,
            signin="--含额外" in flags or "--含月签" in flags,
        )

    async def close(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


resource_service = ResourceService()
