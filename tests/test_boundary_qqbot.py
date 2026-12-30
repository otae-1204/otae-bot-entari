"""QQ official bot WebSocket boundary adapter tests (recorded-shape payloads; no network)."""

from __future__ import annotations

import asyncio
import base64
import unittest
from contextlib import asynccontextmanager
from dataclasses import asdict, make_dataclass
from datetime import datetime
from hashlib import md5, sha1
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from arclet.entari.config import BasicConfModel, config_model_validate
from launart import Launart
from satori import Api, At, Author, Channel, ChannelType, Event, EventType, File, Guild, Image, Member, Quote, Text, User
from satori.adapters.qq.events import event_handlers
from satori.adapters.qq.utils import Opcode, Payload
from satori.adapters.qq.websocket import ReconnectPolicy
from satori.exception import ActionFailed, NotFoundException
from satori.model import MessageObject
from satori.parser import parse
from satori.server.model import Request

from otae_bot.boundary import ONEBOT11_ADAPTER, QQBOT_ADAPTER, server_plugin_config
from otae_bot.boundary.qqbot import (
    BOUNDARY_QQ_FEATURES,
    QQBotBoundaryAdapter,
    QQBotBoundaryConfig,
)
from tests.support.clock import FakeClock

APP_ID = "1906699841"
BOT_ID = "13026414302665430763"
GROUP_ID = "3C70128DC05FDCD1905CBA5F2F1DA41D"
USER_ID = "9801BC62AF7AC09F93F147D5D3C6D37C"
TINY_PNG = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
    b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
).decode()


class FakeServer:
    def __init__(self):
        self.events = []

    async def post(self, event):
        self.events.append(event)


def make_adapter(**config_kwargs) -> tuple[QQBotBoundaryAdapter, list[tuple[str, str, dict]]]:
    cfg = QQBotBoundaryConfig(app_id=APP_ID, secret="test-secret", **config_kwargs)
    adapter = QQBotBoundaryAdapter(cfg)
    adapter.server = FakeServer()  # type: ignore[assignment]
    calls: list[tuple[str, str, dict]] = []

    async def fake_call_api(method: str, action: str, params: dict | None = None):
        payload = dict(params or {})
        calls.append((method, action, payload))
        if action.endswith("/files"):
            return {"file_info": "FILE_INFO_OK", "file_uuid": "uuid-1"}
        seq = payload.get("msg_seq", 0)
        return {
            "id": f"ROBOT1.0_sent_{len(calls)}_{seq}",
            "timestamp": "2026-12-13T23:55:58+08:00",
            "ext_info": {"ref_idx": f"REFIDX_sent_{len(calls)}_{seq}"},
        }

    adapter.call_api = fake_call_api  # type: ignore[method-assign]
    return adapter, calls


def send_request(content: str, *, channel_id: str = GROUP_ID, referrer: dict | None = None) -> Request:
    params = {"channel_id": channel_id, "content": content}
    if referrer is not None:
        params["referrer"] = referrer
    return Request(None, Api.MESSAGE_CREATE.value, params, platform="qq", self_id=BOT_ID)  # type: ignore[arg-type]


def group_event(adapter, msg_id, *elements):
    user = User(USER_ID)
    channel = Channel(GROUP_ID, ChannelType.TEXT)
    guild = Guild(GROUP_ID)
    member = Member(user=user)
    timestamp = datetime.now()
    referrer = {"msg_id": msg_id}
    message = MessageObject.from_elements(msg_id, list(elements), channel, guild, member, user, timestamp, referrer=referrer)
    return Event(EventType.MESSAGE_CREATED, timestamp, adapter._qq_login, channel=channel, guild=guild,
                 member=member, user=user, message=message, referrer=referrer)


def record_token(adapter, msg_id, *, private=False):
    event = group_event(adapter, msg_id, Text("Message"))
    if private:
        event.channel = Channel(f"private:{USER_ID}", ChannelType.DIRECT)
        event.guild = None
    kind = "C2C_MESSAGE_CREATE" if private else "GROUP_MESSAGE_CREATE"
    adapter.record_inbound_event(event, Payload(op=0, t=kind, d={"id": msg_id}))


class ConfigWiringTests(unittest.TestCase):
    def test_server_plugin_config_keeps_qqbot_free_of_onebot_access_token(self):
        cfg = server_plugin_config(
            {
                "adapters": [
                    {"endpoint": "ws://127.0.0.1:3001", "access_token": ""},
                    {"$path": QQBOT_ADAPTER, "app_id": APP_ID, "secret": "sec"},
                    {"app_id": "222", "secret": "sec2"},
                ]
            }
        )
        onebot, qq_explicit, qq_inferred = cfg["adapters"]
        self.assertEqual(onebot["$path"], ONEBOT11_ADAPTER)
        self.assertIsNone(onebot["access_token"])
        self.assertEqual(qq_explicit["$path"], QQBOT_ADAPTER)
        self.assertNotIn("access_token", qq_explicit)
        self.assertEqual(qq_inferred["$path"], QQBOT_ADAPTER)
        self.assertNotIn("access_token", qq_inferred)

    def test_entari_plugin_server_config_model_validation_accepts_qqbot_entry(self):
        dcls = make_dataclass("AdapterConfig", [], bases=(QQBotBoundaryConfig, BasicConfModel))
        instance = config_model_validate(dcls, {"$path": QQBOT_ADAPTER, "app_id": APP_ID, "secret": "sec"})
        adapter = QQBotBoundaryAdapter(instance)
        self.assertTrue(adapter.intent.c2c_group_at_messages)
        self.assertFalse(adapter.config.allow_markdown)
        self.assertFalse(adapter.config.enable_guild_login)


class GatewayWaitTests(unittest.IsolatedAsyncioTestCase):
    async def _check_wait(self, *, offline: bool, shutdown: bool):
        clock = FakeClock(self)
        manager = Launart()
        manager.status.stage = "blocking"
        adapter, _ = make_adapter()
        manager.add_component(adapter)
        session = Mock()
        waiting = asyncio.Event()
        attempts = []
        # Refuse connections until the upstream adapter exhausts its retries.
        failures = ReconnectPolicy().max_attempts + 1 if offline else 0

        async def pending_login():
            waiting.set()
            await asyncio.Future()

        @asynccontextmanager
        async def connect(url, **kwargs):
            attempts.append(clock.now)
            if len(attempts) <= failures:
                if len(attempts) == failures:
                    waiting.set()
                raise ConnectionRefusedError("offline")
            socket = AsyncMock()
            socket.receive_json.return_value = {"op": Opcode.HELLO, "d": {"heartbeat_interval": 5000}}
            yield socket

        adapter.get_access_token = pending_login
        session.ws_connect = connect
        daemon = asyncio.create_task(adapter.connection_daemon(manager, session, "ws://offline", (0, 1)))
        try:
            # Advance the same clock through setup so a failed handshake cannot hang this test.
            setup_limit = clock.now + 1200
            while not waiting.is_set() and not daemon.done() and clock.now < setup_limit:
                await clock.advance(1)
            self.assertTrue(waiting.is_set(), "gateway did not reach the expected wait")
            start = attempts[-1]
            if shutdown:
                manager.status.exiting = True
            delay = 300 if offline else 90
            deadline = start + (1 if shutdown else delay + 15)
            while not daemon.done() and attempts[-1] == start and clock.now < deadline:
                await clock.advance(0.01 if shutdown else 1)
            if shutdown:
                self.assertTrue(daemon.done(), "gateway did not stop on shutdown")
                await daemon
                self.assertLess(clock.now - start, 1)
            else:
                self.assertGreaterEqual(attempts[-1] - start, delay)
                self.assertLess(attempts[-1], deadline)
        finally:
            daemon.cancel()
            await asyncio.gather(daemon, return_exceptions=True)

    async def test_shutdown_interrupts_login(self):
        await self._check_wait(offline=False, shutdown=True)

    async def test_shutdown_interrupts_restart_delay(self):
        await self._check_wait(offline=True, shutdown=True)

    async def test_login_timeout_reconnects(self):
        await self._check_wait(offline=False, shutdown=False)

    async def test_gateway_restarts_after_cooldown(self):
        await self._check_wait(offline=True, shutdown=False)


class LoginFeatureTests(unittest.IsolatedAsyncioTestCase):
    async def test_refresh_login_omits_upload_create_and_qqguild_by_default(self):
        adapter, _ = make_adapter()
        login, _ = await adapter.refresh_login({"id": BOT_ID, "username": "otae", "avatar": ""})
        self.assertEqual(len(adapter.logins), 1)
        self.assertEqual(login.platform, "qq")
        self.assertEqual(tuple(login.features), BOUNDARY_QQ_FEATURES)
        self.assertNotIn("upload.create", login.features)
        self.assertTrue(adapter.ensure("qq", BOT_ID))
        self.assertFalse(adapter.ensure("qqguild", BOT_ID))
        self.assertEqual([ev.type for ev in adapter.server.events], [EventType.LOGIN_ADDED])


class OutboundMessageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.adapter, self.calls = make_adapter(max_replies_per_message=2)
        await self.adapter.refresh_login({"id": BOT_ID, "username": "otae", "avatar": ""})

    async def test_send_failure_raises_instead_of_returning_empty_list(self):
        record_token(self.adapter, "m1")
        self.adapter.call_api = AsyncMock(side_effect=ActionFailed("40054010 url rejected"))  # type: ignore[method-assign]
        with self.assertRaises(ActionFailed):
            await self.adapter._message_create(send_request("https://mcmod.cn/class/123"))

    async def test_media_upload_failure_raises_instead_of_dropping_image(self):
        record_token(self.adapter, "m1")
        async def fail_upload(method, action, params=None):
            if action.endswith("/files"):
                raise ActionFailed("upload failed")
            return {"id": "ROBOT1.0_x"}

        self.adapter.call_api = fail_upload  # type: ignore[method-assign]
        with patch("satori.adapters.qq.message.logger") as logs:
            with self.assertRaisesRegex(ActionFailed, "upload failed"):
                await self.adapter._message_create(send_request(f'<img src="data:image/png;base64,{TINY_PNG}"/>'))
        logs.error.assert_not_called()

    async def test_image_only_send_uploads_base64_and_omits_blank_content(self):
        record_token(self.adapter, "m1")
        results = await self.adapter._message_create(
            send_request(f'<img src="data:image/png;base64,{TINY_PNG}"/>', referrer={"msg_id": "m1", "msg_seq": -1})
        )
        self.assertEqual(len(results), 1)
        (_, up_action, up_body), (_, msg_action, msg_body) = self.calls
        self.assertEqual(up_action, f"v2/groups/{GROUP_ID}/files")
        self.assertEqual(up_body["file_type"], 1)
        self.assertEqual(up_body["file_name"], "image.png")
        self.assertEqual(up_body["file_data"], TINY_PNG)
        self.assertEqual(msg_action, f"v2/groups/{GROUP_ID}/messages")
        self.assertEqual(msg_body["msg_type"], 7)
        self.assertNotIn("content", msg_body)
        self.assertEqual(msg_body["media"], {"file_info": "FILE_INFO_OK"})

    async def test_image_with_trailing_note_uses_one_passive_reply_in_groups_and_private_chats(self):
        for private, channel in ((False, GROUP_ID), (True, f"private:{USER_ID}")):
            with self.subTest(private=private):
                self.calls.clear()
                record_token(self.adapter, "source", private=private)
                await self.adapter._message_create(send_request(
                    f'<img src="data:image/png;base64,{TINY_PNG}"/>图片说明', channel_id=channel,
                ))
                messages = [params for _, action, params in self.calls if action.endswith("/messages")]
                self.assertEqual(len(messages), 1)
                self.assertEqual(messages[0]["msg_type"], 7)
                self.assertEqual(messages[0]["media"], {"file_info": "FILE_INFO_OK"})
                self.assertEqual(messages[0]["content"], "图片说明")
                self.assertEqual((messages[0]["msg_id"], messages[0]["msg_seq"]), ("source", 1))

    async def test_binary_upload_at_five_mb_uses_inline_file_data(self):
        record_token(self.adapter, "m1")
        data = base64.b64encode(b"x" * 5_000_000).decode()
        await self.adapter._message_create(send_request(
            f'<file src="data:application/octet-stream;base64,{data}"/>',
        ))

        (_, upload_path, upload), (_, _, message) = self.calls
        self.assertEqual(upload_path, f"v2/groups/{GROUP_ID}/files")
        self.assertEqual(upload, {
            "file_type": 4,
            "file_name": "file.bin",
            "file_data": data,
            "srv_send_msg": False,
        })
        self.assertEqual(message["media"], {"file_info": "FILE_INFO_OK"})

    async def test_large_private_file_upload_uses_server_part_order_and_indices(self):
        record_token(self.adapter, "c0", private=True)
        first_chunk = b"a" * 3_000_000
        last_chunk = b"b" * 2_000_001
        raw = first_chunk + last_chunk
        puts = {}

        @asynccontextmanager
        async def put(url, *, data):
            puts[url] = bytes(data)
            yield SimpleNamespace(raise_for_status=lambda: None)

        self.adapter.session = SimpleNamespace(put=put)
        call_api = self.adapter.call_api

        async def chunked_call(method, action, params):
            if action.endswith("/upload_prepare"):
                self.calls.append((method, action, params))
                return {
                    "upload_id": "upload-1",
                    "block_size": "3000000",
                    "parts": [
                        {"index": "2", "presigned_url": "https://cos.example.test/second"},
                        {"index": "1", "presigned_url": "https://cos.example.test/first"},
                    ],
                    "upload_config": {"concurrency": "2"},
                }
            if action.endswith("/upload_part_finish"):
                self.calls.append((method, action, params))
                return {}
            return await call_api(method, action, params)

        self.adapter.call_api = chunked_call
        data = base64.b64encode(raw).decode()
        results = await self.adapter._message_create(send_request(
            f'<file src="data:application/octet-stream;base64,{data}" title="archive.bin"/>',
            channel_id=f"private:{USER_ID}",
        ))

        self.assertEqual(len(results), 1)
        endpoint = f"v2/users/{USER_ID}"
        self.assertEqual([path for _, path, _ in self.calls], [
            f"{endpoint}/upload_prepare",
            f"{endpoint}/upload_part_finish",
            f"{endpoint}/upload_part_finish",
            f"{endpoint}/files",
            f"{endpoint}/messages",
        ])
        self.assertEqual(self.calls[0][2], {
            "file_type": 4,
            "file_name": "archive.bin",
            "file_size": "5000001",
            "md5": md5(raw).hexdigest(),
            "sha1": sha1(raw).hexdigest(),
            "md5_10m": md5(raw).hexdigest(),
        })
        self.assertEqual(puts, {
            "https://cos.example.test/first": first_chunk,
            "https://cos.example.test/second": last_chunk,
        })
        finished = {params["part_index"]: params for _, _, params in self.calls[1:3]}
        self.assertEqual(finished, {
            1: {"upload_id": "upload-1", "part_index": 1, "block_size": "3000000",
                "md5": md5(first_chunk).hexdigest()},
            2: {"upload_id": "upload-1", "part_index": 2, "block_size": "2000001",
                "md5": md5(last_chunk).hexdigest()},
        })
        self.assertEqual(self.calls[3][2], {
            "upload_id": "upload-1",
            "file_type": 4,
            "file_name": "archive.bin",
            "srv_send_msg": False,
        })
        self.assertEqual(self.calls[4][2]["media"], {"file_info": "FILE_INFO_OK"})

    async def test_private_json_file_uses_qq_file_attachment(self):
        record_token(self.adapter, "c0", private=True)
        channel = f"private:{USER_ID}"
        await self.adapter._message_create(send_request(
            '<file src="data:application/json;base64,e30=" title="export.json"/>',
            channel_id=channel,
        ))
        (_, upload_path, upload), (_, send_path, message) = self.calls
        self.assertEqual((upload_path, send_path), (f"v2/users/{USER_ID}/files", f"v2/users/{USER_ID}/messages"))
        self.assertEqual((upload["file_type"], upload["file_name"], upload["file_data"]), (4, "export.json", "e30="))
        self.assertEqual((message["msg_type"], message["media"]["file_info"]), (7, "FILE_INFO_OK"))

    async def test_markdown_elements_render_as_plain_text_when_markdown_disabled(self):
        record_token(self.adapter, "m1")
        content = '<at name="惠"/> <b>粗体</b> <a href="https://example.com">官网</a><blockquote>引用行</blockquote>'
        await self.adapter._message_create(send_request(content, referrer={"msg_id": "m1", "msg_seq": -1}))
        _, _, body = self.calls[-1]
        self.assertEqual(body["msg_type"], 0)
        self.assertNotIn("markdown", body)
        self.assertIn("@惠", body["content"])
        self.assertIn("粗体", body["content"])
        self.assertIn("官网 (https://example.com)", body["content"])
        self.assertIn("> 引用行", body["content"])

    async def test_unsupported_forward_fails_before_posting_any_node(self):
        from otae_bot.messaging.forward import make_forward

        record_token(self.adapter, "source")
        forward = make_forward([Image(src=f"data:image/png;base64,{TINY_PNG}"), "second"])
        with self.assertRaisesRegex(ActionFailed, "merged forwards"):
            await self.adapter._message_create(send_request(str(forward)))
        self.assertEqual(self.calls, [])
        await self.adapter._message_create(send_request('<message forward="false">fallback</message>'))
        self.assertEqual(self.calls[0][2]["msg_seq"], 1)

    async def test_passive_reply_token_increments_seq_and_rotates_to_fresher_message(self):
        # Two inbound user messages arrive (e.g., command + prompt step).
        for mid in ("m_old", "m_new"):
            payload = Payload(
                op=Opcode.DISPATCH,
                t="GROUP_AT_MESSAGE_CREATE",
                d={
                    "id": mid,
                    "group_openid": GROUP_ID,
                    "content": " hi",
                    "timestamp": "2026-12-13T23:57:49+08:00",
                    "author": {"id": USER_ID, "member_openid": USER_ID, "username": "惠", "member_role": "owner"},
                    "message_scene": {"ext": [f"msg_idx=REFIDX_{mid}"], "source": "default"},
                    "message_type": 0,
                },
            )
            ev = await event_handlers["GROUP_AT_MESSAGE_CREATE"](self.adapter._qq_login, self.adapter._guild_login, self.adapter, payload)
            self.adapter.record_inbound_event(ev, payload)

        # Caller keeps passing the initial event's referrer (msg_id=m_old, msg_seq=-1).
        stale_ref = {"msg_id": "m_old", "msg_seq": -1}
        for i in range(3):
            await self.adapter._message_create(send_request(f"step {i}", referrer=stale_ref))

        sent_meta = [(body["msg_id"], body["msg_seq"]) for _, _, body in self.calls]
        # max_replies_per_message=2: first 2 use m_old (seq 1, 2), 3rd rotates to m_new (seq 1).
        self.assertEqual(sent_meta, [("m_old", 1), ("m_old", 2), ("m_new", 1)])

    async def test_concurrent_sends_reserve_different_sequences(self):
        record_token(self.adapter, "group-source")
        requests = [send_request("hello", referrer={"msg_id": "group-source"}) for _ in range(2)]
        send = self.adapter.call_api

        async def concurrent_call(*args):
            await asyncio.sleep(0)
            return await send(*args)

        self.adapter.call_api = concurrent_call
        await asyncio.gather(*(self.adapter._message_create(request) for request in requests))
        self.assertEqual([body["msg_seq"] for _, _, body in self.calls], [1, 2])

    async def test_expired_referrer_is_not_recreated_even_if_event_is_replayed(self):
        with patch("otae_bot.boundary.qqbot.monotonic", return_value=0):
            record_token(self.adapter, "old")
        with patch("otae_bot.boundary.qqbot.monotonic", return_value=3570):
            record_token(self.adapter, "new")
            record_token(self.adapter, "old")
            await self.adapter._message_create(send_request("reply", referrer={"msg_id": "old"}))
        self.assertEqual(self.calls[-1][2]["msg_id"], "new")

    async def test_group_referrer_does_not_supply_private_message_or_upload_credentials(self):
        record_token(self.adapter, "group-source")
        with self.assertRaisesRegex(ActionFailed, "missing or expired"):
            await self.adapter._message_create(send_request(
                f'<img src="data:image/png;base64,{TINY_PNG}"/>',
                channel_id=f"private:{USER_ID}",
                referrer={"msg_id": "group-source"},
            ))
        self.assertEqual(self.calls, [])

    async def test_expired_or_missing_tokens_never_send_a_proactive_message(self):
        with patch("otae_bot.boundary.qqbot.monotonic", return_value=0):
            record_token(self.adapter, "expired")
        with patch("otae_bot.boundary.qqbot.monotonic", return_value=3600):
            for referrer in ({"msg_id": "expired"}, None):
                with self.assertRaisesRegex(ActionFailed, "missing or expired"):
                    await self.adapter._message_create(send_request("reply", referrer=referrer))
        self.assertEqual(self.calls, [])

    async def test_media_uploaded_after_the_reply_window_cannot_be_posted(self):
        clock = 0
        send = self.adapter.call_api

        async def slow_upload(method, action, params):
            nonlocal clock
            clock = 3600
            return await send(method, action, params)

        with patch("otae_bot.boundary.qqbot.monotonic", side_effect=lambda: clock):
            record_token(self.adapter, "source")
            self.adapter.call_api = slow_upload
            with self.assertRaisesRegex(ActionFailed, "missing or expired"):
                await self.adapter._message_create(send_request(f'<img src="data:image/png;base64,{TINY_PNG}"/>'))
        self.assertEqual([route for _, route, _ in self.calls], [f"v2/groups/{GROUP_ID}/files"])

    async def test_default_and_configured_quotas_are_per_message_and_conversation(self):
        for options, group_limit, private_limit in (
            ({}, 5, 4),
            ({"max_replies_per_message": 2}, 2, 2),
            ({"max_replies_per_message": 6}, 6, 4),
        ):
            with self.subTest(options=options):
                adapter, calls = make_adapter(**options)
                await adapter.refresh_login({"id": BOT_ID, "username": "otae"})
                for private, channel, limit in (
                    (False, GROUP_ID, group_limit),
                    (True, f"private:{USER_ID}", private_limit),
                ):
                    record_token(adapter, "source", private=private)
                    request = send_request("reply", channel_id=channel)
                    for _ in range(limit):
                        await adapter._message_create(request)
                    self.assertEqual([body["msg_seq"] for _, _, body in calls], list(range(1, limit + 1)))
                    self.assertTrue(all(body["msg_id"] == "source" for _, _, body in calls))
                    with self.assertRaisesRegex(ActionFailed, "quota exhausted"):
                        await adapter._message_create(request)
                    self.assertEqual(len(calls), limit)
                    calls.clear()

    async def test_in_flight_reply_reserves_last_slot_and_cancellation_releases_it(self):
        record_token(self.adapter, "source")
        self.adapter.config.max_replies_per_message = 1
        entered = asyncio.Event()
        send = self.adapter.call_api

        async def blocked(*args):
            entered.set()
            await asyncio.Event().wait()

        request = send_request("reply")
        self.adapter.call_api = blocked
        pending = asyncio.create_task(self.adapter._message_create(request))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            self.adapter.call_api = send
            with self.assertRaisesRegex(ActionFailed, "quota exhausted"):
                await self.adapter._message_create(request)
            self.assertEqual(self.calls, [])
        finally:
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
        await self.adapter._message_create(request)
        self.assertEqual(self.calls[0][2]["msg_seq"], 2)

    async def test_missing_id_propagates_and_does_not_charge_quota(self):
        record_token(self.adapter, "old")
        record_token(self.adapter, "new")
        self.adapter.config.max_replies_per_message = 1
        send = self.adapter.call_api
        self.adapter.call_api = AsyncMock(return_value={})
        request = send_request("hello", referrer={"msg_id": "old"})
        with self.assertRaisesRegex(ActionFailed, "no message id"):
            await self.adapter._message_create(request)
        self.adapter.call_api = send
        await self.adapter._message_create(request)
        self.assertEqual((self.calls[-1][2]["msg_id"], self.calls[-1][2]["msg_seq"]), ("old", 2))

    async def test_unknown_explicit_quote_is_not_replaced_by_passive_message(self):
        event = group_event(self.adapter, "source", Text("source"))
        payload = Payload(op=0, d={"id": "source", "message_scene": {"ext": ["msg_idx=REFIDX_source"]}})
        self.adapter.record_inbound_event(event, payload)
        await self.adapter._message_create(send_request('<quote id="unknown"/>hello', referrer={"msg_id": "source"}))
        self.assertEqual(self.calls[-1][2]["message_reference"], {"message_id": "unknown"})


class QuoteUnificationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.adapter, self.calls = make_adapter()
        await self.adapter.refresh_login({"id": BOT_ID, "username": "otae", "avatar": ""})
        record_token(self.adapter, "m0")

    async def test_message_type_0_quote_with_ref_msg_idx_matches_bot_sent_message(self):
        # Bot sends message; QQ returns id + ext_info.ref_idx.
        sent = await self.adapter._message_create(
            send_request("候选列表：请回复 1 或 2", referrer={"msg_id": "m0", "msg_seq": -1})
        )
        sent_id = sent[0].id
        ref_idx = sent[0].referrer["ref_idx"]
        self.assertEqual(self.adapter.resolve_quote_index(GROUP_ID, sent_id), ref_idx)

        # Real QQ group quote payload: message_type=0, no msg_elements, ref_msg_idx in message_scene.ext, leading space.
        payload = Payload(
            op=Opcode.DISPATCH,
            t="GROUP_AT_MESSAGE_CREATE",
            d={
                "id": "ROBOT1.0_user_reply",
                "group_openid": GROUP_ID,
                "content": "  1",
                "timestamp": "2026-12-13T23:57:49+08:00",
                "author": {
                    "id": USER_ID,
                    "member_openid": USER_ID,
                    "member_nickname": "惠",
                    "member_role": "owner",
                    "username": "惠",
                },
                "message_scene": {
                    "ext": [f"ref_msg_idx={ref_idx}", "msg_idx=REFIDX_user_reply"],
                    "source": "default",
                },
                "message_type": 0,
            },
        )
        ev = await event_handlers["GROUP_AT_MESSAGE_CREATE"](
            self.adapter._qq_login, self.adapter._guild_login, self.adapter, payload
        )
        self.adapter.normalize_inbound_message(ev, payload)

        elements = parse(ev.message.content)
        self.assertEqual(elements[0].type, "quote")
        self.assertEqual(elements[0].attrs["id"], sent_id)
        self.assertEqual(elements[0].children[0].type, "author")
        self.assertEqual(elements[0].children[0].attrs["id"], BOT_ID)
        self.assertEqual(elements[0].children[1].attrs["text"], "候选列表：请回复 1 或 2")
        # A quote-only event must not carry the synthetic bot mention.
        self.assertEqual(len(elements), 2)
        self.assertEqual(elements[1].type, "text")
        self.assertEqual(elements[1].attrs["text"], "1")

    async def test_outbound_quote_resolves_unified_id_to_ref_idx(self):
        sent = await self.adapter._message_create(
            send_request("第一条消息", referrer={"msg_id": "m0", "msg_seq": -1})
        )
        sent_id = sent[0].id
        ref_idx = sent[0].referrer["ref_idx"]

        await self.adapter._message_create(
            send_request(f'<quote id="{sent_id}"/>引用我自己', referrer={"msg_id": "m0", "msg_seq": -1})
        )
        _, _, body = self.calls[-1]
        self.assertEqual(body["message_reference"], {"message_id": ref_idx})

    async def test_inline_quote_preserves_typed_media_and_message_metadata(self):
        sent = (await self.adapter._message_create(send_request("previous answer")))[0]
        ref_idx = sent.referrer["ref_idx"]
        image = Image("https://example.test/image.png")
        file = File("https://example.test/document.json")
        event = group_event(self.adapter, "quoting", Quote(ref_idx), Text(" 2"), image, file)
        original = event.message
        metadata = (original.channel, original.guild, original.member, original.user, original.created_at, original.referrer)
        self.adapter.normalize_inbound_message(event, Payload(op=0))
        self.assertIs(event.message, original)
        self.assertEqual(
            (original.channel, original.guild, original.member, original.user, original.created_at, original.referrer),
            metadata,
        )
        quote, text, second, third = original.message
        self.assertEqual(quote.id, sent.id)
        author, body = quote.children
        self.assertIsInstance(author, Author)
        self.assertEqual((author.id, author.name, body.text), (BOT_ID, "otae", "previous answer"))
        self.assertEqual(text.text, "2")
        self.assertIs(second, image)
        self.assertIs(third, file)

    async def test_reference_cache_and_message_get_are_scoped_to_the_channel(self):
        sent = (await self.adapter._message_create(send_request("group message")))[0]
        ref_idx = sent.referrer["ref_idx"]
        other_channel = f"private:{USER_ID}"
        event = group_event(self.adapter, "quoting", Quote(ref_idx), Text(" 1"))
        event.channel = Channel(other_channel, ChannelType.DIRECT)
        self.adapter.normalize_inbound_message(event, Payload(op=0))
        quote = event.message.message[0]
        self.assertEqual((quote.id, quote.children), (ref_idx, []))
        self.assertEqual(self.adapter.resolve_quote_index(other_channel, sent.id), sent.id)
        for channel in (GROUP_ID, other_channel):
            request = Request(None, Api.MESSAGE_GET.value, {"channel_id": channel, "message_id": sent.id},
                              platform="qq", self_id=BOT_ID)
            if channel == GROUP_ID:
                self.assertEqual((await self.adapter._message_get(request)).id, sent.id)
            else:
                with self.assertRaises(NotFoundException):
                    await self.adapter._message_get(request)

    async def test_event_normalization_failure_does_not_stop_gateway_loop(self):
        def incoming(msg_id):
            return Payload(op=0, t="GROUP_MESSAGE_CREATE", d={
                "id": msg_id,
                "group_openid": GROUP_ID,
                "content": " 1",
                "author": {"member_openid": USER_ID},
                "timestamp": "2026-12-13T23:57:49+08:00",
                "message_scene": {"ext": []},
            })

        async def receive(_):
            connection = SimpleNamespace()
            for msg_id in ("bad", "good"):
                yield connection, asdict(incoming(msg_id))

        self.adapter.message_receive = receive
        normalize = self.adapter.normalize_inbound_message

        def fail_one(event, payload):
            if event.message.id == "bad":
                raise ValueError("invalid payload")
            normalize(event, payload)

        with patch.object(self.adapter, "normalize_inbound_message", side_effect=fail_one):
            await self.adapter.message_handle((0, 1))
        posted = self.adapter.server.events
        self.assertEqual([event.message.id for event in posted if event.message], ["good"])

    async def test_c2c_private_send_and_quote_unification(self):
        record_token(self.adapter, "c0", private=True)
        channel_id = f"private:{USER_ID}"
        sent = await self.adapter._message_create(
            send_request("私聊候选", channel_id=channel_id, referrer={"msg_id": "c0", "msg_seq": -1, "direct": True})
        )
        _, action, _ = self.calls[-1]
        self.assertEqual(action, f"v2/users/{USER_ID}/messages")
        sent_id = sent[0].id
        ref_idx = sent[0].referrer["ref_idx"]

        payload = Payload(
            op=Opcode.DISPATCH,
            t="C2C_MESSAGE_CREATE",
            d={
                "id": "ROBOT1.0_c2c_reply",
                "content": " 2",
                "timestamp": "2026-12-13T23:59:20+08:00",
                "author": {"id": USER_ID, "user_openid": USER_ID, "username": "惠"},
                "message_scene": {"ext": [f"ref_msg_idx={ref_idx}", "msg_idx=REFIDX_c2c"], "source": "default"},
                "message_type": 0,
            },
        )
        ev = await event_handlers["C2C_MESSAGE_CREATE"](
            self.adapter._qq_login, self.adapter._guild_login, self.adapter, payload
        )
        self.adapter.record_inbound_event(ev, payload)
        self.adapter.normalize_inbound_message(ev, payload)

        elements = parse(ev.message.content)
        self.assertEqual(elements[0].type, "quote")
        self.assertEqual(elements[0].attrs["id"], sent_id)
        self.assertEqual(elements[0].children[0].attrs["id"], BOT_ID)
        self.assertEqual(elements[1].attrs["text"], "2")


if __name__ == "__main__":
    unittest.main()
