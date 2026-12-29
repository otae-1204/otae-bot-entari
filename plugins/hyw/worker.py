"""Isolated, idle-reclaimed worker subprocess for ``hyw_frontier`` + ``md2png``.

Importing ``hyw_frontier`` pulls ``pydantic_ai``, ``ziamath``, ``fontTools``, and
``uharfbuzz`` into the process (~81 MiB RSS permanently). Running ``answer()`` in
a reusable subprocess that shuts down after an idle window keeps the main bot's
RSS completely clean while preserving warm follow-up latency, live ``send()``
updates, event logs, and ``/qstop`` cancellation.
"""

from __future__ import annotations

import asyncio
import base64
from contextlib import suppress
from dataclasses import dataclass
import json
from pathlib import Path
import sys
import threading
from typing import Any, Awaitable, Callable

if __name__ != "__main__":
    from loguru import logger
    from otae_bot.config.settings import subprocess_env

_STREAM_LIMIT = 64 * 1024 * 1024  # 64 MiB line limit for base64-encoded PNG responses


@dataclass(slots=True)
class WorkerAnswer:
    kind: str
    png: bytes | None
    text: str
    display_text: str
    messages: list[dict]
    links: list[str]
    listed_sources: list[dict]
    answer_ms: float | None = None
    render_ms: float | None = None
    render_error: str = ""


class WorkerRemoteError(RuntimeError):
    def __init__(self, error_kind: str, message: str, *, display_text: str = "", summary: str = ""):
        super().__init__(message)
        self.error_kind = error_kind
        self.display_text = display_text
        self.summary = summary


@dataclass(slots=True)
class _PendingCall:
    future: asyncio.Future[WorkerAnswer]
    send: Callable[[str], Awaitable[Any]]
    on_event: Callable[[dict], Any] | None


class HywWorkerHost:
    """Manages one reusable child worker process with automatic idle shutdown."""

    def __init__(self, *, extra_env: dict[str, str | None] | None = None) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._start_lock: asyncio.Lock | None = None
        self._write_lock: asyncio.Lock | None = None
        self._pending: dict[str, _PendingCall] = {}
        self._idle_handle: asyncio.TimerHandle | None = None
        self._shutdown_task: asyncio.Task | None = None
        self._idle_seconds: float = 180.0
        self._search_proxy: str | None = None
        self._extra_env = dict(extra_env or {})

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    def _ensure_locks(self) -> None:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop = loop
            self._start_lock = asyncio.Lock()
            self._write_lock = asyncio.Lock()

    def _cancel_idle(self) -> None:
        handle, self._idle_handle = self._idle_handle, None
        if handle is not None:
            handle.cancel()

    def _arm_idle(self) -> None:
        self._cancel_idle()
        if self._pending or not self.alive or self._loop is None:
            return
        if self._idle_seconds <= 0:
            self._trigger_idle_shutdown()
            return
        self._idle_handle = self._loop.call_later(self._idle_seconds, self._trigger_idle_shutdown)

    def _trigger_idle_shutdown(self) -> None:
        self._idle_handle = None
        if self._pending or not self.alive or self._loop is None:
            return
        if self._shutdown_task is None or self._shutdown_task.done():
            self._shutdown_task = self._loop.create_task(self._reclaim_if_idle())

    async def _reclaim_if_idle(self) -> None:
        self._ensure_locks()
        assert self._start_lock is not None
        async with self._start_lock:
            if self._pending or not self.alive:
                return
            await self._stop_locked()
            logger.info(
                f"[hyw] worker idle for {self._idle_seconds:.0f}s; exited to release memory"
            )

    async def _send_line(self, payload: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None or self._proc.returncode is not None:
            raise RuntimeError("HYW worker process is not running")
        assert self._write_lock is not None
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self._proc.stdin.write(raw)
            await self._proc.stdin.drain()

    async def _ensure_started(self, *, search_proxy: str, idle_seconds: float) -> None:
        self._ensure_locks()
        assert self._start_lock is not None
        async with self._start_lock:
            self._idle_seconds = max(0.0, float(idle_seconds))
            desired_proxy = search_proxy or None
            if self.alive and self._search_proxy != desired_proxy and not self._pending:
                await self._stop_locked()
            if self.alive:
                return
            overrides: dict[str, str | None] = {"DDGS_PROXY": desired_proxy, **self._extra_env}
            self._proc = await asyncio.create_subprocess_exec(
                sys.executable,
                str(Path(__file__).resolve()),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=None,
                limit=_STREAM_LIMIT,
                env=subprocess_env(overrides),
            )
            self._search_proxy = desired_proxy
            self._reader_task = asyncio.create_task(self._read_loop(self._proc))

    async def _read_loop(self, proc: asyncio.subprocess.Process) -> None:
        assert proc.stdout is not None
        try:
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line.decode("utf-8"))
                except ValueError:
                    continue
                req_id = msg.get("req_id")
                call = self._pending.get(req_id) if isinstance(req_id, str) else None
                if call is None:
                    continue
                kind = msg.get("type")
                if kind == "send":
                    text = str(msg.get("message") or "")
                    if text:
                        try:
                            await call.send(text)
                        except Exception as exc:  # noqa: BLE001 - keep reader loop alive
                            logger.warning(f"[hyw] worker progress send failed: {exc}")
                elif kind == "event":
                    if call.on_event is not None and isinstance(msg.get("event"), dict):
                        try:
                            call.on_event(msg["event"])
                        except Exception:  # noqa: BLE001
                            pass
                elif kind == "result":
                    if call.future.done():
                        continue
                    if msg.get("ok"):
                        png_b64 = msg.get("png_b64")
                        png_bytes = base64.b64decode(png_b64) if isinstance(png_b64, str) and png_b64 else None
                        call.future.set_result(
                            WorkerAnswer(
                                kind=str(msg.get("kind") or "text"),
                                png=png_bytes,
                                text=str(msg.get("text") or ""),
                                display_text=str(msg.get("display_text") or ""),
                                messages=list(msg.get("messages") or []),
                                links=list(msg.get("links") or []),
                                listed_sources=list(msg.get("listed_sources") or []),
                                answer_ms=msg.get("answer_ms"),
                                render_ms=msg.get("render_ms"),
                                render_error=str(msg.get("render_error") or ""),
                            )
                        )
                    else:
                        call.future.set_exception(
                            WorkerRemoteError(
                                str(msg.get("error_kind") or "other"),
                                str(msg.get("message") or "HYW worker error"),
                                display_text=str(msg.get("display_text") or ""),
                                summary=str(msg.get("summary") or ""),
                            )
                        )
        except asyncio.CancelledError:
            raise
        finally:
            if self._proc is proc:
                for call in list(self._pending.values()):
                    if not call.future.done():
                        call.future.set_exception(
                            WorkerRemoteError("frontier", "HYW 工作进程意外退出，请重试。")
                        )

    async def _stop_locked(self) -> None:
        self._cancel_idle()
        proc, self._proc = self._proc, None
        reader, self._reader_task = self._reader_task, None
        if proc is not None and proc.returncode is None:
            with suppress(Exception):
                if proc.stdin is not None and not proc.stdin.is_closing():
                    proc.stdin.write(b'{"type":"shutdown"}\n')
                    await proc.stdin.drain()
                    proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                with suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    with suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
        if reader is not None and not reader.done():
            reader.cancel()
            with suppress(BaseException):
                await reader

    async def close(self) -> None:
        self._cancel_idle()
        shutdown = self._shutdown_task
        if shutdown is not None and not shutdown.done():
            shutdown.cancel()
            with suppress(BaseException):
                await shutdown
        if self._proc is None:
            return
        self._ensure_locks()
        assert self._start_lock is not None
        async with self._start_lock:
            await self._stop_locked()

    async def run_answer(
        self,
        *,
        req_id: str,
        prompt: str,
        kwargs: dict[str, Any],
        send: Callable[[str], Awaitable[Any]],
        on_event: Callable[[dict], Any] | None,
        search_proxy: str,
        secrets: tuple[str, ...],
        idle_seconds: float,
    ) -> WorkerAnswer:
        self._cancel_idle()
        await self._ensure_started(search_proxy=search_proxy, idle_seconds=idle_seconds)
        loop = asyncio.get_running_loop()
        future: asyncio.Future[WorkerAnswer] = loop.create_future()
        self._pending[req_id] = _PendingCall(future=future, send=send, on_event=on_event)
        try:
            await self._send_line(
                {
                    "type": "run",
                    "req_id": req_id,
                    "prompt": prompt,
                    "kwargs": kwargs,
                    "secrets": list(secrets),
                }
            )
            return await future
        except asyncio.CancelledError:
            with suppress(Exception):
                await self._send_line({"type": "cancel", "req_id": req_id})
            raise
        finally:
            self._pending.pop(req_id, None)
            self._arm_idle()


_default_host = HywWorkerHost()


async def run_isolated_answer(
    *,
    req_id: str,
    prompt: str,
    kwargs: dict[str, Any],
    send: Callable[[str], Awaitable[Any]],
    on_event: Callable[[dict], Any] | None,
    search_proxy: str,
    secrets: tuple[str, ...],
    idle_seconds: float,
) -> WorkerAnswer:
    return await _default_host.run_answer(
        req_id=req_id,
        prompt=prompt,
        kwargs=kwargs,
        send=send,
        on_event=on_event,
        search_proxy=search_proxy,
        secrets=secrets,
        idle_seconds=idle_seconds,
    )


async def close_hyw_worker() -> None:
    await _default_host.close()


# ── Standalone child worker entrypoint (`python -m plugins.hyw.worker`) ──


def _redact_worker_error(error: BaseException, secrets: list[str]) -> str:
    text = f"{type(error).__name__}: {error}"
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text[:600]


async def _worker_main() -> None:
    # Match the parent protocol even when Windows defaults to GBK for pipes.
    sys.stdin.reconfigure(encoding="utf-8", errors="strict")
    sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    # Reserve real stdout exclusively for protocol JSON lines; redirect print() to stderr.
    proto_out = sys.stdout
    sys.stdout = sys.stderr
    write_lock = threading.Lock()

    def emit(payload: dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with write_lock:
            proto_out.write(line)
            proto_out.flush()

    loop = asyncio.get_running_loop()
    inbox: asyncio.Queue[str | None] = asyncio.Queue()

    def stdin_reader() -> None:
        try:
            for raw_line in sys.stdin:
                loop.call_soon_threadsafe(inbox.put_nowait, raw_line)
        finally:
            loop.call_soon_threadsafe(inbox.put_nowait, None)

    threading.Thread(target=stdin_reader, name="hyw-worker-stdin", daemon=True).start()

    tasks: dict[str, asyncio.Task] = {}

    async def execute(req_id: str, prompt: str, kwargs: dict[str, Any], secrets: list[str]) -> None:
        try:
            from hyw_frontier import answer
            from hyw_frontier.agent import AgentLimitError
            from hyw_frontier.errors import FrontierError
            from hyw_frontier.rendering import RenderError
            from hyw_frontier.source_titles import source_key, source_titles
        except ImportError as exc:
            emit({"type": "result", "req_id": req_id, "ok": False, "error_kind": "import", "message": str(exc)})
            return

        call_kwargs = dict(kwargs)
        if "home" in call_kwargs and call_kwargs["home"] is not None:
            call_kwargs["home"] = Path(call_kwargs["home"])

        async def send_cb(message: str) -> None:
            emit({"type": "send", "req_id": req_id, "message": str(message)})

        def event_cb(event: dict) -> None:
            if isinstance(event, dict):
                emit({"type": "event", "req_id": req_id, "event": event})

        try:
            result = await answer(prompt, send=send_cb, on_event=event_cb, **call_kwargs)
        except asyncio.CancelledError:
            return
        except RenderError as error:
            emit(
                {
                    "type": "result",
                    "req_id": req_id,
                    "ok": False,
                    "error_kind": "render",
                    "message": str(error),
                    "display_text": str(getattr(error, "display_text", "") or ""),
                    "summary": _redact_worker_error(error, secrets),
                }
            )
            return
        except (FrontierError, AgentLimitError) as error:
            emit(
                {
                    "type": "result",
                    "req_id": req_id,
                    "ok": False,
                    "error_kind": "frontier",
                    "message": str(error),
                    "summary": _redact_worker_error(error, secrets),
                }
            )
            return
        except Exception as error:  # noqa: BLE001
            emit(
                {
                    "type": "result",
                    "req_id": req_id,
                    "ok": False,
                    "error_kind": "other",
                    "message": str(error),
                    "summary": _redact_worker_error(error, secrets),
                }
            )
            return

        messages = list(getattr(result, "messages", None) or [])
        links = list(getattr(result, "links", None) or [])
        titles = source_titles(messages)
        listed_sources = [
            {"title": titles.get(source_key(url)) or url, "url": url}
            for url in dict.fromkeys(links)
        ]
        png_raw = getattr(result, "png", None)
        emit(
            {
                "type": "result",
                "req_id": req_id,
                "ok": True,
                "kind": str(getattr(result, "kind", "text") or "text"),
                "png_b64": base64.b64encode(png_raw).decode("ascii") if png_raw else None,
                "text": str(getattr(result, "text", "") or ""),
                "display_text": str(getattr(result, "display_text", "") or ""),
                "messages": messages,
                "links": links,
                "listed_sources": listed_sources,
                "answer_ms": getattr(result, "answer_ms", None),
                "render_ms": getattr(result, "render_ms", None),
                "render_error": str(getattr(result, "render_error", "") or ""),
            }
        )

    try:
        while True:
            raw_line = await inbox.get()
            if raw_line is None:
                break
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                cmd = json.loads(raw_line)
            except ValueError:
                continue
            ctype = cmd.get("type")
            if ctype == "shutdown":
                break
            if ctype == "cancel":
                task = tasks.pop(str(cmd.get("req_id") or ""), None)
                if task is not None and not task.done():
                    task.cancel()
            elif ctype == "run":
                req_id = str(cmd["req_id"])
                task = asyncio.create_task(
                    execute(req_id, str(cmd.get("prompt") or ""), dict(cmd.get("kwargs") or {}), list(cmd.get("secrets") or []))
                )
                tasks[req_id] = task
                task.add_done_callback(lambda _t, rid=req_id: tasks.pop(rid, None))
    finally:
        for task in list(tasks.values()):
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks.values(), return_exceptions=True)
        ddgs = sys.modules.get("hyw_frontier.ddgs")
        if ddgs is not None:
            with suppress(Exception):
                ddgs.shutdown_search_workers()


if __name__ == "__main__":
    asyncio.run(_worker_main())
