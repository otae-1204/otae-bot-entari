"""关卡使用率卡（Afterglow）：单关卡 / 历史排行、对照表总览（隐藏样本少的关卡、宽窄卡、分页）、页脚口径、
单位、强调色、样本不足、头像处理与调用方接线。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import time
import unittest
from dataclasses import replace
from unittest import mock

from plugins.endfield.rendering import usage as card
from plugins.endfield.usage.models import (
    UsageHistoryReport,
    UsageOperator,
    UsageOverviewReport,
    UsageStageKey,
    UsageStageReport,
    UsageStageSummary,
    UsageTeam,
    UsageTeamMember,
)

NOW = 1_795_096_801
URL = "https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites/charremoteicon"


def png_bytes(size=(40, 40), color=(200, 30, 30, 255)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def op(name, used, sample, *, rarity=6, profession="术师", key=None) -> UsageOperator:
    return UsageOperator(key or f"key-{name}", name, rarity, profession, 1, f"{URL}/icon_{name}.png", used, sample,
                         used / sample if sample else None)


def member(name) -> UsageTeamMember:
    return UsageTeamMember(f"key-{name}", name, 6, f"{URL}/icon_{name}.png")


def ranking(sample=100, count=12):
    return tuple(op(f"干员{index:02d}", max(1, 90 - index * 7), sample) for index in range(count))


def teams(sample=100):
    return (UsageTeam(tuple(member(name) for name in ("甲", "乙", "丙", "丁")), 14, 14 / sample, 0, 74),
            UsageTeam(tuple(member(name) for name in ("甲", "乙")), 9, 9 / sample, 0, 0),
            UsageTeam(tuple(member(name) for name in ("丙",)), 5, 5 / sample, 0, 95))


def stage_report(**overrides) -> UsageStageReport:
    values = {"key": UsageStageKey("monument", "a1", "", "s1", "hard"), "stage_name": "虫傀呼应",
              "activity_name": "丰碑留名·魇林", "scope_name": "", "difficulty": "hard", "scope": "global",
              "sample_count": 100, "bound_role_count": 120, "coverage": 100 / 120, "insufficient": False,
              "operators": ranking(), "teams": teams(), "team_combo_total": 30, "latest_record_ts": NOW - 3600,
              "regions": ("cn",), "snapshot_updated_at": NOW}
    values.update(overrides)
    return UsageStageReport(**values)


def history_report(**overrides) -> UsageHistoryReport:
    values = {"family": "monument", "scope": "global", "difficulty": "hard", "bound_role_count": 455,
              "sample_count": 12825, "recorded_role_count": 419, "period_count": 8, "operators": ranking(12825),
              "teams": teams(12825), "team_combo_total": 666, "latest_record_ts": NOW - 3600, "regions": ("cn",),
              "snapshot_updated_at": NOW}
    values.update(overrides)
    return UsageHistoryReport(**values)


def summary(name, sample, rates: dict[str, float], bound=455) -> UsageStageSummary:
    operators = tuple(sorted((op(person, round(rate * sample), sample) for person, rate in rates.items()),
                             key=lambda item: -item.usage_rate))
    return UsageStageSummary(name, f"id-{name}", "hard", sample, sample < 3, operators[:3], bound, operators)


def overview_report(stages, **overrides) -> UsageOverviewReport:
    values = {"family": "monument", "activity_name": "丰碑留名·魇林", "scope_name": "", "difficulty": "hard",
              "scope": "global", "bound_role_count": 455, "stages": tuple(stages), "recorded_role_count": 391,
              "regions": ("cn",), "snapshot_updated_at": NOW, "latest_record_ts": NOW - 3600}
    values.update(overrides)
    return UsageOverviewReport(**values)


def four_stages():
    names = [f"干员{index}" for index in range(10)]
    return [summary(f"关卡{stage}", 300 + stage, {name: (0.9 - 0.08 * index + 0.01 * stage) % 1
                                                  for index, name in enumerate(names)})
            for stage in range(4)]


def walk(node):
    yield node
    for child in node.get("children", ()):
        yield from walk(child)


def texts(doc) -> list[str]:
    out = []
    for node in walk(doc["root"]):
        if node.get("type") == "Text":
            out.append(node.get("content") or "".join(
                span if isinstance(span, str) else span.get("text", "") for span in node.get("spans", ())))
    return out


def dumped(doc) -> str:
    return json.dumps(doc, ensure_ascii=False)


class RankingTests(unittest.TestCase):
    def test_stage_card_ranks_eight_and_folds_the_rest(self):
        doc = card.stage_document(stage_report()).to_dict()
        content = texts(doc)
        self.assertIn("影拓丰碑 · 使用率", content)
        self.assertIn("虫傀呼应 · 困难 · 丰碑留名·魇林", content)
        self.assertIn("全局统计", content)
        self.assertIn("12 名干员", content)
        self.assertIn("干员07", content)
        self.assertNotIn("干员08", content)
        self.assertIn("其余 4 名干员各 ≤ 34 人", content)
        self.assertIn("90 人", content)
        for caption in ("有记录样本", "绑定角色", "覆盖率", "队伍组合", "常用队伍"):
            self.assertIn(caption, content)
        self.assertIn("83%", content)
        # Star tags by rarity (§6 ranking kind), the top three ranks gold / silver / bronze.
        self.assertIn("6★", content)
        self.assertIn("#e07b1a", dumped(doc))
        for color in card.MEDALS:
            self.assertIn(color, dumped(doc))

    def test_team_rows(self):
        content = texts(card.stage_document(stage_report()).to_dict())
        self.assertIn("甲 · 乙 · 丙 · 丁", content)
        self.assertIn("14 次 · 平均用时 1:14", content)
        # A team without pass times leaves the time out.
        self.assertIn("9 次", content)
        self.assertIn("5 次 · 平均用时 1:35", content)

    def test_history_counts_records_not_people(self):
        content = texts(card.history_document(history_report()).to_dict())
        self.assertIn("影拓丰碑 · 历史总使用率", content)
        self.assertIn("困难 · 8 期", content)
        self.assertIn("12,825", content)
        self.assertIn("90 次", content)
        self.assertIn("其余 4 名干员各 ≤ 34 次", content)
        self.assertFalse(any(item.endswith(" 人") for item in content))

    def test_footer_follows_the_scope(self):
        for doc in (card.stage_document(stage_report(regions=("cn", "asia"))).to_dict(),
                    card.history_document(history_report()).to_dict()):
            content = texts(doc)
            self.assertFalse(any("本群已绑定角色" in item or "统计范围" in item for item in content))
        self.assertIn("数据来源 森空岛 · 国服 / 亚服", texts(card.stage_document(
            stage_report(regions=("cn", "asia"))).to_dict()))
        self.assertIn("群内统计", texts(card.stage_document(stage_report(scope="group")).to_dict()))
        self.assertIn("个人统计", texts(card.history_document(history_report(subject_label="个人统计")).to_dict()))

    def test_status_line_times(self):
        content = texts(card.stage_document(stage_report()).to_dict())
        self.assertIn("最佳记录口径", content)
        self.assertIn(f"快照 {card.clock(NOW)}", content)
        self.assertEqual(card.clock(0), "")
        stamp = int(time.mktime((2025, 3, 4, 5, 6, 0, 0, 0, -1)))
        self.assertEqual(card.clock(stamp, now=NOW), "2025-03-04 05:06")
        self.assertEqual(card.clock(NOW, now=NOW), time.strftime("%m-%d %H:%M", time.localtime(NOW)))

    def test_insufficient_stage_lists_records_without_rates(self):
        report = stage_report(scope="group", sample_count=2, insufficient=True, bound_role_count=17)
        content = texts(card.stage_document(report).to_dict())
        self.assertIn("样本不足：2 / 3，再有 1 人打这关就会出排行", content)
        self.assertIn("已有记录", content)
        self.assertIn("14 次", content)
        self.assertNotIn("14%", content)
        self.assertNotIn("干员00", content)

    def test_insufficient_and_empty_history(self):
        content = texts(card.history_document(history_report(sample_count=2, scope="group")).to_dict())
        self.assertIn("样本不足：2 / 3，再有 1 条最佳记录才会出总榜", content)
        self.assertNotIn("常用队伍", content)
        # One player's history is drawn whatever its size.
        personal = history_report(sample_count=1, subject_label="个人统计")
        self.assertFalse(card.history_insufficient(personal))
        empty = texts(card.stage_document(stage_report(operators=(), teams=())).to_dict())
        self.assertIn("这关还没有干员使用记录", empty)
        self.assertNotIn("常用队伍", empty)

    def test_full_rates_stay_on_one_line(self):
        # 「100%」 at 36px is wider than its 92px column: it must overflow, not break before the %.
        report = stage_report(operators=tuple(op(f"干员{index}", 100, 100) for index in range(4)))
        nodes = [node for node in walk(card.stage_document(report).to_dict()["root"])
                 if node.get("type") == "Text" and node.get("content") == "100%"]
        self.assertEqual(len(nodes), 4)
        self.assertTrue(all(node["style"].get("wrap") is False for node in nodes))

    def test_unknown_rarity_and_profession_have_no_tags(self):
        report = stage_report(operators=(op("未知干员", 50, 100, rarity=0, profession=""),))
        content = texts(card.stage_document(report).to_dict())
        self.assertIn("未知干员", content)
        self.assertFalse(any(item.endswith("★") for item in content))

    def test_echoes_palette(self):
        report = stage_report(key=UsageStageKey("war_echo", "a1", "", "s1", "cruel"), difficulty="cruel")
        doc = dumped(card.stage_document(report).to_dict())
        self.assertIn("#3d7fd1", doc)   # header line (§5 暗色强调色提亮)
        self.assertIn("#2c63a8", doc)   # status dot, the first bar
        self.assertIn("#eaf0f7", doc)   # the first team's row
        self.assertNotIn("#ffb300", doc)
        monument = dumped(card.stage_document(stage_report()).to_dict())
        self.assertIn("#ffb300", monument)
        self.assertIn("#fff6e0", monument)


class OverviewTests(unittest.TestCase):
    def test_table_rows_by_mean_usage_and_leads(self):
        stages = [summary("甲关", 300, {"诀": 0.9, "祀": 0.5, "梨诺": 0.6}),
                  summary("乙关", 300, {"诀": 0.8, "梨诺": 0.85}),
                  summary("丙关", 300, {"诀": 0.9, "祀": 0.95})]
        plan = card.matrix_plan(overview_report(stages))
        self.assertEqual([item.name for item in plan.operators], ["诀", "梨诺", "祀"])
        self.assertEqual(plan.leads, {"id-甲关": "key-诀", "id-乙关": "key-梨诺", "id-丙关": "key-祀"})
        self.assertEqual((plan.hidden, plan.rest), (0, 0))
        content = texts(card.overview_document(overview_report(stages)).to_dict())
        self.assertIn("各关使用率", content)
        self.assertIn("样本 300 · 覆盖 66%", content)
        self.assertIn("270 人", content)
        # 祀 never played 乙关: 0% in the weak colour.
        self.assertIn("0%", content)

    def test_eight_rows_and_the_rest(self):
        doc = card.overview_document(overview_report(four_stages())).to_dict()
        content = texts(doc)
        plan = card.matrix_plan(overview_report(four_stages()))
        self.assertEqual(len(plan.operators), 8)
        self.assertIn("其余 2 名干员未列出", content)
        self.assertIn("可统计关卡", content)
        self.assertIn("/ 4", content)
        self.assertEqual(card.matrix_width(4), 1080)

    def test_hides_thin_stages_and_says_so_in_the_footer(self):
        stages = four_stages() + [summary("薄关", 11, {"干员0": 0.5}), summary("空关", 0, {})]
        report = overview_report(stages)
        plan = card.matrix_plan(report)
        self.assertEqual(plan.threshold, 20)
        self.assertEqual(len(plan.stages), 4)
        self.assertEqual(plan.hidden, 2)
        content = texts(card.overview_document(report).to_dict())
        self.assertNotIn("薄关", content)
        self.assertIn("数据来源 森空岛 · 国服 · 另有 2 关样本不足 20，未列出", content)
        self.assertIn("/ 6", content)

    def test_small_groups_keep_a_lower_threshold(self):
        stages = [summary("甲关", 12, {"诀": 0.5}), summary("乙关", 5, {"诀": 0.4}), summary("丙关", 2, {"诀": 1.0})]
        plan = card.matrix_plan(overview_report(stages, scope="group", bound_role_count=19))
        self.assertEqual(plan.threshold, 6)
        self.assertEqual([stage.stage_name for stage in plan.stages], ["甲关"])
        personal = card.matrix_plan(overview_report(stages, subject_label="个人统计"))
        self.assertEqual(len(personal.stages), 3)

    def test_wide_card_from_six_stages_only_percentages(self):
        stages = [summary(f"关卡{index}", 300, {"诀": 0.9, "祀": 0.4}) for index in range(9)]
        docs = card.overview_documents(overview_report(stages, family="war_echo"), card.UsageArt())
        self.assertEqual([width for _, width in docs], [1600])
        doc = docs[0][0].to_dict()
        content = texts(doc)
        self.assertIn("样本 300", content)
        self.assertNotIn("样本 300 · 覆盖 66%", content)
        self.assertFalse(any(item.endswith(" 人") for item in content))
        self.assertIn("#3d7fd1", dumped(doc))
        self.assertIn("rgba(44,99,168,0.12)", dumped(doc))
        self.assertEqual(card.matrix_width(5), 1080)
        self.assertEqual(card.matrix_width(6), 1600)
        # Five stages: still 1080, coverage in the head, no counts in the cells.
        five = texts(card.overview_document(overview_report(stages[:5])).to_dict())
        self.assertIn("样本 300 · 覆盖 66%", five)
        self.assertFalse(any(item.endswith(" 人") for item in five))

    def test_more_than_nine_stages_split_evenly(self):
        stages = [summary(f"关卡{index}", 300, {"诀": 0.9}) for index in range(12)]
        docs = card.overview_documents(overview_report(stages), card.UsageArt())
        self.assertEqual(len(docs), 2)
        self.assertEqual([width for _, width in docs], [1600, 1600])
        self.assertIn("1 / 2", texts(docs[0][0].to_dict()))
        self.assertIn("2 / 2", texts(docs[1][0].to_dict()))

    def test_nothing_to_show(self):
        thin = [replace(stage, sample_count=2) for stage in four_stages()]
        content = texts(card.overview_document(overview_report(thin)).to_dict())
        self.assertIn("各关样本都还太少，暂不出对照表", content)
        self.assertIn("/ 4", content)
        content = texts(card.overview_document(overview_report([])).to_dict())
        self.assertIn("这一期还没有可统计的关卡", content)

    def test_reports_without_full_operator_lists_use_the_leads(self):
        stage = summary("甲关", 300, {"诀": 0.9, "祀": 0.5})
        plan = card.matrix_plan(overview_report([replace(stage, operators=())]))
        self.assertEqual([item.name for item in plan.operators], ["诀", "祀"])

    def test_few_stages_list_each_stages_teams(self):
        names = ("凶行揭明·三位一体Ⅷ", "凶行揭明·聂菲斯Ⅷ")
        stages = [replace(summary(name, 300, {"诀": 0.9, "祀": 0.5}), teams=teams(300), team_combo_total=12)
                  for name in names]
        report = overview_report(stages, activity_name="暴君武装", difficulty="ladder")
        content = texts(card.overview_document(report).to_dict())
        self.assertIn("暴君武装 · Lv Ⅷ", content)
        # A section per stage, named by it, with its top teams in the stage card's rows.
        self.assertEqual(content.count("常用队伍"), 2)
        self.assertEqual([item for item in content if item in names], list(names) * 2)  # table head, sections
        self.assertEqual(content.count("甲 · 乙 · 丙 · 丁"), 2)
        self.assertIn("14 次 · 平均用时 1:14", content)
        self.assertEqual(card.matrix_width(2), 1080)
        self.assertIn(member("丁").avatar_url, card.overview_urls(report))
        self.assertEqual(card.overview_avatar_size(report), 56)
        # A stage hidden for too few samples lists no teams; an overview without teams keeps its 44px avatars.
        thin = overview_report([stages[0], replace(stages[1], sample_count=10)])
        self.assertEqual(texts(card.overview_document(thin).to_dict()).count("常用队伍"), 1)
        plain = overview_report(four_stages())
        self.assertNotIn("常用队伍", texts(card.overview_document(plain).to_dict()))
        self.assertEqual(card.overview_avatar_size(plain), 44)


class ArtTests(unittest.TestCase):
    def test_prepare_art_inlines_at_display_size(self):
        from PIL import Image

        url = f"{URL}/icon_甲.png"
        art = card.prepare_art({url: png_bytes((180, 180)), "https://x.invalid/b.png": b"not an image"}, 56)
        self.assertEqual(list(art.avatars), [url])
        size = Image.open(io.BytesIO(base64.b64decode(art.avatars[url].split(",", 1)[1]))).size
        self.assertEqual(size, (84, 84))                # 56px at the card's 1.5x

    def test_urls_and_missing_avatars(self):
        report = stage_report()
        self.assertEqual(len(card.stage_urls(report)), 8 + 4)
        self.assertEqual(card.stage_urls(replace(report, insufficient=True)),
                         [member(name).avatar_url for name in ("甲", "乙", "丙", "丁")])
        self.assertEqual(card.history_urls(history_report(sample_count=1)), [])
        content = texts(card.stage_document(report).to_dict())
        self.assertIn("干", content)  # the initial in an empty frame

    def test_no_remote_urls_or_local_paths(self):
        for doc in (card.stage_document(stage_report()).to_dict(), card.history_document(history_report()).to_dict(),
                    card.overview_document(overview_report(four_stages())).to_dict()):
            self.assertNotIn("akedata.wiki", dumped(doc))
            self.assertNotIn("file:", dumped(doc))


class WiringTests(unittest.TestCase):

    def test_cards_render_through_the_shell(self):
        render = mock.AsyncMock(side_effect=[b"s", b"h", b"o"])
        load = mock.AsyncMock(return_value=card.UsageArt())
        with mock.patch.object(card, "load_art", load), mock.patch.object(card.ef, "render", render):
            self.assertEqual(asyncio.run(card.draw_usage_stage(stage_report())), (b"s",))
            self.assertEqual(asyncio.run(card.draw_usage_history(history_report())), (b"h",))
            stages = [summary(f"关卡{index}", 300, {"诀": 0.9}) for index in range(6)]
            self.assertEqual(asyncio.run(card.draw_usage_overview(overview_report(stages))), (b"o",))
        self.assertEqual([call.kwargs["width"] for call in render.await_args_list], [1080, 1080, 1600])
        self.assertEqual([call.args[1] for call in load.await_args_list], [56, 56, 44])


if __name__ == "__main__":
    unittest.main()
