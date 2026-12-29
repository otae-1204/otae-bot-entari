"""Per-role Endfield attendance orchestration.

Kept free of Entari imports so the loop can be exercised directly in tests: one
character failing (expired credential, network error, duplicate request, storage
fault) must never stop the remaining characters from being signed in.  Both
``/ef 签到`` and ``/ak 签到`` (which also signs a bound Endfield account) call
:func:`sign_roles` and then render the returned view with this game's own card.
Scheduled auto-signin shares :func:`_execute_one` via :func:`sign_one_auto`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from time import time

from loguru import logger

from otae_bot.hypergryph.attendance_registry import (
    AutoSigninRoleOutcome,
    serialize_attendance_card_data,
)
from otae_bot.hypergryph.skland_coordinator import (
    is_skland_rate_limit_error,
    is_skland_waf_block,
)

from .account.client import AttendanceResult, EndfieldAPIError, is_authentication_error
from .account.crypto import CredentialKeyError
from .account.i18n import server_label
from .catalog.models import (
    AttendanceCardView,
    AttendanceMilestoneView,
    AttendanceRewardView,
    AttendanceRoleView,
)
from .gacha.service import (
    ROLE_TASKS,
    RoleTaskRegistry,
    TaskAlreadyRunning,
    format_timestamp,
)

FAILURE_RETRY_MESSAGE = "签到失败，请稍后重试"


def _endfield_server_label(role) -> str:
    # 渠道名（官服/B服）与明日方舟取自同一个 binding 字段；旧绑定没有这一列时
    # 回退到 server_name 的地区标签（国服/亚服），不会凭空编一个渠道。
    return getattr(role, "channel_name", "") or server_label(role.server_name or role.server_id)


def _classify_endfield_error(exc: EndfieldAPIError) -> str:
    code = str(exc.code or "")
    text = str(exc)
    if is_skland_waf_block(code):
        return "waf_405"
    if is_skland_rate_limit_error(code, text):
        return "rate_limit"
    if is_authentication_error(exc):
        return "auth_expired"
    if code in {"500", "502", "503", "504", ""} or "网络" in text:
        return "network"
    return "other"


def build_attendance_view(role, result: AttendanceResult) -> AttendanceRoleView:
    """Convert one role plus its API result into a display-only view.

    The UID stays masked here: the same card is rendered in group chats and in
    private chats, and this game never reveals the full role id in an image.
    """
    return AttendanceRoleView(
        nickname=role.nickname,
        uid=role.masked_uid,
        server_name=_endfield_server_label(role),
        status=result.status,
        message=result.message,
        rewards=[
            AttendanceRewardView(item.name, item.count, item.icon_url)
            for item in result.rewards
        ],
        monthly_count=result.monthly_count,
        calendar_days=result.calendar_days,
        milestones=[
            AttendanceMilestoneView(item.day, item.reward.count, item.reward.icon_url)
            for item in result.milestones
        ],
    )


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
            f"[endfield-account] credential read failed: stored_role={getattr(role, 'id', '?')} "
            f"error_type={type(exc).__name__}"
        )
        return AttendanceResult("failed", FAILURE_RETRY_MESSAGE), "other", 0.0

    try:
        async with active.claim(role):
            result = await client.attendance(token, role, background=background)
    except TaskAlreadyRunning as exc:
        return AttendanceResult("failed", str(exc)), "busy", 0.0
    except EndfieldAPIError as exc:
        return (
            AttendanceResult("failed", str(exc)),
            _classify_endfield_error(exc),
            float(exc.retry_after_seconds or 0.0),
        )
    except Exception as exc:  # noqa: BLE001 - one role must not abort the batch
        logger.error(
            f"[endfield-account] attendance failed: stored_role={getattr(role, 'id', '?')} "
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
    """Sign one stored role in and always return a view (never raise).

    Every failure mode — key/decryption problems, a locked database, a duplicate
    in-flight request, an API error — is contained here so one broken character
    cannot abort the rest of the batch.  ``CancelledError`` is a ``BaseException``
    and therefore still propagates, which releases the claim below.
    """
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
    """Sign one Endfield role in background mode and return a structured auto-signin outcome."""
    result, error_kind, retry_after = await _execute_one(
        store, client, cipher, role, background=True, registry=registry
    )
    slabel = _endfield_server_label(role)
    rewards_text, card_data = serialize_attendance_card_data(
        result,
        nickname=role.nickname,
        server_label=slabel,
        masked_uid=role.masked_uid,
    )
    return AutoSigninRoleOutcome(
        game="endfield",
        role_key=f"{role.server_id}:{role.role_id}",
        nickname=role.nickname,
        server_label=slabel,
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
    """Rebuild a full Endfield attendance card view from persisted auto-signin outcomes."""
    views: list[AttendanceRoleView] = []
    for item in outcomes:
        data = item.card_data or {}
        rewards = [
            AttendanceRewardView(
                str(r.get("name") or ""),
                int(r.get("count") or 1),
                str(r.get("icon_url") or ""),
            )
            for r in (data.get("rewards") or ())
            if isinstance(r, dict)
        ]
        milestones = [
            AttendanceMilestoneView(
                int(m.get("day") or 0),
                int(m.get("count") or 0),
                str(m.get("icon_url") or ""),
            )
            for m in (data.get("milestones") or ())
            if isinstance(m, dict)
        ]
        cal_days = data.get("calendar_days")
        views.append(
            AttendanceRoleView(
                nickname=item.nickname,
                uid=item.masked_uid,
                server_name=item.server_label,
                status=item.status,
                message=str(data.get("message") or item.message or ("今日已签到" if item.status == "already" else "签到成功")),
                rewards=rewards,
                monthly_count=item.monthly_count,
                calendar_days=cal_days if isinstance(cal_days, int) else None,
                milestones=milestones,
            )
        )
    return AttendanceCardView(
        roles=views,
        generated_at=generated_at if generated_at is not None else format_timestamp(int(time())),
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
    """Sign every given role and collect the display views in order."""
    views: list[AttendanceRoleView] = []
    for role in roles:
        views.append(await sign_one(store, client, cipher, role, registry=registry))
    return AttendanceCardView(
        roles=views,
        generated_at=generated_at if generated_at is not None else format_timestamp(int(time())),
    )


def format_attendance_report(view: AttendanceCardView) -> str:
    """Full plain-text result used when the card cannot be rendered.

    UIDs are already masked in the view, so the group and private chat forms are
    identical; no extra masking decision is needed here.
    """
    lines = [f"终末地森空岛签到结果（{len(view.roles)} 个角色）"]
    if not view.roles:
        lines.append("没有可签到的角色。")
    for index, role in enumerate(view.roles, 1):
        lines.append(f"{index}. {role.nickname} · {role.server_name} · UID {role.uid}")
        if role.status == "success":
            rewards = "、".join(f"{item.name} × {item.count}" for item in role.rewards)
            lines.append(f"   签到成功{f'：{rewards}' if rewards else '（无奖励明细）'}")
        elif role.status == "already":
            lines.append("   今日已签到，无需重复签到")
        else:
            reason = (role.message or "").strip() or FAILURE_RETRY_MESSAGE
            lines.append(f"   签到失败：{reason}")
        if role.status in {"success", "already"} and role.monthly_count is not None:
            lines.append(f"   本月累签 {role.monthly_count} 天")
    if view.generated_at:
        lines.append(f"生成时间：{view.generated_at}")
    return "\n".join(lines)


__all__ = [
    "FAILURE_RETRY_MESSAGE",
    "build_attendance_view",
    "build_auto_card_view",
    "format_attendance_report",
    "sign_one",
    "sign_one_auto",
    "sign_roles",
]
