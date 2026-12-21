"""Identity linking contracts, including the Entari command entry point."""

import asyncio
import hashlib
import sqlite3
import sys
import weakref
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType, SimpleNamespace

import pytest

from otae_bot import identity
from otae_bot.config import settings
from otae_bot.identity import IdentityKey, IdentityParticipant, IdentityStore, Link
from otae_bot.identity.registry import IdentityRegistry
from otae_bot.identity.store import CODE_ALPHABET, LinkError
from otae_bot.pipeline.message_log import redact_record
from tests.support.dispatch import run_scenarios


def user(identifier):
    return Link(IdentityKey("platform", "bot", identifier), "test")


@pytest.fixture
def links(tmp_path):
    clock = [1000]
    store = IdentityStore(tmp_path / "links.sqlite3", participants=IdentityRegistry(), clock=lambda: clock[0])
    yield store, clock
    store.close()


def connect(store, issuer, applicant):
    plan = store.preview(applicant, store.generate(issuer))
    store.confirm(plan)
    return plan


def test_codes_are_hashed_rotated_rate_limited_and_expire(links):
    store, clock = links
    owner, guest = user("primary"), user("guest")
    code = store.generate(owner)
    assert len(code) == 8 and set(code) <= set(CODE_ALPHABET)
    with sqlite3.connect(store.path) as db:
        assert db.execute("SELECT code_hash FROM link_codes").fetchone()[0] == hashlib.sha256(code.encode()).hexdigest()
    assert code.encode() not in store.path.read_bytes()
    new = store.generate(owner)
    with pytest.raises(LinkError, match="无效"):
        store.preview(guest, code)
    for _ in range(3):
        with pytest.raises(LinkError, match="无效"):
            store.preview(guest, "notvalid")
    with pytest.raises(LinkError, match="5 次"):
        store.preview(guest, "notvalid")
    with pytest.raises(LinkError, match="5 次"):
        store.preview(guest, new)
    plan = store.preview(user("other"), new)
    clock[0] += 300
    with pytest.raises(LinkError, match="过期"):
        store.confirm(plan)
    assert store.resolve(guest.key) == "guest"
    connect(store, owner, guest)
    assert store.resolve(guest.key) == "primary"


def test_bidirectional_flatten_unlink_and_reject_replays(links):
    store, _ = links
    a, b, c, d = map(user, ("alpha", "bravo", "charlie", "delta"))
    plan = connect(store, a, b)
    with pytest.raises(LinkError):
        store.confirm(plan)
    assert connect(store, c, b).target.primary.key == a.key
    with pytest.raises(LinkError, match="同一"):
        store.preview(c, store.generate(b))
    connect(store, b, d)
    assert store.resolve_many("platform", "bot", ["alpha", "bravo", "charlie", "delta", "other"]) == {"alpha", "other"}
    assert store.resolve(IdentityKey("platform", "another", "bravo")) == "bravo"
    assert store.resolve(IdentityKey("other", "bot", "bravo")) == "bravo"
    with pytest.raises(LinkError):
        store.unlink(b, 1)
    store.unlink(c)
    assert store.resolve(c.key) == "charlie"
    assert store.unlink(a, 1).key == b.key
    assert store.resolve(b.key) == "bravo"
    assert store.resolve(d.key) == "alpha"


def test_unload_releases_expired_modules_and_preserves_reloaded_participants(monkeypatch):
    registry = IdentityRegistry()
    owner = "plugins.demo"
    module = ModuleType(owner + ".handlers")
    registry.register(IdentityParticipant("old", "旧业务", weakref.proxy(module), str, lambda *_: None))
    del module

    current = ModuleType(owner + ".current")
    monkeypatch.setitem(sys.modules, current.__name__, weakref.proxy(current))
    live = IdentityParticipant("live", "当前业务", sys.modules[current.__name__], str, lambda *_: None)
    registry.register(live)
    registry.unregister_owner(owner)
    assert registry.participants() == (live,)

    monkeypatch.delitem(sys.modules, current.__name__)
    registry.unregister_owner(owner)
    assert not registry.participants()

def test_data_priority_and_transaction_rollback(links):
    store, _ = links
    issuer, applicant = user("empty"), user("bound")
    module = ModuleType("plugins.demo")
    calls = []

    def fail(source, target):
        calls.append((source, target))
        raise RuntimeError("failed")

    store.registry.register(IdentityParticipant("demo", "示例", module,
                                                lambda key: "1 个角色" if key == "bound" else "", fail))
    code = store.generate(issuer)
    plan = store.preview(applicant, code)
    assert plan.target.primary.key == applicant.key
    with pytest.raises(RuntimeError):
        store.confirm(plan)
    assert calls == [("empty", "bound")]
    assert store.resolve(issuer.key) == "empty"
    assert store.preview(applicant, code) == plan
    store.registry.unregister_owner(module.__name__)
    assert not store.registry.participants()


def test_only_one_concurrent_confirmation_can_consume_a_code(links):
    store, _ = links
    code = store.generate(user("owner"))
    plans = [store.preview(user(key), code) for key in ("left", "right")]

    def confirm(plan):
        try:
            store.confirm(plan)
        except LinkError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(confirm, plans)) == [False, True]
    assert len(store.status(user("owner")).aliases) == 1


def test_scoped_and_unscoped_resolution_and_management_permissions(links, monkeypatch):
    from otae_bot.groups.features import scope_from_event
    from otae_bot.groups.permissions import can_manage

    store, _ = links
    monkeypatch.setattr(identity, "store", store)
    account = SimpleNamespace(platform="platform", self_id="bot")
    other = SimpleNamespace(platform="platform", self_id="other")
    event = SimpleNamespace(guild=SimpleNamespace(id="group"), user=SimpleNamespace(id="alias"))
    with settings.override({"otae": {"accounts": [{"id": "platform:bot", "user_id_scope": "account"}]}}):
        connect(store, user("root"), user("alias"))
        assert asyncio.run(identity.resolve_user_id(account, "alias")) == "root"
        assert asyncio.run(identity.resolve_user_id(other, "alias")) == "alias"
        assert asyncio.run(identity.resolve_user_ids(account, ["root", "alias"])) == {"root"}
        monkeypatch.setattr(settings.Config, "SUPERUSERS", ["root"])
        assert not asyncio.run(can_manage(account, event, scope_from_event(account, event)))
    assert identity.identity_key(account, "alias") == identity.identity_key(other, "alias")


def test_link_commands_mask_codes_in_inbound_logs():
    for name in ("账号关联", "关联账号", "link"):
        record = {"message": f"[私聊] Alice(abc) -> '/{name} ABCD2345'"}
        redact_record(record)
        assert "ABCD2345" not in record["message"]


def test_link_command_confirmation_and_quoted_hyw_link():
    result = run_scenarios(r"""
from satori import At, Author, Quote, Text
from otae_bot import identity
from otae_bot.config import settings
other = make_account(self_id='second')
async def scenario():
    assert await say('/账号关联') == ['账号关联涉及绑定数据，请私聊机器人使用「/账号关联」。']
    msg = await say([Quote('c', content=[Author('test-bot'), Text('answer')]), Text('/link')], private=True)
    assert len(msg) == 1 and '参考来源' in msg[0]
    first, second = 'user-A-0001', 'user-B-0002'
    generated = await say('/关联账号', user=first, private=True)
    assert len(generated) == 1
    code = generated[0].splitlines()[1]
    for answer in ('取消', '确认'):
        before = len(other.protocol.sent)
        task = asyncio.create_task(say('/link ' + code, user=second, private=True, account=other))
        while len(other.protocol.sent) == before:
            await asyncio.sleep(0.01)
        preview = other.protocol.sent[-1][1]
        assert '请回复「确认」完成关联' in preview and first not in preview and second not in preview
        await say(answer, user=second, private=True, account=other)
        await task
        value = await identity.resolve_user_id(other, second)
        assert value == (first if answer == '确认' else second), value
    status = await say('/账号关联 状态', private=True, user=first)
    assert '1.' in status[0] and second not in status[0]
    assert '用法' in (await say('/账号关联 解除', private=True, user=first))[0]
    assert '已解除' in (await say('/账号关联 解除', private=True, user=second, account=other))[0]
    assert await identity.resolve_user_id(other, second) == second
    # 兼容「确定」作为确认词
    generated2 = await say('/账号关联', user=first, private=True)
    code2 = generated2[0].splitlines()[1]
    before = len(other.protocol.sent)
    task = asyncio.create_task(say('/账号关联 ' + code2, user=second, private=True, account=other))
    while len(other.protocol.sent) == before:
        await asyncio.sleep(0.01)
    await say('确定', user=second, private=True, account=other)
    await task
    assert await identity.resolve_user_id(other, second) == first
    assert '已解除' in (await say('/账号关联 解除', private=True, user=second, account=other))[0]
    assert await identity.resolve_user_id(other, second) == second

with settings.override({'otae': {'accounts': [{'id': 'qq:second', 'user_id_scope': 'account'}]}}):
    run(asyncio.wait_for(scenario(), 15))
print('ALL-OK')
""", timeout=45)
    assert result.returncode == 0 and "ALL-OK" in result.stdout, (result.stdout + result.stderr)[-2400:]


def test_identity_resolve_cache_invalidates_on_confirm_unlink_and_close(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from otae_bot import identity as ident
    from otae_bot.identity.registry import IdentityRegistry

    st = ident.IdentityStore(tmp_path / "id.db", participants=IdentityRegistry())
    monkeypatch.setattr(ident, "store", st)
    bot = SimpleNamespace(platform="chat", self_id="b1")
    try:
        async def run():
            assert await ident.resolve_user_id(bot, "alias") == "alias"
            assert st.resolve_cached(ident.identity_key(bot, "alias")) == "alias"
            issuer = ident.Link(ident.IdentityKey("other", "", "primary"), "main")
            alias = ident.current_link(bot, "alias")
            st.confirm(st.preview(alias, st.generate(issuer)))
            assert st.resolve_cached(ident.identity_key(bot, "alias")) is None
            assert await ident.resolve_user_id(bot, "alias") == "primary"
            assert await ident.resolve_user_ids(bot, ["alias", "other_u"]) == {"primary", "other_u"}
            assert st.resolve_cached(ident.identity_key(bot, "alias")) == "primary"
            st.unlink(alias)
            assert st.resolve_cached(ident.identity_key(bot, "alias")) is None
            assert await ident.resolve_user_id(bot, "alias") == "alias"
            st.close()
            assert st.resolve_cached(ident.identity_key(bot, "alias")) is None

        asyncio.run(run())
    finally:
        st.close()
