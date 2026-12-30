from __future__ import annotations

import asyncio
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import plugins.endfield.ownership.handlers as ownership_handlers
import plugins.endfield.handlers as endfield_plugin
from loguru import logger
from satori.model import IterablePageResult, PageResult
from plugins.endfield.account.client import EndfieldAPIError
from plugins.endfield.account.crypto import CredentialCipher
from plugins.endfield.account.store import (
    EndfieldStore,
    OperatorCatalogEntry,
    OperatorSnapshotMember,
    RoleCandidate,
)
from plugins.endfield.catalog.commands import parse_command
from plugins.endfield.ownership.service import (
    CATALOG_MAPPING_REVISION,
    GroupMemberListError,
    OwnershipRefreshIssue,
    OwnershipRefreshResult,
    OwnershipStatsService,
    build_operator_catalog,
    collect_group_member_ids,
    parse_operator_snapshot,
)


NOW = 2_000_000


def _catalog() -> tuple[OperatorCatalogEntry, ...]:
    return (
        OperatorCatalogEntry("op-a", "chr_a", "甲", 6, "先锋", 1, version="v1"),
        OperatorCatalogEntry("op-b", "chr_b", "乙", 6, "先锋", 2, version="v1"),
        OperatorCatalogEntry("op-c", "chr_c", "丙", 5, "术师", 3, version="v1"),
    )


def _roster(potential: int = 1) -> dict:
    """card_detail 的最小完整花名册：只有干员 op-a。"""
    return {
        "base": {"charNum": 1, "saveTime": NOW},
        "chars": [{"charData": {"id": "op-a"}, "potentialLevel": potential}],
    }


class _RecordingSession:
    def __init__(self):
        self.sent = []

    async def send(self, message):
        self.sent.append(message)


def _ownership_reply(handler, *args, **kwargs):
    """Run one handler with a recording session and return its single reply."""
    session = _RecordingSession()
    asyncio.run(handler(session, *args, **kwargs))
    assert len(session.sent) == 1, session.sent
    return session.sent[0]


class _RosterClient:
    """按调用顺序记录 token 与角色；``raise_for(token, call)`` 返回异常就抛出，否则回 op-a 花名册。"""

    def __init__(self, *, raise_for=None, potential: int = 1):
        self.raise_for = raise_for
        self.potential = potential
        self.tokens: list[str] = []
        self.roles: list[str] = []

    @property
    def calls(self) -> int:
        return len(self.tokens)

    async def card_detail(self, token, role):
        self.tokens.append(token)
        self.roles.append(role.role_id)
        error = self.raise_for(token, self.calls) if self.raise_for else None
        if error is not None:
            raise error
        return _roster(self.potential)


class OwnershipCommandParserTests(unittest.TestCase):
    def test_aliases_defaults_and_swappable_refresh_scope(self):
        for alias in ("持有率", "干员占比", "干员统计"):
            parsed = parse_command(alias)
            self.assertEqual((parsed.action, parsed.scope), ("ownership_stats", "auto"))

        first = parse_command("持有率 刷新 群内")
        second = parse_command("持有率 全局 刷新")
        self.assertEqual((first.action, first.scope), ("ownership_refresh", "group"))
        self.assertEqual((second.action, second.scope), ("ownership_refresh", "global"))
        self.assertTrue(parse_command("持有率 群内 全局").error)
        invalid = parse_command("持有率 未知范围")
        self.assertIn("/ef 持有率", invalid.error)
        self.assertNotIn("/zmd", invalid.error)


class OwnershipCatalogAndSnapshotTests(unittest.TestCase):
    def test_akedata_catalog_uses_md5_and_keeps_endministrator_variants(self):
        characters = {
            "male": {
                "charId": "chr_0002_endminm",
                "name": {"id": "name-m"},
                "rarity": 6,
                "profession": 0,
                "sortOrder": 1,
            },
            "female": {
                "charId": "chr_0003_endminf",
                "name": {"id": "name-f"},
                "rarity": 6,
                "profession": 0,
                "sortOrder": 2,
            },
            "account-alias": {
                "charId": "chr_9000_endmin",
                "name": {"id": "name-f"},
                "rarity": 6,
                "profession": 0,
                "sortOrder": 0,
            },
        }
        professions = {"0": {"profession": 0, "name": {"id": "profession-0"}}}
        i18n = {
            "name-m": "管理员",
            "name-f": "管理员",
            "profession-0": "先锋",
        }

        catalog = build_operator_catalog(characters, professions, i18n, version="v1")

        self.assertEqual(len(catalog), 2)
        self.assertNotEqual(catalog[0].operator_key, catalog[1].operator_key)
        male = next(item for item in catalog if item.source_id == "chr_0002_endminm")
        female = next(item for item in catalog if item.source_id == "chr_0003_endminf")
        self.assertEqual(
            male.operator_key,
            hashlib.md5(male.source_id.encode("utf-8")).hexdigest(),
        )
        self.assertEqual(
            female.operator_key,
            hashlib.md5(female.source_id.encode("utf-8")).hexdigest(),
        )
        self.assertEqual({item.name for item in catalog}, {"管理员·男", "管理员·女"})
        self.assertEqual({item.profession for item in catalog}, {"先锋"})

        for raw_id in (female.operator_key, female.source_id):
            members, _ = parse_operator_snapshot(
                {
                    "base": {"charNum": 1},
                    "chars": [{"charData": {"id": raw_id}, "potentialLevel": 0}],
                },
                catalog,
            )
            self.assertEqual(members[0].operator_key, female.operator_key)

    def test_catalog_takes_the_profession_order_from_sort_id(self):
        characters = {
            "a": {"charId": "chr_a", "name": {"id": "n"}, "rarity": 5, "profession": 7, "sortOrder": 1},
            "b": {"charId": "chr_b", "name": {"id": "n"}, "rarity": 5, "profession": 0, "sortOrder": 2},
            "c": {"charId": "chr_c", "name": {"id": "n"}, "rarity": 5, "profession": 9, "sortOrder": 3},
        }
        professions = {
            "0": {"profession": 0, "name": {"id": "p0"}, "sortId": 1},
            "7": {"profession": 7, "name": {"id": "p7"}, "sortId": 4},
        }
        catalog = build_operator_catalog(characters, professions, {"n": "某", "p0": "近卫", "p7": "先锋"})
        self.assertEqual({item.source_id: (item.profession, item.profession_order) for item in catalog},
                         {"chr_a": ("先锋", 4), "chr_b": ("近卫", 1), "chr_c": ("未知职业", -1)})

    def test_catalog_marks_the_standard_pool_and_warns_when_the_fallback_drifts(self):
        characters = {
            key: {"charId": key, "name": {"id": key}, "rarity": rarity, "profession": 0, "sortOrder": index}
            for index, (key, rarity) in enumerate((
                ("chr_0029_pograni", 6), ("chr_0099_newstd", 6), ("chr_0016_laevat", 6), ("chr_0004_pelica", 5),
            ))
        }
        i18n = {"chr_0029_pograni": "骏卫", "chr_0099_newstd": "新常驻", "chr_0016_laevat": "莱万汀",
                "chr_0004_pelica": "佩丽卡", "profession-0": "近卫"}
        professions = {"0": {"profession": 0, "name": {"id": "profession-0"}}}
        pool = {"standard": {"list": [{"charId": key, "starLevel": 6} for key in (
            "chr_0029_pograni", "chr_0099_newstd", "chr_0004_pelica", "chr_0404_gone")]},
            "special_1_0_1": {"list": [{"charId": "chr_0016_laevat", "starLevel": 6}]}}
        warnings: list[str] = []
        sink = logger.add(lambda message: warnings.append(str(message)), level="WARNING")
        try:
            catalog = build_operator_catalog(characters, professions, i18n, version="v1", pool_content=pool)
            plain = build_operator_catalog(characters, professions, i18n, version="v1")
        finally:
            logger.remove(sink)
        flags = {item.name: item.standard_pool for item in catalog}
        self.assertEqual(flags, {"骏卫": True, "新常驻": True, "莱万汀": False, "佩丽卡": True})
        self.assertEqual({item.standard_pool for item in plain}, {None})
        joined = "\n".join(warnings)
        self.assertIn("chr_0404_gone", joined)
        self.assertIn("added=新常驻", joined)
        self.assertIn("别礼", joined)  # in the built-in names, not in this pool

        from plugins.endfield.ownership.service import holding_group

        self.assertFalse(holding_group("limited_six_star", 6, "chr_0099_newstd", "新常驻", True))
        self.assertTrue(holding_group("limited_six_star", 6, "chr_0029_pograni", "骏卫", False))
        self.assertFalse(holding_group("limited_six_star", 6, "chr_0029_pograni", "骏卫"))  # fallback names

    def test_shared_endministrator_id_uses_entry_gender_then_base_gender(self):
        catalog = (
            OperatorCatalogEntry(
                hashlib.md5(b"chr_0002_endminm").hexdigest(),
                "chr_0002_endminm",
                "管理员·男",
                6,
                "先锋",
                1,
            ),
            OperatorCatalogEntry(
                hashlib.md5(b"chr_0003_endminf").hexdigest(),
                "chr_0003_endminf",
                "管理员·女",
                6,
                "先锋",
                2,
            ),
        )
        shared_key = hashlib.md5(b"chr_9000_endmin").hexdigest()
        expected = {
            "CHAR_GENDER_MALE": hashlib.md5(b"chr_0002_endminm").hexdigest(),
            "CHAR_GENDER_FEMALE": hashlib.md5(b"chr_0003_endminf").hexdigest(),
        }
        for gender, operator_key in expected.items():
            members, _ = parse_operator_snapshot(
                {
                    "base": {
                        "charNum": 1,
                        "gender": 2 if gender == "CHAR_GENDER_MALE" else 1,
                    },
                    "chars": [
                        {
                            "charData": {"id": shared_key},
                            "gender": gender,
                            "potentialLevel": 2,
                        }
                    ],
                },
                catalog,
            )
            self.assertEqual(members[0].operator_key, operator_key)

        members, _ = parse_operator_snapshot(
            {
                "base": {"charNum": 1, "gender": 1},
                "chars": [{"charData": {"id": shared_key}, "potentialLevel": 2}],
            },
            catalog,
        )
        self.assertEqual(members[0].operator_key, expected["CHAR_GENDER_MALE"])
        legacy_catalog = (
            catalog[0],
            OperatorCatalogEntry(
                shared_key,
                "chr_0003_endminf",
                "管理员",
                6,
                "先锋",
                2,
            ),
        )
        members, _ = parse_operator_snapshot(
            {
                "base": {"charNum": 1, "gender": 2},
                "chars": [
                    {
                        "charData": {"id": shared_key},
                        "gender": "CHAR_GENDER_FEMALE",
                        "potentialLevel": 2,
                    }
                ],
            },
            legacy_catalog,
        )
        self.assertEqual(members[0].operator_key, expected["CHAR_GENDER_FEMALE"])
        self.assertEqual(members[0].name, "管理员·女")
        with self.assertRaisesRegex(ValueError, "缺少管理员性别"):
            parse_operator_snapshot(
                {
                    "base": {"charNum": 1},
                    "chars": [{"charData": {"id": shared_key}, "potentialLevel": 2}],
                },
                catalog,
            )

    def test_snapshot_requires_complete_nonempty_roster_and_maps_exact_id(self):
        key = hashlib.md5(b"chr_a").hexdigest()
        catalog = (OperatorCatalogEntry(key, "chr_a", "甲", 6, "先锋", 1),)
        detail = {
            "base": {"charNum": 1, "saveTime": "123"},
            "chars": [{"charData": {"id": key}, "potentialLevel": 4}],
        }

        members, saved_at = parse_operator_snapshot(detail, catalog)

        self.assertEqual((members[0].operator_key, members[0].potential_level), (key, 4))
        self.assertEqual(saved_at, 123)
        with self.assertRaisesRegex(ValueError, "不完整"):
            parse_operator_snapshot({**detail, "base": {"charNum": 2}}, catalog)
        with self.assertRaisesRegex(ValueError, "有效干员"):
            parse_operator_snapshot({"base": {"charNum": 0}, "chars": []}, catalog)


class OwnershipStoreAndReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "endfield.db"
        self.store = EndfieldStore(self.path)
        self.cipher = CredentialCipher(b"k" * 32)
        self.store.replace_operator_catalog(_catalog(), "v1", updated_at=NOW)
        self.service = OwnershipStatsService(self.store, object())

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def _bind(self, qq: str, role_id: str, server_id: str, server_name: str = "国服"):
        return self.store.bind_roles(
            qq,
            f"token-{qq}",
            [RoleCandidate(f"binding-{qq}", role_id, server_id, qq, server_name)],
            self.cipher,
        )[0]

    def test_failed_or_invalid_update_preserves_last_success_and_restart_is_idempotent(self):
        role = self._bind("qq", "role", "1")
        self.store.replace_operator_snapshot(
            role,
            "cn",
            [OperatorSnapshotMember("op-a", 0)],
            fetched_at=100,
        )
        self.store.record_operator_snapshot_failure(role, "cn", "auth failed", attempted_at=200)
        with self.assertRaisesRegex(ValueError, "不能为空"):
            self.store.replace_operator_snapshot(role, "cn", [], fetched_at=300)

        snapshot = self.store.list_operator_snapshots()[0]
        self.assertEqual((snapshot.fetched_at, snapshot.last_attempt_at), (100, 200))
        self.assertEqual([item.operator_key for item in snapshot.members], ["op-a"])
        self.assertIn("auth failed", snapshot.last_error)

        self.store.close()
        self.store = EndfieldStore(self.path)
        self.assertEqual(self.store.list_operator_snapshots()[0].fetched_at, 100)
        role = self.store.list_roles("qq")[0]
        self.store.replace_operator_snapshot(
            role,
            "cn",
            [OperatorSnapshotMember("op-b", 3)],
            fetched_at=400,
        )
        replaced = self.store.list_operator_snapshots()[0]
        self.assertEqual(replaced.fetched_at, 400)
        self.assertEqual([item.operator_key for item in replaced.members], ["op-b"])

    def test_snapshot_failure_backoff_columns_migrate_and_success_resets_them(self):
        role = self._bind("qq", "role", "1")
        self.store.record_operator_snapshot_failure(
            role,
            "cn",
            "temporary",
            attempted_at=100,
            retry_after_seconds=900,
        )
        failed = self.store.list_operator_snapshots()[0]
        self.assertEqual((failed.failure_count, failed.next_attempt_at), (1, 1000))

        self.store.close()
        self.store = EndfieldStore(self.path)
        migrated = self.store.list_operator_snapshots()[0]
        self.assertEqual((migrated.failure_count, migrated.next_attempt_at), (1, 1000))

        role = self.store.list_roles("qq")[0]
        self.store.replace_operator_snapshot(
            role,
            "cn",
            [OperatorSnapshotMember("op-a", 1)],
            fetched_at=1100,
        )
        succeeded = self.store.list_operator_snapshots()[0]
        self.assertEqual((succeeded.failure_count, succeeded.next_attempt_at), (0, 0))

    def test_existing_snapshot_table_migrates_refresh_control_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            connection = sqlite3.connect(path)
            connection.execute(
                """
                CREATE TABLE operator_roster_snapshots (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    region TEXT NOT NULL DEFAULT 'cn',
                    fetched_at INTEGER NOT NULL DEFAULT 0,
                    game_saved_at INTEGER NOT NULL DEFAULT 0,
                    last_attempt_at INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    operator_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(role_id, server_id)
                )
                """
            )
            connection.commit()
            connection.close()

            migrated = EndfieldStore(path)
            columns = {
                row["name"]
                for row in migrated.conn.execute(
                    "PRAGMA table_info(operator_roster_snapshots)"
                ).fetchall()
            }
            migrated.close()

        self.assertTrue(
            {"failure_count", "next_attempt_at", "roster_fingerprint"}.issubset(columns)
        )

    def test_unchanged_roster_only_updates_snapshot_header(self):
        role = self._bind("qq", "role", "1")
        members = [OperatorSnapshotMember("op-a", 1)]
        self.store.replace_operator_snapshot(role, "cn", members, fetched_at=100)
        before = self.store.conn.total_changes

        self.store.replace_operator_snapshot(role, "cn", members, fetched_at=200)

        self.assertEqual(self.store.conn.total_changes - before, 1)
        snapshot = self.store.list_operator_snapshots()[0]
        self.assertEqual(snapshot.fetched_at, 200)
        self.assertTrue(snapshot.roster_fingerprint)

    def test_duplicate_bindings_are_one_sample_and_snapshot_lives_until_last_unbind(self):
        first = self._bind("qq-1", "same-role", "1")
        self._bind("qq-2", "same-role", "1")
        self.store.replace_operator_snapshot(
            first,
            "cn",
            [OperatorSnapshotMember("op-a", 1)],
            fetched_at=NOW,
        )

        report = self.service.build_report("global", self.store.list_all_roles(), now=NOW)
        self.assertEqual(report.segment("all").eligible_sample_count, 1)
        self.assertEqual(report.segment("all").valid_sample_count, 1)

        self.store.unbind("qq-1", "1")
        self.assertEqual(len(self.store.list_operator_snapshots()), 1)
        self.store.unbind("qq-2", "1")
        self.assertEqual(self.store.list_operator_snapshots(), [])

    def test_regions_ttl_sorting_potential_and_collection_formulas(self):
        cn = self._bind("cn", "cn-role", "1")
        asia = self._bind("asia", "asia-role", "2", "")
        stale = self._bind("stale", "stale-role", "1")
        self._bind("duplicate", "cn-role", "1")
        self.store.replace_operator_snapshot(
            cn,
            "cn",
            [OperatorSnapshotMember("op-a", 0), OperatorSnapshotMember("op-b", None)],
            fetched_at=NOW - 47 * 60 * 60,
        )
        self.store.replace_operator_snapshot(
            asia,
            "asia",
            [OperatorSnapshotMember("op-b", 5)],
            fetched_at=NOW,
        )
        self.store.replace_operator_snapshot(
            stale,
            "cn",
            [OperatorSnapshotMember("op-c", 2)],
            fetched_at=NOW - 48 * 60 * 60 - 1,
        )

        report = self.service.build_report("global", self.store.list_all_roles(), now=NOW)
        total = report.segment("all")
        cn_segment = report.segment("cn")
        asia_segment = report.segment("asia")

        self.assertEqual(
            (total.eligible_sample_count, total.valid_sample_count, total.excluded_sample_count),
            (3, 2, 1),
        )
        self.assertEqual((cn_segment.eligible_sample_count, cn_segment.valid_sample_count), (2, 1))
        self.assertEqual((asia_segment.eligible_sample_count, asia_segment.valid_sample_count), (1, 1))
        self.assertEqual([item.operator_key for item in total.operators], ["op-b", "op-a", "op-c"])

        op_b = total.operators[0]
        self.assertEqual((op_b.owned_count, op_b.sample_count, op_b.ownership_rate), (2, 2, 1.0))
        buckets = {item.key: item.count for item in op_b.potential_buckets}
        self.assertEqual(buckets["potential_5"], 1)
        self.assertEqual(buckets["unknown"], 1)
        self.assertEqual(sum(buckets.values()), total.valid_sample_count)
        self.assertEqual(
            [item.label for item in op_b.potential_buckets],
            ["未持有", "潜能 0", "潜能 1", "潜能 2", "潜能 3", "潜能 4", "潜能 5", "未知"],
        )

        profession = next(item for item in total.professions if item.label == "先锋")
        self.assertEqual((profession.owned_slots, profession.possible_slots), (3, 4))
        self.assertEqual(profession.collection_rate, 0.75)
        rarity = next(item for item in total.rarities if item.label == "6")
        self.assertEqual(rarity.collection_rate, 0.75)

    def test_empty_samples_produce_not_calculable_rates(self):
        report = self.service.build_report("global", [], now=NOW)
        total = report.segment("all")
        self.assertEqual(total.valid_sample_count, 0)
        self.assertTrue(all(item.ownership_rate is None for item in total.operators))
        self.assertTrue(all(item.collection_rate is None for item in total.professions))

    def test_report_separates_manager_sexes_and_excludes_legacy_shared_id(self):
        male_key = hashlib.md5(b"chr_0002_endminm").hexdigest()
        female_key = hashlib.md5(b"chr_0003_endminf").hexdigest()
        shared_key = hashlib.md5(b"chr_9000_endmin").hexdigest()
        self.store.replace_operator_catalog(
            (
                OperatorCatalogEntry(male_key, "chr_0002_endminm", "管理员·男", 6, "先锋", 1),
                OperatorCatalogEntry(female_key, "chr_0003_endminf", "管理员·女", 6, "先锋", 2),
            ),
            "v2",
            updated_at=NOW,
        )
        male = self._bind("male", "male-role", "1")
        female = self._bind("female", "female-role", "1")
        legacy = self._bind("legacy", "legacy-role", "1")
        self.store.replace_operator_snapshot(
            male,
            "cn",
            [OperatorSnapshotMember(male_key, 2)],
            fetched_at=NOW,
        )
        self.store.replace_operator_snapshot(
            female,
            "cn",
            [OperatorSnapshotMember(female_key, 3)],
            fetched_at=NOW,
        )
        self.store.replace_operator_snapshot(
            legacy,
            "cn",
            [OperatorSnapshotMember(shared_key, 2)],
            fetched_at=NOW,
        )

        report = self.service.build_report("global", self.store.list_all_roles(), now=NOW)
        total = report.segment("all")
        managers = {item.source_id: item for item in total.operators}

        self.assertEqual(
            (total.eligible_sample_count, total.valid_sample_count, total.excluded_sample_count),
            (3, 2, 1),
        )
        self.assertEqual(managers["chr_0002_endminm"].ownership_rate, 0.5)
        self.assertEqual(managers["chr_0003_endminf"].ownership_rate, 0.5)
        self.assertNotIn(shared_key, {item.operator_key for item in total.operators})


    def test_six_star_holding_distribution_counts_samples_by_owned_count(self):
        male_key = hashlib.md5(b"chr_0002_endminm").hexdigest()
        self.store.replace_operator_catalog(
            (
                OperatorCatalogEntry("op-a", "chr_a", "甲", 6, "先锋", 1),
                OperatorCatalogEntry("op-b", "chr_b", "乙", 6, "先锋", 2),
                OperatorCatalogEntry("op-p", "chr_p", "骏卫", 6, "先锋", 3),
                OperatorCatalogEntry("op-c", "chr_c", "丙", 5, "术师", 4),
                OperatorCatalogEntry(male_key, "chr_0002_endminm", "管理员·男", 6, "近卫", 5),
            ),
            "v3",
            updated_at=NOW,
        )
        rosters = {
            "r1": [],
            "r2": ["op-a", male_key],
            "r3": ["op-a", "op-b", "op-c"],
            "r4": ["op-a", "op-b", "op-p", male_key],
            "r5": ["op-a", "op-b", "op-p"],
        }
        for index, (role_id, keys) in enumerate(rosters.items()):
            role = self._bind(f"qq-{index}", role_id, "1")
            # A roster is never empty: r1 owns only the 5★.
            members = [OperatorSnapshotMember(key, 1) for key in keys] or [OperatorSnapshotMember("op-c", 0)]
            self.store.replace_operator_snapshot(role, "cn", members, fetched_at=NOW)

        report = self.service.build_report("global", self.store.list_all_roles(), now=NOW)
        segment = report.segment("cn")
        six = segment.holding_distribution("six_star")
        limited = segment.holding_distribution("limited_six_star")

        # The administrator and 5★ never count; the permanent 骏卫 counts only in 全部 6 星.
        self.assertEqual(set(six.operator_keys), {"op-a", "op-b", "op-p"})
        self.assertEqual(set(limited.operator_keys), {"op-a", "op-b"})
        self.assertEqual((six.label, limited.label), ("全部 6 星", "非常驻 6 星"))
        self.assertEqual(six.holders, (1, 1, 1, 2))
        self.assertEqual(limited.holders, (1, 1, 3))
        self.assertEqual((six.sample_count, six.full_count, six.full_rate), (5, 2, 0.4))
        self.assertEqual(limited.full_rate, 0.6)
        self.assertEqual(sum(limited.holders), segment.valid_sample_count)
        # Regions are counted from their own samples; an empty one keeps zero counts.
        self.assertEqual(report.segment("all").holding_distribution("six_star").holders, (1, 1, 1, 2))
        self.assertEqual(report.segment("asia").holding_distribution("six_star").holders, (0, 0, 0, 0))

    def test_standard_pool_flag_decides_permanent_six_stars_and_survives_the_store(self):
        # 甲 is in the standard pool although the built-in names lack it; 骏卫 left it; 乙 has no flag (fallback).
        self.store.replace_operator_catalog(
            (
                OperatorCatalogEntry("op-a", "chr_a", "甲", 6, "先锋", 1, standard_pool=True),
                OperatorCatalogEntry("op-p", "chr_p", "骏卫", 6, "先锋", 2, standard_pool=False),
                OperatorCatalogEntry("op-b", "chr_b", "乙", 6, "先锋", 3),
            ),
            "v3",
            updated_at=NOW,
        )
        stored = {entry.operator_key: entry.standard_pool for entry in self.store.list_operator_catalog()}
        self.assertEqual(stored, {"op-a": True, "op-p": False, "op-b": None})
        role = self._bind("qq-0", "r1", "1")
        self.store.replace_operator_snapshot(role, "cn", [OperatorSnapshotMember("op-a", 1)], fetched_at=NOW)

        segment = self.service.build_report("global", self.store.list_all_roles(), now=NOW).segment("cn")
        limited = segment.holding_distribution("limited_six_star")
        self.assertEqual(set(limited.operator_keys), {"op-p", "op-b"})
        self.assertEqual({item.operator_key: item.standard_pool for item in segment.operators},
                         {"op-a": True, "op-p": False, "op-b": None})

    def test_profession_summaries_follow_the_game_order(self):
        # 先锋 sorts before 术师 and 近卫 by name; the game lists 近卫 (1), 术师 (2), 先锋 (4), 辅助 (6).
        self.store.replace_operator_catalog(
            (
                OperatorCatalogEntry("op-a", "chr_a", "甲", 6, "先锋", 1, profession_order=4),
                OperatorCatalogEntry("op-b", "chr_b", "乙", 6, "近卫", 2, profession_order=1),
                OperatorCatalogEntry("op-c", "chr_c", "丙", 5, "辅助", 3, profession_order=6),
                OperatorCatalogEntry("op-d", "chr_d", "丁", 5, "术师", 4, profession_order=2),
                OperatorCatalogEntry("op-e", "chr_e", "戊", 4, "未知职业", 5),
            ),
            "v3",
            updated_at=NOW,
        )
        self.assertEqual([entry.profession_order for entry in self.store.list_operator_catalog()
                          if entry.operator_key == "op-a"], [4])
        role = self._bind("qq-0", "r1", "1")
        self.store.replace_operator_snapshot(role, "cn", [OperatorSnapshotMember("op-a", 1)], fetched_at=NOW)

        segment = self.service.build_report("global", self.store.list_all_roles(), now=NOW).segment("cn")
        self.assertEqual([item.label for item in segment.professions], ["近卫", "术师", "先锋", "辅助", "未知职业"])

    def test_three_servers_keep_same_uid_and_observed_operators_separate(self):
        self._bind("qq", "same", "1")
        roles = self.store.bind_roles(
            "qq", "skport", [RoleCandidate("owner", "same", s, "同名") for s in ("2", "3")], self.cipher
        )
        self.assertIsNone(self.store.resolve_role("qq", "same"))
        regions = {"1": "cn", "2": "asia", "3": "americas_europe"}
        for role in roles:
            server = role.server_id
            region = regions[server]
            members = [OperatorSnapshotMember("op-a", 0)]
            if server == "3":
                members.append(OperatorSnapshotMember("west", 2, name="新干员", rarity=6))
            self.store.replace_operator_snapshot(role, region, members, fetched_at=NOW)
        report = self.service.build_report("global", self.store.list_all_roles(), now=NOW)
        self.assertEqual(report.segment("all").valid_sample_count, 3)
        for region in ("cn", "asia", "americas_europe"):
            part = report.segment(region)
            self.assertEqual(part.valid_sample_count, 1)
            self.assertEqual("west" in {op.operator_key for op in part.operators}, region == "americas_europe")
        self.assertEqual(report.segment("all").holding_distribution("six_star").holders, (0, 0, 3, 0))

    def test_catalog_table_gains_the_standard_pool_column(self):
        path = Path(self.temp.name) / "legacy.db"
        with sqlite3.connect(path) as conn:
            conn.execute(
                """
                CREATE TABLE operator_catalog (
                    operator_key TEXT PRIMARY KEY, source_id TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
                    rarity INTEGER NOT NULL DEFAULT 0, profession TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'akedata',
                    version TEXT NOT NULL DEFAULT '', available_cn INTEGER NOT NULL DEFAULT 1,
                    available_asia INTEGER NOT NULL DEFAULT 1, updated_at INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                "INSERT INTO operator_catalog(operator_key, source_id, name, rarity, profession, sort_order, updated_at)"
                " VALUES('op-a', 'chr_a', '甲', 6, '先锋', 1, 1)"
            )
            conn.execute(
                "INSERT INTO operator_catalog(operator_key, source, updated_at) VALUES('old', 'observed', 1)"
            )
        store = EndfieldStore(path)
        try:
            catalog = {op.operator_key: op for op in store.list_operator_catalog()}
            self.assertIsNone(catalog["op-a"].standard_pool)
            self.assertTrue(catalog["op-a"].available_americas_europe)
            self.assertFalse(catalog["old"].available_americas_europe)
        finally:
            store.close()

    def test_total_distribution_measures_each_sample_against_its_own_server(self):
        from plugins.endfield.account.store import OperatorRosterSnapshot
        from plugins.endfield.ownership.service import _build_segment

        # An operator only observed on 亚服 (the store marks observed entries per server).
        catalog = (
            OperatorCatalogEntry("op-a", "chr_a", "甲", 6, "先锋", 1),
            OperatorCatalogEntry("op-x", "", "亚服限定", 6, "术师", 2, source="observed", available_cn=False),
        )

        def snapshot(role_id, region):
            member = (OperatorSnapshotMember("op-a", 1),)
            return OperatorRosterSnapshot(role_id, region, region, NOW, NOW, NOW, "", 1, members=member)

        valid = {("1", "cn-role"): snapshot("cn-role", "cn"), ("asia", "asia-role"): snapshot("asia-role", "asia")}
        holders = {
            region: _build_segment(region, keys, valid, catalog).holding_distribution("six_star").holders
            for region, keys in (("cn", {("1", "cn-role")}), ("asia", {("asia", "asia-role")}), ("all", set(valid)))
        }
        # 国服 has only 甲: its role is a full collection there and in the total; the 亚服 role misses one.
        self.assertEqual(holders, {"cn": (0, 1), "asia": (0, 1, 0), "all": (0, 1, 1)})


    def test_no_six_star_catalog_means_no_distribution(self):
        self.store.replace_operator_catalog(
            (OperatorCatalogEntry("op-c", "chr_c", "丙", 5, "术师", 1),), "v4", updated_at=NOW,
        )
        report = self.service.build_report("global", [], now=NOW)
        self.assertEqual(report.segment("all").holding_distributions, ())


class OwnershipRefreshAndGroupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = EndfieldStore(Path(self.temp.name) / "endfield.db")
        self.cipher = CredentialCipher(b"z" * 32)
        self.store.replace_operator_catalog(_catalog(), "v1", updated_at=NOW)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_refresh_tries_next_binding_credential_after_auth_failure(self):
        self.store.bind_roles(
            "good",
            "good-token",
            [RoleCandidate("good", "same", "1", "good")],
            self.cipher,
        )
        self.store.bind_roles(
            "bad",
            "bad-token",
            [RoleCandidate("bad", "same", "1", "bad")],
            self.cipher,
        )

        client = _RosterClient(
            potential=2,
            raise_for=lambda token, _call: EndfieldAPIError("账号授权", "401") if token == "bad-token" else None,
        )
        service = OwnershipStatsService(self.store, client)
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(
                service.refresh_roles(self.store.list_all_roles(), self.cipher, now=NOW, force=True)
            )

        self.assertEqual((result.attempted, result.succeeded, result.failed), (1, 1, 0))
        self.assertEqual(client.tokens, ["bad-token", "good-token"])
        self.assertEqual(self.store.list_operator_snapshots()[0].members[0].potential_level, 2)

    def test_systemic_405_does_not_try_duplicate_binding_credentials(self):
        self.store.bind_roles(
            "first",
            "first-token",
            [RoleCandidate("first", "same", "1", "first")],
            self.cipher,
        )
        self.store.bind_roles(
            "second",
            "second-token",
            [RoleCandidate("second", "same", "1", "second")],
            self.cipher,
        )

        client = _RosterClient(raise_for=lambda *_: EndfieldAPIError("获取社区凭据", "405", "官方服务暂时不可用"))
        service = OwnershipStatsService(
            self.store,
            client,
            concurrency=1,
            systemic_failure_threshold=3,
            systemic_backoff_base_seconds=0,
        )
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(
                service.refresh_roles(self.store.list_all_roles(), self.cipher, now=NOW, force=True)
            )

        self.assertEqual((result.attempted, result.failed), (1, 1))
        self.assertEqual(len(client.tokens), 1)

    def test_due_refresh_only_fetches_missing_or_older_than_twenty_four_hours(self):
        fresh = self.store.bind_roles(
            "fresh",
            "fresh-token",
            [RoleCandidate("fresh", "fresh-role", "1", "fresh")],
            self.cipher,
        )[0]
        due = self.store.bind_roles(
            "due",
            "due-token",
            [RoleCandidate("due", "due-role", "1", "due")],
            self.cipher,
        )[0]
        self.store.replace_operator_snapshot(
            fresh,
            "cn",
            [OperatorSnapshotMember("op-a", 0)],
            fetched_at=NOW - 23 * 60 * 60,
        )
        self.store.replace_operator_snapshot(
            due,
            "cn",
            [OperatorSnapshotMember("op-a", 0)],
            fetched_at=NOW - 25 * 60 * 60,
        )

        client = _RosterClient()
        service = OwnershipStatsService(self.store, client)
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(
                service.refresh_roles(self.store.list_all_roles(), self.cipher, now=NOW, force=False)
            )

        self.assertEqual((result.attempted, result.succeeded), (1, 1))
        self.assertEqual(client.roles, ["due-role"])

    def test_due_refresh_retries_a_failed_attempt_even_when_old_success_is_fresh(self):
        role = self.store.bind_roles(
            "qq",
            "token",
            [RoleCandidate("binding", "role", "1", "role")],
            self.cipher,
        )[0]
        self.store.replace_operator_snapshot(
            role,
            "cn",
            [OperatorSnapshotMember("op-a", 0)],
            fetched_at=NOW - 60,
        )
        self.store.record_operator_snapshot_failure(
            role,
            "cn",
            "temporary",
            attempted_at=NOW - 30,
            retry_after_seconds=10,
        )

        service = OwnershipStatsService(self.store, _RosterClient())
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(service.refresh_due(self.cipher, now=NOW))

        self.assertEqual((result.attempted, result.succeeded), (1, 1))
        snapshot = self.store.list_operator_snapshots()[0]
        self.assertEqual((snapshot.failure_count, snapshot.next_attempt_at), (0, 0))

    def test_due_refresh_rebuilds_legacy_shared_manager_snapshot(self):
        role = self.store.bind_roles(
            "legacy",
            "legacy-token",
            [RoleCandidate("legacy", "legacy-role", "1", "legacy")],
            self.cipher,
        )[0]
        shared_key = hashlib.md5(b"chr_9000_endmin").hexdigest()
        male_key = hashlib.md5(b"chr_0002_endminm").hexdigest()
        self.store.replace_operator_snapshot(
            role,
            "cn",
            [OperatorSnapshotMember(shared_key, 2)],
            fetched_at=NOW,
        )

        class Client:
            async def card_detail(self, _token, _role):
                return {
                    "base": {"charNum": 1, "saveTime": NOW, "gender": 1},
                    "chars": [
                        {
                            "charData": {"id": shared_key},
                            "gender": "CHAR_GENDER_MALE",
                            "potentialLevel": 2,
                        }
                    ],
                }

        service = OwnershipStatsService(self.store, Client())
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(
                service.refresh_roles(self.store.list_all_roles(), self.cipher, now=NOW, force=False)
            )

        self.assertEqual((result.attempted, result.succeeded), (1, 1))
        self.assertEqual(
            [item.operator_key for item in self.store.list_operator_snapshots()[0].members],
            [male_key],
        )

    def test_catalog_refresh_rebuilds_same_version_when_identity_mapping_changes(self):
        incoming = (
            OperatorCatalogEntry(
                hashlib.md5(b"chr_a").hexdigest(),
                "chr_a",
                "甲",
                6,
                "先锋",
                1,
                source="akedata",
                version="v1",
            ),
        )
        service = OwnershipStatsService(self.store, object())
        manifest = {"latest": "v1", "versions": [{"id": "v1", "tableCfgPath": "tables"}]}
        with (
            mock.patch(
                "plugins.endfield.ownership.service.fetch_akedata_manifest",
                mock.AsyncMock(return_value=manifest),
            ),
            mock.patch(
                "plugins.endfield.ownership.service.fetch_operator_catalog",
                mock.AsyncMock(return_value=("v1", incoming)),
            ),
        ):
            updated = asyncio.run(service.refresh_catalog())

        self.assertTrue(updated)
        self.assertEqual(self.store.list_operator_catalog()[0].operator_key, incoming[0].operator_key)

    def test_catalog_refresh_uses_manifest_and_skips_unchanged_large_tables(self):
        self.store.replace_operator_catalog(
            _catalog(),
            "v1",
            updated_at=NOW,
            revision=CATALOG_MAPPING_REVISION,
        )
        service = OwnershipStatsService(self.store, object())
        manifest = {"latest": "v1", "versions": [{"id": "v1", "tableCfgPath": "tables"}]}
        with (
            mock.patch(
                "plugins.endfield.ownership.service.fetch_akedata_manifest",
                mock.AsyncMock(return_value=manifest),
            ) as fetch_manifest,
            mock.patch(
                "plugins.endfield.ownership.service.fetch_operator_catalog",
                mock.AsyncMock(),
            ) as fetch_tables,
        ):
            first = asyncio.run(service.refresh_catalog())
            second = asyncio.run(service.refresh_catalog())

        self.assertFalse(first)
        self.assertFalse(second)
        fetch_manifest.assert_awaited_once()
        fetch_tables.assert_not_awaited()

    def test_due_refresh_limits_oldest_ready_roles_and_defers_backoff(self):
        oldest = self.store.bind_roles(
            "oldest",
            "token-oldest",
            [RoleCandidate("oldest", "oldest", "1", "oldest")],
            self.cipher,
        )[0]
        waiting = self.store.bind_roles(
            "waiting",
            "token-waiting",
            [RoleCandidate("waiting", "waiting", "1", "waiting")],
            self.cipher,
        )[0]
        missing = self.store.bind_roles(
            "missing",
            "token-missing",
            [RoleCandidate("missing", "missing", "1", "missing")],
            self.cipher,
        )[0]
        self.store.replace_operator_snapshot(
            oldest,
            "cn",
            [OperatorSnapshotMember("op-a", 0)],
            fetched_at=NOW - 30 * 60 * 60,
        )
        self.store.replace_operator_snapshot(
            waiting,
            "cn",
            [OperatorSnapshotMember("op-a", 0)],
            fetched_at=NOW - 26 * 60 * 60,
        )
        self.store.record_operator_snapshot_failure(
            waiting,
            "cn",
            "temporary",
            attempted_at=NOW - 10,
            retry_after_seconds=900,
        )

        client = _RosterClient()
        service = OwnershipStatsService(self.store, client, batch_size=2)
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(service.refresh_due(self.cipher, now=NOW))

        # Two workers run concurrently and decrypt off the loop, so the call order is not fixed.
        self.assertCountEqual(client.roles, [missing.role_id, oldest.role_id])
        self.assertEqual((result.eligible, result.attempted, result.deferred), (3, 2, 1))
        self.assertEqual((result.requested, result.succeeded), (2, 2))

    def test_overlapping_due_batches_recheck_after_lock_and_do_not_refetch(self):
        self.store.bind_roles(
            "qq",
            "token",
            [RoleCandidate("binding", "role", "1", "role")],
            self.cipher,
        )

        class Client:
            def __init__(self):
                self.calls = 0
                self.started = asyncio.Event()
                self.release = asyncio.Event()

            async def card_detail(self, _token, _role):
                self.calls += 1
                self.started.set()
                await self.release.wait()
                return {
                    "base": {"charNum": 1, "saveTime": NOW},
                    "chars": [{"charData": {"id": "op-a"}, "potentialLevel": 1}],
                }

        async def scenario():
            client = Client()
            service = OwnershipStatsService(self.store, client)
            with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
                first = asyncio.create_task(
                    service.refresh_roles(
                        self.store.list_all_roles(),
                        self.cipher,
                        now=NOW,
                        force=False,
                    )
                )
                await client.started.wait()
                second = asyncio.create_task(
                    service.refresh_roles(
                        self.store.list_all_roles(),
                        self.cipher,
                        now=NOW,
                        force=False,
                    )
                )
                client.release.set()
                return client, await first, await second

        client, first, second = asyncio.run(scenario())
        self.assertEqual(client.calls, 1)
        self.assertEqual(first.succeeded, 1)
        self.assertEqual(second.attempted, 0)

    def test_refresh_stops_after_repeated_systemic_community_failures(self):
        for index in range(8):
            self.store.bind_roles(
                f"qq-{index}",
                f"token-{index}",
                [RoleCandidate(f"binding-{index}", f"role-{index}", "1", f"role-{index}")],
                self.cipher,
            )

        client = _RosterClient(raise_for=lambda *_: EndfieldAPIError("获取社区凭据", "405", "官方服务暂时不可用"))
        service = OwnershipStatsService(
            self.store,
            client,
            concurrency=1,
            systemic_failure_threshold=3,
            systemic_backoff_base_seconds=0,
        )
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(
                service.refresh_roles(self.store.list_all_roles(), self.cipher, now=NOW, force=True)
            )

        self.assertEqual((result.attempted, result.failed, result.skipped), (8, 3, 5))
        self.assertEqual(client.calls, 3)
        self.assertEqual(result.requested, 3)
        self.assertIn("获取社区凭据（405）", {item.label for item in result.issues})
        self.assertTrue(result.stopped_early)
        self.assertIn("405", result.stop_reason)
        self.assertEqual(len(self.store.list_operator_snapshots()), 3)

    def test_cn_cooldown_still_allows_asia_ownership_refresh(self):
        cn = self.store.bind_roles("one", "cn", [RoleCandidate("b", "1", "1", "国服")], self.cipher)
        asia = self.store.bind_roles("two", "global", [RoleCandidate("c", "2", "2", "亚服")], self.cipher)
        client = _RosterClient(raise_for=lambda t, _: EndfieldAPIError("获取社区凭据", "405") if t == "cn" else None)
        service = OwnershipStatsService(self.store, client, concurrency=1, systemic_failure_threshold=1)
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(service.refresh_roles(cn + asia, self.cipher, now=NOW, force=True))
            self.assertEqual((result.failed, result.succeeded), (1, 1))
            next_batch = asyncio.run(service.refresh_roles(cn + asia, self.cipher, now=NOW+1, force=True, limit=1))
            self.assertEqual(next_batch.succeeded, 1)

    def test_systemic_failure_window_is_not_reset_by_interleaved_success(self):
        for index in range(8):
            self.store.bind_roles(
                f"qq-{index}",
                f"token-{index}",
                [RoleCandidate(f"binding-{index}", f"role-{index}", "1", f"role-{index}")],
                self.cipher,
            )

        client = _RosterClient(
            raise_for=lambda _token, call: (
                EndfieldAPIError("获取社区凭据", "405", "unavailable") if call in {1, 3, 5} else None
            ),
        )
        service = OwnershipStatsService(
            self.store,
            client,
            concurrency=1,
            systemic_failure_threshold=3,
            systemic_backoff_base_seconds=0,
        )
        with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
            result = asyncio.run(
                service.refresh_roles(self.store.list_all_roles(), self.cipher, now=NOW, force=True)
            )

        self.assertEqual(client.calls, 5)
        self.assertEqual((result.failed, result.succeeded, result.skipped), (3, 2, 3))
        self.assertTrue(result.stopped_early)

    def test_successful_roles_use_their_own_completion_timestamps(self):
        for index in range(2):
            self.store.bind_roles(
                f"qq-{index}",
                f"token-{index}",
                [RoleCandidate(f"binding-{index}", f"role-{index}", "1", f"role-{index}")],
                self.cipher,
            )

        service = OwnershipStatsService(self.store, _RosterClient(), concurrency=1)
        with (
            mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)),
            mock.patch(
                "plugins.endfield.ownership.service.time.time",
                side_effect=[100, 101, 102, 103],
            ),
        ):
            result = asyncio.run(
                service.refresh_roles(self.store.list_all_roles(), self.cipher, force=True)
            )

        self.assertEqual(result.started_at, 100)
        self.assertEqual(
            {item.fetched_at for item in self.store.list_operator_snapshots()},
            {101, 102},
        )


    def test_refresh_result_reports_anonymous_batch_and_community_metrics(self):
        self.store.bind_roles(
            "qq",
            "token",
            [RoleCandidate("binding", "role", "1", "role")],
            self.cipher,
        )

        class Client:
            def __init__(self):
                self.metrics = {
                    "cache_hits": 0,
                    "singleflight_reuses": 0,
                    "exchange_attempts": 0,
                    "exchange_succeeded": 0,
                    "exchange_failed": 0,
                    "circuit_rejections": 0,
                }

            def community_context_metrics(self):
                return dict(self.metrics)

            async def card_detail(self, _token, _role):
                self.metrics["cache_hits"] += 1
                self.metrics["exchange_attempts"] += 1
                self.metrics["exchange_succeeded"] += 1
                return {
                    "base": {"charNum": 1, "saveTime": NOW},
                    "chars": [{"charData": {"id": "op-a"}, "potentialLevel": 1}],
                }

        client = Client()
        service = OwnershipStatsService(self.store, client)
        messages: list[str] = []
        sink = logger.add(messages.append, format="{message}", level="INFO")
        try:
            with mock.patch.object(service, "refresh_catalog", mock.AsyncMock(return_value=False)):
                result = asyncio.run(
                    service.refresh_roles(
                        self.store.list_all_roles(),
                        self.cipher,
                        now=NOW,
                        force=True,
                        trigger="manual-global",
                    )
                )
        finally:
            logger.remove(sink)

        self.assertTrue(result.batch_id)
        self.assertEqual(result.trigger, "manual-global")
        self.assertEqual(
            (
                result.cache_hits,
                result.exchange_attempts,
                result.exchange_succeeded,
                result.exchange_failed,
                result.circuit_rejections,
            ),
            (1, 1, 1, 0, 0),
        )
        batch_log = next(
            message for message in messages if "refresh batch complete" in message
        )
        self.assertIn(f"batch_id={result.batch_id}", batch_log)
        self.assertIn("trigger=manual-global", batch_log)
        self.assertIn("cache_hits=1", batch_log)
        self.assertIn("exchange_attempts=1", batch_log)
        self.assertIn("issues=none", batch_log)


class OwnershipGroupAndCommandTests(unittest.TestCase):
    """群成员、渲染钩子与命令层：都不读写数据库，因此不在 setUp 里建 EndfieldStore。"""

    def test_group_member_pagination_failure_and_admin_detection(self):
        class Bot:
            def guild_member_list(self, guild_id):
                self.guild_id = guild_id

                async def page(next_token):
                    if next_token is None:
                        return PageResult(
                            [SimpleNamespace(user=SimpleNamespace(id="100"))],
                            "next-page",
                        )
                    return PageResult([{"user": {"id": "200"}}])

                return IterablePageResult(page)

        bot = Bot()
        self.assertEqual(asyncio.run(collect_group_member_ids(bot, "group")), {"100", "200"})
        self.assertEqual(bot.guild_id, "group")

        class BrokenBot:
            async def guild_member_list(self, guild_id):
                raise RuntimeError(guild_id)

        with self.assertRaises(GroupMemberListError) as caught:
            asyncio.run(collect_group_member_ids(BrokenBot(), "group"))
        self.assertEqual(str(caught.exception), "获取当前群成员列表失败")
        self.assertEqual(caught.exception.standard_error_type, "RuntimeError")
        with self.assertRaises(GroupMemberListError) as caught:
            asyncio.run(collect_group_member_ids(object(), "123"))
        self.assertEqual(str(caught.exception), "当前适配器不支持获取群成员列表")

    def test_group_member_capability_and_temporary_failure_have_distinct_replies(self):
        event = SimpleNamespace(user=SimpleNamespace(id="viewer"), guild=SimpleNamespace(id="group"))
        getter = mock.AsyncMock(side_effect=TimeoutError)
        bot = SimpleNamespace(
            platform="chat", self_id="bot", guild_member_list=getter,
            self_info=SimpleNamespace(features=["message.create"]),
        )
        command = parse_command("持有率 群内")
        unavailable = _ownership_reply(ownership_handlers._handle_ownership_stats, event, command, bot=bot)
        self.assertIn("/ef 持有率 全局", unavailable)
        getter.assert_not_called()
        bot.self_info.features.append("guild.member.list")
        failed = _ownership_reply(ownership_handlers._handle_ownership_stats, event, command, bot=bot)
        self.assertIn("获取本群成员列表失败", failed)
        getter.assert_awaited_once()


    def test_command_permission_boundaries_and_private_group_error(self):
        private_event = SimpleNamespace(user=SimpleNamespace(id="user"))
        message = _ownership_reply(
            ownership_handlers._handle_ownership_stats,
            private_event,
            parse_command("持有率 群内"),
            bot=object(),
        )
        self.assertIn("私聊", message)

        global_refresh = parse_command("持有率 刷新 全局")
        with mock.patch.object(endfield_plugin.Config, "SUPERUSERS", []):
            denied = _ownership_reply(
                ownership_handlers._handle_ownership_stats,
                private_event,
                global_refresh,
                bot=object(),
            )
        # 全局刷新只放行机器人管理员（SUPERUSERS），群管理员不够。
        self.assertIn("权限不足", denied)
        self.assertIn("机器人管理员", denied)
        self.assertNotIn("群管理员", denied)

        group_event = SimpleNamespace(
            user=SimpleNamespace(id="member"),
            guild=SimpleNamespace(id="group"),
            member=SimpleNamespace(roles=[]),
        )
        with mock.patch.object(endfield_plugin.Config, "SUPERUSERS", []):
            denied = _ownership_reply(
                ownership_handlers._handle_ownership_stats,
                group_event,
                parse_command("持有率 刷新 群内"),
                bot=object(),
            )
        self.assertIn("群管理员", denied)

    def test_refresh_returns_text_without_building_or_rendering_report(self):
        event = SimpleNamespace(user=SimpleNamespace(id="superuser"))
        roles = [SimpleNamespace(role_id="role", server_id="1")]
        cipher = CredentialCipher(b"z" * 32)
        refresh = OwnershipRefreshResult(
            attempted=2,
            succeeded=1,
            failed=1,
            skipped=0,
            catalog_updated=False,
            started_at=100,
            finished_at=111,
            eligible=2,
            requested=2,
            catalog_checked=True,
            issues=(OwnershipRefreshIssue("api:账号授权:401", "账号授权（401）", 1),),
        )
        with (
            mock.patch.object(endfield_plugin.Config, "SUPERUSERS", ["superuser"]),
            mock.patch.object(
                endfield_plugin.account_store,
                "list_all_roles",
                return_value=roles,
            ),
            mock.patch.object(endfield_plugin.CredentialCipher, "from_settings", return_value=cipher),
            mock.patch.object(
                endfield_plugin.ownership_stats_service,
                "refresh_roles",
                mock.AsyncMock(return_value=refresh),
            ) as refresh_roles,
            mock.patch.object(
                endfield_plugin.ownership_stats_service,
                "build_report",
            ) as build_report,
            mock.patch.object(
                ownership_handlers,
                "render_ownership_stats",
                mock.AsyncMock(),
            ) as renderer,
        ):
            result = _ownership_reply(
                ownership_handlers._handle_ownership_stats,
                event,
                parse_command("持有率 刷新 全局"),
                bot=object(),
            )

        self.assertTrue(result.startswith("全局"), result)
        self.assertIn("持有率", result)
        for fragment in ("符合条件 2", "加入队列 2", "发起查询 2", "成功 1", "失败 1", "跳过 0", "延后 0"):
            self.assertIn(fragment, result)
        self.assertIn("无变动", result)
        self.assertIn("账号授权（401） × 1", result)
        self.assertIn("耗时 11 秒", result)
        self.assertIn("/ef 绑定", result)
        refresh_roles.assert_awaited_once_with(
            roles,
            cipher,
            force=True,
            trigger="manual-global",
        )
        build_report.assert_not_called()
        renderer.assert_not_awaited()


    def test_refresh_text_distinguishes_catalog_failure_from_unchanged(self):
        refresh = OwnershipRefreshResult(
            attempted=0,
            succeeded=0,
            failed=0,
            skipped=0,
            catalog_updated=False,
            started_at=100,
            finished_at=100,
            catalog_checked=True,
            catalog_error="RuntimeError: 目录检查失败",
        )

        result = ownership_handlers._format_ownership_refresh_result("global", refresh)

        self.assertIn("失败（RuntimeError: 目录检查失败）", result)
        self.assertNotIn("无变动", result)
        self.assertNotIn("未核对", result)

    def test_group_view_uses_live_member_filter_and_never_global_roles(self):
        class Bot:
            def guild_member_list(self, guild_id):
                async def members():
                    yield SimpleNamespace(user=SimpleNamespace(id="member-1"))

                return members()

        event = SimpleNamespace(
            user=SimpleNamespace(id="viewer"),
            guild=SimpleNamespace(id="group"),
            member=SimpleNamespace(roles=[]),
        )
        selected_roles = [SimpleNamespace(role_id="role", server_id="1")]
        report = SimpleNamespace(scope="group")
        with (
            mock.patch.object(
                endfield_plugin.account_store,
                "list_all_roles",
                return_value=selected_roles,
            ) as list_roles,
            mock.patch.object(
                endfield_plugin.ownership_stats_service,
                "build_report",
                return_value=report,
            ) as build_report,
            mock.patch.object(
                ownership_handlers,
                "render_ownership_stats",
                mock.AsyncMock(return_value="rendered"),
            ) as renderer,
        ):
            result = _ownership_reply(
                ownership_handlers._handle_ownership_stats,
                event,
                parse_command("持有率"),
                bot=Bot(),
            )

        self.assertEqual(result, "rendered")
        list_roles.assert_called_once_with({"member-1"})
        build_report.assert_called_once_with("group", selected_roles, refresh=None)
        renderer.assert_awaited_once_with(report)


if __name__ == "__main__":
    unittest.main()
