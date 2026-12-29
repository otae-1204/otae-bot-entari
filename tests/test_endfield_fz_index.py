"""FZ 夹具取自 2026-12-25 两张 wikiIndexTable 的第一行。"""
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from plugins.endfield.catalog import handlers
from plugins.endfield.catalog.views.equipment import build_fz_equipment_catalog_view
from plugins.endfield.catalog.views.weapons import build_fz_weapon_catalog_view


class FzIndexTests(unittest.IsolatedAsyncioTestCase):
    raw = json.loads((Path(__file__).parent / "fixtures/endfield_fz_index_tables.json").read_text("utf-8"))

    def test_index_table_rows(self):
        weapon = build_fz_weapon_catalog_view(self.raw["weapon"]).groups[0].items[0]
        self.assertEqual((weapon.name, weapon.weapon_type, weapon.max_atk), ("负山", "长柄武器", 500))
        equipment = build_fz_equipment_catalog_view(self.raw["equipment"]).groups[0].items[0]
        self.assertEqual((equipment.name, equipment.slot_type), ("集成实训护甲", "护甲"))
        with self.assertRaises(ValueError):
            build_fz_weapon_catalog_view(self.raw["equipment"])

    async def test_repeated_schema_errors_preserve_source_failure(self):
        from plugins.endfield.providers.repository import AkeDataIncomplete

        fetch = AsyncMock(return_value={})
        with (
            patch.object(handlers.client, "fz_article_by_title", fetch),
            patch.object(handlers, "_resolve_candidates_akedata", side_effect=AkeDataIncomplete("offline")),
            patch.dict(handlers._fz_roster_warn_after, {}, clear=True),
            patch.object(handlers.logger, "warning"),
        ):
            for _ in range(2):
                with self.assertRaises(AkeDataIncomplete):
                    await handlers._resolve_candidates_from_sources("equipment", "集成实训护甲")
            self.assertEqual(fetch.await_count, 2)

    async def test_only_warnings_are_throttled_and_recovered_data_is_used_immediately(self):
        fetch = AsyncMock(side_effect=[{}, {}, self.raw["weapon"], {}])
        with (
            patch.object(handlers.client, "fz_article_by_title", fetch),
            patch.dict(handlers._fz_roster_warn_after, {}, clear=True),
            patch.object(handlers, "perf_counter", return_value=10) as clock,
            patch.object(handlers.logger, "warning") as warning,
        ):
            resolve = handlers._resolve_candidates_from_sources
            self.assertEqual(await resolve("weapon", "负山", "fz"), [])
            self.assertEqual(await resolve("weapon", "负山", "fz"), [])
            warning.assert_called_once()
            self.assertEqual((await resolve("weapon", "负山", "fz"))[0].key, "武器/负山")
            clock.return_value = 311
            self.assertEqual(await resolve("weapon", "负山", "fz"), [])
            self.assertEqual(warning.call_count, 2)
