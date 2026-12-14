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
  same channel when one exists.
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

from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import monotonic
from typing import Any

from loguru import logger
from satori import Api, At, Author, EventType, Quote, Text
from satori.adapters.qq.audit_store import audit_result
from satori.adapters.qq.events import event_handlers
from satori.adapters.qq.exception import AuditException
from satori.exception import ActionFailed
from satori.adapters.qq.message import (
    IDX_MAPPING,
    MESSAGE_MAPPING,
    QQGroupMessageEncoder,
    QQGuildMessageEncoder,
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
from satori.model import Channel, ChannelType, Event, Login, LoginStatus, MessageObject, User
from satori.parser import Element as RawElement
from satori.parser import parse
from satori.server.model import Request

__all__ = [
    "BOUNDARY_QQ_FEATURES",
    "QQBotBoundaryAdapter",
    "QQBotBoundaryConfig",
    "default_qq_intents",
]

# Same as upstream QQ_FEATURES minus the unimplemented upload.create.
BOUNDARY_QQ_FEATURES = ("message.create", "message.delete", "login.get", "user.channel.create")

_DEFAULT_MAX_REPLIES = 5
_DEFAULT_REPLY_WINDOW_SECONDS = 3600
_REPLY_WINDOW_MARGIN_SECONDS = 30
_MAX_TOKENS_PER_CHANNEL = 24
_MAX_TRACKED_CHANNELS = 1024
_MAX_SENT_REF_CACHE = 2048
_GROUP_C2C_MESSAGE_EVENTS = frozenset({
    "GROUP_AT_MESSAGE_CREATE",
    "GROUP_MESSAGE_CREATE",
    "C2C_MESSAGE_CREATE",
})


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
    msg_scene: dict[str, Any] = field(default_factory=dict)
    direct: bool = False
    used: int = 0
    next_seq: int = 1


@dataclass(frozen=True)
class _SentRecord:
    msg_id: str
    author_id: str
    author_name: str | None
    content: str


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


def _raw_to_element(node: RawElement) -> Element:
    """Convert a parsed ``satori.parser.Element`` back into a typed Satori element."""
    children = [_raw_to_element(child) for child in node.children]
    if node.type == "text":
        return Text(str(node.attrs.get("text", "")))
    if node.type == "quote":
        attrs = dict(node.attrs)
        quote_id = str(attrs.pop("id", "") or "")
        return Quote(quote_id, content=children, **{k: v for k, v in attrs.items() if v is not None})
    if node.type == "at":
        attrs = dict(node.attrs)
        return At(
            id=attrs.get("id"),
            name=attrs.get("name"),
            role=attrs.get("role"),
            type=attrs.get("type"),
        )
    if node.type == "author":
        attrs = dict(node.attrs)
        return Author(
            id=str(attrs.get("id", "") or ""),
            name=attrs.get("name"),
            avatar=attrs.get("avatar"),
        )
    from satori.element import Custom

    return Custom(node.type, dict(node.attrs), children)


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

    async def send_file(self, type_: str, attrs: dict) -> dict:
        """Upload media and raise on failure instead of returning None and dropping it."""
        result = await super().send_file(type_, attrs)
        if not result:
            raise ActionFailed(f"QQ media upload failed for {type_} in {self.channel_id}")
        return result

    async def visit(self, element: RawElement):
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
        event_id = self.referrer.get("event_id") if self.referrer else None
        token = self._adapter.pick_reply_token(self.channel_id, self.referrer)
        if token is not None:
            msg_id: str | None = token.msg_id
            msg_seq: int = token.next_seq
            msg_scene = token.msg_scene
        else:
            msg_id = self.referrer.get("msg_id") if self.referrer else None
            raw_seq = self.referrer.get("msg_seq") if self.referrer else None
            msg_seq = (raw_seq + 1) if isinstance(raw_seq, int) and raw_seq >= 0 else 1
            msg_scene = self.referrer.get("msg_scene", {}) if self.referrer else {}

        exts = msg_scene.get("ext", []) if isinstance(msg_scene, dict) else []
        refidx = {k: v for k, _, v in (ext.partition("=") for ext in exts if isinstance(ext, str))}.get("msg_idx", "")
        if self.reference:
            target_ref = (
                self.reference
                if self.reference.startswith("REFIDX")
                else IDX_MAPPING.get(self.reference) or refidx or self.reference
            )
            message_reference = {"message_id": target_ref}
        else:
            message_reference = None

        data: dict[str, Any] = {
            "message_reference": message_reference,
            "event_id": event_id,
            "msg_id": msg_id,
            "msg_seq": msg_seq,
            "content": self.content,
            "msg_type": 0,
        }
        if self.attachment:
            if not self.content:
                data["content"] = None
            data["media"] = self.attachment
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

        if self.channel_id.startswith("private:") or (self.referrer and self.referrer.get("direct", False)):
            endpoint = f"v2/users/{self.channel_id.split(':', 1)[-1]}/messages"
        else:
            endpoint = f"v2/groups/{self.channel_id}/messages"

        try:
            resp = await self.net.call_api("post", endpoint, remove_empty(data))
        except AuditException as exc:
            audit_res = await exc.get_audit_result()
            if not audit_res or not audit_res.message_id:
                self.reset()
                raise ActionFailed(f"QQ message audit rejected in {self.channel_id}") from exc
            resp = {"id": audit_res.message_id}
        except Exception:
            self.reset()
            raise

        if token is not None:
            token.used += 1
            token.next_seq = msg_seq + 1

        referrer = self.referrer.copy() if self.referrer else {}
        referrer |= {
            "event_id": event_id,
            "msg_id": msg_id,
            "msg_seq": msg_seq,
        }
        ref_idx = None
        if isinstance(resp.get("ext_info"), dict):
            ref_idx = resp["ext_info"].get("ref_idx")
            if ref_idx:
                referrer["ref_idx"] = ref_idx

        sent_id = str(resp["id"])
        self._adapter.record_sent_message(
            sent_id=sent_id,
            ref_idx=ref_idx,
            channel_id=self.channel_id,
            content=self._raw_content,
            login=self.login,
            referrer=referrer,
        )
        self.results.append(MessageObject(sent_id, self._raw_content, referrer=referrer))
        self.reset()


class QQBotBoundaryAdapter(QQBotWebsocketAdapter):
    """QQ official bot WebSocket boundary for ``otae-bot``."""

    config: QQBotBoundaryConfig

    def __init__(self, config: QQBotBoundaryConfig):
        if isinstance(config.intent, dict):
            config.intent = Intents(**config.intent)
        super().__init__(config)
        self._qq_login: Login | None = None
        self._guild_login: Login | None = None
        self._reply_tokens: OrderedDict[str, deque[_ReplyToken]] = OrderedDict()
        self._sent_by_ref_idx: OrderedDict[str, _SentRecord] = OrderedDict()
        self.route(Api.MESSAGE_CREATE)(self._message_create)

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
                    event = await handler(login, guild_login, self, payload)
                except Exception as exc:  # noqa: BLE001
                    logger.exception(f"failed to handle event {event_type}: {exc!r}")
                    event = None
            if not event:
                if not self.config.enable_guild_login:
                    continue
                event = Event(EventType.INTERNAL, datetime.now(), guild_login or login)
            if event.login is guild_login and not self.config.enable_guild_login:
                continue
            if event_type in _GROUP_C2C_MESSAGE_EVENTS and event.type == EventType.MESSAGE_CREATED:
                self.record_inbound_event(event, payload)
                self.normalize_inbound_message(event, payload)
            event._type = event_type
            event._data = payload.data
            await self.server.post(event)

    def record_inbound_event(self, event: Event, payload: Payload) -> None:
        """Record an inbound message's ``msg_id`` as a fresh passive reply token for its channel."""
        raw = payload.data if isinstance(payload.data, dict) else {}
        channel_id = str(getattr(event.channel, "id", "") or "")
        msg_id = str(raw.get("id") or getattr(event.message, "id", "") or "")
        if not channel_id or not msg_id:
            return
        now = monotonic()
        bucket = self._prune_channel_tokens(channel_id, now)
        for existing in bucket:
            if existing.msg_id == msg_id:
                return
        bucket.append(
            _ReplyToken(
                msg_id=msg_id,
                received_at=now,
                msg_scene=raw.get("message_scene") if isinstance(raw.get("message_scene"), dict) else {},
                direct=payload.type == "C2C_MESSAGE_CREATE",
            )
        )
        while len(bucket) > _MAX_TOKENS_PER_CHANNEL:
            bucket.popleft()

    def _prune_channel_tokens(self, channel_id: str, now: float) -> deque[_ReplyToken]:
        bucket = self._reply_tokens.get(channel_id)
        if bucket is None:
            bucket = deque()
            self._reply_tokens[channel_id] = bucket
            while len(self._reply_tokens) > _MAX_TRACKED_CHANNELS:
                self._reply_tokens.popitem(last=False)
        else:
            self._reply_tokens.move_to_end(channel_id)
        window = max(60, int(self.config.reply_window_seconds) - _REPLY_WINDOW_MARGIN_SECONDS)
        while bucket and now - bucket[0].received_at > window:
            bucket.popleft()
        return bucket

    def pick_reply_token(self, channel_id: str, referrer: dict[str, Any] | None) -> _ReplyToken | None:
        """Pick an active reply token for ``channel_id``, rotating to a newer one when quota is full."""
        now = monotonic()
        bucket = self._prune_channel_tokens(channel_id, now)
        max_replies = max(1, int(self.config.max_replies_per_message))
        requested_id = str((referrer or {}).get("msg_id") or "")

        requested: _ReplyToken | None = None
        if requested_id:
            requested = next((tok for tok in bucket if tok.msg_id == requested_id), None)
            if requested is None:
                requested = _ReplyToken(
                    msg_id=requested_id,
                    received_at=now,
                    msg_scene=(referrer or {}).get("msg_scene") or {},
                    direct=bool((referrer or {}).get("direct", False)),
                )
                bucket.append(requested)
                while len(bucket) > _MAX_TOKENS_PER_CHANNEL:
                    bucket.popleft()

        if requested is not None and requested.used < max_replies:
            return requested

        # Prefer the newest token with remaining quota (e.g. a later step in a prompt dialog).
        for candidate in reversed(bucket):
            if candidate.used < max_replies:
                return candidate

        # All known tokens reached the nominal cap: still hand back the requested or newest
        # active token so developer-owner groups (50 replies) keep working while normal groups
        # receive QQ's real error code instead of a silent drop.
        if requested is not None:
            return requested
        return bucket[-1] if bucket else None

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
        """Remember ``ref_idx <-> sent_id`` so quoted replies to bot messages match and carry author."""
        if not ref_idx:
            return
        user = login.user or User(login.id)
        record = _SentRecord(msg_id=sent_id, author_id=user.id, author_name=user.name, content=content)
        self._sent_by_ref_idx[ref_idx] = record
        self._sent_by_ref_idx.move_to_end(ref_idx)
        while len(self._sent_by_ref_idx) > _MAX_SENT_REF_CACHE:
            self._sent_by_ref_idx.popitem(last=False)

        IDX_MAPPING[sent_id] = ref_idx
        channel_type = ChannelType.DIRECT if channel_id.startswith("private:") else ChannelType.TEXT
        MESSAGE_MAPPING[ref_idx] = MessageObject(
            sent_id,
            content,
            channel=Channel(channel_id, channel_type),
            user=user,
            created_at=datetime.now(timezone.utc),
            referrer=referrer,
        )

    def _resolve_ref_idx(self, ref_idx: str) -> tuple[str, str | None, str | None]:
        """Resolve a ``REFIDX_...`` to ``(unified_msg_id, author_id, author_name)``."""
        sent = self._sent_by_ref_idx.get(ref_idx)
        if sent is not None:
            return sent.msg_id, sent.author_id, sent.author_name
        cached = MESSAGE_MAPPING.get(ref_idx)
        if cached is not None:
            user = getattr(cached, "user", None)
            return str(cached.id), getattr(user, "id", None), getattr(user, "name", None)
        return ref_idx, None, None

    def normalize_inbound_message(self, event: Event, payload: Payload) -> None:
        """Synthesize/unify inbound ``<quote>`` from ``ref_msg_idx`` and strip leading reply whitespace."""
        if event.message is None:
            return
        raw = payload.data if isinstance(payload.data, dict) else {}
        ext = _parse_scene_ext(raw)
        ref_msg_idx = ext.get("ref_msg_idx")

        parsed = parse(event.message.content)
        elements = [_raw_to_element(node) for node in parsed]
        changed = False

        if ref_msg_idx:
            resolved_id, author_id, author_name = self._resolve_ref_idx(ref_msg_idx)
            quote_pos = next((i for i, el in enumerate(elements) if isinstance(el, Quote)), None)
            if quote_pos is not None:
                existing = elements[quote_pos]
                assert isinstance(existing, Quote)
                children = list(existing.children)
                has_author = any(isinstance(child, Author) and child.id for child in children)
                if author_id and not has_author:
                    children.insert(0, Author(author_id, author_name))
                if existing.id != resolved_id or len(children) != len(existing.children):
                    elements[quote_pos] = Quote(resolved_id, content=children)
                    changed = True
            else:
                quote_children: list[Element] = [Author(author_id, author_name)] if author_id else []
                elements.insert(0, Quote(resolved_id, content=quote_children))
                changed = True

        self_id = str(event.login.id or "")
        if _strip_leading_text_whitespace(elements, self_id):
            changed = True

        if changed:
            event.message = MessageObject.from_elements(event.message.id, elements)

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
