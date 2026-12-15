"""McModQuery 插件配置：entari.yml 的 ``plugins: plugins.McModQuery:`` 段。"""

from __future__ import annotations

from otae_bot.config.model import Settings, field
from otae_bot.config.settings import plugin_settings


class McModQuerySettings(Settings):
    """Minecraft 模组查询（Modrinth + MCIM + 可选正文机翻）"""

    mcim_enabled: bool = field(
        default=True,
        description="是否启用 MCIM 镜像（用于获取中文摘要翻译及 CurseForge 独占模组详情）",
    )
    mcim_user_agent: str = field(
        default="otae-bot/1.0",
        description="访问 MCIM 时的固定 User-Agent（上线前需在 mcmod-info-mirror/mcim-rust-api#12 登记）",
    )
    modrinth_user_agent: str = field(
        default="otae-bot/1.0 (https://github.com/otae-1204/otae-bot-entari)",
        description="访问 Modrinth 官方 API 时的 User-Agent",
    )
    alias_files: list[str] = field(
        default_factory=list,
        description="可选的外部中英模组映射表文件路径列表（支持 JSON 或 CSV）",
    )
    glossary_files: list[str] = field(
        default_factory=list,
        description="可选的外部 Minecraft 术语表路径列表（兼容 CFPAOrg/Glossary TSV 与 JSON）",
    )
    translate_provider: str = field(
        default="none",
        description="正文介绍机翻渠道：none（关闭，仅展示清洗原文）、tencent（腾讯云 TMT）、azure（微软 Azure）",
    )
    tencent_secret_id: str = field(
        default="",
        description="腾讯云机器翻译 SecretId（密钥，在 .env 中设置）",
    )
    tencent_secret_key: str = field(
        default="",
        description="腾讯云机器翻译 SecretKey（密钥，在 .env 中设置）",
    )
    tencent_region: str = field(
        default="ap-beijing",
        description="腾讯云机器翻译地域（默认 ap-beijing）",
    )
    azure_translator_key: str = field(
        default="",
        description="微软 Azure Translator 密钥（密钥，在 .env 中设置）",
    )
    azure_translator_region: str = field(
        default="global",
        description="微软 Azure Translator 区域（全局资源留空或填 global）",
    )
    translate_cache_path: str = field(
        default="data/mcmod_translate_cache.sqlite3",
        description="正文翻译结果的内容哈希 SQLite 缓存路径",
    )
    translate_cache_max_entries: int = field(
        default=2000,
        description="正文翻译缓存最大保留条数（超出按 LRU 淘汰）",
    )


def mcmod_settings() -> McModQuerySettings:
    return plugin_settings("McModQuery", McModQuerySettings)
