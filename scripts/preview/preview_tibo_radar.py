"""Render previews of all Tibo Radar Afterglow cards into output/tibo_v2_*.png.

Usage:
    .venv/bin/python scripts/preview/preview_tibo_radar.py [--live]
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.tibo_radar.client import TiboRadarClient
from plugins.tibo_radar.models import (
    EVENT_CONFIRMED,
    EVENT_EXPECTED_WINDOW,
    EVENT_OBSERVED,
    RELEVANCE_DIRECT,
    RELEVANCE_INDIRECT,
    RadarAlertItem,
    ResetEvent,
    SourceState,
    TiboPost,
)
from plugins.tibo_radar.rendering import (
    render_alert_card,
    render_feed_card,
    render_history_card,
    render_overview_card,
    render_status_card,
)
from plugins.tibo_radar.service import TiboRadarService
from plugins.tibo_radar.store import TiboStore


async def main() -> None:
    live = "--live" in sys.argv[1:]
    out_dir = ROOT / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)

    with tempfile.TemporaryDirectory() as td:
        store = TiboStore(Path(td) / "preview.db")
        client = TiboRadarClient(rss_fallback_enabled=False, timeout_seconds=15.0)
        service = TiboRadarService(store, client)
        if live:
            await service.refresh(force=True)
        else:
            store.upsert_post(
                TiboPost(
                    "2137714741552595054",
                    "We will reset again tomorrow",
                    "https://x.com/thsottiaux/status/2137714741552595054",
                    source_time=now - timedelta(hours=1),
                    translation="我们明天会再次重置。",
                    analysis="Tibo 明确预告次日将进行新一轮额度重置。",
                    relevance=RELEVANCE_DIRECT,
                    phrases="reset again · tomorrow",
                    source_names=("codex-reset", "x-rss"),
                )
            )
            store.upsert_post(
                TiboPost(
                    "2137685978311720999",
                    "We thought about shipping some spyware, but instead we're going to stick to the script and ship a reset by 4pm PST. Enjoy.",
                    "https://x.com/thsottiaux/status/2137685978311720999",
                    source_time=now - timedelta(hours=3),
                    translation="我们原本想推送点别的，但还是按计划在太平洋时间下午 4 点前推送一次重置，祝用得开心。",
                    analysis="明确给出 PST 16:00 前重置的时间目标。",
                    relevance=RELEVANCE_DIRECT,
                    phrases="ship a reset · 4pm PST",
                    source_names=("codexradar", "codex-reset"),
                )
            )
            store.upsert_post(
                TiboPost(
                    "2136713824992731588",
                    "How about I reset every single day for a few days?",
                    "https://x.com/thsottiaux/status/2136713824992731588",
                    source_time=now - timedelta(days=2),
                    translation="要不我连续几天每天都重置一次？",
                    relevance=RELEVANCE_INDIRECT,
                    source_names=("codex-reset",),
                )
            )
            store.upsert_event(
                ResetEvent(
                    "2137714741552595054",
                    "We will reset again tomorrow",
                    "https://x.com/thsottiaux/status/2137714741552595054",
                    announced_at=now - timedelta(hours=1),
                    window_start=now + timedelta(hours=6),
                    window_end=now + timedelta(hours=30),
                    window_label="end of Tuesday",
                    status=EVENT_EXPECTED_WINDOW,
                    localized_summary="我们明天会再次重置",
                    source_label="Live radar feed",
                )
            )
            store.upsert_event(
                ResetEvent(
                    "2137685978311720999",
                    "Ship a reset by 4pm PST.",
                    "https://x.com/thsottiaux/status/2137685978311720999",
                    announced_at=now - timedelta(hours=3),
                    status=EVENT_OBSERVED,
                    localized_summary="已按计划推送一轮全局重置",
                    source_label="Operator observed",
                )
            )
            store.upsert_event(
                ResetEvent(
                    "2136595292728484104",
                    "Mostly propagated. Second reset landing tomorrow.",
                    "https://x.com/thsottiaux/status/2136595292728484104",
                    announced_at=now - timedelta(days=2),
                    effective_at=now - timedelta(days=2),
                    status=EVENT_CONFIRMED,
                    localized_summary="大部分账号已传播完成，次日还有第二轮",
                    source_label="Official confirmed",
                )
            )
            store.upsert_source_state(SourceState("codexradar", last_success_at=now, last_attempt_at=now))
            store.upsert_source_state(SourceState("codex-reset", last_success_at=now, last_attempt_at=now))
            store.upsert_source_state(SourceState("x-rss", last_attempt_at=now, last_error="503"))

        status = service.status(now=now)
        latest_completed = service.latest_completed()
        latest_confirmed = service.latest_confirmed()
        stats = service.stats(now=now)
        posts = service.latest_posts(5)
        events = service.history(6)
        events_by_id = service.events_map([p.post_id for p in posts])
        posts_by_id = service.posts_map([e.event_id for e in events])
        states = service.source_states()
        alert_items = [
            RadarAlertItem(
                item_id=posts[0].post_id,
                post=posts[0],
                event=events[0] if events else None,
            )
        ]

        renders = {
            "tibo_v2_overview.png": await render_overview_card(
                status=status, latest_completed=latest_completed, stats=stats, posts=posts[:3], source_states=states, events_by_id=events_by_id, now=now
            ),
            "tibo_v2_feed.png": await render_feed_card(
                posts=posts[:4], mode_label="重置相关", source_states=states, events_by_id=events_by_id
            ),
            "tibo_v2_status.png": await render_status_card(
                status=status, latest_completed=latest_completed, latest_confirmed=latest_confirmed, source_states=states, posts_by_id=posts_by_id, now=now
            ),
            "tibo_v2_history.png": await render_history_card(
                events=events[:5], stats=stats, source_states=states, posts_by_id=posts_by_id, now=now
            ),
            "tibo_v2_alert.png": await render_alert_card(
                items=alert_items, sensitivity_label="全部重置信号（含疑似/间接）", source_states=states, now=now
            ),
        }
        for name, png in renders.items():
            target = out_dir / name
            target.write_bytes(png)
            print(f"wrote {target} ({len(png)} bytes)")
        store.close()


if __name__ == "__main__":
    asyncio.run(main())
