"""Tibo 雷达的配置：entari.yml 的 ``plugins: plugins.tibo_radar:`` 段。"""

from __future__ import annotations

from otae_bot.config.model import Settings, field
from otae_bot.config.settings import plugin_settings


class TiboRadarSettings(Settings):
    """Tibo 雷达（Codex 重置 / Tibo 重置信号订阅）；全部可留空"""

    refresh_minutes: int = field(default=10, description="采集周期分钟数（2–1440）")
    timeout_seconds: int = field(default=15, description="单次请求超时秒数（3–60）")
    codexradar_enabled: bool = field(default=True, description="是否采集 codexradar.com")
    rss_fallback_enabled: bool = field(default=True, description="是否启用自建 X RSSHub 兜底源")
    rss_fallback_url: str = field(
        default="https://rss.starfreedomx.top/twitter/user/thsottiaux",
        description="自建 X 推文 RSS/Atom 兜底地址",
    )
    rss_fallback_only_when_stale: bool = field(
        default=False,
        description="是否仅在主源异常或滞后时再请求自建 X 兜底源；false 表示每轮并行补齐",
    )
    manual_refresh_cooldown_seconds: int = field(
        default=60,
        description="手动 /tibo 刷新 的冷却秒数（10–3600）",
    )
    subscription_batch: int = field(default=20, description="群订阅每次最多推送条数（1–100）")
    subscription_max_pages: int = field(default=1, description="群订阅每次最多推送页数（1–10）")
    codexradar_url: str = field(default="https://codexradar.com/", description="codexradar 页面地址")
    feed_url: str = field(default="https://codex-reset.com/api/feed?locale=zh", description="动态 feed 接口")
    timeline_url: str = field(
        default="https://codex-reset.com/api/timeline?locale=zh",
        description="重置时间线接口",
    )


def tibo_radar_settings() -> TiboRadarSettings:
    return plugin_settings("tibo_radar", TiboRadarSettings)
