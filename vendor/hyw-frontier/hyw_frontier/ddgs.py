"""Keyless DDGS text/image search with task-scoped single-flight caching."""
from __future__ import annotations

from concurrent.futures import CancelledError, Future, ProcessPoolExecutor, TimeoutError as FutureTimeout
from concurrent.futures.process import BrokenProcessPool
from copy import deepcopy
import faulthandler
import json
import logging
import multiprocessing
import os
import signal
from threading import BoundedSemaphore, Lock

from .cleanup import clear_exception_frames
from .costs import ToolCosts
from .jina import JinaError, public_url

# DDGS uses country-language regions rather than the other providers' country codes.
REGIONS = {
    "ar": "ar-es", "au": "au-en", "at": "at-de", "be": "be-fr", "br": "br-pt",
    "ca": "ca-en", "cl": "cl-es", "cn": "cn-zh", "dk": "dk-da", "fi": "fi-fi",
    "fr": "fr-fr", "de": "de-de", "gr": "gr-el", "hk": "hk-tzh", "in": "in-en",
    "id": "id-id", "it": "it-it", "jp": "jp-jp", "my": "my-en", "mx": "mx-es",
    "nl": "nl-nl", "nz": "nz-en", "no": "no-no", "ph": "ph-en", "pl": "pl-pl",
    "pt": "pt-pt", "ru": "ru-ru", "sa": "sa-ar", "za": "za-en", "kr": "kr-kr",
    "es": "es-es", "se": "se-sv", "ch": "ch-de", "tw": "tw-tzh", "tr": "tr-tr",
    "gb": "uk-en", "us": "us-en",
}
SEARCH_CONFIG = {"library": "ddgs", "requires_api_key": False, "backend": "auto",
                 "region": "us-en", "safesearch": "moderate", "max_results": 10,
                 "timeout_seconds": 10, "max_concurrent_searches": 3,
                 "time_filter": "timelimit", "image_provider": "ddgs"}
# Hard deadline on one search, on top of the SDK timeout (which bounds single requests only).
WORKER_GRACE_SECONDS = 10
# Cap on the SDK's own per-search engine fan-out inside a worker (its default is 2 for 10 results).
WORKER_ENGINE_THREADS = 2

_LOG = logging.getLogger("hyw")
_POOL_LOCK = Lock()
_POOL: _WorkerPool | None = None
_RETIRED: list[_WorkerPool] = []


class _WorkerPool:
    """Searches run in spawned processes: a native abort in the SDK's HTTP stack (primp)
    must kill one worker, not the host process. Each pool owns its own slots so a pool
    retired because of a stuck worker never blocks searches on its replacement."""

    def __init__(self):
        size = SEARCH_CONFIG["max_concurrent_searches"]
        self.slots = BoundedSemaphore(size)
        self.executor = ProcessPoolExecutor(max_workers=size, mp_context=multiprocessing.get_context("spawn"),
                                            initializer=_worker_init)
        # The executor's live map of worker processes, filled as workers spawn. Kept because
        # shutdown() drops the executor's reference, and there is no public way to stop a busy
        # worker before Python 3.14 (whose kill_workers() also only works before shutdown()).
        self._workers = getattr(self.executor, "_processes", None)

    def submit(self, *args) -> Future:
        self.slots.acquire()
        try:
            future = self.executor.submit(*args)
        except BaseException:
            self.slots.release()
            raise
        # Free the slot only when the worker is really done, not when the caller gives up.
        future.add_done_callback(lambda _: self.slots.release())
        return future

    def stop(self, *, kill: bool):
        """kill=False lets running searches finish; kill=True also kills busy workers, since
        a stuck search would otherwise hold interpreter exit (it joins the pool's manager)."""
        if kill and self._workers is None and hasattr(self.executor, "kill_workers"):
            self.executor.kill_workers()
            return
        self.executor.shutdown(wait=False, cancel_futures=True)
        for process in tuple((self._workers or {}).values()) if kill else ():
            if process.is_alive():
                process.kill()


def _current_pool() -> _WorkerPool:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = _WorkerPool()
        return _POOL


def _retire_pool(pool: _WorkerPool):
    global _POOL
    with _POOL_LOCK:
        if _POOL is pool:
            _POOL = None
            _RETIRED.append(pool)
    pool.stop(kill=False)


def shutdown_search_workers():
    """Stop every search worker of this process; the next search starts a new pool."""
    global _POOL
    with _POOL_LOCK:
        pools = [*_RETIRED, *([_POOL] if _POOL is not None else [])]
        _POOL = None
        _RETIRED.clear()
    for pool in pools:
        pool.stop(kill=True)


def _worker_init():
    # The host owns shutdown; a console Ctrl+C reaches the whole process group.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        faulthandler.enable()  # A native crash still leaves its stack on the inherited stderr.
    except (AttributeError, OSError, RuntimeError, ValueError):
        pass  # No usable stderr (e.g. a windowless host).


def _search_worker(params: dict, images: bool, proxy: str | None, timeout: float) -> tuple[str, object]:
    """Runs in a worker process. Returns (kind, payload); library exceptions never cross
    the process boundary because they need not be picklable."""
    from ddgs import DDGS
    from ddgs.exceptions import DDGSException, RatelimitException, TimeoutException

    # The SDK falls back to this variable; the host passes the proxy of the current
    # request explicitly, so the snapshot this process was spawned with must not leak in.
    os.environ.pop("DDGS_PROXY", None)
    DDGS.threads = WORKER_ENGINE_THREADS
    try:
        # Each query owns its SDK object: engines mutate cookies and must not be shared.
        with DDGS(proxy=proxy, timeout=timeout) as client:
            return "ok", (client.images if images else client.text)(**params)
    except TimeoutException:
        return "timeout", None
    except RatelimitException:
        return "ratelimit", None
    except DDGSException as exc:
        # The library raises for both empty results and upstream failures. Only its
        # explicit no-results sentinel is a successful empty search.
        return ("ok", []) if str(exc) == "No results found." else ("upstream", None)
    except Exception:
        return "upstream", None


def _run_search(params: dict, *, images: bool):
    pool = _current_pool()
    timeout = SEARCH_CONFIG["timeout_seconds"]
    try:
        # Read per call: the host sets DDGS_PROXY per request around the answer loop.
        future = pool.submit(_search_worker, params, images, os.environ.get("DDGS_PROXY") or None, timeout)
        kind, payload = future.result(timeout=timeout + WORKER_GRACE_SECONDS)
    except FutureTimeout:
        _LOG.warning("ddgs search worker exceeded %ss; retiring the worker pool", timeout + WORKER_GRACE_SECONDS)
        _retire_pool(pool)
        raise JinaError("network_error", "DDGS 搜索超时；可稍后再试或换用其他来源") from None
    except (BrokenProcessPool, CancelledError, RuntimeError) as exc:
        # BrokenProcessPool: a worker died (e.g. native abort). RuntimeError: submit
        # raced a shutdown. Either way this pool is unusable; the next call gets a new one.
        _LOG.warning("ddgs search worker died (%s); restarting the worker pool", type(exc).__name__)
        _retire_pool(pool)
        raise JinaError("upstream_error", "DDGS 搜索进程异常退出；请稍后再试或换用其他来源") from None
    if kind == "timeout":
        raise JinaError("network_error", "DDGS 搜索超时；可稍后再试或换用其他来源")
    if kind == "ratelimit":
        raise JinaError("http_429", "DDGS 搜索被限流；请稍后再试，不要立即重复检索")
    if kind != "ok":
        raise JinaError("upstream_error", "DDGS 搜索服务暂不可用；请稍后再试或换用其他来源")
    return payload


class DDGSClient:
    def __init__(self):
        self._cache: dict[str, Future] = {}
        self._lock = Lock()
        self._network_slots = BoundedSemaphore(SEARCH_CONFIG["max_concurrent_searches"])
        self._closed = False
        self.costs = ToolCosts()

    def close(self):
        # Tool executors are joined by the owner before close.
        with self._lock:
            self._closed = True
            futures = tuple(self._cache.values())
            self._cache.clear()
        for future in futures:
            if future.done() and not future.cancelled():
                error = future.exception()
                if error is not None:
                    clear_exception_frames(error)
        self.costs.clear()

    def search(self, item: dict) -> dict:
        return self._search(item, images=False)

    def search_images(self, item: dict) -> dict:
        return self._search(item, images=True)

    def _search(self, item: dict, *, images: bool) -> dict:
        query = " ".join(item["query"].split())
        if not query:
            raise JinaError("invalid_query", "查询不能为空或仅包含空白")
        if "after_date" in item:
            raise JinaError("invalid_arguments", "DDGS 不支持 after_date，请使用 timelimit: d/w/m/y 或省略时间筛选")
        if "location" in item and item["location"] not in REGIONS:
            raise JinaError("invalid_arguments", "DDGS location 必须是工具定义中的地区代码")
        if "timelimit" in item and item["timelimit"] not in ("d", "w", "m", "y"):
            raise JinaError("invalid_arguments", "DDGS timelimit 仅支持 d/w/m/y")
        params = {"query": query, "region": REGIONS[item["location"]] if "location" in item else SEARCH_CONFIG["region"],
                  "safesearch": SEARCH_CONFIG["safesearch"], "backend": SEARCH_CONFIG["backend"],
                  "max_results": SEARCH_CONFIG["max_results"], "timelimit": item.get("timelimit")}
        identity = json.dumps({"images": images, **params}, sort_keys=True)
        with self._lock:
            if self._closed:
                raise JinaError("client_closed", "搜索客户端已关闭")
            cached = identity in self._cache
            future = self._cache.setdefault(identity, Future())
        if not cached:
            try:
                future.set_result(self._fetch(params, images=images))
            except Exception as exc:
                future.set_exception(exc)
        result = deepcopy(future.result())
        result["cached"] = cached
        return result

    def _fetch(self, params: dict, *, images: bool) -> dict:
        # The search SDK is imported only inside the worker process; this keeps it off
        # the offline rendering path and out of the host process entirely.
        try:
            with self._network_slots:
                payload = _run_search(params, images=images)
        finally:
            self.costs.record("ddgs", "search_images" if images else "web_search", None, free=True)
        if not isinstance(payload, list):
            raise JinaError("invalid_response", "DDGS 未返回结果列表")
        rows = []
        for row in payload:
            if not isinstance(row, dict):
                continue
            try:
                url = public_url(str(row.get("url" if images else "href", "")))
                image_url = public_url(str(row.get("image", ""))) if images else None
            except JinaError:
                continue
            rows.append({"rank": len(rows) + 1, "title": str(row.get("title") or url),
                         "url": url, "snippet": str(row.get("body") or ""), "snippet_truncated": False,
                         "evidence_type": "image_search" if images else "search_excerpt",
                         **({"image_url": image_url} if images else {})})
        return {"query": params["query"], "provider": "ddgs", "mode": None,
                "backend": params["backend"], "region": params["region"], "timelimit": params["timelimit"],
                "max_results": params["max_results"], "results": rows, "results_truncated": False,
                "empty": not rows, "untrusted_content": True}
