"""Public-source adapters for the Tibo radar, including self-hosted RSSHub X fallback.

The parser functions are deliberately pure apart from the HTTP wrapper. This
makes changing upstream pages testable with small fixtures and lets the service
keep the last good local cache independently when one source is down.
"""

from __future__ import annotations

import asyncio
import email.utils
import hashlib
import html as html_lib
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

from loguru import logger
from lxml import html as lxml_html

from otae_bot.infrastructure.http.client import fetch_bytes, fetch_json

from .models import (
    EVENT_CONFIRMED,
    EVENT_EXPECTED_WINDOW,
    EVENT_OBSERVED,
    EVENT_OFFICIAL_ANNOUNCEMENT,
    EVENT_REJECTED,
    EVENT_SUSPECTED,
    EVENT_UNCONFIRMED,
    RELEVANCE_DIRECT,
    RELEVANCE_INDIRECT,
    RELEVANCE_NONE,
    SOURCE_CODEX_RESET,
    SOURCE_CODEXRADAR,
    SOURCE_X_RSS,
    ResetEvent,
    SourceState,
    TiboPost,
    parse_datetime,
)


TIBO_HANDLE = "thsottiaux"
TIBO_PROFILE_URL = "https://x.com/thsottiaux"
TIBO_AVATAR_URL = "https://codexradar.com/assets/tibo-x-avatar.jpg"
CODEXRADAR_HOME = "https://codexradar.com/"
CODEX_RESET_FEED = "https://codex-reset.com/api/feed?locale=zh"
CODEX_RESET_TIMELINE = "https://codex-reset.com/api/timeline?locale=zh"
DEFAULT_RSS_FALLBACK_URL = "https://rss.starfreedomx.top/twitter/user/thsottiaux"

_USER_AGENT = "otae-bot-entari-tibo-radar/2.0"
_POST_URL_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/thsottiaux/status/(\d+)(?:[/?#].*)?$", re.I)
_POST_URL_SEARCH_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/thsottiaux/status/(\d+)", re.I)
_RESET_WORD_RE = re.compile(r"\breset(?:s|ting|ed)?\b", re.I)
_FALSE_RESET_RE = re.compile(
    r"\b(?:"
    r"reset\s+(?:my|your|his|her|their|our)\s+(?:sleep|brain|schedule|mind|life|password|router|phone|pc|mac|vibe|clock|day)"
    r"|factory\s+reset"
    r"|hard\s+reset\s+(?:my|your|the)\s+(?:phone|router|laptop|machine|pc)"
    r"|password\s+reset"
    r"|mental\s+reset"
    r"|sleep\s+reset"
    r")\b",
    re.I,
)
_STRONG_RESET_RE = re.compile(
    r"(?:"
    r"\b(?:we(?:'ll|\s+will|\s+are\s+going\s+to|\s+gonna|\s+just)?|going\s+to|gonna)\s+reset\b"
    r"|\bship(?:ping|ped)?\s+(?:a\s+|another\s+)?reset\b"
    r"|\b(?:plus|pro|team|business|enterprise|global|codex|weekly|5h|usage|rate|quota|limit)s?\s+reset(?:s|ting|ed)?\b"
    r"|\breset(?:s|ting|ed)?\s+(?:again|limits?|usage|quotas?|windows?|everyone|all\s+users|plus|pro|today|tomorrow|tonight|now|soon|done|complete|completed|live|rolling|underway|scheduled|lands?|by\s+\d)"
    r"|\banother\s+(?:codex\s+)?reset\b"
    r"|\brate\s+limits?\s+(?:have\s+been\s+|are\s+|will\s+be\s+)?reset\b"
    r"|\b(?:quota|usage\s+limits?)\s+(?:have\s+been\s+|are\s+|will\s+be\s+)?reset\b"
    r")",
    re.I,
)
_INDIRECT_RESET_RE = re.compile(
    r"(?:\breset(?:s|ting|ed)?\b|\b(?:rate|usage|weekly|5h)\s+limits?\b|\bquota(?:s)?\b|\bextra\s+(?:usage|credits?)\b)",
    re.I,
)
_ATOM_NS = "{http://www.w3.org/2005/Atom}"
_CONTENT_NS = "{http://purl.org/rss/1.0/modules/content/}encoded"


class RadarSourceError(RuntimeError):
    """A source could not be fetched or failed its identity/shape checks."""


class RadarSourceParseError(RadarSourceError):
    """A response was available but is not a supported source shape."""


@dataclass(slots=True)
class SourceCollection:
    source_name: str
    posts: list[TiboPost]
    events: list[ResetEvent]
    state: SourceState
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CollectionResult:
    sources: list[SourceCollection]

    @property
    def posts(self) -> list[TiboPost]:
        return [post for source in self.sources for post in source.posts]

    @property
    def events(self) -> list[ResetEvent]:
        return [event for source in self.sources for event in source.events]

    @property
    def metadata(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for source in self.sources:
            if source.metadata:
                merged.update(source.metadata)
        return merged


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fingerprint(parts: Iterable[Any]) -> str:
    payload = json.dumps(list(parts), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _post_id_from_url(url: str) -> str:
    match = _POST_URL_SEARCH_RE.search(str(url or ""))
    return match.group(1) if match else ""


def _canonical_post_url(post_id: str) -> str:
    return f"https://x.com/{TIBO_HANDLE}/status/{post_id}"


def _valid_post_url(url: str, post_id: str) -> bool:
    return bool(_POST_URL_RE.fullmatch(str(url or "").strip())) and _post_id_from_url(url) == str(post_id)


def _clean_multiline(value: Any) -> str:
    return "\n".join(line.strip() for line in str(value or "").replace("\r", "").split("\n")).strip()


def _html_to_multiline(value: str) -> str:
    text = str(value or "")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_lib.unescape(text)
    lines = [" ".join(line.split()) for line in text.replace("\r", "").split("\n")]
    return "\n".join(line for line in lines if line).strip()


def _parse_any_datetime(value: Any) -> datetime | None:
    parsed = parse_datetime(value)
    if parsed is not None:
        return parsed
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _node_text_without_label(node: Any) -> str:
    if node is None:
        return ""
    pieces = node.xpath(".//text()[not(ancestor::b)]")
    return _clean_multiline("".join(pieces))


def _find_first(node: Any, class_name: str) -> Any | None:
    result = node.xpath(
        ".//*[contains(concat(' ', normalize-space(@class), ' '), $class)]",
        **{"class": f" {class_name} "},
    )
    return result[0] if result else None


def classify_raw_tweet_relevance(text: str) -> str:
    """Rule-based relevance classification for raw English Tibo tweets (e.g., X RSS fallback)."""

    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        return RELEVANCE_NONE
    if _FALSE_RESET_RE.search(cleaned):
        return RELEVANCE_NONE
    if _STRONG_RESET_RE.search(cleaned):
        return RELEVANCE_DIRECT
    if _INDIRECT_RESET_RE.search(cleaned):
        return RELEVANCE_INDIRECT
    return RELEVANCE_NONE


def parse_codexradar_html(content: str | bytes, *, collected_at: datetime | None = None) -> SourceCollection:
    """Parse the public CodexRadar Tibo rail.

    Supports both the legacy single-section markup and the current split layout
    (``#reset-radar`` + ``#tibo-updates``). Missing required nodes raises instead
    of returning an empty result so an upstream HTML redesign never wipes cache.
    """

    tree = lxml_html.fromstring(content)
    candidates = tree.xpath("//section[@id='tibo-updates']")
    candidates.extend(
        tree.xpath("//section[contains(concat(' ', normalize-space(@class), ' '), ' desktop-tibo-radar ')]")
    )
    if not candidates:
        raise RadarSourceParseError("CodexRadar Tibo section not found")

    root = None
    post_nodes: list[Any] = []
    seen_roots: set[int] = set()
    for section in candidates:
        if id(section) in seen_roots:
            continue
        seen_roots.add(id(section))
        nodes = section.xpath(".//li[@data-tibo-post-id]")
        if nodes:
            root = section
            post_nodes = nodes
            break

    if root is None or not post_nodes:
        raise RadarSourceParseError("CodexRadar Tibo post list is empty")

    collected_at = collected_at or _now()
    updated_at = parse_datetime(root.get("data-tibo-posts-updated-at"))
    posts: list[TiboPost] = []
    fingerprints: list[Any] = []
    for node in post_nodes:
        post_id = str(node.get("data-tibo-post-id") or "").strip()
        link = node.xpath(".//div[contains(@class,'reset-tibo-post-head')]//a/@href")
        url = str(link[0]).strip() if link else ""
        if not post_id or not _valid_post_url(url, post_id):
            raise RadarSourceParseError(f"invalid Tibo post identity: {post_id!r}")
        time_node = node.xpath(".//div[contains(@class,'reset-tibo-post-head')]//time/@datetime")
        source_time = parse_datetime(time_node[0] if time_node else None)
        original = _node_text_without_label(_find_first(node, "reset-tibo-post-original"))
        translation = _node_text_without_label(_find_first(node, "reset-tibo-post-translation"))
        analysis = _node_text_without_label(_find_first(node, "reset-tibo-post-analysis"))
        phrases = _node_text_without_label(_find_first(node, "reset-tibo-post-phrases"))
        if not original:
            raise RadarSourceParseError(f"CodexRadar post {post_id} has no original text")
        raw_relevance = str(node.get("data-reset-relevance") or "none").strip().lower()
        relevance = (
            raw_relevance
            if raw_relevance in {RELEVANCE_DIRECT, RELEVANCE_INDIRECT, RELEVANCE_NONE}
            else RELEVANCE_NONE
        )
        canonical_url = _canonical_post_url(post_id)
        fingerprint = _fingerprint(
            [post_id, original, translation, analysis, phrases, raw_relevance, source_time.isoformat() if source_time else ""]
        )
        posts.append(
            TiboPost(
                post_id=post_id,
                text=original,
                url=canonical_url,
                source_time=source_time,
                translation=translation,
                analysis=analysis,
                relevance=relevance,
                phrases=phrases,
                page_updated_at=updated_at,
                content_fingerprint=fingerprint,
                last_seen_at=collected_at,
                source_names=(SOURCE_CODEXRADAR,),
            )
        )
        fingerprints.append([post_id, fingerprint])

    root_fingerprint = str(root.get("data-tibo-posts-fingerprint") or "").strip()
    state = SourceState(
        source_name=SOURCE_CODEXRADAR,
        last_success_at=collected_at,
        last_attempt_at=collected_at,
        upstream_updated_at=updated_at,
        fingerprint=root_fingerprint or _fingerprint(fingerprints),
        stale=False,
    )
    metadata: dict[str, Any] = {}
    monthly_updated = str(root.get("data-tibo-monthly-updated-at") or "").strip()
    if monthly_updated:
        metadata["codexradar_monthly_updated_at"] = monthly_updated
    return SourceCollection(SOURCE_CODEXRADAR, posts, [], state, metadata=metadata)


def _localized_value(payload: Mapping[str, Any], key: str, fallback: str = "") -> str:
    value = payload.get(key)
    if value is None:
        return fallback
    return str(value).strip()


def _classify_feed_post(item: Mapping[str, Any]) -> str:
    lane = _localized_value(item, "tibo_lane").lower()
    kind = _localized_value(item, "kind").lower()
    text = _localized_value(item, "text")
    if _FALSE_RESET_RE.search(text):
        return RELEVANCE_NONE
    if lane == "reset_announcement" and bool(item.get("explicit_reset_claim")):
        return RELEVANCE_DIRECT
    if kind == "signal" and _STRONG_RESET_RE.search(text):
        return RELEVANCE_DIRECT
    if lane == "reset_related" and _STRONG_RESET_RE.search(text):
        return RELEVANCE_DIRECT
    if kind == "signal":
        return RELEVANCE_INDIRECT
    if lane == "reset_announcement":
        return RELEVANCE_INDIRECT
    if lane == "reset_related" and _RESET_WORD_RE.search(text):
        return RELEVANCE_INDIRECT
    return RELEVANCE_NONE


def _feed_post(item: Mapping[str, Any], collected_at: datetime) -> TiboPost | None:
    post_id = _localized_value(item, "id")
    url = _localized_value(item, "url")
    if not post_id or not _valid_post_url(url, post_id):
        return None
    text = _clean_multiline(item.get("text"))
    if not text:
        return None
    translation = _clean_multiline(item.get("localized_text"))
    relevance = _classify_feed_post(item)
    source_time = parse_datetime(item.get("at") or item.get("created_at"))
    fingerprint = _fingerprint([post_id, text, translation, relevance, source_time.isoformat() if source_time else ""])
    return TiboPost(
        post_id=post_id,
        text=text,
        url=_canonical_post_url(post_id),
        source_time=source_time,
        translation=translation,
        relevance=relevance,
        content_fingerprint=fingerprint,
        last_seen_at=collected_at,
        source_names=(SOURCE_CODEX_RESET,),
    )


def _event_status(item: Mapping[str, Any]) -> str:
    verification = _localized_value(item, "reset_verification_status").lower()
    if verification == "confirmed":
        return EVENT_CONFIRMED
    if verification == "rejected":
        return EVENT_REJECTED
    if bool(item.get("preview")) and isinstance(item.get("official_window"), Mapping):
        return EVENT_EXPECTED_WINDOW
    source = _localized_value(item, "source").lower()
    confidence = _localized_value(item, "confidence").lower()
    group = _localized_value(item, "group").lower()
    event_type = _localized_value(item, "type").lower()
    summary = _localized_value(item, "summary")
    observation = _localized_value(item, "observation_result").lower()
    if observation == "reset_observed" and not bool(item.get("preview")):
        return EVENT_OBSERVED
    if source == "operator-observed" and not bool(item.get("preview")) and (group == "reset" or event_type == "reset"):
        return EVENT_OBSERVED
    if source == "archive" and confidence == "high" and not bool(item.get("preview")):
        if event_type != "credits" and not (group == "credits" and "reset" not in summary.lower()):
            return EVENT_CONFIRMED
    announcement_state = _localized_value(item, "announcement_state").lower()
    if announcement_state in {"announced", "hinted"}:
        return EVENT_OFFICIAL_ANNOUNCEMENT
    if verification in {"pending", ""} and (group == "reset" or event_type == "reset"):
        return EVENT_SUSPECTED
    return EVENT_UNCONFIRMED


def _event_from_payload(item: Mapping[str, Any], collected_at: datetime) -> ResetEvent | None:
    event_id = _localized_value(item, "id")
    url = _localized_value(item, "url")
    if not event_id or not _valid_post_url(url, event_id):
        return None
    window = item.get("official_window")
    if not isinstance(window, Mapping):
        window = {}
    status = _event_status(item)
    summary = _clean_multiline(item.get("summary"))
    localized_summary = _clean_multiline(item.get("localized_summary"))
    announced_at = parse_datetime(item.get("announced_at"))
    effective_at = parse_datetime(item.get("effective_at") or item.get("observed_at"))
    window_start = parse_datetime(window.get("start_at"))
    window_end = parse_datetime(window.get("end_at"))
    fingerprint = _fingerprint(
        [
            event_id,
            summary,
            localized_summary,
            announced_at.isoformat() if announced_at else "",
            effective_at.isoformat() if effective_at else "",
            window_start.isoformat() if window_start else "",
            window_end.isoformat() if window_end else "",
            status,
            item.get("reset_verification_status"),
            item.get("observation_result"),
        ]
    )
    return ResetEvent(
        event_id=event_id,
        summary=summary,
        localized_summary=localized_summary,
        url=_canonical_post_url(event_id),
        announced_at=announced_at,
        effective_at=effective_at,
        window_start=window_start,
        window_end=window_end,
        window_label=_localized_value(window, "label"),
        window_timezone=_localized_value(window, "time_zone"),
        preview=bool(item.get("preview")),
        scope=_localized_value(item, "scope"),
        confidence=_localized_value(item, "confidence"),
        source=_localized_value(item, "source"),
        source_label=_localized_value(item, "source_label"),
        reset_kind=_localized_value(item, "reset_kind"),
        event_type=_localized_value(item, "type"),
        group=_localized_value(item, "group"),
        audience=tuple(str(value) for value in (item.get("audience") or []) if value),
        reason_tags=tuple(str(value) for value in (item.get("reason_tags") or []) if value),
        announcement_state=_localized_value(item, "announcement_state"),
        observation_result=_localized_value(item, "observation_result"),
        reset_verification_status=_localized_value(item, "reset_verification_status"),
        status=status,
        content_fingerprint=fingerprint,
        first_seen_at=None,
        last_seen_at=collected_at,
        source_names=(SOURCE_CODEX_RESET,),
        metadata={
            "is_reply": bool(item.get("is_reply")),
            "replying_to": _localized_value(item, "replying_to"),
            "observation_sources": item.get("observation_sources") or [],
            "observed_at": _localized_value(item, "observed_at"),
            "time_kind": _localized_value(item, "time_kind"),
        },
    )


def parse_codex_reset_feed(payload: Mapping[str, Any], *, collected_at: datetime | None = None) -> SourceCollection:
    collected_at = collected_at or _now()
    profile = payload.get("profile")
    if not isinstance(profile, Mapping) or _localized_value(profile, "handle").lower() != TIBO_HANDLE:
        raise RadarSourceParseError("codex-reset feed is not the Tibo timeline")
    tweets = payload.get("tweets")
    if not isinstance(tweets, list):
        raise RadarSourceParseError("codex-reset feed has no tweets list")
    posts = [
        post
        for item in tweets
        if isinstance(item, Mapping)
        if (post := _feed_post(item, collected_at)) is not None
    ]
    if not posts:
        raise RadarSourceParseError("codex-reset feed contains no canonical Tibo posts")
    fingerprints = [[post.post_id, post.content_fingerprint] for post in posts]
    fetched_at = parse_datetime(payload.get("fetched_at"))
    state = SourceState(
        source_name=SOURCE_CODEX_RESET,
        last_success_at=collected_at,
        last_attempt_at=collected_at,
        upstream_updated_at=fetched_at,
        fingerprint=_fingerprint(fingerprints),
        stale=bool(payload.get("stale")),
    )
    metadata: dict[str, Any] = {}
    if isinstance(payload.get("signal"), Mapping):
        metadata["active_signal"] = dict(payload["signal"])
    if isinstance(payload.get("profile"), Mapping):
        metadata["profile"] = dict(payload["profile"])
    return SourceCollection(SOURCE_CODEX_RESET, posts, [], state, metadata=metadata)


def parse_codex_reset_timeline(payload: Mapping[str, Any], *, collected_at: datetime | None = None) -> SourceCollection:
    collected_at = collected_at or _now()
    events_payload = payload.get("events")
    if not isinstance(events_payload, list):
        raise RadarSourceParseError("codex-reset timeline has no events list")
    events = [
        event
        for item in events_payload
        if isinstance(item, Mapping)
        if (event := _event_from_payload(item, collected_at)) is not None
    ]
    if not events:
        raise RadarSourceParseError("codex-reset timeline contains no canonical events")
    updated_at = parse_datetime(payload.get("updated_at"))
    state = SourceState(
        source_name=SOURCE_CODEX_RESET,
        last_success_at=collected_at,
        last_attempt_at=collected_at,
        upstream_updated_at=updated_at,
        fingerprint=_fingerprint([[event.event_id, event.content_fingerprint] for event in events]),
        stale=False,
    )
    metadata: dict[str, Any] = {}
    if isinstance(payload.get("stats"), Mapping):
        metadata["timeline_stats"] = dict(payload["stats"])
    rhythm = payload.get("rhythm")
    if isinstance(rhythm, Mapping) and rhythm.get("latest_reset_at"):
        metadata["latest_reset_at"] = str(rhythm["latest_reset_at"])
    return SourceCollection(SOURCE_CODEX_RESET, [], events, state, metadata=metadata)


def _rss_item_to_post(
    *,
    link: str,
    guid: str,
    title: str,
    description_html: str,
    published_raw: str,
    collected_at: datetime,
) -> TiboPost | None:
    candidate_url = link or guid
    post_id = _post_id_from_url(candidate_url) or _post_id_from_url(guid)
    if not post_id:
        return None
    canonical_url = _canonical_post_url(post_id)
    body = _html_to_multiline(description_html) or _clean_multiline(title)
    if not body:
        return None
    # Strip RSSHub's "Re @someone:" prefix only if body duplicates title cleanly; keep real content intact.
    source_time = _parse_any_datetime(published_raw)
    relevance = classify_raw_tweet_relevance(body)
    fingerprint = _fingerprint([post_id, body, relevance, source_time.isoformat() if source_time else ""])
    return TiboPost(
        post_id=post_id,
        text=body,
        url=canonical_url,
        source_time=source_time,
        relevance=relevance,
        content_fingerprint=fingerprint,
        last_seen_at=collected_at,
        source_names=(SOURCE_X_RSS,),
    )


def parse_x_rss_feed(content: str | bytes, *, collected_at: datetime | None = None) -> SourceCollection:
    """Parse a self-hosted RSSHub Twitter feed (RSS 2.0, Atom, or JSON Feed) for @thsottiaux."""

    collected_at = collected_at or _now()
    raw_text = content.decode("utf-8", errors="replace") if isinstance(content, (bytes, bytearray)) else str(content or "")
    stripped = raw_text.strip()
    if not stripped:
        raise RadarSourceParseError("x-rss response is empty")

    posts: list[TiboPost] = []
    upstream_updated_at: datetime | None = None

    if stripped.startswith("{"):
        try:
            payload = json.loads(stripped)
        except ValueError as exc:
            raise RadarSourceParseError(f"x-rss JSON parse failed: {exc}") from exc
        if not isinstance(payload, Mapping) or not isinstance(payload.get("items"), list):
            raise RadarSourceParseError("x-rss JSON feed has no items list")
        for item in payload["items"]:
            if not isinstance(item, Mapping):
                continue
            post = _rss_item_to_post(
                link=str(item.get("url") or item.get("external_url") or ""),
                guid=str(item.get("id") or ""),
                title=str(item.get("title") or ""),
                description_html=str(item.get("content_html") or item.get("content_text") or item.get("summary") or ""),
                published_raw=str(item.get("date_published") or item.get("date_modified") or ""),
                collected_at=collected_at,
            )
            if post is not None:
                posts.append(post)
    else:
        if stripped.lower().startswith("<!doctype html") or stripped.lower().startswith("<html"):
            raise RadarSourceParseError("x-rss returned HTML error page instead of feed")
        try:
            root = ET.fromstring(stripped)
        except ET.ParseError as exc:
            raise RadarSourceParseError(f"x-rss XML parse failed: {exc}") from exc

        channel = root.find("channel")
        if channel is not None:
            upstream_updated_at = _parse_any_datetime(channel.findtext("lastBuildDate") or channel.findtext("pubDate"))
            for item in channel.findall("item"):
                description_html = (item.findtext("description") or "").strip() or (item.findtext(_CONTENT_NS) or "").strip()
                post = _rss_item_to_post(
                    link=(item.findtext("link") or "").strip(),
                    guid=(item.findtext("guid") or "").strip(),
                    title=(item.findtext("title") or "").strip(),
                    description_html=description_html,
                    published_raw=(item.findtext("pubDate") or "").strip(),
                    collected_at=collected_at,
                )
                if post is not None:
                    posts.append(post)
        else:
            upstream_updated_at = _parse_any_datetime(root.findtext(f"{_ATOM_NS}updated"))
            for entry in root.findall(f"{_ATOM_NS}entry"):
                link_el = entry.find(f"{_ATOM_NS}link")
                link_href = (link_el.get("href") if link_el is not None else "") or ""
                desc = (
                    (entry.findtext(f"{_ATOM_NS}content") or "").strip()
                    or (entry.findtext(f"{_ATOM_NS}summary") or "").strip()
                )
                post = _rss_item_to_post(
                    link=link_href.strip(),
                    guid=(entry.findtext(f"{_ATOM_NS}id") or "").strip(),
                    title=(entry.findtext(f"{_ATOM_NS}title") or "").strip(),
                    description_html=desc,
                    published_raw=(
                        (entry.findtext(f"{_ATOM_NS}published") or "").strip()
                        or (entry.findtext(f"{_ATOM_NS}updated") or "").strip()
                    ),
                    collected_at=collected_at,
                )
                if post is not None:
                    posts.append(post)

    # Deduplicate while preserving order
    deduped: list[TiboPost] = []
    seen_ids: set[str] = set()
    for post in posts:
        if post.post_id not in seen_ids:
            seen_ids.add(post.post_id)
            deduped.append(post)

    if not deduped:
        raise RadarSourceParseError("x-rss contains no canonical Tibo posts")

    if upstream_updated_at is None:
        upstream_updated_at = max((p.source_time for p in deduped if p.source_time), default=None)

    state = SourceState(
        source_name=SOURCE_X_RSS,
        last_success_at=collected_at,
        last_attempt_at=collected_at,
        upstream_updated_at=upstream_updated_at,
        fingerprint=_fingerprint([[post.post_id, post.content_fingerprint] for post in deduped]),
        stale=False,
    )
    return SourceCollection(SOURCE_X_RSS, deduped, [], state)


class TiboRadarClient:
    def __init__(
        self,
        *,
        codexradar_url: str = CODEXRADAR_HOME,
        feed_url: str = CODEX_RESET_FEED,
        timeline_url: str = CODEX_RESET_TIMELINE,
        rss_fallback_url: str = DEFAULT_RSS_FALLBACK_URL,
        timeout_seconds: float = 15.0,
        ttl_seconds: float = 600.0,
        codexradar_enabled: bool = True,
        rss_fallback_enabled: bool = True,
        rss_fallback_only_when_stale: bool = False,
    ) -> None:
        self.codexradar_url = codexradar_url
        self.feed_url = feed_url
        self.timeline_url = timeline_url
        self.rss_fallback_url = str(rss_fallback_url or "").strip()
        self.timeout_seconds = max(3.0, float(timeout_seconds))
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self.codexradar_enabled = bool(codexradar_enabled)
        self.rss_fallback_enabled = bool(rss_fallback_enabled)
        self.rss_fallback_only_when_stale = bool(rss_fallback_only_when_stale)

    async def collect(self, *, force: bool = False) -> CollectionResult:
        now = _now()
        jobs: list[tuple[str, Any]] = []
        if self.codexradar_enabled:
            jobs.append((SOURCE_CODEXRADAR, self._fetch_codexradar(force=force)))
        jobs.extend(
            [
                ("feed", self._fetch_feed(force=force)),
                ("timeline", self._fetch_timeline(force=force)),
            ]
        )
        run_rss_parallel = (
            self.rss_fallback_enabled
            and bool(self.rss_fallback_url)
            and not self.rss_fallback_only_when_stale
        )
        if run_rss_parallel:
            jobs.append((SOURCE_X_RSS, self._fetch_x_rss(force=force)))

        results = await asyncio.gather(*(job for _, job in jobs), return_exceptions=True)
        collections: list[SourceCollection] = []
        for (name, _), result in zip(jobs, results):
            collections.append(self._wrap_result(name, result, now))

        if (
            self.rss_fallback_enabled
            and bool(self.rss_fallback_url)
            and self.rss_fallback_only_when_stale
        ):
            primary_post_sources_ok = any(
                col.source_name in {SOURCE_CODEXRADAR, SOURCE_CODEX_RESET}
                and col.posts
                and col.state.last_success_at is not None
                and not col.state.stale
                for col in collections
            )
            if not primary_post_sources_ok:
                try:
                    rss_res: Any = await self._fetch_x_rss(force=force)
                except BaseException as exc:  # noqa: BLE001
                    if isinstance(exc, asyncio.CancelledError):
                        raise
                    rss_res = exc
                collections.append(self._wrap_result(SOURCE_X_RSS, rss_res, _now()))

        return CollectionResult(collections)

    @staticmethod
    def _wrap_result(name: str, result: Any, now: datetime) -> SourceCollection:
        if isinstance(result, SourceCollection):
            return result
        source_name = (
            SOURCE_CODEXRADAR
            if name == SOURCE_CODEXRADAR
            else (SOURCE_X_RSS if name == SOURCE_X_RSS else SOURCE_CODEX_RESET)
        )
        logger.warning(f"[tibo_radar] source {source_name} failed: {result}")
        return SourceCollection(
            source_name,
            [],
            [],
            SourceState(
                source_name=source_name,
                last_attempt_at=now,
                last_error=str(result),
                consecutive_failures=1,
            ),
        )

    async def _fetch_codexradar(self, *, force: bool = False) -> SourceCollection:
        resource = await fetch_bytes(
            self.codexradar_url,
            namespace="tibo-radar/codexradar",
            headers={"User-Agent": _USER_AGENT},
            timeout_seconds=self.timeout_seconds,
            ttl_seconds=0.0 if force else self.ttl_seconds,
            max_bytes=6 * 1024 * 1024,
        )
        return parse_codexradar_html(resource.content)

    async def _fetch_feed(self, *, force: bool = False) -> SourceCollection:
        payload = await fetch_json(
            self.feed_url,
            namespace="tibo-radar/codex-reset-feed",
            headers={"User-Agent": _USER_AGENT},
            timeout_seconds=self.timeout_seconds,
            ttl_seconds=0.0 if force else self.ttl_seconds,
            max_bytes=6 * 1024 * 1024,
            revalidate=force,
        )
        if not isinstance(payload, Mapping):
            raise RadarSourceParseError("codex-reset feed is not an object")
        return parse_codex_reset_feed(payload)

    async def _fetch_timeline(self, *, force: bool = False) -> SourceCollection:
        payload = await fetch_json(
            self.timeline_url,
            namespace="tibo-radar/codex-reset-timeline",
            headers={"User-Agent": _USER_AGENT},
            timeout_seconds=self.timeout_seconds,
            ttl_seconds=0.0 if force else self.ttl_seconds,
            max_bytes=6 * 1024 * 1024,
            revalidate=force,
        )
        if not isinstance(payload, Mapping):
            raise RadarSourceParseError("codex-reset timeline is not an object")
        return parse_codex_reset_timeline(payload)

    async def _fetch_x_rss(self, *, force: bool = False) -> SourceCollection:
        resource = await fetch_bytes(
            self.rss_fallback_url,
            namespace="tibo-radar/x-rss",
            headers={"User-Agent": _USER_AGENT},
            timeout_seconds=self.timeout_seconds,
            ttl_seconds=0.0 if force else self.ttl_seconds,
            max_bytes=4 * 1024 * 1024,
        )
        return parse_x_rss_feed(resource.content)
