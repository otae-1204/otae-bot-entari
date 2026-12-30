"""合并本地 Git 附注标签和历史版本，供更新日志、运行状态和抽卡导出共用。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from functools import cache
from itertools import pairwise

from otae_bot.config.root import PROJECT_ROOT
from otae_bot.infrastructure.git import read_git

DATA_FILE = PROJECT_ROOT / "plugins" / "changelog" / "changelog.json"

#: 更新类型 → 中文标签。顺序即卡片里的展示顺序。
KIND_LABELS: dict[str, str] = {
    "feat": "新功能",
    "fix": "修复",
    "perf": "性能",
    "refactor": "重构",
    "docs": "文档",
    "chore": "维护",
    "style": "样式",
    "test": "测试",
    "update": "更新",
}
KIND_ORDER: tuple[str, ...] = tuple(KIND_LABELS)


class ChangelogDataError(RuntimeError):
    """更新日志数据缺失或不可解析。"""


@dataclass(frozen=True)
class Highlight:
    """一条更新说明。只有历史记录包含提交明细。"""

    kind: str
    text: str
    commits: tuple[str, ...] = ()
    date: str = ""

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)


@dataclass(frozen=True)
class Release:
    """一个版本（一个更新批次）。"""

    version: str
    date: str
    start_date: str
    end_date: str
    title: str
    summary: str
    tags: tuple[str, ...]
    highlights: tuple[Highlight, ...]

    @property
    def commits(self) -> tuple[str, ...]:
        return tuple(short for item in self.highlights for short in item.commits)

    @property
    def commit_count(self) -> int:
        return len(self.commits)

    @property
    def dates(self) -> tuple[str, ...]:
        """本版本涉及的提交日期（去重、倒序）。"""
        return tuple(sorted({item.date for item in self.highlights if item.date}, reverse=True))

    @property
    def date_range(self) -> str:
        """``2026-09-10 ~ 2026-09-12``；单日版本只显示一天。"""
        if not self.start_date or self.start_date == self.end_date:
            return self.end_date or self.date
        return f"{self.start_date} ~ {self.end_date}"

    @property
    def highlight_count(self) -> int:
        """附注只有一行时，标题本身就是一条更新。"""
        return len(self.highlights) or 1

    def kinds(self) -> tuple[str, ...]:
        present = self.counts()
        return tuple(kind for kind in KIND_ORDER if kind in present)

    def kind_labels(self) -> tuple[str, ...]:
        """本版本出现的类型，取中文标签（``kinds()`` 返回的是原始代码）。"""
        return tuple(KIND_LABELS[kind] for kind in self.kinds())

    def counts(self) -> dict[str, int]:
        if not self.highlights:
            return {"update": 1}
        counted: dict[str, int] = {}
        for item in self.highlights:
            counted[item.kind] = counted.get(item.kind, 0) + 1
        return counted


@dataclass(frozen=True)
class Changelog:
    """按版本号从大到小排列。提交数只统计历史记录。"""

    archive_version: str
    first_date: str
    last_date: str
    commit_count: int
    releases: tuple[Release, ...]

    @property
    def latest(self) -> Release:
        return self.releases[0]

    @property
    def highlight_count(self) -> int:
        return sum(release.highlight_count for release in self.releases)

    def by_number(self, number: int) -> Release | None:
        """1 表示最新版本。"""
        if 1 <= number <= len(self.releases):
            return self.releases[number - 1]
        return None

    def by_version(self, version: str) -> Release | None:
        """``v1.2.0``、``1.2.0``、``1.2`` 都能定位到版本。"""
        wanted = version.strip().casefold().removeprefix("v")
        for release in self.releases:
            current = release.version.casefold().removeprefix("v")
            if current == wanted or current.startswith(wanted + "."):
                return release
        return None

    def search(self, query: str) -> tuple[Release, ...]:
        """按版本号、日期前缀或关键词查找版本。空查询返回全部。"""
        text = (query or "").strip()
        if not text:
            return self.releases
        if text.isdigit():
            found = self.by_number(int(text))
            return (found,) if found else ()
        found = self.by_version(text)
        if found is not None and text[:1].casefold() in {"v", *"0123456789"}:
            return (found,)
        if _looks_like_date(text):
            return tuple(item for item in self.releases if _release_in_date(item, text))
        needle = text.casefold()
        matched = []
        for release in self.releases:
            haystack = " ".join(
                (release.version, release.date, release.date_range, release.title,
                 release.summary, *release.tags,
                 *(f"{item.label} {item.text} {item.date}" for item in release.highlights))
            ).casefold()
            if needle in haystack:
                matched.append(release)
        return tuple(matched)


def _release_in_date(release: Release, prefix: str) -> bool:
    """版本区间内任一提交日期（或版本结束日）匹配日期前缀。"""
    if release.date.startswith(prefix) or release.start_date.startswith(prefix):
        return True
    return any(item.date.startswith(prefix) for item in release.highlights)


def _looks_like_date(text: str) -> bool:
    parts = text.split("-")
    return 2 <= len(parts) <= 3 and all(part.isdigit() for part in parts)


def _parse_highlight(label: str, item: object) -> Highlight:
    if not isinstance(item, dict):
        raise ChangelogDataError(f"{label} 必须是对象。")
    kind = str(item.get("kind") or "").strip()
    if kind not in KIND_LABELS:
        raise ChangelogDataError(f"{label} 的 kind“{kind}”不在 {list(KIND_LABELS)} 内。")
    text = str(item.get("text") or "").strip()
    if not text:
        raise ChangelogDataError(f"{label} 缺少 text。")
    raw_commits = item.get("commits")
    if not isinstance(raw_commits, list) or not raw_commits:
        raise ChangelogDataError(f"{label} 的 commits 必须是非空数组。")
    commits = tuple(str(short).strip() for short in raw_commits)
    if any(not short for short in commits):
        raise ChangelogDataError(f"{label} 的 commits 里有空值。")
    return Highlight(kind, text, commits, str(item.get("date") or "").strip())


def _parse_release(index: int, raw: object) -> Release:
    where = f"releases[{index}]"
    if not isinstance(raw, dict):
        raise ChangelogDataError(f"{where} 必须是对象。")
    version = str(raw.get("version") or "").strip()
    date = str(raw.get("date") or "").strip()
    title = str(raw.get("title") or "").strip()
    if not version or not date or not title:
        raise ChangelogDataError(f"{where} 缺少 version、date 或 title。")
    raw_highlights = raw.get("highlights")
    if not isinstance(raw_highlights, list) or not raw_highlights:
        raise ChangelogDataError(f"{where}（{version}）的 highlights 必须是非空数组。")
    highlights = tuple(
        _parse_highlight(f"{where}（{version}）highlights[{order}]", item)
        for order, item in enumerate(raw_highlights, 1)
    )
    tags = raw.get("tags") or []
    if not isinstance(tags, list) or any(not str(tag).strip() for tag in tags):
        raise ChangelogDataError(f"{where}（{version}）的 tags 必须是字符串数组。")
    start_date = str(raw.get("from") or date).strip()
    end_date = str(raw.get("to") or date).strip()
    if start_date > end_date:
        raise ChangelogDataError(f"{where}（{version}）的起止日期倒置。")
    return Release(
        version=version,
        date=date,
        start_date=start_date,
        end_date=end_date,
        title=title,
        summary=str(raw.get("summary") or "").strip(),
        tags=tuple(str(tag).strip() for tag in tags),
        highlights=highlights,
    )


def parse_changelog(payload: object) -> Changelog:
    """把已解析的 JSON 转成模型，并在结构不自洽时抛错。"""
    if not isinstance(payload, dict):
        raise ChangelogDataError("更新日志的顶层必须是对象。")
    raw_releases = payload.get("releases")
    if not isinstance(raw_releases, list) or not raw_releases:
        raise ChangelogDataError("更新日志的 releases 必须是非空数组。")
    releases = tuple(
        _parse_release(index, raw) for index, raw in enumerate(raw_releases, 1)
    )
    versions = [release.version for release in releases]
    if len(set(versions)) != len(versions):
        raise ChangelogDataError("更新日志里有重复的版本号。")
    end_dates = [release.end_date for release in releases]
    if end_dates != sorted(end_dates, reverse=True):
        raise ChangelogDataError("更新日志必须按时间倒序排列（最新版本在前）。")
    for previous, current in pairwise(releases):
        if current.end_date > previous.start_date:
            raise ChangelogDataError(
                f"{current.version} 与 {previous.version} 的日期区间重叠。"
            )
    meta = payload.get("generated_from") or {}
    if not isinstance(meta, dict):
        raise ChangelogDataError("generated_from 必须是对象。")
    return Changelog(
        archive_version=releases[0].version,
        first_date=str(meta.get("first_date") or releases[-1].start_date),
        last_date=str(meta.get("last_date") or releases[0].end_date),
        commit_count=int(meta.get("commit_count") or sum(r.commit_count for r in releases)),
        releases=releases,
    )


#: 附注标签正文可用的类型别名（中英文均支持，大小写不敏感）。
_KIND_ALIASES: dict[str, str] = {
    **{kind: kind for kind in KIND_LABELS},
    **{label: kind for kind, label in KIND_LABELS.items()},
}
_TAG_META_RE = re.compile(r"^(标签|tags|摘要|summary)\s*[:：]\s*(.*)$", re.IGNORECASE)
_TAG_SPLIT_RE = re.compile(r"[、,，/|·]+")
_HIGHLIGHT_PREFIX_RE = re.compile(r"^(?:\[([^\]]+)\]\s*|([^:：\s\[\]]+)\s*[:：]\s*)(.+)$")


def _parse_highlight_line(line: str) -> Highlight:
    match = _HIGHLIGHT_PREFIX_RE.match(line)
    if match:
        raw_kind = (match.group(1) or match.group(2) or "").strip().casefold()
        kind = _KIND_ALIASES.get(raw_kind)
        body = match.group(3).strip()
        if kind and body:
            return Highlight(kind, body)
    return Highlight("update", line)


def parse_tag_notes(notes: str) -> tuple[str, str, tuple[str, ...], tuple[Highlight, ...]] | None:
    """解析 Git 附注标签正文，返回 ``(title, summary, tags, highlights)``。

    首行作标题；正文开头可写可选的“标签：…”与“摘要：…”元数据行，
    其余非空行作更新条目，支持“新功能：…”“feat: …”“[修复] …”等分类前缀，
    未写已知前缀时归入“更新”。
    """
    lines = [line.strip() for line in notes.splitlines() if line.strip()]
    if not lines:
        return None
    title = lines[0]
    summary = ""
    tags: list[str] = []
    highlights: list[Highlight] = []
    in_header = True
    for line in lines[1:]:
        if in_header:
            meta = _TAG_META_RE.match(line)
            if meta:
                key = meta.group(1).casefold()
                value = meta.group(2).strip()
                if key in ("标签", "tags"):
                    for token in _TAG_SPLIT_RE.split(value):
                        cleaned = token.strip()
                        if cleaned and cleaned not in tags:
                            tags.append(cleaned)
                    continue
                if key in ("摘要", "summary"):
                    if value:
                        summary = f"{summary}{value}" if summary else value
                    continue
            in_header = False
        highlights.append(_parse_highlight_line(line))
    return title, summary, tuple(tags), tuple(highlights)


def _tag_releases() -> list[Release]:
    # 附注可跨行，以 NUL 区分元数据、正文和下一条记录。轻量标签的正文是提交说明。
    output = read_git(
        "for-each-ref", "--merged=HEAD",
        "--format=%(refname:strip=2) %(objecttype) %(taggerdate:short)%00%(contents)%00",
        "refs/tags/v*",
        timeout=10,
        warning="[changelog] 读取 Git 标签失败，本次运行仅使用历史记录",
    )
    fields = output.split("\0")
    releases = []
    for header, message in zip(fields[::2], fields[1::2]):
        match = re.fullmatch(r"(v[0-9]+\.[0-9]+\.[0-9]+) tag ([0-9]{4}-[0-9]{2}-[0-9]{2})", header.strip())
        if not match:
            continue
        version, date = match.groups()
        notes = message.partition("\n-----BEGIN ")[0]
        parsed = parse_tag_notes(notes)
        if parsed is None:
            continue
        title, summary, tags, highlights = parsed
        releases.append(Release(
            version=version, date=date, start_date=date, end_date=date,
            title=title, summary=summary, tags=tags, highlights=highlights,
        ))
    return releases

def _version_key(release: Release) -> tuple[int, ...]:
    return tuple(int(part) for part in release.version.removeprefix("v").split("."))

@cache
def load_changelog() -> Changelog:
    """每次启动读取一次。已有版本保留历史记录中的分类、日期和提交明细。"""
    try:
        payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ChangelogDataError(f"无法读取历史更新日志：{error}") from error
    archive = parse_changelog(payload)
    versions = {release.version: release for release in archive.releases}
    for release in _tag_releases():
        versions.setdefault(release.version, release)
    releases = tuple(sorted(versions.values(), key=_version_key, reverse=True))
    return replace(
        archive,
        releases=releases,
        first_date=min(r.start_date for r in releases),
        last_date=max(r.end_date for r in releases),
    )

def current_version() -> str:
    """状态卡和导出文件使用同一版本号。"""
    try:
        return load_changelog().latest.version
    except ChangelogDataError:
        return ""

__all__ = [
    "DATA_FILE",
    "KIND_LABELS",
    "KIND_ORDER",
    "Changelog",
    "ChangelogDataError",
    "Highlight",
    "Release",
    "current_version",
    "load_changelog",
    "parse_changelog",
    "parse_tag_notes",
]
