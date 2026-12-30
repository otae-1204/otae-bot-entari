"""Tests for shared Skland auth coordination, host-scoped WAF circuits, and unified auto-signin."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from PIL import Image

from otae_bot.config.core import AutoSigninSettings
from otae_bot.delivery import DeliveryResult, FAILED, SENT
from otae_bot.hypergryph.attendance_registry import (
    AttendanceCapability,
    AttendanceRegistry,
    AttendanceResult,
    AutoSigninRole,
    AutoSigninRoleOutcome,
)
from otae_bot.hypergryph.auto_signin import (
    AutoSigninService,
    SHANGHAI_TZ,
    is_user_due,
    parse_notify_mode,
    scheduled_slot_datetime,
)
from otae_bot.hypergryph.auto_signin_store import (
    AutoSigninStore,
    NOTIFY_CARD,
    NOTIFY_FAILURE_ONLY,
    NOTIFY_SILENT,
    NOTIFY_SUMMARY,
    RUN_AUTH_FAILED,
    RUN_DONE,
    RUN_RETRY,
)
from otae_bot.hypergryph.skland_coordinator import (
    SKLAND_DOMAIN_API_V1,
    SKLAND_DOMAIN_WEB_V1,
    SKPORT_DOMAIN_API_V1,
    SKPORT_DOMAIN_WEB_V1,
    SklandCircuitOpenError,
    SklandCoordinator,
    is_skland_already_signed_message,
    is_skland_auth_or_device_error,
    is_skland_rate_limit_error,
    is_skland_waf_block,
    skland_path_domain,
)


def _tiny_png() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (4, 4), color=(10, 20, 30)).save(buf, format="PNG")
    return buf.getvalue()


class SklandCoordinatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_host_scoped_path_domain_and_error_classification(self):
        self.assertEqual(
            skland_path_domain("/web/v1/user/auth/generate_cred_by_code"),
            SKLAND_DOMAIN_WEB_V1,
        )
        self.assertEqual(
            skland_path_domain("/api/v1/game/attendance"),
            SKLAND_DOMAIN_API_V1,
        )
        self.assertEqual(
            skland_path_domain("/web/v1/game/endfield/attendance", host="https://zonai.skport.com"),
            SKPORT_DOMAIN_WEB_V1,
        )
        self.assertEqual(
            skland_path_domain("https://zonai.skport.com/api/v1/game/player/binding"),
            SKPORT_DOMAIN_API_V1,
        )

        self.assertTrue(is_skland_waf_block("405"))
        self.assertTrue(is_skland_waf_block("", http_status=405))
        self.assertFalse(is_skland_waf_block("403"))

        self.assertTrue(is_skland_rate_limit_error("429", ""))
        self.assertTrue(is_skland_rate_limit_error("10001", "操作过于频繁，请稍后再试"))
        self.assertFalse(is_skland_rate_limit_error("10001", "请勿重复签到！"))
        self.assertFalse(is_skland_rate_limit_error("10001", "设备信息无效"))

        self.assertTrue(is_skland_already_signed_message("请勿重复签到！"))
        self.assertTrue(is_skland_already_signed_message("already signed"))
        self.assertFalse(is_skland_already_signed_message("设备信息无效"))
        self.assertFalse(is_skland_already_signed_message("操作过于频繁，请稍后再试"))

        self.assertTrue(is_skland_auth_or_device_error("10001", "设备信息无效"))
        self.assertFalse(is_skland_auth_or_device_error("10001", "请勿重复签到！"))
        self.assertFalse(is_skland_auth_or_device_error("10001", "操作过于频繁，请稍后再试"))

    async def test_skport_405_does_not_block_cn_skland_and_api_v1_does_not_block_web_v1(self):
        coordinator = SklandCoordinator(exchange_interval_seconds=0.0)
        coordinator.record_domain_failure(SKPORT_DOMAIN_WEB_V1, "获取社区凭据", "405")
        coordinator.record_domain_failure(SKLAND_DOMAIN_API_V1, "查询游戏绑定", "405")

        with self.assertRaises(SklandCircuitOpenError):
            coordinator.check_domain(SKPORT_DOMAIN_WEB_V1)
        with self.assertRaises(SklandCircuitOpenError):
            coordinator.check_domain(SKLAND_DOMAIN_API_V1)

        # CN /web/v1/* remains unaffected by both SKPORT 405 and CN /api/v1/* 405.
        coordinator.check_domain(SKLAND_DOMAIN_WEB_V1)

    async def test_endfield_and_arknights_share_cached_context_without_double_exchange(self):
        from plugins.arknights import client as ak_client_mod
        from plugins.endfield.account import client as ef_client_mod

        exchanges = 0

        async def handler(request: httpx.Request):
            nonlocal exchanges
            if request.url.host == "as.hypergryph.com":
                return httpx.Response(200, json={"status": 0, "data": {"code": "oauth-code"}})
            if request.url.path == "/web/v1/user/auth/generate_cred_by_code":
                exchanges += 1
                return httpx.Response(
                    200,
                    json={"code": 0, "timestamp": 1000, "data": {"cred": "shared-cred", "token": "shared-sign"}},
                )
            if request.url.path == "/web/v1/game/endfield/attendance" and request.method == "POST":
                self.assertEqual(request.headers["cred"], "shared-cred")
                return httpx.Response(200, json={"code": 0, "data": {"awardIds": [], "resourceInfoMap": {}}})
            if request.url.path == "/web/v1/game/endfield/attendance" and request.method == "GET":
                return httpx.Response(200, json={"code": 0, "data": {"calendar": [{"done": True}], "resourceInfoMap": {}}})
            if request.url.path == "/api/v1/game/attendance" and request.method == "GET":
                self.assertEqual(request.headers["cred"], "shared-cred")
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {
                            "currentTs": 1700000000,
                            "calendar": [{"type": "daily", "done": True, "available": False}],
                            "records": [{"ts": 1700000000}],
                        },
                    },
                )
            raise AssertionError(f"unexpected {request.method} {request.url}")

        coordinator = SklandCoordinator(exchange_interval_seconds=0.0)
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        ef = ef_client_mod.EndfieldOfficialClient(http, coordinator=coordinator)
        ak = ak_client_mod.ArknightsClient(http, coordinator=coordinator)
        try:
            ef_res = await ef.attendance(
                "same-raw-token",
                SimpleNamespace(role_id="r1", server_id="1"),
                background=True,
            )
            ak_res = await ak.attendance(
                "same-raw-token",
                SimpleNamespace(uid="u1", game_id="1"),
                background=True,
            )
        finally:
            await http.aclose()

        self.assertEqual(ef_res.status, "success")
        self.assertEqual(ak_res.status, "already")
        self.assertEqual(exchanges, 1)
        self.assertEqual(coordinator.metrics["cache_hits"], 1)

    def test_community_outage_cannot_pause_a_bound_account(self):
        from plugins.endfield.account.client import EndfieldAPIError, is_authentication_error

        for error in (EndfieldAPIError("获取社区凭据", "404"), EndfieldAPIError("账号授权", message="网络请求失败")):
            self.assertFalse(is_authentication_error(error))
        self.assertTrue(is_authentication_error(EndfieldAPIError("账号授权", "3")))

    def test_expired_login_counts_for_endfield_but_operation_names_do_not(self):
        from plugins.endfield.account.client import EndfieldAPIError, is_authentication_error

        self.assertTrue(is_authentication_error(EndfieldAPIError("社区请求", "10002", "登录已过期")))
        self.assertFalse(is_authentication_error(EndfieldAPIError("社区请求", "10000", "请求异常")))
        self.assertFalse(is_authentication_error(EndfieldAPIError("获取社区凭据", "10001", "参数错误")))

    async def test_10001_device_invalid_and_rate_limit_never_report_already_signed(self):
        from plugins.arknights import client as ak_client_mod
        from plugins.endfield.account import client as ef_client_mod

        ef_rl = ef_client_mod.EndfieldAPIError("社区请求", "10001", "操作过于频繁，请稍后再试")
        self.assertFalse(ef_client_mod.is_authentication_error(ef_rl))

        async def make_ef(msg: str):
            async def handler(request: httpx.Request):
                if request.url.host == "as.hypergryph.com":
                    return httpx.Response(200, json={"status": 0, "data": {"code": "oauth"}})
                if request.url.path == "/web/v1/user/auth/generate_cred_by_code":
                    return httpx.Response(200, json={"code": 0, "timestamp": 1000, "data": {"cred": "c", "token": "t"}})
                if request.url.path == "/web/v1/game/endfield/attendance" and request.method == "POST":
                    return httpx.Response(403, json={"code": 10001, "message": msg})
                raise AssertionError(str(request.url))

            http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            client = ef_client_mod.EndfieldOfficialClient(
                http, coordinator=SklandCoordinator(exchange_interval_seconds=0.0)
            )
            try:
                with self.assertRaises(ef_client_mod.EndfieldAPIError) as caught:
                    await client.attendance("tok", SimpleNamespace(role_id="r1", server_id="1"))
                return caught.exception
            finally:
                await http.aclose()

        ef_dev_err = await make_ef("设备信息无效")
        self.assertTrue(ef_client_mod.is_authentication_error(ef_dev_err))
        ef_rl_err = await make_ef("操作过于频繁，请稍后再试")
        self.assertFalse(ef_client_mod.is_authentication_error(ef_rl_err))

        async def make_ak(msg: str):
            async def handler(request: httpx.Request):
                if request.url.host == "as.hypergryph.com":
                    return httpx.Response(200, json={"status": 0, "data": {"code": "oauth"}})
                if request.url.path == "/web/v1/user/auth/generate_cred_by_code":
                    return httpx.Response(200, json={"code": 0, "timestamp": 1000, "data": {"cred": "c", "token": "t"}})
                if request.url.path == "/api/v1/game/attendance" and request.method == "GET":
                    return httpx.Response(200, json={"code": 0, "data": {"calendar": [], "records": []}})
                if request.url.path == "/api/v1/game/attendance" and request.method == "POST":
                    return httpx.Response(403, json={"code": 10001, "message": msg})
                raise AssertionError(str(request.url))

            http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            client = ak_client_mod.ArknightsClient(
                http, coordinator=SklandCoordinator(exchange_interval_seconds=0.0)
            )
            try:
                with self.assertRaises(ak_client_mod.ArknightsAPIError) as caught:
                    await client.attendance("tok", SimpleNamespace(uid="u1", game_id="1"))
                return caught.exception
            finally:
                await http.aclose()

        ak_dev_err = await make_ak("设备信息无效")
        self.assertTrue(ak_dev_err.auth_failed)
        self.assertFalse(ak_dev_err.already_signed)

        ak_rl_err = await make_ak("操作过于频繁，请稍后再试")
        self.assertTrue(ak_rl_err.rate_limited)
        self.assertFalse(ak_rl_err.already_signed)
        self.assertFalse(ak_rl_err.auth_failed)


class AutoSigninStoreTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.store = AutoSigninStore(Path(self._dir.name) / "auto.sqlite3")

    def tearDown(self):
        self.store.close()
        self._dir.cleanup()

    def test_per_account_auth_failure_pause_is_isolated(self):
        self.store.upsert_subscription(
            "u1",
            enabled=True,
            default_notify_mode=NOTIFY_SUMMARY,
            target_platform="onebot",
            target_self_id="bot1",
            target_user_id="raw1",
            now=100,
        )

        # Multiple failures on the same day count only once for acct-bad.
        self.assertEqual(
            self.store.record_account_auth_failure_day("u1", "acct-bad", "2026-12-25", pause_after_days=3, now=110),
            (1, False),
        )
        self.assertEqual(
            self.store.record_account_auth_failure_day("u1", "acct-bad", "2026-12-25", pause_after_days=3, now=120),
            (1, False),
        )
        # Success on acct-good must NOT reset acct-bad's streak.
        self.store.reset_account_auth_failures("u1", "acct-good", now=130)
        self.assertEqual(
            self.store.record_account_auth_failure_day("u1", "acct-bad", "2026-12-26", pause_after_days=3, now=200),
            (2, False),
        )
        self.assertEqual(
            self.store.record_account_auth_failure_day("u1", "acct-bad", "2026-12-27", pause_after_days=3, now=300),
            (3, True),
        )

        bad_state = self.store.get_account_state("u1", "acct-bad")
        assert bad_state is not None
        self.assertTrue(bad_state.is_paused)
        self.assertIsNone(self.store.get_account_state("u1", "acct-good"))

        # Re-enabling clears per-account pause.
        self.store.upsert_subscription("u1", enabled=True, clear_pause=True, now=400)
        bad_after = self.store.get_account_state("u1", "acct-bad")
        assert bad_after is not None
        self.assertFalse(bad_after.is_paused)

    def test_identity_merge_preserves_subscription_account_states_and_runs(self):
        self.store.upsert_subscription(
            "src", enabled=True, notify_mode=NOTIFY_FAILURE_ONLY, target_user_id="raw_src", now=100
        )
        self.store.record_account_auth_failure_day("src", "acct-a", "2026-12-25", pause_after_days=1, now=100)
        self.store.upsert_run(
            "2026-12-25", "src", "endfield", "1:r1", status=RUN_DONE, attempts=1, now=100
        )
        self.store.merge_user("src", "dst")
        self.assertIsNone(self.store.get_subscription("src"))
        merged = self.store.get_subscription("dst")
        assert merged is not None
        self.assertTrue(merged.enabled)
        self.assertEqual(merged.notify_mode, NOTIFY_FAILURE_ONLY)
        self.assertEqual(len(self.store.list_runs("2026-12-25", "dst")), 1)
        self.assertTrue(self.store.get_account_state("dst", "acct-a").is_paused)


class AutoSigninServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.store = AutoSigninStore(Path(self._dir.name) / "auto.sqlite3")
        self.registry = AttendanceRegistry()
        self.coordinator = SklandCoordinator(exchange_interval_seconds=0.0)
        self.delivered: list[tuple] = []
        self.deliver_statuses: list[str] = []
        self.block_reason: str | None = None

        async def fake_deliver(target, message):
            status = self.deliver_statuses.pop(0) if self.deliver_statuses else SENT
            if status == SENT:
                self.delivered.append((target, message))
            return DeliveryResult(status)

        async def fake_block_reason(account, target):
            return self.block_reason

        self.now = datetime(2026, 12, 25, 3, 0, tzinfo=SHANGHAI_TZ)
        self.settings = AutoSigninSettings(
            enabled=True,
            window_start="00:20",
            window_minutes=120,
            poll_interval_minutes=5,
            batch_limit=15,
            exchange_interval_seconds=0.0,
            max_daily_attempts=3,
            pause_after_auth_failure_days=3,
            default_notify_mode=NOTIFY_SUMMARY,
        )
        self.service = AutoSigninService(
            store=self.store,
            attendance_registry=self.registry,
            coordinator=self.coordinator,
            deliver_fn=fake_deliver,
            block_reason_fn=fake_block_reason,
            sleep_fn=AsyncMock(),
            now_fn=lambda: self.now,
            settings_fn=lambda: self.settings,
        )

    async def asyncTearDown(self):
        await self.service.close()
        self._dir.cleanup()

    def _register_game(
        self,
        game: str,
        roles_by_user: dict[str, list[AutoSigninRole]],
        sign_fn,
        domain: str,
        *,
        render_fn=None,
    ):
        async def _dummy_sign(user_id, *, group):
            return AttendanceResult(text=game)

        self.registry.register(
            AttendanceCapability(
                game=game,
                owner=f"test.{game}",
                module=sys.modules[__name__],
                roles=lambda uid: list(roles_by_user.get(uid, ())),
                sign=_dummy_sign,
                auto_roles=lambda uid: list(roles_by_user.get(uid, ())),
                sign_role=sign_fn,
                render_auto_card=render_fn,
                path_domain=domain,
            )
        )

    async def test_failed_notification_is_retried_on_next_tick_without_resigning(self):
        sign_calls = 0

        async def sign_ef(user_id, role_key):
            nonlocal sign_calls
            sign_calls += 1
            return AutoSigninRoleOutcome(
                "endfield", role_key, "甲", "官服", "10****89", "success", "签到成功", "嵌晶玉 × 100", 5
            )

        self._register_game(
            "endfield",
            {"u1": [AutoSigninRole("endfield", "1:r1", "甲", "官服", "10****89", account_group="fp1")]},
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        self.store.upsert_subscription("u1", enabled=True, target_user_id="qq1")
        # First delivery fails (transient transport error), second succeeds.
        self.deliver_statuses = [FAILED, SENT]

        r1 = await self.service.run_tick()
        self.assertEqual((sign_calls, r1.notifications_sent), (1, 0))
        self.assertEqual(len(self.delivered), 0)

        # Tick at +5 min: still inside 10-minute backoff, no retry yet.
        self.now = self.now + timedelta(minutes=5)
        r_wait = await self.service.run_tick()
        self.assertEqual((sign_calls, r_wait.roles_executed, r_wait.notifications_sent), (1, 0, 0))

        # Tick at +10 min: zero new sign-in calls, notification retried and delivered!
        self.now = self.now + timedelta(minutes=5)
        r2 = await self.service.run_tick()
        self.assertEqual((sign_calls, r2.roles_executed, r2.notifications_sent), (1, 0, 1))
        self.assertEqual(len(self.delivered), 1)
        self.assertIn("嵌晶玉 × 100", self.delivered[0][1])

        # Third tick: already notified, does nothing.
        r3 = await self.service.run_tick()
        self.assertEqual((sign_calls, r3.notifications_sent), (1, 0))
        self.assertEqual(len(self.delivered), 1)

    async def test_card_mode_preserves_rewards_milestones_and_earlier_tick_roles(self):
        from plugins.endfield.attendance import build_auto_card_view

        r2_attempts = 0

        async def sign_ef(user_id, role_key):
            nonlocal r2_attempts
            if role_key == "1:r1":
                return AutoSigninRoleOutcome(
                    "endfield",
                    "1:r1",
                    "先签号",
                    "官服",
                    "10****01",
                    "success",
                    "签到成功",
                    "嵌晶玉 × 100",
                    7,
                    card_data={
                        "message": "签到成功",
                        "rewards": [{"name": "嵌晶玉", "count": 100, "icon_url": "https://img/d.png"}],
                        "monthly_count": 7,
                        "calendar_days": 31,
                        "milestones": [{"day": 7, "count": 200, "icon_url": "https://img/m.png"}],
                    },
                )
            r2_attempts += 1
            if r2_attempts == 1:
                return AutoSigninRoleOutcome(
                    "endfield", "1:r2", "后签号", "B服", "10****02", "failed", "网络抖动", error_kind="network"
                )
            return AutoSigninRoleOutcome(
                "endfield",
                "1:r2",
                "后签号",
                "B服",
                "10****02",
                "success",
                "签到成功",
                "折金票 × 2000",
                3,
                card_data={
                    "message": "签到成功",
                    "rewards": [{"name": "折金票", "count": 2000, "icon_url": "https://img/g.png"}],
                    "monthly_count": 3,
                    "calendar_days": 31,
                    "milestones": [],
                },
            )

        captured_views = []

        async def fake_render(user_id, outcomes):
            view = build_auto_card_view(outcomes, generated_at="2026-12-25 03:20")
            captured_views.append(view)
            return _tiny_png()

        self._register_game(
            "endfield",
            {
                "u1": [
                    AutoSigninRole("endfield", "1:r1", "先签号", "官服", "10****01", account_group="fp1"),
                    AutoSigninRole("endfield", "1:r2", "后签号", "B服", "10****02", account_group="fp2"),
                ]
            },
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
            render_fn=fake_render,
        )
        self.store.upsert_subscription("u1", enabled=True, notify_mode=NOTIFY_CARD, target_user_id="qq1")

        # Tick 1: r1 succeeds, r2 enters retry -> no card sent yet.
        await self.service.run_tick()
        self.assertEqual(len(captured_views), 0)

        # Tick 2 after 11 minutes: r2 succeeds -> card includes BOTH r1 and r2 with full rewards & milestones!
        self.now = self.now + timedelta(minutes=11)
        await self.service.run_tick()
        self.assertEqual(len(captured_views), 1)
        view = captured_views[0]
        self.assertEqual([r.nickname for r in view.roles], ["先签号", "后签号"])
        self.assertEqual(view.roles[0].rewards[0].name, "嵌晶玉")
        self.assertEqual(view.roles[0].rewards[0].count, 100)
        self.assertEqual(view.roles[0].calendar_days, 31)
        self.assertEqual(view.roles[0].milestones[0].day, 7)
        self.assertEqual(view.roles[1].rewards[0].name, "折金票")
        self.assertEqual(len(self.delivered), 1)

    async def test_multi_account_pause_keeps_healthy_account_running_and_notifies_even_while_other_retries(self):
        good_calls = 0
        bad_calls = 0

        async def sign_ef(user_id, role_key):
            nonlocal good_calls, bad_calls
            if role_key == "1:good":
                good_calls += 1
                if good_calls == 1:
                    return AutoSigninRoleOutcome(
                        "endfield", "1:good", "健康号", "官服", "10****11", "failed", "临时抖动", error_kind="network"
                    )
                return AutoSigninRoleOutcome("endfield", "1:good", "健康号", "官服", "10****11", "success")
            bad_calls += 1
            return AutoSigninRoleOutcome(
                "endfield", "1:bad", "失效号", "官服", "10****22", "failed", "凭据失效", error_kind="auth_expired"
            )

        self._register_game(
            "endfield",
            {
                "u1": [
                    AutoSigninRole("endfield", "1:bad", "失效号", "官服", "10****22", account_group="acct-bad"),
                    AutoSigninRole("endfield", "1:good", "健康号", "官服", "10****11", account_group="acct-good"),
                ]
            },
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        self.settings = AutoSigninSettings(
            enabled=True,
            window_start="00:20",
            window_minutes=120,
            exchange_interval_seconds=0.0,
            pause_after_auth_failure_days=1,
            default_notify_mode=NOTIFY_SUMMARY,
        )
        self.store.upsert_subscription("u1", enabled=True, notify_mode=NOTIFY_SUMMARY, target_user_id="qq1")

        # Tick 1: acct-bad pauses immediately while acct-good is still in RUN_RETRY;
        # pause alert must STILL be sent right away!
        await self.service.run_tick()
        self.assertEqual(len(self.delivered), 1)
        self.assertIn("账号暂停提醒", self.delivered[0][1])
        self.assertIn("失效号", self.delivered[0][1])
        self.assertTrue(self.store.get_account_state("u1", "acct-bad").is_paused)

        # Tick 2 after 11 min: acct-good retries and succeeds, daily summary sent.
        self.now = self.now + timedelta(minutes=11)
        await self.service.run_tick()
        self.assertEqual(good_calls, 2)
        self.assertEqual(bad_calls, 1)
        self.assertEqual(len(self.delivered), 2)
        self.assertIn("森空岛自动签到简报", self.delivered[1][1])

        # Next day: acct-good runs normally; acct-bad stays paused and is skipped!
        self.now = datetime(2026, 12, 26, 3, 0, tzinfo=SHANGHAI_TZ)
        await self.service.run_tick()
        self.assertEqual(good_calls, 3)
        self.assertEqual(bad_calls, 1)

    async def test_waf_405_isolates_skport_from_cn_and_api_from_web(self):
        calls: list[str] = []

        async def sign_ef(user_id, role_key):
            calls.append(role_key)
            if role_key == "2:asia":
                self.coordinator.record_domain_failure(SKPORT_DOMAIN_WEB_V1, "获取社区凭据", "405")
                return AutoSigninRoleOutcome(
                    "endfield", role_key, "亚服号", "亚服", "20****11", "failed", "HTTP 405", error_kind="waf_405", retry_after_seconds=900
                )
            return AutoSigninRoleOutcome("endfield", role_key, "国服号", "官服", "10****11", "success")

        self._register_game(
            "endfield",
            {
                "u1": [
                    AutoSigninRole("endfield", "2:asia", "亚服号", "亚服", "20****11", account_group="fp-asia", path_domain=SKPORT_DOMAIN_WEB_V1),
                    AutoSigninRole("endfield", "1:cn", "国服号", "官服", "10****11", account_group="fp-cn", path_domain=SKLAND_DOMAIN_WEB_V1),
                ]
            },
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        self.store.upsert_subscription("u1", enabled=True, target_user_id="qq1")

        report = await self.service.run_tick()
        self.assertEqual(set(calls), {"2:asia", "1:cn"})
        self.assertEqual(report.stopped_domains, (SKPORT_DOMAIN_WEB_V1,))
        cn_run = self.store.get_run("2026-12-25", "u1", "endfield", "1:cn")
        asia_run = self.store.get_run("2026-12-25", "u1", "endfield", "2:asia")
        assert cn_run is not None and asia_run is not None
        self.assertEqual(cn_run.status, RUN_DONE)
        self.assertEqual((asia_run.status, asia_run.attempts), (RUN_RETRY, 0))

    async def test_command_blocks_passive_bot_and_shows_accurate_past_slot_hint(self):
        self.assertEqual(parse_notify_mode("简报"), NOTIFY_SUMMARY)
        self.assertEqual(parse_notify_mode("仅失败"), NOTIFY_FAILURE_ONLY)
        self.assertEqual(parse_notify_mode("卡片"), NOTIFY_CARD)
        self.assertEqual(parse_notify_mode("静默"), NOTIFY_SILENT)
        self.assertIsNone(parse_notify_mode("img"))
        self.assertIsNone(parse_notify_mode("mute"))

        async def sign_ef(user_id, role_key):
            return AutoSigninRoleOutcome("endfield", role_key, "A", "官服", "10****11", "success")

        self._register_game(
            "endfield",
            {"u_cmd": [AutoSigninRole("endfield", "1:r1", "A", "官服", "10****11", account_group="fp1")]},
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )

        sent_texts: list[str] = []
        session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot1"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )

        # 1. Passive bot (proactive=False): allows enabling without storing forced silent;
        #    switching to non-silent notify mode is blocked, explicit silent mode is accepted.
        self.block_reason = "当前机器人不支持主动推送，无法开启私聊自动推送。"
        await self.service.handle_command(session, "u_cmd", "开启", raw_user_id="qq_cmd", command_prefix="/ef")
        sub = self.store.get_subscription("u_cmd")
        assert sub is not None
        self.assertTrue(sub.enabled)
        self.assertEqual(sub.notify_mode, NOTIFY_SUMMARY)
        self.assertEqual(sub.target_user_id, "")
        self.assertIn("已开启森空岛自动签到", sent_texts[-1])
        self.assertIn("收不到简报", sent_texts[-1])
        self.assertIn("/ef 自动签到 状态", sent_texts[-1])

        await self.service.handle_command(session, "u_cmd", "通知 简报", raw_user_id="qq_cmd", command_prefix="/ef")
        self.assertIn("不支持主动推送", sent_texts[-1])

        await self.service.handle_command(session, "u_cmd", "通知 静默", raw_user_id="qq_cmd", command_prefix="/ef")
        self.assertIn("静默", sent_texts[-1])
        self.assertEqual(self.store.get_subscription("u_cmd").notify_mode, NOTIFY_SILENT)

        # Reset subscription for proactive bot checks below.
        await self.service.handle_command(session, "u_cmd", "关闭", raw_user_id="qq_cmd", command_prefix="/ef")

        # 2. Proactive bot at 18:00 (past today's 00:20-02:20 slot): prompt must NOT claim past time!
        self.block_reason = None
        self.now = datetime(2026, 12, 25, 18, 0, tzinfo=SHANGHAI_TZ)
        slot = scheduled_slot_datetime("u_cmd", "2026-12-25", "00:20", 120)
        self.assertTrue(is_user_due("u_cmd", self.now, "00:20", 120))
        self.assertFalse(is_user_due("u_cmd", slot - timedelta(minutes=1), "00:20", 120))

        await self.service.handle_command(session, "u_cmd", "开启", raw_user_id="qq_cmd", command_prefix="/ef")
        self.assertIn("今日计划窗口已过，将在约 5 分钟内自动执行", sent_texts[-1])
        self.assertIn("明日计划时间", sent_texts[-1])
        self.assertNotIn("「", sent_texts[-1])

        await self.service.handle_command(session, "u_cmd", "通知 仅失败", raw_user_id="qq_cmd", command_prefix="/ak")
        self.assertEqual(self.store.get_subscription("u_cmd").notify_mode, NOTIFY_FAILURE_ONLY)

        await self.service.handle_command(session, "u_cmd", "关闭", raw_user_id="qq_cmd", command_prefix="/ak")
        self.assertFalse(self.store.get_subscription("u_cmd").enabled)

    async def test_manual_signin_sync_skips_auto_run_and_status_stats_work(self):
        from plugins.status import presentation as status_presentation
        from plugins.status.collect import StatusSnapshot
        from otae_bot.command_usage.store import TodaySummary

        called = 0

        async def sign_ef(user_id, role_key):
            nonlocal called
            called += 1
            return AutoSigninRoleOutcome("endfield", role_key, "A", "官服", "10****11", "success")

        self._register_game(
            "endfield",
            {"u1": [AutoSigninRole("endfield", "1:r1", "A", "官服", "10****11", account_group="fp1")]},
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        self.store.upsert_subscription("u1", enabled=True, target_user_id="qq1")
        role_obj = SimpleNamespace(server_id="1", role_id="r1", credential_id=1, masked_uid="10****11")
        view_obj = SimpleNamespace(
            roles=[
                SimpleNamespace(
                    nickname="A",
                    uid="10****11",
                    server_name="官服",
                    status="success",
                    message="签到成功",
                    rewards=[],
                    monthly_count=5,
                    calendar_days=31,
                    milestones=[],
                )
            ]
        )
        await self.service.record_manual_card_view(
            "u1",
            "endfield",
            [role_obj],
            view_obj,
            role_key_fn=lambda r: f"{r.server_id}:{r.role_id}",
            fingerprints={1: "fp1"},
        )

        report = await self.service.run_tick()
        self.assertEqual((called, report.processed_users, report.notifications_sent), (0, 0, 0))
        self.assertEqual(self.delivered, [])

        stats = self.service.daily_stats()
        self.assertEqual((stats["active_subscriptions"], stats["today_ok"]), (1, 1))
        snap = StatusSnapshot(
            now=self.now,
            version="v2.3.0",
            started_at=self.now,
            accounts=[],
            render=SimpleNamespace(active=0, waiting=0, concurrency=2, alive=False),
            render_server=SimpleNamespace(enabled=False, url="", reachable=False, inflight=0, pending=0, completed=0, failed=0),
            render_timing=SimpleNamespace(count=0, median_ms=0.0, p95_ms=0.0),
            loop_lag=SimpleNamespace(max_ms=0.0, over_threshold=0),
            meters=[],
            plugins=[],
            today=TodaySummary(total=0, failures=0, hours=[0] * 24, top=[]),
            auto_signin=stats,
        )
        lines = status_presentation.format_text(snap, detail=True)
        self.assertTrue(any("森空岛自动签到" in line and "今日成功 1" in line for line in lines))



    async def test_notification_retry_is_capped_with_backoff_and_card_rendered_once(self):
        """Regression for #104-1: persistent delivery failure stops after 3 attempts & never re-renders."""
        sign_calls = 0
        render_calls = 0
        deliver_attempts: list[datetime] = []

        async def sign_ef(user_id, role_key):
            nonlocal sign_calls
            sign_calls += 1
            return AutoSigninRoleOutcome(
                "endfield",
                role_key,
                "甲",
                "官服",
                "10****89",
                "success",
                "签到成功",
                "嵌晶玉 × 100",
                5,
                card_data={
                    "message": "签到成功",
                    "rewards": [{"name": "嵌晶玉", "count": 100, "icon_url": ""}],
                    "monthly_count": 5,
                    "calendar_days": 31,
                    "milestones": [],
                },
            )

        async def fake_render(user_id, outcomes):
            nonlocal render_calls
            render_calls += 1
            return _tiny_png()

        async def always_fail_deliver(target, message):
            deliver_attempts.append(self.now)
            return DeliveryResult(status=FAILED)

        self.service._deliver = always_fail_deliver
        self._register_game(
            "endfield",
            {"u1": [AutoSigninRole("endfield", "1:r1", "甲", "官服", "10****89", account_group="fp1")]},
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
            render_fn=fake_render,
        )
        self.store.upsert_subscription("u1", enabled=True, notify_mode=NOTIFY_CARD, target_user_id="qq1")

        # Simulate every 5-minute tick from 03:00 to 23:55 (252 ticks).
        start = datetime(2026, 12, 25, 3, 0, tzinfo=SHANGHAI_TZ)
        for step in range(252):
            self.now = start + timedelta(minutes=5 * step)
            await self.service.run_tick()

        self.assertEqual(sign_calls, 1)
        self.assertEqual(render_calls, 1)
        self.assertEqual(len(deliver_attempts), 3)
        self.assertEqual(
            [dt.strftime("%H:%M") for dt in deliver_attempts],
            ["03:00", "03:10", "03:40"],
        )
        rec = self.store.get_notification("2026-12-25", "u1", "daily")
        assert rec is not None
        self.assertEqual((rec.status, rec.attempts), ("failed", 3))

    async def test_same_day_rebind_and_reenable_clears_auth_failure_and_signs_next_tick(self):
        """Regression for #104-2: rebinding or re-enabling after auth failure actually executes next tick."""
        expired = True
        sign_calls = 0
        roles_map = {
            "u1": [AutoSigninRole("endfield", "1:r1", "甲", "官服", "10****11", account_group="fp-old")]
        }

        async def sign_ef(user_id, role_key):
            nonlocal sign_calls
            sign_calls += 1
            if expired:
                return AutoSigninRoleOutcome(
                    "endfield", role_key, "甲", "官服", "10****11", "failed", "登录凭据已失效", error_kind="auth_expired"
                )
            return AutoSigninRoleOutcome(
                "endfield", role_key, "甲", "官服", "10****11", "success", "签到成功", "嵌晶玉 × 100", 8
            )

        self._register_game("endfield", roles_map, sign_ef, SKLAND_DOMAIN_WEB_V1)
        self.store.upsert_subscription("u1", enabled=True, target_user_id="qq1")

        # Tick 1 at 03:00: fails with auth_expired (RUN_AUTH_FAILED).
        await self.service.run_tick()
        self.assertEqual(sign_calls, 1)
        self.assertEqual(self.store.get_run("2026-12-25", "u1", "endfield", "1:r1").status, RUN_AUTH_FAILED)

        # User rebinds with new token and sends "开启" at 18:00.
        expired = False
        roles_map["u1"] = [AutoSigninRole("endfield", "1:r1", "甲", "官服", "10****11", account_group="fp-new")]
        sent_texts: list[str] = []
        session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot1"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )
        self.now = datetime(2026, 12, 25, 18, 0, tzinfo=SHANGHAI_TZ)
        await self.service.handle_command(session, "u1", "开启", raw_user_id="qq1", command_prefix="/ef")
        self.assertIn("将在约 5 分钟内自动执行", sent_texts[-1])

        # Next tick at 18:05 MUST sign immediately and deliver updated digest.
        self.now = datetime(2026, 12, 25, 18, 5, tzinfo=SHANGHAI_TZ)
        report = await self.service.run_tick()
        self.assertEqual((sign_calls, report.roles_executed, report.roles_succeeded), (2, 1, 1))
        self.assertEqual(self.store.get_run("2026-12-25", "u1", "endfield", "1:r1").status, RUN_DONE)
        self.assertEqual(report.notifications_sent, 1)

    async def test_rebind_auto_resumes_paused_account_without_extra_enable_step(self):
        """Regression for #104-3: rebinding a paused account auto-clears pause in 状态 and /status."""
        expired_groups = {"fp-bad-1", "fp-bad-2"}
        sign_calls: list[str] = []
        roles_map = {
            "u1": [
                AutoSigninRole("endfield", "1:r1", "大号", "官服", "10****01", account_group="fp-bad-1"),
                AutoSigninRole("endfield", "1:r2", "小号", "官服", "10****02", account_group="fp-bad-2"),
            ]
        }

        async def sign_ef(user_id, role_key):
            role = next(r for r in roles_map["u1"] if r.role_key == role_key)
            sign_calls.append(f"{role_key}@{role.account_group}")
            if role.account_group in expired_groups:
                return AutoSigninRoleOutcome(
                    "endfield", role_key, role.nickname, "官服", role.masked_uid, "failed", "凭据失效", error_kind="auth_expired"
                )
            return AutoSigninRoleOutcome(
                "endfield", role_key, role.nickname, "官服", role.masked_uid, "success", "签到成功", "嵌晶玉 × 50", 4
            )

        self._register_game("endfield", roles_map, sign_ef, SKLAND_DOMAIN_WEB_V1)
        self.settings = AutoSigninSettings(
            enabled=True,
            window_start="00:20",
            window_minutes=120,
            exchange_interval_seconds=0.0,
            pause_after_auth_failure_days=1,
            default_notify_mode=NOTIFY_SUMMARY,
        )
        self.store.upsert_subscription("u1", enabled=True, target_user_id="qq1")

        # Tick 1: both accounts pause.
        await self.service.run_tick()
        self.assertEqual(self.service.daily_stats()["paused_accounts"], 2)

        # User rebinds ONLY account 1 (fp-bad-1 -> fp-new-1) without sending "开启"!
        roles_map["u1"][0] = AutoSigninRole("endfield", "1:r1", "大号", "官服", "10****01", account_group="fp-new-1")
        await self.service.on_account_rebound("u1", "endfield", role_keys=("1:r1",))

        # Account 1 pause cleared immediately, account 2 remains paused.
        self.assertEqual(self.service.daily_stats()["paused_accounts"], 1)

        # Next tick automatically signs rebound account 1 while skipping still-paused account 2.
        self.now = self.now + timedelta(minutes=5)
        report = await self.service.run_tick()
        self.assertEqual(report.roles_succeeded, 1)
        self.assertIn("1:r1@fp-new-1", sign_calls)

        # Now user rebinds account 2 too (without even calling on_account_rebound, testing self-heal in tick & 状态).
        roles_map["u1"][1] = AutoSigninRole("endfield", "1:r2", "小号", "官服", "10****02", account_group="fp-new-2")
        self.now = self.now + timedelta(minutes=5)
        report2 = await self.service.run_tick()
        self.assertEqual(report2.roles_succeeded, 1)
        self.assertIn("1:r2@fp-new-2", sign_calls)

        # Both /status stats and "状态" command must show healthy (0 paused, 0 failed)!
        stats = self.service.daily_stats()
        self.assertEqual((stats["paused_accounts"], stats["today_failed"], stats["today_ok"]), (0, 0, 2))

        sent_texts: list[str] = []
        session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot1"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )
        await self.service.handle_command(session, "u1", "状态", raw_user_id="qq1", command_prefix="/ef")
        self.assertIn("森空岛自动签到：已开启", sent_texts[-1])
        self.assertNotIn("暂停", sent_texts[-1])
        self.assertNotIn("自动签到 开启", sent_texts[-1])

    async def test_passive_bot_silent_subscription_still_executes_signin(self):
        """Regression for #104-4: passive bot enabled in silent mode runs signin without pushing."""
        sign_calls = 0

        async def sign_ef(user_id, role_key):
            nonlocal sign_calls
            sign_calls += 1
            return AutoSigninRoleOutcome("endfield", role_key, "甲", "官服", "10****11", "success")

        self._register_game(
            "endfield",
            {"u_passive": [AutoSigninRole("endfield", "1:r1", "甲", "官服", "10****11", account_group="fp1")]},
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        self.block_reason = "当前机器人不支持主动推送，无法开启私聊自动推送。"
        sent_texts: list[str] = []
        session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot-passive"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )
        await self.service.handle_command(session, "u_passive", "开启", raw_user_id="qq_p", command_prefix="/ak")
        self.assertIn("收不到简报", sent_texts[-1])
        self.assertIn("/ak 自动签到 状态", sent_texts[-1])

        report = await self.service.run_tick()
        self.assertEqual((sign_calls, report.roles_succeeded, report.notifications_sent), (1, 1, 0))
        self.assertEqual(self.delivered, [])

        await self.service.handle_command(session, "u_passive", "状态", raw_user_id="qq_p", command_prefix="/ak")
        self.assertIn("签到成功", sent_texts[-1])


    async def test_passive_bot_enable_preserves_existing_proactive_digest_settings(self):
        """Regression for #111-1a: enabling again on a passive bot must not overwrite working push settings."""
        async def sign_ef(user_id, role_key):
            return AutoSigninRoleOutcome("endfield", role_key, "甲", "官服", "10****11", "success")

        self._register_game(
            "endfield",
            {"u_keep": [AutoSigninRole("endfield", "1:r1", "甲", "官服", "10****11", account_group="fp1")]},
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        sent_texts: list[str] = []
        proactive_session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot-ok"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )
        passive_session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot-passive"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )

        # Enable first on a proactive bot (default summary digest).
        self.block_reason = None
        await self.service.handle_command(proactive_session, "u_keep", "开启", raw_user_id="qq1", command_prefix="/ef")
        sub1 = self.store.get_subscription("u_keep")
        assert sub1 is not None
        self.assertEqual((sub1.notify_mode, sub1.target_self_id, sub1.target_user_id), (NOTIFY_SUMMARY, "bot-ok", "qq1"))

        # User sends "开启" again on a passive bot -> MUST preserve summary mode and bot-ok target!
        self.block_reason = "当前机器人不支持主动推送，无法开启私聊自动推送。"
        await self.service.handle_command(passive_session, "u_keep", "开启", raw_user_id="qq1", command_prefix="/ef")
        self.assertIn("已保留", sent_texts[-1])
        sub2 = self.store.get_subscription("u_keep")
        assert sub2 is not None
        self.assertEqual((sub2.notify_mode, sub2.target_self_id, sub2.target_user_id), (NOTIFY_SUMMARY, "bot-ok", "qq1"))

        # Next tick still delivers the daily digest through bot-ok.
        report = await self.service.run_tick()
        self.assertEqual(report.notifications_sent, 1)
        self.assertEqual(len(self.delivered), 1)
        self.assertEqual(self.delivered[0][0].self_id, "bot-ok")
        self.assertIn("森空岛自动签到简报", self.delivered[0][1])

    async def test_passive_then_proactive_enable_gets_default_summary_unless_user_chose_silent(self):
        """Regression for #111-1b: passive -> proactive enables default summary; explicit silent stays silent."""
        async def sign_ef(user_id, role_key):
            return AutoSigninRoleOutcome("endfield", role_key, "甲", "官服", "10****11", "success")

        self._register_game(
            "endfield",
            {
                "u_auto": [AutoSigninRole("endfield", "1:r1", "甲", "官服", "10****11", account_group="fp1")],
                "u_mute": [AutoSigninRole("endfield", "1:r2", "乙", "官服", "10****22", account_group="fp2")],
            },
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        sent_texts: list[str] = []
        passive_session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot-passive"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )
        proactive_session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot-ok"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )

        # Day 1: both users enable on passive bot; u_mute ALSO explicitly selects "通知 静默".
        self.block_reason = "当前机器人不支持主动推送，无法开启私聊自动推送。"
        await self.service.handle_command(passive_session, "u_auto", "开启", raw_user_id="qq_a", command_prefix="/ef")
        await self.service.handle_command(passive_session, "u_mute", "开启", raw_user_id="qq_m", command_prefix="/ef")
        await self.service.handle_command(passive_session, "u_mute", "通知 静默", raw_user_id="qq_m", command_prefix="/ef")

        report1 = await self.service.run_tick()
        self.assertEqual((report1.roles_succeeded, report1.notifications_sent), (2, 0))
        self.assertEqual(self.delivered, [])

        # Day 2: both users send "开启" on a proactive bot.
        self.now = datetime(2026, 12, 26, 3, 0, tzinfo=SHANGHAI_TZ)
        self.block_reason = None
        await self.service.handle_command(proactive_session, "u_auto", "开启", raw_user_id="qq_a", command_prefix="/ef")
        self.assertIn("每日私聊文字简报", sent_texts[-1])
        await self.service.handle_command(proactive_session, "u_mute", "开启", raw_user_id="qq_m", command_prefix="/ef")
        self.assertIn("静默", sent_texts[-1])

        report2 = await self.service.run_tick()
        self.assertEqual((report2.roles_succeeded, report2.notifications_sent), (2, 1))
        self.assertEqual(len(self.delivered), 1)
        self.assertEqual(self.delivered[0][0].user_id, "qq_a")
        self.assertIn("森空岛自动签到简报", self.delivered[0][1])

    async def test_pause_notice_and_status_list_affected_game_bind_commands(self):
        """Regression for #111 wording: shared expired account across both games lists both bind commands."""
        async def fail_ef(user_id, role_key):
            return AutoSigninRoleOutcome(
                "endfield", role_key, "终末地号", "官服", "10****01", "failed", "凭据失效", error_kind="auth_expired"
            )

        async def fail_ak(user_id, role_key):
            return AutoSigninRoleOutcome(
                "arknights", role_key, "方舟号", "官服", "20****02", "failed", "凭据失效", error_kind="auth_expired"
            )

        self._register_game(
            "endfield",
            {"u_both": [AutoSigninRole("endfield", "1:r1", "终末地号", "官服", "10****01", account_group="fp-shared")]},
            fail_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        self._register_game(
            "arknights",
            {"u_both": [AutoSigninRole("arknights", "1:ak1", "方舟号", "官服", "20****02", account_group="fp-shared")]},
            fail_ak,
            SKLAND_DOMAIN_API_V1,
        )
        self.settings = AutoSigninSettings(
            enabled=True,
            window_start="00:20",
            window_minutes=120,
            exchange_interval_seconds=0.0,
            pause_after_auth_failure_days=1,
            default_notify_mode=NOTIFY_SUMMARY,
        )
        self.store.upsert_subscription("u_both", enabled=True, target_user_id="qq_both")

        await self.service.run_tick()
        pause_msgs = [m for _, m in self.delivered if "账号暂停提醒" in str(m)]
        self.assertEqual(len(pause_msgs), 1)
        self.assertIn("/ef 绑定", pause_msgs[0])
        self.assertIn("/ak 绑定", pause_msgs[0])

        sent_texts: list[str] = []
        session = SimpleNamespace(
            account=SimpleNamespace(platform="qq", self_id="bot1"),
            send=AsyncMock(side_effect=lambda msg: sent_texts.append(msg.extract_plain_text() if hasattr(msg, 'extract_plain_text') else str(msg))),
        )
        await self.service.handle_command(session, "u_both", "状态", raw_user_id="qq_both", command_prefix="/ef")
        self.assertIn("/ef 绑定", sent_texts[-1])
        self.assertIn("/ak 绑定", sent_texts[-1])


    async def test_top_level_command_dispatch_routes_auto_attendance_for_both_games(self):
        """Regression from live test: /ef 自动签到 and /ak 自动签到 must reach handle_auto_signin_command."""
        from unittest.mock import patch

        from plugins.arknights import commands as ak_commands, handlers as ak_handlers
        from plugins.endfield import handlers as ef_handlers
        from plugins.endfield.catalog import commands as ef_commands

        ef_calls: list[tuple[str, str, str]] = []
        ak_calls: list[tuple[str, str, str]] = []

        async def fake_ef_cmd(session, user_id, raw_args, *, raw_user_id, command_prefix="/ef"):
            ef_calls.append((user_id, raw_args, command_prefix))

        async def fake_ak_cmd(session, user_id, raw_args, *, raw_user_id, command_prefix="/ak"):
            ak_calls.append((user_id, raw_args, command_prefix))

        fake_event = SimpleNamespace(user=SimpleNamespace(id="2461673400"), channel=SimpleNamespace(id="private:2461673400", type=1))
        fake_session = SimpleNamespace(
            event=fake_event,
            account=SimpleNamespace(platform="qq-client", self_id="3525876051"),
            send=AsyncMock(),
        )

        with (
            patch.object(ef_handlers, "handle_auto_signin_command", side_effect=fake_ef_cmd),
            patch.object(ef_handlers, "is_group", return_value=False),
            patch.object(ef_handlers, "event_user_id", return_value="2461673400"),
            patch.object(ef_handlers, "resolve_user_id", AsyncMock(return_value="2461673400")),
        ):
            await ef_handlers._handle_command(
                fake_session, fake_event, ef_commands.parse_command("自动签到 开启"), bot=fake_session.account
            )

        with (
            patch.object(ak_handlers, "handle_auto_signin_command", side_effect=fake_ak_cmd),
            patch.object(ak_handlers, "is_group", return_value=False),
            patch.object(ak_handlers, "event_user_id", return_value="2461673400"),
            patch.object(ak_handlers, "resolve_user_id", AsyncMock(return_value="2461673400")),
        ):
            await ak_handlers._dispatch(fake_session, ak_commands.parse_command("自动签到 状态"))

        self.assertEqual(ef_calls, [("2461673400", "开启", "/ef")])
        self.assertEqual(ak_calls, [("2461673400", "状态", "/ak")])


    async def test_text_replies_and_digests_preserve_angle_brackets_through_satori_parser(self):
        """Regression from live test: bare str with <...> gets stripped by Satori XML parser."""
        from arclet.entari import MessageChain
        from satori.parser import parse as parse_satori

        async def sign_ef(user_id, role_key):
            return AutoSigninRoleOutcome(
                "endfield", role_key, "<测试号>", "官服", "10****11", "success", "签到成功", "折金票 × 2000", 3
            )

        self._register_game(
            "endfield",
            {"u_xml": [AutoSigninRole("endfield", "1:r1", "<测试号>", "官服", "10****11", account_group="fp1")]},
            sign_ef,
            SKLAND_DOMAIN_WEB_V1,
        )
        raw_sent: list[object] = []
        session = SimpleNamespace(
            account=SimpleNamespace(platform="qq-client", self_id="bot1"),
            send=AsyncMock(side_effect=lambda msg: raw_sent.append(msg)),
        )
        await self.service.handle_command(session, "u_xml", "开启", raw_user_id="qq_xml", command_prefix="/ef")
        await self.service.handle_command(session, "u_xml", "通知", raw_user_id="qq_xml", command_prefix="/ef")
        await self.service.run_tick()

        for msg in raw_sent:
            self.assertIsInstance(msg, MessageChain)
        open_parsed = "".join(el.attrs.get("text", "") for el in parse_satori(str(raw_sent[0])) if el.type == "text")
        usage_parsed = "".join(el.attrs.get("text", "") for el in parse_satori(str(raw_sent[1])) if el.type == "text")
        self.assertIn("<简报|仅失败|卡片|静默>", open_parsed)
        self.assertIn("<简报|仅失败|卡片|静默>", usage_parsed)

        self.assertEqual(len(self.delivered), 1)
        digest_msg = self.delivered[0][1]
        self.assertIsInstance(digest_msg, MessageChain)
        digest_parsed = "".join(el.attrs.get("text", "") for el in parse_satori(str(digest_msg)) if el.type == "text")
        self.assertIn("<测试号>", digest_parsed)

if __name__ == "__main__":
    unittest.main()
