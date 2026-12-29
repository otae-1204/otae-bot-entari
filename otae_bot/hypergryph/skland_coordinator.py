"""Shared Skland (森空岛) credential-exchange coordinator and WAF/rate-limit guard.

Both the Endfield and Arknights plugins sign requests against ``zonai.skland.com``
(and Endfield global/Asia roles against ``zonai.skport.com``).  Keeping separate
caches per plugin causes duplicate credential exchanges that evict each other's
``cred`` (``401 / 10002``) and doubles pressure on WAF.

Circuit breakers are keyed by ``(host, path_bucket)`` so a 405 on SKPORT
(``zonai.skport.com``) never blocks CN Skland (``zonai.skland.com``), and a 405
on ``/api/v1/*`` never blocks ``/web/v1/*``.
"""

from __future__ import annotations

import asyncio
import hashlib
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from loguru import logger

SKLAND_CN_HOST = "zonai.skland.com"
SKPORT_GLOBAL_HOST = "zonai.skport.com"

SKLAND_DOMAIN_WEB_V1 = f"{SKLAND_CN_HOST}:web_v1"
SKLAND_DOMAIN_API_V1 = f"{SKLAND_CN_HOST}:api_v1"
SKPORT_DOMAIN_WEB_V1 = f"{SKPORT_GLOBAL_HOST}:web_v1"
SKPORT_DOMAIN_API_V1 = f"{SKPORT_GLOBAL_HOST}:api_v1"

SKLAND_CONTEXT_TTL_SECONDS = 540
SKLAND_EXCHANGE_INTERVAL_SECONDS = 2.0
# 一次换签排队（等锁 + 等间隔）超过它，说明至少两个冷 token 在排队，换签日志升为 warning。
SKLAND_EXCHANGE_QUEUE_WARN_SECONDS = 4.0

SKLAND_SYSTEMIC_OPERATIONS = frozenset({"账号授权", "获取社区凭据", "刷新社区签名"})
SKLAND_SYSTEMIC_CODES = frozenset({"405", "429", "502", "503", "504"})

_RATE_LIMIT_MARKERS = (
    "过于频繁",
    "操作频繁",
    "请求频繁",
    "太频繁",
    "rate limit",
    "too many",
)

_ALREADY_SIGNED_MARKERS = (
    "已签到",
    "已经签到",
    "请勿重复",
    "重复签到",
    "already signed",
    "already checked",
    "already attended",
    "do not sign in again",
    "signed today",
    "已簽到",
    "重複簽到",
)

_SESSION_MARKERS = (
    "未登录",
    "未登入",
    "登录已过期",
    "登录过期",
    "登录已失效",
    "not logged in",
    "login expired",
    "session expired",
)

_AUTH_OR_DEVICE_MARKERS = (
    *_SESSION_MARKERS,
    "设备信息",
    "未授权",
    "凭据",
    "凭证",
    "失效",
    "无效",
    "过期",
    "unauthorized",
    "not login",
    "invalid",
    "expired",
)


@dataclass(slots=True)
class SklandContext:
    """Cached Skland signing session shared across Endfield and Arknights."""

    cred: str
    sign_token: str
    server_time: int
    client_time: int
    expires_at: float
    provider: str = "hypergryph"


class SklandCircuitOpenError(RuntimeError):
    """Raised when a (host, path_bucket) domain is cooling down after 405/429/5xx."""

    def __init__(
        self,
        *,
        domain: str,
        operation: str,
        code: str,
        retry_after_seconds: float,
    ) -> None:
        super().__init__("官方请求过于频繁，请稍候再试。")
        self.domain = domain
        self.operation = operation
        self.code = code
        self.retry_after_seconds = max(0.0, float(retry_after_seconds))


def _normalize_host(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return SKLAND_CN_HOST
    if "://" in raw:
        parsed = urlparse(raw).netloc
        return parsed.casefold() if parsed else SKLAND_CN_HOST
    return raw.split("/", 1)[0].casefold()


def skland_path_domain(path_or_url: str, *, host: str = "") -> str:
    """Classify a Skland/SKPORT path or URL into its isolated ``host:bucket`` key."""
    raw = str(path_or_url or "").strip()
    if "://" in raw:
        parsed = urlparse(raw)
        resolved_host = (parsed.netloc or "").casefold() or _normalize_host(host)
        path = parsed.path or ""
    else:
        resolved_host = _normalize_host(host)
        path = raw
    bucket = "web_v1" if path.startswith("/web/v1/") else "api_v1"
    return f"{resolved_host}:{bucket}"


def skland_account_fingerprint(raw_token: str, provider: str = "hypergryph") -> str:
    """Stable short fingerprint for caching a signing session per account token."""
    return hashlib.sha256(f"{provider}:{raw_token}".encode("utf-8")).hexdigest()[:24]


def is_skland_waf_block(code: str | int = "", *, http_status: int = 0) -> bool:
    return int(http_status or 0) == 405 or str(code or "").strip() == "405"


def is_skland_rate_limit_error(code: str | int = "", message: str = "") -> bool:
    """Distinguish Skland rate-limit responses from expired credentials or duplicates."""
    normalized = str(code or "").strip()
    if normalized == "429":
        return True
    if normalized in {"403", "10001"}:
        lowered = str(message or "").casefold()
        return any(marker in lowered for marker in _RATE_LIMIT_MARKERS)
    return False


def is_skland_already_signed_message(message: str = "") -> bool:
    """True only when the server message explicitly says today is already signed."""
    lowered = str(message or "").casefold()
    if not lowered:
        return False
    if any(marker in lowered for marker in _RATE_LIMIT_MARKERS):
        return False
    if any(marker in lowered for marker in _AUTH_OR_DEVICE_MARKERS):
        return False
    return any(marker in lowered for marker in _ALREADY_SIGNED_MARKERS)


def is_skland_auth_or_device_error(
    code: str | int = "", message: str = "", *, session_only: bool = False
) -> bool:
    """换签重试只处理会话失效，设备错误直接交给签到任务处理。"""
    normalized = str(code or "").strip()
    lowered = str(message or "").casefold()
    if is_skland_rate_limit_error(normalized, lowered) or is_skland_waf_block(normalized):
        return False
    if normalized in {"401", "10000", "10003"}:
        return True
    if normalized in {"403", "10001", "10002", "10004"}:
        markers = _SESSION_MARKERS if session_only else _AUTH_OR_DEVICE_MARKERS
        return any(marker in lowered for marker in markers)
    return False


def systemic_cooldown_seconds(code: str | int, retry_after_seconds: float = 0.0) -> float:
    normalized = str(code or "").strip()
    if normalized not in SKLAND_SYSTEMIC_CODES:
        return 0.0
    configured = max(0.0, float(retry_after_seconds or 0.0))
    if normalized == "405":
        return max(configured, 15 * 60.0)
    if normalized == "429":
        return max(configured, 60.0)
    return max(configured, 30.0)


def usable_skland_context(
    context: SklandContext | None,
    *,
    refresh: bool = False,
    stale_context: SklandContext | None = None,
) -> bool:
    if context is None or context.expires_at <= time.monotonic():
        return False
    if not refresh:
        return True
    return stale_context is not None and context is not stale_context


@dataclass(slots=True)
class _DomainCircuit:
    blocked_until: float = 0.0
    operation: str = ""
    code: str = ""


class SklandCoordinator:
    """Process-local Skland auth cache, priority gate, and per-(host,bucket) circuit breaker."""

    def __init__(
        self,
        *,
        exchange_interval_seconds: float = SKLAND_EXCHANGE_INTERVAL_SECONDS,
        background_interval_seconds: float = 0.0,
        background_jitter_seconds: float = 0.0,
        queue_warn_seconds: float = SKLAND_EXCHANGE_QUEUE_WARN_SECONDS,
    ) -> None:
        self.cache: dict[str, SklandContext] = {}
        self.exchange_lock = asyncio.Lock()
        self._foreground_waiters = 0
        self._foreground_ready = asyncio.Event()
        self._foreground_ready.set()
        self._exchange_interval_seconds = max(0.0, float(exchange_interval_seconds))
        self._background_interval_seconds = max(0.0, float(background_interval_seconds))
        self._background_jitter_seconds = max(0.0, float(background_jitter_seconds))
        self._queue_warn_seconds = max(0.0, float(queue_warn_seconds))
        self._next_exchange_at = 0.0
        self._circuits: dict[str, _DomainCircuit] = {}
        self.metrics: dict[str, int] = {
            "cache_hits": 0,
            "singleflight_reuses": 0,
            "exchange_attempts": 0,
            "exchange_succeeded": 0,
            "exchange_failed": 0,
            "circuit_rejections": 0,
            "lock_waits": 0,
            "lock_wait_ms": 0,
            "interval_waits": 0,
            "interval_wait_ms": 0,
            "exchange_ms": 0,
        }

    def configure_intervals(
        self,
        *,
        exchange_interval_seconds: float | None = None,
        background_interval_seconds: float | None = None,
        background_jitter_seconds: float | None = None,
    ) -> None:
        if exchange_interval_seconds is not None:
            self._exchange_interval_seconds = max(0.0, float(exchange_interval_seconds))
        if background_interval_seconds is not None:
            self._background_interval_seconds = max(0.0, float(background_interval_seconds))
        if background_jitter_seconds is not None:
            self._background_jitter_seconds = max(0.0, float(background_jitter_seconds))

    def domain_circuit(self, domain: str) -> tuple[float, tuple[str, str] | None]:
        state = self._circuits.get(domain)
        if state is None:
            return 0.0, None
        remaining = state.blocked_until - time.monotonic()
        if remaining <= 0 or not state.code:
            return 0.0, None
        return remaining, (state.operation, state.code)

    def check_domain(self, domain: str) -> None:
        remaining, info = self.domain_circuit(domain)
        if remaining > 0 and info is not None:
            self.metrics["circuit_rejections"] += 1
            operation, code = info
            raise SklandCircuitOpenError(
                domain=domain,
                operation=operation,
                code=code,
                retry_after_seconds=remaining,
            )

    def record_domain_failure(
        self,
        domain: str,
        operation: str,
        code: str | int,
        *,
        retry_after_seconds: float = 0.0,
    ) -> float:
        cooldown = systemic_cooldown_seconds(code, retry_after_seconds)
        if cooldown <= 0:
            return 0.0
        state = self._circuits.setdefault(domain, _DomainCircuit())
        deadline = time.monotonic() + cooldown
        if deadline > state.blocked_until:
            state.blocked_until = deadline
        state.operation = str(operation or "")
        state.code = str(code or "unknown")
        logger.warning(
            f"[skland-coordinator] circuit opened domain={domain} "
            f"operation={state.operation or 'unknown'} code={state.code} "
            f"cooldown_seconds={int(cooldown)}"
        )
        return cooldown

    def record_domain_success(self, domain: str) -> None:
        state = self._circuits.get(domain)
        if state is None or not state.code:
            return
        prev_op, prev_code = state.operation, state.code
        state.blocked_until = 0.0
        state.operation = ""
        state.code = ""
        logger.info(
            f"[skland-coordinator] circuit recovered domain={domain} "
            f"previous_operation={prev_op} previous_code={prev_code}"
        )

    async def get_or_exchange(
        self,
        cache_key: str,
        exchange_fn: Callable[[], Awaitable[SklandContext]],
        *,
        domain: str = SKLAND_DOMAIN_WEB_V1,
        refresh: bool = False,
        stale_context: SklandContext | None = None,
        background: bool = False,
        queue_warn_seconds: float | None = None,
        classify_failure: Callable[[Exception], tuple[str, str, float] | None] | None = None,
        on_log: Callable[[str, float, float, float, int], None] | None = None,
    ) -> SklandContext:
        cached = self.cache.get(cache_key)
        if usable_skland_context(cached, refresh=refresh, stale_context=stale_context):
            self.metrics["cache_hits"] += 1
            if refresh and stale_context is not None and cached is not stale_context:
                self.metrics["singleflight_reuses"] += 1
            return cached

        foreground_registered = False
        lock_acquired = False
        if not background:
            self._foreground_waiters += 1
            self._foreground_ready.clear()
            foreground_registered = True
        try:
            lock_started = time.monotonic()
            queued = False
            while True:
                if background:
                    queued = queued or not self._foreground_ready.is_set()
                    await self._foreground_ready.wait()
                queued = queued or self.exchange_lock.locked()
                await self.exchange_lock.acquire()
                lock_acquired = True
                if not background or self._foreground_waiters == 0:
                    break
                self.exchange_lock.release()
                lock_acquired = False
                queued = True
                await asyncio.sleep(0)

            lock_wait = time.monotonic() - lock_started
            if queued:
                self.metrics["lock_waits"] += 1
                self.metrics["lock_wait_ms"] += int(lock_wait * 1000)

            cached = self.cache.get(cache_key)
            if usable_skland_context(cached, refresh=refresh, stale_context=stale_context):
                self.metrics["cache_hits"] += 1
                if refresh and stale_context is not None and cached is not stale_context:
                    self.metrics["singleflight_reuses"] += 1
                return cached

            self.check_domain(domain)

            interval_wait = max(0.0, self._next_exchange_at - time.monotonic())
            if interval_wait > 0:
                self.metrics["interval_waits"] += 1
                self.metrics["interval_wait_ms"] += int(interval_wait * 1000)
                await asyncio.sleep(interval_wait)

            pacing = self._exchange_interval_seconds
            if background and self._background_interval_seconds > pacing:
                pacing = self._background_interval_seconds
            if background and pacing > 0 and self._background_jitter_seconds > 0:
                pacing += random.uniform(0.0, self._background_jitter_seconds)
            self._next_exchange_at = time.monotonic() + pacing

            self.metrics["exchange_attempts"] += 1
            if refresh:
                self.cache.pop(cache_key, None)

            exchange_started = time.monotonic()
            try:
                context = await exchange_fn()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.metrics["exchange_failed"] += 1
                elapsed = time.monotonic() - exchange_started
                self._log_exchange(
                    "failed",
                    lock_wait,
                    interval_wait,
                    elapsed,
                    queue_warn_seconds=queue_warn_seconds,
                    on_log=on_log,
                )
                if classify_failure is not None:
                    classified = classify_failure(exc)
                    if classified is not None:
                        op, code, retry_after = classified
                        self.record_domain_failure(
                            domain, op, code, retry_after_seconds=retry_after
                        )
                raise

            self.metrics["exchange_succeeded"] += 1
            elapsed = time.monotonic() - exchange_started
            self._log_exchange(
                "ok",
                lock_wait,
                interval_wait,
                elapsed,
                queue_warn_seconds=queue_warn_seconds,
                on_log=on_log,
            )
            self.record_domain_success(domain)
            self.cache[cache_key] = context
            return context
        finally:
            if lock_acquired:
                self.exchange_lock.release()
            if foreground_registered:
                self._foreground_waiters = max(0, self._foreground_waiters - 1)
                if self._foreground_waiters == 0:
                    self._foreground_ready.set()

    def _log_exchange(
        self,
        result: str,
        lock_wait: float,
        interval_wait: float,
        exchange: float,
        *,
        queue_warn_seconds: float | None = None,
        on_log: Callable[[str, float, float, float, int], None] | None = None,
    ) -> None:
        self.metrics["exchange_ms"] += int(exchange * 1000)
        if on_log is not None:
            on_log(result, lock_wait, interval_wait, exchange, self._foreground_waiters)
            return
        warn_at = (
            self._queue_warn_seconds
            if queue_warn_seconds is None
            else float(queue_warn_seconds)
        )
        log = logger.warning if lock_wait + interval_wait > warn_at else logger.info
        log(
            f"[endfield-community] exchange result={result} lock_wait={lock_wait:.3f} "
            f"interval_wait={interval_wait:.3f} exchange={exchange:.3f} "
            f"foreground_waiters={self._foreground_waiters}"
        )

    def snapshot(self) -> dict[str, Any]:
        circuits: dict[str, dict[str, Any]] = {}
        for domain in list(self._circuits):
            remaining, info = self.domain_circuit(domain)
            if remaining > 0 and info is not None:
                circuits[domain] = {
                    "remaining_seconds": int(remaining),
                    "operation": info[0],
                    "code": info[1],
                }
        return {
            "cached_contexts": len(self.cache),
            "metrics": dict(self.metrics),
            "circuits": circuits,
        }

    def reset(self) -> None:
        self.cache.clear()
        self._circuits.clear()
        self._next_exchange_at = 0.0
        for key in self.metrics:
            self.metrics[key] = 0


_shared_coordinator: SklandCoordinator | None = None


def shared_skland_coordinator() -> SklandCoordinator:
    global _shared_coordinator
    if _shared_coordinator is None:
        _shared_coordinator = SklandCoordinator(
            exchange_interval_seconds=SKLAND_EXCHANGE_INTERVAL_SECONDS,
            background_interval_seconds=2.5,
            background_jitter_seconds=0.5,
        )
    return _shared_coordinator


def close_shared_skland_coordinator() -> None:
    global _shared_coordinator
    if _shared_coordinator is not None:
        _shared_coordinator.reset()
        _shared_coordinator = None


__all__ = [
    "SKLAND_CN_HOST",
    "SKLAND_CONTEXT_TTL_SECONDS",
    "SKLAND_DOMAIN_API_V1",
    "SKLAND_DOMAIN_WEB_V1",
    "SKLAND_EXCHANGE_INTERVAL_SECONDS",
    "SKLAND_EXCHANGE_QUEUE_WARN_SECONDS",
    "SKLAND_SYSTEMIC_CODES",
    "SKLAND_SYSTEMIC_OPERATIONS",
    "SKPORT_DOMAIN_API_V1",
    "SKPORT_DOMAIN_WEB_V1",
    "SKPORT_GLOBAL_HOST",
    "SklandCircuitOpenError",
    "SklandContext",
    "SklandCoordinator",
    "close_shared_skland_coordinator",
    "is_skland_already_signed_message",
    "is_skland_auth_or_device_error",
    "is_skland_rate_limit_error",
    "is_skland_waf_block",
    "shared_skland_coordinator",
    "skland_account_fingerprint",
    "skland_path_domain",
    "systemic_cooldown_seconds",
    "usable_skland_context",
]
