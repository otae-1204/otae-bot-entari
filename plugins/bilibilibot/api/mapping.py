from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..lottery_filter import applies_to, lottery_reason
from ..models import (
    ATTACHMENT_COMMON,
    ATTACHMENT_GOODS,
    ATTACHMENT_RESERVE,
    ATTACHMENT_UGC,
    ATTACHMENT_VOTE,
    KIND_DYNAMIC,
    KIND_VIDEO,
    MAX_CARD_IMAGES,
    BiliAttachment,
    BiliCard,
    BiliForward,
)


BV_RE = re.compile(r"\bBV[0-9A-Za-z]{10}\b")


def bvid_from_url(url: str) -> str:
    from urllib.parse import parse_qs, urlparse

    match = BV_RE.search(url or "")
    if match:
        return match.group(0)
    query = parse_qs(urlparse(url or "").query)
    candidate = query.get("bvid", [""])[0]
    return candidate if BV_RE.fullmatch(candidate) else ""


def bvid_from_card(card: BiliCard) -> str:
    for value in (card.item_id, card.url, card.description):
        bvid = bvid_from_url(value or "")
        if bvid:
            return bvid
    return ""


def _opus_text(major: dict[str, Any]) -> str:
    """Opus 的正文不在 desc 里，只在 major.opus.summary。"""
    summary = (major.get("opus") or {}).get("summary") or {}
    text = str(summary.get("text") or "")
    if text:
        return text
    return "".join(
        str(node.get("text") or node.get("orig_text") or "")
        for node in summary.get("rich_text_nodes") or []
    )


def _forward_text(orig: dict[str, Any]) -> str:
    dynamic = (orig.get("modules") or {}).get("module_dynamic") or {}
    major = dynamic.get("major") or {}
    text = _opus_text(major) if major.get("type") == "MAJOR_TYPE_OPUS" else ""
    return text or str((dynamic.get("desc") or {}).get("text") or "")


def _json_object(value: Any) -> dict[str, Any] | None:
    """Bilibili ships some nested payloads as JSON strings instead of objects."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _image_url(value: Any) -> str:
    url = str(value or "").strip()
    return "https:" + url if url.startswith("//") else url


@dataclass(slots=True)
class _MajorContent:
    """What a ``module_dynamic.major`` contributes: real title, pictures, link, own text."""

    title: str = ""
    images: list[str] = field(default_factory=list)
    url: str = ""
    text: str = ""


# 被转发的原动态在引用卡上显示的类型标签；其余一律「原动态」。
_FORWARD_KIND_LABELS = {
    "MAJOR_TYPE_ARCHIVE": "投稿视频",
    "MAJOR_TYPE_ARTICLE": "专栏",
    "MAJOR_TYPE_LIVE": "直播",
    "MAJOR_TYPE_LIVE_RCMD": "直播",
    "MAJOR_TYPE_PGC": "番剧",
    "MAJOR_TYPE_MUSIC": "音频",
    "MAJOR_TYPE_UGC_SEASON": "合集",
    "MAJOR_TYPE_COURSES": "课程",
}
_FORWARD_DEFAULT_KIND = "原动态"

# 只补标题与封面的 major 类型及其载荷键。
_TITLE_COVER_PAYLOADS = {
    "MAJOR_TYPE_LIVE": "live",
    "MAJOR_TYPE_PGC": "pgc",
    "MAJOR_TYPE_MUSIC": "music",
    "MAJOR_TYPE_COMMON": "common",
    "MAJOR_TYPE_UGC_SEASON": "ugc_season",
    "MAJOR_TYPE_COURSES": "courses",
}


def _live_rcmd_play_info(major: dict[str, Any]) -> dict[str, Any]:
    rcmd = _json_object(major.get("live_rcmd")) or {}
    content = _json_object(rcmd.get("content")) or {}
    return _json_object(content.get("live_play_info")) or {}


def _major_content(major: dict[str, Any]) -> _MajorContent:
    kind = str(major.get("type") or "")
    if kind == "MAJOR_TYPE_OPUS":
        opus = major.get("opus") or {}
        return _MajorContent(
            title=str(opus.get("title") or ""),
            images=[
                _image_url(pic.get("url"))
                for pic in opus.get("pics") or []
                if isinstance(pic, dict) and pic.get("url")
            ],
            url=str(opus.get("jump_url") or ""),
            text=_opus_text(major),
        )
    if kind == "MAJOR_TYPE_DRAW":
        items = (major.get("draw") or {}).get("items") or []
        return _MajorContent(
            images=[
                _image_url(item.get("src"))
                for item in items
                if isinstance(item, dict) and item.get("src")
            ]
        )
    if kind == "MAJOR_TYPE_ARTICLE":
        article = major.get("article") or {}
        covers = [cover for cover in article.get("covers") or [] if cover]
        return _MajorContent(
            title=str(article.get("title") or ""),
            images=[_image_url(covers[0])] if covers else [],
            url=str(article.get("jump_url") or ""),
            text=str(article.get("desc") or ""),
        )
    if kind == "MAJOR_TYPE_ARCHIVE":
        archive = major.get("archive") or {}
        cover = _image_url(archive.get("cover"))
        return _MajorContent(
            title=str(archive.get("title") or ""),
            images=[cover] if cover else [],
            url=str(archive.get("jump_url") or archive.get("url") or ""),
            text=str(archive.get("desc") or ""),
        )
    if kind == "MAJOR_TYPE_LIVE_RCMD":
        info = _live_rcmd_play_info(major)
        cover = _image_url(info.get("cover"))
        return _MajorContent(title=str(info.get("title") or ""), images=[cover] if cover else [])
    payload_key = _TITLE_COVER_PAYLOADS.get(kind)
    if payload_key:
        payload = major.get(payload_key) or {}
        cover = _image_url(payload.get("cover"))
        return _MajorContent(
            title=str(payload.get("title") or ""),
            images=[cover] if cover else [],
            text=str(payload.get("desc") or "") if payload_key == "common" else "",
        )
    return _MajorContent()


def _forward_of(item: dict[str, Any]) -> BiliForward | None:
    """The quoted original of a forward, or None when this item is not a forward."""
    if item.get("type") != "DYNAMIC_TYPE_FORWARD":
        return None
    orig = item.get("orig")
    if not isinstance(orig, dict) or not orig:
        return None
    modules = orig.get("modules") or {}
    author = str((modules.get("module_author") or {}).get("name") or "")
    major = (modules.get("module_dynamic") or {}).get("major") or {}
    if orig.get("type") == "DYNAMIC_TYPE_NONE" or major.get("type") == "MAJOR_TYPE_NONE":
        return BiliForward(author=author, deleted=True)
    content = _major_content(major)
    url = content.url or (f"https://t.bilibili.com/{orig['id_str']}" if orig.get("id_str") else "")
    return BiliForward(
        author=author,
        kind=_FORWARD_KIND_LABELS.get(str(major.get("type") or ""), _FORWARD_DEFAULT_KIND),
        title=content.title,
        text=_forward_text(orig) or content.text,
        cover_url=content.images[0] if content.images else "",
        url="https:" + url if url.startswith("//") else url,
    )


def _node_text(node: Any) -> str:
    return str(node.get("text") or "") if isinstance(node, dict) else ""


def _join_meta(*parts: str) -> str:
    return "  ·  ".join(part.strip() for part in parts if part and part.strip())


def _vote_options(vote: dict[str, Any]) -> list[str]:
    """动态流里的投票通常不带选项；接口给了才列出来。"""
    raw = vote.get("options") or vote.get("items") or []
    options: list[str] = []
    for entry in raw if isinstance(raw, list) else []:
        if isinstance(entry, dict):
            entry = entry.get("desc") or entry.get("text") or entry.get("title") or ""
        if str(entry).strip():
            options.append(str(entry).strip())
    return options


def _attachment_of(additional: dict[str, Any], *, ugc_is_main: bool) -> BiliAttachment | None:
    """The strip shown under a dynamic for its ``additional`` block, if it carries anything."""
    kind = additional.get("type")
    if kind == "ADDITIONAL_TYPE_RESERVE":
        reserve = additional.get("reserve") or {}
        if not reserve.get("title"):
            return None
        return BiliAttachment(
            ATTACHMENT_RESERVE,
            tag="视频预约" if reserve.get("stype") == 1 else "直播预约",
            title=str(reserve.get("title") or ""),
            meta=_join_meta(_node_text(reserve.get("desc1")), _node_text(reserve.get("desc2"))),
        )
    if kind == "ADDITIONAL_TYPE_VOTE":
        vote = additional.get("vote") or {}
        if not vote.get("desc"):
            return None
        joined = int(vote.get("join_num") or 0)
        end_time = int(vote.get("end_time") or 0)
        return BiliAttachment(
            ATTACHMENT_VOTE,
            tag="动态投票",
            title=str(vote.get("desc") or ""),
            meta=_join_meta(
                f"{joined:,} 人参与" if joined > 0 else "",
                f"截止 {datetime.fromtimestamp(end_time).astimezone():%m-%d %H:%M}"
                if end_time > 0
                else "",
            ),
            options=_vote_options(vote),
        )
    if kind == "ADDITIONAL_TYPE_COMMON":
        common = additional.get("common") or {}
        if not common.get("title"):
            return None
        return BiliAttachment(
            ATTACHMENT_COMMON,
            tag=str(common.get("head_text") or ""),
            title=str(common.get("title") or ""),
            meta=_join_meta(str(common.get("desc1") or ""), str(common.get("desc2") or "")),
        )
    if kind == "ADDITIONAL_TYPE_GOODS":
        goods = additional.get("goods") or {}
        items = [
            entry
            for entry in goods.get("items") or []
            if isinstance(entry, dict) and entry.get("name")
        ]
        if not items:
            return None
        return BiliAttachment(
            ATTACHMENT_GOODS,
            tag=str(goods.get("head_text") or ""),
            title=str(items[0].get("name") or ""),
            meta=_join_meta(
                str(items[0].get("price") or ""),
                f"共 {len(items)} 件商品" if len(items) > 1 else "",
            ),
        )
    if kind == "ADDITIONAL_TYPE_UGC" and not ugc_is_main:
        ugc = additional.get("ugc") or {}
        if not ugc.get("title"):
            return None
        return BiliAttachment(
            ATTACHMENT_UGC,
            tag="视频",
            title=str(ugc.get("title") or ""),
            meta=_join_meta(str(ugc.get("duration") or ""), str(ugc.get("desc_second") or "")),
        )
    return None


def _live_rcmd_major(item: dict[str, Any]) -> dict[str, Any] | None:
    """The live-recommendation major of a top-level dynamic, if it is one.

    Only the entry itself counts. A forwarded live recommendation is an ordinary
    forward whose `orig` happens to be a live card, so it must stay a normal
    dynamic card: no room id, no live URL, and no `live_dynamic` mark that the
    detection layer could deduplicate against the live subscription.

    Recognition is gated on the explicit type strings only: a genuine live card
    (`DYNAMIC_TYPE_LIVE` / `MAJOR_TYPE_LIVE`) may also carry a `live_rcmd`
    payload, and treating that as a live-recommendation dynamic would rewrite
    its URL and silently deduplicate it.
    """
    if not isinstance(item, dict):
        return None
    dynamic = (item.get("modules") or {}).get("module_dynamic") or {}
    major = dynamic.get("major") or {}
    if (
        item.get("type") == "DYNAMIC_TYPE_LIVE_RCMD"
        or major.get("type") == "MAJOR_TYPE_LIVE_RCMD"
    ):
        return major
    return None


def _live_rcmd_room_id(major: dict[str, Any]) -> str:
    """Extract the room id from a live-recommendation dynamic, if present."""
    rcmd = _json_object(major.get("live_rcmd")) or {}
    for key in ("room_id", "roomid"):
        value = rcmd.get(key)
        if value:
            return str(value)
    content = _json_object(rcmd.get("content"))
    if content:
        info = _json_object(content.get("live_play_info")) or content
        for key in ("room_id", "roomid"):
            value = info.get(key)
            if value:
                return str(value)
    return ""


def dynamic_item_to_card(item: dict[str, Any], uid: str) -> BiliCard:
    """Map one dynamic feed entry to a card (public form of the old private helper)."""
    modules = item.get("modules") or {}
    author = modules.get("module_author") or {}
    dynamic = modules.get("module_dynamic") or {}
    desc = dynamic.get("desc") or {}
    major = dynamic.get("major") or {}
    opus = major.get("opus") or {}
    additional = dynamic.get("additional") or {}
    live_major = _live_rcmd_major(item)
    live_room_id = _live_rcmd_room_id(live_major) if live_major is not None else ""
    title = "发布了新动态"
    url = f"https://t.bilibili.com/{item.get('id_str')}"
    if live_room_id:
        url = f"https://live.bilibili.com/{live_room_id}"

    major_type = major.get("type")
    content = _major_content(major)
    images = content.images
    ugc_is_main = False
    if major_type in {"MAJOR_TYPE_OPUS", "MAJOR_TYPE_ARTICLE", "MAJOR_TYPE_ARCHIVE"}:
        title = content.title or title
        url = content.url or url
    elif major_type == "MAJOR_TYPE_DRAW":
        pass
    elif additional.get("type") == "ADDITIONAL_TYPE_UGC":
        ugc = additional.get("ugc") or {}
        title = str(ugc.get("title") or title)
        ugc_cover = _image_url(ugc.get("cover"))
        images = [ugc_cover] if ugc_cover else []
        url = str(ugc.get("jump_url") or url)
        ugc_is_main = True
    else:
        # 直播推荐、直播、番剧、音频、通用卡片等只补标题与封面；链接仍指向动态。
        title = content.title or title
    cover = images[0] if images else ""
    # 只有图文动态（Opus / 旧版图片）有多图；视频、专栏等只有一张封面。
    picture_major = major_type in {"MAJOR_TYPE_OPUS", "MAJOR_TYPE_DRAW"}

    # 官号改版后正文放在 Opus 摘要里，desc 常为 null；富文本节点是最后的兜底。
    summary = opus.get("summary") or {}
    text = str(desc.get("text") or summary.get("text") or "")
    if not text:
        text = "".join(
            str(node.get("text") or node.get("orig_text") or "")
            for node in (
                desc.get("rich_text_nodes") or summary.get("rich_text_nodes") or []
            )
        )
    if text and title == "发布了新动态":
        title = text.splitlines()[0][:40] or title
    if url.startswith("//"):
        url = "https:" + url
    return BiliCard(
        KIND_DYNAMIC,
        title=title,
        author=str(author.get("name") or ""),
        description=text,
        cover_url=cover,
        avatar_url=str(author.get("face") or ""),
        url=url,
        badge="DYNAMIC",
        uid=uid,
        room_id=live_room_id,
        item_id=bvid_from_url(url) or str(item.get("id_str") or ""),
        published_at=int(author.get("pub_ts") or 0),
        live_dynamic=live_major is not None,
        lottery_reason=lottery_reason(item) if applies_to(uid) else "",
        image_urls=images[:MAX_CARD_IMAGES] if picture_major else [],
        image_count=len(images) if picture_major else 0,
        forward=_forward_of(item),
        attachment=_attachment_of(additional, ugc_is_main=ugc_is_main),
    )


def video_item_to_card(item: dict[str, Any], uid: str) -> BiliCard:
    bvid = str(item.get("bvid") or "")
    return BiliCard(
        KIND_VIDEO,
        title=str(item.get("title") or ""),
        description=str(item.get("description") or item.get("desc") or ""),
        cover_url=str(item.get("pic") or ""),
        url=f"https://www.bilibili.com/video/{bvid}" if bvid else "",
        badge="VIDEO",
        uid=uid,
        item_id=bvid,
        published_at=int(item.get("created") or 0),
    )


def video_view_to_card(payload: dict[str, Any], bvid: str) -> BiliCard:
    owner = payload.get("owner") or {}
    return BiliCard(
        KIND_VIDEO,
        title=str(payload.get("title") or ""),
        author=str(owner.get("name") or ""),
        description=str(payload.get("desc") or ""),
        cover_url=str(payload.get("pic") or ""),
        avatar_url=str(owner.get("face") or ""),
        url=f"https://www.bilibili.com/video/{bvid}",
        badge="VIDEO",
        uid=str(owner.get("mid") or ""),
        item_id=bvid,
        published_at=int(payload.get("pubdate") or 0),
    )
