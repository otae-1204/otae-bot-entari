"""Modrinth / CurseForge 模组正文清洗与结构化提炼。

将含 HTML、YouTube iframe、赞助商广告、Patreon 鸣谢墙和徽章图的 Markdown 正文，
清洗为紧凑的「一段概述 + 最多 4 条特性要点」，适配详情卡展示与后续机翻。
"""

from __future__ import annotations

import html
import re

from .models import ModIntro

_COMMENT_RE = re.compile(r"<!--.*?-->", flags=re.S)
_IFRAME_RE = re.compile(r"<(?:iframe|script|style)[^>]*>.*?</(?:iframe|script|style)>", flags=re.I | re.S)
_MD_LINK_IMG_RE = re.compile(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)")
_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_HTML_IMG_RE = re.compile(r"<img\b[^>]*>", flags=re.I)
_HTML_BR_RE = re.compile(r"<br\s*/?>", flags=re.I)
_HTML_BLOCK_END_RE = re.compile(r"</(?:p|div|li|h[1-6]|tr)>", flags=re.I)
_HTML_LI_START_RE = re.compile(r"<li\b[^>]*>", flags=re.I)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MD_EMPH_RE = re.compile(r"[*_~`]+")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_HEADING_RE = re.compile(r"^(#{1,6})\s*(.+?)\s*#*$")
_BULLET_RE = re.compile(r"^(?:[-*+•]|\d+[.)])\s+(.+)$")
_HR_RE = re.compile(r"^[-*_]{3,}$")
_URL_ONLY_RE = re.compile(r"^https?://\S+$", flags=re.I)

# 跳过这些无实质模组介绍内容的章节标题
_SKIP_SECTION_KEYWORDS = (
    "patron",
    "patreon",
    "sponsor",
    "donat",
    "support us",
    "support me",
    "credits",
    "contributors",
    "license",
    "links",
    "discord",
    "server host",
    "partner",
    "affiliate",
    "bisect",
    "bloom host",
    "apex hosting",
    "kinetic hosting",
    "shockbyte",
    "faq",
    "changelog",
    "issues",
    "bug report",
    "installation",
    "requirements",
    "dependencies",
)

# 跳过广告、引流、鸣谢与纯按钮提示行
_NOISE_LINE_KEYWORDS = (
    "need a server",
    "server host",
    "bloom host",
    "bisecthosting",
    "bisect hosting",
    "apex hosting",
    "kinetic hosting",
    "shockbyte",
    "promo code",
    "use code ",
    "buying me a coffee",
    "buy me a coffee",
    "ko-fi",
    "patreon",
    "join our discord",
    "join us on discord",
    "click here",
    "aff.php",
    "this mod is the result of thousands of hours",
)

_CJK_LATIN_RE = re.compile(r"([\u4e00-\u9fff])([A-Za-z0-9])")
_LATIN_CJK_RE = re.compile(r"([A-Za-z0-9])([\u4e00-\u9fff])")


def normalize_pangu(text: str) -> str:
    """在中文与半角英数之间补足盘古空格（不动 URL）。"""
    if not text or "://" in text:
        return text.strip()
    out = _CJK_LATIN_RE.sub(r"\1 \2", text)
    out = _LATIN_CJK_RE.sub(r"\1 \2", out)
    return _MULTI_SPACE_RE.sub(" ", out).strip()


def _strip_inline_markup(line: str) -> str:
    s = _MD_LINK_IMG_RE.sub("", line)
    s = _MD_IMG_RE.sub("", s)
    s = _HTML_IMG_RE.sub("", s)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _HTML_TAG_RE.sub("", s)
    s = html.unescape(s)
    s = _MD_EMPH_RE.sub("", s)
    s = _MULTI_SPACE_RE.sub(" ", s).strip()
    return s


def _is_noise_line(text: str) -> bool:
    low = text.lower()
    if len(text) < 4 or _HR_RE.match(text) or _URL_ONLY_RE.match(text):
        return True
    if any(k in low for k in _NOISE_LINE_KEYWORDS):
        return True
    # 过滤类似 "A · B · C · D · E" 的赞助者名单行
    if text.count("·") >= 4 or text.count("|") >= 4:
        return True
    return False


def _is_skip_heading(title: str) -> bool:
    low = title.lower()
    return any(k in low for k in _SKIP_SECTION_KEYWORDS)


def _clip(text: str, max_chars: int) -> str:
    s = text.strip()
    if len(s) <= max_chars:
        return s
    cut = s[: max_chars - 1].rstrip()
    # 尽量在词边界或标点处截断
    for sep in ("。", ". ", "；", "; ", "，", ", ", " "):
        idx = cut.rfind(sep)
        if idx >= int(max_chars * 0.55):
            cut = cut[: idx + (1 if sep in ("。", "；", "，") else 0)].rstrip()
            break
    return cut + "…"


def clean_mod_body(
    raw_body: str,
    *,
    mod_title: str = "",
    max_lead_chars: int = 240,
    max_bullets: int = 4,
    max_bullet_chars: int = 120,
) -> ModIntro:
    """从 Modrinth / CurseForge 正文中提取干净的概述段落与核心特性要点。"""
    if not raw_body or not raw_body.strip():
        return ModIntro()

    text = _COMMENT_RE.sub("", raw_body)
    text = _IFRAME_RE.sub("\n", text)
    text = _HTML_BR_RE.sub("\n", text)
    text = _HTML_LI_START_RE.sub("\n- ", text)
    text = _HTML_BLOCK_END_RE.sub("\n", text)

    lead_parts: list[str] = []
    bullets: list[tuple[str, str]] = []
    current_subhead = ""
    skip_section = False
    norm_title = mod_title.strip().lower()

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue

        hm = _HEADING_RE.match(stripped)
        if hm:
            heading_text = _strip_inline_markup(hm.group(2))
            if not heading_text:
                continue
            # 顶部单行广告语（常写成 ### Need a server host? ...）只跳过本行，不吞掉后续正文
            if _is_noise_line(heading_text) or len(heading_text) > 36:
                continue
            if _is_skip_heading(heading_text):
                skip_section = True
                current_subhead = ""
                continue
            skip_section = False
            low_h = heading_text.lower()
            if low_h in ("features", "feature", "about", "overview", "description", "summary") or (
                norm_title and low_h == norm_title
            ):
                current_subhead = ""
            elif len(heading_text) <= 32:
                current_subhead = heading_text
            continue

        if skip_section:
            continue

        bm = _BULLET_RE.match(stripped)
        if bm:
            cleaned = _strip_inline_markup(bm.group(1))
            if not cleaned or _is_noise_line(cleaned):
                continue
            if len(bullets) < max_bullets:
                # 若条目本身是 "Key - Val" 或 "Key: Val"，直接拆出标题
                label = ""
                body = cleaned
                for sep in (" - ", ": ", "："):
                    if sep in cleaned:
                        left, right = cleaned.split(sep, 1)
                        if 2 <= len(left.strip()) <= 26 and len(right.strip()) >= 8:
                            label, body = left.strip(), right.strip()
                            break
                if not label and current_subhead:
                    label = current_subhead
                    current_subhead = ""
                bullets.append((label, _clip(body, max_bullet_chars)))
            continue

        # 独立粗体小标题行（如 "**Tracks**" 或 "****Semaphores****"）
        is_bold_line = stripped.startswith("**") and stripped.endswith("**") and len(stripped) <= 48
        cleaned = _strip_inline_markup(stripped)
        if not cleaned or _is_noise_line(cleaned):
            continue
        low_c = cleaned.lower()
        if norm_title and low_c == norm_title:
            continue
        if low_c in ("features", "feature", "about", "overview"):
            continue
        if is_bold_line and len(cleaned) <= 28 and not cleaned.endswith((".", "!", "?", "。")) and lead_parts:
            if _is_skip_heading(cleaned):
                skip_section = True
                current_subhead = ""
            else:
                current_subhead = cleaned
            continue

        # 普通段落：先填 lead，lead 已有内容后若带小标题则转为特性要点
        if not lead_parts and len(cleaned) >= 24:
            lead_parts.append(cleaned)
        elif lead_parts and len(" ".join(lead_parts)) < 110 and not bullets and len(cleaned) >= 20:
            lead_parts.append(cleaned)
        elif current_subhead and len(bullets) < max_bullets and len(cleaned) >= 16:
            bullets.append((current_subhead, _clip(cleaned, max_bullet_chars)))
            current_subhead = ""

        if lead_parts and len(bullets) >= max_bullets:
            break

    lead = _clip(" ".join(lead_parts), max_lead_chars) if lead_parts else ""
    if not lead and not bullets:
        return ModIntro()
    return ModIntro(
        lead=lead,
        bullets=tuple(bullets),
        source_label="原文介绍节选",
        translated=False,
    )
