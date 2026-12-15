"""Link parsing and short-link expansion (moved out of client.py)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

from ..models import KIND_DYNAMIC, KIND_LIVE, KIND_VIDEO
from .mapping import bvid_from_url


BV_RE = re.compile(r"\bBV[0-9A-Za-z]{10}\b")
# Chat text pastes links straight into the sentence. Bilibili links are ASCII,
# so stop at whitespace, angle quotes, control characters and any non-ASCII
# character (CJK punctuation or Chinese text directly after the URL). A
# punctuation blacklist always missed a variant and swallowed the following
# sentence, which made the anchored path patterns below reject the whole URL.
URL_RE = re.compile(r"https?://[^\s<>\"\x00-\x1f\x7f-\U0010ffff]+")
# Path-only patterns: the host is checked separately, and a full match keeps
# unrelated pages (e.g. live.bilibili.com/activity/...) from parsing as ids.
LIVE_RE = re.compile(r"^/(?:blanc/|h5/)?(\d+)/?$")
T_DYNAMIC_RE = re.compile(r"^/(\d+)/?$")
OPUS_RE = re.compile(r"^/opus/(\d+)/?$")
DYNAMIC_RE = re.compile(r"^/dynamic/(\d+)/?$")
SHORT_LINK_HOST = "b23.tv"
SHORT_LINK_HOSTS = (
    "b23.tv",
    "bili2233.cn",
    "bili22.cn",
    "bili23.cn",
    "bili33.cn",
    "acg.tv",
)
MAX_SHORT_LINK_HOPS = 3
# ASCII punctuation that commonly trails a pasted link in a chat message,
# including the wrappers used by Markdown and inline-code formatting.
LINK_TRAILING_CHARS = ")]}>,.;:!?'\"`*~|"


def _hostname(parsed: Any) -> str:
    """Lower-cased host with the port and a trailing root dot removed.

    ``netloc`` keeps both, so ``host:443`` and ``bilibili.com.`` used to fail
    the exact/suffix host checks.
    """
    host = (parsed.hostname or "").lower()
    return host[:-1] if host.endswith(".") else host


def _is_host(host: str, expected: str) -> bool:
    return host == expected or host.endswith("." + expected)


def _is_bilibili_host(host: str) -> bool:
    return host == "bilibili.com" or host.endswith(".bilibili.com")


def is_short_link_host(host: str) -> bool:
    return any(_is_host(host, short_host) for short_host in SHORT_LINK_HOSTS)


def has_bili_link_hint(text: str) -> bool:
    """Fast pre-check before invoking async link parsing/expansion."""
    lower = text.lower()
    return (
        "bilibili.com" in lower
        or any(host in lower for host in SHORT_LINK_HOSTS)
        or "BV" in text
    )


@dataclass(slots=True)
class ParsedLink:
    """One recognised link: kind is live/video/dynamic, value is its id."""

    kind: str
    value: str
    url: str


async def parse_link(api: Any, text: str) -> ParsedLink | None:
    """Return the first bilibili link in the text, else the first bare BV number."""
    for raw in URL_RE.findall(text):
        url = raw.rstrip(LINK_TRAILING_CHARS)
        parsed = urlparse(url)
        host = _hostname(parsed)
        if is_short_link_host(host):
            hops = 0
            while is_short_link_host(host) and hops < MAX_SHORT_LINK_HOPS:
                expanded = await expand_short_url(api, url)
                if not expanded:
                    break
                expanded = urljoin(url, expanded.strip())
                if expanded == url:
                    break
                url = expanded
                parsed = urlparse(url)
                host = _hostname(parsed)
                hops += 1
        if _is_host(host, "t.bilibili.com"):
            match = T_DYNAMIC_RE.match(parsed.path)
            if match:
                return ParsedLink(KIND_DYNAMIC, match.group(1), url)
        if _is_host(host, "live.bilibili.com"):
            match = LIVE_RE.match(parsed.path)
            if match:
                return ParsedLink(KIND_LIVE, match.group(1), url)
        if _is_bilibili_host(host):
            match = OPUS_RE.match(parsed.path)
            if match:
                return ParsedLink(KIND_DYNAMIC, match.group(1), url)
            match = DYNAMIC_RE.match(parsed.path)
            if match:
                return ParsedLink(KIND_DYNAMIC, match.group(1), url)
            bvid = bvid_from_url(url)
            if bvid:
                return ParsedLink(KIND_VIDEO, bvid, url)
    bvid_match = BV_RE.search(text)
    if bvid_match:
        bvid = bvid_match.group(0)
        return ParsedLink(KIND_VIDEO, bvid, f"https://www.bilibili.com/video/{bvid}")
    return None


async def expand_short_url(api: Any, url: str) -> str:
    """Resolve a Bilibili short link (b23.tv, bili2233.cn, etc.) through the shared session."""
    return await api.session.head_location(url)
