"""Stand-ins for hyw_frontier.ddgs._search_worker, importable by the spawned worker processes."""
from __future__ import annotations

import os
import time


def fake_search_worker(params: dict, images: bool, proxy: str | None, timeout: float) -> tuple[str, object]:
    query = params["query"]
    if query == "abort":
        os.abort()  # What a native panic in the HTTP stack looks like to the pool.
    if query == "sleep":
        time.sleep(60)
    if query.startswith("kind "):
        return query.removeprefix("kind "), None
    if query == "no list":
        return "ok", {"unexpected": True}
    return "ok", [{"href": f"https://example.com/{query.replace(' ', '-')}", "title": query,
                   "body": f"proxy={proxy}"}]
