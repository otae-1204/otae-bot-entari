"""出图失败时的纯文字推送：卡片上的同一批数据，保证通知照样送达。"""

from __future__ import annotations

from ..models import BiliCard
from .palette import palette_for
from .text import is_real_title, live_duration_label, one_line, paragraphs, split_legacy_forward

TEXT_BODY_CHARS = 200
TEXT_QUOTE_CHARS = 120


def _clip(text: str, limit: int) -> str:
    lines = paragraphs(text, max_chars=limit, max_paras=6)
    return "\n".join(lines)


def card_text(card: BiliCard) -> str:
    """一条可直接发送的文字消息：状态与作者、标题、正文、转发原文、附加条目、链接。"""
    label = palette_for(card.card_type).label
    author = one_line(card.author)
    head = f"【B站{label}】{author}".rstrip()
    if card.card_type == "live_off":
        head += f"（{live_duration_label(card.live_duration_seconds)}）"
    lines = [head]

    if card.card_type == "dynamic":
        main, legacy = (
            (card.description, "") if card.forward is not None else split_legacy_forward(card.description)
        )
        forward = card.forward
        if is_real_title(card.title, main, card.description, forward.text if forward else legacy):
            lines.append(one_line(card.title))
        if main.strip():
            lines.append(_clip(main, TEXT_BODY_CHARS))
        if forward is not None and forward.deleted:
            lines.append("// 转发：原动态已失效或作者已删除")
        elif forward is not None:
            quoted = " ".join(
                part
                for part in (
                    f"@{one_line(forward.author)}" if forward.author.strip() else "",
                    one_line(forward.title),
                    one_line(_clip(forward.text, TEXT_QUOTE_CHARS)),
                )
                if part
            )
            if quoted:
                lines.append(f"// 转发：{quoted}")
        elif legacy:
            lines.append(f"// 转发：{one_line(_clip(legacy, TEXT_QUOTE_CHARS))}")
        total = max(card.image_count, len(card.image_urls))
        if total >= 2:
            lines.append(f"（共 {total} 张图）")
        attachment = card.attachment
        if attachment is not None:
            strip = " ".join(
                part for part in (f"[{attachment.tag}]" if attachment.tag else "", attachment.title, attachment.meta)
                if part.strip()
            )
            lines.append(one_line(strip))
    else:
        title = one_line(card.title)
        if title:
            lines.append(title)
    if card.url.strip():
        lines.append(card.url.strip())
    return "\n".join(line for line in lines if line)
