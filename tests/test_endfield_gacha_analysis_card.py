"""抽卡分析卡 v3（Afterglow）：1920 宽文档、按版面常量算出的页高与分页、定稿要点（歪、免费十连、赠礼行、
CURRENT、保底格一行说明）、立绘 / 图标的烘焙、入口与 v1 回退。"""

from __future__ import annotations

import asyncio
import io
import unittest
from unittest import mock

from PIL import Image

from otae_bot.config import settings
from otae_bot.infrastructure.rendering.afterglow import RenderError, RenderUnavailable
from plugins.endfield.account.store import EndfieldRole
from plugins.endfield.gacha import draw as model
from plugins.endfield.gacha.models import (
    FreePullBatch,
    GachaAnalysis,
    KeepsakeGift,
    PoolAnalysis,
    SixStarEvent,
)
from plugins.endfield.rendering import cards
from plugins.endfield.rendering import gacha_analysis as card

TS = 1_790_000_000
DAY = 86_400


def _role(nickname: str = "示例玩家") -> EndfieldRole:
    return EndfieldRole(1, 1, "qq", "bind", "100000001234", "1", nickname, "示例服务器", True)


def _six(name: str, position: int, *, interval: int = 50, labels=(), up: str = "", icon: str = "") -> SixStarEvent:
    return SixStarEvent(name, "池", "角色", TS, item_id=name, interval=interval, pool_position=position,
                        pity_labels=tuple(labels), up_status=up, icon_path=icon)


def _pool(card_key: str, name: str, kind: str, *, item_type: str = "角色", current: bool = False, sixes: int = 0,
          latest: int = TS, **fields) -> PoolAnalysis:
    pool_id, _, version = card_key.partition("#")
    return PoolAnalysis(
        pool_id, name, item_type, fields.pop("total", 100), fields.pop("since", 5), latest_ts=latest,
        is_current=current, paid_total=fields.pop("paid", 100),
        six_stars=fields.pop("six_stars", tuple(_six(f"{name}·六星{index}", 100 - index) for index in range(sixes))),
        card_key=card_key, pool_version=int(version or 0), kind_key=kind,
        series_key=fields.pop("series_key", f"pool:{pool_id}"), **fields,
    )


def _view(pools, **fields) -> GachaAnalysis:
    return GachaAnalysis(
        role=fields.pop("role", _role()), total=sum(pool.total for pool in pools), rarity_counts={6: 1},
        pools=tuple(pools), six_stars=(), intervals=(), average_interval=None, last_sync_at=TS,
        complete=fields.pop("complete", True), errors=fields.pop("errors", ()), **fields,
    )


def _design_view(**fields) -> GachaAnalysis:
    """The shapes of the approved design: special with a free ten, weapon pools with a gift, a rerun."""
    return _view([
        _pool("special_1_6_2#0", "烟火邀星河", "special", current=True, total=142, paid=132, free_pull_count=10,
              since=22, small_pity_limit=80, small_pity_progress=22, large_pity_limit=120, large_pity_known=True,
              large_pity_consumed=True, large_pity_consumed_at=76, large_pity_up_name="明河", keepsake_progress=132,
              six_stars=(_six("余烬", 110, interval=20, labels=("歪",)), _six("明河", 76, interval=68, up="up")),
              free_batches=(FreePullBatch(TS - DAY, 10, (_six("艾尔黛拉", 0),), source="free_ten"),)),
        _pool("weaponbox_1_6_2#0", "月映申领", "weapon_limited", item_type="武器", current=True, total=60, paid=60,
              since=26, small_pity_limit=4, small_pity_progress=2, large_pity_limit=80, large_pity_known=True,
              six_stars=(_six("唤月", 2, interval=2, up="up"),),
              keepsake_gifts=(KeepsakeGift("自选武库箱", "", TS, 100, gift_kind="weapon_box", claim_count=10),)),
        _pool("rerun_chr_yvonne#1", "绚丽异彩", "rerun", current=True, total=84, paid=64, free_pull_count=20,
              since=64, series_key="rerun:yvonne", small_pity_limit=80, small_pity_progress=64,
              rush_thresholds=(30, 60, 90), rush_claimed=2, rush_used=2, series_total=64, rush_next_threshold=90,
              rush_next_remaining=26, free_batches=(FreePullBatch(TS, 10, (), source="rush", threshold=60),)),
        _pool("standard#0", "基础寻访", "standard", sixes=2, latest=TS - 5 * DAY),
    ], **fields)


def _heavy_view() -> GachaAnalysis:
    pools = [_pool("special_cur#0", "特许当期", "special", current=True, sixes=9, latest=TS + 99 * DAY,
                   small_pity_limit=80, small_pity_progress=10)]
    pools += [_pool(f"special_{index}#0", f"特许历史{index}", "special", sixes=9, latest=TS + index * DAY)
              for index in range(14)]
    pools += [_pool(f"rerun_{index}#1", f"重构{index}", "rerun", sixes=4, latest=TS + index * DAY,
                    series_key=f"rerun:{index}") for index in range(7)]
    pools += [_pool("standard#0", "基础寻访", "standard", sixes=27, latest=TS + DAY)]
    pools += [_pool(f"weponbox_{index}#0", f"武库{index}", "weapon_limited", item_type="武器", sixes=9,
                    latest=TS + index * DAY) for index in range(14)]
    return _view(pools)


def walk(node):
    yield node
    for child in node.get("children", ()) or ():
        yield from walk(child)


def texts(document) -> list[str]:
    return [node.get("content", "") for node in walk(document.to_dict()["root"]) if node.get("type") == "Text"]


def _png(size=(200, 200), color=(200, 40, 40, 255)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


class DocumentTests(unittest.TestCase):


    def test_heavy_account_paginates_under_the_cap_and_numbers_pages(self):
        pages = card.gacha_pages(_heavy_view(), uid="****1234")
        count = len(pages.documents)
        self.assertGreater(count, 2)
        self.assertTrue(all(height <= model.GACHA_PAGE_MAX_HEIGHT for height in pages.heights))
        first, second = texts(pages.documents[0]), texts(pages.documents[1])
        self.assertIn(f"免费十连单列展示，不计入任何保底 · 1 / {count}", first)
        self.assertIn(f"免费十连单列展示，不计入任何保底 · 2 / {count}", second)
        self.assertIn("示例玩家 · 抽卡分析（续）", second)
        self.assertIn("卡池总数", first)
        self.assertNotIn("卡池总数", second)
        self.assertIn("（续）", second)
        self.assertTrue(any(text.startswith(("本池未完", "本栏续见")) for text in first))

    def test_every_record_appears_once_across_pages(self):
        view = _heavy_view()
        pages = card.gacha_pages(view, uid="u")
        names = [text for document in pages.documents for text in texts(document)]
        expected = sum(len(pool.six_stars) for pool in view.pools)
        records = [text for text in names if "·六星" in text]
        self.assertEqual(len(records), expected)
        self.assertEqual(len(set(records)), len({six.name for pool in view.pools for six in pool.six_stars}))

    def test_warning_and_partial_state(self):
        view = _design_view(errors=("启程寻访：接口超时",), complete=False)
        content = texts(card.gacha_pages(view, uid="u").documents[0])
        self.assertIn("部分数据", content)
        self.assertIn("有 1 个卡池同步失败，其他成功数据已保留。", content)


class EntryTests(unittest.TestCase):

    def test_dispatcher_falls_back_to_v1(self):
        view = _design_view()
        v1 = mock.AsyncMock(return_value=(b"v1",))
        cases = [
            (mock.AsyncMock(return_value=(b"v3",)), (b"v3",)),
            (mock.AsyncMock(side_effect=RenderUnavailable("down")), (b"v1",)),
            (mock.AsyncMock(side_effect=RenderError("refused")), (b"v1",)),
        ]
        with mock.patch.object(cards, "_draw_gacha_analysis_cards_v1", v1):
            for v3, expected in cases:
                with self.subTest(v3=v3), mock.patch.object(card, "draw_gacha_analysis_cards", v3):
                    self.assertEqual(asyncio.run(cards.draw_gacha_analysis_cards(view, uid="u")), expected)
            with settings.override({"plugins": {"plugins.endfield": {"gacha_layout": "v1"}}}), \
                    mock.patch.object(card, "draw_gacha_analysis_cards", mock.AsyncMock()) as v3:
                self.assertEqual(asyncio.run(cards.draw_gacha_analysis_cards(view, uid="u")), (b"v1",))
                v3.assert_not_awaited()

    def test_other_failures_propagate(self):
        boom = mock.AsyncMock(side_effect=ValueError("bug"))
        with mock.patch.object(card, "draw_gacha_analysis_cards", boom), self.assertRaises(ValueError):
            asyncio.run(cards.draw_gacha_analysis_cards(_design_view(), uid="u"))


if __name__ == "__main__":
    unittest.main()
