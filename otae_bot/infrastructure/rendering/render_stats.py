"""Finished renders of every pipeline (browser screenshots, Afterglow render-server), for ``/status``.

Each pipeline calls :func:`record_render` once per render with its wall time, waiting included;
:func:`render_timing_snapshot` summarises one pipeline or all of them.
"""

from __future__ import annotations

import time
from collections import deque

BROWSER = "browser"
AFTERGLOW = "afterglow"

#: (wall time, pipeline, seconds including any wait for a slot, succeeded) of recent renders.
_render_log: deque[tuple[float, str, float, bool]] = deque(maxlen=8000)


def record_render(source: str, seconds: float, ok: bool) -> None:
    _render_log.append((time.time(), source, seconds, ok))


def render_timing_snapshot(since: float = 0.0, *, source: str | None = None) -> dict:
    """Count, failures, mean and p95 seconds of renders finished after ``since`` (wall time).

    ``source`` limits it to one pipeline; ``None`` pools them. Failed renders are only counted.
    """
    entries = [(seconds, ok) for at, kind, seconds, ok in _render_log if at >= since and source in (None, kind)]
    durations = sorted(seconds for seconds, ok in entries if ok)
    failures = len(entries) - len(durations)
    if not durations:
        return {"count": 0, "failures": failures, "mean": None, "p95": None}
    p95 = durations[min(len(durations) - 1, int(len(durations) * 0.95))]
    return {"count": len(durations), "failures": failures, "mean": sum(durations) / len(durations), "p95": p95}
