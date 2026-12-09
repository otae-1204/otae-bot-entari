"""Event-loop watchdog: lag reporting, escalation and lifecycle."""

from __future__ import annotations

import asyncio
import time
import unittest

from loguru import logger

from otae_bot.infrastructure import loop_watchdog


class LoopWatchdogTests(unittest.IsolatedAsyncioTestCase):
    def capture(self) -> list[tuple[str, str]]:
        """Collect ``(level, message)`` pairs from the shared loguru logger."""
        records: list[tuple[str, str]] = []

        def sink(message):
            records.append((message.record["level"].name, message.record["message"]))

        sink_id = logger.add(sink, level="DEBUG", format="{message}")
        self.addCleanup(logger.remove, sink_id)
        return records

    async def run_watchdog(self, records: list[tuple[str, str]], block_seconds: float, **options) -> None:
        """Block the loop for ``block_seconds`` while a watchdog with the given options runs.

        The measured lag lies between ``block_seconds - interval_seconds`` and
        ``block_seconds``, so the thresholds below are chosen against that window.
        """
        task = asyncio.create_task(loop_watchdog.watch_loop(**options))
        try:
            await asyncio.sleep(0.03)  # let the watchdog enter its sleep
            time.sleep(block_seconds)  # a blocking call on the event loop thread
            await asyncio.sleep(0.03)  # let it measure the overrun and log
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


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

