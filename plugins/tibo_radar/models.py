"""Domain models for the Tibo reset radar.

The models intentionally keep source evidence next to the normalized values. A
radar alert is useful only when a user can trace it back to the public post or
observation that triggered it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping


SOURCE_CODEXRADAR = "codexradar"
SOURCE_CODEX_RESET = "codex-reset"
SOURCE_X_RSS = "x-rss"

RELEVANCE_DIRECT = "direct"
RELEVANCE_INDIRECT = "indirect"
RELEVANCE_NONE = "none"
RELEVANCES = {RELEVANCE_DIRECT, RELEVANCE_INDIRECT, RELEVANCE_NONE}
RELEVANCE_RANK = {
    RELEVANCE_NONE: 0,
    RELEVANCE_INDIRECT: 1,
    RELEVANCE_DIRECT: 2,
}

SENSITIVITY_ALL = "all"
SENSITIVITY_DIRECT = "direct"
SENSITIVITIES = {SENSITIVITY_ALL, SENSITIVITY_DIRECT}

EVENT_OFFICIAL_ANNOUNCEMENT = "official_announcement"
EVENT_EXPECTED_WINDOW = "expected_window"
EVENT_SUSPECTED = "suspected"
EVENT_OBSERVED = "observed"
EVENT_CONFIRMED = "confirmed"
EVENT_UNCONFIRMED = "unconfirmed"
EVENT_REJECTED = "rejected"
EVENT_KINDS = {
    EVENT_OFFICIAL_ANNOUNCEMENT,
    EVENT_EXPECTED_WINDOW,
    EVENT_SUSPECTED,
    EVENT_OBSERVED,
    EVENT_CONFIRMED,
    EVENT_UNCONFIRMED,
    EVENT_REJECTED,
}
COMPLETED_EVENT_KINDS = (EVENT_CONFIRMED, EVENT_OBSERVED)

# Post relevances and event statuses eligible for push under each sensitivity mode.
PUSH_RELEVANCES_BY_SENSITIVITY: dict[str, tuple[str, ...]] = {
    SENSITIVITY_ALL: (RELEVANCE_DIRECT, RELEVANCE_INDIRECT),
    SENSITIVITY_DIRECT: (RELEVANCE_DIRECT,),
}
PUSH_EVENT_STATUSES_BY_SENSITIVITY: dict[str, tuple[str, ...]] = {
    SENSITIVITY_ALL: (
        EVENT_EXPECTED_WINDOW,
        EVENT_OFFICIAL_ANNOUNCEMENT,
        EVENT_SUSPECTED,
        EVENT_OBSERVED,
        EVENT_CONFIRMED,
        EVENT_REJECTED,
    ),
    SENSITIVITY_DIRECT: (
        EVENT_EXPECTED_WINDOW,
        EVENT_OFFICIAL_ANNOUNCEMENT,
        EVENT_OBSERVED,
        EVENT_CONFIRMED,
    ),
}


def parse_datetime(value: Any) -> datetime | None:
    """Parse an ISO timestamp and always return an aware UTC datetime."""

    if isinstance(value, datetime):
        result = value
    elif value:
        text = str(value).strip()
        if not text:
            return None
        try:
            result = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def iso_or_empty(value: datetime | None) -> str:
    return value.astimezone(timezone.utc).isoformat() if value else ""


def normalize_sensitivity(value: str | None) -> str:
    cleaned = str(value or "").strip().lower()
    if cleaned in {"direct", "strict", "直接", "仅直接", "高", "严格"}:
        return SENSITIVITY_DIRECT
    if cleaned in {"all", "default", "suspected", "indirect", "全部", "含疑似", "间接", "标准", "默认"}:
        return SENSITIVITY_ALL
    return SENSITIVITY_ALL


@dataclass(slots=True)
class TiboPost:
    post_id: str
    text: str
    url: str
    source_time: datetime | None = None
    translation: str = ""
    analysis: str = ""
    relevance: str = RELEVANCE_NONE
    phrases: str = ""
    page_updated_at: datetime | None = None
    content_fingerprint: str = ""
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    source_names: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        self.post_id = str(self.post_id).strip()
        self.text = str(self.text or "").strip()
        self.url = str(self.url or "").strip()
        self.relevance = self.relevance if self.relevance in RELEVANCES else RELEVANCE_NONE


@dataclass(slots=True)
class TiboSubscription:
    """A persisted group subscription, its sensitivity mode, and its delivery cursor."""

    group_id: str
    channel_id: str = ""
    enabled: bool = True
    last_notified_at: datetime | None = None
    last_notified_post_id: str = ""
    subscribed_at: datetime | None = None
    baseline_pending: bool = False
    delivery_failures: int = 0
    retry_after: datetime | None = None
    last_delivery_error: str = ""
    last_delivery_mode: str = ""
    account_key: str = ""
    sensitivity: str = SENSITIVITY_ALL

    def __post_init__(self) -> None:
        self.group_id = str(self.group_id).strip()
        self.channel_id = str(self.channel_id or "").strip()
        self.last_notified_post_id = str(self.last_notified_post_id or "").strip()
        self.sensitivity = normalize_sensitivity(self.sensitivity)


@dataclass(slots=True)
class ResetEvent:
    event_id: str
    summary: str
    url: str
    announced_at: datetime | None = None
    effective_at: datetime | None = None
    window_start: datetime | None = None
    window_end: datetime | None = None
    window_label: str = ""
    window_timezone: str = ""
    preview: bool = False
    scope: str = ""
    confidence: str = ""
    source: str = ""
    source_label: str = ""
    reset_kind: str = ""
    event_type: str = ""
    group: str = ""
    audience: tuple[str, ...] = ()
    reason_tags: tuple[str, ...] = ()
    announcement_state: str = ""
    observation_result: str = ""
    reset_verification_status: str = ""
    status: str = EVENT_UNCONFIRMED
    localized_summary: str = ""
    content_fingerprint: str = ""
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    source_names: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.event_id = str(self.event_id).strip()
        self.summary = str(self.summary or "").strip()
        self.url = str(self.url or "").strip()
        if self.status not in EVENT_KINDS:
            self.status = EVENT_UNCONFIRMED


@dataclass(slots=True)
class SourceState:
    source_name: str
    last_success_at: datetime | None = None
    last_attempt_at: datetime | None = None
    upstream_updated_at: datetime | None = None
    fingerprint: str = ""
    stale: bool = False
    last_error: str = ""
    consecutive_failures: int = 0


@dataclass(slots=True)
class RadarAlertItem:
    """One deduplicated push item combining a reset-related post and/or event update."""

    item_id: str
    post: TiboPost | None = None
    event: ResetEvent | None = None

    @property
    def url(self) -> str:
        if self.post and self.post.url:
            return self.post.url
        if self.event and self.event.url:
            return self.event.url
        return ""

    @property
    def timestamp(self) -> datetime | None:
        if self.event:
            return self.event.effective_at or self.event.announced_at or self.event.first_seen_at
        if self.post:
            return self.post.source_time or self.post.first_seen_at or self.post.last_seen_at
        return None


@dataclass(slots=True)
class RadarSnapshot:
    posts: list[TiboPost]
    events: list[ResetEvent]
    source_states: list[SourceState]
    collected_at: datetime
