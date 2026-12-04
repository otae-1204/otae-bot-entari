from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from typing import Any


KIND_LIVE = "live"
KIND_VIDEO = "video"
KIND_DYNAMIC = "dynamic"
SUPPORTED_KINDS = {KIND_LIVE, KIND_VIDEO, KIND_DYNAMIC}


@dataclass(slots=True)
class TargetInfo:
    kind: str
    uid: str
    name: str = ""
    room_id: str = ""
    avatar_url: str = ""
    latest_id: str = ""
    latest_ts: int = 0
    is_live: bool = False
    last_title: str = ""
    last_cover: str = ""
    last_desc: str = ""
    url: str = ""
    live_started_at: int = 0  # API start time, persisted across bot restarts.
    live_last_seen_at: int = 0  # Last successful observation of an ongoing stream.


@dataclass(slots=True)
class LiveObservation:
    """One round's view of a live room; `is_live` never means "we failed to look"."""

    uid: str
    room_id: str = ""
    is_live: bool = False
    title: str = ""
    cover: str = ""
    started_at: int = 0
    uname: str = ""
    face: str = ""


@dataclass(frozen=True, slots=True)
class SeenItem:
    """One item the poller has already handled, keyed by (kind, uid, item_id)."""

    kind: str
    uid: str
    item_id: str
    published_at: int = 0


@dataclass(slots=True)
class BiliEvent:
    """A detected change waiting to be turned into outbox rows."""

    kind: str
    uid: str
    card: "BiliCard"
    seen: SeenItem | None = None
    event_key: str = ""


@dataclass(slots=True)
class OutboxRow:
    """One pending notification for one subscriber."""

    id: int
    event_key: str
    kind: str
    uid: str
    card_type: str
    subscriber_type: str
    subscriber_id: str
    card_json: str
    created_at: int
    attempts: int = 0
    next_attempt_at: int = 0
    last_error: str = ""

    def card(self) -> BiliCard:
        return BiliCard.from_json(self.card_json)


@dataclass(slots=True)
class Subscription:
    target_kind: str
    target_uid: str
    subscriber_type: str
    subscriber_id: str


# 附加条目（module_dynamic.additional）的种类；卡片按种类选配色与图标。
ATTACHMENT_RESERVE = "reserve"
ATTACHMENT_VOTE = "vote"
ATTACHMENT_COMMON = "common"
ATTACHMENT_GOODS = "goods"
ATTACHMENT_UGC = "ugc"


@dataclass(slots=True)
class BiliForward:
    """转发动态里被转发的原动态；``deleted`` 表示原动态已失效或被删除。"""

    author: str = ""
    kind: str = ""  # 类型标签：投稿视频 / 专栏 / 直播 / 原动态 ...
    title: str = ""
    text: str = ""
    cover_url: str = ""
    url: str = ""
    deleted: bool = False

    @classmethod
    def from_dict(cls, data: Any) -> BiliForward | None:
        return _from_dict(cls, data) if isinstance(data, dict) else None


@dataclass(slots=True)
class BiliAttachment:
    """动态下方的附加条目：直播预约、投票、商品、通用卡片等。"""

    kind: str
    tag: str = ""  # 条目标签：直播预约 / 动态投票 / UP主的推荐 ...
    title: str = ""
    meta: str = ""  # 一行真实数据，如开播时间与预约人数
    options: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Any) -> BiliAttachment | None:
        if not isinstance(data, dict) or not data.get("kind"):
            return None
        attachment = _from_dict(cls, data)
        attachment.options = [str(item) for item in attachment.options or [] if str(item).strip()]
        return attachment


def _from_dict(cls, data: dict[str, Any]):
    # 只取已知字段：将来加字段或回滚版本时，队列里的行仍能读出。
    known = {item.name for item in fields(cls)}
    return cls(**{key: value for key, value in data.items() if key in known})


@dataclass(slots=True)
class BiliCard:
    card_type: str
    title: str
    author: str = ""
    subtitle: str = ""
    description: str = ""
    cover_url: str = ""
    avatar_url: str = ""
    url: str = ""
    badge: str = ""
    uid: str = ""
    room_id: str = ""
    item_id: str = ""
    published_at: int = 0
    live_started_at: int = 0
    live_duration_seconds: int | None = None  # Estimated at the poll detecting the end.
    # 直播推荐动态（仅顶层条目）：同一 UP 已订阅该直播间时只标记已读，避免开播卡后重复推动态。
    live_dynamic: bool = False
    # 采集时判定的抽奖原因；随队列行持久化，发送前可再次复核。
    lottery_reason: str = ""
    # 以下字段都有默认值：旧版本写进 outbox 的 card_json 没有它们，照样能读出。
    # 动态配图（最多 MAX_CARD_IMAGES 张）与原始总张数；cover_url 仍是第一张。
    image_urls: list[str] = field(default_factory=list)
    image_count: int = 0
    # 转发动态的原动态；None 表示不是转发（旧卡的转发原文仍拼在 description 里）。
    forward: BiliForward | None = None
    # 附加条目：直播预约、投票、商品等。
    attachment: BiliAttachment | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BiliCard:
        card = _from_dict(cls, data)
        card.image_urls = [str(url) for url in card.image_urls or [] if url]
        card.image_count = int(card.image_count or 0)
        card.forward = (
            card.forward
            if isinstance(card.forward, BiliForward)
            else BiliForward.from_dict(card.forward)
        )
        card.attachment = (
            card.attachment
            if isinstance(card.attachment, BiliAttachment)
            else BiliAttachment.from_dict(card.attachment)
        )
        return card

    @classmethod
    def from_json(cls, text: str) -> BiliCard:
        return cls.from_dict(json.loads(text))


# 卡片最多排 9 张图（九宫格），更多的只记总数。
MAX_CARD_IMAGES = 9
