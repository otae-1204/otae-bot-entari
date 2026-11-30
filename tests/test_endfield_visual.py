from __future__ import annotations

import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image

from plugins.endfield.rendering import cards as draw
from otae_bot.infrastructure.rendering.browser import screenshot_web_element


class EndfieldVisualRegressionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def tearDownClass(cls):
        # One Chromium launch for the whole class; relaunching per test only adds startup time.
        from otae_bot.infrastructure.rendering.browser import close_browser

        asyncio.run(close_browser())
        super().tearDownClass()

    async def asyncSetUp(self):
        self.remote_assets = patch.object(draw, "fetch_many_resilient", AsyncMock(return_value=({}, {})))
        self.remote_assets.start()

    async def asyncTearDown(self):
        from otae_bot.infrastructure.http.client import close_http_client
        from otae_bot.infrastructure.rendering.executor import close_image_executor

        self.remote_assets.stop()
        await close_image_executor()
        await close_http_client()

    async def test_strict_height_rejects_oversized_element(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oversized.html"
            path.write_text('<div id="card" style="width:100px;height:200px"></div>', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "exceeds limit"):
                await screenshot_web_element(
                    path.resolve().as_uri(),
                    "#card",
                    viewport=(100, 1),
                    max_height=100,
                    strict_max_height=True,
                    settle_ms=0,
                )

    async def test_cdp_export_captures_the_measured_element(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cdp-export.html"
            path.write_text(
                '<style>html,body{margin:0}.card{width:120px;height:80px;background:#286cd6}</style>'
                '<div class="card"></div>',
                encoding="utf-8",
            )
            content = await screenshot_web_element(
                path.resolve().as_uri(),
                ".card",
                viewport=(120, 80),
                settle_ms=0,
                wait_for_fonts=True,
                resource_wait_timeout_ms=1000,
                screenshot_backend="cdp",
            )
            image = Image.open(io.BytesIO(content))
            self.assertEqual(image.size, (120, 80))

    async def test_parallel_renders_keep_their_own_scale_factor(self):
        from otae_bot.infrastructure.rendering.browser import browser_queue_snapshot

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scale.html"
            path.write_text(
                '<style>html,body{margin:0}.card{width:120px;height:80px;background:#286cd6}</style>'
                '<div class="card"></div>',
                encoding="utf-8",
            )
            scales = (1.0, 2.0, 1.25, 2.0)
            shots = await asyncio.gather(
                *(
                    screenshot_web_element(
                        path.resolve().as_uri(),
                        ".card",
                        viewport=(120, 80),
                        settle_ms=0,
                        device_scale_factor=scale,
                    )
                    for scale in scales
                )
            )
        sizes = [Image.open(io.BytesIO(shot)).size for shot in shots]
        self.assertEqual(sizes, [(round(120 * scale), round(80 * scale)) for scale in scales])
        snapshot = browser_queue_snapshot()
        self.assertEqual(snapshot["inflight"], 0)
        self.assertLessEqual(snapshot["contexts"], snapshot["concurrency"])


if __name__ == "__main__":
    unittest.main()
