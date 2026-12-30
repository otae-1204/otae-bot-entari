"""QQ official Bot WebSocket adapter, served in-process as Satori.

Subclasses ``satori-python-adapter-qq`` 0.6.4 (``QQBotWebsocketAdapter``) and fixes
what breaks against QQ's v2 group / C2C API in ``otae-bot``:

- ``upload.create`` is omitted from ``qq`` login ``features``: upstream declares it
  without a route, so the default server handler returns ``internal:qq/...`` URLs
  that QQ servers cannot fetch. Without that feature, ``outbound_media`` keeps
  media inline as ``data:`` URLs and the adapter uploads them via base64/chunked
  ``/v2/.../files``.
- ``message.create`` errors are raised instead of swallowed as ``[]``, and media
  upload failures raise instead of silently dropping attachments.
- Passive reply tokens (``msg_id``) and per-message ``msg_seq`` counters are tracked
  per channel: consecutive sends on the same message get monotonic ``msg_seq``
  without a wasted retry, and once a token reaches ``max_replies_per_message`` (or
  nears the 60-minute window) sending rotates to a newer received message in the
  same channel when one exists. Private replies are capped at four. Without
  an available token the adapter rejects the send before posting a message.
- Quote ID unification: QQ's send response carries ``id`` (``ROBOT1.0_...``) plus
  ``ext_info.ref_idx`` (``REFIDX_...``), while inbound quoted replies carry
  ``ref_msg_idx=REFIDX_...`` in ``message_scene.ext`` (often with ``message_type=0``
  and no ``msg_elements``, which upstream drops completely). We cache
  ``ref_idx -> sent message`` on send, synthesize or rewrite inbound ``<quote>``
  to the unified ``id`` with author metadata, and trim leading whitespace after
  quotes/@ mentions.
- Markdown is disabled by default (``allow_markdown=False``): elements that would
  flip ``msg_type`` to ``2`` (``at``, ``a``, bold/italic/code, ``blockquote``,
  buttons, ``markdown``) render as plain text instead of failing without markdown
  permission.
- The ``qqguild`` login is omitted unless ``enable_guild_login=True``, so a group/C2C
  bot does not register a phantom second account.
"""

from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict, deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from hashlib import md5, sha1
from mimetypes import guess_extension
from time import monotonic
from typing import Any

from arclet.letoderea import ExitState
from loguru import logger
from satori import Api, At, Author, EventType, Quote, Text
from satori.adapters.qq.audit_store import audit_result
from satori.adapters.qq.events import event_handlers
from satori.adapters.qq.exception import AuditException
from satori.adapters.qq.message import (
    QQGroupMessageEncoder,
    QQGuildMessageEncoder,
    decode_segments,
    remove_empty,
)
from satori.adapters.qq.utils import Opcode, Payload, decode_user
from satori.adapters.qq.websocket import (
    QQ_GUILD_FEATURES,
    Intents,
    QQBotWebsocketAdapter,
    QQBotWebsocketConfig,
)
from satori.element import Element
from satori.exception import ActionFailed, NotFoundException
from satori.model import Channel, ChannelType, Event, Login, LoginStatus, MessageObject, User
from satori.parser import Element as RawElement
from satori.server.model import Request

__all__ = [
    "BOUNDARY_QQ_FEATURES",
    "QQBotBoundaryAdapter",
    "QQBotBoundaryConfig",
    "default_qq_intents",
]

# Only the official C2C transport offers QR login. The upstream upload.create is unimplemented.
BOUNDARY_QQ_FEATURES = ("message.create", "message.delete", "login.get", "user.channel.create", "otae.qr-login")

_DEFAULT_MAX_REPLIES = 5
_MAX_PRIVATE_REPLIES = 4
_DEFAULT_REPLY_WINDOW_SECONDS = 3600
_REPLY_WINDOW_MARGIN_SECONDS = 30
_MAX_TOKENS_PER_CHANNEL = 24
_MAX_TRACKED_CHANNELS = 1024
_MAX_RETIRED_TOKENS = 8192
_MAX_QUOTE_CACHE = 2048
_GROUP_C2C_MESSAGE_EVENTS = frozenset({
    "GROUP_AT_MESSAGE_CREATE",
    "GROUP_MESSAGE_CREATE",
    "C2C_MESSAGE_CREATE",
})
_MEDIA_FILE_TYPES = {"img": 1, "image": 1, "video": 2, "audio": 3, "file": 4}
_MEDIA_FILENAMES = {1: "image.png", 2: "video.mp4", 3: "audio.silk", 4: "file.bin"}
_MAX_INLINE_FILE_BYTES = 5_000_000
_MD5_10M_BYTES = 10_002_432


def default_qq_intents() -> Intents:
    """Default intents for group + C2C bots (enables ``c2c_group_at_messages``)."""
    return Intents(
        guilds=False,
        guild_members=False,
        guild_messages=False,
        guild_message_reactions=False,
        direct_messages=False,
        group_members=True,
        c2c_group_at_messages=True,
        interaction=False,
        message_audit=False,
        at_messages=False,
    )


@dataclass
class QQBotBoundaryConfig(QQBotWebsocketConfig):
    """Configuration for :class:`QQBotBoundaryAdapter` under ``plugins.server.adapters``."""

    intent: Intents = field(default_factory=default_qq_intents)
    allow_markdown: bool = False
    max_replies_per_message: int = _DEFAULT_MAX_REPLIES
    reply_window_seconds: int = _DEFAULT_REPLY_WINDOW_SECONDS
    enable_guild_login: bool = False


@dataclass
class _ReplyToken:
    msg_id: str
    received_at: float
    used: int = 0
    pending: int = 0
    next_seq: int = 1


def _parse_scene_ext(raw: dict[str, Any]) -> dict[str, str]:
    scene = raw.get("message_scene")
    if not isinstance(scene, dict):
        return {}
    exts = scene.get("ext")
    if not isinstance(exts, list):
        return {}
    result: dict[str, str] = {}
    for item in exts:
        if isinstance(item, str) and "=" in item:
            key, _, value = item.partition("=")
            result[key] = value
    return result


def _strip_leading_text_whitespace(elements: list[Element], self_id: str) -> bool:
    """Trim leading whitespace on the first Text right after leading Quote / At(bot) elements."""
    index = 0
    while index < len(elements):
        el = elements[index]
        if isinstance(el, Quote):
            index += 1
        elif isinstance(el, At) and el.id == self_id:
            index += 1
        else:
            break
    if index >= len(elements) or not isinstance(elements[index], Text):
        return False
    original = elements[index].text
    stripped = original.lstrip()
    if stripped == original:
        return False
    if stripped:
        elements[index] = Text(stripped)
    else:
        elements.pop(index)
    return True


class _BoundaryQQGroupEncoder(QQGroupMessageEncoder):
    """QQ group/C2C encoder that raises on failure, rotates reply tokens, and defaults to plain text."""

    def __init__(
        self,
        adapter: QQBotBoundaryAdapter,
        login: Login,
        channel_id: str,
        referrer: dict[str, Any] | None = None,
    ):
        super().__init__(login, adapter, channel_id, referrer)
        self._adapter = adapter
        self._allow_markdown = bool(adapter.config.allow_markdown)
        self._direct = channel_id.startswith("private:")
        if self._direct:
            self._endpoint = f"v2/users/{channel_id.removeprefix('private:')}"
        else:
            self._endpoint = f"v2/groups/{channel_id}"

    async def send_file(self, type_: str, attrs: dict) -> dict:
        """Upload without the upstream catch that logs the source and suppresses errors."""
        # Avoid an upload when no reply can be sent. Recheck after the upload in flush().
        self._adapter.available_reply_token(self.channel_id, self._direct, self.referrer)
        src = attrs.get("url") or attrs["src"]
        filename = attrs.get("name") or attrs.get("title")
        file_type = _MEDIA_FILE_TYPES[type_]
        request = {"file_type": file_type, "srv_send_msg": False}
        if src.startswith("data:"):
            header, _, encoded = src.partition(",")
            if not header.endswith(";base64") or not encoded:
                raise ActionFailed(f"Invalid QQ media data for {type_} in {self.channel_id}")
            if not filename:
                filename = _MEDIA_FILENAMES[file_type]
                extension = guess_extension(header[5:].partition(";")[0])
                if extension:
                    filename = filename.partition(".")[0] + extension
            raw = base64.b64decode(encoded)
            if len(raw) > _MAX_INLINE_FILE_BYTES:
                result = await self._send_file_chunked(raw, file_type, filename)
            else:
                request.update(file_name=filename, file_data=encoded)
                result = await self.net.call_api("post", f"{self._endpoint}/files", request)
        else:
            if filename:
                request["file_name"] = filename
            request["url"] = src
            result = await self.net.call_api("post", f"{self._endpoint}/files", request)
        file_info = result.get("file_info") if isinstance(result, dict) else None
        if not isinstance(file_info, str) or not file_info:
            raise ActionFailed(f"QQ media upload failed for {type_} in {self.channel_id}")
        return result

    async def _send_file_chunked(self, raw: bytes, file_type: int, filename: str) -> dict:
        prepared = await self.net.call_api("post", f"{self._endpoint}/upload_prepare", {
            "file_type": file_type,
            "file_name": filename,
            "file_size": str(len(raw)),
            "md5": md5(raw).hexdigest(),
            "sha1": sha1(raw).hexdigest(),
            "md5_10m": md5(memoryview(raw)[:_MD5_10M_BYTES]).hexdigest(),
        })
        try:
            upload_id = prepared["upload_id"]
            block_size = int(prepared["block_size"])
            concurrency = max(1, int((prepared.get("upload_config") or {}).get("concurrency", 1)))
            parts = sorted(prepared["parts"], key=lambda part: int(part["index"]))

            # QQ plans can start at 0 or 1. The acknowledgement uses the server's index.
            first_index = int(parts[0]["index"]) if parts else 0
            chunks: list[tuple[int, str, memoryview]] = []
            offset = 0
            raw_view = memoryview(raw)
            for expected_index, part in enumerate(parts, start=first_index):
                index = int(part["index"])
                size = int(part.get("block_size") or block_size)
                url = part["presigned_url"]
                chunk = raw_view[offset:offset + size]
                if index != expected_index or size <= 0 or not chunk:
                    raise ValueError
                chunks.append((index, url, chunk))
                offset += len(chunk)
            if first_index not in (0, 1) or (parts and offset != len(raw)):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ActionFailed(f"Invalid QQ upload plan for {self.channel_id}") from exc

        async def upload_part(index: int, url: str, chunk: memoryview) -> None:
            async with self.net.session.put(url, data=chunk) as response:
                response.raise_for_status()
            await self.net.call_api("post", f"{self._endpoint}/upload_part_finish", {
                "upload_id": upload_id,
                "part_index": index,
                "block_size": str(len(chunk)),
                "md5": md5(chunk).hexdigest(),
            })

        for start in range(0, len(chunks), concurrency):
            await asyncio.gather(*(upload_part(*part) for part in chunks[start:start + concurrency]))
        return await self.net.call_api("post", f"{self._endpoint}/files", {
            "upload_id": upload_id,
            "file_type": file_type,
            "file_name": filename,
            "srv_send_msg": False,
        })

    async def visit(self, element: RawElement):
        # The upstream encoder flattens a forward into many independent sends.
        # Fail before the first node so the caller can track each page it sends.
        if element.type == "message" and str(element.attrs.get("forward")).lower() == "true":
            raise ActionFailed("QQ group and private chats do not support merged forwards")
        if self._allow_markdown:
            return await super().visit(element)
        type_, attrs, children = element.type, element.attrs, element.children
        match type_:
            case "at":
                if attrs.get("name"):
                    self._append_content(f"@{attrs['name']}")
                elif attrs.get("type") == "all":
                    self._append_content("@全体成员")
                elif children:
                    await self.render(children)
                elif attrs.get("id"):
                    self._append_content(f"@{attrs['id']}")
                return
            case "a":
                href = str(attrs.get("href") or "")
                start = len(self.content)
                if children:
                    await self.render(children)
                label = self.content[start:].strip()
                if href and href not in label:
                    self._append_content(f" ({href})" if label else href)
                return
            case "blockquote":
                if self.content and not self.content.endswith("\n"):
                    self._append_content("\n")
                self.blockquote_depth += 1
                self.blockquote_line_start = True
                await self.render(children)
                if not self.content.endswith("\n"):
                    self._append_content("\n")
                self.blockquote_depth -= 1
                self.blockquote_line_start = True
                return
            case "markdown" | "qq:markdown" | "b" | "strong" | "i" | "em" | "u" | "ins" | "s" | "del" | "code" | "spl":
                await self.render(children)
                return
            case "button-group" | "qq:button-group":
                await self.render(children)
                return
            case "button" | "qq:button":
                if children:
                    await self.render(children)
                elif attrs.get("text"):
                    self._append_content(str(attrs["text"]))
                return
        await super().visit(element)

    async def flush(self):
        if (
            not self.content
            and not self.attachment
            and not self.rows
            and not self.ark_payload
            and not self.card_payload
        ):
            self.reset()
            return

        self.strip_buttons()
        event_id = None
        if self.referrer and bool(self.referrer.get("direct")) == self._direct:
            event_id = self.referrer.get("event_id")
        if self.reference:
            target = self._adapter.resolve_quote_index(self.channel_id, self.reference)
            message_reference = {"message_id": target}
        else:
            message_reference = None

        data: dict[str, Any] = {
            "message_reference": message_reference,
            "event_id": event_id,
            "content": self.content,
            "msg_type": 0,
        }
        if self.attachment:
            if not self.content:
                data["content"] = None
            data["media"] = {"file_info": self.attachment["file_info"]}
            data["msg_type"] = 7
        elif self.use_markdown:
            data["msg_type"] = 2
            del data["content"]
            data["markdown"] = {
                "content": self.content or " ",
                **(self.md_templates or {}),
            }
            if self.rows:
                data["keyboard"] = {"content": {"rows": self.export_buttons()}}
        if self.ark_payload:
            data["content"] = " "
            data.pop("markdown", None)
            data.update(self.ark_payload)
        elif self.card_payload:
            data["content"] = " "
            data.pop("markdown", None)
            data.update(self.card_payload)

        token, msg_seq = self._adapter.reserve_reply_token(self.channel_id, self._direct, self.referrer)
        msg_id = token.msg_id
        data.update(msg_id=msg_id, msg_seq=msg_seq)
        try:
            try:
                resp = await self.net.call_api("post", f"{self._endpoint}/messages", remove_empty(data))
            except AuditException as exc:
                audit_res = await exc.get_audit_result()
                if not audit_res or not audit_res.message_id:
                    raise ActionFailed(f"QQ message audit rejected in {self.channel_id}") from exc
                resp = {"id": audit_res.message_id}
            sent_id = resp.get("id") if isinstance(resp, dict) else None
            if not isinstance(sent_id, str) or not sent_id.strip():
                raise ActionFailed(f"QQ message.create response has no message id for {self.channel_id}")
            token.used += 1
        finally:
            token.pending -= 1
            self.reset()

        referrer = {
            "event_id": event_id,
            "msg_id": msg_id,
            "msg_seq": msg_seq,
            "direct": self._direct,
        }
        ref_idx = None
        if isinstance(resp.get("ext_info"), dict):
            ref_idx = resp["ext_info"].get("ref_idx")
            if ref_idx:
                referrer["ref_idx"] = ref_idx

        self._adapter.record_sent_message(
            sent_id=sent_id,
            ref_idx=ref_idx,
            channel_id=self.channel_id,
            content=self._raw_content,
            login=self.login,
            referrer=referrer,
        )
        self.results.append(MessageObject(sent_id, self._raw_content, referrer=referrer))


class _ShutdownDuringLogin(Exception):
    """End the connection attempt without entering the failed-login retry delay."""


class _WatchedGateway:
    """Bound the wait for each frame, including heartbeat acknowledgements."""

    def __init__(self, session):
        self.session = session

    def ws_connect(self, url, **kwargs):
        from aiohttp import ClientWSTimeout

        kwargs["timeout"] = ClientWSTimeout(ws_receive=180, ws_close=10)
        return self.session.ws_connect(url, **kwargs)


class QQBotBoundaryAdapter(QQBotWebsocketAdapter):
    """QQ official bot WebSocket boundary for ``otae-bot``."""

    config: QQBotBoundaryConfig

    def __init__(self, config: QQBotBoundaryConfig):
        if isinstance(config.intent, dict):
            config.intent = Intents(**config.intent)
        super().__init__(config)
        self._qq_login: Login | None = None
        self._guild_login: Login | None = None
        self._reply_tokens: OrderedDict[tuple[str, bool], deque[_ReplyToken]] = OrderedDict()
        self._retired_tokens: OrderedDict[tuple[str, bool, str], None] = OrderedDict()
        self._quotes: OrderedDict[tuple[str, str], MessageObject] = OrderedDict()
        self._quote_indices: dict[tuple[str, str], str] = {}
        self._guild_message_get = self.routes[Api.MESSAGE_GET.value]
        self.route(Api.MESSAGE_CREATE)(self._message_create)
        self.route(Api.MESSAGE_GET)(self._message_get)

    def ensure(self, platform: str, self_id: str) -> bool:
        if platform == "qqguild" and not self.config.enable_guild_login:
            return False
        return super().ensure(platform, self_id)

    def _get_login(self, self_id: str, is_guild: bool) -> Login:
        target = self._guild_login if is_guild else self._qq_login
        if target is not None and (not self_id or target.id == self_id):
            return target
        return super()._get_login(self_id, is_guild)

    async def refresh_login(self, profile: dict):
        user = decode_user(profile)
        user.is_bot = True
        login = Login(
            sn=0,
            status=LoginStatus.ONLINE,
            adapter="qqbot",
            platform="qq",
            user=user,
            features=list(BOUNDARY_QQ_FEATURES),
        )
        previous = next((lg for lg in self.logins if lg.id == login.id and lg.platform == "qq"), None)
        if previous:
            previous.user = login.user
            previous.status = LoginStatus.ONLINE
            previous.features = list(BOUNDARY_QQ_FEATURES)
            login = previous
            event_type = EventType.LOGIN_UPDATED
        else:
            self.logins.append(login)
            self.bot_id_mapping[login.id] = self.app_id
            event_type = EventType.LOGIN_ADDED
        self._qq_login = login
        await self.server.post(Event(event_type, datetime.now(), login))

        guild_login = Login(
            sn=1,
            status=LoginStatus.ONLINE,
            adapter="qqbot",
            platform="qqguild",
            user=user,
            features=QQ_GUILD_FEATURES.copy(),
        )
        self._guild_login = guild_login
        if self.config.enable_guild_login:
            prev_guild = next((lg for lg in self.logins if lg.id == guild_login.id and lg.platform == "qqguild"), None)
            if prev_guild:
                prev_guild.user = guild_login.user
                prev_guild.status = LoginStatus.ONLINE
                guild_login = prev_guild
                guild_event_type = EventType.LOGIN_UPDATED
            else:
                self.logins.append(guild_login)
                self.bot_id_mapping[guild_login.id] = self.app_id
                guild_event_type = EventType.LOGIN_ADDED
            self._guild_login = guild_login
            await self.server.post(Event(guild_event_type, datetime.now(), guild_login))
        return login, guild_login

    async def connection_daemon(self, manager, session, url, shard):
        gateway = _WatchedGateway(session)
        logger.info("[qq-watch] monitoring shard {} with 180s receive timeout", shard)
        while not manager.status.exiting:
            try:
                await super().connection_daemon(manager, gateway, url, shard)
            except _ShutdownDuringLogin:
                connection = self.connections.pop(shard, None)
                if connection is not None:
                    await connection.close()
                return
            if manager.status.exiting:
                return
            logger.warning("[qq-watch] gateway stopped, retrying shard {} in 5 minutes", shard)
            try:
                await asyncio.wait_for(manager.status.wait_for_sigexit(), timeout=300)
            except TimeoutError:
                continue
            return

    async def _authenticate(self, shard):
        login = asyncio.create_task(super()._authenticate(shard))
        stopping = asyncio.create_task(self.manager.status.wait_for_sigexit())
        try:
            done, _ = await asyncio.wait((login, stopping), timeout=90, return_when=asyncio.FIRST_COMPLETED)
            if stopping in done:
                raise _ShutdownDuringLogin
            if not done:
                raise TimeoutError
            ready = login.result()
        except TimeoutError:
            logger.warning("[qq-watch] authentication timeout on shard {}", shard)
            return False
        finally:
            login.cancel()
            stopping.cancel()
            await asyncio.gather(login, stopping, return_exceptions=True)
        if ready:
            logger.info("[qq-watch] authenticated shard {}", shard)
        return ready

    async def message_receive(self, shard):
        try:
            async for event in super().message_receive(shard):
                yield event
        except TimeoutError:
            # Returning completes the receiver task and triggers the adapter's reconnect policy.
            logger.warning("[qq-watch] no gateway frames for 180s on shard {}, reconnecting", shard)

    async def message_handle(self, shard: tuple[int, int]):
        async for connection, data in self.message_receive(shard):
            if data["op"] != Opcode.DISPATCH:
                logger.debug(f"received other payload: {data}")
                continue
            payload = Payload(**data)
            connection.sequence = payload.sequence  # type: ignore

            event_type = payload.type
            if not event_type:
                return
            login = self._qq_login
            guild_login = self._guild_login
            if login is None:
                continue
            if event_type.startswith("MESSAGE_AUDIT_"):
                audit_result.add_result(payload.data)
            handler = event_handlers.get(event_type)
            event = None
            if handler:
                try:
                    incoming = payload
                    if event_type in _GROUP_C2C_MESSAGE_EVENTS and payload.data.get("message_type") == 103:
                        # Decode the reply below using our conversation-scoped cache.
                        # The upstream handler uses a process-wide quote cache.
                        incoming = replace(payload, d={**payload.data, "message_type": 0})
                    event = await handler(login, guild_login, self, incoming)
                    if event and event_type in _GROUP_C2C_MESSAGE_EVENTS and event.type == EventType.MESSAGE_CREATED:
                        self.normalize_inbound_message(event, payload)
                        self.record_inbound_event(event, payload)
                except (ExitState, asyncio.CancelledError):
                    raise
                except Exception as exc:
                    logger.error("Failed to handle QQ event {}: {}", event_type, type(exc).__name__)
                    continue
            if not event:
                if not self.config.enable_guild_login:
                    continue
                event = Event(EventType.INTERNAL, datetime.now(), guild_login or login)
            if event.login is guild_login and not self.config.enable_guild_login:
                continue
            event._type = event_type
            event._data = payload.data
            await self.server.post(event)

    def record_inbound_event(self, event: Event, payload: Payload) -> None:
        """Record reply credentials from the gateway in their original conversation."""
        raw = payload.data
        channel = event.channel
        if channel is None or event.message is None:
            return
        msg_id = str(raw.get("id") or event.message.id or "")
        if not msg_id.strip():
            return
        key = (channel.id, channel.type == ChannelType.DIRECT)
        now = monotonic()
        bucket = self._prune_channel_tokens(key, now)
        if (*key, msg_id) in self._retired_tokens or any(token.msg_id == msg_id for token in bucket):
            return
        bucket.append(_ReplyToken(msg_id=msg_id, received_at=now))
        if len(bucket) > _MAX_TOKENS_PER_CHANNEL:
            self._retire_token(key, bucket.popleft())
        if ref_idx := _parse_scene_ext(raw).get("msg_idx"):
            message = event.message
            self._cache_quote(channel.id, ref_idx, replace(
                message,
                channel=message.channel or channel,
                guild=message.guild or event.guild,
                member=message.member or event.member,
                user=message.user or event.user,
                created_at=message.created_at or event.timestamp,
                referrer=message.referrer or event.referrer,
            ))

    def _retire_token(self, key: tuple[str, bool], token: _ReplyToken) -> None:
        self._retired_tokens[(*key, token.msg_id)] = None
        if len(self._retired_tokens) > _MAX_RETIRED_TOKENS:
            self._retired_tokens.popitem(last=False)

    def _prune_channel_tokens(self, key: tuple[str, bool], now: float) -> deque[_ReplyToken]:
        bucket = self._reply_tokens.get(key)
        if bucket is None:
            bucket = deque()
            self._reply_tokens[key] = bucket
            if len(self._reply_tokens) > _MAX_TRACKED_CHANNELS:
                old_key, old_bucket = self._reply_tokens.popitem(last=False)
                for token in old_bucket:
                    self._retire_token(old_key, token)
        else:
            self._reply_tokens.move_to_end(key)
        window = max(1, int(self.config.reply_window_seconds) - _REPLY_WINDOW_MARGIN_SECONDS)
        while bucket and now - bucket[0].received_at >= window:
            self._retire_token(key, bucket.popleft())
        return bucket

    def available_reply_token(
        self, channel_id: str, direct: bool, referrer: dict[str, Any] | None,
    ) -> _ReplyToken:
        key = (channel_id, direct)
        bucket = self._prune_channel_tokens(key, monotonic()) if key in self._reply_tokens else ()
        limit = max(1, int(self.config.max_replies_per_message))
        if direct:
            limit = min(limit, _MAX_PRIVATE_REPLIES)
        requested_id = (referrer or {}).get("msg_id")
        newest = None
        for token in reversed(bucket):
            if token.used + token.pending >= limit:
                continue
            if token.msg_id == requested_id:
                return token
            if newest is None:
                newest = token
        if newest is not None:
            return newest
        reason = "quota exhausted" if bucket else "missing or expired token"
        logger.warning("QQ passive reply blocked: {} (direct={}, limit={})", reason, direct, limit)
        raise ActionFailed(f"QQ passive reply unavailable: {reason}")

    def reserve_reply_token(
        self, channel_id: str, direct: bool, referrer: dict[str, Any] | None,
    ) -> tuple[_ReplyToken, int]:
        """Reserve a slot and sequence together before yielding to HTTP."""
        token = self.available_reply_token(channel_id, direct, referrer)
        seq = token.next_seq
        token.next_seq += 1
        token.pending += 1
        return token, seq

    def _cache_quote(self, channel_id: str, ref_idx: str, message: MessageObject) -> None:
        key = (channel_id, ref_idx)
        if previous := self._quotes.pop(key, None):
            self._quote_indices.pop((channel_id, previous.id), None)
        self._quotes[key] = message
        self._quote_indices[channel_id, message.id] = ref_idx
        if len(self._quotes) > _MAX_QUOTE_CACHE:
            (old_channel, old_ref), old_message = self._quotes.popitem(last=False)
            old_key = (old_channel, old_message.id)
            if self._quote_indices.get(old_key) == old_ref:
                self._quote_indices.pop(old_key)

    def record_sent_message(
        self,
        *,
        sent_id: str,
        ref_idx: str | None,
        channel_id: str,
        content: str,
        login: Login,
        referrer: dict[str, Any],
    ) -> None:
        if not isinstance(ref_idx, str) or not ref_idx:
            return
        channel_type = ChannelType.DIRECT if channel_id.startswith("private:") else ChannelType.TEXT
        self._cache_quote(channel_id, ref_idx, MessageObject(
            sent_id,
            content,
            channel=Channel(channel_id, channel_type),
            user=login.user or User(login.id),
            created_at=datetime.now(timezone.utc),
            referrer=referrer,
        ))

    def resolve_quote_index(self, channel_id: str, message_id: str) -> str:
        return self._quote_indices.get((channel_id, message_id), message_id)

    async def _message_get(self, request: Request) -> MessageObject:
        if request.platform == "qqguild":
            return await self._guild_message_get(request)
        channel_id = request.params["channel_id"]
        message_id = request.params["message_id"]
        ref_idx = self.resolve_quote_index(channel_id, message_id)
        if cached := self._quotes.get((channel_id, ref_idx)):
            return cached
        raise NotFoundException(f"QQ message {message_id} is not cached in {channel_id}")

    def normalize_inbound_message(self, event: Event, payload: Payload) -> None:
        """Update typed elements in place while keeping MessageObject metadata."""
        message = event.message
        if message is None:
            return
        raw = payload.data
        elements = list(message.message)
        quote_pos = next((i for i, el in enumerate(elements) if isinstance(el, Quote)), None)
        existing = elements[quote_pos] if quote_pos is not None else None
        ref_idx = _parse_scene_ext(raw).get("ref_msg_idx")
        children = list(existing.children) if existing else []
        if raw.get("message_type") == 103:
            wire_elements = raw.get("msg_elements") or []
            wire_quote = wire_elements[0] if wire_elements and isinstance(wire_elements[0], dict) else {}
            ref_idx = wire_quote.get("msg_idx") or ref_idx
            if not children:
                author = wire_quote.get("author") or {}
                if author_id := author.get("id") or author.get("username"):
                    children.append(Author(author_id, author.get("username")))
                children.extend(decode_segments(wire_quote))
        ref_idx = ref_idx or (existing.id if existing else None)
        changed = False
        if ref_idx:
            channel_id = event.channel.id if event.channel else ""
            index = self.resolve_quote_index(channel_id, ref_idx)
            cached = self._quotes.get((channel_id, index))
            if cached is not None:
                ref_idx = cached.id
                body = [el for el in cached.message if not isinstance(el, (Quote, Author))]
                if not any(not isinstance(el, Author) for el in children):
                    children.extend(body)
                if cached.user:
                    children = [el for el in children if not isinstance(el, Author)]
                    children.insert(0, Author(cached.user.id, cached.user.name, cached.user.avatar))
            # QQ can emit GROUP_AT_MESSAGE_CREATE for a quote alone. The upstream
            # handler prepends At(bot) even in that case. Keep any real mention
            # decoded from the body or identified by the gateway.
            if payload.type == "GROUP_AT_MESSAGE_CREATE" and elements and isinstance(elements[0], At):
                author_id = next((el.id for el in children if isinstance(el, Author)), None)
                mentions_bot = any(
                    mention.get("is_you") or mention.get("id") == event.login.id
                    for mention in raw.get("mentions") or () if isinstance(mention, dict)
                )
                if elements[0].id == event.login.id and author_id in (None, event.login.id) and not mentions_bot:
                    elements.pop(0)
                    if quote_pos is not None:
                        quote_pos -= 1
                    changed = True
            quote = Quote(ref_idx, forward=existing.forward if existing else None, content=children)
            if quote_pos is None:
                elements.insert(0, quote)
                changed = True
            elif quote.id != existing.id or quote.children != existing.children:
                elements[quote_pos] = quote
                changed = True

        if _strip_leading_text_whitespace(elements, str(event.login.id or "")) or changed:
            message.message = elements

    async def _message_create(self, request: Request) -> list[MessageObject]:
        login = self._get_login(request.self_id, request.platform == "qqguild")
        content = request.params["content"]
        channel_id = request.params["channel_id"]
        referrer = request.params.get("referrer")
        if login.platform == "qqguild":
            encoder = QQGuildMessageEncoder(login, self, channel_id, referrer)
            await encoder.send(content)
            return encoder.results

        encoder = _BoundaryQQGroupEncoder(self, login, channel_id, referrer)
        await encoder.send(content)
        if content and content.strip() and not encoder.results:
            raise ActionFailed(f"QQ message.create returned no sent message for {channel_id}")
        return encoder.results
