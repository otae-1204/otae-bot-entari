"""Per-role attendance orchestration for Arknights.

``sign_one`` (manual) and ``sign_one_auto`` (scheduled) share ``_execute_one``
so credential decryption, role locking, client invocation and error handling
have a single source of truth.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence

from loguru import logger

from otae_bot.hypergryph.attendance_registry import (
    AutoSigninRoleOutcome,
    serialize_attendance_card_data,
)

from .client import ArknightsAPIError, AttendanceResult
from .crypto import CredentialKeyError
from .models import (
    AttendanceCardView,
    AttendanceMilestoneView,
    AttendanceRewardView,
    AttendanceRoleView,
    build_attendance_view,
    format_local_timestamp,
)
from .tasks import ROLE_TASKS, RoleTaskRegistry, TaskAlreadyRunning

FAILURE_RETRY_MESSAGE = "签到失败，请稍后重试"


def _classify_arknights_error(exc: ArknightsAPIError) -> str:
    if exc.waf_blocked:
        return "waf_405"
    if exc.rate_limited:
        return "rate_limit"
    if exc.auth_failed:
        return "auth_expired"
    code = str(exc.code or "")
    if code in {"500", "502", "503", "504", ""} or "网络" in str(exc):
        return "network"
    return "other"


async def _execute_one(
    store,
    client,
    cipher,
    role,
    *,
    background: bool,
    registry: RoleTaskRegistry | None,
) -> tuple[AttendanceResult, str, float]:
    """Run one role sign-in and return ``(result, error_kind, retry_after_seconds)``."""
    active = registry if registry is not None else ROLE_TASKS
    try:
        token = await asyncio.to_thread(store.decrypt_token, role, cipher)
    except (CredentialKeyError, LookupError) as exc:
        return AttendanceResult("failed", str(exc)), "config", 0.0
    except Exception as exc:  # noqa: BLE001 - a storage fault must not abort the batch
        logger.error(
            f"[arknights] credential read failed: stored_role={getattr(role, 'id', '?')} "
            f"error_type={type(exc).__name__}"
        )
        return AttendanceResult("failed", FAILURE_RETRY_MESSAGE), "other", 0.0

    try:
        async with active.claim(role):
            result = await client.attendance(token, role, background=background)
    except TaskAlreadyRunning as exc:
        return AttendanceResult("failed", str(exc)), "busy", 0.0
    except ArknightsAPIError as exc:
        return (
            AttendanceResult("failed", str(exc)),
            _classify_arknights_error(exc),
            float(exc.retry_after_seconds or 0.0),
        )
    except Exception as exc:  # noqa: BLE001 - one role must not abort the batch
        logger.error(
            f"[arknights] attendance failed: stored_role={getattr(role, 'id', '?')} "
            f"error_type={type(exc).__name__}"
        )
        return AttendanceResult("failed", FAILURE_RETRY_MESSAGE), "other", 0.0
    return result, "", 0.0


async def sign_one(
    store,
    client,
    cipher,
    role,
    *,
    registry: RoleTaskRegistry | None = None,
) -> AttendanceRoleView:
    """Sign one stored role in and always return a view (never raise)."""
    result, _kind, _retry_after = await _execute_one(
        store, client, cipher, role, background=False, registry=registry
    )
    return build_attendance_view(role, result)


async def sign_one_auto(
    store,
    client,
    cipher,
    role,
    *,
    registry: RoleTaskRegistry | None = None,
) -> AutoSigninRoleOutcome:
    """Sign one Arknights role in background mode and return a structured auto-signin outcome."""
    result, error_kind, retry_after = await _execute_one(
        store, client, cipher, role, background=True, registry=registry
    )
    rewards_text, card_data = serialize_attendance_card_data(
        result,
        nickname=role.nickname,
        server_label=role.server_label,
        masked_uid=role.masked_uid,
    )
    return AutoSigninRoleOutcome(
        game="arknights",
        role_key=f"{role.game_id}:{role.uid}",
        nickname=role.nickname,
        server_label=role.server_label,
        masked_uid=role.masked_uid,
        status=result.status,
        message=result.message,
        rewards_text=rewards_text,
        monthly_count=result.monthly_count,
        error_kind=error_kind,
        retry_after_seconds=retry_after,
        card_data=card_data,
    )


def build_auto_card_view(
    outcomes: Sequence[AutoSigninRoleOutcome],
    *,
    generated_at: str | None = None,
) -> AttendanceCardView:
    """Rebuild a full Arknights attendance card view from persisted auto-signin outcomes."""
    views: list[AttendanceRoleView] = []
    for item in outcomes:
        data = item.card_data or {}
        rewards = tuple(
            AttendanceRewardView(str(r.get("name") or ""), int(r.get("count") or 1))
            for r in (data.get("rewards") or ())
            if isinstance(r, dict)
        )
        milestones = tuple(
            AttendanceMilestoneView(
                day=int(m.get("day") or 0),
                name=str(m.get("name") or ""),
                count=int(m.get("count") or 0),
                done=bool(m.get("done", False)),
                available=bool(m.get("available", False)),
            )
            for m in (data.get("milestones") or ())
            if isinstance(m, dict)
        )
        daily_progress = tuple(bool(x) for x in (data.get("daily_progress") or ()))
        views.append(
            AttendanceRoleView(
                nickname=item.nickname,
                uid=item.masked_uid,
                full_uid=item.masked_uid,
                channel_name=item.server_label,
                status=item.status,
                message=str(data.get("message") or item.message or ("今日已签到" if item.status == "already" else "签到成功")),
                rewards=rewards,
                monthly_count=item.monthly_count,
                milestones=milestones,
                daily_progress=daily_progress,
            )
        )
    return AttendanceCardView(
        roles=tuple(views),
        generated_at=generated_at if generated_at is not None else format_local_timestamp(),
    )


async def sign_roles(
    store,
    client,
    cipher,
    roles: Sequence,
    *,
    registry: RoleTaskRegistry | None = None,
    generated_at: str | None = None,
) -> AttendanceCardView:
    views: list[AttendanceRoleView] = []
    for role in roles:
        views.append(await sign_one(store, client, cipher, role, registry=registry))
    return AttendanceCardView(
        roles=tuple(views),
        generated_at=generated_at if generated_at is not None else format_local_timestamp(),
    )


__all__: Iterable[str] = ("build_auto_card_view", "sign_one", "sign_one_auto", "sign_roles")
