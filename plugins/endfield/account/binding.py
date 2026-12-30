"""终末地 /ef 绑定 的对话流程（服务器与授权方式选择、Token / 手机验证码 / 人机验证 / 扫码、角色选择）。"""

from __future__ import annotations

import asyncio
import re
import unicodedata

from arclet.entari import MessageChain, Session, Text
from arclet.letoderea import ExitState
from loguru import logger
from satori import ChannelType

from otae_bot.accounts.runtime import supports_qr_login
from otae_bot.hypergryph.auto_signin import notify_account_rebound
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
from otae_bot.infrastructure.rendering.executor import run_image_render
from otae_bot.messaging.media import png
from otae_bot.messaging.prompts import prompt

from ..state import account_store, official_client, ownership_stats_service
from .client import (
    ACCOUNT_PROVIDER_CN,
    ACCOUNT_PROVIDER_SKPORT,
    encode_account_credential,
    EndfieldAPIError,
    EndfieldConnectionError,
    HypergryphCaptchaRequired,
)
from .crypto import CredentialCipher
from .i18n import is_skport_role, role_server_label, server_label
from .store import RoleCandidate


BINDING_SELECT_ATTEMPTS = 3
QR_TIMEOUT_SECONDS = 150
QR_POLL_SECONDS = 2
_QR_METHODS = {"3", "二维码", "扫码", "qr", "qrcode"}
_TOKEN_PROMPT = "请发送 Token 或页面返回的完整 JSON，回复“取消”可退出。"


_BINDING_STOPPED = {
    "cancel": "已取消绑定。",
    "timeout": "等待回复超时，绑定已取消；需要时请重新发送 /ef 绑定。",
    "invalid": f"连续 {BINDING_SELECT_ATTEMPTS} 次未选中有效角色，绑定已取消；需要时请重新发送 /ef 绑定。",
}


class _BindingStopped(Exception):
    """The user cancelled, a prompt timed out, or role selection stayed invalid."""

    def __init__(self, stage: str, reason: str):
        super().__init__(stage, reason)
        self.stage, self.reason = stage, reason


def _binding_log(qq_user_id: str, step: str, **fields) -> None:
    # Steps and counts only: never a phone number, SMS code or token.
    details = "".join(f" {key}={value}" for key, value in fields.items())
    logger.info(f"[endfield-bind] user={qq_user_id} step={step}{details}")


async def _prompt_binding(session: Session, message: str, *, timeout: int, stage: str) -> str:
    answer = await prompt(session, message, timeout=timeout)
    if answer is None:
        raise _BindingStopped(stage, "timeout")
    text = answer.extract_plain_text() if hasattr(answer, "extract_plain_text") else str(answer or "")
    text = text.strip()
    if not text or text.casefold() in {"取消", "cancel", "q", "quit"}:
        raise _BindingStopped(stage, "cancel")
    return text


async def _handle_binding(session, qq_user_id: str, cipher: CredentialCipher) -> None:
    _binding_log(qq_user_id, "start")
    try:
        return await _run_binding(session, qq_user_id, cipher)
    except _BindingStopped as stopped:
        _binding_log(qq_user_id, stopped.reason, at=stopped.stage)
        await session.send(_BINDING_STOPPED[stopped.reason])
        return
    except EndfieldAPIError as exc:
        _binding_log(qq_user_id, "failed", operation=exc.operation, code=exc.code)
        raise


async def _run_binding(session, qq_user_id: str, cipher: CredentialCipher) -> None:
    channel = session.event.channel
    qr_enabled = channel is not None and channel.type == ChannelType.DIRECT and supports_qr_login(session.account)
    cn_methods = "Token、短信验证与扫码" if qr_enabled else "Token 与短信验证"
    region = await _prompt_binding(
        session,
        f"请选择服务器分区\n1. 国服（森空岛，支持 {cn_methods}）\n"
        "2. 国际服（SKPORT，亚服 / 欧美服，支持 Token）\n"
        "回复数字 1 或 2，如需放弃请回复“取消”。",
        timeout=90,
        stage="region",
    )
    normalized_region = region.casefold()
    requested_server = server_label(normalized_region)
    if normalized_region in {"1", "国服", "cn", "china"}:
        provider = ACCOUNT_PROVIDER_CN
    elif normalized_region in {"2", "国际服", "國際服", "global", "skport", "gryphline"}:
        provider = ACCOUNT_PROVIDER_SKPORT
        requested_server = ""
    elif not normalized_region.isdecimal() and requested_server in {"亚服", "欧美服"}:
        provider = ACCOUNT_PROVIDER_SKPORT
    else:
        _binding_log(qq_user_id, "abort", at="region", reason="unrecognized")
        await session.send("无法识别所选服务器，绑定流程已终止。")
        return
    _binding_log(qq_user_id, "region", provider=provider)

    if provider == ACCOUNT_PROVIDER_SKPORT:
        await session.send(
            "请用游戏账号登录 SKPORT，先确认能看到要绑定的亚服或欧美服角色。\n"
            "https://game.skport.com/endfield/game-data\n"
            "用同一浏览器打开下方链接。Token 是 data.content 的值。\n"
            "https://web-api.skport.com/cookie_store/account_token\n"
            "如果页面显示 Unauthorized，请重新登录。机器人会加密保存 Token，请勿在群里发送。"
        )
        raw_account_token = await _prompt_binding(
            session,
            _TOKEN_PROMPT, timeout=150, stage="token"
        )
        if raw_account_token.casefold() in _QR_METHODS:
            await session.send("国际服仅支持 SKPORT Token。请重新发送 /ef 绑定，选择国际服后发送 Token 或完整 JSON。")
            return
        try:
            account_token = encode_account_credential(raw_account_token, provider)
        except ValueError:
            await session.send("未读到有效的 SKPORT Token。请确认已登录，再发送 /ef 绑定。")
            return
        _binding_log(qq_user_id, "token_received", provider=provider)
    else:
        account_token = await _bind_cn_account_token(session, qq_user_id, qr_enabled=qr_enabled)
        if account_token is None:
            return

    community_unavailable = False
    try:
        roles = await official_client.discover_roles(account_token)
    except EndfieldAPIError as exc:
        # 社区故障时仅接受 Gryphline 已核实的角色。登录、授权或限流失败不重试。
        community_error = exc.operation in {"获取社区凭据", "刷新社区签名", "社区请求"}
        unavailable = exc.code in {"404", "408", "500", "502", "503", "504"} or (
            isinstance(exc, EndfieldConnectionError) and not exc.code
        )
        if provider != ACCOUNT_PROVIDER_SKPORT or not community_error or not unavailable:
            raise
        roles = [r for r in await official_client.get_gacha_roles(account_token) if r.binding_uid]
        if not any(is_skport_role(r) for r in roles):
            raise
        community_unavailable = True
        _binding_log(qq_user_id, "community_unavailable", operation=exc.operation, code=exc.code)
    if provider == ACCOUNT_PROVIDER_SKPORT:
        roles = [role for role in roles if is_skport_role(role)]
        if requested_server:
            roles = [role for role in roles if role_server_label(role) == requested_server]
    _binding_log(qq_user_id, "roles", count=len(roles))
    if not roles:
        await session.send(
            f"该通行证下未找到{requested_server or '亚服或欧美服'}角色。请在 SKPORT 确认游戏账号和区服后重新绑定。"
            if provider == ACCOUNT_PROVIDER_SKPORT
            else "该鹰角网络通行证下未检索到终末地角色。"
        )
        return
    selected = await _select_binding_roles(session, roles, qq_user_id)
    previous_roles = await asyncio.to_thread(account_store.list_roles, qq_user_id)
    previous_keys = {(role.role_id, role.server_id) for role in previous_roles}
    bound_roles = await asyncio.to_thread(account_store.bind_roles, qq_user_id, account_token, selected, cipher)
    await notify_account_rebound(
        qq_user_id, "endfield", role_keys=[f"{r.server_id}:{r.role_id}" for r in selected]
    )
    added_count = sum(
        (role.role_id, role.server_id) not in previous_keys for role in selected
    )
    updated_count = len(selected) - added_count
    region_label = "国服"
    if provider == ACCOUNT_PROVIDER_SKPORT:
        labels = {role_server_label(role) for role in selected}
        region_label = next(iter(labels)) if len(labels) == 1 else "国际服"
    summary = f"{region_label}角色绑定成功：新增 {added_count} 个账号"
    if updated_count:
        summary += f"，更新 {updated_count} 个账号"
    summary += f"；目前累计绑定 {len(bound_roles)} 个账号。"
    selected_keys = {(role.role_id, role.server_id) for role in selected}
    updated_roles = [r for r in bound_roles if (r.role_id, r.server_id) in selected_keys]
    if any(not role.binding_uid for role in updated_roles):
        summary += "\n部分角色缺少通行证账号信息，抽卡和流水暂不可用。请稍后重新绑定。"
    if community_unavailable:
        summary += (
            "\n已通过 Gryphline 验证角色，可查询抽卡和流水。"
            "SKPORT 连接异常，档案、签到和战绩暂不可用，请联系管理员检查国际服网络。"
        )
    else:
        try:
            await ownership_stats_service.refresh_roles(
                updated_roles, cipher, force=True, trigger="binding",
            )
        except Exception as exc:
            logger.warning(
                "[endfield-ownership] binding refresh unavailable "
                f"error_type={type(exc).__module__}.{type(exc).__name__}"
            )
    _binding_log(qq_user_id, "done", provider=provider, added=added_count, updated=updated_count, total=len(bound_roles))
    await session.send(
        summary + "\n" + "\n".join(
            f"- {role.nickname} · {role_server_label(role)} · UID {role.role_id}" for role in selected
        )
    )


async def _bind_cn_account_token(session, qq_user_id: str, *, qr_enabled: bool) -> str | None:
    qr_option = "3. 扫码绑定\n" if qr_enabled else ""
    method = await _prompt_binding(
        session,
        "请选择国服绑定方式\n1. Token 绑定\n2. 短信验证\n"
        f"{qr_option}可绑定多个鹰角账号，重复绑定会更新对应角色的授权。\n"
        "请回复选项编号，或回复“取消”退出。",
        timeout=90,
        stage="method",
    )
    normalized = method.casefold()
    if normalized in {"1", "token", "t"}:
        _binding_log(qq_user_id, "method", method="token")
        await session.send(
            "请在浏览器中登录森空岛，用同一浏览器打开下方链接。\n"
            "https://web-api.skland.com/account/info/hg\n"
            "Token 是 data.content 的值。机器人会加密保存 Token，请勿在群里发送。"
        )
        account_token = await _prompt_binding(session, _TOKEN_PROMPT, timeout=150, stage="token")
        _binding_log(qq_user_id, "token_received", provider=ACCOUNT_PROVIDER_CN)
    elif normalized in {"2", "短信", "手机", "sms"}:
        _binding_log(qq_user_id, "method", method="sms")
        phone = await _prompt_binding(session, "请输入鹰角网络账号对应的 11 位手机号，如需放弃请回复“取消”。", timeout=90, stage="phone")
        if not re.fullmatch(r"1\d{10}", phone):
            _binding_log(qq_user_id, "abort", at="phone", reason="format")
            await session.send("手机号格式不符合标准，绑定流程已终止。")
            return None
        _binding_log(qq_user_id, "send_code")
        if not await _send_cn_phone_code(session, qq_user_id, phone):
            return None
        _binding_log(qq_user_id, "code_sent")
        code = await _prompt_binding(session, "短信验证码已下发，请输入收到的验证码，如需放弃请回复“取消”。", timeout=120, stage="code")
        if not re.fullmatch(r"\d{4,8}", code):
            _binding_log(qq_user_id, "abort", at="code", reason="format")
            await session.send("验证码格式输入有误，绑定流程已终止。")
            return None
        _binding_log(qq_user_id, "verify")
        account_token = await official_client.token_by_phone_code(phone, code)
        _binding_log(qq_user_id, "verified")
    elif normalized in _QR_METHODS:
        if not qr_enabled:
            _binding_log(qq_user_id, "abort", at="method", reason="qr_disabled")
            await session.send("当前机器人未开放扫码绑定。请重新发送 /ef 绑定，选择 Token 或短信验证。")
            return None
        _binding_log(qq_user_id, "method", method="qr")
        account_token = await _bind_cn_qr_account(session, qq_user_id)
        if account_token is None:
            return None
    else:
        _binding_log(qq_user_id, "abort", at="method", reason="unrecognized")
        await session.send("无法识别所选绑定方式。请重新发送 /ef 绑定，按提示回复编号。")
        return None
    try:
        return encode_account_credential(account_token, ACCOUNT_PROVIDER_CN)
    except ValueError:
        await session.send("未读到有效的森空岛 Token。请确认已登录，再发送 /ef 绑定。")
        return None


def _render_qr_png(content: str) -> bytes:
    import cv2

    matrix = cv2.QRCodeEncoder_create().encode(content)
    matrix = cv2.copyMakeBorder(matrix, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    matrix = cv2.resize(matrix, None, fx=10, fy=10, interpolation=cv2.INTER_NEAREST)
    encoded, data = cv2.imencode(".png", matrix)
    if not encoded:
        raise RuntimeError("二维码图片生成失败")
    return data.tobytes()

async def _bind_cn_qr_account(session: Session, qq_user_id: str) -> str | None:
    """Only exchange a confirmed scan. Never log the ticket, image or exception payload."""
    try:
        ticket = await official_client.create_qr_login()
        async with asyncio.timeout(QR_TIMEOUT_SECONDS):
            image = await run_image_render(_render_qr_png, ticket.scan_url)
            # Image first, then its caption, so the pair uses one passive reply.
            await session.send(MessageChain([
                png(image),
                Text("请用森空岛、《明日方舟》或《明日方舟：终末地》App 扫码，在 150 秒内确认登录。\n"
                     "仅扫描你本人发起绑定时收到的二维码，请勿转发。"),
            ]))
            _binding_log(qq_user_id, "qr_sent")
            notified = False
            while True:
                status = await official_client.check_qr_login(ticket.scan_id)
                if status.state == "confirmed":
                    token = await official_client.token_by_scan_code(status.scan_code)
                    _binding_log(qq_user_id, "verified", method="qr")
                    return token
                if status.state == "expired":
                    _binding_log(qq_user_id, "expired", at="qr")
                    await session.send("二维码已过期。请重新发送 /ef 绑定。")
                    return None
                if status.state == "scanned" and not notified:
                    await session.send("扫码成功，请在手机上确认登录。")
                    notified = True
                await asyncio.sleep(QR_POLL_SECONDS)
    except TimeoutError:
        _binding_log(qq_user_id, "timeout", at="qr")
        await session.send("等待扫码确认超时。请重新发送 /ef 绑定。")
    except (ExitState, asyncio.CancelledError):
        raise
    except Exception as exc:
        _binding_log(qq_user_id, "failed", at="qr", error_type=type(exc).__name__)
        await session.send("扫码绑定失败。请重新发送 /ef 绑定，选择 Token 或短信验证。")
    return None

async def _send_cn_phone_code(session, qq_user_id: str, phone: str) -> bool:
    """Send the SMS code; when Hypergryph asks for a GeeTest check, let the user solve it first."""
    captcha = None
    for attempt in range(1, CAPTCHA_ROUNDS + 2):
        try:
            await official_client.send_phone_code(phone, captcha=captcha)
            return True
        except HypergryphCaptchaRequired as required:
            _binding_log(qq_user_id, "captcha_required", attempt=attempt)
            if attempt > CAPTCHA_ROUNDS:
                break
            captcha = await _solve_cn_captcha(session, qq_user_id, required)
            if captcha is None:
                return False
    _binding_log(qq_user_id, "abort", at="captcha", reason="rounds")
    await session.send(CAPTCHA_GIVE_UP)
    return False


async def _solve_cn_captcha(session, qq_user_id: str, required: HypergryphCaptchaRequired) -> dict[str, str] | None:
    html = render_geetest_html(gt=required.gt, challenge=required.challenge, new_captcha=required.new_captcha)
    try:
        link = await upload_captcha_page(html)
    except CaptchaPageUploadError:
        _binding_log(qq_user_id, "abort", at="captcha", reason="upload")
        await session.send(CAPTCHA_UPLOAD_FAILED)
        return None
    _binding_log(qq_user_id, "captcha_page_sent")
    await session.send(f"{CAPTCHA_GUIDE}\n{link}")
    paste = await _prompt_binding(
        session,
        "请发送验证页面显示的一整行结果，如需放弃请回复“取消”。",
        timeout=CAPTCHA_TIMEOUT_SECONDS,
        stage="captcha",
    )
    try:
        captcha = parse_captcha_paste(paste)
    except CaptchaPasteError as exc:
        _binding_log(qq_user_id, "abort", at="captcha", reason="format")
        await session.send(f"{exc}绑定流程已终止。")
        return None
    _binding_log(qq_user_id, "captcha_received")
    return captcha


def parse_binding_selection(answer: str, roles: list[RoleCandidate]) -> list[RoleCandidate] | None:
    """Listed numbers and/or UIDs, in any mix; None unless every item names a listed role."""
    text = unicodedata.normalize("NFKC", answer).strip()
    if text.casefold() in {"全部", "all"}:
        return list(roles)
    items = [item.strip(".。号#") for item in re.split(r"[\s,，、;；/|]+|(?i:uid)[:：]?", text)]
    items = [item for item in items if item]
    if not items:
        return None
    picked: set[int] = set()
    for item in items:
        if not item.isdecimal():
            return None
        if len(item) <= 3 and 1 <= int(item) <= len(roles):
            picked.add(int(item) - 1)
            continue
        matches = {index for index, role in enumerate(roles) if role.role_id == item}
        if len(matches) != 1:
            return None
        picked |= matches
    return [role for index, role in enumerate(roles) if index in picked]


async def _select_binding_roles(session: Session, roles: list[RoleCandidate], qq_user_id: str) -> list[RoleCandidate]:
    if len(roles) == 1:
        _binding_log(qq_user_id, "select", selected=1, total=1)
        return roles
    listing = "\n".join(
        f"{index}. {role.nickname} · {role_server_label(role)} · UID {role.role_id}"
        for index, role in enumerate(roles, 1)
    )
    message = (
        "检测到多个终末地角色，请回复序号或 UID，可一次回复多个（用空格、逗号或顿号分隔），"
        "也可回复“全部”；回复“取消”退出：\n" + listing
    )
    for attempt in range(1, BINDING_SELECT_ATTEMPTS + 1):
        selected = parse_binding_selection(await _prompt_binding(session, message, timeout=120, stage="select"), roles)
        if selected:
            _binding_log(qq_user_id, "select", selected=len(selected), total=len(roles), attempt=attempt)
            return selected
        _binding_log(qq_user_id, "select_invalid", attempt=attempt, limit=BINDING_SELECT_ATTEMPTS)
        message = "编号无效，请回复列表前面的序号。若 UID 重复，请按区服选序号。\n" + listing
    raise _BindingStopped("select", "invalid")
