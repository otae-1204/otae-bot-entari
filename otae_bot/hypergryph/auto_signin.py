"""Unified Skland auto-signin scheduler, notifications, and command handler.

Lives in ``otae_bot.hypergryph`` so it stays independent of ``plugins.*`` and
coordinates Endfield and Arknights through :mod:`attendance_registry` and
:mod:`skland_coordinator`.
"""

from __future__ import annotations

import asyncio
import hashlib
import sys
from collections import defaultdict
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from arclet.entari import MessageChain, Text
from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.config.core import AutoSigninSettings
from otae_bot.config.settings import core_settings
from otae_bot.delivery import (
    Target,
    deliver as deliver_proactive,
    subscription_block_reason as default_subscription_block_reason,
)
from otae_bot.hypergryph.attendance_delivery import build_delivery
from otae_bot.hypergryph.attendance_registry import (
    GAME_ORDER,
    AttendanceCapability,
    AttendanceOutcome,
    AutoSigninRole,
    AutoSigninRoleOutcome,
    SIGNED,
    format_attendance_summary_text,
    game_label,
    registry as default_attendance_registry,
    serialize_attendance_card_data,
)
from otae_bot.hypergryph.auto_signin_store import (
    AutoSigninAccountState,
    AutoSigninNotification,
    AutoSigninRun,
    AutoSigninStore,
    AutoSigninSubscription,
    NOTIFY_CARD,
    NOTIFY_FAILURE_ONLY,
    NOTIFY_SILENT,
    NOTIFY_STATUS_FAILED,
    NOTIFY_STATUS_RETRY,
    NOTIFY_STATUS_SENT,
    NOTIFY_STATUS_SUPPRESSED,
    NOTIFY_SUMMARY,
    RUN_ALREADY,
    RUN_AUTH_FAILED,
    RUN_DONE,
    RUN_FAILED,
    RUN_RETRY,
    TERMINAL_NOTIFY_STATUSES,
    TERMINAL_RUN_STATUSES,
    VALID_NOTIFY_MODES,
)
from otae_bot.hypergryph.skland_coordinator import (
    SKLAND_DOMAIN_API_V1,
    SKLAND_DOMAIN_WEB_V1,
    SklandCoordinator,
    shared_skland_coordinator,
)
from otae_bot.identity import IdentityParticipant, registry as identity_registry
from otae_bot.messaging import media
from otae_bot.scheduling.jobs import timer

SHANGHAI_TZ = timezone(timedelta(hours=8))
JOB_ID = "hypergryph_auto_signin"

_RETRY_BACKOFF_SECONDS = (600, 1800, 7200)
_BUSY_RETRY_SECONDS = 120
_NOTIFY_MAX_ATTEMPTS = 3
_NOTIFY_RETRY_BACKOFF_SECONDS = (600, 1800)

NOTIFY_MODE_LABELS: dict[str, str] = {
    NOTIFY_SUMMARY: "每日私聊文字简报",
    NOTIFY_FAILURE_ONLY: "仅失败/失效私聊提醒",
    NOTIFY_CARD: "每日私聊签到卡",
    NOTIFY_SILENT: "静默（不主动推送）",
}

_NOTIFY_MODE_ALIASES: dict[str, str] = {
    "简报": NOTIFY_SUMMARY,
    "仅失败": NOTIFY_FAILURE_ONLY,
    "卡片": NOTIFY_CARD,
    "静默": NOTIFY_SILENT,
}

_ENABLE_ALIASES = frozenset({"开启", "开", "启用", "on", "enable"})
_DISABLE_ALIASES = frozenset({"关闭", "关", "停用", "off", "disable"})
_STATUS_ALIASES = frozenset({"状态", "status"})
_NOTIFY_ALIASES = frozenset({"通知", "notify"})


def _text_chain(text: str) -> MessageChain:
    return MessageChain([Text(text)])


def shanghai_now() -> datetime:
    return datetime.now(SHANGHAI_TZ)


def shanghai_date_str(moment: datetime | None = None) -> str:
    current = (moment or shanghai_now()).astimezone(SHANGHAI_TZ)
    return current.strftime("%Y-%m-%d")


def parse_window_start(text: str) -> tuple[int, int]:
    raw = str(text or "").strip()
    parts = raw.split(":")
    if len(parts) == 2:
        try:
            hour = int(parts[0])
            minute = int(parts[1])
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return hour, minute
        except ValueError:
            pass
    return 0, 20


def scheduled_minute_offset(user_id: str, run_date: str, window_minutes: int) -> int:
    span = max(1, int(window_minutes or 1))
    digest = hashlib.sha256(f"{run_date}:{user_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % span


def scheduled_slot_datetime(
    user_id: str, run_date: str, window_start: str, window_minutes: int
) -> datetime:
    hour, minute = parse_window_start(window_start)
    year, month, day = (int(part) for part in run_date.split("-"))
    base = datetime(year, month, day, hour, minute, tzinfo=SHANGHAI_TZ)
    return base + timedelta(minutes=scheduled_minute_offset(user_id, run_date, window_minutes))


def scheduled_slot_label(
    user_id: str, run_date: str, window_start: str, window_minutes: int
) -> str:
    return scheduled_slot_datetime(user_id, run_date, window_start, window_minutes).strftime("%H:%M")


def is_user_due(
    user_id: str, now_sh: datetime, window_start: str, window_minutes: int
) -> bool:
    current = now_sh.astimezone(SHANGHAI_TZ)
    slot = scheduled_slot_datetime(
        user_id, shanghai_date_str(current), window_start, window_minutes
    )
    return current >= slot


def parse_notify_mode(token: str) -> str | None:
    return _NOTIFY_MODE_ALIASES.get(str(token or "").strip())


def notify_mode_label(mode: str) -> str:
    return NOTIFY_MODE_LABELS.get(mode, mode)


def _game_sort_key(game: str) -> tuple[int, str]:
    try:
        return (GAME_ORDER.index(game), game)
    except ValueError:
        return (len(GAME_ORDER), game)


def _default_domain_for_game(game: str) -> str:
    if game == "endfield":
        return SKLAND_DOMAIN_WEB_V1
    return SKLAND_DOMAIN_API_V1


def _role_account_group(role: AutoSigninRole) -> str:
    return role.account_group or f"{role.game}:{role.role_key}"


_GAME_BIND_COMMANDS: dict[str, str] = {
    "endfield": "/ef 绑定",
    "arknights": "/ak 绑定",
}


def _rebind_recovery_line(games: Sequence[str] | set[str]) -> str:
    cmds = [
        _GAME_BIND_COMMANDS[g]
        for g in sorted(set(games), key=_game_sort_key)
        if g in _GAME_BIND_COMMANDS
    ]
    if len(cmds) > 1:
        return f"恢复方式：请分别私聊发送 {' 和 '.join(cmds)} 重新绑定，绑定后自动恢复。"
    if len(cmds) == 1:
        return f"恢复方式：请私聊发送 {cmds[0]} 重新绑定，绑定后自动恢复。"
    return "恢复方式：重新私聊绑定该账号即可自动恢复。"


def _can_attempt_notification(
    record: AutoSigninNotification | None, now_ts: int
) -> bool:
    if record is None:
        return True
    if record.status in TERMINAL_NOTIFY_STATUSES:
        return False
    if record.attempts >= _NOTIFY_MAX_ATTEMPTS:
        return False
    return now_ts >= record.next_attempt_at


def _format_role_line(game: str, run: AutoSigninRun) -> str:
    label = game_label(game)
    name = run.nickname or run.role_key
    parts = [name]
    if run.server_label:
        parts.append(run.server_label)
    if run.masked_uid:
        parts.append(f"UID {run.masked_uid}")
    head = " · ".join(parts)
    if run.status == RUN_DONE:
        detail = run.summary_text or "签到成功"
        return f"• [{label}] {head}：{detail}"
    if run.status == RUN_ALREADY:
        detail = run.summary_text or "今日已签到"
        return f"• [{label}] {head}：{detail}"
    if run.status == RUN_AUTH_FAILED:
        detail = run.summary_text or "登录凭据已失效，请重新私聊绑定"
        return f"• [{label}] {head}：失败（{detail}）"
    detail = run.summary_text or "签到失败，请稍后手动重试"
    return f"• [{label}] {head}：失败（{detail}）"


def format_auto_signin_digest(
    run_date: str,
    runs: Sequence[AutoSigninRun],
    *,
    paused_notice: str = "",
    failure_only: bool = False,
) -> str:
    ordered = sorted(runs, key=lambda item: (_game_sort_key(item.game), item.role_key))
    ok_count = sum(1 for r in ordered if r.status in {RUN_DONE, RUN_ALREADY})
    fail_count = sum(1 for r in ordered if r.status in {RUN_AUTH_FAILED, RUN_FAILED})
    title = (
        f"森空岛自动签到异常提醒（{run_date}）"
        if failure_only
        else f"森空岛自动签到简报（{run_date}）"
    )
    lines = [title, f"共 {len(ordered)} 个角色：成功/已签 {ok_count}，失败 {fail_count}"]
    for item in ordered:
        if failure_only and item.status in {RUN_DONE, RUN_ALREADY}:
            continue
        lines.append(_format_role_line(item.game, item))
    if paused_notice:
        lines.append("")
        lines.append(f"提示：{paused_notice}")
    return "\n".join(lines)


def _run_to_card_outcome(run: AutoSigninRun) -> AutoSigninRoleOutcome:
    payload = run.card_payload()
    status_map = {
        RUN_DONE: "success",
        RUN_ALREADY: "already",
    }
    status = status_map.get(run.status, "failed")
    monthly = payload.get("monthly_count")
    return AutoSigninRoleOutcome(
        game=run.game,
        role_key=run.role_key,
        nickname=run.nickname or str(payload.get("nickname") or ""),
        server_label=run.server_label or str(payload.get("server_label") or ""),
        masked_uid=run.masked_uid or str(payload.get("masked_uid") or ""),
        status=status,
        message=str(payload.get("message") or run.summary_text or ""),
        rewards_text=str(payload.get("rewards_text") or ""),
        monthly_count=monthly if isinstance(monthly, int) else None,
        card_data=payload,
    )


def _schedule_hint(
    user_id: str,
    now_dt: datetime,
    settings: AutoSigninSettings,
    *,
    today_done: bool,
) -> str:
    current = now_dt.astimezone(SHANGHAI_TZ)
    run_date = shanghai_date_str(current)
    today_slot = scheduled_slot_datetime(
        user_id, run_date, settings.window_start, settings.window_minutes
    )
    tomorrow_date = shanghai_date_str(current + timedelta(days=1))
    tomorrow_slot = scheduled_slot_label(
        user_id, tomorrow_date, settings.window_start, settings.window_minutes
    )
    if today_done:
        return (
            f"明日计划时间：约 {tomorrow_slot}"
            f"（上海时间，每日在 {settings.window_start} 起 {settings.window_minutes} 分钟内自动错峰）"
        )
    if current < today_slot:
        return (
            f"今日计划时间：约 {today_slot:%H:%M}"
            f"（每日在 {settings.window_start} 起 {settings.window_minutes} 分钟内自动错峰）"
        )
    poll_min = max(1, int(settings.poll_interval_minutes))
    return (
        f"今日计划窗口已过，将在约 {poll_min} 分钟内自动执行"
        f"（明日计划时间：约 {tomorrow_slot}）"
    )


@dataclass(frozen=True, slots=True)
class TickReport:
    run_date: str
    active_users: int = 0
    due_users: int = 0
    processed_users: int = 0
    roles_executed: int = 0
    roles_succeeded: int = 0
    roles_failed: int = 0
    notifications_sent: int = 0
    stopped_domains: tuple[str, ...] = ()


class AutoSigninService:
    """Orchestrates daily staggered Skland auto-signin across registered game plugins."""

    def __init__(
        self,
        *,
        store: AutoSigninStore | None = None,
        attendance_registry=None,
        coordinator: SklandCoordinator | None = None,
        deliver_fn: Callable[[Target, Any], Awaitable[Any]] = deliver_proactive,
        block_reason_fn: Callable[[Any, Target], Awaitable[str | None]] = default_subscription_block_reason,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        now_fn: Callable[[], datetime] = shanghai_now,
        settings_fn: Callable[[], AutoSigninSettings] | None = None,
    ) -> None:
        self._store = store
        self._registry = (
            attendance_registry if attendance_registry is not None else default_attendance_registry
        )
        self._coordinator = (
            coordinator if coordinator is not None else shared_skland_coordinator()
        )
        self._deliver = deliver_fn
        self._block_reason = block_reason_fn
        self._sleep = sleep_fn
        self._now = now_fn
        self._settings_fn = settings_fn or (lambda: core_settings().auto_signin)
        self._tick_lock = asyncio.Lock()
        self._card_cache: dict[
            tuple[str, str], tuple[tuple[tuple[str, str, str, int], ...], bytes]
        ] = {}

    def _get_store(self) -> AutoSigninStore:
        if self._store is None:
            db_path = Path(self._settings_fn().db_path)
            self._store = AutoSigninStore(db_path)
        return self._store

    async def close(self) -> None:
        self._card_cache.clear()
        store, self._store = self._store, None
        if store is not None:
            await asyncio.to_thread(store.close)

    def daily_stats(self) -> dict[str, int]:
        """Synchronous summary snapshot for /status (call via asyncio.to_thread)."""
        run_date = shanghai_date_str(self._now())
        return self._get_store().daily_summary_stats(run_date)

    def _capabilities(self) -> dict[str, AttendanceCapability]:
        return {cap.game: cap for cap in self._registry.auto_capabilities()}

    async def _list_user_roles_checked(
        self, user_id: str, capabilities: dict[str, AttendanceCapability]
    ) -> tuple[list[AutoSigninRole], bool]:
        roles: list[AutoSigninRole] = []
        complete = bool(capabilities)
        for game in sorted(capabilities, key=_game_sort_key):
            cap = capabilities[game]
            if cap.auto_roles is None:
                complete = False
                continue
            try:
                found = await asyncio.to_thread(cap.auto_roles, user_id)
            except ExitState:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                complete = False
                logger.warning(
                    f"[auto-signin] failed to list roles game={game} error_type={type(exc).__name__}"
                )
                continue
            roles.extend(found)
        return roles, complete

    async def on_account_rebound(
        self,
        user_id: str,
        game: str,
        *,
        role_keys: Sequence[str] | None = None,
    ) -> None:
        """Auto-resume paused accounts and clear today's auth failures after binding/unbinding."""
        if not user_id:
            return
        store = self._get_store()
        now_dt = self._now().astimezone(SHANGHAI_TZ)
        run_date = shanghai_date_str(now_dt)
        now_ts = int(now_dt.timestamp())
        capabilities = self._capabilities()
        bound_roles, complete = await self._list_user_roles_checked(user_id, capabilities)
        active_groups = {_role_account_group(r) for r in bound_roles} if complete else None
        if role_keys is None:
            clear_groups = {_role_account_group(r) for r in bound_roles if r.game == game}
        else:
            key_set = set(role_keys)
            clear_groups = {
                _role_account_group(r)
                for r in bound_roles
                if r.game == game and r.role_key in key_set
            }
        try:
            await asyncio.to_thread(
                store.reconcile_account_states,
                user_id,
                active_groups,
                clear_groups=clear_groups,
                now=now_ts,
            )
            cleared = await asyncio.to_thread(
                store.clear_failed_runs,
                run_date,
                user_id,
                game=game,
                role_keys=role_keys,
                statuses=(RUN_AUTH_FAILED,),
            )
            if cleared > 0:
                await asyncio.to_thread(
                    store.clear_notifications,
                    run_date,
                    user_id,
                    kinds=("daily",),
                    kind_prefix="pause:",
                )
                self._card_cache.pop((run_date, user_id), None)
        except ExitState:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                f"[auto-signin] rebind recovery failed game={game} error_type={type(exc).__name__}"
            )

    async def record_manual_card_view(
        self,
        user_id: str,
        game: str,
        roles: Sequence[Any],
        view: Any,
        *,
        role_key_fn: Callable[[Any], str],
        fingerprints: dict[int, str] | None = None,
    ) -> None:
        """Sync roles signed via manual ``/ef 签到`` or ``/ak 签到`` into today's ledger."""
        view_roles = getattr(view, "roles", None)
        if not user_id or not view_roles:
            return
        store = self._get_store()
        now_dt = self._now()
        run_date = shanghai_date_str(now_dt)
        now_ts = int(now_dt.timestamp())
        fps = fingerprints or {}
        for role, item in zip(roles, view_roles):
            status = getattr(item, "status", "")
            if status not in {"success", "already"}:
                continue
            nickname = str(getattr(item, "nickname", "") or "")
            server_lbl = str(
                getattr(item, "server_name", "")
                or getattr(item, "channel_name", "")
                or getattr(role, "server_label", "")
                or ""
            )
            masked_uid = str(getattr(item, "uid", "") or getattr(role, "masked_uid", "") or "")
            rewards_text, card_data = serialize_attendance_card_data(
                item,
                nickname=nickname,
                server_label=server_lbl,
                masked_uid=masked_uid,
            )
            summary = format_attendance_summary_text(
                status,
                rewards_text=rewards_text,
                monthly_count=getattr(item, "monthly_count", None),
                message=str(getattr(item, "message", "") or ""),
            )
            cred_id = getattr(role, "credential_id", None)
            account_group = fps.get(int(cred_id), "") if cred_id is not None else ""
            run_status = RUN_DONE if status == "success" else RUN_ALREADY
            try:
                await asyncio.to_thread(
                    store.mark_manual_done,
                    run_date,
                    user_id,
                    game,
                    role_key_fn(role),
                    status=run_status,
                    summary_text=summary,
                    nickname=nickname,
                    server_label=server_lbl,
                    masked_uid=masked_uid,
                    account_group=account_group,
                    card_data=card_data,
                    now=now_ts,
                )
            except ExitState:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    f"[auto-signin] manual sync skipped game={game} error_type={type(exc).__name__}"
                )

    async def run_tick(self) -> TickReport:
        settings = self._settings_fn()
        now_dt = self._now().astimezone(SHANGHAI_TZ)
        run_date = shanghai_date_str(now_dt)
        if not settings.enabled:
            return TickReport(run_date=run_date)
        if self._tick_lock.locked():
            return TickReport(run_date=run_date)

        async with self._tick_lock:
            self._coordinator.configure_intervals(
                background_interval_seconds=max(0.0, float(settings.exchange_interval_seconds))
            )
            capabilities = self._capabilities()
            if not capabilities:
                return TickReport(run_date=run_date)

            store = self._get_store()
            active_subs = await asyncio.to_thread(store.list_active_subscriptions)
            if not active_subs:
                return TickReport(run_date=run_date)

            due_subs = [
                sub
                for sub in active_subs
                if is_user_due(sub.user_id, now_dt, settings.window_start, settings.window_minutes)
            ]
            due_subs.sort(
                key=lambda sub: scheduled_minute_offset(
                    sub.user_id, run_date, settings.window_minutes
                )
            )
            now_ts = int(now_dt.timestamp())
            batch_limit = max(1, int(settings.batch_limit))
            max_attempts = max(1, int(settings.max_daily_attempts))

            processed_users = 0
            roles_executed = 0
            roles_succeeded = 0
            roles_failed = 0
            notifications_sent = 0
            stopped_domains: set[str] = set()
            last_account_group: str | None = None

            for sub in due_subs:
                bound_roles, roles_complete = await self._list_user_roles_checked(
                    sub.user_id, capabilities
                )
                active_groups = {_role_account_group(r) for r in bound_roles}
                account_states: dict[str, AutoSigninAccountState] = {
                    st.account_group: st
                    for st in await asyncio.to_thread(store.list_account_states, sub.user_id)
                }
                if roles_complete and any(g not in active_groups for g in account_states):
                    await asyncio.to_thread(
                        store.reconcile_account_states,
                        sub.user_id,
                        active_groups,
                        now=now_ts,
                    )
                    account_states = {
                        g: st for g, st in account_states.items() if g in active_groups
                    }
                if not bound_roles:
                    continue

                existing_runs: dict[tuple[str, str], AutoSigninRun] = {
                    (r.game, r.role_key): r
                    for r in await asyncio.to_thread(store.list_runs, run_date, sub.user_id)
                }

                # Partition bound roles by whether their credential account is paused.
                active_roles: list[AutoSigninRole] = []
                for role in bound_roles:
                    gkey = _role_account_group(role)
                    state = account_states.get(gkey)
                    if state is None or not state.is_paused:
                        active_roles.append(role)

                runnable: list[AutoSigninRole] = []
                cleared_rebound_failure = False
                for role in active_roles:
                    gkey = _role_account_group(role)
                    run = existing_runs.get((role.game, role.role_key))
                    if run is None:
                        runnable.append(role)
                        continue
                    if (
                        run.status == RUN_AUTH_FAILED
                        and run.account_group
                        and run.account_group != gkey
                    ):
                        # Credential changed after today's auth failure: clear stale row and rerun.
                        await asyncio.to_thread(
                            store.clear_failed_runs,
                            run_date,
                            sub.user_id,
                            game=role.game,
                            role_keys=(role.role_key,),
                            statuses=(RUN_AUTH_FAILED,),
                        )
                        existing_runs.pop((role.game, role.role_key), None)
                        cleared_rebound_failure = True
                        runnable.append(role)
                        continue
                    if run.status in TERMINAL_RUN_STATUSES:
                        continue
                    if run.attempts >= max_attempts:
                        continue
                    if run.next_attempt_at > now_ts:
                        continue
                    runnable.append(role)

                if cleared_rebound_failure:
                    await asyncio.to_thread(
                        store.clear_notifications,
                        run_date,
                        sub.user_id,
                        kinds=("daily",),
                        kind_prefix="pause:",
                    )
                    self._card_cache.pop((run_date, sub.user_id), None)

                # Execute runnable roles (subject to batch_limit).
                if runnable and processed_users < batch_limit:
                    processed_users += 1
                    groups: dict[str, list[AutoSigninRole]] = defaultdict(list)
                    group_order: list[str] = []
                    for role in sorted(runnable, key=lambda r: (_game_sort_key(r.game), r.role_key)):
                        gkey = _role_account_group(role)
                        if gkey not in groups:
                            group_order.append(gkey)
                        groups[gkey].append(role)

                    for gkey in group_order:
                        if last_account_group is not None and gkey != last_account_group:
                            pace = max(0.0, float(settings.exchange_interval_seconds))
                            if pace > 0:
                                await self._sleep(pace)
                        last_account_group = gkey

                        for role in groups[gkey]:
                            cap = capabilities.get(role.game)
                            if cap is None or cap.sign_role is None:
                                continue
                            domain = (
                                role.path_domain
                                or cap.path_domain
                                or _default_domain_for_game(role.game)
                            )
                            remaining, _ = self._coordinator.domain_circuit(domain)
                            if domain in stopped_domains or remaining > 0:
                                stopped_domains.add(domain)
                                continue

                            prev_run = existing_runs.get((role.game, role.role_key))
                            prev_attempts = prev_run.attempts if prev_run is not None else 0
                            try:
                                outcome = await cap.sign_role(sub.user_id, role.role_key)
                            except ExitState:
                                raise
                            except asyncio.CancelledError:
                                raise
                            except Exception as exc:
                                logger.warning(
                                    f"[auto-signin] sign_role raised game={role.game} "
                                    f"error_type={type(exc).__name__}"
                                )
                                outcome = AutoSigninRoleOutcome(
                                    game=role.game,
                                    role_key=role.role_key,
                                    nickname=role.nickname,
                                    server_label=role.server_label,
                                    masked_uid=role.masked_uid,
                                    status="failed",
                                    message="签到失败，请稍后重试",
                                    error_kind="other",
                                )

                            roles_executed += 1
                            summary = format_attendance_summary_text(
                                outcome.status,
                                rewards_text=outcome.rewards_text,
                                monthly_count=outcome.monthly_count,
                                message=outcome.message,
                            )
                            ts_now = int(self._now().timestamp())

                            if outcome.status in {"success", "already"}:
                                roles_succeeded += 1
                                run_status = RUN_DONE if outcome.status == "success" else RUN_ALREADY
                                updated = await asyncio.to_thread(
                                    store.upsert_run,
                                    run_date,
                                    sub.user_id,
                                    role.game,
                                    role.role_key,
                                    status=run_status,
                                    attempts=prev_attempts + 1,
                                    next_attempt_at=0,
                                    last_error_kind="",
                                    summary_text=summary,
                                    nickname=outcome.nickname or role.nickname,
                                    server_label=outcome.server_label or role.server_label,
                                    masked_uid=outcome.masked_uid or role.masked_uid,
                                    account_group=gkey,
                                    card_data=outcome.card_data or None,
                                    now=ts_now,
                                )
                                existing_runs[(role.game, role.role_key)] = updated
                                await asyncio.to_thread(
                                    store.reset_account_auth_failures,
                                    sub.user_id,
                                    gkey,
                                    now=ts_now,
                                )
                                continue

                            roles_failed += 1
                            kind = outcome.error_kind or "other"
                            if kind == "waf_405":
                                stopped_domains.add(domain)
                                cooldown = max(900, int(outcome.retry_after_seconds or 0))
                                updated = await asyncio.to_thread(
                                    store.upsert_run,
                                    run_date,
                                    sub.user_id,
                                    role.game,
                                    role.role_key,
                                    status=RUN_RETRY,
                                    attempts=prev_attempts,
                                    next_attempt_at=ts_now + cooldown,
                                    last_error_kind="waf_405",
                                    summary_text="官方接口限流保护中，稍后重试",
                                    nickname=outcome.nickname or role.nickname,
                                    server_label=outcome.server_label or role.server_label,
                                    masked_uid=outcome.masked_uid or role.masked_uid,
                                    account_group=gkey,
                                    now=ts_now,
                                )
                                existing_runs[(role.game, role.role_key)] = updated
                                continue

                            if kind == "busy":
                                updated = await asyncio.to_thread(
                                    store.upsert_run,
                                    run_date,
                                    sub.user_id,
                                    role.game,
                                    role.role_key,
                                    status=RUN_RETRY,
                                    attempts=prev_attempts,
                                    next_attempt_at=ts_now + _BUSY_RETRY_SECONDS,
                                    last_error_kind="busy",
                                    summary_text=summary,
                                    nickname=outcome.nickname or role.nickname,
                                    server_label=outcome.server_label or role.server_label,
                                    masked_uid=outcome.masked_uid or role.masked_uid,
                                    account_group=gkey,
                                    now=ts_now,
                                )
                                existing_runs[(role.game, role.role_key)] = updated
                                continue

                            if kind == "auth_expired":
                                updated = await asyncio.to_thread(
                                    store.upsert_run,
                                    run_date,
                                    sub.user_id,
                                    role.game,
                                    role.role_key,
                                    status=RUN_AUTH_FAILED,
                                    attempts=prev_attempts + 1,
                                    next_attempt_at=0,
                                    last_error_kind="auth_expired",
                                    summary_text=summary,
                                    nickname=outcome.nickname or role.nickname,
                                    server_label=outcome.server_label or role.server_label,
                                    masked_uid=outcome.masked_uid or role.masked_uid,
                                    account_group=gkey,
                                    card_data=outcome.card_data or None,
                                    now=ts_now,
                                )
                                existing_runs[(role.game, role.role_key)] = updated
                                await asyncio.to_thread(
                                    store.record_account_auth_failure_day,
                                    sub.user_id,
                                    gkey,
                                    run_date,
                                    pause_after_days=settings.pause_after_auth_failure_days,
                                    now=ts_now,
                                )
                                refreshed = await asyncio.to_thread(
                                    store.get_account_state, sub.user_id, gkey
                                )
                                if refreshed is not None:
                                    account_states[gkey] = refreshed
                                continue

                            attempts = prev_attempts + 1
                            if attempts < max_attempts:
                                if kind == "rate_limit":
                                    wait_s = max(60, int(outcome.retry_after_seconds or 0))
                                else:
                                    idx = min(attempts - 1, len(_RETRY_BACKOFF_SECONDS) - 1)
                                    wait_s = _RETRY_BACKOFF_SECONDS[idx]
                                next_status = RUN_RETRY
                                next_at = ts_now + wait_s
                            else:
                                next_status = RUN_FAILED
                                next_at = 0

                            updated = await asyncio.to_thread(
                                store.upsert_run,
                                run_date,
                                sub.user_id,
                                role.game,
                                role.role_key,
                                status=next_status,
                                attempts=attempts,
                                next_attempt_at=next_at,
                                last_error_kind=kind,
                                summary_text=summary,
                                nickname=outcome.nickname or role.nickname,
                                server_label=outcome.server_label or role.server_label,
                                masked_uid=outcome.masked_uid or role.masked_uid,
                                account_group=gkey,
                                card_data=outcome.card_data or None,
                                now=ts_now,
                            )
                            existing_runs[(role.game, role.role_key)] = updated

                # 1. Per-account pause notifications: independent of other roles' retries,
                #    bounded by _NOTIFY_MAX_ATTEMPTS with backoff.
                for gkey, st in account_states.items():
                    if not st.is_paused or st.last_auth_failure_date != run_date:
                        continue
                    sent_pause = await self._maybe_notify_account_pause(
                        sub,
                        run_date,
                        gkey,
                        st,
                        [r for r in bound_roles if _role_account_group(r) == gkey],
                    )
                    if sent_pause:
                        notifications_sent += 1

                # 2. Daily summary/card/failure notification: retried with backoff & cap
                #    without re-signing or re-rendering cards.
                final_runs: list[AutoSigninRun] = []
                all_terminal = True
                any_auto_attempt = False
                for role in bound_roles:
                    gkey = _role_account_group(role)
                    st = account_states.get(gkey)
                    r = existing_runs.get((role.game, role.role_key))
                    if r is None:
                        if st is not None and st.is_paused:
                            continue
                        all_terminal = False
                        break
                    if r.status not in TERMINAL_RUN_STATUSES:
                        all_terminal = False
                        break
                    final_runs.append(r)
                    if r.attempts > 0:
                        any_auto_attempt = True

                if all_terminal and final_runs and any_auto_attempt:
                    sent = await self._maybe_notify_daily(
                        sub,
                        run_date,
                        final_runs,
                        capabilities,
                    )
                    if sent:
                        notifications_sent += 1

            report = TickReport(
                run_date=run_date,
                active_users=len(active_subs),
                due_users=len(due_subs),
                processed_users=processed_users,
                roles_executed=roles_executed,
                roles_succeeded=roles_succeeded,
                roles_failed=roles_failed,
                notifications_sent=notifications_sent,
                stopped_domains=tuple(sorted(stopped_domains)),
            )
            if processed_users > 0 or notifications_sent > 0 or stopped_domains:
                logger.info(
                    f"[auto-signin] tick date={report.run_date} active={report.active_users} "
                    f"due={report.due_users} processed={report.processed_users} "
                    f"roles={report.roles_executed} ok={report.roles_succeeded} "
                    f"failed={report.roles_failed} notified={report.notifications_sent} "
                    f"stopped_domains={','.join(report.stopped_domains) or 'none'}"
                )
            return report

    async def _record_delivery_outcome(
        self,
        store: AutoSigninStore,
        run_date: str,
        user_id: str,
        kind: str,
        prev_record: AutoSigninNotification | None,
        result: Any,
        now_ts: int,
    ) -> tuple[bool, bool]:
        """Persist delivery result with capped retries and backoff; return (sent, terminal)."""
        attempts = (prev_record.attempts if prev_record is not None else 0) + 1
        status = str(getattr(result, "status", ""))
        sent = bool(getattr(result, "sent", False))
        if sent:
            await asyncio.to_thread(
                store.record_notification_attempt,
                run_date,
                user_id,
                kind,
                status=NOTIFY_STATUS_SENT,
                attempts=attempts,
                next_attempt_at=0,
                sent_at=now_ts,
            )
            return True, True
        if status == "suppressed":
            await asyncio.to_thread(
                store.record_notification_attempt,
                run_date,
                user_id,
                kind,
                status=NOTIFY_STATUS_SUPPRESSED,
                attempts=attempts,
                next_attempt_at=0,
                sent_at=now_ts,
            )
            return False, True
        if attempts < _NOTIFY_MAX_ATTEMPTS:
            idx = min(attempts - 1, len(_NOTIFY_RETRY_BACKOFF_SECONDS) - 1)
            next_at = now_ts + _NOTIFY_RETRY_BACKOFF_SECONDS[idx]
            await asyncio.to_thread(
                store.record_notification_attempt,
                run_date,
                user_id,
                kind,
                status=NOTIFY_STATUS_RETRY,
                attempts=attempts,
                next_attempt_at=next_at,
                sent_at=0,
            )
            return False, False
        await asyncio.to_thread(
            store.record_notification_attempt,
            run_date,
            user_id,
            kind,
            status=NOTIFY_STATUS_FAILED,
            attempts=attempts,
            next_attempt_at=0,
            sent_at=0,
        )
        return False, True

    async def _get_or_render_card_png(
        self,
        run_date: str,
        user_id: str,
        ordered_runs: Sequence[AutoSigninRun],
        text: str,
        capabilities: dict[str, AttendanceCapability],
    ) -> bytes | None:
        stale_keys = [key for key in self._card_cache if key[0] != run_date]
        for key in stale_keys:
            self._card_cache.pop(key, None)

        cache_key = (run_date, user_id)
        sig = tuple((r.game, r.role_key, r.status, r.updated_at) for r in ordered_runs)
        cached = self._card_cache.get(cache_key)
        if cached is not None and cached[0] == sig:
            return cached[1]

        by_game: dict[str, list[AutoSigninRoleOutcome]] = defaultdict(list)
        for run in ordered_runs:
            by_game[run.game].append(_run_to_card_outcome(run))
        card_outcomes: list[AttendanceOutcome] = []
        for game in sorted(by_game, key=_game_sort_key):
            cap = capabilities.get(game)
            png: bytes | None = None
            if cap is not None and cap.render_auto_card is not None:
                try:
                    png = await cap.render_auto_card(user_id, by_game[game])
                except ExitState:
                    raise
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning(
                        f"[auto-signin] card render failed game={game} "
                        f"error_type={type(exc).__name__}"
                    )
                    png = None
            card_outcomes.append(
                AttendanceOutcome(game, game_label(game), SIGNED, text, png)
            )
        if not any(item.has_card for item in card_outcomes):
            return None
        delivery = await build_delivery(card_outcomes)
        if delivery.png is not None:
            self._card_cache[cache_key] = (sig, delivery.png)
        return delivery.png

    async def _maybe_notify_account_pause(
        self,
        sub: AutoSigninSubscription,
        run_date: str,
        account_group: str,
        state: AutoSigninAccountState,
        affected_roles: Sequence[AutoSigninRole],
    ) -> bool:
        if not sub.target_user_id:
            return False
        store = self._get_store()
        kind = f"pause:{account_group}"
        now_ts = int(self._now().timestamp())
        prev = await asyncio.to_thread(store.get_notification, run_date, sub.user_id, kind)
        if not _can_attempt_notification(prev, now_ts):
            return False

        role_names = "、".join(
            f"[{game_label(r.game)}] {r.nickname or r.role_key}"
            for r in sorted(affected_roles, key=lambda x: (_game_sort_key(x.game), x.role_key))
        )
        lines = [
            f"森空岛自动签到账号暂停提醒（{run_date}）",
            f"受影响角色：{role_names or '对应鹰角账号'}",
            f"原因：{state.paused_reason}（其余正常账号不受影响）。",
            _rebind_recovery_line({r.game for r in affected_roles}),
        ]
        target = Target.private(
            sub.target_user_id,
            self_id=sub.target_self_id,
            platform=sub.target_platform,
        )
        result = await self._deliver(target, _text_chain("\n".join(lines)))
        sent, _terminal = await self._record_delivery_outcome(
            store, run_date, sub.user_id, kind, prev, result, int(self._now().timestamp())
        )
        return sent

    async def _maybe_notify_daily(
        self,
        sub: AutoSigninSubscription,
        run_date: str,
        runs: Sequence[AutoSigninRun],
        capabilities: dict[str, AttendanceCapability],
    ) -> bool:
        mode = sub.notify_mode if sub.notify_mode in VALID_NOTIFY_MODES else NOTIFY_SUMMARY
        if mode == NOTIFY_SILENT:
            return False
        has_failure = any(r.status in {RUN_AUTH_FAILED, RUN_FAILED} for r in runs)
        if mode == NOTIFY_FAILURE_ONLY and not has_failure:
            return False
        if not sub.target_user_id:
            return False

        store = self._get_store()
        now_ts = int(self._now().timestamp())
        prev = await asyncio.to_thread(store.get_notification, run_date, sub.user_id, "daily")
        if not _can_attempt_notification(prev, now_ts):
            return False

        target = Target.private(
            sub.target_user_id,
            self_id=sub.target_self_id,
            platform=sub.target_platform,
        )
        ordered = sorted(runs, key=lambda item: (_game_sort_key(item.game), item.role_key))
        text = format_auto_signin_digest(
            run_date,
            ordered,
            failure_only=(mode == NOTIFY_FAILURE_ONLY),
        )
        payload: Any = _text_chain(text)

        if mode == NOTIFY_CARD:
            png = await self._get_or_render_card_png(
                run_date, sub.user_id, ordered, text, capabilities
            )
            if png is not None:
                payload = MessageChain([media.png(png)])

        result = await self._deliver(target, payload)
        sent, terminal = await self._record_delivery_outcome(
            store, run_date, sub.user_id, "daily", prev, result, int(self._now().timestamp())
        )
        if terminal:
            self._card_cache.pop((run_date, sub.user_id), None)
        return sent

    async def handle_command(
        self,
        session: Any,
        user_id: str,
        raw_args: str,
        *,
        raw_user_id: str,
        command_prefix: str = "/ef",
    ) -> None:
        """Handle ``/ef 自动签到 ...`` and ``/ak 自动签到 ...`` with shared state."""
        settings = self._settings_fn()
        store = self._get_store()
        tokens = [part for part in str(raw_args or "").strip().split() if part]
        head = tokens[0].casefold() if tokens else ""

        account = getattr(session, "account", None)
        platform = str(getattr(account, "platform", "") or "")
        self_id = str(getattr(account, "self_id", "") or "")
        private_target = Target.private(raw_user_id, self_id=self_id, platform=platform)
        now_dt = self._now().astimezone(SHANGHAI_TZ)
        run_date = shanghai_date_str(now_dt)
        now_ts = int(now_dt.timestamp())

        # Direct notify mode shortcut: `/ef 自动签到 仅失败` or `/ef 自动签到 通知 仅失败`
        chosen_mode: str | None = None
        if head in _NOTIFY_ALIASES:
            if len(tokens) < 2 or parse_notify_mode(tokens[1]) is None:
                await session.send(
                    _text_chain(
                        f"用法：{command_prefix} 自动签到 通知 <简报|仅失败|卡片|静默>\n"
                        f"默认模式为“{notify_mode_label(settings.default_notify_mode)}”。"
                    )
                )
                return
            chosen_mode = parse_notify_mode(tokens[1])
        elif tokens and parse_notify_mode(tokens[0]) is not None:
            chosen_mode = parse_notify_mode(tokens[0])

        if chosen_mode is not None:
            sub = await asyncio.to_thread(store.get_subscription, user_id)
            if sub is None:
                await session.send(
                    _text_chain(
                        f"尚未开启自动签到。请先发送 {command_prefix} 自动签到 开启。"
                    )
                )
                return
            block_reason = (
                await self._block_reason(account, private_target)
                if account is not None
                else None
            )
            if chosen_mode != NOTIFY_SILENT and block_reason:
                await session.send(
                    _text_chain(
                        f"{block_reason.rstrip('。')}；当前仅支持静默模式，请使用 {command_prefix} 自动签到 状态 查看结果。"
                    )
                )
                return
            updated = await asyncio.to_thread(
                store.upsert_subscription,
                user_id,
                notify_mode=chosen_mode,
                target_platform=(platform or None) if not block_reason else None,
                target_self_id=(self_id or None) if not block_reason else None,
                target_user_id=(raw_user_id or None) if not block_reason else None,
                now=now_ts,
            )
            await session.send(
                _text_chain(
                    f"已更新森空岛自动签到通知模式：{notify_mode_label(updated.notify_mode)}。"
                )
            )
            return

        if head in _ENABLE_ALIASES:
            capabilities = self._capabilities()
            roles, roles_complete = await self._list_user_roles_checked(user_id, capabilities)
            if not roles:
                await session.send(
                    _text_chain(
                        "当前尚未绑定终末地或明日方舟账号，请先私聊发送 /ef 绑定 或 /ak 绑定 后再开启自动签到。"
                    )
                )
                return
            existing = await asyncio.to_thread(store.get_subscription, user_id)
            block_reason = (
                await self._block_reason(account, private_target)
                if account is not None
                else None
            )
            preserved_target = bool(
                block_reason and existing is not None and existing.target_user_id
            )
            if block_reason:
                target_platform_arg = None if preserved_target else ""
                target_self_id_arg = None if preserved_target else ""
                target_user_id_arg = None if preserved_target else ""
            else:
                target_platform_arg = platform
                target_self_id_arg = self_id
                target_user_id_arg = raw_user_id
            updated = await asyncio.to_thread(
                store.upsert_subscription,
                user_id,
                enabled=True,
                default_notify_mode=settings.default_notify_mode,
                target_platform=target_platform_arg,
                target_self_id=target_self_id_arg,
                target_user_id=target_user_id_arg,
                clear_pause=True,
                now=now_ts,
            )
            if roles_complete:
                await asyncio.to_thread(
                    store.reconcile_account_states,
                    user_id,
                    {_role_account_group(r) for r in roles},
                    now=now_ts,
                )
            cleared = await asyncio.to_thread(
                store.clear_failed_runs,
                run_date,
                user_id,
                statuses=(RUN_AUTH_FAILED, RUN_FAILED),
            )
            if cleared > 0:
                await asyncio.to_thread(
                    store.clear_notifications,
                    run_date,
                    user_id,
                    kinds=("daily",),
                    kind_prefix="pause:",
                )
                self._card_cache.pop((run_date, user_id), None)

            by_game: dict[str, int] = defaultdict(int)
            for role in roles:
                by_game[role.game] += 1
            games_text = "、".join(
                f"{game_label(g)} {by_game[g]} 个角色"
                for g in sorted(by_game, key=_game_sort_key)
            )
            runs = await asyncio.to_thread(store.list_runs, run_date, user_id)
            done_keys = {(r.game, r.role_key) for r in runs if r.status in {RUN_DONE, RUN_ALREADY}}
            today_done = all((r.game, r.role_key) in done_keys for r in roles)
            hint = _schedule_hint(user_id, now_dt, settings, today_done=today_done)
            lines = [
                "已开启森空岛自动签到（双游戏统一生效）。",
                f"覆盖范围：{games_text}",
                hint,
            ]
            if block_reason and preserved_target:
                if updated.notify_mode == NOTIFY_SILENT:
                    lines.append(f"通知方式：{notify_mode_label(updated.notify_mode)}")
                else:
                    lines.append(
                        f"通知方式：{notify_mode_label(updated.notify_mode)}（已保留此前配置的推送机器人）"
                    )
                    lines.append(
                        "说明：当前机器人不支持主动推送，已保留你原有的简报设置与推送机器人。"
                    )
            elif block_reason:
                if updated.notify_mode == NOTIFY_SILENT:
                    lines.append(f"通知方式：{notify_mode_label(updated.notify_mode)}")
                else:
                    lines.append("通知方式：暂无法主动私聊推送")
                    lines.append(
                        f"说明：{block_reason.rstrip('。')}；自动签到仍会照常执行，收不到简报，请使用 {command_prefix} 自动签到 状态 查看结果。"
                    )
            else:
                lines.append(f"通知方式：{notify_mode_label(updated.notify_mode)}")
                lines.append(
                    f"切换通知方式：{command_prefix} 自动签到 通知 <简报|仅失败|卡片|静默>"
                )
            await session.send(_text_chain("\n".join(lines)))
            return

        if head in _DISABLE_ALIASES:
            sub = await asyncio.to_thread(store.get_subscription, user_id)
            if sub is None or not sub.enabled:
                await session.send(_text_chain("当前未开启森空岛自动签到。"))
                return
            await asyncio.to_thread(
                store.upsert_subscription,
                user_id,
                enabled=False,
                now=now_ts,
            )
            await session.send(_text_chain("已关闭森空岛自动签到。你仍可随时使用 /ef 签到 或 /ak 签到 手动签到。"))
            return

        if head and head not in _STATUS_ALIASES:
            await session.send(
                _text_chain(
                    f"用法：{command_prefix} 自动签到 <开启|关闭|状态|通知 简报|仅失败|卡片|静默>\n"
                    f"  {command_prefix} 自动签到 开启 — 开启每日自动签到（覆盖已绑定的终末地与明日方舟角色）\n"
                    f"  {command_prefix} 自动签到 关闭 — 关闭自动签到\n"
                    f"  {command_prefix} 自动签到 状态 — 查看当前配置与今日执行情况\n"
                    f"  {command_prefix} 自动签到 通知 <简报|仅失败|卡片|静默> — 切换私聊通知模式"
                )
            )
            return

        # Status display
        sub = await asyncio.to_thread(store.get_subscription, user_id)
        capabilities = self._capabilities()
        roles, roles_complete = await self._list_user_roles_checked(user_id, capabilities)
        if roles_complete:
            await asyncio.to_thread(
                store.reconcile_account_states,
                user_id,
                {_role_account_group(r) for r in roles},
                now=now_ts,
            )
        runs = await asyncio.to_thread(store.list_runs, run_date, user_id)
        if sub is None or not sub.enabled:
            bound_note = f"当前已绑定 {len(roles)} 个角色。" if roles else "当前尚未绑定账号。"
            await session.send(
                _text_chain(
                    f"森空岛自动签到：未开启（{bound_note}）\n"
                    f"发送 {command_prefix} 自动签到 开启 即可启用，默认使用“{notify_mode_label(settings.default_notify_mode)}”。"
                )
            )
            return

        states = await asyncio.to_thread(store.list_account_states, user_id)
        paused_states = [s for s in states if s.is_paused]
        state_text = (
            f"已开启（{len(paused_states)} 个账号因凭据连续失效已暂停）"
            if paused_states
            else "已开启"
        )
        done_keys = {(r.game, r.role_key) for r in runs if r.status in TERMINAL_RUN_STATUSES}
        active_roles = [
            r for r in roles
            if not any(s.account_group == _role_account_group(r) and s.is_paused for s in states)
        ]
        today_done = bool(active_roles) and all((r.game, r.role_key) in done_keys for r in active_roles)
        hint = _schedule_hint(user_id, now_dt, settings, today_done=today_done)
        if sub.notify_mode != NOTIFY_SILENT and not sub.target_user_id:
            notify_display = (
                f"暂无法主动私聊推送（收不到简报，如需接收请到支持推送的机器人发送 {command_prefix} 自动签到 开启）"
            )
        else:
            notify_display = notify_mode_label(sub.notify_mode)
        lines = [
            f"森空岛自动签到：{state_text}",
            f"通知方式：{notify_display}",
            hint,
            f"已绑定角色：{len(roles)} 个",
        ]
        if runs:
            lines.append(f"今日执行记录（{run_date}）：")
            for r in sorted(runs, key=lambda item: (_game_sort_key(item.game), item.role_key)):
                lines.append(_format_role_line(r.game, r))
        else:
            lines.append(f"今日执行记录（{run_date}）：待执行")
        if paused_states:
            paused_groups = {s.account_group for s in paused_states}
            paused_games = {r.game for r in roles if _role_account_group(r) in paused_groups}
            lines.append(_rebind_recovery_line(paused_games))
        await session.send(_text_chain("\n".join(lines)))

    def identity_summary(self, user_id: str) -> str:
        sub = self._get_store().get_subscription(user_id)
        if sub is None or not sub.enabled:
            return ""
        paused = [s for s in self._get_store().list_account_states(user_id) if s.is_paused]
        return f"已开启（{len(paused)} 个账号暂停）" if paused else "已开启"

    def merge_identity(self, source: str, target: str) -> None:
        self._get_store().merge_user(source, target)


_service: AutoSigninService | None = None


def auto_signin_service() -> AutoSigninService:
    global _service
    if _service is None:
        _service = AutoSigninService()
    return _service


async def run_auto_signin_tick() -> TickReport:
    return await auto_signin_service().run_tick()


async def handle_auto_signin_command(
    session: Any,
    user_id: str,
    raw_args: str,
    *,
    raw_user_id: str,
    command_prefix: str = "/ef",
) -> None:
    await auto_signin_service().handle_command(
        session,
        user_id,
        raw_args,
        raw_user_id=raw_user_id,
        command_prefix=command_prefix,
    )


async def record_manual_card_view(
    user_id: str,
    game: str,
    roles: Sequence[Any],
    view: Any,
    *,
    role_key_fn: Callable[[Any], str],
    fingerprints: dict[int, str] | None = None,
) -> None:
    await auto_signin_service().record_manual_card_view(
        user_id,
        game,
        roles,
        view,
        role_key_fn=role_key_fn,
        fingerprints=fingerprints,
    )


async def notify_account_rebound(
    user_id: str,
    game: str,
    *,
    role_keys: Sequence[str] | None = None,
) -> None:
    await auto_signin_service().on_account_rebound(user_id, game, role_keys=role_keys)


def install_auto_signin() -> None:
    """Register the shared auto-signin scheduled job and identity participant."""
    settings = core_settings().auto_signin
    interval_minutes = max(1, int(settings.poll_interval_minutes))
    timer.add_job(
        run_auto_signin_tick,
        "interval",
        minutes=interval_minutes,
        id=JOB_ID,
        replace_existing=True,
        max_instances=1,
    )
    identity_registry.register(
        IdentityParticipant(
            name="auto_signin",
            label="森空岛自动签到",
            module=sys.modules[__name__],
            summarize=lambda user_id: auto_signin_service().identity_summary(user_id),
            merge=lambda source, target: auto_signin_service().merge_identity(source, target),
        )
    )


async def close_auto_signin() -> None:
    global _service
    service, _service = _service, None
    if service is not None:
        await service.close()


__all__ = [
    "AutoSigninService",
    "JOB_ID",
    "NOTIFY_MODE_LABELS",
    "TickReport",
    "auto_signin_service",
    "close_auto_signin",
    "format_auto_signin_digest",
    "handle_auto_signin_command",
    "install_auto_signin",
    "is_user_due",
    "notify_account_rebound",
    "notify_mode_label",
    "parse_notify_mode",
    "parse_window_start",
    "record_manual_card_view",
    "run_auto_signin_tick",
    "scheduled_minute_offset",
    "scheduled_slot_datetime",
    "scheduled_slot_label",
    "shanghai_date_str",
    "shanghai_now",
]
