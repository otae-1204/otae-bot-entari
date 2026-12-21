"""Command facade for bilibilibot.

This module only serves the `/bili` command path: subscribing, unsubscribing,
refreshing and listing, plus the chat link preview. Polling lives in
`poller.py`, delivery in `notifier.py` and detection in `detect.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Callable

from arclet.entari import Text
from loguru import logger

from otae_bot.infrastructure.rendering.afterglow import RenderError
from otae_bot.messaging.media import png

from .api import BiliAPIError, BiliApi
from .config import bili_settings
from .models import BiliCard, KIND_DYNAMIC, KIND_LIVE, KIND_VIDEO, SUPPORTED_KINDS, TargetInfo
from .refs import parse_target_ref
from otae_bot.infrastructure.lazy import make_lazy_loader as _make_lazy_loader

_LAZY_IMPORTS = {
    'card_text': ('.rendering', 'card_text'),
    'draw_bili_card': ('.rendering', 'draw_bili_card'),
}
__getattr__, _ensure = _make_lazy_loader(globals(), __package__, _LAZY_IMPORTS)
from .store import BiliStore

DEFAULT_PREVIEW_DEDUP_SECONDS = 15.0
_IN_FLIGHT_TTL_SECONDS = 60.0
_DEDUP_BYPASS = object()


@dataclass(slots=True)
class _DedupEntry:
    token: object
    expires_at: float


class LinkPreviewDeduper:
    """Suppress duplicate link previews for the same canonical target in one conversation.

    Covers both in-flight requests (another bot echoing the link while we are
    still fetching/rendering) and a short post-send cooldown window.
    """

    def __init__(
        self,
        cooldown_seconds: float | Callable[[], float] = DEFAULT_PREVIEW_DEDUP_SECONDS,
        *,
        clock: Callable[[], float] = monotonic,
    ):
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._entries: dict[tuple[str, str, str], _DedupEntry] = {}

    def _window(self) -> float:
        raw = self._cooldown() if callable(self._cooldown) else self._cooldown
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return DEFAULT_PREVIEW_DEDUP_SECONDS
        return max(0.0, value)

    def _prune(self, now: float) -> None:
        if len(self._entries) < 64:
            return
        expired = [key for key, entry in self._entries.items() if entry.expires_at <= now]
        for key in expired:
            self._entries.pop(key, None)

    def claim(self, scope: str, kind: str, value: str) -> object | None:
        window = self._window()
        if window <= 0 or not value:
            return _DEDUP_BYPASS
        now = self._clock()
        self._prune(now)
        key = (scope, kind, value)
        existing = self._entries.get(key)
        if existing is not None and existing.expires_at > now:
            return None
        token = object()
        self._entries[key] = _DedupEntry(token=token, expires_at=now + max(window, _IN_FLIGHT_TTL_SECONDS))
        return token

    def commit(self, scope: str, kind: str, value: str, token: object) -> None:
        if token is _DEDUP_BYPASS:
            return
        window = self._window()
        key = (scope, kind, value)
        existing = self._entries.get(key)
        if existing is None or existing.token is not token:
            return
        if window <= 0:
            self._entries.pop(key, None)
            return
        existing.expires_at = self._clock() + window

    def release(self, scope: str, kind: str, value: str, token: object) -> None:
        if token is _DEDUP_BYPASS:
            return
        key = (scope, kind, value)
        existing = self._entries.get(key)
        if existing is not None and existing.token is token:
            self._entries.pop(key, None)


KIND_ALIASES = {
    "all": "all",
    "live": KIND_LIVE,
    "liver": KIND_LIVE,
    "直播": KIND_LIVE,
    "video": KIND_VIDEO,
    "up": KIND_VIDEO,
    "视频": KIND_VIDEO,
    "dynamic": KIND_DYNAMIC,
    "动态": KIND_DYNAMIC,
}


def expand_kinds(raw: str) -> list[str]:
    kind = KIND_ALIASES.get(raw.lower(), KIND_ALIASES.get(raw))
    if kind == "all":
        return [KIND_LIVE, KIND_VIDEO, KIND_DYNAMIC]
    if kind in SUPPORTED_KINDS:
        return [kind]
    raise ValueError(f"unsupported kind: {raw}")


class BiliService:
    def __init__(
        self,
        store: BiliStore,
        client: BiliApi,
        *,
        preview_deduper: LinkPreviewDeduper | None = None,
    ):
        self.store = store
        self.client = client
        self._last_resolve_error = ""
        self.preview_deduper = preview_deduper or LinkPreviewDeduper(
            lambda: bili_settings().preview_dedup_seconds
        )

    # --- follow / unfollow / refresh --------------------------------------

    async def follow(
        self, kind_arg: str, values: list[str], subscriber_type: str, subscriber_id: str
    ) -> tuple[list[str], list[str]]:
        ok: list[str] = []
        failed: list[str] = []
        kinds = expand_kinds(kind_arg)
        for raw in values:
            resolved = await self._resolve_value(raw, kinds)
            if resolved is None:
                failed.append(self._last_resolve_error)
                continue
            uid, live_target, by_room = resolved
            for kind in kinds:
                try:
                    target = (
                        live_target
                        if (kind == KIND_LIVE and live_target is not None)
                        else await self.resolve_target_by_uid(kind, uid)
                    )
                    self._assert_uid_matches(kind, uid, target)
                    await self.store.upsert_target(target)
                    added = await self.store.add_subscription(kind, target.uid, subscriber_type, subscriber_id)
                    label = self._describe(kind, target, by_room=by_room)
                    ok.append(label + ("已订阅" if added else "已存在"))
                except Exception as exc:
                    logger.warning(f"[bilibilibot] follow {kind} {raw} failed: {exc}")
                    failed.append(f"{self._kind_name(kind)} {raw}: {exc}")
        return ok, failed

    async def unfollow(
        self, kind_arg: str, values: list[str], subscriber_type: str, subscriber_id: str
    ) -> tuple[list[str], list[str]]:
        ok: list[str] = []
        failed: list[str] = []
        kinds = expand_kinds(kind_arg)
        for raw in values:
            resolved = await self._resolve_value(raw, kinds, lookup_only=True)
            if resolved is None:
                failed.append(self._last_resolve_error)
                continue
            uid, live_target, _by_room = resolved
            for kind in kinds:
                removed = await self.store.remove_subscription(kind, uid, subscriber_type, subscriber_id)
                target = (
                    live_target
                    if (kind == KIND_LIVE and live_target is not None)
                    else await self.store.get_target(kind, uid)
                )
                label = self._describe(kind, target, uid=uid) if target else f"{self._kind_name(kind)} {uid}"
                (ok if removed else failed).append(label + ("已取关" if removed else "未订阅"))
        return ok, failed

    async def refresh(self, kind_arg: str, values: list[str]) -> tuple[list[str], list[str]]:
        ok: list[str] = []
        failed: list[str] = []
        kinds = expand_kinds(kind_arg)
        for raw in values:
            resolved = await self._resolve_value(raw, kinds)
            if resolved is None:
                failed.append(self._last_resolve_error)
                continue
            uid, live_target, by_room = resolved
            for kind in kinds:
                try:
                    target = (
                        live_target
                        if (kind == KIND_LIVE and live_target is not None)
                        else await self.resolve_target_by_uid(kind, uid)
                    )
                    self._assert_uid_matches(kind, uid, target)
                    await self.store.upsert_target(target)
                    ok.append(self._describe(kind, target, by_room=by_room) + "已刷新")
                except Exception as exc:
                    logger.warning(f"[bilibilibot] refresh {kind} {raw} failed: {exc}")
                    failed.append(f"{self._kind_name(kind)} {raw}: {exc}")
        return ok, failed

    # --- target resolution -------------------------------------------------

    async def resolve_target_by_uid(self, kind: str, uid: str) -> TargetInfo:
        """Resolve one kind from a confirmed UID; no value is ever guessed twice."""
        if kind == KIND_LIVE:
            return await self.client.resolve_live_by_uid(uid)
        if kind == KIND_VIDEO:
            return await self.client.resolve_video_target(uid)
        if kind == KIND_DYNAMIC:
            return await self.client.resolve_dynamic_target(uid)
        raise ValueError(f"unsupported kind: {kind}")

    async def _resolve_value(self, raw: str, kinds: list[str], *, lookup_only: bool = False):
        """Turn one user argument into (uid, live_target, by_room) or None on failure.

        A single value is parsed once, so every kind subscribes to the same
        person. `room:` and live links are only meaningful for live (and all).
        """
        try:
            ref = parse_target_ref(raw)
        except ValueError as exc:
            self._last_resolve_error = str(exc)
            return None

        if ref.by == "uid":
            return ref.value, None, False

        if KIND_LIVE not in kinds:
            self._last_resolve_error = f"直播间号只能用于 live 或 all: {raw}"
            return None

        live_target = await self._live_target_by_room(ref.value, lookup_only=lookup_only)
        if live_target is None:
            return None
        return live_target.uid, live_target, True

    async def _live_target_by_room(self, room_id: str, *, lookup_only: bool) -> TargetInfo | None:
        target = await self.store.get_live_target_by_room(room_id)
        if target is not None:
            return target
        try:
            # Short room ids are not stored verbatim, so ask the API for the long id.
            resolved = await self.client.resolve_live_by_room(room_id)
        except Exception as exc:
            logger.warning(f"[bilibilibot] live room {room_id} resolve failed: {exc}")
            self._last_resolve_error = f"{self._kind_name(KIND_LIVE)} {room_id}: {exc}"
            return None
        stored = await self.store.get_live_target_by_room(resolved.room_id)
        if stored is not None:
            return stored
        if lookup_only:
            self._last_resolve_error = f"{self._kind_name(KIND_LIVE)} {resolved.room_id} 未订阅"
            return None
        return resolved

    def _assert_uid_matches(self, kind: str, uid: str, target: TargetInfo) -> None:
        if str(target.uid) != str(uid):
            logger.error(
                f"[bilibilibot] {kind} resolved UID {target.uid} for {uid}; refusing to subscribe"
            )
            raise BiliAPIError(f"解析出的 UID {target.uid} 与期望的 {uid} 不一致")

    def _describe(self, kind: str, target: TargetInfo | None, *, uid: str = "", by_room: bool = False) -> str:
        if target is None:
            return f"{self._kind_name(kind)} {uid}"
        details = [f"UID {target.uid}"]
        if kind == KIND_LIVE and target.room_id:
            details.append(f"直播间 {target.room_id}")
        if by_room and kind == KIND_LIVE:
            details.append("按直播间号解析")
        return f"{self._kind_name(kind)} {target.name or target.uid}（{'，'.join(details)}）"

    def _kind_name(self, kind: str) -> str:
        return {KIND_LIVE: "直播", KIND_VIDEO: "视频", KIND_DYNAMIC: "动态"}.get(kind, kind)

    # --- listing and preview ----------------------------------------------

    async def list_subscriptions(
        self, subscriber_type: str, subscriber_id: str, kind_arg: str | None = None
    ) -> list[str]:
        kinds = expand_kinds(kind_arg) if kind_arg else [KIND_LIVE, KIND_VIDEO, KIND_DYNAMIC]
        lines: list[str] = []
        for kind in kinds:
            rows = await self.store.subscriptions_for_subscriber(subscriber_type, subscriber_id, kind)
            lines.append(f"{self._kind_name(kind)}:")
            if not rows:
                lines.append("  (空)")
                continue
            for sub, target in rows:
                name = target.name if target else sub.target_uid
                extra = f" room {target.room_id}" if target and target.room_id else ""
                lines.append(f"  - {name} ({sub.target_uid}{extra})")
        return lines

    async def preview_link(self, text: str, *, scope: str = "") -> BiliCard | None:
        """Render one chat link into a card; None when unknown or deduplicated."""
        parsed = await self.client.parse_link(text)
        if parsed is None:
            return None
        token = self.preview_deduper.claim(scope, parsed.kind, parsed.value)
        if token is None:
            logger.debug(
                f"[bilibilibot] link preview deduplicated: scope={scope or '-'} {parsed.kind}:{parsed.value}"
            )
            return None
        claimed: list[tuple[str, str, object]] = [(parsed.kind, parsed.value, token)]
        try:
            card = await self.client.card_for_link(parsed)
            if card is None:
                for kind, value, claim_token in claimed:
                    self.preview_deduper.release(scope, kind, value, claim_token)
                return None
            resolved_value = card.room_id if parsed.kind == KIND_LIVE and card.room_id else ""
            if resolved_value and resolved_value != parsed.value:
                resolved_token = self.preview_deduper.claim(scope, parsed.kind, resolved_value)
                if resolved_token is None:
                    for kind, value, claim_token in claimed:
                        self.preview_deduper.release(scope, kind, value, claim_token)
                    logger.debug(
                        f"[bilibilibot] link preview deduplicated after resolve: "
                        f"scope={scope or '-'} {parsed.kind}:{resolved_value}"
                    )
                    return None
                claimed.append((parsed.kind, resolved_value, resolved_token))
            for kind, value, claim_token in claimed:
                self.preview_deduper.commit(scope, kind, value, claim_token)
            return card
        except BaseException:
            for kind, value, claim_token in claimed:
                self.preview_deduper.release(scope, kind, value, claim_token)
            raise

    async def card_to_segment(self, card: BiliCard):
        """The card as an image; plain text when the render-server cannot draw it."""
        _ensure('card_text', 'draw_bili_card')
        try:
            return png(await draw_bili_card(card))
        except RenderError as exc:
            logger.warning(f"[bilibilibot] link preview card not rendered ({exc}); replying with text")
            return Text(card_text(card))
