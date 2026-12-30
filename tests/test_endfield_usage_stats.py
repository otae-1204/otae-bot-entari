"""群内关卡成员使用率:键归一、落库、聚合与批次。"""

from __future__ import annotations

import asyncio
import hashlib
import time

import pytest

import plugins.endfield.handlers as endfield_handlers
import plugins.endfield.usage.handlers as usage_handlers
from plugins.endfield.account.challenge.models import (
    ChallengeMember,
    ChallengeRecord,
    MonumentDungeon,
    MonumentGroup,
    MonumentPayload,
)
from plugins.endfield.account.store import (
    ChallengeRecordMember,
    ChallengeRecordRow,
    EndfieldRole,
    EndfieldStore,
    OperatorCatalogEntry,
)
from plugins.endfield.usage.models import (
    FAMILY_MONUMENT,
    FAMILY_WAR_ECHO,
    UsageOverviewReport,
    UsageStageReport,
)
from plugins.endfield.usage.service import (
    ENDMIN_OPERATOR_KEY,
    UsageResolutionError,
    UsageStatsService,
    OVERVIEW_TEAM_MAX_STAGES,
    UsageUnavailableError,
    build_challenge_records,
    operator_key_for,
)


@pytest.fixture(autouse=True)
def _no_akedata_locale(monkeypatch):
    """refresh_roles 会去 AKEData 取挑战关卡中文对照（最多等 5 秒）；测试不联网。"""

    async def unavailable():
        return None

    monkeypatch.setattr("plugins.endfield.usage.service._challenge_locale", unavailable)


def _role(
    role_id: str, *, server_id: str = "1", qq: str = "10001", server_name: str = ""
) -> EndfieldRole:
    return EndfieldRole(
        id=int(role_id.strip("r") or 1),
        credential_id=1,
        qq_user_id=qq,
        binding_uid="B" + role_id,
        role_id=role_id,
        server_id=server_id,
        nickname="",
        server_name=server_name,
        is_primary=True,
    )


def _catalog() -> list[OperatorCatalogEntry]:
    entries = [
        ("a" * 32, "chr_0002_endmin", "管理员的先锋", 5, "先锋", 1),
        ("b" * 32, "chr_0004_aglina", "安洁莉娜", 6, "术师", 2),
        ("c" * 32, "chr_0005_chen", "陈", 6, "近卫", 3),
        ("d" * 32, "chr_0006_wolf", "狼", 4, "重装", 4),
        (ENDMIN_OPERATOR_KEY, "chr_9000_endmin", "管理员", 6, "近卫", 0),
    ]
    return [
        OperatorCatalogEntry(
            operator_key=key,
            source_id=source,
            name=name,
            rarity=rarity,
            profession=profession,
            sort_order=order,
        )
        for key, source, name, rarity, profession, order in entries
    ]


def _monument_payload(
    *,
    activity_id: str = "g1",
    activity_name: str = "主题一",
    start: int = 0,
    end: int = 0,
    stages: tuple[tuple[str, str, str, tuple[tuple[str, int], ...], int], ...] = (),
) -> MonumentPayload:
    pairs = []
    for stage_id, stage_name, difficulty, members, pass_time in stages:
        dungeon = MonumentDungeon(
            id=stage_id,
            name=stage_name,
            difficulty=difficulty,
            passed=True,
            record=ChallengeRecord(
                members=tuple(
                    ChallengeMember(char_id=char_id) for char_id, _slot in members
                ),
                record_ts=1000 + pass_time,
                pass_time=pass_time,
            ),
        )
        other = MonumentDungeon(id=stage_id + "-n", name=stage_name, difficulty="normal")
        pairs.append((other, dungeon) if difficulty == "hard" else (dungeon, other))
    return MonumentPayload(
        (
            MonumentGroup(
                id=activity_id,
                name=activity_name,
                activity_name=activity_name,
                start_ts=start,
                end_ts=end,
                stages=tuple(pairs),
            ),
        )
    )


def _store(tmp_path) -> EndfieldStore:
    return EndfieldStore(tmp_path / "endfield.db")


def _seed(store: EndfieldStore) -> None:
    store.replace_operator_catalog(_catalog(), "1.5.3")


def _bind(store: EndfieldStore, role: EndfieldRole) -> None:
    """写入绑定行,避免快照被孤儿清理掉。"""
    import time as _time

    now = int(_time.time())
    with store._lock:  # noqa: SLF001 - 测试直接造绑定行,跳过加密流程
        store.conn.execute(
            "INSERT OR IGNORE INTO credentials("
            "id, qq_user_id, token_fingerprint, token_nonce, token_ciphertext,"
            " token_tag, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (role.credential_id, role.qq_user_id, "fp", b"", b"", b"", now, now),
        )
        store.conn.execute(
            "INSERT OR IGNORE INTO roles("
            "credential_id, qq_user_id, binding_uid, role_id, server_id,"
            " nickname, server_name, channel_name, is_primary, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, '', '', '', 1, ?, ?)",
            (
                role.credential_id,
                role.qq_user_id,
                role.binding_uid,
                role.role_id,
                role.server_id,
                now,
                now,
            ),
        )
        store.conn.commit()


def test_operator_key_for_covers_all_forms():
    catalog = {entry.operator_key: entry for entry in _catalog()}
    by_source = {entry.source_id.casefold(): entry for entry in catalog.values()}
    hex_key = "a" * 32
    assert operator_key_for(hex_key, catalog, by_source) == hex_key
    assert operator_key_for("chr_0004_aglina", catalog, by_source) == "b" * 32
    assert operator_key_for("chr_9999_unknown", catalog, by_source) == hashlib.md5(
        "chr_9999_unknown".encode()
    ).hexdigest()
    assert operator_key_for("chr_9000_endmin", catalog, by_source) == ENDMIN_OPERATOR_KEY
    digest = hashlib.md5("chr_9000_endmin".encode()).hexdigest()
    assert operator_key_for(digest, catalog, by_source) == ENDMIN_OPERATOR_KEY


def test_build_challenge_records_maps_members(tmp_path):
    payload = _monument_payload(
        stages=(
            ("s1", "关卡一", "hard", (("chr_0004_aglina", 0), ("chr_0005_chen", 1)), 120),
        )
    )
    rows = build_challenge_records(FAMILY_MONUMENT, payload, _catalog())
    hard = [row for row in rows if row.difficulty == "hard"]
    assert len(hard) == 1
    assert hard[0].stage_id == "s1"
    assert hard[0].pass_time == 120
    assert [member.operator_key for member in hard[0].members] == ["b" * 32, "c" * 32]


def test_build_challenge_records_war_echo_keeps_rotation(tmp_path):
    from plugins.endfield.account.challenge.parsing import parse_war_echoes

    raw = {
        "data": {
            "warEchoes": {
                "seasons": [
                    {
                        "id": "season-1",
                        "name": "错视赛季",
                        "startTs": 100,
                        "endTs": 200,
                        "weeks": [
                            {
                                "id": "week-1",
                                "name": "悲悯之塔",
                                "startTs": 120,
                                "endTs": 180,
                                "dungeonGroups": [
                                    {
                                        "name": "蚀骨回廊",
                                        "cruelDungeon": {
                                            "id": "d1",
                                            "name": "蚀骨回廊",
                                            "isPass": True,
                                            "bestRecord": {
                                                "chars": [{"charId": "chr_0005_chen"}],
                                                "ts": 150,
                                                "passTs": 200,
                                            },
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        }
    }
    rows = build_challenge_records(
        FAMILY_WAR_ECHO, parse_war_echoes(raw, None), _catalog()
    )
    cruel = [row for row in rows if row.difficulty == "cruel"]
    assert len(cruel) == 1
    assert (cruel[0].activity_id, cruel[0].scope_id, cruel[0].stage_id) == (
        "season-1",
        "week-1",
        "d1",
    )
    assert (cruel[0].activity_start_ts, cruel[0].scope_end_ts) == (100, 180)
    assert cruel[0].members[0].operator_key == "c" * 32


class _FakeLocale:
    """只实现使用率用到的两句:文本反查与关卡名。"""

    def text(self, value, default=""):
        return {
            "Cycle of Phantasia Ⅱ": "异想赛季",
            "Season of Phantasia": "异想轮换Ⅱ",
        }.get(str(value), str(value or default))

    def dungeon_text(self, dungeon_id, field_name, fallback=""):
        if str(dungeon_id) == "d1" and field_name == "name":
            return "长刃记录：应龙"
        return self.text(fallback)


def test_history_report_merges_all_periods(tmp_path):
    """历史 = 跨全部期次合并的总使用率，不是一期一行。"""
    store = _store(tmp_path)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    role = _role("r1")
    _bind(store, role)

    def row(activity_id, scope_id, stage_id, ts, end_ts):
        return ChallengeRecordRow(
            activity_id=activity_id,
            activity_name="赛季" + activity_id,
            scope_id=scope_id,
            scope_name="轮换" + scope_id,
            stage_id=stage_id,
            stage_name="关卡" + stage_id,
            difficulty="cruel",
            passed=True,
            record_ts=ts,
            scope_end_ts=end_ts,
            members=(ChallengeRecordMember(0, "b" * 32), ChallengeRecordMember(1, "c" * 32)),
        )

    store.replace_challenge_snapshot(
        "r1",
        "1",
        FAMILY_WAR_ECHO,
        (
            row("1", "1", "s1", 10, 100),
            row("1", "2", "s1", 20, 200),
            row("2", "1", "s2", 30, 300),
        ),
        fetched_at=1000,
    )
    history = service.build_history_report(
        "group", [role], FAMILY_WAR_ECHO, difficulty="cruel"
    )
    assert history.period_count == 3
    # 历史总榜的分母是记录条数（每条最佳记录一支队伍）
    assert history.sample_count == 3
    assert history.recorded_role_count == 1
    # 三期都出现过的干员，次数应该累加
    top = {item.operator_key: item for item in history.operators}
    assert top["b" * 32].used_count == 3
    assert top["b" * 32].usage_rate == 1.0
    assert history.teams and history.teams[0].count == 3
    # entries 仍返回期次清单，但卡片不再逐期渲染
    assert history.entries == ()


def test_history_report_filters_periods_by_name(tmp_path):
    """写期次名只筛期次，不改变「合并成一榜」的口径。"""
    store = _store(tmp_path)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    role = _role("r1")
    _bind(store, role)
    rows = tuple(
        ChallengeRecordRow(
            activity_id=activity_id,
            activity_name=activity_name,
            scope_id="1",
            scope_name="轮换Ⅰ",
            stage_id="s1",
            stage_name="关卡一",
            difficulty="cruel",
            passed=True,
            record_ts=10,
            scope_end_ts=100,
            members=(ChallengeRecordMember(0, "b" * 32),),
        )
        for activity_id, activity_name in (("1", "谵妄赛季"), ("2", "追忆赛季"))
    )
    store.replace_challenge_snapshot("r1", "1", FAMILY_WAR_ECHO, rows, fetched_at=1000)
    only = service.build_history_report(
        "group", [role], FAMILY_WAR_ECHO, difficulty="cruel", terms=("追忆赛季",)
    )
    assert only.period_count == 1
    everything = service.build_history_report(
        "group", [role], FAMILY_WAR_ECHO, difficulty="cruel"
    )
    assert everything.period_count == 2


def test_history_report_personal_mode_uses_the_persons_records(tmp_path):
    """@某人 + 历史：分母是这个人的记录条数，合并几期后比例不超过 100%。"""
    store = _store(tmp_path)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    role = _role("r1")
    _bind(store, role)
    rows = tuple(
        ChallengeRecordRow(
            activity_id=activity_id,
            activity_name=f"赛季{activity_id}",
            scope_id="1",
            scope_name="轮换Ⅰ",
            stage_id="s1",
            stage_name="第一关",
            difficulty="cruel",
            passed=True,
            record_ts=10 + int(activity_id),
            scope_end_ts=100,
            members=(
                ChallengeRecordMember(0, "b" * 32),
                *((ChallengeRecordMember(1, "c" * 32),) if activity_id == "1" else ()),
            ),
        )
        for activity_id in ("1", "2", "3")
    )
    store.replace_challenge_snapshot("r1", "1", FAMILY_WAR_ECHO, rows, fetched_at=1000)
    personal = service.build_history_report(
        "group",
        [role],
        FAMILY_WAR_ECHO,
        difficulty="cruel",
        subject_label="个人统计",
    )
    assert (personal.sample_count, personal.bound_role_count, personal.recorded_role_count) == (3, 1, 1)
    assert personal.period_count == 3
    rates = {item.operator_key: (item.used_count, item.usage_rate) for item in personal.operators}
    assert rates["b" * 32] == (3, 1.0)
    assert rates["c" * 32][0] == 1 and abs(rates["c" * 32][1] - 1 / 3) < 1e-9
    assert all(item.usage_rate <= 1.0 for item in personal.operators)
    assert personal.subject_label == "个人统计"


def test_parse_usage_history_commands():
    from plugins.endfield.catalog.commands import parse_command

    plain = parse_command("影拓 使用率 历史")
    assert (plain.challenge_view, plain.page) == ("usage_history", 1)
    paged = parse_command("回响 使用率 历史 第2页")
    assert paged.error.startswith("使用率不需要页码")
    no_refresh = parse_command("回响 使用率 历史 刷新")
    assert no_refresh.challenge_view == "usage_history"
    assert no_refresh.error.startswith("刷新请用 /ef 使用率 刷新")
    duplicated = parse_command("影拓 使用率 历史 历史")
    assert duplicated.error == "历史选项不可重复输入。"


@pytest.mark.parametrize("text", ["影拓 使用率", "回响 使用率 历史", "使用率 刷新 本群"])
def test_usage_checks_group_capability_before_requiring_credentials(text):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch
    from satori import Member, Role, User
    from plugins.endfield.catalog.commands import parse_command

    bot = SimpleNamespace(platform="chat", self_id="bot", self_info=SimpleNamespace(features=["message.create"]))
    user = User("owner")
    event = SimpleNamespace(user=user, guild=SimpleNamespace(id="group"), member=Member(user, roles=[Role("owner")]))
    session = SimpleNamespace(account=bot, send=AsyncMock())
    command = parse_command(text)
    with patch.object(endfield_handlers.CredentialCipher, "from_settings") as credentials:
        asyncio.run(endfield_handlers._handle_personal_command(session, event, command, bot=bot))
    credentials.assert_not_called()
    assert "当前机器人无法获取群成员列表" in session.send.await_args.args[0]


def test_legacy_challenge_schema_upgrade_keeps_records(tmp_path):
    """老主键的库升级后要保住已有记录,不能整表清空让查询端突然"没有记录"。"""
    import sqlite3

    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE challenge_snapshots (
            role_id TEXT NOT NULL, server_id TEXT NOT NULL, family TEXT NOT NULL,
            fetched_at INTEGER NOT NULL DEFAULT 0, last_attempt_at INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '', failure_count INTEGER NOT NULL DEFAULT 0,
            next_attempt_at INTEGER NOT NULL DEFAULT 0, record_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(role_id, server_id, family)
        );
        CREATE TABLE challenge_records (
            role_id TEXT NOT NULL, server_id TEXT NOT NULL, family TEXT NOT NULL,
            activity_id TEXT NOT NULL DEFAULT '', activity_name TEXT NOT NULL DEFAULT '',
            scope_id TEXT NOT NULL DEFAULT '', scope_name TEXT NOT NULL DEFAULT '',
            stage_id TEXT NOT NULL, stage_name TEXT NOT NULL DEFAULT '',
            difficulty TEXT NOT NULL, passed INTEGER NOT NULL DEFAULT 0,
            record_ts INTEGER NOT NULL DEFAULT 0, pass_time INTEGER NOT NULL DEFAULT 0,
            first_pass_ts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(role_id, server_id, family, stage_id, difficulty)
        );
        CREATE TABLE challenge_record_members (
            role_id TEXT NOT NULL, server_id TEXT NOT NULL, family TEXT NOT NULL,
            stage_id TEXT NOT NULL, difficulty TEXT NOT NULL, slot INTEGER NOT NULL,
            operator_key TEXT NOT NULL, level INTEGER NOT NULL DEFAULT 0,
            potential INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(role_id, server_id, family, stage_id, difficulty, slot)
        );
        INSERT INTO challenge_snapshots VALUES('r1','1','war_echo',123,123,'',0,0,1);
        INSERT INTO challenge_records VALUES(
            'r1','1','war_echo','s1','谵妄赛季','k1','谵妄轮换Ⅱ','d1','野性旧事','cruel',1,100,200,0
        );
        """
    )
    con.commit()
    con.close()

    store = EndfieldStore(path)
    stages = store.list_challenge_stage_rows(FAMILY_WAR_ECHO, {("r1", "1")})
    assert [item.stage_name for item in stages] == ["野性旧事"]
    # 成员表重建后为空,快照被标成过期好让下一批立刻重抓
    assert store.list_challenge_member_rows(FAMILY_WAR_ECHO, {("r1", "1")}) == []
    snapshots = store.list_challenge_snapshots(family=FAMILY_WAR_ECHO)
    assert [(item.fetched_at, item.next_attempt_at) for item in snapshots] == [(0, 0)]


def test_stage_name_drops_repeated_difficulty_suffix():
    from plugins.endfield.usage.service import _strip_difficulty

    assert _strip_difficulty("野性旧事·残酷", "cruel") == "野性旧事"
    assert _strip_difficulty("白刃穿水·困难", "hard") == "白刃穿水"
    assert _strip_difficulty("死兽鸣吼·普通", "normal") == "死兽鸣吼"
    # 名字本身就是难度词时不要削成空串
    assert _strip_difficulty("残酷", "cruel") == "残酷"


def test_report_translates_stored_english_names(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    row = ChallengeRecordRow(
        activity_id="s1",
        activity_name="Cycle of Phantasia Ⅱ",
        scope_id="w1",
        scope_name="Season of Phantasia",
        stage_id="d1",
        stage_name="Glaiver File: Yinglung",
        difficulty="cruel",
        passed=True,
        record_ts=10,
        pass_time=200,
        members=(ChallengeRecordMember(0, "b" * 32),),
    )
    store.replace_challenge_snapshot("r1", "1", FAMILY_WAR_ECHO, (row,), fetched_at=1000)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    roles = [_role("r1")]
    raw = service.build_report("group", roles, FAMILY_WAR_ECHO)
    assert raw.activity_name == "Cycle of Phantasia Ⅱ"
    localized = service.build_report(
        "group", roles, FAMILY_WAR_ECHO, locale=_FakeLocale()
    )
    assert localized.activity_name == "异想赛季"
    assert localized.scope_name == "异想轮换Ⅱ"
    assert localized.stages[0].stage_name == "长刃记录：应龙"


def test_usage_counts_same_uid_on_different_servers_separately(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    roles = [_role("r1"), _role("r1", server_id="2", server_name="亞洲"), _role("r1", server_id="3")]
    for role in roles:
        store.replace_challenge_snapshot(
            role.role_id, role.server_id, FAMILY_MONUMENT,
            [_overview_row("s1", ("b" * 32,))], fetched_at=1000,
        )
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    report = service.build_stage_report("group", roles, FAMILY_MONUMENT)
    assert report.regions == ("cn", "asia", "americas_europe")
    assert report.sample_count == report.bound_role_count == 3
    assert report.operators[0].used_count == 3


@pytest.mark.parametrize(("first", "second"), [("1", "2"), ("2", "3"), ("1", "3")])
def test_cross_region_periods_match_only_when_times_and_stage_agree(tmp_path, first, second):
    from dataclasses import replace

    store = _store(tmp_path)
    _seed(store)
    roles = [_role("r1", server_id=first), _role("r2", server_id=second)]
    row = replace(_overview_row("stage", ("b" * 32,)), activity_start_ts=100, activity_end_ts=200)
    store.replace_challenge_snapshot("r1", first, FAMILY_MONUMENT, [row], fetched_at=150)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    for revision, (start, end, expected) in enumerate(((100, 200, 2), (1, 99, 1))):
        other = replace(row, activity_id="other", activity_start_ts=start, activity_end_ts=end)
        store.replace_challenge_snapshot("r2", second, FAMILY_MONUMENT, [other], fetched_at=150 + revision)
        assert service.build_stage_report("group", roles, FAMILY_MONUMENT, now=150).sample_count == expected


@pytest.mark.parametrize("family", [FAMILY_MONUMENT, FAMILY_WAR_ECHO])
def test_same_period_includes_finished_servers_but_not_upcoming_ones(tmp_path, family):
    from dataclasses import replace

    store = _store(tmp_path)
    _seed(store)
    roles = [_role("r1", server_id=server) for server in ("1", "3")]
    row = _overview_row("stage", ("b" * 32,))
    for role, start in zip(roles, (100, 150)):
        if family == FAMILY_MONUMENT:
            entry = replace(row, activity_start_ts=start, activity_end_ts=start + 100)
        else:
            entry = replace(
                row, activity_start_ts=50, activity_end_ts=300, difficulty="cruel",
                scope_id="w1", scope_name="轮换一", scope_start_ts=start, scope_end_ts=start + 100,
            )
        store.replace_challenge_snapshot(role.role_id, role.server_id, family, [entry], fetched_at=300)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    for now, samples in ((125, 1), (150, 2), (225, 2), (275, 2)):
        assert service.build_stage_report("group", roles, family, now=now).sample_count == samples
    assert service.build_history_report("group", roles, family, now=125).sample_count == 2


def test_snapshot_write_is_stale_safe(tmp_path):
    store = _store(tmp_path)
    row = ChallengeRecordRow(
        activity_id="g1",
        activity_name="主题一",
        scope_id="",
        scope_name="",
        stage_id="s1",
        stage_name="关卡一",
        difficulty="hard",
        passed=True,
        record_ts=10,
        pass_time=100,
        members=(ChallengeRecordMember(0, "b" * 32),),
    )
    assert store.replace_challenge_snapshot("r1", "1", FAMILY_MONUMENT, [row], fetched_at=200)
    assert not store.replace_challenge_snapshot("r1", "1", FAMILY_MONUMENT, [row], fetched_at=100)
    state = store.list_challenge_snapshots([("r1", "1")], family=FAMILY_MONUMENT)
    assert state[0].fetched_at == 200
    assert len(store.list_challenge_member_rows(FAMILY_MONUMENT)) == 1


def test_stage_report_uses_recorded_samples_only(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    roles = [_role("r1"), _role("r2", qq="10002"), _role("r3", qq="10003")]
    now = int(time.time())
    rows = [
        ChallengeRecordRow(
            activity_id="g1",
            activity_name="主题一",
            stage_id="s1",
            stage_name="关卡一",
            difficulty="hard",
            passed=True,
            record_ts=now,
            pass_time=120,
            activity_start_ts=now - 3600,
            activity_end_ts=now + 3600,
            members=(ChallengeRecordMember(0, "b" * 32), ChallengeRecordMember(1, "c" * 32)),
        ),
        ChallengeRecordRow(
            activity_id="g1",
            activity_name="主题一",
            stage_id="s1",
            stage_name="关卡一",
            difficulty="hard",
            passed=True,
            record_ts=now,
            pass_time=140,
            activity_start_ts=now - 3600,
            activity_end_ts=now + 3600,
            members=(ChallengeRecordMember(0, "b" * 32),),
        ),
    ]
    store.replace_challenge_snapshot("r1", "1", FAMILY_MONUMENT, [rows[0]], fetched_at=now)
    store.replace_challenge_snapshot("r2", "1", FAMILY_MONUMENT, [rows[1]], fetched_at=now)

    report = service.build_stage_report("group", roles, FAMILY_MONUMENT, now=now)
    assert report.sample_count == 2
    assert report.bound_role_count == 3
    assert report.coverage == pytest.approx(2 / 3)
    assert report.insufficient is True
    top = report.operators[0]
    assert top.operator_key == "b" * 32
    assert top.used_count == 2
    assert top.usage_rate == pytest.approx(1.0)
    assert report.teams[0].count == 1
    assert report.teams[0].avg_pass_time == 120
    assert report.teams[1].avg_pass_time == 140


def test_insufficient_threshold_and_empty_scope(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    with pytest.raises(UsageUnavailableError):
        service.build_stage_report("group", [_role("r1")], FAMILY_MONUMENT)
    payload = _monument_payload(
        stages=(
            ("s1", "关卡一", "hard", (("chr_0004_aglina", 0),), 100),
        )
    )
    rows = build_challenge_records(FAMILY_MONUMENT, payload, _catalog())
    for role_id in ("r1", "r2", "r3"):
        store.replace_challenge_snapshot(role_id, "1", FAMILY_MONUMENT, rows, fetched_at=1000)
    report = service.build_stage_report("group", [_role(r) for r in ("r1", "r2", "r3")], FAMILY_MONUMENT)
    assert report.sample_count == 3
    assert report.insufficient is False


def test_difficulty_isolation_and_unknown_stage(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    rows = [
        ChallengeRecordRow(
            activity_id="g1",
            activity_name="主题一",
            stage_id="s1",
            stage_name="关卡一",
            difficulty="hard",
            passed=True,
            record_ts=10,
            pass_time=100,
            members=(ChallengeRecordMember(0, "b" * 32),),
        ),
        ChallengeRecordRow(
            activity_id="g1",
            activity_name="主题一",
            stage_id="s1",
            stage_name="关卡一",
            difficulty="normal",
            passed=True,
            record_ts=10,
            pass_time=90,
            members=(ChallengeRecordMember(0, "c" * 32),),
        ),
    ]
    store.replace_challenge_snapshot("r1", "1", FAMILY_MONUMENT, rows, fetched_at=1000)
    roles = [_role("r1")]
    hard = service.build_stage_report("group", roles, FAMILY_MONUMENT)
    normal = service.build_stage_report("group", roles, FAMILY_MONUMENT, difficulty="normal")
    assert hard.operators[0].operator_key == "b" * 32
    assert normal.operators[0].operator_key == "c" * 32
    with pytest.raises(UsageResolutionError):
        service.build_stage_report("group", roles, FAMILY_MONUMENT, terms=("不存在的关卡",))


def test_usage_for_mentioned_member_skips_group_listing_and_limits_role_lookup():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch
    from satori import At
    from plugins.endfield.catalog.commands import parse_command

    bot = SimpleNamespace(platform="chat", self_id="bot", self_info=SimpleNamespace(features=["message.create"]))
    event = SimpleNamespace(user=SimpleNamespace(id="viewer"), guild=SimpleNamespace(id="group"),
                            content=[At("bot"), At("member-A")])
    session = SimpleNamespace(account=bot, send=AsyncMock())
    command = parse_command("回响 使用率")
    with patch.object(usage_handlers.account_store, "list_all_roles", return_value=[]) as roles:
        asyncio.run(usage_handlers._handle_usage_stats(session, event, command, bot=bot))
        roles.assert_called_once_with(["member-A"])
        session.send.assert_awaited_once_with("该群友暂未绑定终末地账号，无法查询使用率。")
        event.content = []
        with patch.object(usage_handlers, "group_stat_members", AsyncMock(return_value=({"other"}, True))):
            asyncio.run(usage_handlers._handle_usage_stats(session, event, command, bot=bot))
        assert "本群暂未找到曾互动且已绑定终末地账号的成员" in session.send.await_args.args[0]
        assert "/ef 回响 使用率 全局" in session.send.await_args.args[0]
        roles.assert_called_with({"other"})


def test_parse_usage_commands():
    from plugins.endfield.catalog.commands import parse_command

    plain = parse_command("影拓 使用率")
    assert (plain.action, plain.challenge_kind, plain.challenge_view) == (
        "challenge",
        "monument",
        "usage",
    )
    assert plain.challenge_terms == ()
    assert plain.scope == "auto"

    detail = parse_command("回响 使用率 错视赛季 悲悯之塔 残酷 全局")
    assert detail.challenge_kind == "war_echo"
    assert detail.challenge_terms == ("错视赛季", "悲悯之塔")
    assert detail.challenge_difficulty == "cruel"
    assert detail.scope == "global"

    # 刷新已收成统一二级入口：不带玩法前缀，两族一起刷。
    refresh = parse_command("使用率 刷新 本群")
    assert refresh.challenge_view == "usage_refresh"
    assert refresh.challenge_kind == ""
    assert refresh.scope == "group"

    duplicate = parse_command("使用率 刷新 刷新")
    assert duplicate.error == "刷新选项不可重复输入。"

    # 旧写法不再承担刷新，改成指路文案。
    legacy = parse_command("影拓 使用率 刷新")
    assert legacy.challenge_view == "usage"
    assert legacy.error.startswith("刷新请用 /ef 使用率 刷新")
    legacy_echo = parse_command("回响 使用率 刷新 群内")
    assert legacy_echo.error.startswith("刷新请用 /ef 使用率 刷新")

    scoped = parse_command("影拓 使用率 群内 全局")
    assert scoped.error == "统计范围仅可指定一次。"


def test_build_report_routes_terms_to_stage_or_overview(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    rows = [
        ChallengeRecordRow(
            activity_id="g1",
            activity_name="主题一",
            stage_id="s1",
            stage_name="关卡一",
            difficulty="hard",
            passed=True,
            record_ts=10,
            pass_time=100,
            members=(ChallengeRecordMember(0, "b" * 32),),
        ),
        ChallengeRecordRow(
            activity_id="g1",
            activity_name="主题一",
            stage_id="s2",
            stage_name="关卡二",
            difficulty="hard",
            passed=True,
            record_ts=10,
            pass_time=100,
            members=(ChallengeRecordMember(0, "c" * 32),),
        ),
    ]
    store.replace_challenge_snapshot("r1", "1", FAMILY_MONUMENT, rows, fetched_at=1000)
    roles = [_role("r1")]
    assert isinstance(service.build_report("group", roles, FAMILY_MONUMENT), UsageOverviewReport)
    by_activity = service.build_report("group", roles, FAMILY_MONUMENT, terms=("主题一",))
    assert isinstance(by_activity, UsageOverviewReport)
    by_stage = service.build_report("group", roles, FAMILY_MONUMENT, terms=("主题一", "关卡二"))
    assert isinstance(by_stage, UsageStageReport)
    assert by_stage.stage_name == "关卡二"


def test_same_stage_in_two_rotations_keeps_both(tmp_path):
    """官方会在不同赛季/轮换复用同一个关卡 id,主键漏了 activity/scope 就会互相覆盖。"""
    store = _store(tmp_path)
    _seed(store)

    def row(activity_id, scope_id, stage_id, stage_name, record_ts):
        return ChallengeRecordRow(
            activity_id=activity_id,
            activity_name="赛季" + activity_id,
            scope_id=scope_id,
            scope_name="轮换" + scope_id,
            stage_id=stage_id,
            stage_name=stage_name,
            difficulty="cruel",
            passed=True,
            record_ts=record_ts,
            pass_time=200,
            members=(ChallengeRecordMember(0, "b" * 32),),
        )

    shared = "s" * 32
    store.replace_challenge_snapshot(
        "r1",
        "1",
        FAMILY_WAR_ECHO,
        (
            row("1", "1", shared, "复用的关", 10),
            row("1", "1", "u" * 32, "只在一轮", 11),
            row("1", "2", shared, "复用的关", 12),
            row("1", "2", "v" * 32, "只在二轮", 13),
            row("2", "2", shared, "复用的关", 14),
        ),
        fetched_at=1000,
    )
    rows = store.list_challenge_stage_rows(
        FAMILY_WAR_ECHO, {("r1", "1")}
    )
    identities = {(item.activity_id, item.scope_id, item.stage_id) for item in rows}
    assert len(identities) == 5
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    overview = service.build_report(
        "group", [_role("r1")], FAMILY_WAR_ECHO, terms=("赛季1", "轮换2")
    )
    assert {stage.stage_name for stage in overview.stages} == {"复用的关", "只在二轮"}


def test_overview_keeps_stages_without_records(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    played = ChallengeRecordRow(
        activity_id="w1",
        activity_name="异想赛季",
        scope_id="k1",
        scope_name="异想轮换Ⅱ",
        stage_id="d1",
        stage_name="长刃记录：应龙",
        difficulty="cruel",
        passed=True,
        record_ts=100,
        pass_time=200,
        members=(ChallengeRecordMember(0, "b" * 32),),
    )
    untouched = ChallengeRecordRow(
        activity_id="w1",
        activity_name="异想赛季",
        scope_id="k1",
        scope_name="异想轮换Ⅱ",
        stage_id="d2",
        stage_name="无声回廊",
        difficulty="cruel",
        passed=False,
    )
    store.replace_challenge_snapshot(
        "r1", "1", FAMILY_WAR_ECHO, (played, untouched), fetched_at=1000
    )
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    roles = [_role("r1")]
    overview = service.build_report("group", roles, FAMILY_WAR_ECHO)
    assert [stage.stage_id for stage in overview.stages] == ["d1", "d2"]
    assert overview.stages[0].sample_count == 1
    assert overview.stages[1].sample_count == 0
    assert overview.stages[1].insufficient is True
    single = service.build_report(
        "group", roles, FAMILY_WAR_ECHO, terms=("无声回廊",)
    )
    assert isinstance(single, UsageStageReport)
    assert single.sample_count == 0
    assert single.insufficient is True


def test_overview_lists_each_stage(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    rows = [
        ChallengeRecordRow(
            activity_id="g1",
            activity_name="主题一",
            stage_id="s1",
            stage_name="关卡一",
            difficulty="hard",
            passed=True,
            record_ts=10,
            pass_time=100,
            members=(ChallengeRecordMember(0, "b" * 32),),
        ),
        ChallengeRecordRow(
            activity_id="g1",
            activity_name="主题一",
            stage_id="s2",
            stage_name="关卡二",
            difficulty="hard",
            passed=True,
            record_ts=10,
            pass_time=100,
            members=(ChallengeRecordMember(0, "c" * 32),),
        ),
    ]
    store.replace_challenge_snapshot("r1", "1", FAMILY_MONUMENT, rows, fetched_at=1000)
    overview = service.build_overview_report("group", [_role("r1")], FAMILY_MONUMENT)
    assert [stage.stage_name for stage in overview.stages] == ["关卡一", "关卡二"]
    assert all(stage.insufficient for stage in overview.stages)
    # 对照表要每关全部干员的使用率，不止前 3 名。
    assert [[op.name for op in stage.operators] for stage in overview.stages] == [["安洁莉娜"], ["陈"]]
    assert overview.stages[0].leads == overview.stages[0].operators[:3]
    # @群友 查总览：表头标签要写「个人统计」，样本少的关卡也不隐藏。
    personal = service.build_report(
        "group", [_role("r1")], FAMILY_MONUMENT, subject_label="个人统计"
    )
    assert isinstance(personal, UsageOverviewReport)
    assert personal.subject_label == "个人统计"
    assert not any(stage.insufficient for stage in personal.stages)


class _StubClient:
    def __init__(self, payload: dict, *, error: Exception | None = None):
        self.payload = payload
        self.error = error
        self.calls = 0

    async def indie_hard(self, token, role):
        self.calls += 1
        if self.error:
            raise self.error
        return self.payload

    async def war_echoes(self, token, role):
        self.calls += 1
        return {}


def test_refresh_writes_snapshot_and_records_failure(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    raw = {
        "data": {
            "indieHard": {
                "indieHardGroups": [
                    {
                        "id": "g1",
                        "name": "主题一",
                        "activityName": "主题一",
                        "activityStartTs": 1,
                        "activityEndTs": 2,
                        "dungeonGroups": [
                            {
                                "normalDungeon": {"id": "s1", "name": "关卡一", "isPass": True},
                                "hardDungeon": {
                                    "id": "s1",
                                    "name": "关卡一",
                                    "isPass": True,
                                    "bestRecord": {
                                        "chars": [{"charId": "chr_0004_aglina"}],
                                        "ts": 1000,
                                        "passTs": 120,
                                    },
                                },
                            }
                        ],
                    }
                ]
            }
        }
    }
    _bind(store, _role("r1"))
    _bind(store, _role("r2", qq="10002"))
    service = UsageStatsService(store, _StubClient(raw), batch_size=4)
    store.decrypt_token = lambda role, cipher: "token"  # type: ignore[assignment]
    result = asyncio.run(
        service.refresh_roles([_role("r1")], cipher=None, force=True)  # type: ignore[arg-type]
    )
    assert result.succeeded == 2
    assert store.list_challenge_member_rows(FAMILY_MONUMENT)

    store.decrypt_token = lambda role, cipher: "token"  # type: ignore[assignment]
    from plugins.endfield.account.client import EndfieldAPIError

    failing = UsageStatsService(store, _StubClient({}, error=EndfieldAPIError("查询", code="405")))
    failed = asyncio.run(
        failing.refresh_roles([_role("r2", qq="10002")], cipher=None, force=True)  # type: ignore[arg-type]
    )
    # 影拓走 _StubClient.indie_hard(抛 405),战争回响仍返回空响应,所以一失败一成功。
    assert (failed.failed, failed.succeeded) == (1, 1)
    state = store.list_challenge_snapshots([("r2", "1")], family=FAMILY_MONUMENT)[0]
    assert state.failure_count == 1
    assert state.next_attempt_at > 0


def test_skport_cooldown_does_not_stop_cn_challenge_refresh(tmp_path):
    from plugins.endfield.account.client import EndfieldAPIError

    class Client(_StubClient):
        async def indie_hard(self, token, role):
            if role.server_id == "2":
                raise EndfieldAPIError("社区请求", "429")
            return {"indieHardGroups": []}

    store = _store(tmp_path)
    roles = [_role("r1", server_id="2"), _role("r2", qq="10002")]
    for role in roles:
        _bind(store, role)
    store.decrypt_token = lambda role, cipher: "test-token"  # type: ignore[assignment]
    service = UsageStatsService(store, Client({}), concurrency=1, systemic_failure_threshold=1)
    result = asyncio.run(service.refresh_roles(roles, cipher=None))  # type: ignore[arg-type]
    assert (result.succeeded, result.failed, result.skipped) == (2, 1, 1)
    assert {row.server_id for row in store.list_challenge_snapshots([("r2", "1")])} == {"1"}


def test_failed_refresh_preserves_last_confirmed_record_until_explicit_empty_list(tmp_path):
    from plugins.endfield.account.client import EndfieldAPIError

    store = _store(tmp_path)
    _seed(store)
    role = _role("r1", server_id="2")
    _bind(store, role)
    store.decrypt_token = lambda role, cipher: "token"  # type: ignore[assignment]
    store.replace_challenge_snapshot(
        role.role_id, role.server_id, FAMILY_MONUMENT, [_overview_row("stage", ("b" * 32,))], fetched_at=100,
    )
    client = _StubClient({}, error=EndfieldAPIError("查询影拓丰碑"))
    service = UsageStatsService(store, client)
    asyncio.run(service.refresh_roles([role], cipher=None, now=200))  # type: ignore[arg-type]
    report = service.build_stage_report("group", [role], FAMILY_MONUMENT, now=200)
    assert (report.sample_count, report.snapshot_updated_at) == (1, 100)
    asyncio.run(service.persist_raw(role, FAMILY_MONUMENT, {"indieHardGroups": []}, fetched_at=300))
    assert not service.has_records([role], FAMILY_MONUMENT)


def test_expired_login_backs_off_for_hours(tmp_path):
    """A rejected grant (code 3) is a credential problem: hours of backoff, not minutes."""
    from plugins.endfield.account.client import EndfieldAPIError
    from plugins.endfield.usage.service import AUTH_RETRY_BASE_SECONDS

    store = _store(tmp_path)
    _seed(store)
    _bind(store, _role("r3", qq="10003"))
    store.decrypt_token = lambda role, cipher: "token"  # type: ignore[assignment]
    service = UsageStatsService(store, _StubClient({}, error=EndfieldAPIError("账号授权", code="3")))
    now = 1_800_000_000
    result = asyncio.run(
        service.refresh_roles([_role("r3", qq="10003")], cipher=None, force=True, now=now)  # type: ignore[arg-type]
    )
    assert result.failed == 1
    state = store.list_challenge_snapshots([("r3", "1")], family=FAMILY_MONUMENT)[0]
    assert state.last_error == "auth:凭据失效"
    assert state.next_attempt_at - now >= AUTH_RETRY_BASE_SECONDS


def test_ladder_theme_top_tiers_are_recorded_and_are_the_default_view(tmp_path):
    """暴君武装 (ladder): each boss's highest key tier becomes a stage labelled by its tier, 「Lv Ⅷ」 (as a classic theme counts only its
    苦难), and the current-theme overview uses them instead of falling back to an older classic theme (prod 12-07:
    使用率 showed 深林呓语)."""
    from plugins.endfield.account.challenge.parsing import parse_monument
    from tests.test_endfield_monument_ladder import _payload

    raw = _payload()
    ladder_raw, old_raw = raw["indieHardGroups"]
    ladder_raw.update(activityStartTs="1796000000", activityEndTs="1799000000")
    old_raw.update(activityStartTs="1790000000", activityEndTs="1792000000")
    for boss in ladder_raw["dungeonGroups"]:
        for tier in boss["dungeons"]:
            if tier["bestRecord"]:
                tier["bestRecord"]["chars"] = [{"charId": "chr_0004_aglina", "level": 90, "potentialLevel": 1}]
    rows = build_challenge_records(FAMILY_MONUMENT, parse_monument(raw), _catalog())
    ladder_rows = [row for row in rows if row.activity_id == "ladder"]
    assert {row.difficulty for row in ladder_rows} == {"ladder"}
    assert [row.stage_name for row in ladder_rows] == ["凶行揭明·三位一体Ⅷ", "凶行揭明·聂菲斯Ⅷ"]
    assert ladder_rows[0].members and not ladder_rows[1].members  # 聂菲斯 is cleared up to Ⅳ only

    store = _store(tmp_path)
    _seed(store)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    store.replace_challenge_snapshot("r1", "1", FAMILY_MONUMENT, rows, fetched_at=1000)
    report = service.build_report("group", [_role("r1")], FAMILY_MONUMENT, now=1797500000)
    assert isinstance(report, UsageOverviewReport)
    assert (report.activity_name, report.difficulty_label) == ("暴君武装", "Lv Ⅷ")
    assert [stage.stage_name for stage in report.stages] == ["凶行揭明·三位一体Ⅷ", "凶行揭明·聂菲斯Ⅷ"]
    old = service.build_report("group", [_role("r1")], FAMILY_MONUMENT, terms=("深林呓语",), now=1797500000)
    assert old.difficulty == "hard"


def test_ladder_theme_without_key_tiers_records_the_highest_tier_with_a_record():
    from plugins.endfield.account.challenge.parsing import parse_monument
    from tests.test_endfield_monument_ladder import _payload

    raw = _payload()
    for boss in raw["indieHardGroups"][0]["dungeonGroups"]:
        boss["keyDifficultyLevels"] = []
        for tier in boss["dungeons"]:
            if tier["bestRecord"]:
                tier["bestRecord"]["chars"] = [{"charId": "chr_0004_aglina", "level": 90, "potentialLevel": 1}]
    rows = [row for row in build_challenge_records(FAMILY_MONUMENT, parse_monument(raw), _catalog())
            if row.activity_id == "ladder"]
    assert len(rows) == 2 and rows[0].stage_name.endswith("三位一体Ⅷ")
    assert all(row.members for row in rows)


def _overview_row(stage_id: str, members: tuple[str, ...]) -> ChallengeRecordRow:
    return ChallengeRecordRow(
        activity_id="g1",
        activity_name="主题一",
        stage_id=stage_id,
        stage_name=f"关卡{stage_id}",
        difficulty="hard",
        passed=True,
        record_ts=10,
        pass_time=100,
        members=tuple(ChallengeRecordMember(slot, key) for slot, key in enumerate(members)),
    )


def test_overview_of_few_stages_carries_each_stages_teams(tmp_path):
    store = _store(tmp_path)
    _seed(store)
    service = UsageStatsService(store, client=None)  # type: ignore[arg-type]
    roles = [_role(f"r{index}") for index in range(1, 5)]
    team_a, team_b = ("b" * 32, "c" * 32), ("d" * 32,)
    for index, role in enumerate(roles):
        rows = [_overview_row("1", team_a if index < 3 else team_b), _overview_row("2", team_b)]
        store.replace_challenge_snapshot(role.role_id, "1", FAMILY_MONUMENT, rows, fetched_at=1000)
    overview = service.build_overview_report("group", roles, FAMILY_MONUMENT)
    first, second = overview.stages
    # The same teams the stage card shows.
    stage = service.build_report("group", roles, FAMILY_MONUMENT, terms=("关卡1",))
    assert isinstance(stage, UsageStageReport)
    assert first.teams == stage.teams and first.team_combo_total == stage.team_combo_total == 2
    assert [(team.count, [item.name for item in team.members]) for team in first.teams] == [
        (3, ["安洁莉娜", "陈"]), (1, ["狼"])]
    assert first.teams[0].rate == 0.75
    assert [team.count for team in second.teams] == [4]

    # More stages than OVERVIEW_TEAM_MAX_STAGES: the table alone, no teams worked out.
    for role in roles:
        rows = [_overview_row(str(stage_id), team_a) for stage_id in range(1, OVERVIEW_TEAM_MAX_STAGES + 2)]
        store.replace_challenge_snapshot(role.role_id, "1", FAMILY_MONUMENT, rows, fetched_at=2000)
    many = service.build_overview_report("group", roles, FAMILY_MONUMENT)
    assert len(many.stages) == OVERVIEW_TEAM_MAX_STAGES + 1
    assert not any(stage.teams for stage in many.stages)


def test_ladder_difficulty_label_is_the_shared_tier():
    from plugins.endfield.usage.models import difficulty_label

    assert difficulty_label("ladder", ("凶行揭明·三位一体Ⅷ", "凶行揭明·聂菲斯Ⅷ")) == "Lv Ⅷ"
    assert difficulty_label("ladder", ("凶行揭明·三位一体Ⅷ", "凶行揭明·聂菲斯Ⅴ")) == "阶梯"
    assert difficulty_label("ladder") == "阶梯"
    assert difficulty_label("hard", ("受缚之影·苦难",)) == "困难"
