"""个人查询仅使用发送者的绑定角色，私有数据不进入公共资源快照。"""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime

import httpx
from loguru import logger

from ..account.client import (
    ACCOUNT_PROVIDER_SKPORT,
    decode_account_credential,
    is_asia_role,
)
from ..account.crypto import CredentialCipher
from ..account.store import EndfieldRole
from ..announcements.models import BEIJING
from ..gacha.assets import GachaPoolRule
from ..gacha.service import EndfieldGachaService
from ..rendering.resource_models import PersonalBudget, UnboundBudget
from .budget import build_budget
from .budget_options import BudgetError, BudgetOptions
from .service import ResourceService


async def _optional(label, request, fallback, *, timeout=12):
    try:
        return await asyncio.wait_for(request, timeout=timeout)
    except (OSError, RuntimeError, ValueError, LookupError, TypeError, sqlite3.Error, httpx.HTTPError) as exc:
        logger.warning("[endfield] 攒抽查询跳过{}，错误类型 {}", label, type(exc).__name__)
        return fallback


class BudgetService:
    def __init__(self, public: ResourceService, store, client, detail_loader):
        self.public = public
        self.store = store
        self.client = client
        self.detail_loader = detail_loader

    async def _currency(self, token: str, role: EndfieldRole, now: datetime, options: BudgetOptions):
        if is_asia_role(role) or decode_account_credential(token)[0] == ACCOUNT_PROVIDER_SKPORT:
            return {}, None
        # 两个接口共用角色授权。先获取余额，再复用授权读取近两天的月卡记录。
        balances = await _optional("余额", self.client.currency_balances(token, role), {})
        if options.tier == "零氪":
            return balances, None
        end = int(now.timestamp())
        start = end - 48 * 3600
        recent = await _optional("月卡流水", self.client.currency_logs(
            token, role, currency_types=(2,), start_ts=start, end_ts=end, change_type=1,
        ), None, timeout=5)
        if recent is None:
            recent = await _optional("本地流水", asyncio.to_thread(
                self.store.list_currency_logs, role, (2,), start_ts=start, end_ts=end, change_type=1,
            ), {})
        last = max((item.change_time for item in recent.get(2, ()) if item.change_reason == "21"), default=None)
        return balances, last

    async def query(self, user_id: str, options: BudgetOptions, *,
                    now: datetime | None = None) -> PersonalBudget | UnboundBudget:
        role = await asyncio.to_thread(self.store.resolve_role, user_id, options.selector)
        if role is None:
            if options.selector and await asyncio.to_thread(self.store.list_roles, user_id):
                raise BudgetError("未找到指定账号，发送 /ef 账号 可查看有效编号。")
            public = await _optional("版本速览", self.public.query("", options.flags), None, timeout=120)
            return UnboundBudget(public)
        now = now or datetime.now(BEIJING)
        cipher = CredentialCipher.from_settings()
        token = await asyncio.to_thread(self.store.decrypt_token, role, cipher)
        gacha = EndfieldGachaService(self.store, self.client, cipher)

        async def analysis(rules):
            pool_rules = {key: GachaPoolRule(key, ids, type_code=0, table="char")
                          for key, ids in rules.up_ids.items()}
            result = await asyncio.to_thread(gacha.analysis, role, pool_rules=pool_rules)
            return result.pools

        async def calendar():
            if "--含月签" in options.flags or "--含额外" in options.flags:
                return await _optional("签到日历", self.client.attendance_progress(token, role), None)

        async def load_plan():
            rules = await self.public.rules()
            return rules, await _optional("抽卡分析", analysis(rules), ())

        (rules, pools), (detail, _), (balances, last), signed = await asyncio.gather(
            load_plan(),
            _optional("角色档案", self.detail_loader(token, role), ({}, False)),
            self._currency(token, role, now, options),
            calendar(),
        )
        return await asyncio.to_thread(
            build_budget, rules, role, options, now, detail=detail, balances=balances,
            monthly_last=last, pools=pools, signed_days=signed,
        )
