"""从官网公告恢复版本、寻访和补偿，按发放日期归属无版本名的邮件。"""
from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, timedelta

from ..announcements.models import BEIJING, Announcement
from ..announcements.source import DATE, PAGE_SIZE, OfficialAnnouncementSource
from ..announcements.store import AnnouncementStore
from .fetch import fetch_retry
from .models import Mail, Period, Release

LAUNCH = date(2026, 1, 22)
UPDATE = re.compile(r"「([^」]+)」版本更新说明")
NOTICE = re.compile(r"版本更新|更新预告|维护预告|新版本导览|前瞻|答谢|谢礼|公测庆典.*特许寻访|研发通讯")
EXCLUDE = re.compile("创作征集|征集活动|抽奖|售票")
POOL = re.compile(r"「([^」]+)」特[许殊]寻访(?:说明)?\s*·?\s*开放时间[：:]([^·\n]{1,120})")
POOL_DETAIL = re.compile(r"开放时间[：:]([^·\n]{1,120})\s*·\s*寻访说明[：:]\s*「([^」]+)」特[许殊]寻访")
AMOUNT = r"\s*[:：]?\s*(?:总计)?【?嵌晶玉】?\s*[×xX*]\s*([\d,]+)"
MAIL = {
    "维护补偿": re.compile("更新维护补偿内容" + AMOUNT),
    "修复补偿": re.compile("问题修复补偿内容" + AMOUNT),
    "版本导览": re.compile(r"(?:浏览即可领取|点击【领取奖励】可领取|前瞻节目奖励|预约并浏览新版本内容\s*[，,]?\s*共可领取)" + AMOUNT),
    "制作组谢礼": re.compile("谢礼内容" + AMOUNT),
}


async def fetch_bulletins(source: OfficialAnnouncementSource, first: list[dict]) -> list[Announcement]:
    rows = first
    ids = {}
    seen = set()
    page = 1
    while True:
        current = {row["cid"] for row in rows}
        if current and current <= seen:
            raise ValueError("官网公告翻页未返回新记录")
        seen.update(current)
        for row in rows:
            title = row["title"]
            if NOTICE.search(title) and not EXCLUDE.search(title):
                ids[str(row["cid"])] = None
        if len(rows) < PAGE_SIZE or any(not row.get("sticky") and local_date(row["displayTime"]) < LAUNCH for row in rows):
            break
        page += 1
        rows = await fetch_retry(source.fetch_page, page)
    # 订阅服务已经归档的历史正文无需重复拉取，不写入订阅及投递状态。
    store = AnnouncementStore()
    archived = await asyncio.to_thread(store.articles) if await asyncio.to_thread(store.path.is_file) else ()
    recent = {str(row["cid"]) for row in first}
    stored = {a.cid: a for a in archived if a.content_text and a.cid not in recent}
    limit = asyncio.Semaphore(3)

    async def article(cid: str) -> Announcement:
        if cid in stored:
            return stored[cid]
        async with limit:
            return await fetch_retry(source.fetch_article, cid)

    return await asyncio.gather(*(article(cid) for cid in ids))


def local_date(stamp: int) -> date:
    return datetime.fromtimestamp(stamp, BEIJING).date()


def _dates(text: str) -> list[date]:
    return [date(*map(int, match.groups()[:3])) for match in DATE.finditer(text)]


def _maintenance(article: Announcement) -> date:
    match = re.search(r"(?:更新|版本)维护时间\s*[:：]?\s*([^·■]{1,120})", article.content_text)
    days = _dates(match[1]) if match else []
    return days[0] if days else local_date(article.published_at)


def _periods(articles: list[Announcement], start: date, end: date) -> tuple[Period, ...]:
    pools = {}
    for article in articles:
        # 有些公告把小标题和日期写在同一段，通用提醒解析器无法分段。
        spans = dict(POOL.findall(article.content_text))
        spans.update((name, span) for span, name in POOL_DETAIL.findall(article.content_text))
        for name, span in spans.items():
            days = _dates(span)
            begins = start if "后" in span.split(" - ")[0] or not days else days[0]
            ends = end if "维护前" in span or not days else days[-1]
            if start <= begins < ends <= end:
                pools[name] = Period(name, begins, ends)
    return tuple(sorted(pools.values(), key=lambda pool: pool.start))


def _mail(articles: list[Announcement], name: str, start: date, end: date) -> tuple[Mail, ...]:
    grants = {}

    def priority(article: Announcement):
        title = article.title
        return (bool(UPDATE.search(title)), "导览" in title, article.published_at)

    for article in sorted(articles, key=priority):
        title = article.title
        if EXCLUDE.search(title):
            continue
        text = article.content_text
        day = local_date(article.published_at)
        for label, pattern in MAIL.items():
            match = pattern.search(text)
            if not match:
                continue
            key = label
            if label == "制作组谢礼":
                if not re.search("答谢|谢礼", title):
                    continue
                issued = re.search(r"发放时间[：:]\s*([^·]{1,80})", text)
                days = _dates(issued[1]) if issued else []
                day = days[0] if days else day
                key = (label, article.cid)
                if not start <= day < end:
                    continue
            # 下一版本预告经常在本版本内发布，不能按发布时间计两遍。
            elif f"「{name}」" not in title and ("「" in title or not start <= day < end):
                continue
            amount = int(match[1].replace(",", ""))
            when = day if label == "制作组谢礼" else start
            grants[key] = Mail(label, amount, when)
    return tuple(grants.values())


def _last_end(start: date, current: Announcement, articles: list[Announcement]) -> date:
    forecasts = [_maintenance(a) for a in articles if "更新预告" in a.title or "维护预告" in a.title]
    upcoming = [day for day in forecasts if day > start]
    if upcoming:
        return min(upcoming)
    # 末期理智补给可能晚于特许寻访，长期兑换和邮件期限不参与推断。
    times = re.findall(
        r"(?:活动|开放|寻访)时间[：:]\s*([^·■▼]{1,160})", current.content_text,
    )
    ends = [d for span in times for d in _dates(span) if 35 <= (d - start).days <= 56]
    return max(ends, default=start + timedelta(days=42))


def releases(versions: tuple[str, ...], articles: list[Announcement]) -> tuple[Release, ...]:
    updates = {}
    for article in articles:
        if match := UPDATE.search(article.title):
            updates[_maintenance(article)] = (match[1], article)
    ordered = sorted(updates.items())
    if not versions or versions[0] != "1.0" or len(ordered) < len(versions) - 1:
        raise ValueError("官网版本更新说明与 AKEData 版本数量不符")
    rows = [(LAUNCH, ("零号委托", None)), *ordered]
    result = []
    for index, version in enumerate(versions):
        start, (name, update) = rows[index]
        estimated = index + 1 == len(rows)
        if estimated:
            end = _last_end(start, update, articles) if update else start + timedelta(days=42)
        else:
            end = rows[index + 1][0]
        if not 1 <= (end - start).days <= 90:
            raise ValueError(f"{version} 版本时间异常")
        schedule = [update] if update else [a for a in articles if "公测庆典" in a.title]
        events = []
        for article in schedule:
            for title in re.findall(r"(「[^」]+」[^·\n]{0,15}活动)\s*·\s*活动时间[：:]「[^」]+」版本期间", article.content_text):
                events.append(Period(title, start, end))
            # 「更新时间」和「赛季更新」在公告中独立于「活动时间」。
            for span in re.findall(r"「密境行者」[^\n]{0,24}\s*·\s*(?:更新|开放)时间[：:]([^\n·]+)", article.content_text):
                openings = _dates(span)
                if openings and start <= openings[0] < end:
                    events.append(Period("密境行者", openings[0], end))
            for span in re.findall(r"·\s*赛季更新[：:]([^\n·]+)", article.content_text):
                openings = _dates(span)
                first = start if "版本更新后" in span or not openings else openings[0]
                if start <= first < end:
                    last = openings[-1] if openings and "维护前" not in span else end
                    if first < last:
                        events.append(Period("战争回响赛季", first, min(end, last),
                                             int(datetime(first.year, first.month, first.day, 12, tzinfo=BEIJING).timestamp()),
                                             int(datetime(last.year, last.month, last.day, 12, tzinfo=BEIJING).timestamp())))
            for window in article.windows:
                first = local_date(window.start_at) if window.start_at else start
                last = local_date(window.end_at) if window.end_at else end
                if window.kind != "maintenance" and start <= first < last <= end:
                    events.append(Period(window.title, first, last, window.start_at, window.end_at))
        result.append(Release(
            version, name, start, end, _periods(schedule, start, end),
            _mail(articles, name, start, end), tuple(events), estimated,
        ))
    return tuple(result)
