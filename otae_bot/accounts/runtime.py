"""Runtime account registry for Entari scheduled/background tasks.

Every online account is kept by (platform, self_id): the same user id on two
platforms is two accounts. ``get_account()`` is the most recent login that is
still online, on any platform; background senders pick by group or by the
target's platform instead (``otae_bot.delivery``). Which groups each account is in
comes from Satori ``guild.list``; it is fetched on login, refreshed by callers
when older than ``GUILD_REFRESH_SECONDS`` and again after a failed send.
"""

from __future__ import annotations

import asyncio
from time import monotonic
from typing import Any

from arclet.entari import Account
from arclet.letoderea import ExitState
from loguru import logger
from satori.exception import NotFoundException

from otae_bot.config.core import AccountProfile
from otae_bot.config.settings import core_settings

GUILD_REFRESH_SECONDS = 15 * 60
GUILD_LIST_TIMEOUT_SECONDS = 15
# A forced guild.list after a failed send, at most this often per account.
GUILD_RETRY_REFRESH_SECONDS = 60

AccountKey = tuple[str, str]
_DEFAULT_PROFILE = AccountProfile()

_accounts: dict[AccountKey, Account] = {}
_guilds: dict[AccountKey, frozenset[str]] = {}
_guilds_at: dict[AccountKey, float] = {}
_guild_locks: dict[AccountKey, asyncio.Lock] = {}
_guild_list_unsupported: set[AccountKey] = set()
_background: set[asyncio.Task] = set()


def account_id(account: Any) -> str:
    """The account's user id, for logs and Satori targets; not unique across platforms."""
    return str(getattr(account, "self_id", "") or getattr(account, "id", "") or "")


def account_key(account: Any) -> AccountKey:
    """What identifies an account here: its platform and its user id."""
    return str(getattr(account, "platform", "") or ""), account_id(account)


def account_profile(account: Any) -> AccountProfile:
    """Capability profile configured for ``account`` under ``otae.accounts``.

    Matches ``platform:self_id`` first, then bare ``self_id``. Unlisted accounts
    get the default profile.
    """
    platform, self_id = account_key(account)
    if not self_id:
        return _DEFAULT_PROFILE
    qualified = f"{platform}:{self_id}"
    bare_match: AccountProfile | None = None
    for entry in core_settings().accounts:
        configured = entry.id.strip()
        if not configured:
            continue
        if configured == qualified:
            return entry
        if bare_match is None and configured == self_id:
            bare_match = entry
    return bare_match or _DEFAULT_PROFILE


def supports_qr_login(account: Account) -> bool:
    """An account override can disable QR login, never grant it to another transport."""
    features = getattr(getattr(account, "self_info", None), "features", None) or ()
    return "otae.qr-login" in features and account_profile(account).qr_login != "deny"

def accepts_proactive(account: Any) -> bool:
    """Whether proactive messages may be sent through ``account``.

    Controlled by ``otae.accounts[].proactive``. Replies inside a command are
    not affected; only ``otae_bot.delivery`` checks this.
    """
    return account_profile(account).proactive


def set_account(account: Account) -> None:
    key = account_key(account)
    # Re-inserting moves it last: the latest login is the default account.
    if _accounts.pop(key, None) is not account:
        _guild_list_unsupported.discard(key)
        _guilds_at.pop(key, None)
        _guild_locks.pop(key, None)
    _accounts[key] = account


def clear_account(account: Any = None) -> None:
    """Forget one account that went offline (by its platform and id), or every account."""
    key = None if account is None else account_key(account)
    for table in (_accounts, _guilds, _guilds_at, _guild_locks):
        if key is None:
            table.clear()
        else:
            table.pop(key, None)
    if key is None:
        _guild_list_unsupported.clear()
    else:
        _guild_list_unsupported.discard(key)


def get_account() -> Account | None:
    return next(reversed(_accounts.values()), None)


def get_bots() -> list[Account]:
    """Every online account, the default one first."""
    return list(reversed(_accounts.values()))


def known_guilds(account: Any) -> frozenset[str] | None:
    """The groups this account is in, or None before guild.list has answered."""
    return _guilds.get(account_key(account))


def get_bots_for_guild(guild_id: str) -> list[Account]:
    """Online accounts known to be in the group that take proactive messages, default one first."""
    return [
        bot for bot in get_bots()
        if str(guild_id) in (known_guilds(bot) or ()) and accepts_proactive(bot)
    ]


def proactive_bots() -> list[Account]:
    """Every online account that takes proactive messages, the default one first."""
    return [bot for bot in get_bots() if accepts_proactive(bot)]


def get_bot_for_guild(guild_id: str) -> Account | None:
    bots = get_bots_for_guild(guild_id)
    return bots[0] if bots else None


def forget_guild(account: Any, guild_id: str) -> None:
    """The account turned out not to be in the group; skip it until the next listing."""
    key = account_key(account)
    if key in _guilds:
        _guilds[key] = _guilds[key] - {str(guild_id)}


async def refresh_guilds(account: Any = None, *, max_age: float = 0.0) -> None:
    """List groups for one account or every online one; skip listings newer than max_age."""
    targets = [account] if account is not None else get_bots()
    await asyncio.gather(*(_refresh_guilds(target, max_age) for target in targets))


def schedule_guild_refresh(account: Any) -> None:
    """Fetch the account's groups in the background, e.g. right after login."""
    task = asyncio.get_running_loop().create_task(refresh_guilds(account, max_age=GUILD_RETRY_REFRESH_SECONDS))
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _refresh_guilds(account: Any, max_age: float) -> None:
    key = account_key(account)
    name = f"{key[0]}:{key[1]}"
    requested = monotonic()
    lock = _guild_locks.setdefault(key, asyncio.Lock())
    async with lock:
        if _accounts.get(key) is not account:
            return
        # A listing that finished while this call waited for the lock is fresh enough.
        listed_at = _guilds_at.get(key)
        if listed_at is not None and (listed_at >= requested or requested - listed_at < max_age):
            return
        if key in _guild_list_unsupported:
            return
        try:
            guilds = await asyncio.wait_for(_list_guilds(account), GUILD_LIST_TIMEOUT_SECONDS)
        except (ExitState, asyncio.CancelledError):
            raise
        except (NotFoundException, NotImplementedError):
            if _accounts.get(key) is account:
                _guild_list_unsupported.add(key)
                _guilds_at[key] = monotonic()
                _guilds.setdefault(key, frozenset())
                logger.info(f"[runtime] account {name} does not support guild.list; skipping further listings")
            return
        except Exception as exc:  # noqa: BLE001 - Keep the previous listing; retry after max_age.
            logger.warning(f"[runtime] guild.list failed for account {name}: {type(exc).__name__}: {exc}")
            guilds = None
        if _accounts.get(key) is not account:
            return  # The listing belongs to a disconnected or replaced account.
        _guilds_at[key] = monotonic()
        if guilds is not None:
            _guilds[key] = guilds
            logger.info(f"[runtime] account {name} is in {len(guilds)} groups")


async def _list_guilds(account: Any) -> frozenset[str]:
    # Every page; GUILD_LIST_TIMEOUT_SECONDS bounds an adapter that never stops paging.
    return frozenset([str(guild.id) async for guild in account.protocol.guild_list() if getattr(guild, "id", None)])
