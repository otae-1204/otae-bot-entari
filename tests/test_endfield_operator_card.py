"""干员详情卡（Afterglow）：文档内容、形态分组、富文本、素材来源与立绘缺图。"""

from __future__ import annotations

import io
import json
import re
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from PIL import Image

from plugins.endfield.catalog.models import (
    EffectView,
    OperatorView,
    SkillLevelView,
    SkillView,
    TermStyleView,
)
from plugins.endfield.catalog.operator_detail import build_operator_detail, effect_text
from plugins.endfield.rendering import cards, operator
from plugins.endfield.rendering.health import track_render_health

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/endfield_operator_detail_1_6_4.json").read_text(encoding="utf-8")
)
PORTRAIT = "https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites/characterportrait/chr_0032_lizhiyan.png"


def _png(size=(44, 36), box=(8, 6, 34, 32), color=(142, 174, 32, 255)) -> bytes:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste(Image.new("RGBA", (box[2] - box[0], box[3] - box[1]), color), box[:2])
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def jue_view() -> OperatorView:
    data = FIXTURE["jue"]
    detail = build_operator_detail(data)
    effects = data["potentialTalentEffectTable"]
    talent_ids = sorted(effect_id for effect_id in effects if "_talent_" in effect_id)[:2]
    talents = [EffectView(effect_id, f"天赋{index}", effect_text(effects[effect_id]), "天赋")
               for index, effect_id in enumerate(talent_ids, 1)]
    bundle = data["characterPotentialTable"]["potentialUnlockBundle"]
    potentials = [EffectView(item["potentialEffectId"], f"P{item['level']} 潜能{item['level']}",
                             effect_text(effects[item["potentialEffectId"]]), "潜能") for item in bundle]
    return OperatorView(
        "诀", "chr_0032_lizhiyan", "chr_0032_lizhiyan", english_name="Arcane", rarity=6, profession="术师",
        damage_type="自然", weapon_type="施术单元", species="黎博利", tags=["自然附着", "腐蚀"],
        talents=talents, potentials=potentials, portrait_url=PORTRAIT,
        term_styles={"ba.naturalinflict": TermStyleView("自然附着", "#8eae20", "TermIcon/icon_term_ba_naturalinflict")},
        source_version="1.6.4@11775769-12|x", source_name="AKEData", detail=detail,
    )


def text_of(document) -> str:
    """The document as JSON, inline images cut short (base64 may contain any word)."""
    return re.sub(r"(data:[^,\"]+,)[^\"]*", r"\1…", json.dumps(document.to_dict(), ensure_ascii=False))


class OperatorDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.view = jue_view()
        cls.document = operator.operator_document(cls.view, operator.OperatorArt())
        cls.text = text_of(cls.document)


    def test_remote_svg_is_omitted_without_losing_other_skill_icons(self):
        art = operator.prepare_art({"skill1": b'<svg xmlns="http://www.w3.org/2000/svg"/>', "skill2": _png()}, None)
        self.assertEqual(set(art.icons), {"skill2"})

    def test_two_form_skills_with_much_text_take_the_row(self):
        wide = {skill.category: operator.is_wide(skill) for skill in self.view.detail.skills}
        self.assertEqual({"普攻": False, "战技": False, "连携技": True, "终结技": True}, wide)

    def test_fallback_detail_from_other_sources(self):
        skill = SkillView(
            "s", "破晦", category="终结技",
            form_descriptions=[("阵诀·智", "命中后返还技力。"), ("阵诀·意", "施放时牵引敌人。")],
            levels=[SkillLevelView(label, number, {"阵诀·智伤害倍率": f"{number}0%", "阵诀·意伤害倍率": "1%", "失衡值": "10"},
                                   cooldown="10s", cost="80") for label, number in (("Lv7", 7), ("Lv8", 8), ("Lv9", 9), ("M1", 10))],
        )
        view = OperatorView("测试", "t", "t", skills=[skill])
        detail = operator.detail_from_view(view)
        (converted,) = detail.skills
        self.assertEqual(["Lv7", "Lv8", "Lv9", "M1"], detail.level_labels)
        self.assertEqual(["阵诀·智", "阵诀·意"], [form.name for form in converted.forms])
        self.assertEqual([("伤害倍率", 0), ("伤害倍率", 1), ("失衡值", -1)],
                         [(row.name, row.form) for row in converted.metrics])
        self.assertEqual([("所需能量", "80"), ("冷却", "10s")], converted.header_specs)
        text = text_of(operator.operator_document(view, operator.OperatorArt()))
        self.assertIn("M1", text)
        self.assertNotIn("M3", text)
        self.assertIn("ENDFIELD", text)
        self.assertNotIn("AKEDATA", text)


class RichTextTests(unittest.TestCase):
    def test_terms_numbers_and_nested_tags(self):
        styles = {"ba.naturalinflict": TermStyleView("自然附着", "#8eae20", ""),
                  "ba.vup": TermStyleView("ba.vup", operator.BLUE, "")}
        context = operator.RichContext(styles, {"ba.naturalinflict": "data:image/png;base64,AA"})
        spans = operator.rich_spans("施加<#ba.naturalinflict>自然附着</>，<@ba.vup>+<#ba.consume>消耗</>5</>层<#bad>", context)
        dumped = [span if isinstance(span, str) else span.model_dump(by_alias=True, exclude_none=True) for span in spans]
        self.assertEqual("施加", dumped[0])
        self.assertEqual({"text": "自然附着", "icon": "data:image/png;base64,AA", "color": "#8eae20",
                          "fontWeight": 700, "wrap": False}, dumped[1])
        self.assertIn({"text": "5", "color": operator.BLUE, "fontWeight": 700}, dumped)
        self.assertNotIn("<", "".join(item if isinstance(item, str) else item.get("text", "") for item in dumped))

    def test_blocks_keep_lines_bullets_and_clauses(self):
        context = operator.RichContext({}, {})
        node = operator.blocks("第一行。\n<@ba.key>囹圄</>状态：所有行动减缓。\n阵诀·智：\n- 列表一\n- 列表二", context,
                               form=0, strip_form="阵诀·智")
        text = json.dumps(node.model_dump(by_alias=True, exclude_none=True), ensure_ascii=False)
        self.assertEqual(5, len(node.children))
        for shown in ("第一行。", "囹圄状态", "所有行动减缓。", "形态专属效果", "列表一", "列表二"):
            self.assertIn(shown, text)
        self.assertNotIn("- 列表", text)


class DrawOperatorCardTests(unittest.IsolatedAsyncioTestCase):
    async def _draw(self, portrait_ok: bool):
        from otae_bot.infrastructure.http.client import HttpResource

        requested: list[str] = []

        async def fake_fetch(urls, **_kwargs):
            urls = list(urls)
            requested.extend(urls)
            resolved = {url: None if url.endswith("chr_0032_lizhiyan.png") and not portrait_ok
                        else HttpResource(_png(), "image/png", 200, url) for url in urls}
            return resolved, {url: "deadline" for url, item in resolved.items() if item is None}

        render = AsyncMock(return_value=b"png")
        with (track_render_health() as health, patch.object(cards, "fetch_many_resilient", side_effect=fake_fetch),
              patch.object(operator, "render_operator", render)):
            output = await cards.draw_operator_card(jue_view())
        return output, requested, health, render.await_args.args[1]

    async def test_portrait_and_icons_are_fetched_and_inlined(self):
        output, requested, health, art = await self._draw(portrait_ok=True)
        self.assertEqual(b"png", output)
        self.assertIn(PORTRAIT, requested)
        self.assertEqual(1, sum("characterportrait" in url for url in requested))
        self.assertIsNotNone(art.portrait)
        self.assertTrue(art.element.startswith("data:image/png;base64,"))
        self.assertTrue(art.profession.startswith("data:image/png;base64,"))
        self.assertTrue(art.icons)
        self.assertTrue(health.complete)

    async def test_missing_portrait_marks_the_card_incomplete(self):
        _output, requested, health, art = await self._draw(portrait_ok=False)
        self.assertIsNone(art.portrait)
        self.assertNotIn("charremoteicon", " ".join(requested))
        self.assertFalse(health.complete)


if __name__ == "__main__":
    unittest.main()


class ComboFallbackTests(unittest.TestCase):
    def test_other_sources_keep_the_heading_after_the_intro(self):
        from plugins.endfield.catalog.models import OperatorView, SkillView
        from plugins.endfield.catalog.views.operators import (
            _build_fz_skill_form_descriptions,
            _build_skill_form_descriptions,
        )
        from plugins.endfield.rendering.operator import detail_from_view

        conditions = [
            {"name": name, "postDesc": f"{trigger}。共同效果。\n<@ba.key>{name}</>：\n- {effect}。"}
            for name, trigger, effect in (("阵诀·智", "自然附着", "返还"), ("阵诀·意", "法术附着", "牵引"))
        ]
        group = {}
        for i, condition in enumerate(conditions, 1):
            group[f"conditionName{i}"] = condition["name"]
            group[f"conditionPostDesc{i}"] = condition["postDesc"]
        for forms in (
            _build_fz_skill_form_descriptions({"conditions": conditions}, {}),
            _build_skill_form_descriptions(group, [], "连携技"),
        ):
            skill = SkillView("combo", "应龙四式", category="连携技", form_descriptions=forms)
            combo = detail_from_view(OperatorView("诀", "", "", skills=[skill])).skills[0]
            self.assertFalse(combo.description)
            self.assertIn("自然附着", combo.forms[0].description)
            self.assertIn("牵引", combo.forms[1].description)
            for form in combo.forms:
                self.assertLess(form.description.index("共同效果"), form.description.index(form.name))
                self.assertIn("\n- ", form.description)
                node = operator.blocks(form.description, operator.RichContext({}, {}), form=0, strip_form=form.name)
                self.assertIn("形态专属效果", str(node))
