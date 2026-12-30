"""终末地抽卡记录 AKEGF 导出：签名与官方示例互通、档案过 schema、导出指令流程。"""

from __future__ import annotations

import asyncio
import base64
import json
import types
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import AsyncMock, Mock, patch

import jsonschema
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from plugins.endfield.account.store import EndfieldRole, GachaRecord
from plugins.endfield.gacha import akegf
from plugins.endfield.gacha.akegf import signing, v1

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "plugins" / "endfield" / "gacha" / "akegf" / "schemas"
FIXTURES = ROOT / "tests" / "fixtures" / "akegf"


def _schema(version: str) -> dict:
    return json.loads((SCHEMAS / f"akegf-{version}.schema.json").read_text(encoding="utf-8"))


def _validate(doc: dict) -> None:
    jsonschema.Draft202012Validator(_schema(doc["info"]["version"])).validate(doc)


def _public_key(entry: dict) -> rsa.RSAPublicKey:
    return serialization.load_der_public_key(signing.unb64u(entry["public_key"]))


_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PEM = _KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
).decode("ascii")

ROLE = EndfieldRole(
    id=7, credential_id=3, qq_user_id="10001", binding_uid="88001234", role_id="1200345678",
    server_id="1", nickname="管理员", server_name="官服", is_primary=True,
)


def _char(seq: str, ts: int, **changes) -> GachaRecord:
    values = dict(
        role_id=ROLE.role_id, server_id="1", pool_id="special_1_0_1", pool_name="熔火灼痕",
        pool_type="E_CharacterGachaPoolType_Special", seq_id=seq, gacha_ts=ts, item_id="chr_0016_laevat",
        item_name="莱万汀", rarity=6, item_type="角色", is_new=True, is_free=False,
    )
    values.update(changes)
    return GachaRecord(**values)


def _weapon(seq: str, ts: int, **changes) -> GachaRecord:
    values = dict(
        role_id=ROLE.role_id, server_id="1", pool_id="weponbox_1_0_1", pool_name="熔铸申领",
        pool_type="weapon", seq_id=seq, gacha_ts=ts, item_id="wpn_sword_0006", item_name="熔铸火焰",
        rarity=6, item_type="武器", weapon_type="单手剑", is_new=False, is_free=True,
    )
    values.update(changes)
    return GachaRecord(**values)


RECORDS = (
    _weapon("3", 1767300000),
    _char("10", 1767200000),
    _char("9", 1767200000, item_id="chr_0003_endmin", item_name="管理员", rarity=5, is_new=False, is_free=True),
    _char("11", 1767250000, pool_name="", item_id=""),
    # 赠礼：官方不给 charId / charName / 星级 / isNew / isFree，库里是默认值。
    _char(
        "12", 1767260000, kind="gift_operator_token", item_id="", item_name="", rarity=0, is_new=False,
        name_text="莱万汀的信物", gacha_ts_ms=1767260000123,
    ),
    _weapon(
        "4", 1767310000, kind="gift_weapon", item_name="玉中身", rarity=0, gift_reward_label="篆玉赠礼",
        gacha_ts_ms=1767310000456,
    ),
)


def _export(**changes) -> dict:
    options = dict(signing_key="", app_version="v2.1.2", timestamp_ms=1780000000123)
    options.update(changes)
    return akegf.export_document([akegf.RoleExport(ROLE, RECORDS)], **options)


class SigningTests(unittest.TestCase):
    def test_official_signed_example_verifies(self):
        # 官方示例由站方实现签名：本地 JCS + PS256 与之互通，才说明我们签出的档案对方能验。
        doc = json.loads((FIXTURES / "example-signed.json").read_text(encoding="utf-8"))
        entry = json.loads((FIXTURES / "example-key.json").read_text(encoding="utf-8"))
        _validate(doc)
        self.assertTrue(signing.verify(doc, _public_key(entry)))
        tampered = json.loads(json.dumps(doc))
        tampered["endfield"][0]["list"][0]["kind"] = "unknown"
        self.assertFalse(signing.verify(tampered, _public_key(entry)))

    def test_committed_provider_example_verifies_with_registered_public_key(self):
        doc = json.loads((ROOT / "docs/features/akegf/otae-bot-example-signed.json").read_text(encoding="utf-8"))
        entry = json.loads((ROOT / "docs/features/akegf/otae-bot-key.json").read_text(encoding="utf-8"))
        self.assertEqual(entry["provider"], akegf.PROVIDER)
        self.assertEqual(signing.kid_of(_public_key(entry)), entry["kid"])
        self.assertTrue(signing.verify(doc, _public_key(entry)))

    def test_jcs_sorts_by_utf16_and_rejects_floats_and_lone_surrogates(self):
        self.assertEqual(signing.jcs({"b": 1, "a": [True, None, "终"]}), '{"a":[true,null,"终"],"b":1}')
        # U+E000 在 UTF-16 里排在 U+1F600（代理对 D83D…）之后，按码点排序则相反。
        self.assertEqual(signing.jcs({"\U0001F600": 1, "": 2}), '{"\U0001F600":1,"":2}')
        with self.assertRaises(ValueError):
            signing.jcs({"x": 1.5})
        with self.assertRaises(ValueError):
            signing.jcs("\ud800")

    def test_private_key_accepts_pem_escaped_pem_and_base64_der(self):
        der = _KEY.private_bytes(
            serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        )
        for text in (_PEM, _PEM.replace("\n", "\\n"), base64.b64encode(der).decode("ascii")):
            with self.subTest(text=text[:20]):
                key = signing.load_private_key(text)
                self.assertEqual(signing.kid_of(key.public_key()), signing.kid_of(_KEY.public_key()))

    def test_private_key_rejects_garbage_and_disallowed_sizes(self):
        small = rsa.generate_private_key(public_exponent=65537, key_size=1024).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        ).decode("ascii")
        for text in ("not a key", "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----", small):
            with self.subTest(text=text[:30]), self.assertRaises(signing.SigningKeyError):
                signing.load_private_key(text)


class ExportDocumentTests(unittest.TestCase):
    def test_unsigned_export_is_valid_v1_1(self):
        doc = _export()
        _validate(doc)
        self.assertEqual(doc["info"], {
            "version": "v1.1", "export_app": "otae-bot", "export_timestamp": 1780000000123,
            "export_app_version": "v2.1.2",
        })

    def test_signed_export_is_valid_v1_2_and_verifies(self):
        doc = _export(signing_key=_PEM)
        _validate(doc)
        self.assertEqual(doc["info"]["version"], "v1.2")
        self.assertEqual(doc["info"]["export_provider"], "otae-bot")
        self.assertTrue(signing.verify(doc, _KEY.public_key()))
        # 序列化后再读回（导入方看到的就是这份字节）仍能验签。
        self.assertTrue(signing.verify(json.loads(akegf.dumps(doc)), _KEY.public_key()))

    def test_bad_signing_key_raises_instead_of_falling_back(self):
        with self.assertRaises(akegf.SigningKeyError):
            _export(signing_key="not a key")

    def test_account_fields(self):
        account = _export()["endfield"][0]
        self.assertEqual(
            {key: account[key] for key in ("region", "server_id", "uid", "account_uid", "lang")},
            {"region": "cn", "server_id": "1", "uid": "1200345678", "account_uid": "88001234", "lang": "zh-CN"},
        )
        glob = akegf.export_document(
            [akegf.RoleExport(ROLE, RECORDS, region="global")], signing_key="", app_version="", timestamp_ms=1780000000123,
        )
        _validate(glob)
        self.assertEqual(glob["endfield"][0]["region"], "global")
        self.assertNotIn("export_app_version", glob["info"])

    def test_pull_mapping(self):
        pulls = _export()["endfield"][0]["list"]
        # 角色在前（同一秒按流水号数值序），武器在后。
        self.assertEqual([(p["record_type"], p["seq_id"]) for p in pulls], [
            ("char", "9"), ("char", "10"), ("char", "11"), ("char", "12"), ("weapon", "3"), ("weapon", "4"),
        ])
        char, weapon, blank = pulls[1], pulls[4], pulls[2]
        self.assertEqual(char, {
            "kind": "draw", "record_type": "char", "seq_id": "10", "pool_id": "special_1_0_1",
            "pool_name": "熔火灼痕", "pool_type": "E_CharacterGachaPoolType_Special", "item_id": "chr_0016_laevat",
            "item_name": "莱万汀", "rarity": 6, "gacha_ts": 1767200000000, "is_new": True, "is_free": False,
        })
        # 武器：入库时自填的 pool_type=weapon 不导出，不带 is_free。
        self.assertNotIn("pool_type", weapon)
        self.assertNotIn("is_free", weapon)
        self.assertEqual(weapon["weapon_type"], "单手剑")
        # 空串省略。
        self.assertNotIn("pool_name", blank)
        self.assertNotIn("item_id", blank)

    def test_gifts_use_name_text_and_omit_unknown_flags(self):
        pulls = {p["seq_id"]: p for p in _export()["endfield"][0]["list"]}
        self.assertEqual(pulls["12"], {
            "kind": "gift_operator_token", "record_type": "char", "seq_id": "12", "pool_id": "special_1_0_1",
            "pool_name": "熔火灼痕", "pool_type": "E_CharacterGachaPoolType_Special", "item_name": "莱万汀的信物",
            "name_text": "莱万汀的信物", "gacha_ts": 1767260000123,
        })
        weapon_gift = pulls["4"]
        self.assertEqual(
            (weapon_gift["kind"], weapon_gift["item_name"], weapon_gift["gift_reward_label"], weapon_gift["gacha_ts"]),
            ("gift_weapon", "玉中身", "篆玉赠礼", 1767310000456),
        )
        self.assertNotIn("is_new", weapon_gift)
        self.assertNotIn("rarity", weapon_gift)


class ExportCommandTests(unittest.TestCase):
    def test_parse(self):
        from plugins.endfield.catalog.commands import parse_command

        for text, selector in (("抽卡导出", "全部"), ("抽卡导出 2", "2"), ("gacha-export", "全部")):
            with self.subTest(text=text):
                command = parse_command(text)
                self.assertEqual((command.action, command.account_selector), ("gacha_export", selector))

    def test_group_is_rejected_before_any_store_access(self):
        import plugins.endfield.handlers as handlers

        session = AsyncMock()
        export = AsyncMock()
        with patch.object(handlers, "_handle_gacha_export", export), \
                patch.object(handlers, "is_group", return_value=True), \
                patch.object(handlers, "event_user_id", return_value="10001"):
            asyncio.run(handlers._handle_personal_command(
                session, types.SimpleNamespace(), handlers.parse_command("抽卡导出"),
            ))
        export.assert_not_awaited()
        session.send.assert_awaited_once()
        self.assertIn("私聊", session.send.await_args.args[0])

    def _run_export(self, *, sync_error: Exception | None = None, records=RECORDS, signing_key: str = ""):
        import plugins.endfield.gacha.handlers as gacha_handlers
        from plugins.endfield.catalog.commands import parse_command

        store = Mock()
        store.resolve_roles.return_value = [ROLE]
        store.list_sync_states.return_value = []
        store.list_gacha_events.return_value = list(records)
        service = Mock()
        service.sync = AsyncMock(side_effect=sync_error)
        service.account_region = AsyncMock(return_value="cn")
        session = AsyncMock()
        settings = types.SimpleNamespace(akegf_signing_key=signing_key)
        with patch.object(gacha_handlers, "account_store", store), \
                patch.object(gacha_handlers, "EndfieldGachaService", return_value=service), \
                patch.object(gacha_handlers, "endfield_settings", return_value=settings):
            asyncio.run(gacha_handlers._handle_gacha_export(session, "10001", parse_command("抽卡导出"), Mock()))
        return session, service

    def test_export_sends_signed_file_then_summary(self):
        session, service = self._run_export(signing_key=_PEM)
        service.sync.assert_awaited_once_with(ROLE, full=True)
        (file_message,), (summary,) = (call.args for call in session.send.await_args_list)
        element = file_message[0]
        self.assertTrue(element.title.startswith("AKEGF-v1.2-1200345678-"))
        header, payload = element.src.split(",", 1)
        self.assertEqual(header, "data:application/json;base64")
        doc = json.loads(base64.b64decode(payload))
        _validate(doc)
        self.assertTrue(signing.verify(doc, _KEY.public_key()))
        self.assertIn("1 个角色共 6 条抽卡记录，含赠礼 2 条", summary)
        self.assertIn(akegf.HOMEPAGE, summary)

    def test_export_skips_store_and_sync_when_account_cannot_send_files(self):
        from otae_bot.config import settings
        from plugins.endfield.gacha import handlers
        from plugins.endfield.catalog.commands import parse_command

        session = AsyncMock()
        session.account = types.SimpleNamespace(platform="example", self_id="fileless")
        with settings.override({"otae": {"accounts": [{"id": "example:fileless", "files": False}]}}), \
                patch.object(handlers, "account_store") as store:
            asyncio.run(handlers._handle_gacha_export(session, "10001", parse_command("抽卡导出"), Mock()))
        store.list_roles.assert_not_called()
        session.send.assert_awaited_once_with("当前机器人暂不支持发送文件，无法在此处导出 AKEGF 抽卡记录。")

    def test_sync_failure_still_exports_saved_records(self):
        session, _service = self._run_export(sync_error=RuntimeError("token expired"))
        self.assertEqual(len(session.send.await_args_list), 2)
        self.assertIn("同步失败", session.send.await_args_list[1].args[0])

    def test_nothing_to_export(self):
        session, _service = self._run_export(records=())
        session.send.assert_awaited_once()
        self.assertIn("/ef 抽卡同步", session.send.await_args.args[0])


if __name__ == "__main__":
    unittest.main()


# ── 导入 ──

import httpx  # noqa: E402

from plugins.endfield.account.store import EndfieldStore  # noqa: E402
from plugins.endfield.gacha.akegf import verify as akegf_verify  # noqa: E402

_KID = signing.kid_of(_KEY.public_key())


def _directory(http_status: int = 200, **changes) -> httpx.AsyncClient:
    entry = {
        "provider": "otae-bot", "kid": _KID, "alg": "PS256", "status": "active",
        "public_key": signing.b64u(_KEY.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo,
        )),
    }
    entry.update(changes)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/v1/providers/otae-bot/keys/{_KID}.json", request.url
        return httpx.Response(http_status, json=entry)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class ImportDocumentTests(unittest.TestCase):
    def test_load_rejects_duplicates_surrogates_and_garbage(self):
        for data in (b'{"a":1,"a":2}', b'{"a":"\\ud800"}', b"\xff\xfe", b"[1]", b"not json"):
            with self.subTest(data=data), self.assertRaises(v1.DocumentError):
                v1.load(data)
        self.assertEqual(v1.load("﻿{}".encode("utf-8")), {})

    def test_validate_by_declared_version(self):
        self.assertEqual(v1.validate(_export()), "v1.1")
        self.assertEqual(v1.validate(_export(signing_key=_PEM)), "v1.2")
        for doc in ({"info": {"version": "v0.3"}, "endfield": []}, {"endfield": []}):
            with self.subTest(doc=doc), self.assertRaisesRegex(v1.DocumentError, "目前只支持 v1.2"):
                v1.validate(doc)
        conflict = _export()
        conflict["endfield"][0]["server_id"] = "2"
        with self.assertRaisesRegex(v1.DocumentError, "区服编号不一致"):
            v1.validate(conflict)
        broken = _export()
        broken["endfield"][0]["list"][0].pop("pool_id")  # draw 必填
        with self.assertRaisesRegex(v1.DocumentError, "不符合 AKEGF v1.1 格式"):
            v1.validate(broken)

    def test_round_trip_back_to_records(self):
        account = _export()["endfield"][0]
        self.assertEqual(v1.account_key(account), ("1", ROLE.role_id))
        self.assertEqual(v1.account_key({"uid": "9"}), ("1", "9"))  # 国服缺 server_id 默认 "1"
        records, skipped = v1.parse_records(account, ROLE)
        self.assertEqual(skipped, 0)
        by_seq = {(r.item_type, r.seq_id): r for r in records}
        original = {(r.item_type, r.seq_id): r for r in RECORDS}
        self.assertEqual(by_seq.keys(), original.keys())
        char = by_seq[("角色", "10")]
        self.assertEqual(
            (char.pool_type, char.gacha_ts, char.gacha_ts_ms, char.is_new, char.kind),
            ("E_CharacterGachaPoolType_Special", 1767200000, 1767200000000, True, "draw"),
        )
        weapon_gift = by_seq[("武器", "4")]
        self.assertEqual(
            (weapon_gift.pool_type, weapon_gift.kind, weapon_gift.gift_reward_label, weapon_gift.gacha_ts_ms),
            ("weapon", "gift_weapon", "篆玉赠礼", 1767310000456),
        )

    def test_records_that_cannot_be_aligned_are_skipped(self):
        account = {"uid": "1", "list": [
            {"kind": "draw", "pool_id": "p", "item_name": "x", "rarity": 5, "gacha_ts": 1767200000000},  # 无 seq_id
            {"kind": "gift_intel_book", "record_type": "char", "seq_id": "3"},  # 无 pool_id
            {"kind": "draw", "seq_id": "4", "pool_id": "p", "item_name": "x", "rarity": 5, "gacha_ts": 1767200000000},
        ]}
        records, skipped = v1.parse_records(account, ROLE)
        self.assertEqual((records, skipped), ([], 3))


class VerifyTests(unittest.IsolatedAsyncioTestCase):
    async def _verify(self, doc, **directory):
        async with _directory(**directory) as client:
            return await akegf_verify.verify_document(doc, client=client)

    async def test_signed_document_verifies(self):
        self.assertEqual(await self._verify(_export(signing_key=_PEM)), "otae-bot")

    async def test_owned_directory_client_sends_project_user_agent(self):
        actual_client = httpx.AsyncClient
        requests = []

        def handle(request):
            requests.append(request)
            return httpx.Response(200, json={})

        def make_client(**options):
            return actual_client(transport=httpx.MockTransport(handle), **options)

        with patch.object(akegf_verify.httpx, "AsyncClient", side_effect=make_client):
            await akegf_verify._directory_entry("otae-bot", "test", None)
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            requests[0].headers["user-agent"],
            "otae-bot/1.0 (+https://github.com/otae-1204/otae-bot-entari)",
        )

    async def test_failures_are_reported_separately(self):
        signed = _export(signing_key=_PEM)
        tampered = json.loads(json.dumps(signed))
        tampered["endfield"][0]["list"][0]["rarity"] = 6
        cases = (
            (tampered, {}, "可能在导出后被改动过"),
            (signed, {"status": "revoked"}, "已被撤销"),
            (signed, {"status_code": 404}, "没有在 AKEGF 登记"),
            (signed, {"status_code": 503}, "暂时不可用"),
            (signed, {"alg": "RS256"}, "与文件不符"),
            (signed, {"public_key": "AAAA"}, "公钥无效"),
        )
        for doc, directory, reason in cases:
            http_status = directory.pop("status_code", 200)
            with self.subTest(reason=reason), self.assertRaisesRegex(akegf_verify.VerificationError, reason):
                await self._verify(doc, http_status=http_status, **directory)

    async def test_example_provider_and_unsigned_are_rejected_without_lookup(self):
        example = json.loads((FIXTURES / "example-signed.json").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(akegf_verify.VerificationError, "只能用于测试"):
            await akegf_verify.verify_document(example, client=Mock())
        with self.assertRaisesRegex(akegf_verify.VerificationError, "缺少签名"):
            await akegf_verify.verify_document(_export(), client=Mock())

    async def test_unreachable_directory(self):
        def handler(request):
            raise httpx.ConnectError("down")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaisesRegex(akegf_verify.VerificationError, "暂时连不上"):
                await akegf_verify.verify_document(_export(signing_key=_PEM), client=client)


class ImportStoreTests(unittest.TestCase):
    def test_import_never_overwrites_and_official_sync_takes_over(self):
        store = EndfieldStore(":memory:")
        try:
            official = RECORDS[1]  # char seq 10
            store.insert_gacha_records([official])
            imported = [replace(r, item_name="导入的名字") for r in RECORDS]
            draws, gifts = store.import_gacha_records(imported)
            self.assertEqual((draws, gifts), (3, 2))  # seq 10 已有，不动
            self.assertEqual(store.import_gacha_records(imported), (0, 0))
            rows = {
                str(row["seq_id"]) + row["item_type"]: (row["item_name"], row["source"])
                for row in store.conn.execute("SELECT * FROM gacha_records")
            }
            self.assertEqual(rows["10角色"], ("莱万汀", "official"))
            self.assertEqual(rows["9角色"], ("导入的名字", "import"))
            # 官方同步遇到导入的那条：照常覆盖并改回 official。
            store.insert_gacha_records([RECORDS[2]])
            row = store.conn.execute("SELECT item_name, source FROM gacha_records WHERE seq_id = '9'").fetchone()
            self.assertEqual(tuple(row), ("管理员", "official"))
            # 导入的抽取计入统计。
            self.assertEqual(store.count_gacha_records(ROLE), 3)  # 4 条抽取里 seq 11 没有 item_id，不进统计
        finally:
            store.close()


class ImportCommandTests(unittest.TestCase):
    def _run(self, *answers, roles=(ROLE,), download=b"", verify_error=None):
        import plugins.endfield.gacha.handlers as gacha_handlers
        from arclet.entari import File, MessageChain
        from plugins.endfield.catalog.commands import parse_command

        store = Mock()
        store.list_roles.return_value = list(roles)
        store.import_gacha_records.side_effect = lambda records: (
            sum(r.kind == "draw" for r in records), sum(r.kind != "draw" for r in records),
        )
        session = AsyncMock()
        fetch = AsyncMock(return_value=download)
        replies = iter(answers)

        async def fake_prompt(_session, _message, timeout=60):
            answer = next(replies)
            if answer == "<file>":
                return MessageChain([File("internal:qq/1/_file/x", title="a.json")])
            return MessageChain(answer)

        verify = AsyncMock(return_value="otae-bot", side_effect=verify_error)
        with patch.object(gacha_handlers, "account_store", store), \
                patch.object(gacha_handlers, "prompt", fake_prompt), \
                patch.object(gacha_handlers, "verify_document", verify), \
                patch.object(gacha_handlers, "download", fetch):
            asyncio.run(gacha_handlers._handle_gacha_import(session, "10001", parse_command("抽卡导入")))
        return [call.args[0] for call in session.send.await_args_list], store, fetch

    def test_signed_file_is_imported_for_bound_roles(self):
        other = replace(ROLE, id=8, role_id="1200999999")
        doc = _export(signing_key=_PEM)
        doc_other = akegf.export_document(
            [akegf.RoleExport(ROLE, RECORDS), akegf.RoleExport(other, RECORDS[:1])],
            signing_key=_PEM, app_version="", timestamp_ms=1780000000123,
        )
        sent, store, fetch = self._run("1", "<file>", download=akegf.dumps(doc_other))
        self.assertEqual(fetch.await_args.args[1], "internal:qq/1/_file/x")
        (summary,) = sent
        self.assertIn("已导入「otae-bot」导出的抽卡记录", summary)
        self.assertIn("管理员（UID ****5678）：新增抽取 4 条、赠礼 2 条", summary)
        self.assertIn("UID ****9999 不是你绑定的角色，已跳过", summary)
        store.import_gacha_records.assert_called_once()
        del doc

    def test_unsigned_and_foreign_files_are_refused(self):
        sent, store, _ = self._run("1", "<file>", download=akegf.dumps(_export()))
        self.assertIn("未签名的 AKEGF v1.1 文件", sent[0])
        stranger = replace(ROLE, role_id="1299999999")
        sent, store, _ = self._run("1", "<file>", roles=(stranger,), download=akegf.dumps(_export(signing_key=_PEM)))
        self.assertIn("都不是你绑定的账号", sent[0])
        store.import_gacha_records.assert_not_called()

    def test_verification_and_format_errors_are_relayed(self):
        sent, store, _ = self._run(
            "1", "<file>", download=akegf.dumps(_export(signing_key=_PEM)),
            verify_error=akegf_verify.VerificationError("签名与文件内容不符"),
        )
        self.assertEqual(sent, ["签名与文件内容不符"])
        sent, _, _ = self._run("1", "<file>", download=b"oops")
        self.assertIn("不是有效的 AKEGF JSON", sent[0])
        store.import_gacha_records.assert_not_called()

    def test_menu_and_missing_file(self):
        self.assertEqual(self._run("3")[0], ["无法识别所选来源，导入已取消。"])
        self.assertEqual(self._run("1", "hello")[0], ["没有收到文件，导入已取消。需要时重新发送 /ef 抽卡导入。"])
