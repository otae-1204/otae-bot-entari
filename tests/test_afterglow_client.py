from __future__ import annotations

import asyncio
import base64
import collections
import functools
import io
import json
import unittest
from unittest.mock import patch

import httpx
from afterglow_frame import builders as b
from PIL import Image

from otae_bot.config import settings
from otae_bot.infrastructure.rendering import afterglow, render_stats

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
URL = "http://127.0.0.1:41770"


def _doc():
    return b.document(b.text("hello"), title="t", locale="zh-CN")


class AfterglowClientTests(unittest.IsolatedAsyncioTestCase):
    def serve(self, handler, url: str = URL):
        """Route the module's httpx client to ``handler`` under ``otae.render.url = url``."""
        self.requests: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        factory = functools.partial(httpx.AsyncClient, transport=httpx.MockTransport(record))
        for context in (
            settings.override({"otae": {"render": {"url": url}}}),
            patch.object(afterglow.httpx, "AsyncClient", factory),
        ):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.addAsyncCleanup(afterglow.close_render_client)
        log = patch.object(render_stats, "_render_log", collections.deque(maxlen=10))
        log.__enter__()
        self.addCleanup(log.__exit__, None, None, None)

    def timings(self) -> dict:
        return render_stats.render_timing_snapshot(source=render_stats.AFTERGLOW)

    async def test_render_png_posts_document_and_returns_bytes(self):
        self.serve(lambda request: httpx.Response(
            200, content=PNG, headers={"Content-Type": "image/png", "X-Afterglow-Width": "10"}
        ))
        content = await afterglow.render_png(_doc(), width=640, label="demo")
        self.assertEqual(content, PNG)
        request = self.requests[0]
        self.assertEqual(str(request.url), f"{URL}/render")
        body = json.loads(request.content)
        self.assertEqual(body["width"], 640)
        self.assertIn("hello", json.dumps(body["document"], ensure_ascii=False))
        timing = self.timings()
        self.assertEqual((timing["count"], timing["failures"]), (1, 0))
        self.assertEqual(afterglow.render_queue_snapshot()["inflight"], 0)

    async def test_failed_renders_are_counted_but_not_timed(self):
        self.serve(lambda request: httpx.Response(400, json={"error": "invalid document"}))
        with self.assertRaises(afterglow.RenderError):
            await afterglow.render_png(_doc())
        self.assertEqual(self.timings(), {"count": 0, "failures": 1, "mean": None, "p95": None})
        self.assertEqual(render_stats.render_timing_snapshot(source=render_stats.BROWSER)["failures"], 0)

    async def test_busy_server_retry_shows_as_waiting_and_counts_in_time(self):
        answers = iter([httpx.Response(503, json={"error": "busy"}, headers={"Retry-After": "0"}),
                        httpx.Response(200, content=PNG, headers={"Content-Type": "image/png"})])
        self.serve(lambda request: next(answers))
        seen = []
        real_sleep = asyncio.sleep

        async def sleep(delay):
            seen.append(afterglow.render_queue_snapshot())
            await real_sleep(0)

        with patch.object(afterglow.asyncio, "sleep", sleep), patch.object(afterglow, "logger") as log:
            self.assertEqual(await afterglow.render_png(_doc(), label="busy"), PNG)
        self.assertEqual([(state["inflight"], state["waiting"]) for state in seen], [(1, 1)])
        self.assertEqual(afterglow.render_queue_snapshot()["waiting"], 0)
        self.assertEqual(self.timings()["count"], 1)
        self.assertIn("retries=1", log.debug.call_args.args[0])


    async def test_empty_url_is_unavailable(self):
        self.serve(lambda request: httpx.Response(500), url="")
        with self.assertRaises(afterglow.RenderUnavailable):
            await afterglow.render_png(_doc())
        self.assertEqual(self.requests, [])

    async def test_refused_connection_is_unavailable(self):
        def refuse(request):
            raise httpx.ConnectError("refused", request=request)

        self.serve(refuse)
        with patch.object(afterglow.asyncio, "sleep", return_value=None):
            with self.assertRaises(afterglow.RenderUnavailable):
                await afterglow.render_png(_doc())

    async def test_refused_document_is_a_render_error(self):
        self.serve(lambda request: httpx.Response(
            400, json={"error": "invalid document", "issues": [{"path": ["root"], "message": "bad"}]}
        ))
        with self.assertRaises(afterglow.RenderError) as caught:
            await afterglow.render_png(_doc())
        self.assertNotIsInstance(caught.exception, afterglow.RenderUnavailable)


    async def test_probe_logs_and_never_raises(self):
        def refuse(request):
            raise httpx.ConnectError("refused", request=request)

        self.serve(refuse)
        with patch.object(afterglow, "logger") as log:
            await afterglow.probe_render_server()
        log.warning.assert_called_once()

        await afterglow.close_render_client()
        self.serve(lambda request: httpx.Response(
            200, json={"ok": True, "backend": "takumi", "warm": True, "maxConcurrent": 3}
        ))
        with patch.object(afterglow, "logger") as log, patch.object(afterglow, "_server_capacity", None):
            await afterglow.probe_render_server()
            self.assertEqual(afterglow.render_queue_snapshot()["concurrency"], 3)
        self.assertIn("backend=takumi", log.info.call_args.args[0])
        self.assertEqual(str(self.requests[-1].url), f"{URL}/health")


class AssetSourceTests(unittest.TestCase):
    def test_local_src_serves_only_shipped_assets(self):
        self.assertEqual(
            afterglow.local_src("plugins/endfield/assets/fonts/a.ttf"), "/plugins/endfield/assets/fonts/a.ttf"
        )
        self.assertEqual(afterglow.local_src(afterglow.REPO_ROOT / "assets" / "image" / "x.png"), "/assets/image/x.png")
        for path in ("data/cache/x.png", ".env", "plugins/endfield/config.py", "../outside.png", "/etc/passwd", "assets/icon.svg"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                afterglow.local_src(path)

    def test_data_uri_sniffs_image_types(self):
        self.assertEqual(afterglow.data_uri(PNG), "data:image/png;base64," + base64.b64encode(PNG).decode())
        self.assertTrue(afterglow.data_uri(b"\xff\xd8\xff\xe0rest").startswith("data:image/jpeg;"))
        self.assertTrue(afterglow.data_uri(b"RIFF\0\0\0\0WEBPVP8 ").startswith("data:image/webp;"))
        with self.assertRaises(ValueError):
            afterglow.data_uri(b"<html>")

    def test_inline_svg_is_rasterized_at_the_card_scale(self):
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="40" height="40">'
               '<path d="M0 0H1V40H0Z" fill="#112233"/></svg>')
        for ratio, side in ((2, 80), (1.5, 60), (1, 40)):
            uri = afterglow.svg_uri(svg, pixel_ratio=ratio)
            header, payload = uri.split(",", 1)
            self.assertEqual(header, "data:image/png;base64")
            with Image.open(io.BytesIO(base64.b64decode(payload))) as tile:
                self.assertEqual(tile.size, (side, side))
                self.assertEqual(tile.getpixel((0, 0)), (17, 34, 51, 255))
                self.assertEqual(tile.getpixel((side - 1, 0))[3], 0)

    def test_raw_svg_is_not_an_inline_raster_asset(self):
        for mime in (None, "image/svg+xml", "image/png"):
            with self.assertRaises(ValueError):
                afterglow.data_uri(b'<svg xmlns="http://www.w3.org/2000/svg"/>', mime)


if __name__ == "__main__":
    unittest.main()
