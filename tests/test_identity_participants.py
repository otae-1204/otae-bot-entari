"""Linking keeps both games' encrypted bindings and Steam's group membership intact."""

from types import ModuleType

import pytest

from otae_bot.identity import IdentityKey, IdentityParticipant, IdentityStore, Link
from otae_bot.identity.registry import IdentityRegistry
from plugins.arknights.crypto import ArknightsCipher
from plugins.arknights.store import ArknightsStore, RoleCandidate as ArknightsCandidate
from plugins.endfield.account.crypto import CredentialCipher
from plugins.endfield.account.store import EndfieldStore, GachaRecord, RoleCandidate as EndfieldCandidate
from plugins.steamInfo.data_source import BindData
from tests.support.dispatch import run_scenarios


def ef_role(uid, name):
    return EndfieldCandidate("binding", uid, "1", name)


def ak_role(uid, name):
    return ArknightsCandidate(uid, "1", name)


@pytest.mark.parametrize("store_type,cipher_type,role", [
    (EndfieldStore, CredentialCipher, ef_role),
    (ArknightsStore, ArknightsCipher, ak_role),
])
def test_store_merges_by_fingerprint_and_preserves_target_primary(tmp_path, store_type, cipher_type, role):
    db = store_type(tmp_path / "game.db")
    cipher = cipher_type(bytes(32))
    try:
        target = db.bind_roles("main", "shared", [role("1", "target")], cipher)[0]
        db.bind_roles("other", "shared", [role("2", "second")], cipher)
        db.bind_roles("other", "different", [role("3", "third"), role("1", "duplicate")], cipher)
        db.bind_roles("other", "redundant", [role("1", "duplicate")], cipher)
        if store_type is EndfieldStore:
            db.insert_gacha_records([GachaRecord("2", "1", "pool", "卡池", "standard", "seq", 1000,
                                                 "item", "物品", 5, "character")])
        db.merge_user("other", "main")
        db.merge_user("other", "main")
        roles = db.list_roles("main")
        assert db.list_roles("other") == []
        assert [r.nickname for r in roles] == ["target", "second", "third"]
        assert [r.id for r in roles if r.is_primary] == [target.id]
        assert roles[0].credential_id == roles[1].credential_id
        assert db.conn.execute("SELECT COUNT(*) FROM credentials").fetchone()[0] == 2
        assert [db.decrypt_token(r, cipher) for r in roles] == ["shared", "shared", "different"]
        if store_type is EndfieldStore:
            assert db.count_gacha_records(roles[1]) == 1
        db.merge_user("main", "empty")
        assert [r.id for r in db.list_roles("empty") if r.is_primary] == [target.id]
    finally:
        db.close()


def test_participant_failure_rolls_back_both_databases_and_steam_then_allows_retry(tmp_path):
    registry = IdentityRegistry()
    links = IdentityStore(tmp_path / "identity.db", participants=registry)
    ef = EndfieldStore(tmp_path / "ef.db")
    ak = ArknightsStore(tmp_path / "ak.db")
    steam = BindData(tmp_path / "steam.json")
    primary = Link(IdentityKey("chat", "", "main"), "main")
    guest = Link(IdentityKey("chat", "bot", "alias"), "guest")
    try:
        ef.bind_roles("main", "target", [ef_role("111", "main")], CredentialCipher(bytes(32)))
        ef.bind_roles("alias", "other", [ef_role("222", "other")], CredentialCipher(bytes(32)))
        ak.bind_roles("alias", "other", [ak_role("333", "other")], ArknightsCipher(bytes(32)))
        steam.bind_user("group", "alias", "alias", "42")
        for name, db in (("endfield", ef), ("arknights", ak), ("steamInfo", steam)):
            registry.register(IdentityParticipant(name, name, ModuleType(name), lambda _: "已绑定", db.merge_user))

        def fail(source, target):
            raise RuntimeError("last participant failed")

        registry.register(IdentityParticipant("bad", "bad", ModuleType("bad"), lambda _: "", fail))
        code = links.generate(primary)
        with pytest.raises(RuntimeError, match="participant failed"):
            links.confirm(links.preview(guest, code))
        assert links.resolve(guest.key) == "alias"
        assert len(ef.list_roles("main")) == len(ef.list_roles("alias")) == len(ak.list_roles("alias")) == 1
        assert steam.find_user("alias") == BindData(tmp_path / "steam.json").find_user("alias")
        assert steam.find_user("alias")["steam_id"] == "42"
        registry.unregister_owner("bad")
        links.confirm(links.preview(guest, code))
        assert len(ef.list_roles("main")) == 2 and len(ak.list_roles("main")) == 1
        assert not ef.list_roles("alias") and not ak.list_roles("alias")
        assert links.resolve(guest.key) == "main"
        assert steam.find_user("main")["steam_id"] == "42"
        links.unlink(guest)
        assert links.resolve(guest.key) == "alias"
        assert not steam.find_user("alias") and not ef.list_roles("alias") and not ak.list_roles("alias")
    finally:
        links.close()
        ef.close()
        ak.close()


def test_steam_keeps_local_precedence_and_never_copies_a_group_nickname(tmp_path):
    path = tmp_path / "bind.json"
    data = BindData(path)
    data.bind_user("a", "main", "main", "101")
    data.set_nickname("a", "main", "main", "local")
    data.bind_user("a", "alias", "alias", "102")
    data.bind_user("b", "alias", "alias", "103")
    data.merge_user("alias", "main")
    data = BindData(path)
    assert data.get("a", "main")["steam_id"] == "101"
    assert data.get("a", "main")["nickname"] == "local"
    assert data.lookup("b", "main", "alias", cross_group=True)["steam_id"] == "103"
    assert data.lookup("c", "main", "alias", cross_group=True)["nickname"] is None
    assert not data.get_all("c") and not data.find_user("alias")
    data.unbind_user("b", "main", "alias")
    assert data.get_all("a") == ["101"] and not data.get_all("b")


def test_linked_accounts_share_personal_queries_and_both_sign_in_directions():
    result = run_scenarios(r"""
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch
from satori import At, Text
from otae_bot import identity
from otae_bot.config import settings
from plugins.endfield.account.store import RoleCandidate as EFRole
from plugins.arknights.store import RoleCandidate as AKRole

ef = plugin("plugins.endfield.handlers")
ak = plugin("plugins.arknights.handlers")
st = plugin("plugins.steamInfo.handlers")
other = make_account(self_id="bot2", platform="chat2")
main = identity.current_link(default_account, "main-user")
alias = identity.current_link(other, "guest-user")
ef_cipher = ef.CredentialCipher(bytes(32))
ak_cipher = ak.ArknightsCipher(bytes(32))
ef.account_store.bind_roles("main-user", "one", [EFRole("b", "111", "1", "ef")], ef_cipher)
ak._store_instance().bind_roles("guest-user", "two", [AKRole("222", "1", "ak")], ak_cipher)
st.bind_data.bind_user("original-group", "guest-user", "guest-user", "76561198000000001")
code = identity.store.generate(main)
plan = identity.store.preview(alias, code)
assert plan.target.summaries and len(plan.source.summaries) == 2
identity.store.confirm(plan)

async def check():
    with ExitStack() as stack:
        for game, cipher in ((ef, ef_cipher), (ak, ak_cipher)):
            stack.enter_context(patch.object(type(cipher), "from_settings", return_value=cipher))
            stack.enter_context(patch.object(game, "_attendance_png", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(game, "format_attendance_report", return_value=game.__name__))
        stack.enter_context(patch.object(ak, "_client_instance", AsyncMock(return_value=object())))
        ef_sign = stack.enter_context(patch.object(ef, "sign_attendance_roles", AsyncMock()))
        ak_sign = stack.enter_context(patch.object(ak, "sign_roles", AsyncMock()))
        for cmd, account, uid in (("/ef 签到", other, "guest-user"), ("/ak 签到", default_account, "main-user")):
            ef_sign.reset_mock()
            ak_sign.reset_mock()
            sent = await say(cmd, account=account, user=uid, private=True)
            assert len(sent) == 1 and "arknights" in sent[0] and "endfield" in sent[0], sent
            for call in (ef_sign, ak_sign):
                call.assert_awaited_once()
                assert [r.qq_user_id for r in call.await_args.args[-1]] == ["main-user"]
        with patch.object(ef.account_store, "list_roles", return_value=[]) as lookup:
            await say([Text("/ef 影拓 "), At("guest-user")], account=other, user="third")
            lookup.assert_called_once_with("main-user")
        player = dict(background=None, avatar=None, player_name="A", description="", recent_2_week_play_time="", game_data=[])
        with patch.object(st, "get_user_data", AsyncMock(return_value=player)) as lookup, \
             patch.object(st, "_render_image_segment", AsyncMock(return_value=st.Image(src="https://example.test/a.png"))):
            await say([Text("/steaminfo "), At("guest-user")], account=other, group="other-group")
            assert lookup.await_args.args[0] == 76561198000000001
            assert not st.bind_data.get_all("other-group")
        with patch.object(settings.Config, "SUPERUSERS", ["main-user"]):
            denied = await say("/功能 列表", account=other, user="guest-user")
            assert len(denied) == 1 and "权限不足" in denied[0], denied
            denied = await say("/ef 持有率 刷新 全局", account=other, user="guest-user")
            assert len(denied) == 1 and "权限不足" in denied[0], denied

run(check())
print("ALL-OK")
""", timeout=45)
    assert result.returncode == 0 and "ALL-OK" in result.stdout, (result.stdout + result.stderr)[-2400:]
