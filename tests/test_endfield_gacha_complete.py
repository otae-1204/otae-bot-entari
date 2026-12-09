"""抽卡记录补齐：赠礼与抽取同库但统计只算抽取，撞号不覆盖，原始返回另表保存，旧库迁移。"""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from plugins.endfield.account.store import EndfieldStore, GachaRecord

ROLE = SimpleNamespace(role_id="test", server_id="1")
DRAW = GachaRecord(
    "test", "1", "special_1_6_1", "万物更新", "E_CharacterGachaPoolType_Special", "1434", 1767200000,
    "chr_x", "某干员", 6, "角色", kind="draw", gacha_ts_ms=1767200000123, raw='{"seqId":"1434"}',
)
GIFT = replace(
    DRAW, seq_id="1435", item_id="", item_name="", rarity=0, kind="gift_operator_token",
    name_text="祀的信物", raw='{"kind":"gift_operator_token","seqId":"1435"}',
)


class GachaCompleteStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = EndfieldStore(":memory:")

    def tearDown(self):
        self.store.close()

    def _raw(self) -> dict[str, str]:
        rows = self.store.conn.execute(
            "SELECT r.seq_id, w.raw FROM gacha_record_raw w JOIN gacha_records r ON r.id = w.record_id"
        ).fetchall()
        return {str(row["seq_id"]): str(row["raw"]) for row in rows}

    def test_gifts_are_stored_but_only_draws_count(self):
        # 返回值是新增的抽取条数（「新增收录 N 条」），赠礼入库但不计。
        self.assertEqual(self.store.insert_gacha_records([DRAW, GIFT]), 1)
        self.assertEqual([r.seq_id for r in self.store.list_gacha_records(ROLE)], ["1434"])
        self.assertEqual(self.store.count_gacha_records(ROLE), 1)
        events = self.store.list_gacha_events(ROLE)
        self.assertEqual([(r.seq_id, r.kind) for r in events], [("1434", "draw"), ("1435", "gift_operator_token")])
        self.assertEqual((events[1].name_text, events[0].gacha_ts_ms), ("祀的信物", 1767200000123))

    def test_gift_with_a_draw_item_id_still_stays_out_of_statistics(self):
        # 武器赠礼带 weaponId：不能靠 item_id <> '' 碰巧排除。
        weapon_gift = replace(GIFT, item_id="wpn_x", item_name="玉中身", item_type="武器", kind="gift_weapon")
        self.store.insert_gacha_records([DRAW, weapon_gift])
        self.assertEqual([r.seq_id for r in self.store.list_gacha_records(ROLE, limit=100)], ["1434"])

    def test_kind_collision_keeps_the_stored_row(self):
        self.store.insert_gacha_records([DRAW])
        clash = replace(GIFT, seq_id=DRAW.seq_id)
        self.assertEqual(self.store.insert_gacha_records([clash]), 0)
        (row,) = self.store.list_gacha_events(ROLE)
        self.assertEqual((row.kind, row.item_name), ("draw", "某干员"))
        self.assertEqual(self._raw(), {"1434": '{"seqId":"1434"}'})

    def test_resync_fills_new_columns_on_existing_rows_and_updates_raw(self):
        legacy = replace(DRAW, gacha_ts_ms=0, raw="")
        self.store.insert_gacha_records([legacy])
        self.assertEqual(self._raw(), {})
        self.assertEqual(self.store.insert_gacha_records([replace(DRAW, raw='{"v":2}')]), 0)
        (row,) = self.store.list_gacha_events(ROLE)
        self.assertEqual(row.gacha_ts_ms, 1767200000123)
        self.assertEqual(self._raw(), {"1434": '{"v":2}'})

    def test_records_read_back_without_raw(self):
        self.store.insert_gacha_records([DRAW])
        self.assertEqual(self.store.list_gacha_records(ROLE)[0].raw, "")


class GachaCompleteMigrationTests(unittest.TestCase):
    def test_legacy_rows_become_draws(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "endfield.db"
            conn = sqlite3.connect(path)
            conn.execute(
                """CREATE TABLE gacha_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, role_id TEXT NOT NULL, server_id TEXT NOT NULL,
                    pool_id TEXT NOT NULL, pool_name TEXT NOT NULL DEFAULT '', pool_type TEXT NOT NULL DEFAULT '',
                    seq_id TEXT NOT NULL, gacha_ts INTEGER NOT NULL DEFAULT 0, item_id TEXT NOT NULL DEFAULT '',
                    item_name TEXT NOT NULL DEFAULT '', rarity INTEGER NOT NULL DEFAULT 0, item_type TEXT NOT NULL,
                    weapon_type TEXT NOT NULL DEFAULT '', is_new INTEGER NOT NULL DEFAULT 0,
                    is_free INTEGER NOT NULL DEFAULT 0, pool_version INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL, UNIQUE(role_id, server_id, pool_id, seq_id))"""
            )
            conn.execute(
                "INSERT INTO gacha_records(role_id, server_id, pool_id, seq_id, gacha_ts, item_id, item_name, rarity,"
                " item_type, created_at) VALUES('test', '1', 'p', '7', 1767200000, 'chr_x', '某干员', 6, '角色', 0)"
            )
            conn.commit()
            conn.close()
            store = EndfieldStore(path)
            try:
                (row,) = store.list_gacha_records(ROLE)
                self.assertEqual((row.kind, row.gacha_ts_ms, row.name_text), ("draw", 0, ""))
                self.assertEqual(store.insert_gacha_records([replace(DRAW, pool_id="p", seq_id="7")]), 0)
                self.assertEqual(store.list_gacha_events(ROLE)[0].gacha_ts_ms, 1767200000123)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
