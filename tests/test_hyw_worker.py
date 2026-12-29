"""Tests for the isolated, idle-reclaimed HYW worker subprocess."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest

from plugins.hyw.worker import HywWorkerHost, WorkerRemoteError

_STUB_PACKAGE = {
    "__init__.py": '''
import asyncio
from types import SimpleNamespace
from .errors import FrontierError
from .rendering import RenderError

async def answer(prompt, *, send=None, on_event=None, **kwargs):
    prompt.encode("utf-8")  # Model request serialization requires valid Unicode.
    if on_event:
        on_event({"type": "model_start", "round": 1})
    if send:
        await send("progress:" + prompt)
    if prompt == "SLOW":
        await asyncio.sleep(5)
    if prompt == "FAIL_FRONTIER":
        raise FrontierError("boom sk-secret-123")
    if prompt == "FAIL_RENDER":
        err = RenderError("card broke")
        err.display_text = "fallback text"
        raise err
    return SimpleNamespace(
        kind="image",
        png=b"\\x89PNG-demo",
        text="answer:" + prompt,
        display_text="display:" + prompt,
        messages=[{"role": "user", "content": prompt}, {"role": "assistant", "content": "ok"}],
        links=["https://example.test/doc"],
        answer_ms=12,
        render_ms=34,
        render_error="",
    )
''',
    "agent.py": "class AgentLimitError(RuntimeError): pass\n",
    "errors.py": "class FrontierError(RuntimeError): pass\n",
    "rendering.py": "class RenderError(RuntimeError): pass\n",
    "source_titles.py": (
        "def source_key(url): return url\n"
        "def source_titles(messages): return {'https://example.test/doc': 'Example Doc'}\n"
    ),
}


class HywWorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="hyw_worker_stub_")
        root = Path(self._tmp.name)
        pkg = root / "hyw_frontier"
        pkg.mkdir()
        for name, content in _STUB_PACKAGE.items():
            (pkg / name).write_text(content, encoding="utf-8")
        repo_root = str(Path(__file__).resolve().parents[1])
        self._pythonpath = os.pathsep.join([str(root), repo_root])

    def tearDown(self) -> None:
        self._tmp.cleanup()

    async def test_runs_in_subprocess_streams_callbacks_and_reclaims_on_idle(self):
        loaded_before = "hyw_frontier" in sys.modules
        host = HywWorkerHost(extra_env={"PYTHONPATH": self._pythonpath, "PYTHONIOENCODING": "gbk"})
        self.addAsyncCleanup(host.close)
        sent: list[str] = []
        events: list[dict] = []

        async def send(msg: str):
            sent.append(msg)

        res = await host.run_answer(
            req_id="req1",
            prompt="中文测🌟",
            kwargs={},
            send=send,
            on_event=events.append,
            search_proxy="",
            secrets=("sk-secret-123",),
            idle_seconds=0.15,
        )
        # Running via isolated worker never imports hyw_frontier into the parent process!
        if not loaded_before:
            self.assertNotIn("hyw_frontier", sys.modules)
        self.assertEqual(sent, ["progress:中文测🌟"])
        self.assertEqual(events, [{"type": "model_start", "round": 1}])
        self.assertEqual(res.kind, "image")
        self.assertEqual(res.png, b"\x89PNG-demo")
        self.assertEqual(res.display_text, "display:中文测🌟")
        self.assertEqual(res.listed_sources, [{"title": "Example Doc", "url": "https://example.test/doc"}])
        self.assertTrue(host.alive)

        # Idle timeout automatically exits the worker process to free memory
        await asyncio.sleep(0.35)
        self.assertFalse(host.alive)

        # Next call transparently respawns a fresh worker
        res2 = await host.run_answer(
            req_id="req2",
            prompt="again",
            kwargs={},
            send=send,
            on_event=None,
            search_proxy="",
            secrets=(),
            idle_seconds=5.0,
        )
        self.assertEqual(res2.text, "answer:again")
        self.assertTrue(host.alive)

    async def test_errors_redaction_and_cancellation(self):
        host = HywWorkerHost(extra_env={"PYTHONPATH": self._pythonpath})
        self.addAsyncCleanup(host.close)

        async def noop(_msg: str):
            pass

        with self.assertRaises(WorkerRemoteError) as cm:
            await host.run_answer(
                req_id="err1",
                prompt="FAIL_FRONTIER",
                kwargs={},
                send=noop,
                on_event=None,
                search_proxy="",
                secrets=("sk-secret-123",),
                idle_seconds=5.0,
            )
        self.assertEqual(cm.exception.error_kind, "frontier")
        self.assertNotIn("sk-secret-123", cm.exception.summary)

        with self.assertRaises(WorkerRemoteError) as cm2:
            await host.run_answer(
                req_id="err2",
                prompt="FAIL_RENDER",
                kwargs={},
                send=noop,
                on_event=None,
                search_proxy="",
                secrets=(),
                idle_seconds=5.0,
            )
        self.assertEqual(cm2.exception.error_kind, "render")
        self.assertEqual(cm2.exception.display_text, "fallback text")

        # Cancel an in-flight request (/qstop)
        task = asyncio.create_task(
            host.run_answer(
                req_id="slow1",
                prompt="SLOW",
                kwargs={},
                send=noop,
                on_event=None,
                search_proxy="",
                secrets=(),
                idle_seconds=5.0,
            )
        )
        await asyncio.sleep(0.08)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        # Worker remains healthy for subsequent requests
        ok = await host.run_answer(
            req_id="after_cancel",
            prompt="ok",
            kwargs={},
            send=noop,
            on_event=None,
            search_proxy="",
            secrets=(),
            idle_seconds=5.0,
        )
        self.assertEqual(ok.text, "answer:ok")


if __name__ == "__main__":
    unittest.main()
