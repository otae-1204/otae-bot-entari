"""Entari command routing for ``/ak``: Arknights Skland binding and attendance.

Registration happens at import time (one command, one Cleanup listener); the
database and HTTP client are created lazily on first use so importing the
plugin never touches ``data/`` or opens a socket.
"""

from __future__ import annotations

import asyncio
import re
import sys
import threading
from pathlib import Path
from typing import Any

from arclet.alconna import Alconna, Args, MultiVar
from arclet.entari import Cleanup, MessageChain, Session, command, listen
from arclet.entari.command import Match
from arclet.letoderea import ExitState
from loguru import logger
from nepattern import AnyString

from otae_bot.identity import IdentityParticipant, registry as identity_registry, resolve_user_id
from otae_bot.messaging import media
from otae_bot.messaging.inbound import event_user_id, is_group
from otae_bot.messaging.prompts import prompt
from otae_bot.pipeline.message_log import sensitive_input
from otae_bot.command_usage import describe_command
from otae_bot.hypergryph.attendance_delivery import build_delivery, deliver
from otae_bot.hypergryph.attendance_registry import (
    AttendanceCapability,
    AttendanceResult,
    AutoSigninRole,
    AutoSigninRoleOutcome,
    collect_companion_outcomes,
    register_attendance_capability,
    signed_outcome,
)
from otae_bot.hypergryph.auto_signin import (
    handle_auto_signin_command,
    notify_account_rebound,
    record_manual_card_view,
)
from otae_bot.hypergryph.skland_coordinator import SKLAND_DOMAIN_API_V1
from otae_bot.groups.features import feature_store, scope_from_event
from otae_bot.hypergryph.captcha import (
    CAPTCHA_GIVE_UP,
    CAPTCHA_GUIDE,
    CAPTCHA_ROUNDS,
    CAPTCHA_TIMEOUT_SECONDS,
    CAPTCHA_UPLOAD_FAILED,
    CaptchaPageUploadError,
    CaptchaPasteError,
    parse_captcha_paste,
    render_geetest_html,
    upload_captcha_page,
)
from otae_bot.infrastructure.http.tls import ashared_ssl_context
from otae_bot.infrastructure.rendering.help_runtime import cached_help_image

from otae_bot.infrastructure.lazy import make_lazy_loader as _make_lazy_loader

_LAZY_IMPORTS = {
    'sign_roles': ('.attendance', 'sign_roles'),
    'sign_one_auto': ('.attendance', 'sign_one_auto'),
    'build_auto_card_view': ('.attendance', 'build_auto_card_view'),
    'ArknightsCipher': ('.crypto', 'ArknightsCipher'),
    'CredentialKeyError': ('.crypto', 'CredentialKeyError'),
    'draw_attendance_card': ('.rendering.cards', 'draw_attendance_card'),
}
__getattr__, _ensure = _make_lazy_loader(globals(), __package__, _LAZY_IMPORTS)
from .client import ArknightsAPIError, ArknightsClient, HypergryphCaptchaRequired, extract_account_token
from .commands import (
    ACCOUNT_ALIASES,
    ACTION_ACCOUNTS,
    ACTION_ATTENDANCE,
    ACTION_AUTO_ATTENDANCE,
    ACTION_BIND,
    ACTION_PRIMARY,
    ACTION_UNBIND,
    ATTENDANCE_ALIASES,
    BIND_ALIASES,
    HELP_ALIASES,
    PRIMARY_ALIASES,
    PRIVATE_ONLY_NOTICE,
    ROOT_ALIASES,
    UNBIND_ALIASES,
    UNBIND_NEEDS_SELECTOR,
    format_accounts,
    format_help,
    format_selector_failure,
    parse_command,
    requires_private_chat,
)
from .models import AttendanceCardView, format_attendance_report
from .store import ArknightsStore

CANCEL_WORDS = {"取消", "cancel", "q", "quit"}
PHONE_PATTERN = re.compile(r"1\d{10}")
CODE_PATTERN = re.compile(r"\d{4,8}")

BIND_METHOD_PROMPT = (
    "请选择绑定方式：\n1. Token 绑定\n2. 手机号验证码绑定\n"
    "回复 1 或 2；回复“取消”退出。"
)
TOKEN_GUIDE = (
    "请在浏览器登录森空岛后打开：\nhttps://web-api.skland.com/account/info/hg\n"
    "页面会返回形如 {\"code\":0,\"data\":{\"content\":\"……\"},\"msg\":\"……\"} 的内容。\n"
    "请只复制 data.content 双引号内的 Token，不要复制整段 JSON，也不要复制这里的示例。\n"
    "绑定的角色会取自该鹰角账号下全部明日方舟官服与 B服 角色。\n"
    "请勿在群聊或其他平台公开该内容。"
)
TOKEN_PROMPT = "请发送 data.content 双引号内的 Token；回复“取消”退出。"
PHONE_PROMPT = "请输入用于鹰角账号登录的手机号；回复“取消”退出。"
CODE_PROMPT = "验证码已发送，请输入短信验证码；回复“取消”退出。"
CAPTCHA_PROMPT = "请发送验证页面显示的一整行结果；回复“取消”退出。"
CANCELLED_TEXT = "绑定已取消或等待超时。"
PRIMARY_NEEDS_SELECTOR = "请指定要设为主账号的角色：/ak 主账号 <编号|昵称|UID后四位>。"

describe_command(
    ROOT_ALIASES,
    display="/ak",
    subcommands={
        **dict.fromkeys(ATTENDANCE_ALIASES, "签到"), **dict.fromkeys(BIND_ALIASES, "绑定"),
        **dict.fromkeys(ACCOUNT_ALIASES, "账号"), **dict.fromkeys(PRIMARY_ALIASES, "主账号"),
        **dict.fromkeys(UNBIND_ALIASES, "解绑"), **dict.fromkeys(HELP_ALIASES, "帮助"),
    },
)

_arknights_alconna = Alconna(list(ROOT_ALIASES), Args["rest;?", MultiVar(AnyString)])

_store: ArknightsStore | None = None
_store_lock = threading.Lock()
_client: ArknightsClient | None = None


def _store_instance() -> ArknightsStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = ArknightsStore()
        return _store


async def _client_instance() -> ArknightsClient:
    global _client
    if _client is None:
        # The first request runs on the event loop: build the shared TLS context
        # in a worker thread so the client's own lookup is only a cache hit.
        await ashared_ssl_context(trust_env=False)
        if _client is None:
            _client = ArknightsClient()
    return _client


def _rest(match: Any) -> str:
    if not getattr(match, "available", False):
        return ""
    value = getattr(match, "result", "")
    if isinstance(value, tuple):
        return " ".join(str(item) for item in value).strip()
    return str(value).strip() if value is not None else ""


async def _prompt_text(session: Session, message: str, *, timeout: int) -> str | None:
    answer = await prompt(session, message, timeout=timeout)
    if answer is None:
        return None
    text = answer.extract_plain_text() if hasattr(answer, "extract_plain_text") else str(answer or "")
    text = text.strip()
    if not text or text.casefold() in CANCEL_WORDS:
        return None
    return text


@command.on(_arknights_alconna)
async def handle_arknights(session: Session, rest: Match[tuple[str, ...]]) -> None:
    await _dispatch(session, parse_command(_rest(rest)))


async def _dispatch(session: Session, command) -> None:
    _ensure('CredentialKeyError')
    event = session.event
    try:
        if command.error:
            await session.send(command.error)
            return
        handled = {
            ACTION_BIND,
            ACTION_ACCOUNTS,
            ACTION_PRIMARY,
            ACTION_UNBIND,
            ACTION_ATTENDANCE,
            ACTION_AUTO_ATTENDANCE,
        }
        if command.action not in handled:
            return await _send_arknights_help(session)

        raw_id = event_user_id(event)
        group = is_group(event)
        if requires_private_chat(command.action) and group:
            await session.send(PRIVATE_ONLY_NOTICE)
            return

        user_id = await resolve_user_id(session.account, raw_id)
        if command.action == ACTION_BIND:
            # The [message] log hides codes and tokens this user sends until the dialog ends.
            with sensitive_input(raw_id):
                return await _handle_bind(session, user_id)
        if command.action == ACTION_ACCOUNTS:
            return await _handle_accounts(session, user_id, reveal_uid=not group)
        if command.action == ACTION_PRIMARY:
            return await _handle_primary(session, user_id, command.selector, reveal_uid=not group)
        if command.action == ACTION_UNBIND:
            return await _handle_unbind(session, user_id, command.selector, reveal_uid=not group)
        if command.action == ACTION_AUTO_ATTENDANCE:
            return await handle_auto_signin_command(
                session,
                user_id,
                command.selector,
                raw_user_id=raw_id,
                command_prefix="/ak",
            )
        return await _handle_attendance(session, user_id, command.selector)
    except CredentialKeyError as exc:
        await session.send(str(exc))
        return
    except ArknightsAPIError as exc:
        logger.warning(
            f"[arknights] api request failed operation={exc.operation} code={exc.code or 'unknown'}"
        )
        await session.send(str(exc))
        return
    except ExitState:
        raise
    except Exception as exc:  # noqa: BLE001 - report instead of crashing the bot
        logger.error(
            f"[arknights] command failed error_type={type(exc).__module__}.{type(exc).__name__}"
        )
        await session.send("明日方舟森空岛功能暂时不可用，请稍后重试。")
        return


# ------------------------------------------------------------------ binding


async def _send_arknights_help(session: Session) -> None:
    # 按页面比例随机挑插画并运行时渲染；渲染不可用时回退到仓库里的静态帮助图。
    image = await cached_help_image("ak")
    if image and Path(image).is_file():
        await session.send(MessageChain([media.image_file(image)]))
        return
    await session.send(format_help())


async def _handle_bind(session: Session, user_id: str) -> None:
    # Resolve the key before prompting: a missing key must not start a dialog.
    _ensure('ArknightsCipher')
    cipher = ArknightsCipher.from_settings()
    method = await _prompt_text(session, BIND_METHOD_PROMPT, timeout=90)
    if method is None:
        await session.send(CANCELLED_TEXT)
        return
    normalized = method.casefold()
    if normalized in {"1", "token", "t"}:
        account_token = await _bind_token(session)
    elif normalized in {"2", "短信", "手机", "sms", "phone"}:
        account_token = await _bind_phone(session, user_id)
    else:
        await session.send("未识别绑定方式，绑定已取消。")
        return
    if not account_token:
        return None

    roles = await (await _client_instance()).discover_roles(account_token)
    if not roles:
        await session.send(
            "该鹰角账号下未找到明日方舟角色（支持官服与 B服；请确认已在森空岛绑定角色）。"
        )
        return
    store = await asyncio.to_thread(_store_instance)
    previous_roles = await asyncio.to_thread(store.list_roles, user_id)
    previous = {(role.uid, role.game_id) for role in previous_roles}
    bound = await asyncio.to_thread(store.bind_roles, user_id, account_token, roles, cipher)
    await notify_account_rebound(
        user_id, "arknights", role_keys=[f"{r.game_id}:{r.uid}" for r in roles]
    )
    selected = {(role.uid, role.game_id) for role in roles}
    added = len(selected - previous)
    updated = len(selected) - added
    summary = f"绑定完成：新增 {added} 个角色"
    if updated:
        summary += f"，更新 {updated} 个角色"
    summary += f"；当前共 {len(bound)} 个角色。"
    lines = [summary]
    lines.extend(
        f"- {role.nickname} · {role.channel_name or f'渠道 {role.game_id}'} · UID {role.uid}"
        for role in roles
    )
    lines.append("可在私聊使用 /ak 签到 立即签到，或 /ak 账号 查看编号。")
    await session.send("\n".join(lines))


async def _bind_token(session: Session) -> str | None:
    await session.send(TOKEN_GUIDE)
    raw = await _prompt_text(session, TOKEN_PROMPT, timeout=150)
    if raw is None:
        await session.send(CANCELLED_TEXT)
        return None
    token = extract_account_token(raw)
    if not token:
        await session.send("未识别到有效 Token，绑定已取消。")
        return None
    return token


async def _bind_phone(session: Session, user_id: str) -> str | None:
    phone = await _prompt_text(session, PHONE_PROMPT, timeout=90)
    if phone is None:
        await session.send(CANCELLED_TEXT)
        return None
    if not PHONE_PATTERN.fullmatch(phone):
        await session.send("手机号格式不正确，绑定已取消。")
        return None
    client = await _client_instance()
    if not await _send_phone_code(session, client, user_id, phone):
        return None
    code = await _prompt_text(session, CODE_PROMPT, timeout=120)
    if code is None:
        await session.send(CANCELLED_TEXT)
        return None
    if not CODE_PATTERN.fullmatch(code):
        await session.send("验证码格式不正确，绑定已取消。")
        return None
    return await client.token_by_phone_code(phone, code)


def _bind_log(user_id: str, step: str, **fields) -> None:
    # Steps only: never a phone number, SMS code or captcha token.
    details = "".join(f" {key}={value}" for key, value in fields.items())
    logger.info(f"[arknights-bind] user={user_id} step={step}{details}")


async def _send_phone_code(session: Session, client: ArknightsClient, user_id: str, phone: str) -> bool:
    """Send the SMS code; when Hypergryph asks for a GeeTest check, let the user solve it first."""
    captcha = None
    for attempt in range(1, CAPTCHA_ROUNDS + 2):
        try:
            await client.send_phone_code(phone, captcha=captcha)
            return True
        except HypergryphCaptchaRequired as required:
            _bind_log(user_id, "captcha_required", attempt=attempt)
            if attempt > CAPTCHA_ROUNDS:
                break
            captcha = await _solve_captcha(session, user_id, required)
            if captcha is None:
                return False
    _bind_log(user_id, "abort", at="captcha", reason="rounds")
    await session.send(CAPTCHA_GIVE_UP)
    return False


async def _solve_captcha(session: Session, user_id: str, required: HypergryphCaptchaRequired) -> dict[str, str] | None:
    html = render_geetest_html(gt=required.gt, challenge=required.challenge, new_captcha=required.new_captcha)
    try:
        link = await upload_captcha_page(html)
    except CaptchaPageUploadError:
        _bind_log(user_id, "abort", at="captcha", reason="upload")
        await session.send(CAPTCHA_UPLOAD_FAILED)
        return None
    _bind_log(user_id, "captcha_page_sent")
    await session.send(f"{CAPTCHA_GUIDE}\n{link}")
    paste = await _prompt_text(session, CAPTCHA_PROMPT, timeout=CAPTCHA_TIMEOUT_SECONDS)
    if paste is None:
        await session.send(CANCELLED_TEXT)
        return None
    try:
        captcha = parse_captcha_paste(paste)
    except CaptchaPasteError as exc:
        _bind_log(user_id, "abort", at="captcha", reason="format")
        await session.send(f"{exc}绑定已取消。")
        return None
    _bind_log(user_id, "captcha_received")
    return captcha


# ------------------------------------------------------------- account admin


async def _handle_accounts(session: Session, user_id: str, *, reveal_uid: bool) -> None:
    roles = await asyncio.to_thread(_companion_roles, user_id)
    await session.send(format_accounts(roles, reveal_uid=reveal_uid))


async def _handle_primary(session: Session, user_id: str, selector: str, *, reveal_uid: bool) -> None:
    if not selector.strip():
        await session.send(PRIMARY_NEEDS_SELECTOR)
        return
    store = await asyncio.to_thread(_store_instance)
    resolution = await asyncio.to_thread(store.set_primary, user_id, selector)
    if not resolution.resolved or resolution.role is None:
        await session.send(format_selector_failure(resolution, reveal_uid=reveal_uid))
        return
    role = resolution.role
    await notify_account_rebound(
        user_id, "arknights", role_keys=(f"{role.game_id}:{role.uid}",)
    )
    await session.send(
        f"已将 {role.nickname}（{role.server_label} · UID {role.masked_uid}）设为主账号。"
    )


async def _handle_unbind(session: Session, user_id: str, selector: str, *, reveal_uid: bool) -> None:
    if not selector.strip():
        await session.send(UNBIND_NEEDS_SELECTOR)
        return
    store = await asyncio.to_thread(_store_instance)
    resolution = await asyncio.to_thread(store.unbind, user_id, selector)
    if not resolution.resolved or resolution.role is None:
        await session.send(format_selector_failure(resolution, reveal_uid=reveal_uid))
        return
    role = resolution.role
    await session.send(
        f"已解绑 {role.nickname}（{role.server_label} · UID {role.masked_uid}）。"
        "如该凭据已无其他角色引用，加密凭据已同步清理。"
    )


# ---------------------------------------------------------------- attendance


async def _handle_attendance(session: Session, user_id: str, selector: str) -> None:
    _ensure('ArknightsCipher', 'sign_roles')
    event = session.event
    bot = session.account
    group = is_group(event)
    cipher = ArknightsCipher.from_settings()
    store = await asyncio.to_thread(_store_instance)
    roles, resolution = await asyncio.to_thread(store.resolve_roles, user_id, selector)
    if not roles:
        await session.send(format_selector_failure(resolution, reveal_uid=not group))
        return
    view = await sign_roles(store, await _client_instance(), cipher, roles)
    await _sync_manual_arknights_attendance(user_id, roles, view)
    outcomes = [
        signed_outcome(
            "arknights",
            png=await _attendance_png(view),
            text=format_attendance_report(view, reveal_uid=not group),
        )
    ]
    # The selector only chose Arknights roles.  A bound Endfield account is
    # signed in full below, unless this group switched Endfield off.
    scope = scope_from_event(bot, event)
    outcomes.extend(
        await collect_companion_outcomes(
            user_id,
            current="arknights",
            group=group,
            enabled=lambda feature: feature_store.is_enabled(scope, feature),
        )
    )
    await deliver(session.send, await build_delivery(outcomes))


async def _attendance_png(view: AttendanceCardView) -> bytes | None:
    """Render the card, or return ``None`` so the caller sends full text."""
    _ensure('draw_attendance_card')
    try:
        return await draw_attendance_card(view)
    except ExitState:
        raise
    except Exception as exc:  # noqa: BLE001 - the text result must still be delivered
        logger.warning(
            f"[arknights] attendance card render failed error_type={type(exc).__name__}"
        )
        return None


# ------------------------------------- attendance started by /ef 签到


def _companion_roles(user_id: str) -> list:
    """Every role this user bound, without touching credentials."""
    return _store_instance().list_roles(user_id)


async def _companion_attendance(user_id: str, *, group: bool) -> AttendanceResult:
    """Sign every bound Arknights role after ``/ef 签到`` signed Endfield."""
    _ensure('ArknightsCipher', 'CredentialKeyError', 'sign_roles')
    store = await asyncio.to_thread(_store_instance)
    roles = await asyncio.to_thread(store.list_roles, user_id)
    if not roles:
        return AttendanceResult(ok=False, text="尚未绑定明日方舟账号，请私聊使用 /ak 绑定。")
    try:
        # Resolve the key only once the user actually has roles here, so an
        # unbound user never sees a credential configuration error.
        cipher = ArknightsCipher.from_settings()
    except CredentialKeyError as exc:
        return AttendanceResult(ok=False, text=str(exc))
    view = await sign_roles(store, await _client_instance(), cipher, roles)
    await _sync_manual_arknights_attendance(user_id, roles, view)
    return AttendanceResult(
        png=await _attendance_png(view),
        text=format_attendance_report(view, reveal_uid=not group),
    )


def _identity_summary(user_id: str) -> str:
    roles = _companion_roles(user_id)
    return f"{len(roles)} 个角色" if roles else ""


def _merge_identity(source: str, target: str) -> None:
    _store_instance().merge_user(source, target)


identity_registry.register(IdentityParticipant(
    name="arknights", label="明日方舟", module=sys.modules[__name__],
    summarize=_identity_summary, merge=_merge_identity,
))


async def _sync_manual_arknights_attendance(user_id: str, roles, view) -> None:
    store = await asyncio.to_thread(_store_instance)
    fps = await asyncio.to_thread(store.credential_fingerprints, user_id)
    await record_manual_card_view(
        user_id,
        "arknights",
        roles,
        view,
        role_key_fn=lambda role: f"{role.game_id}:{role.uid}",
        fingerprints=fps,
    )


def _auto_roles(user_id: str) -> list[AutoSigninRole]:
    store = _store_instance()
    roles = store.list_roles(user_id)
    if not roles:
        return []
    fps = store.credential_fingerprints(user_id)
    return [
        AutoSigninRole(
            game="arknights",
            role_key=f"{role.game_id}:{role.uid}",
            nickname=role.nickname,
            server_label=role.server_label,
            masked_uid=role.masked_uid,
            account_group=fps.get(int(role.credential_id), ""),
            path_domain=SKLAND_DOMAIN_API_V1,
        )
        for role in roles
    ]


async def _auto_sign_role(user_id: str, role_key: str) -> AutoSigninRoleOutcome:
    _ensure('ArknightsCipher', 'CredentialKeyError', 'sign_one_auto')
    store = await asyncio.to_thread(_store_instance)
    roles = await asyncio.to_thread(store.list_roles, user_id)
    target = next((r for r in roles if f"{r.game_id}:{r.uid}" == role_key), None)
    if target is None:
        return AutoSigninRoleOutcome(
            game="arknights",
            role_key=role_key,
            nickname="",
            server_label="",
            masked_uid="",
            status="failed",
            message="角色已解绑",
            error_kind="config",
        )
    try:
        cipher = ArknightsCipher.from_settings()
    except CredentialKeyError as exc:
        return AutoSigninRoleOutcome(
            game="arknights",
            role_key=role_key,
            nickname=target.nickname,
            server_label=target.server_label,
            masked_uid=target.masked_uid,
            status="failed",
            message=str(exc),
            error_kind="config",
        )
    return await sign_one_auto(store, await _client_instance(), cipher, target)


async def _auto_render_card(user_id: str, outcomes: list[AutoSigninRoleOutcome]) -> bytes | None:
    _ensure('build_auto_card_view')
    return await _attendance_png(build_auto_card_view(outcomes))


register_attendance_capability(
    AttendanceCapability(
        game="arknights",
        owner=__name__,
        module=sys.modules[__name__],
        roles=_companion_roles,
        sign=_companion_attendance,
        auto_roles=_auto_roles,
        sign_role=_auto_sign_role,
        render_auto_card=_auto_render_card,
        path_domain=SKLAND_DOMAIN_API_V1,
    )
)


@listen(Cleanup)
async def _close_arknights_state() -> None:
    """Release the SQLite connection and the owned HTTP client on shutdown."""
    global _store, _client
    store, _store = _store, None
    client, _client = _client, None
    if store is not None:
        await asyncio.to_thread(store.close)
    if client is not None:
        await client.close()
