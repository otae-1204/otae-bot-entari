from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

from arclet.letoderea.exceptions import ExitState

import plugins.endfield.account.binding as account_binding
import plugins.endfield.account.handlers as account_handlers
import plugins.endfield.handlers as endfield
from plugins.endfield.catalog import commands as commands_module


class EndfieldCalendarCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_calendar_finish_stop_is_propagated_without_failure_reply(self):
        session = mock.AsyncMock()
        session.send.side_effect = ExitState.stop
        command = commands_module.parse_command("日历")

        with mock.patch.object(
            endfield,
            "_render_current_version_calendar",
            new=mock.AsyncMock(return_value=b"\x89PNG\r\n\x1a\n"),
        ):
            with self.assertRaises(ExitState):
                await endfield._handle_command(session, None, command)

        session.send.assert_awaited_once()


class EndfieldCurrencyLogCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_currency_finish_stop_is_propagated_without_fallback_error(self):
        session = mock.AsyncMock()
        session.send.side_effect = ExitState.stop
        role = mock.Mock(masked_uid="****1234", nickname="测试角色", role_id="role")
        command = commands_module.ParsedEndfieldCommand("currency_log")
        empty_logs = {1: (), 2: (), 3: ()}

        with (
            mock.patch.object(endfield.account_store, "decrypt_token", return_value="token"),
            mock.patch.object(account_handlers, "decode_account_credential", return_value=(account_binding.ACCOUNT_PROVIDER_CN, "raw")),
            mock.patch.object(account_handlers, "is_asia_role", return_value=False),
            mock.patch.object(account_handlers, "resolve_query_dates", return_value=(date(2026, 8, 1), date(2026, 8, 12))),
            mock.patch.object(endfield.official_client, "currency_logs", new=mock.AsyncMock(return_value=empty_logs)),
            mock.patch.object(endfield.account_store, "upsert_currency_logs", return_value=0),
            mock.patch.object(endfield.account_store, "list_currency_logs", return_value=empty_logs),
            mock.patch.object(account_handlers, "draw_currency_log_cards", new=mock.AsyncMock(return_value=(b"png",))),
        ):
            with self.assertRaises(ExitState):
                await account_handlers._render_account_currency(
                    session,
                    role,
                    command,
                    mock.Mock(),
                    group=True,
                )

        session.send.assert_awaited_once()


class VersionCalendarEntryPaletteTests(unittest.TestCase):
    def test_every_manifest_entry_title_contrasts_with_its_own_shade(self):
        from plugins.endfield.calendar import draw
        from plugins.endfield.calendar.akedata import load_calendar_manifest

        for entry in load_calendar_manifest().entries:
            palette = draw.entry_palette(entry.style)
            with self.subTest(title=entry.title, style=entry.style):
                # 标题压在遮罩上，遮罩用的就是首个色标，所以两者的对比度即标题可读性。
                self.assertGreaterEqual(draw.contrast_ratio(palette.ink, palette.lead), 4.5)

    def test_dark_backgrounds_get_light_ink_and_dark_shade(self):
        from plugins.endfield.calendar import draw

        for style in ("dark yellow", "event black", "event dark red", "event story violet",
                      "event gold thin", "event supply", "event puzzle", "gameplay black", "hero teal"):
            palette = draw.entry_palette(style)
            with self.subTest(style=style):
                self.assertEqual(palette.ink, draw.LIGHT_INK)
                self.assertLess(max(palette.lead), 64)
        for style in ("steel", "region slate", "event yellow", "gameplay orange pale", "standard"):
            with self.subTest(style=style):
                self.assertEqual(draw.entry_palette(style).ink, draw.DARK_INK)

    def test_rendered_shade_follows_entry_background_not_fixed_white(self):
        from plugins.endfield.calendar import draw
        from plugins.endfield.calendar.akedata import load_calendar_manifest

        rendered = draw.render_version_calendar_html(load_calendar_manifest())
        self.assertNotIn("rgba(255,255,255,.97) 8%", rendered)
        self.assertIn("--entry-ink:#ffffff;", rendered)
        self.assertIn("--shade:19,23,25", rendered)  # dark 底色 #131719


class VersionCalendarWeaponPoolTimeTests(unittest.TestCase):
    def test_weapon_pool_entries_use_open_window_not_top_banner_window(self):
        from plugins.endfield.calendar import akedata

        calendar = akedata.load_calendar_manifest()
        weapon_entries = [entry for entry in calendar.entries if entry.source_kind == "weapon_pool"]
        self.assertTrue(weapon_entries)
        for entry in weapon_entries:
            with self.subTest(title=entry.title):
                # 不给 time_id 就会落到 clientTopTimeId（置顶期），旧版本的池会缩成细缝。
                self.assertTrue(entry.source_time_id)

        # 与线上 TableCfg 同形：置顶期只到 1.3 结束，开放期延续到 1.4 末。
        times = {
            "time_special_1_3_2": {"timeRangeList": [
                {"openTime": "2026/6/26 12:00:00", "closeTime": "2026/7/16 6:00:00"},
            ]},
            "time_weaponbox_1_3_2": {"timeRangeList": [
                {"openTime": "2026/6/26 12:00:00", "closeTime": "2026/9/2 6:00:00"},
            ]},
        }
        weapon_pools = {
            "weponbox_1_3_2": {
                "name": {"id": "pool-name"},
                "clientTopTimeId": "time_special_1_3_2",
                "upWeaponIds": ["wpn_lance_0015"],
            }
        }
        version = akedata.AkeDataVersion("1.4-test", "public/test/TableCfg", "")
        hydrated = akedata.hydrate_calendar_from_akedata(
            calendar, version, {}, times, {}, weapon_pools, {"pool-name": "染赤申领"},
        )
        entry = next(entry for entry in hydrated.entries if entry.source_id == "weponbox_1_3_2")
        self.assertEqual(entry.title, "染赤申领")
        self.assertEqual(entry.end_at, "2026-09-02T06:00:00+08:00")
        self.assertEqual(entry.start_at, "2026-06-26T12:00:00+08:00")


def _calendar_entry(title, start_at, end_at, *, lane=0, section="event"):
    from plugins.endfield.calendar.akedata import VersionCalendarEntry

    return VersionCalendarEntry(
        section=section, lane=lane, title=title, subtitle="", start_at=start_at, end_at=end_at,
        style="event", accent="", art_url="", source_kind="", source_id="", source_time_id="",
    )


class VersionCalendarLayoutTests(unittest.TestCase):
    START = "2026-07-16T00:00:00+08:00"
    END = "2026-09-02T04:00:00+08:00"

    def _calendar(self, *entries, rows=12):
        from plugins.endfield.calendar.akedata import VersionCalendar, VersionCalendarSection

        return VersionCalendar(
            version="1.4", title="向渊行", english_title="", starts_at=self.START, ends_at=self.END,
            official_source="https://example.invalid", revision="test",
            sections=(VersionCalendarSection("event", "活动", "", "◆", "#c90016", rows, 42),),
            entries=entries,
        )

    def test_first_and_last_day_entries_snap_to_track_ends(self):
        from datetime import datetime

        from plugins.endfield.calendar import draw

        start, end = datetime.fromisoformat(self.START), datetime.fromisoformat(self.END)
        opening = draw.entry_span(
            _calendar_entry("首日", "2026-07-16T11:00:00+08:00", "2026-09-02T06:00:00+08:00"), start, end,
        )
        self.assertEqual((opening.left, opening.right), (0.0, 100.0))
        carried = draw.entry_span(
            _calendar_entry("上版本延续", "2026-06-26T12:00:00+08:00", "2026-08-09T12:00:00+08:00"), start, end,
        )
        self.assertEqual(carried.left, 0.0)
        self.assertEqual(f"{carried.starts_at:%m.%d}", "07.16")
        middle = draw.entry_span(
            _calendar_entry("期中", "2026-08-09T12:00:00+08:00", "2026-08-13T04:00:00+08:00"), start, end,
        )
        total = (end - start).total_seconds()
        expected_left = (datetime.fromisoformat("2026-08-09T12:00:00+08:00") - start).total_seconds() / total * 100
        self.assertAlmostEqual(middle.left, expected_left)
        self.assertLess(middle.right, 100.0)

    def test_lanes_pack_overlapping_apart_and_share_disjoint_ones(self):
        from plugins.endfield.calendar import draw

        calendar = self._calendar(
            _calendar_entry("A", "2026-07-16T12:00:00+08:00", "2026-08-09T12:00:00+08:00", lane=0),
            _calendar_entry("B", "2026-07-30T12:00:00+08:00", "2026-08-13T04:00:00+08:00", lane=5),
            _calendar_entry("C", "2026-08-09T12:00:00+08:00", "2026-09-02T04:00:00+08:00", lane=9),
            # 同一 lane 的两期互不重叠时整组放在一起。
            _calendar_entry("D1", "2026-08-02T04:00:00+08:00", "2026-08-09T04:00:00+08:00", lane=11),
            _calendar_entry("D2", "2026-08-26T04:00:00+08:00", "2026-09-02T04:00:00+08:00", lane=11),
        )
        (layout,) = draw.layout_sections(calendar)
        lanes = {entry.title: entry.lane for entry, _span in layout.entries}
        self.assertEqual(lanes["A"], 0)
        self.assertEqual(lanes["C"], 0)  # A 在 C 开始那一刻结束，可共用
        self.assertEqual(lanes["B"], 1)
        self.assertEqual(lanes["D1"], lanes["D2"])
        self.assertEqual(lanes["D1"], 2)
        self.assertEqual(layout.rows, 3)

    def test_self_overlapping_lane_group_is_split(self):
        from plugins.endfield.calendar import draw

        calendar = self._calendar(
            _calendar_entry("X1", "2026-07-20T12:00:00+08:00", "2026-08-09T12:00:00+08:00", lane=0),
            _calendar_entry("X2", "2026-08-01T12:00:00+08:00", "2026-08-20T12:00:00+08:00", lane=0),
        )
        (layout,) = draw.layout_sections(calendar)
        self.assertEqual(sorted(entry.lane for entry, _span in layout.entries), [0, 1])

    def test_manifest_layout_has_no_overlap_within_a_lane_and_shrinks_height(self):
        from plugins.endfield.calendar import draw
        from plugins.endfield.calendar.akedata import load_calendar_manifest

        calendar = load_calendar_manifest()
        layouts = draw.layout_sections(calendar)
        for layout in layouts:
            by_lane = {}
            for entry, span in layout.entries:
                by_lane.setdefault(entry.lane, []).append((entry.title, span))
            for lane, items in by_lane.items():
                for position, (title, span) in enumerate(items):
                    for other_title, other in items[position + 1:]:
                        with self.subTest(section=layout.section.id, lane=lane, pair=(title, other_title)):
                            self.assertFalse(span.overlaps(other))
            self.assertLessEqual(layout.rows, layout.section.rows)
        rows = {layout.section.id: layout.rows for layout in layouts}
        self.assertEqual(rows["event"], 8)
        self.assertEqual(rows["gacha"], 1)
        height = draw.version_calendar_height(layouts)
        self.assertLess(height, draw.CALENDAR_HEIGHT)
        rendered = draw.render_version_calendar_html(calendar)
        self.assertIn(f"height: {height}px;", rendered)
        self.assertIn('data-section="event" data-rows="8"', rendered)
