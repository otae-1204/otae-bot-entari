"""终末地抽卡记录 AKEGF 导出：签名与官方示例互通、档案过 schema、导出指令流程。"""

from __future__ import annotations

import asyncio
import base64
import json
import types
import unittest
from pathlib import Path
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
