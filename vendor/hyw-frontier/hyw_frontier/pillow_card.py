"""Application answer protocol → HYw AST; presentation policy lives in render_protocol.

The Python answer protocol parser decides wrapper recovery/scoring visibility.
Only reviewed, supplied image bytes may render; other images remain links and HTML stays inert.
"""
import re
from dataclasses import replace
from urllib.parse import urlsplit

from md2png.hyw.document import HywDocument, Reference
from md2png.model import Block, Inline, Limits, Style
from md2png.model import RenderError as EngineError
from md2png.parser import parse

from .render_protocol import parse_answer as parse_protocol
from .source_titles import source_key
from .media_refs import is_display_url

__all__ = [
    "adapt_answer",
    "format_answer_subtitle",
    "format_model_name",
    "format_search_provider",
    "parse_protocol",
]

_MODEL_TOKENS = {
    "deepseek": "DeepSeek",
    "gemini": "Gemini",
    "gpt": "GPT",
    "claude": "Claude",
    "qwen": "Qwen",
    "glm": "GLM",
    "kimi": "Kimi",
    "doubao": "Doubao",
    "minimax": "MiniMax",
    "grok": "Grok",
    "llama": "Llama",
    "mistral": "Mistral",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google",
    "sonnet": "Sonnet",
    "opus": "Opus",
    "haiku": "Haiku",
    "flash": "Flash",
    "pro": "Pro",
    "lite": "Lite",
    "mini": "Mini",
    "nano": "Nano",
    "chat": "Chat",
    "reasoner": "Reasoner",
    "turbo": "Turbo",
    "preview": "Preview",
    "plus": "Plus",
    "max": "Max",
    "ultra": "Ultra",
    "thinking": "Thinking",
    "exp": "Exp",
    "coder": "Coder",
}

_HYPHEN_PREFIXES = frozenset({"GPT", "GLM"})

_SEARCH_PROVIDERS = {
    "ddgs": "DuckDuckGo",
    "jina": "Jina",
    "parallel": "Parallel",
}


def format_model_name(model: str) -> str:
    """Turn a raw model slug into a readable display name without inventing details."""
    text = str(model or "").strip()
    if not text:
        return ""
    if "/" in text:
        text = text.rsplit("/", 1)[-1].strip()
    if not text:
        return ""
    raw_tokens = [token for token in re.split(r"[-_]+", text) if token]
    if not raw_tokens:
        return text
    formatted: list[str] = []
    for token in raw_tokens:
        lower = token.lower()
        if lower in _MODEL_TOKENS:
            piece = _MODEL_TOKENS[lower]
        elif re.fullmatch(r"o\d+(?:\.\d+)*", lower):
            piece = lower
        elif re.fullmatch(r"[vr]\d+(?:\.\d+)*", lower):
            piece = token.upper()
        elif any(ch.isdigit() for ch in token):
            piece = token
        else:
            piece = token.capitalize()
        if formatted and formatted[-1] in _HYPHEN_PREFIXES and piece[:1].isdigit():
            formatted[-1] = f"{formatted[-1]}-{piece}"
        else:
            formatted.append(piece)
    return " ".join(formatted)


def format_search_provider(search_provider: str) -> str:
    text = str(search_provider or "").strip()
    if not text:
        return ""
    return _SEARCH_PROVIDERS.get(text.lower(), text)


def format_answer_subtitle(metadata: dict) -> str:
    if not isinstance(metadata, dict):
        return ""
    model = format_model_name(metadata.get("model") or "")
    search = format_search_provider(metadata.get("search_provider") or "")
    if model and search:
        return f"由 {model} 提供回答，搜索结果来自 {search}"
    if model:
        return f"由 {model} 提供回答"
    if search:
        return f"搜索结果来自 {search}"
    return ""


def safe_url(value: str) -> str:
    try:
        url = urlsplit(value)
        _ = url.port
        return value if (url.scheme in ('http', 'https') and url.hostname
                         and not (url.username or url.password)
                         and not any(c.isspace() or ord(c) < 32 for c in value)) else ''
    except ValueError:
        return ''


def linked_spans(span: Inline) -> list[Inline]:
    """Recognize bare HTTP(S) URLs without parsing code or fetching resources."""
    if span.kind != 'text' or span.style.code or span.style.link:
        return [span]
    result, cursor = [], 0
    for match in re.finditer(r'''https?://[^\s<>"'`，。；！？、（）【】]+''', span.text):
        candidate = match[0].rstrip('.,;:!?')
        while candidate and candidate[-1] in ')]}' and candidate.count(candidate[-1]) > candidate.count({')': '(', ']': '[', '}': '{'}[candidate[-1]]):
            candidate = candidate[:-1]
        if not safe_url(candidate):
            continue
        result.append(replace(span, text=span.text[cursor:match.start()]))
        result.append(replace(span, text=candidate, style=replace(span.style, link=candidate)))
        cursor = match.start() + len(candidate)
    result.append(replace(span, text=span.text[cursor:]))
    return [part for part in result if part.text]


def adapt_answer(parsed: dict, metadata: dict, limits: Limits, *, reading: bool = False,
                 image_urls: set[str] | None = None) -> HywDocument:
    """Adapt semantics; the live worker opts into the reading profile, not legacy parity."""
    image_urls = image_urls or set()
    counter = 0
    inline_count = 0
    references: dict[str, Reference] = {}
    titles = metadata.get('source_titles') or {}

    def unique(block: Block) -> Block:
        nonlocal counter, inline_count
        counter += 1
        if counter > limits.max_nodes:
            raise EngineError('Combined answer node budget exceeded')
        identifier = f'answer:{counter}'
        inlines = []
        for span in block.inlines:
            internal = span.kind == 'image' and is_display_url(span.target)
            link = span.target if internal else safe_url(span.target if span.kind == 'image' else span.style.link)
            # Only standalone pictures with reviewed bytes may become image blocks.
            # Unknown/data/file URLs and inline pictures never trigger network requests.
            if span.kind == 'image':
                if block.kind == 'gallery' and link in image_urls:
                    span = replace(span, target=link, style=replace(span.style, link='' if internal else link))
                else:
                    span = Inline(span.text or '图片链接', Style(link='' if internal else link))
            elif span.style.link:
                span = replace(span, style=replace(span.style, link=link))
            inlines.extend(linked_spans(span))
        for span in inlines:
            url = span.style.link
            if url and span.kind in ('text', 'image') and not span.style.code and url not in references:
                title = titles.get(source_key(url)) or urlsplit(url).hostname or url
                references[url] = Reference(title=title, url=url, number=len(references) + 1)
        inline_count += len(inlines)
        if inline_count > limits.max_nodes:
            raise EngineError('Combined answer inline budget exceeded')
        kind = ('paragraph' if block.kind == 'gallery' and not any(s.kind == 'image' for s in inlines)
                else block.kind)
        return replace(block, id=identifier, kind=kind, inlines=tuple(inlines),
                       children=tuple(unique(child) for child in block.children))

    blocks = []
    for part in parsed['parts']:
        # Text mode is still authored Markdown: parsing keeps `[label](url)` links whole and
        # still records bare URLs, instead of matching a URL across the rest of the line.
        children = parse(part['text'], limits, soft_breaks=True).children
        if part['kind'] == 'summary':
            children = (Block('', 'summary', children=children),)
        blocks.extend(unique(b) for b in children)

    # Do not add a second generic title when an authored H1 already exists.
    # Preamble trimming is owned by the protocol parser, never by AST promotion.
    title = '' if any(block.kind == 'heading' and block.level == 1 for block in blocks) else '回答'
    title_inlines = ()
    if (blocks and blocks[0].kind == 'heading' and blocks[0].level == 1
            and not any(span.style.citation for span in blocks[0].inlines)):
        # Only promote a genuinely leading title. Never drop content preceding a heading.
        first = blocks.pop(0)
        title = ''.join(span.text for span in first.inlines)
        title_inlines = first.inlines
    sections, pending = [], []
    for block in blocks:
        if block.kind in {'summary', 'code', 'table'}:
            if pending:
                sections.append(tuple(pending)); pending = []
            sections.append((block,))
        else:
            pending.append(block)
    if pending:
        sections.append(tuple(pending))
    # Runtime diagnostics belong in the web status/trace, never the exported answer.
    warning = '模型输出未完整' if metadata.get('truncated') else ''
    subtitle = format_answer_subtitle(metadata)
    # The renderer indexes authored links; the model need not write a separate source list.
    # Keep inline links unchanged and never fetch remote icons or invent missing references.
    return HywDocument(title, tuple(sections), tuple(references.values()), (), '', '#ef4444', warning,
                       title_inlines=title_inlines, reading=reading, subtitle=subtitle)


def _blocks(document: HywDocument):
    pending = [block for section in reversed(document.sections) for block in reversed(section)]
    while pending:
        block = pending.pop()
        yield block
        pending.extend(reversed(block.children))


def image_order(document: HywDocument) -> list[str]:
    """Image targets in reading order, first occurrence only."""
    ordered = [span.target for block in _blocks(document) for span in block.inlines if span.kind == 'image']
    return list(dict.fromkeys([*ordered, *document.gallery]))


def formula_over_budget(document: HywDocument, limits: Limits) -> bool:
    """Formula failures the rasterizer is certain to hit; callers skip drawing instead.

    Every formula is rasterized, and the per-formula character cap and the distinct-formula
    cap are checked before any layout work. Other formula budgets need layout to judge.
    """
    formulas = {span.text for span in document.title_inlines if span.kind == 'math'}
    for block in _blocks(document):
        if block.kind == 'math' and block.text:
            formulas.add(block.text)
        formulas.update(span.text for span in block.inlines if span.kind == 'math')
    return (len(formulas) > limits.max_assets
            or any(len(text) > limits.max_math_chars for text in formulas))


def referenced_assets(document: HywDocument, images: dict, icons: dict) -> tuple[dict, dict]:
    """Select by the adapted AST, preserving exact URLs and reviewed image bytes."""
    from md2png.hyw.document import source_origin

    used = set(image_order(document))
    origins = {source_origin(ref.url) for ref in document.references}
    return ({url: raw for url, raw in images.items() if url in used},
            {origin: raw for origin, raw in icons.items() if origin in origins})
