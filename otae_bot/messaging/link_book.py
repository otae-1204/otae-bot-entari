"""Shared channel-scoped registry for quoted ``/link`` source lookup across plugins.

Plugins that send image cards without noisy trailing URLs register their sent
message IDs here. When a user quotes a card and sends ``/link``, the owning
plugin serves the stored links and ``plugins.hyw`` silently yields.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass
from time import monotonic
from typing import Any


@dataclass(frozen=True, slots=True)
class LinkEntry:
    title: str
    url: str


@dataclass(frozen=True, slots=True)
class LinkRecord:
    owner: str
    heading: str
    items: tuple[LinkEntry, ...]


ChannelKey = tuple[str, str, str, str]  # (platform, self_id, guild_id, channel_id)


class LinkBook:
    def __init__(self, *, ttl: float = 7 * 86400, max_entries: int = 2048):
        self.ttl = float(ttl)
        self.max_entries = int(max_entries)
        self._lock = threading.RLock()
        self._entries: OrderedDict[tuple[ChannelKey, str], tuple[float, LinkRecord]] = OrderedDict()

    def _prune_locked(self) -> None:
        now = monotonic()
        for key, (expires, _) in list(self._entries.items()):
            if expires <= now:
                self._entries.pop(key, None)

    def put(
        self,
        channel: ChannelKey,
        message_id: str,
        items: Iterable[LinkEntry],
        *,
        owner: str,
        heading: str = "原帖链接：",
    ) -> None:
        mid = str(message_id or "").strip()
        cleaned = tuple(item for item in items if item.url)
        if not mid or not cleaned:
            return
        norm_channel = tuple(str(part or "") for part in channel)
        with self._lock:
            self._prune_locked()
            key = (norm_channel, mid)  # type: ignore[assignment]
            self._entries[key] = (monotonic() + self.ttl, LinkRecord(owner=owner, heading=heading, items=cleaned))
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def get(self, channel: ChannelKey, message_id: str, *, owner: str | None = None) -> LinkRecord | None:
        mid = str(message_id or "").strip()
        if not mid:
            return None
        norm = tuple(str(part or "") for part in channel)
        with self._lock:
            self._prune_locked()
            hit = self._entries.get((norm, mid))  # type: ignore[arg-type]
            if hit is None:
                # Fallback match on (platform, self_id, channel_id) when guild_id differs or is omitted.
                platform, self_id, _guild_id, channel_id = norm
                for (stored_ch, stored_mid), (_, record) in reversed(self._entries.items()):
                    if stored_mid == mid and stored_ch[0] == platform and stored_ch[1] == self_id and stored_ch[3] == channel_id:
                        hit = (0.0, record)
                        break
            if hit is None:
                return None
            record = hit[1]
            if owner is not None and record.owner != owner:
                return None
            return record

    def has(self, channel: ChannelKey, message_id: str) -> bool:
        return self.get(channel, message_id) is not None

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


link_book = LinkBook()


def channel_key_from_session(session: Any) -> ChannelKey:
    event = getattr(session, "event", None)
    account = getattr(session, "account", None)
    return (
        str(getattr(account, "platform", "") or ""),
        str(getattr(account, "self_id", "") or ""),
        str(getattr(getattr(event, "guild", None), "id", "") or ""),
        str(getattr(getattr(event, "channel", None), "id", "") or ""),
    )


def channel_key_from_target(bot: Any, target: Any) -> ChannelKey:
    guild_id = str(getattr(target, "guild_id", "") or "")
    channel_id = str(getattr(target, "channel_id", "") or guild_id)
    return (
        str(getattr(bot, "platform", "") or ""),
        str(getattr(bot, "self_id", "") or ""),
        guild_id,
        channel_id,
    )


def extract_receipt_ids(receipts: Any) -> list[str]:
    if not receipts:
        return []
    if not isinstance(receipts, (list, tuple)):
        receipts = [receipts]
    ids: list[str] = []
    for item in receipts:
        mid = getattr(item, "id", None)
        if mid is None and isinstance(item, dict):
            mid = item.get("id")
        if mid:
            ids.append(str(mid))
    return list(dict.fromkeys(ids))


def quoted_message_id(session: Any) -> str:
    reply = getattr(session, "reply", None)
    if reply and getattr(reply, "origin", None) and getattr(reply.origin, "id", None):
        return str(reply.origin.id)
    event = getattr(session, "event", None)
    quote = getattr(event, "quote", None)
    if quote is not None and getattr(quote, "id", None):
        return str(quote.id)
    return ""
