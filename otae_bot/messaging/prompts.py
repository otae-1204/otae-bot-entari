"""Ask the user of a session for the next message (multi-step dialogs)."""

from __future__ import annotations

import asyncio
from time import perf_counter

import aiohttp
from arclet.entari import MessageChain, MessageCreatedEvent, Session, Text
from arclet.entari.config import EntariConfig
from arclet.letoderea import defer, step_out
from arclet.letoderea.breakpoint import StepOut
from loguru import logger
from satori import ChannelType

from otae_bot.accounts.runtime import AccountKey, account_key, account_profile

_PromptScope = tuple[AccountKey, ChannelType, str, str]
_next_prompts: dict[_PromptScope, StepOut] = {}


def _prompt_scope(session: Session) -> _PromptScope | None:
    channel, user = session.event.channel, session.event.user
    if not channel or not user:
        return None
    return account_key(session.account), channel.type, channel.id, user.id


async def _prompt_next(session: Session, message: str, timeout: int) -> MessageChain | None:
    key = _prompt_scope(session)
    if key is None:
        return None
    prefixes = tuple(prefix for prefix in EntariConfig.instance.basic.prefix if prefix)

    async def waiter(content: MessageChain, candidate_session: Session):
        if _next_prompts.get(key) is not step or _prompt_scope(candidate_session) != key:
            return None
        # A new command can replace this menu and must reach the dispatcher.
        if content and isinstance(content[0], Text) and content[0].text.lstrip().startswith(prefixes):
            return None
        return content

    waiter.__annotations__ = {"content": MessageChain, "candidate_session": Session}
    step = step_out(MessageCreatedEvent, waiter, block=False, priority=15)
    previous = _next_prompts.get(key)
    _next_prompts[key] = step
    if previous is not None:
        previous.dispose()
    try:
        await session.send(message)
        if _next_prompts.get(key) is not step:
            return None
        return await step.wait(timeout=timeout)
    except asyncio.CancelledError:
        task = asyncio.current_task()
        if _next_prompts.get(key) is step or (task is not None and task.cancelling()):
            raise
        return None  # Replaced by a newer menu in the same conversation.
    finally:
        if _next_prompts.get(key) is step:
            del _next_prompts[key]
        step.dispose()


async def prompt(session: Session, message: str, timeout: int = 60):
    """``session.prompt`` (sends 等待超时 on timeout), retried once if sending dropped early."""
    started = perf_counter()
    try:
        return await session.prompt(message, timeout=timeout)
    except aiohttp.ClientConnectionError:
        if perf_counter() - started >= 5:
            raise
        logger.warning("[entari] prompt message connection interrupted; retrying once")
        await asyncio.sleep(0.25)
        return await session.prompt(message, timeout=timeout)


async def prompt_silently(session: Session, message: str, timeout: int = 60):
    """Wait for a reply using the account's configured mode, without a timeout notice."""
    if account_profile(session.account).quote_reply == "next":
        return await _prompt_next(session, message, timeout)

    sent_messages = await session.send(message)
    message_ids = {
        str(item.id)
        for item in sent_messages or ()
        if getattr(item, "id", None) is not None
    }

    async def waiter(content: MessageChain, candidate_session: Session):
        quote_id = str(getattr(getattr(candidate_session.event, "quote", None), "id", "") or "")
        if not quote_id or quote_id not in message_ids:
            return None
        if session.event.user and session.event.user.id == candidate_session.event.user.id:
            if candidate_session.event.channel.type == ChannelType.DIRECT:
                return content
            if session.event.channel and candidate_session.event.channel.id == session.event.channel.id:
                return content

    waiter.__annotations__ = {"content": MessageChain, "candidate_session": Session}
    step = step_out(MessageCreatedEvent, waiter, block=False, priority=15)
    defer(step.dispose)
    return await step.wait(timeout=timeout)
