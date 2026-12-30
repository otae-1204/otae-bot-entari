"""Collection, normalization, alert merging, and read-only query service for Tibo Radar."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from loguru import logger

from .client import SourceCollection, TiboRadarClient
from .models import (
    COMPLETED_EVENT_KINDS,
    EVENT_CONFIRMED,
    EVENT_EXPECTED_WINDOW,
    EVENT_OBSERVED,
    EVENT_OFFICIAL_ANNOUNCEMENT,
    EVENT_REJECTED,
    EVENT_SUSPECTED,
    EVENT_UNCONFIRMED,
    PUSH_EVENT_STATUSES_BY_SENSITIVITY,
    PUSH_RELEVANCES_BY_SENSITIVITY,
    RELEVANCE_DIRECT,
    RELEVANCE_INDIRECT,
    RELEVANCE_NONE,
    SENSITIVITY_ALL,
    SENSITIVITY_DIRECT,
    SOURCE_CODEX_RESET,
    SOURCE_CODEXRADAR,
    SOURCE_X_RSS,
    RadarAlertItem,
    RadarSnapshot,
    ResetEvent,
    SourceState,
    TiboPost,
    TiboSubscription,
    normalize_sensitivity,
)
from .store import TiboStore


@dataclass(slots=True)
class RadarStatus:
    label: str
    detail: str
    event: ResetEvent | None = None
    active: bool = False
    tone: str = "idle"  # ok | warn | info | bad | idle


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _event_time(event: ResetEvent) -> datetime:
    return event.effective_at or event.announced_at or event.first_seen_at or datetime.min.replace(tzinfo=timezone.utc)


def _format_duration(delta: timedelta) -> str:
    seconds = max(0, int(delta.total_seconds()))
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, _ = divmod(seconds, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}天")
    if hours or days:
        parts.append(f"{hours}小时")
    parts.append(f"{minutes}分钟")
    return "".join(parts)


class TiboRadarService:
    def __init__(self, store: TiboStore, client: TiboRadarClient, llm: Any | None = None):
        self.store = store
        self.client = client
        self.llm = llm
        self._refresh_lock = asyncio.Lock()
        self._refresh_count = 0

    async def refresh(self, *, force: bool = False) -> bool:
        """Fetch and persist sources. Return True when at least one source succeeded."""

        if self._refresh_lock.locked():
            logger.info("[tibo_radar] refresh skipped: previous refresh still running")
            return False
        async with self._refresh_lock:
            result = await self.client.collect(force=force)
            success = False
            grouped: dict[str, list[SourceCollection]] = {}
            for source in result.sources:
                grouped.setdefault(source.source_name, []).append(source)
                if source.state.last_success_at is not None:
                    success = True
            await asyncio.to_thread(
                self._persist,
                tuple(result.sources),
                tuple((name, tuple(items)) for name, items in grouped.items()),
                result.metadata,
            )
            enriched = await self._enrich_pending_posts()
            self._refresh_count += 1
            logger.info(
                "[tibo_radar] refresh finished success={} force={} posts={} events={} llm_enriched={} cycle={}",
                success,
                force,
                sum(len(source.posts) for source in result.sources),
                sum(len(source.events) for source in result.sources),
                enriched,
                self._refresh_count,
            )
            return success

    async def _enrich_pending_posts(self) -> int:
        if self.llm is None or not getattr(self.llm, "enabled", False):
            return 0
        limit = int(getattr(self.llm, "max_per_refresh", 6) or 6)
        candidates = await asyncio.to_thread(self.store.posts_needing_llm, limit=limit)
        if not candidates:
            return 0
        results = await asyncio.gather(
            *(self.llm.analyze_post(post) for post in candidates),
            return_exceptions=True,
        )
        updated = 0
        for post, outcome in zip(candidates, results):
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            if isinstance(outcome, BaseException) or outcome is None:
                continue
            ok = await asyncio.to_thread(
                self.store.apply_llm_enrichment,
                post.post_id,
                translation=outcome.translation,
                analysis=outcome.analysis,
                relevance=outcome.relevance,
                phrases=outcome.phrases,
            )
            if ok:
                updated += 1
        return updated

    @staticmethod
    def _merge_source_states(source_name: str, states: Iterable[SourceState]) -> SourceState:
        states = list(states)
        successful = [state for state in states if state.last_success_at is not None]
        failed = [state for state in states if state.last_error]
        latest_success = max((state.last_success_at for state in successful if state.last_success_at), default=None)
        latest_attempt = max((state.last_attempt_at for state in states if state.last_attempt_at), default=None)
        upstream = max((state.upstream_updated_at for state in states if state.upstream_updated_at), default=None)
        fingerprints = ",".join(sorted({state.fingerprint for state in states if state.fingerprint}))
        return SourceState(
            source_name=source_name,
            last_success_at=latest_success,
            last_attempt_at=latest_attempt,
            upstream_updated_at=upstream,
            fingerprint=fingerprints,
            stale=bool(failed) or any(state.stale for state in states),
            last_error="; ".join(dict.fromkeys(state.last_error for state in failed if state.last_error)),
            consecutive_failures=0 if successful else max((state.consecutive_failures for state in states), default=1),
        )

    def _persist(
        self,
        sources: tuple[SourceCollection, ...],
        grouped: tuple[tuple[str, tuple[SourceCollection, ...]], ...],
        metadata: dict[str, Any],
    ) -> None:
        for source in sources:
            for post in source.posts:
                self.store.upsert_post(post)
            for event in source.events:
                self.store.upsert_event(event)
        for source_name, collections in grouped:
            self.store.upsert_source_state(
                self._merge_source_states(source_name, [item.state for item in collections])
            )
        for key, value in (metadata or {}).items():
            self.store.set_meta(key, value)

    def is_cache_stale(self, max_age_minutes: int, *, now: datetime | None = None) -> bool:
        now = now or _now()
        states = self.store.source_states()
        if not states:
            return True
        latest_success = max((s.last_success_at for s in states if s.last_success_at is not None), default=None)
        if latest_success is None:
            return True
        return (now - latest_success) > timedelta(minutes=max(1, int(max_age_minutes)))

    def snapshot(self, *, post_limit: int = 6, event_limit: int = 20) -> RadarSnapshot:
        return RadarSnapshot(
            posts=self.store.posts(limit=post_limit),
            events=self.store.events(limit=event_limit),
            source_states=self.store.source_states(),
            collected_at=_now(),
        )

    def latest_posts(self, limit: int = 6, *, mode: str = "relevant") -> list[TiboPost]:
        if mode == "all":
            return self.store.posts(limit=limit)
        if mode == "direct":
            return self.store.posts(relevances=(RELEVANCE_DIRECT,), limit=limit)
        return self.store.posts(relevant_only=True, limit=limit)

    def history(self, limit: int = 6) -> list[ResetEvent]:
        return self.store.events(limit=limit, include_rejected=True)

    def latest_confirmed(self) -> ResetEvent | None:
        return self.store.latest_confirmed()

    def latest_completed(self) -> ResetEvent | None:
        return self.store.latest_completed()

    def events_map(self, ids: Iterable[str]) -> dict[str, ResetEvent]:
        return self.store.events_by_ids(ids)

    def posts_map(self, ids: Iterable[str]) -> dict[str, TiboPost]:
        return self.store.posts_by_ids(ids)

    def active_signal(self) -> dict[str, Any] | None:
        value = self.store.get_meta("active_signal")
        return value if isinstance(value, dict) else None

    def timeline_stats(self) -> dict[str, Any]:
        value = self.store.get_meta("timeline_stats")
        return value if isinstance(value, dict) else {}

    def pending_alerts_for_subscription(
        self,
        subscription: TiboSubscription,
        *,
        limit: int = 12,
    ) -> tuple[list[RadarAlertItem], list[TiboPost], list[ResetEvent]]:
        """Collect reset-related pending posts and event updates for a group, merged by post/event ID."""

        sensitivity = normalize_sensitivity(subscription.sensitivity)
        allowed_relevances = PUSH_RELEVANCES_BY_SENSITIVITY[sensitivity]
        allowed_statuses = PUSH_EVENT_STATUSES_BY_SENSITIVITY[sensitivity]

        cursor_at = (
            subscription.last_notified_at.astimezone(timezone.utc).isoformat()
            if subscription.last_notified_at
            else ""
        )
        pending_posts = self.store.posts_after(
            cursor_at,
            subscription.last_notified_post_id,
            limit=limit,
            relevances=allowed_relevances,
        )
        since_dt = subscription.subscribed_at or subscription.last_notified_at
        if since_dt is not None:
            since_dt = since_dt - timedelta(hours=1)
        pending_events = self.store.pending_events_for_subscription(
            subscription.group_id,
            allowed_statuses,
            since=since_dt,
            limit=limit,
        )

        # Merge posts and events sharing the same X status ID so the group gets one unified card.
        merged_by_id: dict[str, RadarAlertItem] = {}
        ordered_ids: list[str] = []
        for post in pending_posts:
            merged_by_id[post.post_id] = RadarAlertItem(item_id=post.post_id, post=post)
            ordered_ids.append(post.post_id)

        for event in pending_events:
            existing = merged_by_id.get(event.event_id)
            if existing is not None:
                existing.event = event
            else:
                linked_post = self.store.post_by_id(event.event_id)
                merged_by_id[event.event_id] = RadarAlertItem(
                    item_id=event.event_id,
                    post=linked_post,
                    event=event,
                )
                ordered_ids.append(event.event_id)

        items = [merged_by_id[item_id] for item_id in ordered_ids][:limit]
        included_ids = {item.item_id for item in items}
        included_posts = [p for p in pending_posts if p.post_id in included_ids]
        included_events = [e for e in pending_events if e.event_id in included_ids]
        return items, included_posts, included_events

    def status(self, *, now: datetime | None = None) -> RadarStatus:
        now = now or _now()
        events = sorted(self.store.events(limit=200), key=_event_time, reverse=True)
        latest_rejected = next((event for event in events if event.status == EVENT_REJECTED), None)
        for event in events:
            announced = event.announced_at or event.effective_at
            age = now - announced if announced else timedelta(days=9999)
            if event.status == EVENT_EXPECTED_WINDOW:
                if event.window_end and event.window_end >= now:
                    detail = event.window_label or "当前处于预计时间窗口内"
                    return RadarStatus("官方预告窗口进行中", detail, event, active=True, tone="warn")
                if age <= timedelta(days=2):
                    return RadarStatus(
                        "预告窗口已届满，暂未核验完成",
                        "预告时间节点不可直接作为已重置依据",
                        event,
                        active=False,
                        tone="warn",
                    )
            elif event.status == EVENT_OFFICIAL_ANNOUNCEMENT and age <= timedelta(days=2):
                return RadarStatus("官方重置预告", "已发布预告，等待实测或官方完成核验", event, active=True, tone="warn")
            elif event.status == EVENT_SUSPECTED and age <= timedelta(days=2):
                return RadarStatus("疑似重置信号", "数据源尚无已核验的完成凭据", event, active=True, tone="info")
            elif event.status in COMPLETED_EVENT_KINDS and age <= timedelta(hours=12):
                label = "近期已确认完成重置" if event.status == EVENT_CONFIRMED else "近期实测已完成重置"
                detail = f"完成于 {_format_duration(age)} 前"
                return RadarStatus(label, detail, event, active=True, tone="ok")

        if latest_rejected and latest_rejected.announced_at and (now - latest_rejected.announced_at) <= timedelta(days=2):
            return RadarStatus("预告未获核验", "数据源已将该候选标记为未兑现", latest_rejected, active=False, tone="bad")

        latest_done = self.latest_completed()
        if latest_done is not None:
            return RadarStatus(
                "暂无进行中的重置预告",
                f"距上次完成重置已过去 {self.duration_since(latest_done, now=now)}",
                None,
                active=False,
                tone="idle",
            )
        return RadarStatus("暂无进行中的重置信号", "可发送 /tibo 历史 查看历史重置记录", None, active=False, tone="idle")

    def stats(self, *, now: datetime | None = None) -> dict[str, Any]:
        return self.store.reset_stats(now=now)

    def source_states(self) -> list[SourceState]:
        return self.store.source_states()

    def source_health_lines(self) -> list[str]:
        now = _now()
        lines: list[str] = []
        for state in self.store.source_states():
            name = self.source_label(state.source_name)
            if state.last_success_at is None:
                freshness = "暂未成功"
            else:
                freshness = f"{_format_duration(now - state.last_success_at)}前更新"
            suffix = "（异常/待恢复）" if state.last_error and state.last_success_at is None else (
                "（存在部分失败）" if state.stale or state.last_error else ""
            )
            lines.append(f"{name}：{freshness}{suffix}")
        return lines or ["暂无数据采集记录"]

    @staticmethod
    def source_label(value: str) -> str:
        return {
            SOURCE_CODEXRADAR: "CodexRadar",
            SOURCE_CODEX_RESET: "Codex-Reset",
            SOURCE_X_RSS: "自建 X 源",
        }.get(value, value)

    @staticmethod
    def relevance_label(value: str) -> str:
        return {
            RELEVANCE_DIRECT: "直接信号",
            RELEVANCE_INDIRECT: "疑似/间接",
            RELEVANCE_NONE: "日常动态",
        }.get(value, "日常动态")

    @staticmethod
    def event_label(value: str) -> str:
        return {
            EVENT_CONFIRMED: "官方确认",
            EVENT_OBSERVED: "实测已重置",
            EVENT_EXPECTED_WINDOW: "预计窗口",
            EVENT_OFFICIAL_ANNOUNCEMENT: "官方预告",
            EVENT_SUSPECTED: "疑似重置",
            EVENT_REJECTED: "未兑现",
            EVENT_UNCONFIRMED: "待核验",
        }.get(value, "待核验")

    @staticmethod
    def sensitivity_label(value: str) -> str:
        resolved = normalize_sensitivity(value)
        if resolved == SENSITIVITY_DIRECT:
            return "仅直接与明确重置信号"
        return "全部重置信号（含疑似/间接）"

    @staticmethod
    def duration_since(event: ResetEvent | None, *, now: datetime | None = None) -> str:
        if event is None:
            return "暂无记录"
        at = event.effective_at or event.announced_at
        return _format_duration((now or _now()) - at) if at else "时间未知"
