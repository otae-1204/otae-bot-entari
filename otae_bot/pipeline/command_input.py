"""Normalize quote metadata and spacing before Entari checks command prefixes."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace

from arclet.entari import MessageChain, Session
from arclet.entari.command import EntariCommands
from arclet.entari.config import EntariConfig
from arclet.entari.const import ITEM_MESSAGE_CONTENT, ITEM_MESSAGE_REPLY
from arclet.entari.message import Reply
from arclet.letoderea import Propagator, Subscriber
from loguru import logger
from satori import At, Author, ChannelType, MessageObject, Text, select

from otae_bot.pipeline.framework_hooks import attach_to_every_subscriber
from otae_bot.pipeline.quote_fallback import UnavailableMessage

QUOTE_AUTHOR_TIMEOUT = 5
# Alconna only splits on ASCII spaces. Some clients send NBSP or the CJK
# ideographic space between words, leaving "/zmd 回响" as one unmatched head.
COMMAND_SPACES = str.maketrans({" ": " ", "　": " "})


def reply_author_id(reply: Reply | None) -> str | None:
    if not reply or not reply.origin:
        return None
    author_id = getattr(reply.origin.user, "id", None)
    if not author_id:
        authors = select(reply.quote, Author)
        author_id = next((author.id for author in authors if author.id), None)
    return author_id


def looks_like_command(message: MessageChain, allow_skip: bool) -> bool:
    """Whether Entari's prefix check (``MessageJudges``) would let ``message`` through.

    Same rules as Entari 0.19.4 ``command.provider``: the configured nickname, then
    the configured prefixes (an empty prefix accepts everything); ``allow_skip`` is
    its ``ignore_prefix_filter`` result, by default "this is a private chat".
    """
    basic = EntariConfig.instance.basic
    prefixes, nickname = basic.prefix, basic.nickname
    if not prefixes and not nickname:
        return bool(message)
    if not message or not isinstance(message[0], Text):
        return False
    text = message[0].text.lstrip()
    if nickname and re.match(rf"^@?{re.escape(nickname)}[，,:\s]+", text):
        return True
    if not prefixes or any(not prefix or text.startswith(prefix) for prefix in prefixes):
        return True
    return allow_skip


async def resolve_reply_author(message: MessageChain, session: Session) -> Reply | None:
    reply = session.reply
    if not reply or not reply.origin or reply_author_id(reply) or not reply.quote.id or not reply.quote.children:
        return reply
    # LLOneBot can inline quote contents without an Author. Entari then skips
    # message.get, leaving origin.user empty. Query metadata only for commands.
    index = 0
    while index < len(message):
        element = message[index]
        if (isinstance(element, Text) and not element.text.strip()) or (isinstance(element, At) and element.id):
            index += 1
        else:
            break
    if not looks_like_command(MessageChain(message[index:]), session.channel.type == ChannelType.DIRECT):
        return reply
    try:
        origin = await asyncio.wait_for(
            session.account.protocol.message_get(session.channel.id, reply.quote.id), QUOTE_AUTHOR_TIMEOUT,
        )
    except Exception as error:  # noqa: BLE001 - Keep unresolved mentions; never log adapter bodies or credentials.
        logger.warning("[commands] quoted author lookup failed: {}", type(error).__name__)
        return reply
    if isinstance(origin, UnavailableMessage):
        return reply  # quote_fallback already logged the failed message.get
    if not isinstance(origin, MessageObject) or origin.id != reply.quote.id or not getattr(origin.user, "id", None):
        logger.warning("[commands] quoted author lookup returned missing or mismatched metadata")
        return reply
    # Retain the event's quoted text and images, even if message.get now returns
    # different content. Only the verified author metadata is supplemented.
    return Reply(reply.quote, replace(reply.origin, user=origin.user))


def strip_reply_mentions(message: MessageChain, reply: Reply | None, self_id: str) -> MessageChain | None:
    author_id = reply_author_id(reply)
    if not author_id:
        return None
    index = 0
    found_author = False
    while index < len(message):
        element = message[index]
        if isinstance(element, Text) and not element.text.strip():
            index += 1
        elif isinstance(element, At) and element.id in {author_id, self_id}:
            found_author |= element.id == author_id
            index += 1
        else:
            break
    # A mention to somebody else is an intentional recipient, not quote metadata.
    # Keep the original event, quoted content and all mentions in the body intact.
    if not found_author:
        return None
    cleaned = MessageChain(message[index:])
    if cleaned and isinstance(cleaned[0], Text):
        cleaned[0] = Text(cleaned[0].text.lstrip())
    return cleaned


async def normalize_quoted_command(message: MessageChain, session: Session):
    resolved = await resolve_reply_author(message, session)
    updates = {}
    if resolved is not session.reply:
        session.reply = resolved
        updates[ITEM_MESSAGE_REPLY] = resolved
        updates["is_reply_me"] = reply_author_id(resolved) == session.account.self_id
    cleaned = strip_reply_mentions(message, resolved, session.account.self_id)
    if cleaned is not None:
        updates[ITEM_MESSAGE_CONTENT] = cleaned
    return updates or None


def normalize_command_spaces(message: MessageChain):
    if not any(isinstance(element, Text) and element.text.translate(COMMAND_SPACES) != element.text for element in message):
        return None
    # Build a new chain: the session and other subscribers keep the original.
    return {ITEM_MESSAGE_CONTENT: MessageChain([
        Text(element.text.translate(COMMAND_SPACES)) if isinstance(element, Text) else element for element in message
    ])}


def normalize_group_mention(message: MessageChain, session: Session, is_notice_me: bool = False):
    """Let an addressed group command pass the normal prefix check on its own copy."""
    if not is_notice_me or session.channel.type == ChannelType.DIRECT:
        return None
    if not message or not isinstance(message[0], Text) or looks_like_command(message, allow_skip=False):
        return None
    text = message[0].text.lstrip()
    if not text:
        return None
    prefix = EntariConfig.instance.basic.prefix[0]
    return {ITEM_MESSAGE_CONTENT: MessageChain([Text(prefix + text), *message[1:]])}


def is_command_dispatcher(subscriber: Subscriber) -> bool:
    """The ``.commands`` listener that checks prefixes and dispatches every command."""
    target = subscriber.callable_target
    return getattr(target, "__func__", None) is EntariCommands.execute and isinstance(
        getattr(target, "__self__", None), EntariCommands)


class QuotedCommandMentions(Propagator):
    def compose(self):
        # MessageJudges checks / and other configured prefixes at priority 60.
        yield normalize_quoted_command, True, 50


class CommandSpaces(Propagator):
    def compose(self):
        # After quote mentions are stripped, so the cleaned chain is rewritten too.
        yield normalize_command_spaces, True, 55
        yield normalize_group_mention, True, 56


# Stateless, so one instance serves every dispatcher; keeping it referenced also keeps
# it visible to Subscriber.get_propagator (a WeakSet), which install relies on.
_NORMALIZERS = (QuotedCommandMentions(), CommandSpaces())


def install_command_input_normalizers():
    """Attach both normalizers to the command dispatcher, now and after ``.commands`` reloads."""
    removers = [
        attach_to_every_subscriber(
            type(normalizer),
            lambda subscriber, normalizer=normalizer: normalizer if is_command_dispatcher(subscriber) else None,
        )
        for normalizer in _NORMALIZERS
    ]

    def remove() -> None:
        for remover in removers:
            remover()

    return remove
