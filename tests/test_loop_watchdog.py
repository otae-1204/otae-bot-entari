"""Event-loop watchdog: lag reporting, escalation and lifecycle."""

from __future__ import annotations

import unittest

from otae_bot.infrastructure import loop_watchdog


class LoopWatchdogTests(unittest.IsolatedAsyncioTestCase):
    def test_lag_levels_follow_the_configured_thresholds(self):
        level = loop_watchdog._lag_level
        self.assertIsNone(level(0.0, 0.2, 1.0))
        self.assertIsNone(level(0.199, 0.2, 1.0))
        self.assertEqual(level(0.2, 0.2, 1.0), "WARNING")
        self.assertEqual(level(0.999, 0.2, 1.0), "WARNING")
        self.assertEqual(level(1.0, 0.2, 1.0), "ERROR")

    async def test_start_is_idempotent_and_close_leaves_no_task(self):
        self.addAsyncCleanup(loop_watchdog.close_loop_watchdog)

        first = await loop_watchdog.start_loop_watchdog(interval_seconds=0.05)
        self.assertFalse(first.done())
        self.assertEqual(first.get_name(), "loop-watchdog")
        self.assertIs(
            await loop_watchdog.start_loop_watchdog(interval_seconds=0.05), first
        )

        await loop_watchdog.close_loop_watchdog()
        self.assertTrue(first.cancelled())
        self.assertIsNone(loop_watchdog._task)

        second = await loop_watchdog.start_loop_watchdog(interval_seconds=0.05)
        self.assertIsNot(second, first)
        self.assertFalse(second.done())

