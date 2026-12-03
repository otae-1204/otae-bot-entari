"""档案条目：解析分流后的单条卡视图。

`build_entries` 与 `entry_view` 只接收 `ArchiveSnapshotView`，不构造
`ArchiveSnapshotStore`：`JsonStore` 只在构造时读一次文件，第二个实例看不到
`handlers.archive_store` 刷新后的内存。
"""

from __future__ import annotations

import re
from dataclasses import replace

from ..catalog.models import ArchiveItemView, ArchiveSnapshotView
from ..catalog.views.medals import plain_medal_text
from ..providers.assets import sprite_png
from ..providers.repository import AkeSnapshot
from ..richtext import rich_tag_at
from . import akedata
from .models import ArchiveContentBlock, ArchiveEntryView, IndexEntry

_ENTRY_CACHE: dict[tuple[str, int], tuple[IndexEntry, ...]] = {}
_ENTRY_ORDER: list[tuple[str, int]] = []


def build_entries(view: ArchiveSnapshotView | None) -> tuple[IndexEntry, ...]:
    """条目名进 `display_name`，组名进 `extra_names`。按 (版本, 抓取时间) 缓存。"""
    if view is None:
        return ()
    key = (str(view.version or ""), int(view.fetched_at or 0))
    cached = _ENTRY_CACHE.get(key)
    if cached is not None:
        return cached
    entries: list[IndexEntry] = []
    for item in view.items:
        # 部分档案名带 <@nar.mark> 涂黑标记与零宽空格：候选列表是文字，索引里只放可读名
        name = plain_medal_text(str(item.name or "")).replace("\u200b", "").strip()
        if not name:
            continue
        entries.append(
            IndexEntry(
                kind="archive_entry",
                key=str(item.item_id),
                display_name=name,
                extra_names=_extra_names(item),
                summary=str(item.category_name or ""),
                group=str(item.group_id or ""),
                icon_url=str(item.icon_url or ""),
                subtitle=str(item.page_name or ""),
            )
        )
    entries.sort(key=lambda entry: entry.display_name)
    result = tuple(entries)
    _ENTRY_CACHE[key] = result
    _touch(key)
    return result


def entry_view(view: ArchiveSnapshotView | None, item_id: str) -> ArchiveEntryView:
    """只拷贝快照已有字段：id、名字、页签、分类、组名、图标、版本。"""
    for item in (view.items if view is not None else ()):
        if str(item.item_id) != str(item_id):
            continue
        return ArchiveEntryView(
            item_id=str(item.item_id),
            name=str(item.name or ""),
            page_name=str(item.page_name or ""),
            category_name=str(item.category_name or ""),
            group_name=str(item.group_name or ""),
            group_sub_name=str(item.group_sub_name or ""),
            icon_url=str(item.icon_url or ""),
            version=str(view.version or ""),
        )
    return ArchiveEntryView(item_id=str(item_id), version=str(view.version or ""))


async def with_content(snapshot: AkeSnapshot, view: ArchiveEntryView) -> ArchiveEntryView:
    """补上档案正文：``PrtsAllItem.contentId`` → ``RichContentTable``（标题与段落），段落文字在 I18n。
    任何一张表缺失、或条目没有正文（音像存档等）时原样返回。"""
    items = await akedata.optional_table(snapshot, "PrtsAllItem")
    row = items.get(view.item_id) if isinstance(items, dict) else None
    content_id = str(row.get("contentId") or "") if isinstance(row, dict) else ""
    contents = await akedata.optional_table(snapshot, "RichContentTable") if content_id else {}
    content = contents.get(content_id) if isinstance(contents, dict) else None
    if not isinstance(content, dict):
        return view
    texts = await akedata.texts(snapshot)
    raw = [akedata.text_of(part.get("content"), texts) for part in content.get("contentList") or ()
           if isinstance(part, dict)]
    blocks = content_blocks(raw)
    if not blocks:
        return view
    title = akedata.text_of(content.get("title"), texts).strip()
    return replace(view, content_title="" if title == view.name else title, content=blocks)


_IMAGE_RE = re.compile(r"<image(?P<attrs>[^>]*)>(?P<path>[^<]+)</image>")
_ALIGNS = frozenset({"nar.center", "nar.right", "nar.left"})
_BREAK = "<@nar.enter></>"


def content_blocks(parts: list[str]) -> tuple[ArchiveContentBlock, ...]:
    """RichContentTable 的段落 → 卡片的段：整段插图成图（动图取第一帧），整段对齐标签变成段落对齐，
    ``<@nar.enter></>`` 是空行，``<s>…</s>`` 改写成 ``<@strike>…</>`` 交给渲染层；其余标签保留。"""
    blocks: list[ArchiveContentBlock] = []
    for part in parts:
        text = str(part or "").replace("\r", "").replace("<s>", "<@strike>").replace("</s>", "</>")
        for line in text.split("\n"):
            line = line.strip()
            if not line:
                continue
            image = _IMAGE_RE.fullmatch(line)
            if image is not None:
                name = image.group("path").strip().rsplit("/", 1)[-1]
                if "frameCount" in image.group("attrs"):
                    name = f"{name}_001"
                blocks.append(ArchiveContentBlock("image", image_url=sprite_png("reading", name)))
                continue
            line = _IMAGE_RE.sub("", line)
            if line == _BREAK:
                blocks.append(ArchiveContentBlock("break"))
                continue
            for piece in line.split(_BREAK):
                piece = piece.strip()
                if not piece:
                    continue
                align = ""
                wrapped = rich_tag_at(piece, 0)
                if wrapped is not None and wrapped[3] == len(piece) and wrapped[1] in _ALIGNS:
                    align = "" if wrapped[1] == "nar.left" else wrapped[1].split(".", 1)[1]
                    piece = wrapped[2]
                if re.sub(r"<[@#][^>]+>|</>", "", piece).strip():
                    blocks.append(ArchiveContentBlock("text", piece, align))
    while blocks and blocks[-1].kind == "break":
        blocks.pop()
    return tuple(blocks)


def clear_caches() -> None:
    _ENTRY_CACHE.clear()
    _ENTRY_ORDER.clear()


def _extra_names(item: ArchiveItemView) -> tuple[str, ...]:
    names = [str(item.group_name or "").strip(), str(item.group_sub_name or "").strip()]
    return tuple(dict.fromkeys(name for name in names if name))


def _touch(key: tuple[str, int]) -> None:
    if key in _ENTRY_ORDER:
        _ENTRY_ORDER.remove(key)
    _ENTRY_ORDER.append(key)
    while len(_ENTRY_ORDER) > 2:
        stale = _ENTRY_ORDER.pop(0)
        _ENTRY_CACHE.pop(stale, None)
