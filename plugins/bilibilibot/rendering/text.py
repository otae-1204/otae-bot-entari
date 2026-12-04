"""卡片文字的整理规则：标题去重、段落保留、话题 / @ / 【】 高亮、时间与时长文案。"""

from __future__ import annotations

import re
from datetime import datetime

# 改版前的转发卡把原文拼在 description 末尾；旧队列行仍按这个记号拆开。
LEGACY_FORWARD_MARK = "// 转发："
GENERIC_TITLES = frozenset({"", "发布了新动态", "Bilibili"})
PLACEHOLDER_TEXTS = frozenset({"-", "--", "—"})

RICH_TOKEN_RE = re.compile(r"(#[^#\n]{1,36}#|@[\w一-鿿\-]{1,24}|【[^】\n]{1,24}】)")


def normalize(text: str) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def one_line(text: str) -> str:
    return " ".join(str(text or "").split())


def split_legacy_forward(text: str) -> tuple[str, str]:
    """(转发评论, 原动态正文)；没有旧记号时第二项为空。"""
    raw = normalize(text)
    if raw.startswith(LEGACY_FORWARD_MARK):
        return "", raw[len(LEGACY_FORWARD_MARK):].strip()
    for marker in ("\n\n" + LEGACY_FORWARD_MARK, "\n" + LEGACY_FORWARD_MARK):
        if marker in raw:
            head, tail = raw.split(marker, 1)
            return head.strip(), tail.strip()
    return raw, ""


def is_real_title(title: str, *bodies: str) -> bool:
    """只显示真正的标题：空标题、「发布了新动态」和截自正文首行的前缀都不算。"""
    clean = one_line(title)
    if clean in GENERIC_TITLES:
        return False
    core = clean.rstrip("….").strip()
    if not core:
        return False
    for body in bodies:
        raw = normalize(body)
        if not raw:
            continue
        first_line = one_line(raw.splitlines()[0])
        if one_line(raw).startswith(core) or first_line.startswith(core):
            return False
    return True


def paragraphs(text: str, *, max_chars: int, max_paras: int) -> list[str]:
    """保留真实换行与一个空行分段；超出字数或段数时在末段加「…」。"""
    raw = normalize(text)
    if not raw or raw in PLACEHOLDER_TEXTS:
        return []
    result: list[str] = []
    blank_seen = False
    used = 0
    for line in (line.strip() for line in raw.split("\n")):
        if not line:
            if result and not blank_seen:
                result.append("")
                blank_seen = True
            continue
        blank_seen = False
        remaining = max_chars - used
        if remaining <= 0 or sum(1 for item in result if item) >= max_paras:
            while result and not result[-1]:
                result.pop()
            if result and not result[-1].endswith("…"):
                result[-1] = result[-1].rstrip() + "…"
            break
        if len(line) > remaining:
            result.append(line[: max(1, remaining - 1)].rstrip() + "…")
            break
        result.append(line)
        used += len(line)
    while result and not result[-1]:
        result.pop()
    return result


def rich_tokens(line: str) -> list[tuple[str, str]]:
    """[(kind, text)]：kind 为 plain / link（#话题#、@某人）/ strong（【…】）。"""
    tokens: list[tuple[str, str]] = []
    position = 0
    for match in RICH_TOKEN_RE.finditer(line):
        if match.start() > position:
            tokens.append(("plain", line[position:match.start()]))
        token = match.group(0)
        tokens.append(("strong" if token.startswith("【") else "link", token))
        position = match.end()
    if position < len(line):
        tokens.append(("plain", line[position:]))
    return tokens or [("plain", line)]


def format_time(ts: int) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(int(ts)).astimezone().strftime("%Y-%m-%d %H:%M")


def live_start_label(started_at: int, now: datetime | None = None) -> str:
    if not started_at or started_at <= 0:
        return ""
    start = datetime.fromtimestamp(int(started_at)).astimezone()
    today = (now or datetime.now().astimezone()).astimezone(start.tzinfo).date()
    return f"开播于 {start:%H:%M}" if start.date() == today else f"开播于 {start:%m-%d %H:%M}"


def live_duration_label(seconds: int | None) -> str:
    if seconds is None or seconds < 0:
        return "本次直播时长未知"
    minutes = seconds // 60
    if minutes == 0:
        return "本次直播不足 1 分钟"
    hours, minutes = divmod(minutes, 60)
    parts = ([f"{hours} 小时"] if hours else []) + ([f"{minutes} 分钟"] if minutes else [])
    return "本次直播约 " + " ".join(parts)
