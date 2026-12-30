from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar
from urllib.parse import urlencode

import httpx
from loguru import logger

from otae_bot.config.settings import local_https_proxy
from otae_bot.hypergryph.captcha import CaptchaChallenge, captcha_challenge, captcha_result_body
from otae_bot.hypergryph.skland_coordinator import (
    SKPORT_GLOBAL_HOST,
    SklandCircuitOpenError,
    SklandContext as _SklandContext,
    SklandCoordinator,
    is_skland_already_signed_message,
    is_skland_auth_or_device_error,
    is_skland_rate_limit_error,
    shared_skland_coordinator,
    skland_path_domain,
)
from otae_bot.infrastructure.http.tls import shared_ssl_context

from .store import EndfieldRole, GachaRecord, RoleCandidate
from . import i18n
from .i18n import localized_text
from ..config import endfield_settings
from ..gacha.pools import DEFAULT_CHARACTER_POOL_TYPES


for _logger_name in ("httpx", "httpcore"):
    logging.getLogger(_logger_name).setLevel(logging.WARNING)


AS_BASE = "https://as.hypergryph.com"
SKLAND_BASE = "https://zonai.skland.com"
BINDING_BASE = "https://binding-api-account-prod.hypergryph.com"
GACHA_BASE = "https://ef-webview.hypergryph.com"
CUSTOMER_SERVICE_BASE = "https://customer-service.hypergryph.com"
CURRENCY_LOG_PATH = "/open/v1/endfield/game_logs/currency"
CURRENCY_TYPES = (1, 2, 3)
SKLAND_APP_CODE = "4ca99fa6b56cc2ba"
GACHA_APP_CODE = "be36d44aa36bfb5b"
SKLAND_REFRESH_USER_AGENT = (
    "Skland/1.21.0 (com.hypergryph.skland; build:102100065; iOS 17.6.0) Alamofire/5.7.1"
)
SKLAND_CONTEXT_TTL_SECONDS = 540
SKLAND_EXCHANGE_INTERVAL_SECONDS = 2.0
# 一次换签排队（等锁 + 等间隔）超过它，说明至少两个冷 token 在排队，换签日志升为 warning。
SKLAND_EXCHANGE_QUEUE_WARN_SECONDS = 4.0
_SKLAND_CONTEXT_RETRY_CODES = {"401", "10000", "10001", "10002", "10003"}
_SKLAND_SYSTEMIC_OPERATIONS = {"账号授权", "获取社区凭据", "刷新社区签名"}
_SKLAND_SYSTEMIC_CODES = {"405", "429", "502", "503", "504"}
ACCOUNT_PROVIDER_CN = "hypergryph"
ACCOUNT_PROVIDER_SKPORT = "gryphline"
is_asia_role = i18n.is_asia_role
SKPORT_BASE = f"https://{SKPORT_GLOBAL_HOST}"
_ACCOUNT_CREDENTIAL_KIND = "endfield-account-v1"
_SERVICE_TOKEN_KIND = "endfield-service-token-v1"
# 默认角色池流（含重构寻访）；同步时再与 /char/pool 目录取并集，见 gacha.pools.resolve_character_pool_types。
CHARACTER_POOL_TYPES = DEFAULT_CHARACTER_POOL_TYPES

# Skland's ``endfield_attendance_*`` values are service-side reward aliases,
# not keys in AKEData's ItemTable.  These are the stable AKEData item ids that
# can be recovered from a resource's ``id``/``iconId``/icon URL.  The names
# were checked against AKEData ItemTable + I18nTextTable_CN.
_ATTENDANCE_AKEDATA_ITEM_NAMES = {
    "item_expcard_stage1_mid": "中级作战记录",
    "item_expcard_stage2_low": "初级认知载体",
    "item_expcard_stage1_high": "高级作战记录",
    "item_weapon_expcard_mid": "武器检查装置",
    "item_weapon_expcard_high": "武器检查套组",
    "item_char_skill_level_1_6": "协议棱柱",
    "item_diamond": "嵌晶玉",
    "item_gold": "折金票",
    "item_originium_recharge": "衍质源石",
    "item_ticketgacha_beginner_ten": "十连启程寻访凭证",
    "item_ticketgacha_special_single": "特许寻访凭证",
    "item_ticketgacha_standard_single": "基础寻访凭证",
}
# ItemTable item ids and icon ids are not always identical.
_ATTENDANCE_AKEDATA_ICON_IDS = {
    "item_expcard_stage1_mid": "item_expcard_2_2",
    "item_expcard_stage1_high": "item_expcard_2_3",
}
# Verified original Skland icons against ItemTable + I18nTextTable_CN, version
# 1.5.3@10024360-6 (2026-09-21). Match image fingerprints, never numbered reward
# aliases: a future calendar can reuse an alias for a different item.
# See docs/features/endfield_attendance_card.md for sources and the public fixture.
_ATTENDANCE_SKLAND_ICON_ITEMS = {
    "921a397e2765462c009b939e0cd92606": "item_expcard_stage1_mid",
    "ed34d5a121dbc81da6f6991792ff97f6": "item_expcard_stage2_low",
    "7f6ce8ae13546508255b89a4d8571fe3": "item_expcard_stage1_high",
    "0dea0bc0fd87138df322e8a254a6999f": "item_weapon_expcard_mid",
    "90403112f070c14859d107b530ae5851": "item_weapon_expcard_high",
    "0c1e8cf15711a7d59aa7d8786b533cf1": "item_char_skill_level_1_6",
    "2a58a0e85f39092433842ccd62324785": "item_gold",
    "8ed434a6cdb173c96ed0572115112f93": "item_diamond",
}
_ATTENDANCE_GENERIC_REWARD_NAMES = {"签到奖励", "attendance reward"}
_ATTENDANCE_AKEDATA_ITEM_ICON_BASE = (
    "https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/"
    "gameplay/ui/sprites/itemiconbig"
)
_ATTENDANCE_AKEDATA_ITEM_ID_RE = re.compile(
    r"(?:item|ticketgacha|sysbp|preset)_[a-z0-9_]+$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _ProviderConfig:
    account_base: str
    community_base: str
    binding_base: str
    gacha_base: str
    customer_service_base: str
    currency_path: str
    community_app_code: str
    gacha_app_code: str
    credential_path: str
    origin: str
    referer: str
    language: str


_PROVIDER_CONFIGS = {
    ACCOUNT_PROVIDER_CN: _ProviderConfig(
        account_base=AS_BASE,
        community_base=SKLAND_BASE,
        binding_base=BINDING_BASE,
        gacha_base=GACHA_BASE,
        customer_service_base=CUSTOMER_SERVICE_BASE,
        currency_path="/api/center" + CURRENCY_LOG_PATH,
        community_app_code=SKLAND_APP_CODE,
        gacha_app_code=GACHA_APP_CODE,
        credential_path="/web/v1/user/auth/generate_cred_by_code",
        origin="https://game.skland.com",
        referer="https://game.skland.com/",
        language="zh-cn",
    ),
    ACCOUNT_PROVIDER_SKPORT: _ProviderConfig(
        account_base="https://as.gryphline.com",
        community_base=SKPORT_BASE,
        binding_base="https://binding-api-account-prod.gryphline.com",
        gacha_base="https://ef-webview.gryphline.com",
        customer_service_base="https://customer-service.gryphline.com",
        currency_path=CURRENCY_LOG_PATH,
        community_app_code="6eb76d4e13aa36e6",
        gacha_app_code="3dacefa138426cfe",
        credential_path="/web/v1/user/auth/generate_cred_by_code",
        origin="https://game.skport.com",
        referer="https://game.skport.com/",
        language="zh_Hans",
    ),
}


class EndfieldAPIError(RuntimeError):
    def __init__(
        self,
        operation: str,
        code: str = "",
        message: str = "",
        *,
        retry_after_seconds: float = 0.0,
    ):
        safe_message = _sanitize_message(message)
        detail = f"（{code}）" if code else ""
        super().__init__(f"{operation}失败{detail}{'：' + safe_message if safe_message else ''}")
        self.operation = operation
        self.message = safe_message
        self.code = code
        self.retry_after_seconds = max(0.0, float(retry_after_seconds))


class EndfieldConnectionError(EndfieldAPIError):
    """请求未到达服务，或服务返回了非接口错误页。"""


def is_authentication_error(error: EndfieldAPIError, *, session_only: bool = False) -> bool:
    """仅在明确拒绝登录凭证时暂停账号，连接失败或接口缺失可以重试。"""
    if isinstance(error, EndfieldConnectionError):
        return False
    if str(error.code) == "10000":
        # 终末地的请求异常可换签重试，但不能据此判定账号失效。
        return session_only
    if error.operation == "账号授权" and str(error.code) == "3":
        return not session_only
    # 操作名“获取社区凭据”本身就含有“凭据”，只让协调器判读服务端的消息。
    return is_skland_auth_or_device_error(error.code, error.message, session_only=session_only)


class HypergryphCaptchaRequired(EndfieldAPIError):
    """发送短信前官方要求先过极验；``captcha`` 是原始 ``data.captcha``。"""

    def __init__(self, operation: str, code: str, message: str, challenge: CaptchaChallenge):
        super().__init__(operation, code, message)
        self.gt = challenge.gt
        self.challenge = challenge.challenge
        self.new_captcha = challenge.new_captcha
        self.captcha = dict(challenge.raw)


@dataclass(frozen=True, slots=True)
class AttendanceReward:
    name: str
    count: int
    icon_url: str = ""


@dataclass(frozen=True, slots=True)
class AttendanceMilestone:
    day: int
    reward: AttendanceReward


@dataclass(frozen=True, slots=True)
class AttendanceResult:
    status: str
    message: str
    rewards: tuple[AttendanceReward, ...] = ()
    monthly_count: int | None = None
    calendar_days: int | None = None
    milestones: tuple[AttendanceMilestone, ...] = ()


@dataclass(frozen=True, slots=True)
class GachaPage:
    records: tuple[GachaRecord, ...]
    has_more: bool
    next_seq_id: str


@dataclass(frozen=True, slots=True)
class CurrencyLogItem:
    """One resource balance change returned by the customer-service API."""

    currency_type: int
    change_type: int
    change_reason: str
    change_num: int
    after: int
    change_time: int
    seq_id: int

    @classmethod
    def from_api(cls, raw: dict[str, Any], *, currency_type: int | None = None) -> "CurrencyLogItem":
        # 缺少时间会被误判为越过增量查询的起点，缺少序号则会覆盖其他记录。
        try:
            return cls(
                currency_type=int(raw.get("currencyType", currency_type)),
                change_type=int(raw["changeType"]),
                change_reason=str(raw.get("changeReason") or "0"),
                change_num=_as_int(raw.get("changeNum")),
                after=_as_int(raw.get("after")),
                change_time=int(raw["changeTime"]),
                seq_id=int(raw["seqId"]),
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise EndfieldAPIError("查询终末地资源流水", message="官方返回的流水记录不完整，请稍后重试。") from None


@dataclass(frozen=True, slots=True)
class QrLoginTicket:
    scan_id: str = field(repr=False)
    scan_url: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class QrLoginStatus:
    state: str
    scan_code: str = field(default="", repr=False)


# _SklandContext is aliased from otae_bot.hypergryph.skland_coordinator.SklandContext.


_T = TypeVar("_T")


def currency_provider_matches(provider: str, role: EndfieldRole | RoleCandidate) -> bool:
    """客服查询须使用角色所属区服的通行证。"""
    if provider == ACCOUNT_PROVIDER_SKPORT:
        return i18n.is_skport_role(role)
    return provider == ACCOUNT_PROVIDER_CN and i18n.role_region(role) == "cn"


class RoleQueries:
    """同一轮抽卡或流水查询共用角色凭据。并发请求遇到过期时只换一次。"""

    def __init__(self, client: EndfieldOfficialClient, account: str, role: EndfieldRole | RoleCandidate):
        self.client = client
        self.account = account
        self.role = role
        self._lock = asyncio.Lock()
        self._token = ""
        self._failure: EndfieldAPIError | None = None
        self._refreshed = False

    async def _current(self) -> str:
        async with self._lock:
            if self._failure:
                raise self._failure
            if not self._token:
                try:
                    self._token = await self.client.get_u8_token(self.account, self.role.binding_uid)
                except EndfieldAPIError as exc:
                    self._failure = exc
                    raise
            return self._token

    def character_pages(self, pool_type: str, name: str) -> Callable[[str], Awaitable[GachaPage]]:
        async def page(cursor: str) -> GachaPage:
            return await self.request(lambda token: self.client.character_records(
                self.role, token, pool_type, seq_id=cursor, pool_name=name,
            ))
        return page

    def weapon_pages(self, pool_id: str, name: str) -> Callable[[str], Awaitable[GachaPage]]:
        async def page(cursor: str) -> GachaPage:
            return await self.request(lambda token: self.client.weapon_records(
                self.role, token, pool_id, seq_id=cursor, pool_name=name if pool_id else "",
            ))
        return page

    async def request(self, send: Callable[[str], Awaitable[_T]]) -> _T:
        # 第一轮请求被明确拒绝才刷新。其余并发请求复用新凭据。
        while True:
            token = await self._current()
            try:
                return await send(token)
            except EndfieldAPIError as exc:
                if not _role_token_rejected(exc):
                    raise
                # 仅淘汰本次被拒的凭据，晚返回的旧请求不能清除已换好的新凭据。
                if token == self._token:
                    self.client.discard_u8_token(self.account, self.role.binding_uid, token)
                    self._token = ""
                    if self._refreshed:
                        self._failure = exc
                        raise
                    self._refreshed = True


def unsupported_pool(exc: EndfieldAPIError) -> bool:
    """海外重构池只有明确返回不支持时才能跳过。"""
    if exc.operation != "同步角色抽卡" or exc.code in {"401", "403", "405", "429"} or str(exc.code).startswith("5"):
        return False
    return any(marker in str(exc).casefold() for marker in (
        "不支持", "不支援", "卡池不存在", "unsupported pool", "pool type is not supported", "unknown pool type",
    ))


def _role_token_rejected(exc: EndfieldAPIError) -> bool:
    text = str(exc).casefold()
    if isinstance(exc, EndfieldConnectionError) or is_skland_rate_limit_error(exc.code, text) or exc.code in {"404", "405"}:
        return False
    return exc.code == "401" or any(part in text for part in (
        "token is invalid", "invalid token", "token expired", "token has expired",
        "token无效", "token已过期", "角色凭据失效", "角色令牌失效",
    ))


class _InvalidProxyTransport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise EndfieldAPIError("连接 SKPORT", message="请管理员检查终末地的 SKPORT 代理设置。")


def _official_http(timeout: float) -> httpx.AsyncClient:
    # 仅社区请求使用此路由。账号授权、抽卡和客服请求继续直连。
    setting = endfield_settings().skport_proxy.strip()
    proxy = local_https_proxy(SKPORT_GLOBAL_HOST) if setting.casefold() == "auto" else setting
    verify = shared_ssl_context(trust_env=False)
    mounts = {}
    if proxy and proxy.casefold() != "direct":
        try:
            url = httpx.URL(proxy)
            if url.scheme not in ("http", "https") or not url.host:
                raise ValueError("invalid proxy")
            mounts[SKPORT_BASE] = httpx.AsyncHTTPTransport(proxy=url, trust_env=False, verify=verify)
        except (ValueError, httpx.InvalidURL):
            # 配置错误时不把国际服请求转交给其他网络，也不影响国服客户端初始化。
            mounts[SKPORT_BASE] = _InvalidProxyTransport()
    return httpx.AsyncClient(
        timeout=timeout, follow_redirects=False, trust_env=False, verify=verify, mounts=mounts,
    )


class EndfieldOfficialClient:
    def __init__(
        self,
        http: httpx.AsyncClient | None = None,
        *,
        timeout: float = 25.0,
        community_exchange_interval_seconds: float = SKLAND_EXCHANGE_INTERVAL_SECONDS,
        coordinator: SklandCoordinator | None = None,
    ):
        self.http = http if http is not None else _official_http(timeout)
        self._owns_http = http is None
        if coordinator is not None:
            self._coordinator = coordinator
        elif http is None:
            self._coordinator = shared_skland_coordinator()
        else:
            self._coordinator = SklandCoordinator(
                exchange_interval_seconds=community_exchange_interval_seconds,
            )
        self._skland_cache = self._coordinator.cache
        self._skland_exchange_lock = self._coordinator.exchange_lock
        self._skland_exchange_interval_seconds = max(0.0, float(community_exchange_interval_seconds))
        self._skland_metrics = self._coordinator.metrics
        self._u8_cache: dict[tuple[str, str], tuple[str, float]] = {}

    async def close(self) -> None:
        if self._owns_http:
            await self.http.aclose()

    def community_context_metrics(self) -> dict[str, int]:
        """Return anonymous process-local counters for batch observability."""
        return {key: int(value) for key, value in self._skland_metrics.items()}

    async def send_phone_code(self, phone: str, *, captcha: Mapping[str, str] | None = None) -> None:
        body: dict[str, Any] = {"phone": phone, "type": 1}
        if captcha is not None:
            body["captcha"] = captcha_result_body(captcha)
        # 风控时官方回 status=1，极验参数放在 data.captcha；先认出它，其余失败照旧报错。
        response, payload = await self._json_response(
            "发送验证码", "POST", f"{AS_BASE}/general/v1/send_phone_code", json_body=body
        )
        challenge = captcha_challenge(payload)
        if challenge is not None:
            raise HypergryphCaptchaRequired(
                "发送验证码",
                str(payload.get("status")),
                str(payload.get("message") or payload.get("msg") or ""),
                challenge,
            )
        self._check_json_payload("发送验证码", response, payload)

    async def token_by_phone_code(self, phone: str, code: str) -> str:
        payload = await self._json_request(
            "验证码登录", "POST", f"{AS_BASE}/user/auth/v1/token_by_phone_code",
            json_body={"phone": phone, "code": code},
        )
        token = str((payload.get("data") or {}).get("token") or "")
        if not token:
            raise EndfieldAPIError("验证码登录", message="官方接口未返回有效凭据，请重新尝试。")
        return token

    async def create_qr_login(self) -> QrLoginTicket:
        payload = await self._json_request(
            "生成登录二维码",
            "POST",
            f"{AS_BASE}/general/v1/gen_scan/login",
            headers={
                "Origin": "https://user.hypergryph.com",
                "Referer": "https://user.hypergryph.com/",
            },
        )
        data = payload.get("data") or {}
        scan_id = str(data.get("scanId") or "").strip()
        scan_url = str(data.get("scanUrl") or "").strip()
        if not scan_id or not scan_url:
            raise EndfieldAPIError("生成登录二维码", message="官方接口未返回扫码凭据，请重试。")
        return QrLoginTicket(scan_id=scan_id, scan_url=scan_url)

    async def check_qr_login(self, scan_id: str) -> QrLoginStatus:
        payload = await self._json_request(
            "查询扫码状态",
            "GET",
            f"{AS_BASE}/general/v1/scan_status",
            params={"scanId": scan_id},
            headers={
                "Origin": "https://user.hypergryph.com",
                "Referer": "https://user.hypergryph.com/",
            },
            allowed_statuses={100, 101, 102},
        )
        status = str(payload.get("status") or "0")
        if status == "100":
            return QrLoginStatus("pending")
        if status == "101":
            return QrLoginStatus("scanned")
        if status == "102":
            return QrLoginStatus("expired")
        scan_code = str((payload.get("data") or {}).get("scanCode") or "").strip()
        if not scan_code:
            raise EndfieldAPIError("查询扫码状态", message="官方接口未返回有效授权码，请重试。")
        return QrLoginStatus("confirmed", scan_code)

    async def token_by_scan_code(self, scan_code: str) -> str:
        payload = await self._json_request(
            "扫码登录",
            "POST",
            f"{AS_BASE}/user/auth/v1/token_by_scan_code",
            json_body={"scanCode": scan_code},
            headers={
                "Origin": "https://user.hypergryph.com",
                "Referer": "https://user.hypergryph.com/",
            },
        )
        token = str((payload.get("data") or {}).get("token") or "").strip()
        if not token:
            raise EndfieldAPIError("扫码登录", message="官方接口未返回有效凭据，请重试。")
        return token

    async def discover_roles(self, account_token: str) -> list[RoleCandidate]:
        provider, _ = decode_account_credential(account_token)
        skland_roles = await self.get_skland_roles(account_token)
        try:
            gacha_roles = await self.get_gacha_roles(account_token)
        except EndfieldAPIError:
            if provider == ACCOUNT_PROVIDER_SKPORT and not any(i18n.is_skport_role(r) for r in skland_roles):
                raise
            gacha_roles = []
        # 同一通行证下不同角色可以同名。抽卡和流水必须使用该角色所属账号的 uid。
        by_role = {(r.server_id, r.role_id): r for r in gacha_roles}
        result: list[RoleCandidate] = []
        for role in skland_roles:
            match = by_role.pop((role.server_id, role.role_id), None)
            if match is None and provider == ACCOUNT_PROVIDER_CN:
                match = next(
                    (r for r in gacha_roles if r.server_id == role.server_id and r.nickname == role.nickname),
                    None,
                )
            if match:
                role = replace(
                    role,
                    binding_uid=match.binding_uid,
                    server_name=role.server_name or match.server_name,
                    channel_name=role.channel_name or match.channel_name,
                )
            elif not role.binding_uid and provider == ACCOUNT_PROVIDER_CN:
                role = replace(role, binding_uid=role.role_id)
            result.append(role)
        if provider == ACCOUNT_PROVIDER_SKPORT:
            # 社区可能只列出默认角色，通行证绑定列表还包含其他区服的角色。
            result.extend(by_role.values())
        return result

    async def get_skland_roles(self, account_token: str) -> list[RoleCandidate]:
        payload = await self._community_get(account_token, "/api/v1/game/player/binding")
        return _extract_endfield_roles(payload)

    async def attendance_progress(self, account_token: str, role: RoleCandidate | Any) -> int | None:
        """读取当月累计签到次数，不执行签到。"""
        context = await self._skland_context(account_token)
        payload = await self._signed_skland_request(
            context, "GET", "/web/v1/game/endfield/attendance",
            extra_headers={"sk-game-role": f"3_{role.role_id}_{role.server_id}"},
        )
        calendar = (payload.get("data") or {}).get("calendar")
        if not isinstance(calendar, list) or not calendar:
            return None
        return sum(1 for entry in calendar if isinstance(entry, dict) and entry.get("done"))

    async def attendance(
        self,
        account_token: str,
        role: RoleCandidate | Any,
        *,
        background: bool = False,
    ) -> AttendanceResult:
        context = await self._skland_context(account_token, background=background)
        headers = {"sk-game-role": f"3_{role.role_id}_{role.server_id}"}
        status = "success"
        message = "签到成功"
        rewards: list[AttendanceReward] = []
        award_entries: list[tuple[Any, dict[str, Any]]] = []
        reward_maps: list[Any] = []
        post_started = time.perf_counter()
        payload: dict[str, Any] | None = None
        for attempt in range(2):
            try:
                payload = await self._signed_skland_request(
                    context, "POST", "/web/v1/game/endfield/attendance", raw_body="", extra_headers=headers
                )
                break
            except EndfieldAPIError as exc:
                text = str(exc)
                if is_skland_rate_limit_error(exc.code, text):
                    raise
                if attempt == 0 and _should_refresh_skland_context(exc):
                    context = await self._skland_context(
                        account_token,
                        refresh=True,
                        stale_context=context,
                        background=background,
                    )
                    continue
                if is_authentication_error(exc):
                    raise
                if is_skland_already_signed_message(text):
                    status = "already"
                    message = "今日已签到"
                    break
                raise
        confirmed = status == "already"
        if payload is not None:
            data = payload.get("data") or {}
            if isinstance(data, dict):
                confirmed = isinstance(data.get("awardIds"), list) or bool(data.get("ts"))
                award_entries = _attendance_award_entries(data.get("awardIds"))
                reward_maps.append(data.get("resourceInfoMap"))
                rewards = _attendance_rewards(award_entries, reward_maps)
        post_seconds = time.perf_counter() - post_started

        monthly_count: int | None = None
        calendar_days: int | None = None
        milestones: tuple[AttendanceMilestone, ...] = ()
        # 日历 GET 必须等 POST 返回后再发，不能并行：POST 结果有时缺奖励名，要靠 GET 的
        # resourceInfoMap 补；日历的 done 也只有签完之后读才含今天。
        calendar_started = time.perf_counter()
        calendar_ok = False
        try:
            calendar_payload = await self._signed_skland_request(
                context, "GET", "/web/v1/game/endfield/attendance", extra_headers=headers
            )
        except EndfieldAPIError:
            pass
        else:
            calendar_ok = True
            calendar_data = calendar_payload.get("data") or {}
            calendar = calendar_data.get("calendar") if isinstance(calendar_data, dict) else None
            if isinstance(calendar_data, dict):
                if not confirmed and calendar_data.get("hasToday") is True:
                    status, message, confirmed = "already", "今日已签到", True
                # Some responses omit names from the POST result but include them
                # in the resource table returned by the subsequent calendar GET.
                reward_maps.append(calendar_data.get("resourceInfoMap"))
                if award_entries:
                    rewards = _attendance_rewards(award_entries, reward_maps)
            if isinstance(calendar, list):
                monthly_count = sum(
                    1 for item in calendar
                    if isinstance(item, dict) and bool(item.get("done"))
                )
                calendar_days = len(calendar)
                milestones = _attendance_diamond_milestones(calendar, reward_maps)
        if not confirmed:
            raise EndfieldAPIError("终末地签到", message="未能确认今日签到结果，请在官方签到页核对。")
        logger.info(
            f"[endfield-community] attendance status={status} post={post_seconds:.3f} "
            f"calendar={time.perf_counter() - calendar_started:.3f} "
            f"calendar_ok={str(calendar_ok).lower()}"
        )
        return AttendanceResult(
            status, message, tuple(rewards), monthly_count, calendar_days, milestones
        )

    async def card_detail(
        self,
        account_token: str,
        role: RoleCandidate | Any,
        *,
        background: bool = False,
    ) -> dict[str, Any]:
        payload = await self._personal_card_payload(
            account_token, role, "/api/v1/game/endfield/card/detail", background=background
        )
        data = payload.get("data")
        detail = data.get("detail") if isinstance(data, dict) else None
        if not isinstance(detail, dict) or not detail:
            raise EndfieldAPIError("查询终末地档案", message="官方接口未返回角色档案数据，请稍后重试。")
        return detail

    async def _personal_card_payload(
        self,
        account_token: str,
        role: RoleCandidate | Any,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        background: bool = False,
    ) -> dict[str, Any]:
        return await self._community_get(
            account_token, path, role=role, background=background,
            params={
                **(params or {}),
                "roleId": str(role.role_id),
                "serverId": str(role.server_id),
            },
        )

    async def _community_get(
        self,
        account_token: str,
        path: str,
        *,
        role: Any = None,
        params: dict[str, Any] | None = None,
        background: bool = False,
    ) -> dict[str, Any]:
        """角色列表和个人档案共用一次换签重试，列表请求不指定游戏角色。"""
        async def request(context: _SklandContext) -> dict[str, Any]:
            headers = None
            if role is not None and context.provider == ACCOUNT_PROVIDER_SKPORT:
                headers = {"sk-game-role": f"3_{role.role_id}_{role.server_id}"}
            return await self._signed_skland_request(
                context, "GET", path, params=params, extra_headers=headers
            )

        options = {"background": True} if background else {}
        context = await self._skland_context(account_token, **options)
        try:
            return await request(context)
        except EndfieldAPIError as exc:
            if not _should_refresh_skland_context(exc):
                raise
            refreshed = await self._skland_context(
                account_token, refresh=True, stale_context=context, **options
            )
            return await request(refreshed)

    async def indie_hard(
        self, account_token: str, role: RoleCandidate | Any
    ) -> dict[str, Any]:
        """查询绑定角色的影拓丰碑个人记录。

        The endpoint is separate from ``card/detail``: the latter only carries a
        compact summary while this response contains the per-stage records and
        the historical groups needed by the account challenge cards.
        """
        payload = await self._personal_card_payload(
            account_token,
            role,
            "/api/v1/game/endfield/card/indie-hard",
        )
        return _challenge_result(payload, "indieHard", "indieHardGroups", "影拓丰碑")

    async def war_echoes(
        self,
        account_token: str,
        role: RoleCandidate | Any,
        *,
        season_id: str = "",
    ) -> dict[str, Any]:
        """查询绑定角色的战争回响赛季、轮换和个人记录。"""
        params: dict[str, Any] = {}
        if season_id:
            params["seasonId"] = str(season_id)
        payload = await self._personal_card_payload(
            account_token,
            role,
            "/api/v1/game/endfield/card/war-echoes",
            params=params,
        )
        return _challenge_result(payload, "warEchoes", "seasons", "战争回响")

    async def currency_balances(
        self, account_token: str, role: RoleCandidate | Any
    ) -> dict[int, int]:
        queries = RoleQueries(self, account_token, role)

        async def fetch_balance(currency_type: int) -> int | None:
            body: dict[str, int | str] = {"limit": 1, "currencyType": currency_type, "changeType": 0}
            data = await self._currency_page(queries, body, "查询终末地货币")
            items = data["list"]
            if not items or not isinstance(items[0], dict):
                return None
            try:
                return int(items[0]["after"])
            except (KeyError, TypeError, ValueError):
                return None

        results = await asyncio.gather(
            *(fetch_balance(currency_type) for currency_type in CURRENCY_TYPES),
            return_exceptions=True,
        )
        balances: dict[int, int] = {}
        errors: list[Exception] = []
        for currency_type, result in zip(CURRENCY_TYPES, results, strict=True):
            if isinstance(result, Exception):
                errors.append(result)
            elif result is not None:
                balances[currency_type] = result
        if not balances and errors:
            raise errors[0]
        return balances

    async def currency_logs(
        self,
        account_token: str,
        role: RoleCandidate | EndfieldRole,
        *,
        currency_types: tuple[int, ...] = CURRENCY_TYPES,
        start_ts: int | None = None,
        end_ts: int | None = None,
        change_type: int = 0,
        limit: int | None = None,
    ) -> dict[int, tuple[CurrencyLogItem, ...]]:
        """Fetch resource logs in the requested time window for one role.

        The customer-service API returns newest records first and uses the last
        record's ``seqId`` as the cursor for the next page.  Passing ``None``
        for ``start_ts`` fetches the complete available history; a bounded
        ``start_ts`` stops as soon as a record falls before that timestamp.
        """

        if start_ts is not None and end_ts is not None and start_ts > end_ts:
            raise ValueError("资源流水查询的开始时间不能晚于结束时间")
        if int(change_type) not in {0, 1, 2}:
            raise ValueError("不支持的流水类型，必须是 0（全部）、1（获取）或 2（消耗）")
        requested_types = tuple(dict.fromkeys(int(item) for item in currency_types))
        invalid_types = [item for item in requested_types if item not in CURRENCY_TYPES]
        if invalid_types:
            raise ValueError(f"不支持的资源类型：{', '.join(map(str, invalid_types))}")
        if not requested_types:
            return {}

        queries = RoleQueries(self, account_token, role)
        if limit is None:
            limit = 10 if i18n.is_skport_role(role) else 50
        page_limit = max(1, min(int(limit), 100))

        async def fetch(currency_type: int) -> tuple[CurrencyLogItem, ...]:
            rows: list[CurrencyLogItem] = []
            seq_id: int | str | None = None
            seen_cursors: set[str] = set()
            while True:
                body: dict[str, Any] = {
                    "limit": page_limit,
                    "currencyType": currency_type,
                    "changeType": int(change_type),
                }
                if seq_id is not None:
                    body["seqId"] = seq_id
                data = await self._currency_page(queries, body, "查询终末地资源流水")
                raw_items = data["list"]
                has_next = _as_bool(data.get("hasNext", data.get("hasMore")))
                if not raw_items and has_next:
                    raise EndfieldAPIError("查询终末地资源流水", message="官方流水分页异常，请稍后重试。")

                stop_early = False
                for raw in raw_items:
                    if not isinstance(raw, dict):
                        raise EndfieldAPIError("查询终末地资源流水", message="官方返回的流水记录不完整，请稍后重试。")
                    item = CurrencyLogItem.from_api(raw, currency_type=currency_type)
                    if item.currency_type != currency_type:
                        raise EndfieldAPIError("查询终末地资源流水", message="官方资源记录与查询的币种不符，请稍后重试。")
                    if end_ts is not None and item.change_time > end_ts:
                        continue
                    if start_ts is not None and item.change_time < start_ts:
                        stop_early = True
                        break
                    rows.append(item)

                if stop_early or not has_next:
                    break
                # 客服网页原样传回末条记录的游标，包括字符串格式的序号。
                seq_id = raw_items[-1].get("seqId")
                if not isinstance(seq_id, (int, str)) or not _as_int(seq_id) or str(seq_id) in seen_cursors:
                    raise EndfieldAPIError("查询终末地资源流水", message="官方流水分页异常，请稍后重试。")
                seen_cursors.add(str(seq_id))
                await asyncio.sleep(0.25)
            return tuple(rows)

        result: dict[int, tuple[CurrencyLogItem, ...]] = {}
        failure: EndfieldAPIError | None = None
        for currency_type in requested_types:
            try:
                result[currency_type] = await fetch(currency_type)
            except EndfieldAPIError as exc:
                failure = exc
                if is_authentication_error(exc) or is_skland_rate_limit_error(exc.code, str(exc)):
                    break
        if failure and not result:
            raise failure
        return result

    async def _currency_page(
        self, queries: RoleQueries, body: dict[str, int | str], operation: str
    ) -> dict[str, Any]:
        provider, raw_account_token = decode_account_credential(queries.account)
        if not currency_provider_matches(provider, queries.role):
            raise EndfieldAPIError(operation, message="账号与角色区服不一致，请重新绑定。")
        config = _PROVIDER_CONFIGS[provider]
        base = config.customer_service_base
        page = "/app/zh-cn/endfield/gamelogs/2" if provider == ACCOUNT_PROVIDER_SKPORT else "/app/endfield/gamelogs/2"
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": base,
            "Referer": base + page,
            "x-account-token": raw_account_token,
            "x-role-server-id": str(queries.role.server_id),
            "x-hg-language": "zh-cn",
        }

        async def send(scoped_token: str) -> dict[str, Any]:
            role_provider, role_token = decode_service_token(scoped_token)
            if role_provider != provider:
                raise EndfieldAPIError(operation, message="账号与角色区服不一致，请重新绑定。")
            payload = await self._json_request(
                operation, "POST", base + config.currency_path,
                headers={**headers, "x-role-token": role_token}, json_body=body,
            )
            data = payload.get("data")
            # Gryphline 无记录时会省略列表。上一页明确还有数据时，空对象不能当作同步完成。
            if (
                provider == ACCOUNT_PROVIDER_SKPORT and str(payload.get("code")) == "0"
                and data == {} and "seqId" not in body
            ):
                return {"list": [], "hasNext": False}
            if not isinstance(data, dict) or not isinstance(data.get("list"), list):
                raise EndfieldAPIError(operation, message="官方未返回完整的资源记录，请稍后重试。")
            return data

        return await queries.request(send)

    async def endfield_card_detail(self, account_token: str, role: RoleCandidate | Any) -> dict[str, Any]:
        """查询森空岛终末地个人详情（含奖章进度）。

        GET /api/v1/game/endfield/card/detail?roleId=<id>&serverId=<id>，签名 GET（query 入签名）。
        奖章进度在 ``data.detail.achieve.achieveMedals[]``，每枚含 ``achievementData.id`` /
        ``level`` / ``isPlated``。依据 docs/reference/skland_endfield_personal_api.md（2026-07-15 实测）。
        """
        return await self._personal_card_payload(
            account_token, role,
            "/api/v1/game/endfield/card/detail",
        )

    async def get_gacha_roles(self, account_token: str) -> list[RoleCandidate]:
        provider, _raw_token = decode_account_credential(account_token)
        config = _PROVIDER_CONFIGS[provider]
        oauth_token = await self._oauth_token(account_token, config.gacha_app_code, grant_type=1)
        payload = await self._json_request(
            "查询终末地账号", "GET", f"{config.binding_base}/account/binding/v1/binding_list",
            params={"token": oauth_token, "appCode": "endfield"},
        )
        return _extract_gacha_binding_roles(payload)

    def discard_u8_token(self, account_token: str, binding_uid: str, rejected: str) -> None:
        key = (account_credential_fingerprint(account_token), binding_uid)
        cached = self._u8_cache.get(key)
        if cached and cached[0] == rejected:
            del self._u8_cache[key]

    async def get_u8_token(self, account_token: str, binding_uid: str) -> str:
        provider, _raw_token = decode_account_credential(account_token)
        config = _PROVIDER_CONFIGS[provider]
        if not binding_uid:
            raise EndfieldAPIError("获取抽卡凭据", message="通行证未返回角色所属账号，请重新绑定。")
        fingerprint = account_credential_fingerprint(account_token)
        cache_key = (fingerprint, binding_uid)
        cached = self._u8_cache.get(cache_key)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        oauth_token = await self._oauth_token(account_token, config.gacha_app_code, grant_type=1)
        payload = await self._json_request(
            "获取抽卡凭据", "POST", f"{config.binding_base}/account/binding/v1/u8_token_by_uid",
            json_body={"token": oauth_token, "uid": binding_uid},
        )
        data = payload.get("data") or {}
        token = str(data.get("token") or data.get("u8Token") or data.get("u8_token") or "")
        if not token:
            raise EndfieldAPIError("获取抽卡凭据", message="官方接口未返回抽卡凭据，请稍后重试。")
        scoped_token = encode_service_token(token, provider)
        self._u8_cache[cache_key] = (scoped_token, time.monotonic() + 540)
        return scoped_token

    async def character_pool_names(self, u8_token: str, server_id: str) -> dict[str, str]:
        provider, raw_u8_token = decode_service_token(u8_token)
        config = _PROVIDER_CONFIGS[provider]
        # The Gryphline API exposes character records by their fixed pool type,
        # but does not expose the CN-only /char/pool metadata endpoint.
        if provider == ACCOUNT_PROVIDER_SKPORT:
            return {}
        payload = await self._json_request(
            "查询角色卡池", "GET", f"{config.gacha_base}/api/record/char/pool",
            params={"lang": "zh-cn", "token": raw_u8_token, "server_id": server_id},
        )
        result: dict[str, str] = {}
        for item in _response_items(payload):
            pool_type = str(item.get("poolType") or item.get("pool_type") or item.get("type") or "")
            name = localized_text(
                item.get("poolName") or item.get("pool_name") or item.get("name"),
                default=pool_type,
            )
            if pool_type:
                result[pool_type] = name
        return result

    async def weapon_pools(self, u8_token: str, server_id: str) -> list[tuple[str, str]]:
        provider, raw_u8_token = decode_service_token(u8_token)
        config = _PROVIDER_CONFIGS[provider]
        payload = await self._json_request(
            "查询武器卡池", "GET", f"{config.gacha_base}/api/record/weapon/pool",
            params={"lang": "zh-cn", "token": raw_u8_token, "server_id": server_id},
        )
        result: list[tuple[str, str]] = []
        for item in _response_items(payload):
            pool_id = str(item.get("poolId") or item.get("pool_id") or item.get("id") or "")
            if not pool_id:
                raise EndfieldAPIError("查询武器卡池", message="武器池列表不完整，请稍后重试。")
            result.append(
                (
                    pool_id,
                    localized_text(
                        item.get("poolName") or item.get("pool_name") or item.get("name"),
                        default=pool_id,
                    ),
                )
            )
        return result

    async def character_records(
        self, role: Any, u8_token: str, pool_type: str, *, seq_id: str = "", pool_name: str = ""
    ) -> GachaPage:
        provider, raw_u8_token = decode_service_token(u8_token)
        config = _PROVIDER_CONFIGS[provider]
        params = {"lang": "zh-cn", "pool_type": pool_type, "token": raw_u8_token, "server_id": role.server_id}
        if seq_id:
            params["seq_id"] = seq_id
        payload = await self._json_request("同步角色抽卡", "GET", f"{config.gacha_base}/api/record/char", params=params)
        items = _response_items(payload)
        page_pool_version = _response_pool_version(payload)
        records = tuple(
            _character_record(role, item, pool_type, pool_name, page_pool_version)
            for item in items
            if item.get("seqId") is not None and (item.get("charId") or _gacha_kind(item) != "draw")
        )
        next_seq_id = str(items[-1].get("seqId") or "") if items else ""
        return GachaPage(records, _response_has_more(payload), next_seq_id)

    async def weapon_records(
        self, role: Any, u8_token: str, pool_id: str = "", *, seq_id: str = "", pool_name: str = ""
    ) -> GachaPage:
        provider, raw_u8_token = decode_service_token(u8_token)
        config = _PROVIDER_CONFIGS[provider]
        params = {"lang": "zh-cn", "token": raw_u8_token, "server_id": role.server_id}
        if pool_id:
            params["pool_id"] = pool_id
        if seq_id:
            params["seq_id"] = seq_id
        payload = await self._json_request("同步武器抽卡", "GET", f"{config.gacha_base}/api/record/weapon", params=params)
        items = _response_items(payload)
        page_pool_version = _response_pool_version(payload)
        records = tuple(
            _weapon_record(role, item, pool_id, pool_name, page_pool_version)
            for item in items
            if item.get("seqId") is not None and (item.get("weaponId") or _gacha_kind(item) != "draw")
        )
        next_seq_id = str(items[-1].get("seqId") or "") if items else ""
        return GachaPage(records, _response_has_more(payload), next_seq_id)

    async def _skland_context(
        self,
        account_token: str,
        *,
        refresh: bool = False,
        stale_context: _SklandContext | None = None,
        background: bool = False,
    ) -> _SklandContext:
        provider = decode_account_credential(account_token)[0]
        config = _PROVIDER_CONFIGS[provider]
        key = account_credential_fingerprint(account_token)
        domain = skland_path_domain(config.credential_path, host=config.community_base)

        def classify(exc: Exception) -> tuple[str, str, float] | None:
            if isinstance(exc, EndfieldAPIError) and _skland_systemic_cooldown(exc) > 0:
                return (exc.operation, str(exc.code), float(exc.retry_after_seconds or 0.0))
            return None

        def log_exchange(
            result: str, lock_wait: float, interval_wait: float, exchange: float, fg_waiters: int
        ) -> None:
            log = (
                logger.warning
                if lock_wait + interval_wait > SKLAND_EXCHANGE_QUEUE_WARN_SECONDS
                else logger.info
            )
            log(
                f"[endfield-community] exchange result={result} lock_wait={lock_wait:.3f} "
                f"interval_wait={interval_wait:.3f} exchange={exchange:.3f} "
                f"foreground_waiters={fg_waiters}"
            )

        try:
            return await self._coordinator.get_or_exchange(
                key,
                lambda: self._create_skland_context(account_token, provider, config),
                domain=domain,
                refresh=refresh,
                stale_context=stale_context,
                background=background,
                queue_warn_seconds=SKLAND_EXCHANGE_QUEUE_WARN_SECONDS,
                classify_failure=classify,
                on_log=log_exchange,
            )
        except SklandCircuitOpenError as exc:
            raise EndfieldAPIError(
                exc.operation,
                exc.code,
                "官方请求过于频繁，请稍候再试。",
                retry_after_seconds=exc.retry_after_seconds,
            ) from None

    async def _create_skland_context(
        self,
        account_token: str,
        provider: str,
        config: _ProviderConfig,
    ) -> _SklandContext:
        headers = {}
        if provider == ACCOUNT_PROVIDER_SKPORT:
            headers = {
                "Origin": config.origin,
                "Referer": config.referer,
                "platform": "3",
                "vName": "1.0.0",
                "sk-language": config.language,
            }

        async def exchange(path: str) -> dict[str, Any]:
            # 授权码只能用一次，每次换取社区凭据都要重新申请。
            oauth_code = await self._oauth_token(
                account_token, config.community_app_code, grant_type=0, field="code"
            )
            return await self._json_request(
                "获取社区凭据", "POST", config.community_base + path,
                json_body={"code": oauth_code, "kind": 1},
                headers={**headers, "timestamp": str(int(time.time()))} if headers else None,
            )

        try:
            credential_payload = await exchange(config.credential_path)
        except EndfieldAPIError as exc:
            if exc.operation != "获取社区凭据" or exc.code != "404":
                raise
            credential_payload = await exchange("/api/v1/user/auth/generate_cred_by_code")
        credential_data = credential_payload.get("data") or {}
        cred = str(credential_data.get("cred") or "")
        if not cred:
            raise EndfieldAPIError("获取社区凭据", message="官方接口未返回社区认证凭据，请稍后重试。")
        sign_token = str(credential_data.get("token") or credential_data.get("salt") or "")
        server_time = _as_int(credential_payload.get("timestamp"))
        if not sign_token:
            refresh_headers = headers or {"User-Agent": SKLAND_REFRESH_USER_AGENT}

            async def refresh(path: str) -> dict[str, Any]:
                request_headers = {**refresh_headers, "cred": cred, "Content-Type": "application/json"}
                if provider == ACCOUNT_PROVIDER_SKPORT:
                    request_headers["timestamp"] = str(int(time.time()))
                return await self._json_request(
                    "刷新社区签名", "GET", config.community_base + path, headers=request_headers
                )

            try:
                refresh_payload = await refresh("/web/v1/auth/refresh")
            except EndfieldAPIError as exc:
                if provider != ACCOUNT_PROVIDER_SKPORT or exc.code != "404":
                    raise
                # 两个刷新接口使用同一份社区凭据，无需重新申请授权码。
                refresh_payload = await refresh("/api/v1/auth/refresh")
            data = refresh_payload.get("data") or {}
            sign_token = str(data.get("token") or data.get("salt") or "")
            if not sign_token:
                raise EndfieldAPIError("刷新社区签名", message="官方接口未返回签名凭据，请稍后重试。")
            server_time = _as_int(refresh_payload.get("timestamp"))
        now = int(time.time())
        context = _SklandContext(
            cred=cred,
            sign_token=sign_token,
            server_time=server_time or now,
            client_time=now,
            expires_at=time.monotonic() + SKLAND_CONTEXT_TTL_SECONDS,
            provider=provider,
        )
        return context

    async def _oauth_token(
        self, account_token: str, app_code: str, *, grant_type: int, field: str = "token"
    ) -> str:
        provider, raw_account_token = decode_account_credential(account_token)
        config = _PROVIDER_CONFIGS[provider]
        payload = await self._json_request(
            "账号授权", "POST", f"{config.account_base}/user/oauth2/v2/grant",
            json_body={"appCode": app_code, "token": raw_account_token, "type": grant_type},
            headers={"x-language": "zh-cn"} if provider == ACCOUNT_PROVIDER_SKPORT else None,
            retry_network=True,
        )
        value = str((payload.get("data") or {}).get(field) or "")
        if not value:
            raise EndfieldAPIError("账号授权", message="官方接口未返回授权信息，请稍后重试。")
        return value

    async def _signed_skland_request(
        self,
        context: _SklandContext,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        raw_body: str = "",
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        config = _PROVIDER_CONFIGS[context.provider]
        query = urlencode(params or {})
        timestamp = str(context.server_time + (int(time.time()) - context.client_time))
        sign_headers = {"platform": "3", "timestamp": timestamp, "dId": "", "vName": "1.0.0"}
        canonical = path + (query if method == "GET" else raw_body) + timestamp + json.dumps(
            sign_headers, ensure_ascii=False, separators=(",", ":")
        )
        hmac_hex = hmac.new(
            context.sign_token.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "cred": context.cred,
            "platform": "3",
            "timestamp": timestamp,
            "vName": "1.0.0",
            "sign": hashlib.md5(hmac_hex.encode("utf-8")).hexdigest(),
            "Origin": config.origin,
            "Referer": config.referer,
            "sk-language": config.language,
        }
        headers.update(extra_headers or {})
        domain = skland_path_domain(path, host=config.community_base)
        try:
            self._coordinator.check_domain(domain)
        except SklandCircuitOpenError as exc:
            raise EndfieldAPIError(
                exc.operation,
                exc.code,
                "官方请求过于频繁，请稍候再试。",
                retry_after_seconds=exc.retry_after_seconds,
            ) from None
        try:
            result = await self._json_request(
                "社区请求", method, f"{config.community_base}{path}", params=params, headers=headers,
                content=raw_body.encode("utf-8") if method == "POST" else None,
            )
        except EndfieldAPIError as exc:
            if str(exc.code) in {"405", "429"}:
                self._coordinator.record_domain_failure(
                    domain, exc.operation, exc.code, retry_after_seconds=exc.retry_after_seconds
                )
            raise
        self._coordinator.record_domain_success(domain)
        return result

    async def _json_request(
        self,
        operation: str,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
        allowed_statuses: set[int | str] | None = None,
        retry_network: bool = False,
    ) -> dict[str, Any]:
        response, payload = await self._json_response(
            operation, method, url, params=params, json_body=json_body, headers=headers,
            content=content, retry_network=retry_network,
        )
        self._check_json_payload(operation, response, payload, allowed_statuses)
        return payload

    async def _json_response(
        self,
        operation: str,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
        retry_network: bool = False,
    ) -> tuple[httpx.Response, dict[str, Any]]:
        """Send one request and decode its JSON object; business codes are checked by the caller."""
        attempts = 2 if retry_network else 1
        for attempt in range(attempts):
            try:
                response = await self.http.request(
                    method, url, params=params, json=json_body, headers=headers, content=content
                )
                break
            except httpx.HTTPError:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.4)
                    continue
                reason = ("无法连接 SKPORT，请管理员检查国际服网络和代理设置。"
                          if url.startswith(SKPORT_BASE + "/") else "网络请求失败，请稍候再试。")
                raise EndfieldConnectionError(operation, message=reason) from None
        retry_after = _response_retry_after(response)
        try:
            payload = response.json()
        except ValueError:
            if url.startswith(SKPORT_BASE + "/") and response.status_code == 404:
                raise EndfieldConnectionError(
                    operation, "404", "SKPORT 未返回接口数据。请管理员检查国际服网络和代理设置。"
                ) from None
            if response.status_code >= 400:
                raise EndfieldConnectionError(
                    operation,
                    code=str(response.status_code),
                    message="官方服务响应异常，请稍后重试。",
                    retry_after_seconds=retry_after,
                ) from None
            raise EndfieldConnectionError(operation, message="官方接口返回数据无法解析，请稍后重试。") from None
        if not isinstance(payload, dict):
            if response.status_code >= 400:
                raise EndfieldConnectionError(
                    operation,
                    code=str(response.status_code),
                    message="官方服务响应异常，请稍后重试。",
                    retry_after_seconds=retry_after,
                )
            raise EndfieldConnectionError(operation, message="官方接口数据格式异常，请稍后重试。")
        return response, payload

    @staticmethod
    def _check_json_payload(
        operation: str,
        response: httpx.Response,
        payload: dict[str, Any],
        allowed_statuses: set[int | str] | None = None,
    ) -> None:
        retry_after = _response_retry_after(response)
        if response.status_code in {405, 429}:
            raise EndfieldAPIError(
                operation, str(response.status_code), "官方接口暂时拒绝请求，请稍后重试。",
                retry_after_seconds=retry_after,
            )
        code = payload.get("code")
        if code not in (None, 0, "0"):
            raise EndfieldAPIError(
                operation,
                str(code),
                str(payload.get("message") or payload.get("msg") or ""),
                retry_after_seconds=retry_after,
            )
        status = payload.get("status")
        allowed_status_values = {str(item) for item in (allowed_statuses or set())}
        if status not in (None, 0, "0") and str(status) not in allowed_status_values:
            raise EndfieldAPIError(
                operation,
                str(status),
                str(payload.get("message") or payload.get("msg") or ""),
                retry_after_seconds=retry_after,
            )
        if response.status_code >= 400:
            # Gryphline 的部分错误只有 HTTP 状态和 message。识别过期信息后只传递固定文案。
            reason = "官方服务响应异常，请稍后重试。"
            if operation in {"查询武器卡池", "同步角色抽卡", "同步武器抽卡", "查询终末地货币", "查询终末地资源流水"}:
                message = str(payload.get("message") or payload.get("msg") or "")
                error = EndfieldAPIError(operation, str(response.status_code), message)
                if _role_token_rejected(error):
                    reason = "角色凭据失效，请稍后重试。"
                elif unsupported_pool(error):
                    reason = "当前区服不支持此卡池。"
            raise EndfieldAPIError(
                operation,
                code=str(response.status_code),
                message=reason,
                retry_after_seconds=retry_after,
            )


def _challenge_result(payload: dict[str, Any], key: str, list_key: str, title: str) -> dict[str, Any]:
    data = payload.get("data")
    if isinstance(data, dict) and key in data:
        result = data[key]
        if result is None:
            # 官方会给没有挑战记录的角色返回 null。缺字段则不能推断为空。
            return {}
        records = result.get(list_key) if isinstance(result, dict) else None
        if isinstance(records, list) and all(isinstance(record, dict) for record in records):
            return result
    raise EndfieldAPIError(f"查询{title}", message="官方返回的战绩数据不完整，请稍后重试。")


def _extract_endfield_roles(payload: dict[str, Any]) -> list[RoleCandidate]:
    return _binding_roles(payload, require_uid=False)


def _extract_gacha_binding_roles(payload: dict[str, Any]) -> list[RoleCandidate]:
    return _binding_roles(payload, require_uid=True)


def _binding_roles(payload: dict[str, Any], *, require_uid: bool) -> list[RoleCandidate]:
    """社区和通行证都按游戏、绑定账号、区服角色分层，通行证的 uid 用来查询抽卡和流水。"""
    data = payload.get("data") or payload
    candidates: list[RoleCandidate] = []
    for entry in _walk_dicts(data):
        app = entry.get("appCode") or entry.get("app_code") or entry.get("gameCode") or entry.get("gameId")
        name = str(entry.get("appName") or entry.get("gameName") or "")
        is_endfield = "endfield" in str(app).casefold() or "终末地" in name or "終末地" in name
        # binding_list 已按 appCode=endfield 查询，部分响应省略外层游戏列表。
        if not is_endfield and not (require_uid and entry is data and not app):
            continue
        for binding in entry.get("bindingList") or entry.get("binding_list") or []:
            if not isinstance(binding, dict) or _as_bool(binding.get("isDeleted")) or _as_bool(binding.get("isDelete")):
                continue
            binding_uid = str(binding.get("uid") or "")
            if require_uid and not binding_uid:
                continue
            roles = binding.get("roles")
            roles = list(roles) if isinstance(roles, list) else []
            if isinstance(binding.get("defaultRole"), dict):
                roles.append(binding["defaultRole"])
            if not roles and (binding.get("roleId") or binding.get("role_id")):
                roles = [binding]
            for role in roles:
                if not isinstance(role, dict):
                    continue
                role_id = str(role.get("roleId") or role.get("role_id") or "")
                server = role.get("serverId", role.get("server_id", binding.get("serverId")))
                if not role_id or server is None:
                    continue
                server_id = str(server).strip()
                server_name = localized_text(
                    role.get("serverName") or role.get("server_name") or binding.get("serverName")
                )
                if not server_name:
                    server_name = {"2": "Asia", "3": "Americas / Europe"}.get(server_id) or localized_text(
                        role.get("serverType") or binding.get("channelName")
                    )
                candidates.append(
                    RoleCandidate(
                        binding_uid=binding_uid,
                        role_id=role_id,
                        server_id=server_id,
                        nickname=localized_text(
                            role.get("nickname") or role.get("nickName")
                            or binding.get("nickName") or binding.get("nickname"),
                            default="未命名角色",
                        ),
                        server_name=server_name,
                        channel_name=localized_text(binding.get("channelName")),
                    )
                )
    return _dedupe_roles(candidates)


def encode_account_credential(account_token: str, provider: str = ACCOUNT_PROVIDER_CN) -> str:
    normalized_provider = str(provider or "").strip().casefold()
    if normalized_provider not in _PROVIDER_CONFIGS:
        raise ValueError("不支持的终末地账号服务")
    token = _extract_account_token(account_token)
    if not token:
        raise ValueError("账号 Token 不能为空")
    if normalized_provider == ACCOUNT_PROVIDER_SKPORT and (
        token.startswith(("{", "[", "https://", "http://"))
        or token.casefold() in {"unauthorized", "null"}
        or not token.isascii() or not token.isprintable() or " " in token
    ):
        raise ValueError("SKPORT Token 格式无效")
    return json.dumps(
        {"kind": _ACCOUNT_CREDENTIAL_KIND, "provider": normalized_provider, "token": token},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def decode_account_credential(value: str) -> tuple[str, str]:
    text = str(value or "").strip()
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        payload = None
    if isinstance(payload, dict) and payload.get("kind") == _ACCOUNT_CREDENTIAL_KIND:
        provider = str(payload.get("provider") or "").strip().casefold()
        token = str(payload.get("token") or "").strip()
        if provider not in _PROVIDER_CONFIGS or not token:
            raise ValueError("终末地账号凭据格式无效")
        return provider, token
    token = _extract_account_token(text)
    if not token:
        raise ValueError("账号 Token 不能为空")
    return ACCOUNT_PROVIDER_CN, token


def account_credential_fingerprint(account_token: str) -> str:
    """Stable 24-hex key for a credential; JSON-encoded and bare forms of one token match.

    Used for process-local cache keys only, so tokens never appear in keys.
    """
    provider, raw_token = decode_account_credential(account_token)
    return hashlib.sha256(f"{provider}:{raw_token}".encode()).hexdigest()[:24]


def encode_service_token(token: str, provider: str) -> str:
    if provider == ACCOUNT_PROVIDER_CN:
        return str(token)
    return json.dumps(
        {"kind": _SERVICE_TOKEN_KIND, "provider": provider, "token": str(token)},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def decode_service_token(value: str) -> tuple[str, str]:
    text = str(value or "")
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        payload = None
    if isinstance(payload, dict) and payload.get("kind") == _SERVICE_TOKEN_KIND:
        provider = str(payload.get("provider") or "").strip().casefold()
        token = str(payload.get("token") or "")
        if provider not in _PROVIDER_CONFIGS or not token:
            raise ValueError("终末地服务凭据格式无效")
        return provider, token
    return ACCOUNT_PROVIDER_CN, text


def _extract_account_token(value: str) -> str:
    text = str(value or "").strip()
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return text
    if isinstance(payload, str):
        return payload.strip()
    if not isinstance(payload, dict):
        return text
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    for candidate in (
        data.get("content"), data.get("token"), data.get("accountToken"),
        payload.get("content"), payload.get("token"), payload.get("accountToken"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


def _response_items(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data", payload)
    if isinstance(data, dict):
        data = next((data[k] for k in ("list", "records", "items", "result", "poolList", "pools")
                     if isinstance(data.get(k), list)), None)
    if not isinstance(data, list) or any(not isinstance(item, dict) for item in data):
        raise EndfieldAPIError("查询抽卡记录", message="官方未返回完整列表，请稍后重试。")
    return data


def _response_has_more(payload: dict[str, Any]) -> bool:
    data = payload.get("data") or {}
    if isinstance(data, dict):
        return bool(data.get("hasMore") or data.get("has_more"))
    return False


def _response_pool_version(payload: dict[str, Any]) -> int:
    """记录接口在 data 顶层给出的 poolVersion（逐条 item 缺失时的兜底）。"""
    data = payload.get("data") or {}
    if isinstance(data, dict):
        return _as_int(data.get("poolVersion") or data.get("pool_version"))
    return 0


def _record_pool_version(item: dict[str, Any], page_pool_version: int) -> int:
    return _as_int(item.get("poolVersion") or item.get("pool_version")) or int(page_pool_version or 0)


def _character_record(
    role: Any, item: dict[str, Any], pool_type: str, pool_name: str, page_pool_version: int = 0,
) -> GachaRecord:
    return GachaRecord(
        role_id=role.role_id, server_id=role.server_id,
        pool_id=str(item.get("poolId") or item.get("pool_id") or pool_type),
        pool_name=localized_text(
            item.get("poolName") or item.get("pool_name") or pool_name,
            default=pool_type,
        ),
        pool_type=pool_type, seq_id=str(item.get("seqId")), gacha_ts=_normalize_timestamp(item.get("gachaTs")),
        item_id=str(item.get("charId") or ""),
        item_name=localized_text(item.get("charName"), default="未知角色" if _gacha_kind(item) == "draw" else ""),
        rarity=_normalize_rarity(item.get("rarity")), item_type="角色",
        is_new=_as_bool(item.get("isNew")), is_free=_as_bool(item.get("isFree")),
        pool_version=_record_pool_version(item, page_pool_version),
        **_gacha_extras(item),
    )


def _weapon_record(
    role: Any, item: dict[str, Any], pool_id: str, pool_name: str, page_pool_version: int = 0,
) -> GachaRecord:
    return GachaRecord(
        role_id=role.role_id, server_id=role.server_id,
        pool_id=str(item.get("poolId") or item.get("pool_id") or pool_id),
        pool_name=localized_text(
            item.get("poolName") or item.get("pool_name") or pool_name,
            default=pool_id,
        ),
        pool_type="weapon", seq_id=str(item.get("seqId")), gacha_ts=_normalize_timestamp(item.get("gachaTs")),
        item_id=str(item.get("weaponId") or ""),
        item_name=localized_text(item.get("weaponName"), default="未知武器" if _gacha_kind(item) == "draw" else ""),
        rarity=_normalize_rarity(item.get("rarity")), item_type="武器",
        weapon_type=localized_text(item.get("weaponType")), is_new=_as_bool(item.get("isNew")),
        is_free=_as_bool(item.get("isFree")),
        pool_version=_record_pool_version(item, page_pool_version),
        **_gacha_extras(item),
    )


def _gacha_kind(item: dict[str, Any]) -> str:
    """官方 kind；缺省为 draw（早期返回不带这个字段）。"""
    return str(item.get("kind") or "").strip() or "draw"


def _gacha_extras(item: dict[str, Any]) -> dict[str, Any]:
    """AKEGF 需要、统计用不到的字段：kind、nameText、giftRewardLabel、毫秒时间与原始 JSON。"""
    timestamp = _as_int(item.get("gachaTs"))
    return {
        "kind": _gacha_kind(item),
        "name_text": localized_text(item.get("nameText")),
        "gacha_ts_ms": timestamp if timestamp >= 1_000_000_000_000 else 0,
        "gift_reward_label": localized_text(item.get("giftRewardLabel")),
        "raw": json.dumps(item, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
    }


def _walk_dicts(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _dedupe_roles(roles: list[RoleCandidate]) -> list[RoleCandidate]:
    result: list[RoleCandidate] = []
    seen: set[tuple[str, str]] = set()
    for role in roles:
        key = (role.role_id, role.server_id)
        if not all(key) or key in seen:
            continue
        seen.add(key)
        result.append(role)
    return result


def _normalize_rarity(value: Any) -> int:
    if isinstance(value, str) and not value.strip().isdigit():
        match = re.search(r"(\d+)$", value.strip())
        rarity = int(match.group(1)) if match else 0
    else:
        rarity = _as_int(value)
    return rarity


def _normalize_timestamp(value: Any) -> int:
    timestamp = _as_int(value)
    return timestamp // 1000 if timestamp >= 1_000_000_000_000 else timestamp


def _attendance_award_entries(value: Any) -> list[tuple[Any, dict[str, Any]]]:
    if not isinstance(value, list):
        return []
    entries: list[tuple[Any, dict[str, Any]]] = []
    for award in value:
        entries.append((award, award if isinstance(award, dict) else {}))
    return entries


def _attendance_rewards(
    entries: list[tuple[Any, dict[str, Any]]], resource_maps: list[Any]
) -> list[AttendanceReward]:
    rewards: list[AttendanceReward] = []
    for award, award_details in entries:
        award_id = (
            award_details.get("id")
            or award_details.get("itemId")
            or award_details.get("resourceId")
            or (award if isinstance(award, (str, int)) else "")
        )
        # Keep sources separate: calendar entries supplement the actual award,
        # and an empty/generic calendar name must not erase a valid POST name.
        sources = [award_details, *_attendance_resource_infos(
            (award_id, award_details), resource_maps
        )]
        raw_ids = {
            candidate.casefold()
            for candidate in _attendance_id_candidates(award_id)
        }
        name = _attendance_human_name(
            tuple(
                source.get(key)
                for source in sources
                for key in ("name", "itemName", "resourceName")
            ),
            raw_ids,
        )
        canonical_id = _attendance_akedata_item_id(*sources, award_id)
        name = (
            name
            or _ATTENDANCE_AKEDATA_ITEM_NAMES.get(canonical_id)
            or "签到奖励"
        )
        count = _as_int(next((
            source[key]
            for source in sources
            for key in ("count", "quantity")
            if source.get(key) is not None and source[key] != ""
        ), 1))
        icon_url = _attendance_icon_url(*sources, canonical_id=canonical_id)
        rewards.append(AttendanceReward(name, count, icon_url))
    return rewards


def _attendance_diamond_milestones(
    calendar: list[Any], resource_maps: list[Any]
) -> tuple[AttendanceMilestone, ...]:
    # The month calendar is a sign-in ladder, not dated: entry N is the reward for
    # the Nth sign-in of the month, and completed entries always form a prefix.
    diamond = _ATTENDANCE_AKEDATA_ITEM_NAMES["item_diamond"]
    milestones: list[AttendanceMilestone] = []
    for day, entry in enumerate(calendar, 1):
        award_id = entry.get("awardId") if isinstance(entry, dict) else None
        if not award_id:
            continue
        reward = _attendance_rewards([(award_id, {})], resource_maps)[0]
        if reward.name == diamond:
            milestones.append(AttendanceMilestone(day, reward))
    return tuple(milestones)


def _attendance_resource_infos(award_id: Any, resource_maps: list[Any]) -> list[dict[str, Any]]:
    keys = _attendance_id_candidates(award_id)
    if not keys:
        keys = (str(award_id or ""),)
    resources: list[dict[str, Any]] = []
    for resource_map in resource_maps:
        if not isinstance(resource_map, dict):
            continue
        for key in keys:
            item = resource_map.get(key)
            if isinstance(item, dict):
                resources.append(item)
    return resources


def _attendance_human_name(values: tuple[Any, ...], raw_ids: set[str]) -> str:
    for value in values:
        text = _attendance_text(value)
        if not text:
            continue
        if (
            text.casefold() in raw_ids
            or text.casefold() in _ATTENDANCE_GENERIC_REWARD_NAMES
            or _attendance_is_internal_id(text)
        ):
            continue
        return text
    return ""


def _attendance_akedata_item_id(*values: Any) -> str:
    """Return a safe AKEData item id, without turning Skland aliases into URLs."""
    fallback = ""
    for value in values:
        for candidate in _attendance_id_candidates(value):
            normalized = candidate.casefold()
            if normalized in _ATTENDANCE_AKEDATA_ITEM_NAMES:
                return normalized
            for item_id, icon_id in _ATTENDANCE_AKEDATA_ICON_IDS.items():
                if normalized == icon_id:
                    return item_id
            if normalized in _ATTENDANCE_SKLAND_ICON_ITEMS:
                return _ATTENDANCE_SKLAND_ICON_ITEMS[normalized]
            if not fallback and _ATTENDANCE_AKEDATA_ITEM_ID_RE.fullmatch(candidate):
                fallback = candidate
    return fallback


def _attendance_icon_url(
    *values: Any,
    canonical_id: str = "",
) -> str:
    """Prefer the service icon, then fall back to the canonical AKEData icon."""
    for value in values:
        icon = _attendance_icon_value(value)
        if icon.startswith(("http://", "https://", "data:")):
            return icon
    if canonical_id:
        icon_id = _ATTENDANCE_AKEDATA_ICON_IDS.get(canonical_id, canonical_id)
        return f"{_ATTENDANCE_AKEDATA_ITEM_ICON_BASE}/{icon_id}.png"
    return ""


def _attendance_icon_value(value: Any, *, _depth: int = 0) -> str:
    if _depth > 3:
        return ""
    if isinstance(value, str):
        icon = value.strip()
        return icon if icon.startswith(("http://", "https://", "data:")) else ""
    if not isinstance(value, dict):
        return ""
    for key in ("icon", "iconUrl", "iconPath", "image", "imageUrl", "url", "src"):
        icon = _attendance_icon_value(value.get(key), _depth=_depth + 1)
        if icon:
            return icon
    return ""


def _attendance_id_candidates(value: Any, *, _depth: int = 0) -> tuple[str, ...]:
    """Extract possible canonical item ids from a Skland resource object."""
    if _depth > 4:
        return ()

    candidates: list[str] = []

    def add(raw: Any) -> None:
        if isinstance(raw, bool) or raw is None:
            return
        text = str(raw).strip()
        if not text:
            return
        normalized = re.split(r"[?#]", text, maxsplit=1)[0].rstrip("/")
        parts = [text, normalized]
        basename = normalized.rsplit("/", 1)[-1]
        if basename:
            parts.append(basename)
        for part in tuple(parts):
            stem = re.sub(r"\.(?:png|jpe?g|webp|svg)$", "", part, flags=re.IGNORECASE)
            if stem != part:
                parts.append(stem)
        for part in parts:
            if part and part not in candidates:
                candidates.append(part)

    if isinstance(value, (str, int, float)):
        add(value)
    elif isinstance(value, dict):
        for key in (
            "id",
            "itemId",
            "resourceId",
            "item_id",
            "resource_id",
            "iconId",
            "icon",
            "iconUrl",
            "iconPath",
            "image",
            "imageUrl",
            "url",
            "src",
            "name",
            "itemName",
            "resourceName",
        ):
            add_values = _attendance_id_candidates(value.get(key), _depth=_depth + 1)
            for candidate in add_values:
                add(candidate)
        for key in ("resource", "item", "resourceInfo", "data"):
            nested = _attendance_id_candidates(value.get(key), _depth=_depth + 1)
            for candidate in nested:
                add(candidate)
    elif isinstance(value, (list, tuple)):
        for child in value:
            for candidate in _attendance_id_candidates(child, _depth=_depth + 1):
                add(candidate)
    return tuple(candidates)


def _attendance_is_internal_id(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if "://" in text or "/" in text or "\\" in text:
        return True
    return bool(re.fullmatch(r"[a-z][a-z0-9]*(?:[_-][a-z0-9]+)+", text.casefold()))


def _attendance_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("zh-cn", "zh_CN", "zh-CN", "zh", "cn", "text", "value", "name"):
            text = _attendance_text(value.get(key))
            if text:
                return text
    return ""


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in {"1", "true", "yes"}
    return bool(value)





def _skland_systemic_cooldown(error: EndfieldAPIError) -> float:
    code = str(error.code)
    if error.operation not in _SKLAND_SYSTEMIC_OPERATIONS or code not in _SKLAND_SYSTEMIC_CODES:
        return 0.0
    configured = max(0.0, float(error.retry_after_seconds or 0.0))
    if code == "405":
        return max(configured, 15 * 60.0)
    if code == "429":
        return max(configured, 60.0)
    return max(configured, 30.0)


def _response_retry_after(response: httpx.Response) -> float:
    value = str(response.headers.get("Retry-After") or "").strip()
    if not value:
        return 0.0
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        retry_at = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)
    return max(0.0, (retry_at - datetime.now(timezone.utc)).total_seconds())


def _sanitize_message(value: str) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    text = re.sub(r"https?://\S+", "<URL>", text)
    text = re.sub(r"(?<!\d)1\d{10}(?!\d)", "<PHONE>", text)
    text = re.sub(r"(?i)(token|cred|code|sign|uid)\s*[:=]\s*[^\s,;]+", r"\1=<REDACTED>", text)
    text = re.sub(r"(?<!\d)\d{4,8}(?!\d)", "<NUMBER>", text)
    return text[:160]


def _should_refresh_skland_context(error: EndfieldAPIError) -> bool:
    """Retry only failures that a fresh signing context can actually repair."""
    return (
        error.operation == "社区请求"
        and error.code in _SKLAND_CONTEXT_RETRY_CODES
        and is_authentication_error(error, session_only=True)
    )
