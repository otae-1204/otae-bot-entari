"""Shared registry that lets ``/ak 签到`` and ``/ef 签到`` sign the other game too.

Each game plugin owns its own database, credential decryption and HTTP client.
Importing another plugin's ``handlers`` module would re-run its command
registration and initialization as a side effect, so a game instead registers a
small capability object while it loads.  After a game command signed its own
roles, it walks this registry for the *other* games the user has bound.
Nothing here sends a message or finishes a matcher: the caller renders and
delivers (see :mod:`otae_bot.hypergryph.attendance_delivery`), which keeps the loop
testable without an Entari session.

This is shared code, so it must never import ``plugins.*`` — that dependency
direction is enforced by ``tests/test_architecture.py``.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from arclet.entari.event.plugin import PluginUnloaded
from arclet.letoderea import ExitState
from loguru import logger

# Outcome states.  ``SIGNED`` means the game ran and produced its own result
# (the card may still contain per-role failures); the other states explain why a
# game produced nothing at all.
SIGNED = "signed"
UNBOUND = "unbound"
DISABLED = "disabled"
UNAVAILABLE = "unavailable"
FAILED = "failed"

# Known games in execution order, with the label shown in notices.  A game
# missing here still runs, after the known ones, under its own id.
GAME_ORDER: tuple[str, ...] = ("endfield", "arknights")
GAME_LABELS: dict[str, str] = {
    "endfield": "终末地",
    "arknights": "明日方舟",
}

FAILURE_RETRY_MESSAGE = "签到失败，请稍后重试"


def game_label(game: str) -> str:
    return GAME_LABELS.get(game, game)


@dataclass(frozen=True, slots=True)
class AttendanceResult:
    """One game's whole run: a card, its text fallback, or a failure reason.

    ``ok=False`` marks a game-level failure whose ``text`` is safe to show in
    chat (a missing key, an unreachable API, a storage fault).  Individual
    characters that failed are reported inside the card instead.
    """

    png: bytes | None = None
    text: str = ""
    ok: bool = True


@dataclass(frozen=True, slots=True)
class AttendanceOutcome:
    game: str
    label: str
    status: str
    text: str = ""
    png: bytes | None = None

    @property
    def has_card(self) -> bool:
        return self.status == SIGNED and self.png is not None


def signed_outcome(game: str, *, png: bytes | None, text: str) -> AttendanceOutcome:
    """The result of the game the user actually asked for."""
    return AttendanceOutcome(game, game_label(game), SIGNED, text, png)


@dataclass(frozen=True, slots=True)
class AutoSigninRole:
    """Lightweight bound-role descriptor exposed to the shared auto-signin scheduler.

    ``account_group`` is an opaque credential fingerprint (never a raw token) so
    the scheduler can group Endfield and Arknights roles that share one Hypergryph
    account and execute them back-to-back under a single cached signing context.
    """

    game: str
    role_key: str
    nickname: str
    server_label: str
    masked_uid: str
    account_group: str = ""
    path_domain: str = ""


@dataclass(frozen=True, slots=True)
class AutoSigninRoleOutcome:
    """Structured result of signing one role during a scheduled auto-signin run."""

    game: str
    role_key: str
    nickname: str
    server_label: str
    masked_uid: str
    status: str  # "success" | "already" | "failed"
    message: str = ""
    rewards_text: str = ""
    monthly_count: int | None = None
    error_kind: str = ""  # "" | "rate_limit" | "waf_405" | "auth_expired" | "busy" | "network" | "config" | "other"
    retry_after_seconds: float = 0.0
    card_data: dict[str, Any] = field(default_factory=dict)


def format_attendance_summary_text(
    status: str,
    *,
    rewards_text: str = "",
    monthly_count: int | None = None,
    message: str = "",
) -> str:
    """Format one role's single-line sign-in result summary for digests and logs."""
    if status == "success":
        text = f"签到成功（{rewards_text}）" if rewards_text else "签到成功"
        if monthly_count is not None:
            text += f"，本月累签 {monthly_count} 天"
        return text
    if status == "already":
        text = "今日已签到"
        if monthly_count is not None:
            text += f"，本月累签 {monthly_count} 天"
        return text
    return (message or "").strip() or "签到失败"


def serialize_attendance_card_data(
    item: Any,
    *,
    nickname: str = "",
    server_label: str = "",
    masked_uid: str = "",
) -> tuple[str, dict[str, Any]]:
    """Serialize a role result or rendered view item into reusable card payload JSON."""
    rewards_list = getattr(item, "rewards", ()) or ()
    rewards_text = "、".join(f"{r.name} × {r.count}" for r in rewards_list)
    rewards: list[dict[str, Any]] = []
    for r in rewards_list:
        entry: dict[str, Any] = {
            "name": str(getattr(r, "name", "") or ""),
            "count": int(getattr(r, "count", 0) or 0),
        }
        icon_url = str(getattr(r, "icon_url", "") or "")
        if icon_url:
            entry["icon_url"] = icon_url
        rewards.append(entry)

    milestones: list[dict[str, Any]] = []
    for m in getattr(item, "milestones", ()) or ():
        if hasattr(m, "reward"):
            reward = getattr(m, "reward", None)
            milestones.append({
                "day": int(getattr(m, "day", 0) or 0),
                "count": int(getattr(reward, "count", getattr(m, "count", 0)) or 0),
                "icon_url": str(getattr(reward, "icon_url", getattr(m, "icon_url", "")) or ""),
            })
        elif hasattr(m, "day") and hasattr(m, "count"):
            m_entry: dict[str, Any] = {
                "day": int(getattr(m, "day", 0) or 0),
                "count": int(getattr(m, "count", 0) or 0),
            }
            if hasattr(m, "icon_url"):
                m_entry["icon_url"] = str(getattr(m, "icon_url", "") or "")
            if hasattr(m, "name"):
                m_entry["name"] = str(getattr(m, "name", "") or "")
            if hasattr(m, "done"):
                m_entry["done"] = bool(getattr(m, "done", False))
            if hasattr(m, "available"):
                m_entry["available"] = bool(getattr(m, "available", False))
            milestones.append(m_entry)

    data: dict[str, Any] = {
        "nickname": nickname or str(getattr(item, "nickname", "") or ""),
        "server_label": server_label,
        "masked_uid": masked_uid,
        "message": str(getattr(item, "message", "") or ""),
        "rewards_text": rewards_text,
        "rewards": rewards,
        "monthly_count": getattr(item, "monthly_count", None),
        "milestones": milestones,
    }
    calendar_days = getattr(item, "calendar_days", None)
    if calendar_days is not None:
        data["calendar_days"] = calendar_days
    daily_progress = getattr(item, "daily_progress", None)
    if daily_progress is not None:
        data["daily_progress"] = [bool(x) for x in daily_progress]
    return rewards_text, data


@dataclass(frozen=True)
class AttendanceCapability:
    """What one game offers when *another* game's sign-in command runs.

    ``roles`` answers "does this user have anything bound here?" without
    touching credentials, so an unbound user never triggers a key error.
    ``sign`` performs the whole game run — every bound character, isolated
    failures, rendered card — and returns the result; the selector the user
    typed belongs to the command's own game and is never passed here.
    ``module`` identifies the registering module so a hot reload can replace
    stale state, and ``feature_key`` names the group switch that still governs
    this game (the game plugin's own key unless a game says otherwise).
    """

    game: str
    owner: str
    module: Any
    roles: Callable[[str], Sequence[Any]]
    sign: Callable[..., Awaitable[AttendanceResult]]
    label: str = ""
    feature_key: str = ""
    auto_roles: Callable[[str], Sequence[AutoSigninRole]] | None = None
    sign_role: Callable[[str, str], Awaitable[AutoSigninRoleOutcome]] | None = None
    render_auto_card: Callable[[str, Sequence[AutoSigninRoleOutcome]], Awaitable[bytes | None]] | None = None
    path_domain: str = ""

    @property
    def display_label(self) -> str:
        return self.label or game_label(self.game)

    @property
    def group_feature(self) -> str:
        return self.feature_key or self.game


class AttendanceRegistry:
    """Game id → capability.  Re-registering one replaces it (hot reload)."""

    def __init__(self) -> None:
        self._items: dict[str, AttendanceCapability] = {}

    def register(self, capability: AttendanceCapability) -> None:
        if not capability.game:
            raise ValueError("attendance capability needs a game id")
        self._items[capability.game] = capability

    def unregister(self, game: str) -> bool:
        return self._items.pop(game, None) is not None

    def unregister_owner(self, owner: str) -> int:
        """Drop what an unloaded plugin registered, ignoring a hot reload.

        Entari pops the plugin module from ``sys.modules`` before publishing
        ``PluginUnloaded``, so an entry whose module is no longer the live one
        belongs to a plugin that is really gone.  A plugin that was already
        re-imported keeps its (fresh) entry.
        """
        if not owner:
            return 0
        removed = 0
        for game, capability in tuple(self._items.items()):
            if capability.owner != owner:
                continue
            if sys.modules.get(owner) is capability.module:
                continue
            self._items.pop(game, None)
            removed += 1
        return removed

    def get(self, game: str) -> AttendanceCapability | None:
        return self._items.get(game)

    def auto_capabilities(self) -> tuple[AttendanceCapability, ...]:
        items: list[AttendanceCapability] = []
        for game in self.games():
            cap = self._items.get(game)
            if cap is not None and cap.auto_roles is not None and cap.sign_role is not None:
                items.append(cap)
        return tuple(items)

    def games(self) -> tuple[str, ...]:
        known = [game for game in GAME_ORDER if game in self._items]
        extra = [game for game in self._items if game not in GAME_ORDER]
        return (*known, *extra)

    def clear(self) -> None:
        self._items.clear()

    def __contains__(self, game: object) -> bool:
        return game in self._items

    def __len__(self) -> int:
        return len(self._items)


registry = AttendanceRegistry()


def register_attendance_capability(capability: AttendanceCapability) -> None:
    registry.register(capability)


def unregister_attendance_capability(game: str) -> bool:
    return registry.unregister(game)


async def collect_outcomes(
    user_id: str,
    *,
    group: bool,
    enabled: Callable[[str], bool],
    games: Sequence[str] = GAME_ORDER,
) -> list[AttendanceOutcome]:
    """Run the given games for one user, never letting one abort another.

    ``enabled`` answers the group switch question for a game's plugin key.  It
    is only consulted for games that are actually registered, so a group switch
    can never mask a plugin that failed to load.  ``CancelledError`` and Entari's stop signal
    (``ExitState``) still propagate: cancellation must release the per-role
    lock and must not be reported as a sign-in failure.
    """
    outcomes: list[AttendanceOutcome] = []
    for game in games:
        capability = registry.get(game)
        label = capability.display_label if capability is not None else game_label(game)
        if capability is None:
            # The plugin is not loaded: say so instead of pretending the user
            # simply has no binding here.
            outcomes.append(
                AttendanceOutcome(
                    game, label, UNAVAILABLE, f"{label}：签到功能暂不可用（插件未加载），已跳过。"
                )
            )
            continue
        if not enabled(capability.group_feature):
            outcomes.append(
                AttendanceOutcome(game, label, DISABLED, f"{label}：本群未开启该功能，已跳过。")
            )
            continue
        try:
            roles = tuple(await asyncio.to_thread(capability.roles, user_id) or ())
        except ExitState:
            raise
        except Exception as exc:  # noqa: BLE001 - one game must not abort the other
            logger.error(
                f"[attendance] binding lookup failed: game={game} error_type={type(exc).__name__}"
            )
            outcomes.append(
                AttendanceOutcome(
                    game, label, FAILED, f"{label}：无法读取绑定记录，{FAILURE_RETRY_MESSAGE}。"
                )
            )
            continue
        if not roles:
            outcomes.append(AttendanceOutcome(game, label, UNBOUND))
            continue
        try:
            result = await capability.sign(user_id, group=group)
        except ExitState:
            raise
        except Exception as exc:  # noqa: BLE001 - one game must not abort the other
            logger.error(
                f"[attendance] attendance failed: game={game} error_type={type(exc).__name__}"
            )
            outcomes.append(
                AttendanceOutcome(game, label, FAILED, f"{label}：{FAILURE_RETRY_MESSAGE}。")
            )
            continue
        if result.ok:
            outcomes.append(AttendanceOutcome(game, label, SIGNED, result.text, result.png))
        else:
            reason = (result.text or "").strip() or FAILURE_RETRY_MESSAGE
            outcomes.append(AttendanceOutcome(game, label, FAILED, f"{label}：{reason}"))
    return outcomes


async def collect_companion_outcomes(
    user_id: str,
    *,
    current: str,
    group: bool,
    enabled: Callable[[str], bool],
) -> list[AttendanceOutcome]:
    """Sign every *other* registered game in which this user bound roles.

    ``/ak 签到`` and ``/ef 签到`` call this after signing their own game.  The
    other game always signs all of its bound roles.  A game the user never
    bound, a game this group switched off and a game whose plugin is not loaded
    produce nothing at all: the user asked for one game, so only the other
    game's real results and real failures are worth a word.
    """
    games = tuple(game for game in registry.games() if game != current)
    outcomes = await collect_outcomes(user_id, group=group, enabled=enabled, games=games)
    return [outcome for outcome in outcomes if outcome.status in {SIGNED, FAILED}]


def build_notice(outcomes: Sequence[AttendanceOutcome]) -> str:
    """The text sent besides the cards; empty when nothing needs attention.

    Problems — a closed group switch, an unloaded plugin, a failed run — are
    reported with their own text.  A game the user simply never bound is
    never mentioned.
    """
    return "\n".join(
        outcome.text
        for outcome in outcomes
        if outcome.status in {DISABLED, UNAVAILABLE, FAILED} and outcome.text
    )


async def on_plugin_unloaded(event: PluginUnloaded) -> None:
    """Release registrations of a plugin that will not come back."""
    plugin_id = str(getattr(event, "plugin_id", "") or "")
    if registry.unregister_owner(plugin_id):
        logger.debug(f"[attendance] released attendance capability of {plugin_id}")


__all__ = [
    "DISABLED",
    "FAILED",
    "GAME_LABELS",
    "GAME_ORDER",
    "SIGNED",
    "UNAVAILABLE",
    "UNBOUND",
    "AttendanceCapability",
    "AutoSigninRole",
    "AutoSigninRoleOutcome",
    "AttendanceOutcome",
    "AttendanceRegistry",
    "AttendanceResult",
    "build_notice",
    "collect_companion_outcomes",
    "collect_outcomes",
    "format_attendance_summary_text",
    "game_label",
    "serialize_attendance_card_data",
    "on_plugin_unloaded",
    "register_attendance_capability",
    "registry",
    "signed_outcome",
    "unregister_attendance_capability",
]
