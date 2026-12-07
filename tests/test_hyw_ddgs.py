"""HYW 的 DDGS 搜索在独立进程里跑：工作进程原生崩溃（primp abort）只让本次搜索失败，不拖垮机器人。"""
from __future__ import annotations

import asyncio
import os
import time
import unittest
from multiprocessing.connection import wait as wait_for_exit
from unittest.mock import patch

import pytest

pytest.importorskip("hyw_frontier")
pytest.importorskip("ddgs")

from ddgs.exceptions import DDGSException, RatelimitException, TimeoutException
from hyw_frontier import ddgs as ddgs_module
from hyw_frontier.ddgs import DDGSClient, _search_worker, shutdown_search_workers
from hyw_frontier.jina import JinaError

from tests.support.hyw_ddgs_workers import fake_search_worker


class _FakeDDGS:
    threads = None
    outcome: object = None
    seen: dict | None = None

    def __init__(self, proxy=None, timeout=None):
        _FakeDDGS.seen = {"proxy": proxy, "timeout": timeout, "env": os.environ.get("DDGS_PROXY")}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def _run(self, **params):
        _FakeDDGS.seen["params"] = params
        if isinstance(_FakeDDGS.outcome, BaseException):
            raise _FakeDDGS.outcome
        return _FakeDDGS.outcome

    text = images = _run


class WorkerResultTests(unittest.TestCase):
    """The child turns SDK exceptions into plain (kind, payload) tuples."""

    def run_worker(self, outcome, **kwargs):
        _FakeDDGS.outcome = outcome
        with patch("ddgs.DDGS", _FakeDDGS), patch.dict(os.environ, {"DDGS_PROXY": "http://stale:1"}):
            return _search_worker({"query": "q", "backend": "auto"}, kwargs.get("images", False),
                                  kwargs.get("proxy"), 10)

    def test_payload_is_returned_as_is(self):
        rows = [{"href": "https://example.com/", "title": "t"}]
        self.assertEqual(self.run_worker(rows), ("ok", rows))
        self.assertEqual(_FakeDDGS.threads, ddgs_module.WORKER_ENGINE_THREADS)

    def test_error_kinds(self):
        self.assertEqual(self.run_worker(TimeoutException("timed out")), ("timeout", None))
        self.assertEqual(self.run_worker(RatelimitException("429")), ("ratelimit", None))
        self.assertEqual(self.run_worker(DDGSException("No results found.")), ("ok", []))
        self.assertEqual(self.run_worker(DDGSException("boom")), ("upstream", None))
        self.assertEqual(self.run_worker(ValueError("unexpected")), ("upstream", None))

    def test_proxy_is_explicit_and_stale_environment_is_ignored(self):
        self.run_worker([], proxy="socks5://proxy:1080")
        self.assertEqual(_FakeDDGS.seen["proxy"], "socks5://proxy:1080")
        self.assertIsNone(_FakeDDGS.seen["env"])
        self.run_worker([])
        self.assertIsNone(_FakeDDGS.seen["proxy"])


@patch.object(ddgs_module, "_search_worker", fake_search_worker)
class WorkerProcessTests(unittest.TestCase):
    """Real spawned workers, fake search function: no network."""

    def tearDown(self):
        shutdown_search_workers()

    def search(self, query, **item):
        client = DDGSClient()
        try:
            return client.search({"query": query, **item}), client.costs.snapshot()
        finally:
            client.close()

    def assert_error(self, query, code, message=None):
        client = DDGSClient()
        try:
            with self.assertRaises(JinaError) as caught:
                client.search({"query": query})
            self.assertEqual(len(client.costs.snapshot()), 1)
        finally:
            client.close()
        self.assertEqual(caught.exception.code, code)
        if message is not None:
            self.assertIn(message, str(caught.exception))

    def test_results_are_shaped_in_the_host(self):
        result, costs = self.search("python asyncio")
        self.assertEqual([row["url"] for row in result["results"]], ["https://example.com/python-asyncio"])
        self.assertEqual(result["results"][0]["snippet"], "proxy=None")
        self.assertFalse(result["cached"])
        self.assertEqual(len(costs), 1)

    def test_request_proxy_reaches_the_worker(self):
        with patch.dict(os.environ, {"DDGS_PROXY": "http://proxy:8080"}):
            result, _ = self.search("q")
        self.assertEqual(result["results"][0]["snippet"], "proxy=http://proxy:8080")

    def test_error_mapping(self):
        self.assert_error("kind timeout", "network_error", "超时")
        self.assert_error("kind ratelimit", "http_429")
        self.assert_error("kind upstream", "upstream_error", "暂不可用")
        self.assert_error("no list", "invalid_response")

    def test_aborted_worker_fails_one_search_and_the_next_one_works(self):
        self.search("warm up")
        # Patched rather than assertLogs: earlier suites can disable the "hyw" logger, which
        # is why test_hyw_retry fails in full runs.
        with patch.object(ddgs_module, "_LOG") as log:
            self.assert_error("abort", "upstream_error", "进程异常退出")
        log.warning.assert_called_once()
        result, _ = self.search("after abort")
        self.assertEqual(len(result["results"]), 1)

    def test_stuck_worker_hits_the_hard_deadline(self):
        with patch.object(ddgs_module, "WORKER_GRACE_SECONDS", 0), \
                patch.dict(ddgs_module.SEARCH_CONFIG, {"timeout_seconds": 1}), \
                patch.object(ddgs_module, "_LOG") as log:
            started = time.monotonic()
            self.assert_error("sleep", "network_error", "超时")
        log.warning.assert_called_once()
        # Spawning the first worker counts against the deadline, so allow for it.
        self.assertLess(time.monotonic() - started, 15)
        result, _ = self.search("after timeout")
        self.assertEqual(len(result["results"]), 1)
        # The stuck worker lives on in the retired pool until shutdown kills it; left alone it
        # would hold interpreter exit for the rest of its sleep.
        # Sentinels, not is_alive(): the pool's manager thread reaps the same processes and
        # a losing waitpid() makes is_alive() report a dead process as alive.
        stuck = [process.sentinel for pool in ddgs_module._RETIRED for process in pool._workers.values()]
        self.assertTrue(stuck)
        shutdown_search_workers()
        self.assertEqual(len(wait_for_exit(stuck, timeout=5)), len(stuck))

    def test_shutdown_stops_workers_and_the_next_search_restarts_them(self):
        self.search("first")
        shutdown_search_workers()
        result, _ = self.search("second")
        self.assertEqual(len(result["results"]), 1)


class PluginCleanupTests(unittest.TestCase):
    def test_bot_cleanup_stops_the_search_workers(self):
        from plugins.hyw import handlers

        with patch.object(ddgs_module, "shutdown_search_workers") as stop:
            asyncio.run(handlers._stop_search_workers())
        stop.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
