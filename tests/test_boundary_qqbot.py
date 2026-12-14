"""QQ official bot WebSocket boundary adapter tests (recorded-shape payloads; no network)."""

from __future__ import annotations

import base64
import unittest
from dataclasses import make_dataclass
from datetime import datetime
from unittest.mock import AsyncMock

from arclet.entari.config import BasicConfModel, config_model_validate
from satori import Api, At, Author, EventType, Quote, Text
from satori.adapters.qq.events import event_handlers
from satori.adapters.qq.message import IDX_MAPPING, MESSAGE_MAPPING
from satori.adapters.qq.utils import Opcode, Payload
from satori.exception import ActionFailed
from satori.parser import parse
from satori.server.model import Request

from otae_bot.boundary import ONEBOT11_ADAPTER, QQBOT_ADAPTER, server_plugin_config
from otae_bot.boundary.qqbot import (
    BOUNDARY_QQ_FEATURES,
    QQBotBoundaryAdapter,
    QQBotBoundaryConfig,
)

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
        self.adapter.call_api = AsyncMock(side_effect=ActionFailed("40054010 url rejected"))  # type: ignore[method-assign]
        with self.assertRaises(ActionFailed):
            await self.adapter._message_create(send_request("https://mcmod.cn/class/123"))

    async def test_media_upload_failure_raises_instead_of_dropping_image(self):
        async def fail_upload(method, action, params=None):
            if action.endswith("/files"):
                raise ActionFailed("upload failed")
            return {"id": "ROBOT1.0_x"}

        self.adapter.call_api = fail_upload  # type: ignore[method-assign]
        with self.assertRaises(ActionFailed):
            await self.adapter._message_create(send_request(f'<img src="data:image/png;base64,{TINY_PNG}"/>'))

    async def test_image_only_send_uploads_base64_and_omits_blank_content(self):
        results = await self.adapter._message_create(
            send_request(f'<img src="data:image/png;base64,{TINY_PNG}"/>', referrer={"msg_id": "m1", "msg_seq": -1})
        )
        self.assertEqual(len(results), 1)
        (_, up_action, up_body), (_, msg_action, msg_body) = self.calls
        self.assertEqual(up_action, f"v2/groups/{GROUP_ID}/files")
        self.assertEqual(up_body["file_type"], 1)
        self.assertEqual(up_body["file_data"], TINY_PNG)
        self.assertEqual(msg_action, f"v2/groups/{GROUP_ID}/messages")
        self.assertEqual(msg_body["msg_type"], 7)
        self.assertNotIn("content", msg_body)
        self.assertEqual(msg_body["media"], {"file_info": "FILE_INFO_OK", "file_uuid": "uuid-1"})

    async def test_markdown_elements_render_as_plain_text_when_markdown_disabled(self):
        content = '<at name="惠"/> <b>粗体</b> <a href="https://example.com">官网</a><blockquote>引用行</blockquote>'
        await self.adapter._message_create(send_request(content, referrer={"msg_id": "m1", "msg_seq": -1}))
        _, _, body = self.calls[-1]
        self.assertEqual(body["msg_type"], 0)
        self.assertNotIn("markdown", body)
        self.assertIn("@惠", body["content"])
        self.assertIn("粗体", body["content"])
        self.assertIn("官网 (https://example.com)", body["content"])
        self.assertIn("> 引用行", body["content"])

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


class QuoteUnificationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.adapter, self.calls = make_adapter()
        await self.adapter.refresh_login({"id": BOT_ID, "username": "otae", "avatar": ""})

    async def test_message_type_0_quote_with_ref_msg_idx_matches_bot_sent_message(self):
        # Bot sends message; QQ returns id + ext_info.ref_idx.
        sent = await self.adapter._message_create(
            send_request("候选列表：请回复 1 或 2", referrer={"msg_id": "m0", "msg_seq": -1})
        )
        sent_id = sent[0].id
        ref_idx = sent[0].referrer["ref_idx"]
        self.assertEqual(IDX_MAPPING[sent_id], ref_idx)
        self.assertEqual(MESSAGE_MAPPING[ref_idx].id, sent_id)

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
        # Leading spaces after @bot are trimmed cleanly.
        self.assertEqual(elements[1].type, "at")
        self.assertEqual(elements[2].type, "text")
        self.assertEqual(elements[2].attrs["text"], "1")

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

    async def test_c2c_private_send_and_quote_unification(self):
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
