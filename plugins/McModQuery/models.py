"""McModQuery 结构化数据模型（不可变 dataclass）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ModAlias:
    """一条本地中英模组别名记录。"""

    zh_name: str
    en_name: str = ""
    aliases: tuple[str, ...] = ()
    modrinth_slug: str = ""
    curseforge_id: int | None = None
    zh_intro: str = ""


@dataclass(frozen=True, slots=True)
class ModSummary:
    """列表卡单条模组摘要。"""

    source: str  # "Modrinth" | "CurseForge"
    project_id: str
    slug: str
    title: str
    zh_name: str = ""
    description: str = ""
    zh_description: str = ""
    icon_url: str = ""
    downloads: int = 0
    loaders: tuple[str, ...] = ()
    game_versions: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    project_url: str = ""


@dataclass(frozen=True, slots=True)
class ModIntro:
    """详情卡「模组介绍」区块内容。"""

    lead: str = ""
    bullets: tuple[tuple[str, str], ...] = ()
    source_label: str = ""
    translated: bool = False


@dataclass(frozen=True, slots=True)
class ModDetail:
    """详情卡完整模组信息。"""

    source: str  # "Modrinth" | "CurseForge"
    project_id: str
    slug: str
    title: str
    zh_name: str = ""
    description: str = ""
    zh_description: str = ""
    body_raw: str = ""
    intro: ModIntro = ModIntro()
    icon_url: str = ""
    featured_image_url: str = ""
    gallery_urls: tuple[str, ...] = ()
    gallery_total: int = 0
    downloads: int = 0
    followers: int | None = None
    updated_date: str = ""
    loaders: tuple[str, ...] = ()
    game_versions: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    client_side: str = "unknown"
    server_side: str = "unknown"
    license_id: str = ""
    project_url: str = ""


@dataclass(frozen=True, slots=True)
class ModQueryResult:
    """一次 `/mod` 查询的结果：要么精确详情卡，要么多条列表卡。"""

    query: str
    resolved_query: str = ""
    detail: ModDetail | None = None
    items: tuple[ModSummary, ...] = ()
    used_mcim_translation: bool = False

    @property
    def is_empty(self) -> bool:
        return self.detail is None and not self.items
