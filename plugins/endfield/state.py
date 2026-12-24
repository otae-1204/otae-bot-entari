"""终末地插件内各服务与存储的唯一实例；其他模块从这里 import，不要另建。

各单例按首次访问懒初始化，避免机器人启动时急切编译与加载全部子模块。
"""

from __future__ import annotations

from typing import Any

_SINGLETON_NAMES = frozenset({
    "client",
    "service",
    "stage_service",
    "gacha_asset_cache",
    "account_store",
    "official_client",
    "ownership_stats_service",
    "usage_stats_service",
    "official_calendar_source",
    "medal_store",
    "archive_store",
    "collection_refresher",
    "random_wiki_service",
})


def _create(name: str) -> Any:
    if name == "client":
        from .providers.warfarin import WarfarinClient

        return WarfarinClient()
    if name == "service":
        from .catalog.service import EndfieldService

        return EndfieldService(__getattr__("client"))
    if name == "stage_service":
        from .stages.service import EndfieldStageService

        return EndfieldStageService(__getattr__("client"))
    if name == "gacha_asset_cache":
        from .gacha.assets import EndfieldGachaAssetCache

        return EndfieldGachaAssetCache(__getattr__("service"))
    if name == "account_store":
        from .account.store import EndfieldStore

        return EndfieldStore()
    if name == "official_client":
        from .account.client import EndfieldOfficialClient

        return EndfieldOfficialClient()
    if name == "ownership_stats_service":
        from .account.build.service import persist_build
        from .ownership.service import OwnershipStatsService, register_ownership_stats_renderer
        from .rendering.ownership import draw_ownership_stats

        register_ownership_stats_renderer(draw_ownership_stats)
        return OwnershipStatsService(__getattr__("account_store"), __getattr__("official_client"), on_detail=persist_build)
    if name == "usage_stats_service":
        from .usage.service import UsageStatsService

        return UsageStatsService(__getattr__("account_store"), __getattr__("official_client"))
    if name == "official_calendar_source":
        from .calendar.official import OfficialVersionCalendarSource

        return OfficialVersionCalendarSource()
    if name == "medal_store":
        from .medals.store import MedalSnapshotStore

        return MedalSnapshotStore()
    if name == "archive_store":
        from .archives.store import ArchiveSnapshotStore

        return ArchiveSnapshotStore()
    if name == "collection_refresher":
        from .catalog.refresh import CollectionSnapshotRefresher

        return CollectionSnapshotRefresher(
            __getattr__("service"),
            __getattr__("medal_store"),
            __getattr__("archive_store"),
        )
    if name == "random_wiki_service":
        from .catalog.random_wiki import RandomWikiService

        archive_store = __getattr__("archive_store")
        return RandomWikiService(
            __getattr__("service"),
            __getattr__("stage_service"),
            lambda: archive_store.load_current_view(),
        )
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __getattr__(name: str) -> Any:
    if name in globals():
        return globals()[name]
    if name in _SINGLETON_NAMES:
        value = _create(name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | _SINGLETON_NAMES)
