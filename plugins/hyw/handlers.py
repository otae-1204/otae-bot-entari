from __future__ import annotations

from otae_bot.messaging.link_book import channel_key_from_session, link_book

import asyncio
import base64
import binascii
import json
import os
import re
import sys
import uuid
from io import BytesIO
from pathlib import Path

import httpx
from arclet.alconna import Alconna, AllParam, Args, Arparma
from arclet.entari import Cleanup, MessageChain, Session, command, listen
from loguru import logger
from PIL import Image as PILImage
from PIL import ImageOps, UnidentifiedImageError

from otae_bot.infrastructure.http.tls import shared_ssl_context
from otae_bot.messaging import media

from .config import HywConfig, HywError
from .worker import WorkerRemoteError, close_hyw_worker, run_isolated_answer
from .history import HistoryStore, Scope, SourceBook
from .messages import CARD_TAGS, QuoteUnavailable, expand_special, unread_forward

HELP = """HYW 搜索问答服务
/q <问题> —— 联网搜索并作答，支持附加至多 4 张图片
/q <追问> —— 引用自己此前的 HYW 回答可接续对话（有效期 1 小时）
/q 清空 —— 清除个人在当前会话的上下文及参考来源
/qstop —— 终止个人在当前会话中正在生成的问答
/link —— 回复某条 HYW 回答以提取对应的参考资料与网页链接
别名：/hyw、/何意味、/qlink。
提问与引用内容将递交至大语言模型处理，检索词由搜索引擎解析，网页抓取将请求 Jina 接口。"""
reply_history = HistoryStore()
sources = SourceBook()
_active: dict[Scope, int] = {}
_inflight: dict[Scope, set[asyncio.Task]] = {}


def scope_for(session: Session) -> Scope:
    event = session.event
    return (
        str(session.account.platform), str(session.account.self_id),
        str(getattr(getattr(event, "guild", None), "id", "")),
        str(getattr(getattr(event, "channel", None), "id", "")),
        str(event.user.id),
    )


def channel_for(scope: Scope) -> tuple:
    return scope[:4]


def parts_from(elements) -> tuple[str, list[str]]:
    from satori import Image, Text

    text, images = [], []
    for element in elements:
        if isinstance(element, (Text, str)):
            text.append(element.text if isinstance(element, Text) else element)
        elif isinstance(element, Image):
            images.append(element.src)
        else:
            snippet = _element_text(element)
            if snippet:
                text.append(snippet)
    return " ".join(text).strip(), images


_CARD_TEXT = {"title": "标题", "desc": "描述", "description": "描述", "summary": "摘要", "prompt": "卡片摘要", "name": "名称"}
_CARD_LINK = {"qqdocurl": "内容链接", "jumpurl": "内容链接", "url": "链接", "href": "链接"}


def _card_lines(value, seen: set[str]) -> list[str]:
    lines = []
    if isinstance(value, list):
        for child in value[:32]:
            lines.extend(_card_lines(child, seen))
        return lines
    if not isinstance(value, dict):
        return lines
    for key, item in value.items():
        name = str(key).lower()
        if name in {"config", "extra", "host", "token", "secret", "password"}:
            continue
        if name in _CARD_TEXT and isinstance(item, str) and item.strip():
            line = f"{_CARD_TEXT[name]}：{item.strip()[:300]}"
            if line not in seen:
                seen.add(line)
                lines.append(line)
        elif name in _CARD_LINK and isinstance(item, str) and item.startswith(("http://", "https://")):
            line = f"{_CARD_LINK[name]}：{item.strip()[:500]}"
            if line not in seen:
                seen.add(line)
                lines.append(line)
        elif isinstance(item, (dict, list)):
            lines.extend(_card_lines(item, seen))
    return lines


def _element_text(element) -> str:
    tag = CARD_TAGS.get(str(getattr(element, "tag", "") or ""))
    if tag is None:
        return ""
    raw = getattr(element, "attrs", None) or {}
    data = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(data, str) or len(data) > 256 * 1024:
        return ""
    if tag == "json":
        try:
            card = json.loads(data)
        except (ValueError, RecursionError):
            return ""
        lines = _card_lines(card, set())
        return "\n".join(lines[:40])
    return ""


_SECRET_NAMES = (
    r"authorization|proxy-authorization|cookie|set-cookie|x-api-key|x-goog-api-key|api[-_]?key|key"
    r"|access[-_]?token|refresh[-_]?token|id[-_]?token|token|client[-_]?secret|secret|password"
    r"|private[-_]?key|signature|sig"
)
_REDACTIONS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "<private key>"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer <redacted>"),
    (re.compile(r"(?i)\b(basic)\s+[A-Za-z0-9+/=]{8,}"), r"\1 <redacted>"),
    (re.compile(r"(?i)(https?://)[^\s/@'\"]+@"), r"\1<redacted>@"),
    (re.compile(r"(https?://[^\s?#'\"<>]+)\?[^\s#'\"<>]*"), r"\1?<redacted>"),
    (re.compile(rf"(?i)([\"']?\b(?:{_SECRET_NAMES})\b[\"']?\s*[:=]\s*[\"']?)[^\s\"',;&}}]+"), r"\1<redacted>"),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{8,}"), "<redacted>"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "<redacted>"),
    (re.compile(r"\bya29\.[0-9A-Za-z._-]+"), "<redacted>"),
    (re.compile(r"\beyJ[0-9A-Za-z_-]+\.[0-9A-Za-z_-]+\.[0-9A-Za-z_-]+"), "<redacted>"),
)


def _redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    for secret in secrets:
        if secret and len(secret) >= 6:
            text = text.replace(secret, "<redacted>")
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def _message(error: BaseException) -> str:
    try:
        return " ".join(str(error).split())
    except Exception:  # noqa: BLE001 - a broken __str__ must not hide the original failure
        return "<unprintable>"


def _status_value(value) -> int | None:
    return value if type(value) is int and 100 <= value <= 599 else None


def failure_summary(error: BaseException, secrets: tuple[str, ...] = ()) -> str:
    """One log line: error code, HTTP status and the redacted exception chain.

    ``raise ... from None`` hides the cause from tracebacks but keeps it in
    ``__context__``; that hidden SDK error is usually the useful part.
    """
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and all(current is not seen for seen in chain) and len(chain) < 6:
        chain.append(current)
        current = current.__cause__ or current.__context__
    code = status = retryable = None
    for item in chain:
        diagnostics = getattr(item, "diagnostics", None)
        if isinstance(diagnostics, dict):
            code = code or diagnostics.get("code")
            status = status or _status_value(diagnostics.get("http_status"))
            if retryable is None and isinstance(diagnostics.get("retryable"), bool):
                retryable = diagnostics["retryable"]
        value = getattr(item, "code", None)
        if code is None and isinstance(value, (str, int)) and not isinstance(value, bool):
            code = value
        status = status or _status_value(getattr(item, "status_code", None))
        status = status or _status_value(getattr(getattr(item, "response", None), "status_code", None))
        status = status or _status_value(value)
    links = " <- ".join(
        f"{type(item).__name__}: {_redact(_message(item), secrets)[:300]}".rstrip(": ") for item in chain
    )
    parts = [f"code={code if code is not None else '-'}", f"http_status={status or '-'}"]
    if retryable is not None:
        parts.append(f"retryable={retryable}")
    return " ".join(parts) + f" chain=[{links}]"


def _config_secrets(config: HywConfig | None) -> tuple[str, ...]:
    if config is None:
        return ()
    return tuple(value for value in (config.api_key, config.proxy, config.search_proxy) if value)


def _jpeg(data: bytes) -> str:
    try:
        with PILImage.open(BytesIO(data)) as original:
            if original.width * original.height > 20_000_000:
                raise HywError("图片分辨率超出限制，请适当压缩后再尝试发送。")
            image = ImageOps.exif_transpose(original)
            image.thumbnail((1280, 1280))
            rgba = image.convert("RGBA")
            background = PILImage.new("RGB", rgba.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            buffer = BytesIO()
            background.save(buffer, format="JPEG", quality=85, subsampling=0)
            encoded = base64.b64encode(buffer.getvalue()).decode()
    except HywError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, PILImage.DecompressionBombError):
        raise HywError("图片格式无法识别，请使用标准的 PNG、JPEG 或 WebP 图片。") from None
    if len(encoded) > 7_000_000:
        raise HywError("图片压缩后体积仍然过大，请降低原图质量后再试。")
    return encoded


async def _download(client: httpx.AsyncClient, url: str) -> bytes:
    if url.startswith("data:image/"):
        try:
            header, encoded = url.split(",", 1)
            if not header.endswith(";base64"):
                raise ValueError("invalid data URI")
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise HywError("图片 base64 编码损坏或格式无效。") from None
    else:
        async with client.stream("GET", url, follow_redirects=True, timeout=20) as response:
            if response.status_code != 200:
                raise HywError(f"网络图片拉取失败（HTTP {response.status_code}）。")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 20_000_000:
                    raise HywError("单张原图体积不得超过 20 MB。")
    if len(data) > 20_000_000:
        raise HywError("单张原图体积不得超过 20 MB。")
    return bytes(data)


async def _model_images(config: HywConfig, images: list[str]) -> list[dict]:
    if len(images) > 20:
        raise HywError("展开包含的图片总数不得超过 20 张。")
    if not images:
        return []
    prepared = []
    async with httpx.AsyncClient(
        proxy=config.proxy or None, trust_env=False, verify=shared_ssl_context(),
        headers={"User-Agent": "Mozilla/5.0"},
    ) as client:
        for url in images:
            prepared.append({"mimeType": "image/jpeg", "data": _jpeg(await _download(client, url))})
    return prepared


def _continuable(messages: list[dict]) -> list[dict]:
    kept = []
    for message in messages:
        role = message.get("role")
        if role not in {"user", "assistant"}:
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = "\n".join(
                part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"
            )
        kept.append({"role": role, "content": str(content)[:6000]})
    return kept[-12:]


def _listed_sources(answer) -> list[dict]:
    from hyw_frontier.source_titles import source_key, source_titles

    titles = source_titles(answer.messages)
    return [{"title": titles.get(source_key(url)) or url, "url": url} for url in dict.fromkeys(answer.links)]


def _png_jpeg(png: bytes) -> bytes:
    with PILImage.open(BytesIO(png)) as image:
        frame = image.convert("RGB")
        buffer = BytesIO()
        frame.save(buffer, format="JPEG", quality=85, subsampling=0)
        return buffer.getvalue()


async def send_text(session: Session, text: str) -> list:
    from satori import Text

    receipts = []
    for start in range(0, len(text), 2000):
        receipts.extend(await session.send(MessageChain([Text(text[start:start + 2000])]), reply_to=True) or [])
    return receipts


def _remember(scope: Scope, receipts: list, history: list[dict], listed: list[dict], *, session_id: str):
    channel, sender = channel_for(scope), scope[4]
    for receipt in receipts:
        message_id = str(receipt.id)
        reply_history.put(scope, message_id, history, session_id=session_id)
        if listed:
            sources.put(channel, sender, message_id, listed)


def _google_home(config: HywConfig) -> Path:
    home = Path(config.home).expanduser()
    if not home.is_absolute():
        home = Path.cwd() / home
    home.mkdir(parents=True, exist_ok=True)
    try:
        account = json.loads(Path(config.credentials_file).expanduser().read_text(encoding="utf-8"))
        if not isinstance(account, dict) or account.get("type") != "service_account":
            raise ValueError("type")
        (home / "auth.json").write_text(json.dumps({"google": account}, ensure_ascii=False), encoding="utf-8")
        (home / "models.json").write_text(json.dumps({
            "google": {"model": config.model, "label": "Gemini", "location": config.vertex_location},
        }, ensure_ascii=False), encoding="utf-8")
    except HywError:
        raise
    except Exception:
        raise HywError("服务账号凭证无法加载至 Vertex，请联系管理员核对 HYW_CREDENTIALS_FILE 配置。") from None
    return home


RENDER_FAILED = "卡片生成失败"

# Timings, counts and codes only. Events also carry answer text, tool arguments/results
# and prompts; none of those fields may reach the log.
_EVENT_FIELDS = {
    "model_start": ("round", "reasoning_level", "images_sent", "new_images_sent"),
    "model_first_output": ("round", "duration_ms"),
    "tool_end": ("round", "name", "duration_ms", "ok", "code", "partial"),
    "round_timing": ("round", "model_ms", "tool_ms", "media_download_ms", "image_processing_ms", "total_ms"),
    "round_limit_warning": ("round", "max_rounds"),
    "render_start": ("timeout_s", "max_images", "max_edge", "available_images", "available_icons"),
    "render_end": ("duration_ms",),
    "render_error": ("code", "stage", "error_type", "duration_ms"),
}
_RENDER_TIMINGS = ("selection_ms", "queue_ms", "prepare_ms", "draw_ms", "worker_ms", "total_ms")
_RENDER_COUNTS = ("referenced_images", "selected_images", "dropped_images", "resized_images",
                  "rejected_images", "selected_icons")


def _scalar(value) -> bool:
    return value is None or isinstance(value, (bool, int, float)) or (isinstance(value, str) and len(value) <= 64)


def _event_fields(event: dict) -> list[tuple[str, object]] | None:
    kind = event.get("type")
    if kind not in _EVENT_FIELDS or (kind == "round_timing" and not event.get("complete")):
        return None
    fields = [(key, event.get(key)) for key in _EVENT_FIELDS[kind] if key in event]
    if kind in {"render_end", "render_error"}:
        timings = event.get("stages_ms") if kind == "render_end" else event.get("timings")
        selection = event.get("selection")
        if isinstance(timings, dict):
            fields.extend((key, timings[key]) for key in _RENDER_TIMINGS if key in timings)
        if isinstance(selection, dict):
            fields.extend((key, selection[key]) for key in _RENDER_COUNTS if key in selection)
    return [(key, value) for key, value in fields if _scalar(value)]


def event_logger(request_id: str):
    """`answer(on_event=...)` observer: one INFO line per round / tool / render phase."""
    def observe(event: dict):
        fields = _event_fields(event) if isinstance(event, dict) else None
        if fields is not None:
            logger.info("[hyw] {} req={} {}", event["type"], request_id,
                        " ".join(f"{key}={value}" for key, value in fields))
    return observe


async def _prepared_blocks(config: HywConfig, text: str, images: list[str]) -> list[dict]:
    blocks = []
    if text:
        blocks.append({"type": "text", "text": text})
    encoded = await _model_images(config, images)
    blocks.extend({"type": "image", "mimeType": item["mimeType"], "data": item["data"]} for item in encoded)
    return blocks


async def run_request(session: Session, config: HywConfig, scope: Scope, text: str, images: list[str], prior: list[dict], *, rich: bool = False, session_id: str | None = None):
    use_worker = config.isolate_worker and "hyw_frontier" not in sys.modules
    if not use_worker:
        try:
            from hyw_frontier import answer
            from hyw_frontier.agent import AgentLimitError
            from hyw_frontier.errors import FrontierError
            from hyw_frontier.rendering import RenderError
        except ImportError:
            raise HywError("HYW 运行依赖缺失，请联系管理员安装 hyw-frontier 与 md2png。") from None
    if len(text) > 32_000:
        raise HywError("提问文本与引用正文累计上限为 32000 字。")
    if not rich and len(images) > 4:
        raise HywError("单次提问最多仅支持附带 4 张图片。")
    model_images = [] if rich else await _model_images(config, images)
    message_content = await _prepared_blocks(config, text, images) if rich else None
    home = _google_home(config) if config.auth_mode == "service_account" else Path(config.home)

    async def send(message: str):
        await send_text(session, message)

    request_id = uuid.uuid4().hex[:8]
    session_id = session_id or uuid.uuid4().hex
    prompt_text = "请结合下面已展开的消息回答。" if rich else (text or "")
    listed: list[dict]
    if use_worker:
        worker_kwargs = {
            "provider": config.provider,
            "model": config.model,
            "api": config.api,
            "base_url": None if config.auth_mode == "service_account" else config.base_url,
            "api_key": "" if config.auth_mode == "service_account" else config.api_key,
            "home": str(home),
            "search_provider": config.search_provider,
            "search_mode": config.search_mode,
            "max_tool_images": config.max_tool_images,
            "max_reader_images": config.max_reader_images,
            "reader_engine": config.reader_engine,
            "reasoning_mode": config.reasoning_mode,
            "max_rounds": config.max_rounds,
            "timeout": config.request_timeout,
            "render_timeout": config.render_timeout,
            "render_max_images": config.render_max_images,
            "render_max_edge": config.render_max_edge,
            "session_id": session_id,
            "history": prior or None,
            "images": None if rich else (model_images or None),
            "message_content": message_content,
        }
        try:
            result = await run_isolated_answer(
                req_id=request_id,
                prompt=prompt_text,
                kwargs=worker_kwargs,
                send=send,
                on_event=event_logger(request_id),
                search_proxy=config.search_proxy,
                secrets=_config_secrets(config),
                idle_seconds=config.worker_idle_seconds,
            )
        except WorkerRemoteError as error:
            if error.error_kind == "import":
                raise HywError("HYW 运行依赖缺失，请联系管理员安装 hyw-frontier 与 md2png。") from None
            if error.error_kind == "render":
                logger.warning("[hyw] card render failed: req={} {}", request_id, error.summary or error)
                body = error.display_text
                if not body.strip():
                    raise HywError(f"{RENDER_FAILED}，且没能取回文字答案，请稍后重试。") from None
                await send_text(session, f"{RENDER_FAILED}\n\n{body}")
                return
            if error.error_kind == "frontier":
                logger.warning("[hyw] answer failed: {}", error.summary or error)
                raise HywError(str(error)) from None
            raise RuntimeError(error.summary or str(error)) from None
        listed = result.listed_sources
    else:
        previous_search_proxy = os.environ.get("DDGS_PROXY")
        if config.search_proxy:
            os.environ["DDGS_PROXY"] = config.search_proxy
        elif previous_search_proxy is not None:
            os.environ.pop("DDGS_PROXY", None)
        try:
            try:
                result = await answer(
                    prompt_text,
                    send=send,
                    provider=config.provider,
                    model=config.model,
                    api=config.api,
                    base_url=None if config.auth_mode == "service_account" else config.base_url,
                    api_key="" if config.auth_mode == "service_account" else config.api_key,
                    home=home,
                    search_provider=config.search_provider,
                    search_mode=config.search_mode,
                    max_tool_images=config.max_tool_images,
                    max_reader_images=config.max_reader_images,
                    reader_engine=config.reader_engine,
                    reasoning_mode=config.reasoning_mode,
                    max_rounds=config.max_rounds,
                    timeout=config.request_timeout,
                    render_timeout=config.render_timeout,
                    render_max_images=config.render_max_images,
                    render_max_edge=config.render_max_edge,
                    on_event=event_logger(request_id),
                    session_id=session_id,
                    history=prior or None,
                    images=None if rich else (model_images or None),
                    message_content=message_content,
                )
            except RenderError as error:
                # hyw-frontier now returns the text itself; this only covers a raise that still carries it.
                logger.warning("[hyw] card render failed: req={} {}", request_id,
                               failure_summary(error, _config_secrets(config)))
                body = getattr(error, "display_text", "")
                if not isinstance(body, str) or not body.strip():
                    raise HywError(f"{RENDER_FAILED}，且没能取回文字答案，请稍后重试。") from None
                await send_text(session, f"{RENDER_FAILED}\n\n{body}")
                return
            except (FrontierError, AgentLimitError) as error:
                logger.warning("[hyw] answer failed: {}", failure_summary(error, _config_secrets(config)))
                raise HywError(str(error)) from None
        finally:
            if previous_search_proxy is None:
                os.environ.pop("DDGS_PROXY", None)
            else:
                os.environ["DDGS_PROXY"] = previous_search_proxy
        listed = _listed_sources(result)
    history = _continuable(result.messages)
    receipts = []
    render_error = getattr(result, "render_error", "") or ""
    card_failed = bool(config.render and render_error)
    logger.info("[hyw] answer_done req={} kind={} answer_ms={} render_ms={} render_error={}", request_id,
                result.kind, getattr(result, "answer_ms", None), getattr(result, "render_ms", None), render_error or "-")
    if render_error:
        logger.warning("[hyw] card render failed, sending text instead: req={} code={}", request_id, render_error)
    if config.render and result.kind == "image" and result.png:
        try:
            jpeg = _png_jpeg(result.png)
        except OSError:
            jpeg = b""
            card_failed = True
            logger.warning("[hyw] card png could not be converted, sending text instead: req={}", request_id)
        if jpeg:
            receipts = await session.send(MessageChain([media.image(jpeg, "image/jpeg")]), reply_to=True) or []
    if not receipts:
        body = result.display_text or result.text
        receipts = await send_text(session, f"{RENDER_FAILED}\n\n{body}" if card_failed else body)
    _remember(scope, receipts, history, listed, session_id=session_id)


def _compose(elements) -> tuple[str, list[str], bool]:
    text, images = parts_from(elements)
    extra_text, extra_images, rich = expand_special(elements)
    if extra_text:
        text = f"{text}\n{extra_text}".strip() if text else extra_text
    return text, [*images, *[url for url in extra_images if url not in images]], rich or bool(extra_text or extra_images)


def _unfetched_quote(session: Session):
    """The event's quote when Entari could not turn it into ``session.reply``.

    Entari looks a quote up with ``message.get`` only when it carries no content; when
    that fails ``event.quote`` is kept, so the quoted id is still available here.
    """
    from satori import Quote

    if session.reply:
        return None
    quote = getattr(getattr(session, "event", None), "quote", None)
    return quote if isinstance(quote, Quote) and quote.id else None


def _quoted(session: Session, quote_id, elements) -> tuple[str, list[str], bool] | None:
    """The quoted message's text, images and richness; None when its content did not arrive.

    The boundary puts the quoted content, a merged forward's messages included, into the
    event. A bare quote or a forward without its messages means the lookup failed there.
    """
    elements = list(elements or [])
    try:
        if not elements:
            raise QuoteUnavailable("引用的消息没有随事件送达")
        if unread_forward(elements):
            raise QuoteUnavailable("引用的合并转发没有随事件展开")
        return _compose(elements)
    except Exception as error:  # noqa: BLE001 - an unreadable quote must not stop the answer
        reason = error.reason if isinstance(error, QuoteUnavailable) else f"读取出错：{failure_summary(error)}"
        logger.warning(
            "[hyw] quoted message unavailable, answering without it: channel={} quote={} reason={}",
            getattr(getattr(session.event, "channel", None), "id", None), quote_id, _redact(reason),
        )
        return None


async def handle_hyw(session: Session, result: Arparma):
    text, images, rich = _compose(result.all_matched_args.get("content", []) or [])
    scope = scope_for(session)
    quote = _unfetched_quote(session)
    if text.lower() in {"帮助", "help", "--help"} or (not text and not images and not session.reply and not quote):
        await send_text(session, HELP)
        return
    if text.lower() in {"清空", "重置", "clear", "reset"} and not images:
        if scope in _active:
            await send_text(session, "当前仍有正在处理的问答任务，请等待完成之后再清空。")
            return
        reply_history.clear(scope)
        sources.clear_sender(channel_for(scope), scope[4])
        await send_text(session, "已清空你在当前会话的 HYW 对话历史与参考资料缓存。")
        return
    try:
        config = HywConfig.from_settings()
    except ValueError as error:
        await send_text(session, str(error))
        return
    if sum(_active.values()) >= config.max_concurrent:
        await send_text(session, "HYW 当前处理负载已满，请稍等片刻后再提问。")
        return
    if not config.configured:
        if config.auth_mode == "none" and config.auth_error:
            await send_text(session, f"{config.auth_error}请联系管理员核对 HYW_CREDENTIALS_FILE 所指服务账号 JSON 文件。")
        elif config.credentials_file:
            await send_text(session, "HYW 尚未完成模型密钥配置，请联系管理员配置 HYW_API_KEY、HYW_BASE_URL、HYW_MODEL，或设置 HYW_CONFIG_SOURCE 复用已有模型。")
        else:
            await send_text(session, "HYW 尚未配置模型密钥，请联系管理员设置 HYW_API_KEY，或将 Google 服务账号凭证放置于 HYW_CREDENTIALS_FILE 指定路径。")
        return
    prior = []
    session_id = None
    if session.reply and session.reply.origin:
        origin = session.reply.origin
        prior, session_id = reply_history.get_with_session(scope, str(origin.id))
        if not prior:
            quoted = _quoted(session, origin.id, origin.message)
            if quoted is not None:
                quoted_text, quoted_images, quoted_rich = quoted
                text = f"{text}\n\n[引用消息]\n{quoted_text}".strip()
                images = [*images, *[url for url in quoted_images if url not in images]]
                rich = rich or quoted_rich
            elif not text and not images:
                await send_text(session, "没能读取引用的消息，请在 /q 后直接写出问题。")
                return
    elif quote:
        prior, session_id = reply_history.get_with_session(scope, str(quote.id))
        if not prior:
            quoted_text, quoted_images, quoted_rich = _quoted(session, quote.id, quote.children) or ("", [], False)
            if quoted_text or quoted_images:
                text = f"{text}\n\n[引用消息]\n{quoted_text}".strip()
                images = [*images, *[url for url in quoted_images if url not in images]]
                rich = rich or quoted_rich
            elif not text and not images:
                await send_text(session, "没能读取引用的消息，请在 /q 后直接写出问题。")
                return
    _active[scope] = _active.get(scope, 0) + 1
    task = asyncio.current_task()
    if task is not None:
        _inflight.setdefault(scope, set()).add(task)
    try:
        await asyncio.wait_for(
            run_request(session, config, scope, text, images, prior, rich=rich, session_id=session_id),
            timeout=config.timeout,
        )
    except HywError as error:
        await send_text(session, str(error))
    except asyncio.TimeoutError:
        await send_text(session, f"问答超时（已超过 {int(config.timeout)} 秒），请适当精简提问范围或稍后再试。")
    except asyncio.CancelledError:
        raise
    except Exception as error:  # noqa: BLE001 - Chat boundary: always report failure, redact upstream payloads.
        logger.warning("[hyw] request failed: {}", failure_summary(error, _config_secrets(config)))
        await send_text(session, "HYW 处理异常，请稍后重新发送。")
    finally:
        if task is not None:
            _inflight.get(scope, set()).discard(task)
            if not _inflight.get(scope):
                _inflight.pop(scope, None)
        if _active.get(scope, 0) <= 1:
            _active.pop(scope, None)
        else:
            _active[scope] -= 1


async def handle_stop(session: Session, result: Arparma):
    scope = scope_for(session)
    tasks = [
        task for owner, group in _inflight.items()
        if owner[:4] == scope[:4] and owner[4] == scope[4]
        for task in group
    ]
    if not tasks:
        await send_text(session, "你在当前会话下并无正在执行的问答任务。")
        return
    for task in tasks:
        task.cancel()
    await send_text(session, "已中止你在当前会话中正在处理的 HYW 问答。")


async def handle_link(session: Session, result: Arparma):
    if session.reply and session.reply.origin:
        quoted_id = str(session.reply.origin.id)
    elif quote := _unfetched_quote(session):
        quoted_id = str(quote.id)
    elif result.header_result == "link":
        return  # Unquoted /link is handled by the account-link command.
    else:
        await send_text(session, "请先引用或回复一条 HYW 生成的回答消息，再发送 /link。")
        return
    listed = sources.get(channel_for(scope_for(session)), quoted_id)
    if not listed:
        if link_book.has(channel_key_from_session(session), quoted_id):
            return
        await send_text(session, "该条消息暂无可查询的参考来源记录，请确认引用的确为 HYW 的回答。")
        return
    lines = ["参考资料："]
    for index, item in enumerate(listed, 1):
        lines.append(f"[{index}] {item['title']}\n{item['url']}")
    await send_text(session, "\n".join(lines))


hyw_command = Alconna(["q", "hyw", "何意味"], Args["content;?", AllParam])
command.on(hyw_command)(handle_hyw)
command.on(Alconna("qstop"))(handle_stop)
command.on(Alconna(["link", "qlink"]))(handle_link)


@listen(Cleanup)
async def _stop_search_workers() -> None:
    await close_hyw_worker()
    # DDGS searches run in spawned worker processes; stop them with the bot. hyw_frontier is
    # only loaded once /q ran, so do not import it here just to find no workers.
    ddgs = sys.modules.get("hyw_frontier.ddgs")
    if ddgs is not None:
        ddgs.shutdown_search_workers()
