"""Dynamic/Opus link parsing and preview card creation."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.support.bilibili import asyncio_test
from tests.support.loaders import _load_bili_new_module


@pytest.fixture(scope="module")
def bili():
    return SimpleNamespace(api=_load_bili_new_module("api"))


class _FakeSession:
    def __init__(self, location: str | dict[str, str]):
        self.location = location
        self.calls: list[str] = []

    async def head_location(self, url: str) -> str:
        self.calls.append(url)
        if isinstance(self.location, dict):
            return self.location.get(url, url)
        return self.location


@asyncio_test
async def test_parses_t_bilibili_dynamic_link(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    parsed = await bili.api.links.parse_link(api, "https://t.bilibili.com/1266116596080836657")
    assert parsed.kind == bili.api.links.KIND_DYNAMIC
    assert parsed.value == "1266116596080836657"


@asyncio_test
async def test_parses_opus_link_with_query(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    parsed = await bili.api.links.parse_link(
        api, "https://www.bilibili.com/opus/1266116596080836657?share_from=dynamic"
    )
    assert parsed.kind == bili.api.links.KIND_DYNAMIC
    assert parsed.value == "1266116596080836657"


@asyncio_test
async def test_parses_mobile_dynamic_link(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    parsed = await bili.api.links.parse_link(
        api, "https://m.bilibili.com/dynamic/1266116596080836657?share=copy"
    )
    assert parsed.kind == bili.api.links.KIND_DYNAMIC
    assert parsed.value == "1266116596080836657"


@asyncio_test
async def test_short_link_expands_to_dynamic(bili):
    api = SimpleNamespace(session=_FakeSession("https://www.bilibili.com/opus/1266116596080836657"))
    parsed = await bili.api.links.parse_link(api, "https://b23.tv/abc")
    assert parsed.kind == bili.api.links.KIND_DYNAMIC
    assert parsed.value == "1266116596080836657"


@asyncio_test
async def test_short_link_expands_to_mobile_dynamic(bili):
    api = SimpleNamespace(session=_FakeSession("https://m.bilibili.com/dynamic/1266116596080836657"))
    parsed = await bili.api.links.parse_link(api, "https://b23.tv/abc")
    assert parsed.kind == bili.api.links.KIND_DYNAMIC
    assert parsed.value == "1266116596080836657"


@asyncio_test
async def test_bili2233_and_other_official_short_links_expand(bili):
    for host in ("bili2233.cn", "bili22.cn", "bili23.cn", "bili33.cn", "acg.tv"):
        session = _FakeSession(
            "https://www.bilibili.com/video/BV1NEUPz4EK9?share_source=COPY&unique_k=jn85eEz"
        )
        api = SimpleNamespace(session=session)
        parsed = await bili.api.links.parse_link(api, f"看看 https://{host}/jn85eEz，很厉害")
        assert parsed is not None, host
        assert (parsed.kind, parsed.value) == (bili.api.links.KIND_VIDEO, "BV1NEUPz4EK9")
        assert session.calls == [f"https://{host}/jn85eEz"]


@asyncio_test
async def test_chained_short_link_follows_redirects_up_to_limit(bili):
    session = _FakeSession(
        {
            "https://bili2233.cn/jn85eEz": "https://b23.tv/nextHop",
            "https://b23.tv/nextHop": "https://www.bilibili.com/video/BV1NEUPz4EK9",
        }
    )
    api = SimpleNamespace(session=session)
    parsed = await bili.api.links.parse_link(api, "https://bili2233.cn/jn85eEz")
    assert parsed is not None
    assert (parsed.kind, parsed.value) == (bili.api.links.KIND_VIDEO, "BV1NEUPz4EK9")
    assert session.calls == ["https://bili2233.cn/jn85eEz", "https://b23.tv/nextHop"]


@asyncio_test
async def test_lookalike_short_link_hosts_are_not_expanded(bili):
    for text in (
        "https://notbili2233.cn/jn85eEz",
        "https://bili2233.cn.evil.tld/jn85eEz",
        "https://fakeb23.tv/abc",
    ):
        session = _FakeSession("https://www.bilibili.com/video/BV1NEUPz4EK9")
        api = SimpleNamespace(session=session)
        assert await bili.api.links.parse_link(api, text) is None, text
        assert session.calls == [], text


@asyncio_test
async def test_live_and_video_links_still_parse(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    live = await bili.api.links.parse_link(api, "https://live.bilibili.com/25731103")
    video = await bili.api.links.parse_link(api, "https://www.bilibili.com/video/BV1xx411c7mD")
    assert (live.kind, live.value) == (bili.api.links.KIND_LIVE, "25731103")
    assert (video.kind, video.value) == (bili.api.links.KIND_VIDEO, "BV1xx411c7mD")


@asyncio_test
async def test_live_link_variants(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    for text in (
        "https://live.bilibili.com/25731103/",
        "https://live.bilibili.com/blanc/25731103",
        "https://live.bilibili.com/h5/25731103",
    ):
        parsed = await bili.api.links.parse_link(api, text)
        assert (parsed.kind, parsed.value) == (bili.api.links.KIND_LIVE, "25731103")


@asyncio_test
async def test_links_followed_by_cjk_punctuation_still_parse(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    live, value = bili.api.links.KIND_LIVE, "25731103"
    dynamic, item_id = bili.api.links.KIND_DYNAMIC, "1266116596080836657"
    # A pasted link sits inside the sentence; the matcher must stop at the mark
    # instead of requiring the whole tail to be whitespace.
    parsed = await bili.api.links.parse_link(
        api, f"看直播 https://live.bilibili.com/{value}，速来"
    )
    assert (parsed.kind, parsed.value) == (live, value)
    assert parsed.url == f"https://live.bilibili.com/{value}"
    parsed = await bili.api.links.parse_link(
        api, f"https://www.bilibili.com/opus/{item_id}，很好看"
    )
    assert (parsed.kind, parsed.value) == (dynamic, item_id)
    assert parsed.url == f"https://www.bilibili.com/opus/{item_id}"
    parsed = await bili.api.links.parse_link(api, f"https://live.bilibili.com/{value}！")
    assert (parsed.kind, parsed.value) == (live, value)
    assert parsed.url == f"https://live.bilibili.com/{value}"
    # Any non-ASCII tail ends the URL: opening brackets, Chinese quotes and
    # text pasted with no separator at all. A blacklist of full-width marks
    # kept missing these and swallowed the rest of the sentence.
    for tail in (
        "速来",
        "（开播了）",
        "【直播】",
        "「直播间」",
        "《直播》",
        "」",
        "。。",
    ):
        parsed = await bili.api.links.parse_link(
            api, f"https://live.bilibili.com/{value}{tail}"
        )
        assert (parsed.kind, parsed.value) == (live, value), tail
    parsed = await bili.api.links.parse_link(
        api, f"「https://t.bilibili.com/{item_id}」"
    )
    assert (parsed.kind, parsed.value) == (dynamic, item_id)
    # ASCII brackets still only trim at the end of the match.
    parsed = await bili.api.links.parse_link(
        api, f"(https://live.bilibili.com/{value})"
    )
    assert (parsed.kind, parsed.value) == (live, value)


@asyncio_test
async def test_url_stops_at_astral_chars_and_markdown_wrappers(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    live, value = bili.api.links.KIND_LIVE, "25731103"
    url = f"https://live.bilibili.com/{value}"
    for tail in ("🎉", "\x7f速来"):
        parsed = await bili.api.links.parse_link(api, f"看直播 {url}{tail}")
        assert (parsed.kind, parsed.value) == (live, value), repr(tail)
        assert parsed.url == url
    for wrapped in (f"`{url}`", f"**{url}**", f"~~{url}~~", f"|{url}|"):
        parsed = await bili.api.links.parse_link(api, wrapped)
        assert (parsed.kind, parsed.value) == (live, value), wrapped
        assert parsed.url == url


@asyncio_test
async def test_port_and_trailing_dot_hosts_parse(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    live, value = bili.api.links.KIND_LIVE, "25731103"
    dynamic, item_id = bili.api.links.KIND_DYNAMIC, "1266116596080836657"
    for text in (
        f"https://live.bilibili.com:443/{value}",
        f"https://live.bilibili.com./{value}",
    ):
        parsed = await bili.api.links.parse_link(api, text)
        assert (parsed.kind, parsed.value) == (live, value), text
    for text in (
        f"https://www.bilibili.com:443/opus/{item_id}",
        f"https://bilibili.com./opus/{item_id}",
    ):
        parsed = await bili.api.links.parse_link(api, text)
        assert (parsed.kind, parsed.value) == (dynamic, item_id), text


@asyncio_test
async def test_activity_and_topic_paths_are_not_ids(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    for text in (
        "https://live.bilibili.com/activity/2024/x",
        "https://live.bilibili.com/activity/2024",
        "https://t.bilibili.com/topic/12345",
        "https://www.bilibili.com/opus/12345/extra",
    ):
        assert await bili.api.links.parse_link(api, text) is None


@asyncio_test
async def test_lookalike_hosts_are_not_bilibili_links(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    for text in (
        "https://notbilibili.com/opus/1266116596080836657",
        "https://t.bilibili.com.evil.tld/1266116596080836657",
        "https://live.bilibili.com.evil.tld/25731103",
    ):
        assert await bili.api.links.parse_link(api, text) is None


@asyncio_test
async def test_query_string_does_not_override_the_path_link(bili):
    api = SimpleNamespace(session=_FakeSession(""))
    parsed = await bili.api.links.parse_link(
        api,
        "https://www.bilibili.com/video/BV1xx411c7mD?next=https://www.bilibili.com/opus/123",
    )
    assert parsed.kind == bili.api.links.KIND_VIDEO
    assert parsed.value == "BV1xx411c7mD"


@asyncio_test
async def test_card_for_dynamic_link_uses_detail_item(bili):
    assert hasattr(bili.api.BiliApi, "dynamic_detail")
    detail_item = {
        "id_str": "1266116596080836657",
        "type": "DYNAMIC_TYPE_DRAW",
        "modules": {
            "module_author": {"mid": "341368", "pub_ts": 1793629142, "name": "UP"},
            "module_dynamic": {
                "desc": None,
                "major": {
                    "type": "MAJOR_TYPE_OPUS",
                    "opus": {"summary": {"text": "下一首应该是一个完全的手癖放出"}},
                },
            },
        },
    }

    async def dynamic_detail(item_id):
        assert item_id == "1266116596080836657"
        return detail_item

    api = SimpleNamespace(dynamic_detail=dynamic_detail)
    parsed = bili.api.links.ParsedLink(
        bili.api.links.KIND_DYNAMIC,
        "1266116596080836657",
        "https://t.bilibili.com/1266116596080836657",
    )
    card = await bili.api.BiliApi.card_for_link(api, parsed)
    assert card.card_type == bili.api.links.KIND_DYNAMIC
    assert card.item_id == "1266116596080836657"
    assert card.description == "下一首应该是一个完全的手癖放出"
    assert card.uid == "341368"


@asyncio_test
async def test_invisible_dynamic_link_raises_for_the_handler_to_skip(bili):
    # Deleted/hidden dynamics raise DynamicDetailUnavailable, not a generic
    # BiliAPIError: only this class is the "nothing to retry" signal.
    unavailable = bili.api.session.DynamicDetailUnavailable

    async def dynamic_detail(item_id):
        raise unavailable(f"动态 {item_id} 不可见")

    api = SimpleNamespace(dynamic_detail=dynamic_detail)
    parsed = bili.api.links.ParsedLink(
        bili.api.links.KIND_DYNAMIC,
        "1",
        "https://t.bilibili.com/1",
    )
    with pytest.raises(unavailable):
        await bili.api.BiliApi.card_for_link(api, parsed)


@asyncio_test
async def test_handler_silently_skips_an_invisible_dynamic(bili):
    # The real silent catch: handle_link_preview swallows the raise at debug
    # level and sends no card at all. Only the service call is faked.
    from plugins.bilibilibot import handlers

    unavailable = bili.api.session.DynamicDetailUnavailable
    sent = []

    async def preview_link(text, *, scope=""):
        assert "t.bilibili.com/1" in text
        raise unavailable("动态 1 不可见")

    async def send(chain):
        sent.append(chain)

    session = SimpleNamespace(
        event=SimpleNamespace(content="https://t.bilibili.com/1"),
        send=send,
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(handlers.service, "preview_link", preview_link)
        assert await handlers.handle_link_preview(session) is None
    assert sent == []


@asyncio_test
async def test_preview_dedup_suppresses_short_then_full_link_in_same_scope():
    import asyncio
    from plugins.bilibilibot.api.links import ParsedLink
    from plugins.bilibilibot.models import BiliCard, KIND_LIVE, KIND_VIDEO
    from plugins.bilibilibot.service import BiliService, LinkPreviewDeduper

    now = [100.0]

    class _Client:
        def __init__(self):
            self.card_calls = 0
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def parse_link(self, text: str):
            if "jn85eEz" in text or "BV1NEUPz4EK9" in text:
                return ParsedLink(KIND_VIDEO, "BV1NEUPz4EK9", "https://www.bilibili.com/video/BV1NEUPz4EK9")
            if "live.bilibili.com/777" in text:
                return ParsedLink(KIND_LIVE, "777", "https://live.bilibili.com/777")
            if "live.bilibili.com/25731103" in text:
                return ParsedLink(KIND_LIVE, "25731103", "https://live.bilibili.com/25731103")
            return None

        async def card_for_link(self, parsed: ParsedLink):
            self.card_calls += 1
            if parsed.kind == KIND_VIDEO and self.card_calls == 1:
                self.started.set()
                await self.release.wait()
            return BiliCard(
                parsed.kind,
                "标题",
                item_id=parsed.value,
                room_id="25731103" if parsed.kind == KIND_LIVE else "",
                url=parsed.url,
            )

    client = _Client()
    service = BiliService(
        store=SimpleNamespace(),
        client=client,
        preview_deduper=LinkPreviewDeduper(15.0, clock=lambda: now[0]),
    )

    # 1. In-flight race: BotB echoes full URL while BotA is still fetching short link.
    first_task = asyncio.create_task(
        service.preview_link("https://bili2233.cn/jn85eEz", scope="qq:1:group:100")
    )
    await client.started.wait()
    dup_in_flight = await service.preview_link(
        "BotB: https://www.bilibili.com/video/BV1NEUPz4EK9", scope="qq:1:group:100"
    )
    assert dup_in_flight is None
    client.release.set()
    first_card = await first_task
    assert first_card is not None
    assert client.card_calls == 1

    # 2. Within cooldown in same group: suppressed; different group: allowed.
    now[0] += 5.0
    assert (
        await service.preview_link(
            "https://www.bilibili.com/video/BV1NEUPz4EK9", scope="qq:1:group:100"
        )
        is None
    )
    other_group = await service.preview_link(
        "https://www.bilibili.com/video/BV1NEUPz4EK9", scope="qq:1:group:200"
    )
    assert other_group is not None
    assert client.card_calls == 2

    # 3. After cooldown expires: previews again.
    now[0] += 11.0
    after_cooldown = await service.preview_link(
        "https://bili2233.cn/jn85eEz", scope="qq:1:group:100"
    )
    assert after_cooldown is not None
    assert client.card_calls == 3

    # 4. Short live room id resolved to canonical long room id suppresses duplicate long link.
    short_live = await service.preview_link("https://live.bilibili.com/777", scope="qq:1:group:100")
    assert short_live is not None
    assert (
        await service.preview_link("https://live.bilibili.com/25731103", scope="qq:1:group:100")
        is None
    )


@asyncio_test
async def test_preview_dedup_releases_claim_on_error_and_respects_zero_window():
    from plugins.bilibilibot.api.links import ParsedLink
    from plugins.bilibilibot.models import BiliCard, KIND_VIDEO
    from plugins.bilibilibot.service import BiliService, LinkPreviewDeduper

    attempts = [0]

    class _FlakyClient:
        async def parse_link(self, text: str):
            return ParsedLink(KIND_VIDEO, "BV1NEUPz4EK9", "https://www.bilibili.com/video/BV1NEUPz4EK9")

        async def card_for_link(self, parsed: ParsedLink):
            attempts[0] += 1
            if attempts[0] == 1:
                raise RuntimeError("transient")
            return BiliCard(KIND_VIDEO, "标题", item_id=parsed.value, url=parsed.url)

    service = BiliService(
        store=SimpleNamespace(),
        client=_FlakyClient(),
        preview_deduper=LinkPreviewDeduper(15.0, clock=lambda: 100.0),
    )
    with pytest.raises(RuntimeError):
        await service.preview_link("https://bili2233.cn/jn85eEz", scope="qq:1:group:100")
    # Failed first attempt must not block a subsequent retry.
    retried = await service.preview_link("https://bili2233.cn/jn85eEz", scope="qq:1:group:100")
    assert retried is not None
    assert attempts[0] == 2

    disabled = BiliService(
        store=SimpleNamespace(),
        client=_FlakyClient(),
        preview_deduper=LinkPreviewDeduper(0.0, clock=lambda: 100.0),
    )
    assert await disabled.preview_link("https://bili2233.cn/jn85eEz", scope="qq:1:group:100") is not None
    assert await disabled.preview_link("https://bili2233.cn/jn85eEz", scope="qq:1:group:100") is not None
