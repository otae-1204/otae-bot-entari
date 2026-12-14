"""插件构造媒体元素只经 otae_bot.messaging.media：字节进、data: 出，不落临时文件。"""

from __future__ import annotations

import asyncio
import base64
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock

from otae_bot.messaging import media

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(40))
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(20)


class MediaHelperTests(unittest.TestCase):
    def test_png_and_image_are_inline_data(self):
        self.assertEqual(str(media.png(PNG)), f'<img src="data:image/png;base64,{base64.b64encode(PNG).decode()}"/>')
        self.assertTrue(media.image(JPEG, "image/jpeg").src.startswith("data:image/jpeg;base64,"))
        self.assertTrue(media.image(PNG).src.startswith("data:image/png;base64,"))
        # 认不出类型时按 PNG 标注，交给平台嗅探
        self.assertTrue(media.image(b"not an image").src.startswith("data:image/png;base64,"))

    def test_file_keeps_its_name_and_type(self):
        element = media.file(b"hello", "notes.txt")
        self.assertEqual(element.title, "notes.txt")
        self.assertTrue(element.src.startswith("data:text/plain;base64,"))

    def test_image_file_reads_bytes_and_caches_until_the_file_changes(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "help.png"
            path.write_bytes(PNG)
            first = media.image_file(path)
            self.assertNotIn("file:", first.src)
            self.assertEqual(base64.b64decode(first.src.partition(",")[2]), PNG)
            self.assertIs(media.read_asset(path), media.read_asset(path))
            path.write_bytes(PNG + b"v2")
            os.utime(path, ns=(1, 2))
            self.assertEqual(media.read_asset(path), PNG + b"v2")



class ImagePageDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_failure_and_cancellation_propagate_without_a_partial_count(self):
        pages = [media.png(b"one"), media.png(b"two")]
        session = SimpleNamespace(send=AsyncMock(side_effect=RuntimeError("first page failed")))
        with self.assertRaisesRegex(RuntimeError, "first page failed"):
            await media.send_image_pages(session, pages)
        session.send = AsyncMock(side_effect=[None, asyncio.CancelledError()])
        with self.assertRaises(asyncio.CancelledError):
            await media.send_image_pages(session, pages)


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_internal_url_goes_through_the_in_process_proxy(self):
        from starlette.responses import Response

        from otae_bot.messaging.media import download

        server = SimpleNamespace(fetch_proxy=AsyncMock(return_value=Response(b"payload")))
        account = SimpleNamespace(protocol=SimpleNamespace(server=server), download=AsyncMock())
        self.assertEqual(await download(account, "internal:qq-client/1/_file/x"), b"payload")
        self.assertEqual(server.fetch_proxy.await_args.args[0], "internal:qq-client/1/_file/x")
        account.download.assert_not_awaited()

    async def test_temporary_upload_file_response_is_read_from_disk(self):
        import tempfile

        from starlette.responses import FileResponse

        from otae_bot.messaging.media import download

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.bin"
            path.write_bytes(b"on disk")
            server = SimpleNamespace(fetch_proxy=AsyncMock(return_value=FileResponse(path)))
            account = SimpleNamespace(protocol=SimpleNamespace(server=server))
            self.assertEqual(await download(account, "internal:qq-client/1/_tmp/f.bin"), b"on disk")

    async def test_errors_propagate_and_other_urls_use_the_stock_download(self):
        from otae_bot.messaging.media import download

        server = SimpleNamespace(fetch_proxy=AsyncMock(side_effect=FileNotFoundError("gone")))
        account = SimpleNamespace(protocol=SimpleNamespace(server=server), download=AsyncMock(return_value=b"http"))
        with self.assertRaises(FileNotFoundError):
            await download(account, "internal:qq-client/1/_file/x")
        self.assertEqual(await download(account, "https://example.com/a.json"), b"http")
        remote = SimpleNamespace(protocol=SimpleNamespace(), download=AsyncMock(return_value=b"remote"))
        self.assertEqual(await download(remote, "internal:qq-client/1/_file/x"), b"remote")

if __name__ == "__main__":
    unittest.main()
