"""/mod、/模组 完整链路与 McModQuery 模块单元测试。"""

from __future__ import annotations

import asyncio
import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from plugins.McModQuery.body_cleaner import clean_mod_body, normalize_pangu
from plugins.McModQuery.catalog import load_alias_index, load_glossary
from plugins.McModQuery.client import query_mods
from plugins.McModQuery.config import McModQuerySettings
from plugins.McModQuery.handlers import parse_mod_args
from plugins.McModQuery.models import ModDetail, ModIntro, ModQueryResult, ModSummary
from plugins.McModQuery.rendering import (
    build_detail_document,
    build_list_document,
    extract_release_versions,
    fmt_versions_compact,
    format_result_text,
    select_biome,
)
from plugins.McModQuery.translator import (
    TranslationCache,
    _tc3_sign,
    protect_terms,
    restore_terms,
    translate_intro,
)
from tests.support.dispatch import run_scenarios

SCENARIOS = r'''
from unittest.mock import AsyncMock, patch
from otae_bot.infrastructure.rendering.afterglow import RenderUnavailable
from plugins.McModQuery.client import ModQueryError
from plugins.McModQuery.models import ModDetail, ModIntro, ModQueryResult, ModSummary

mcmod = plugin('plugins.McModQuery.handlers')

DETAIL_RESULT = ModQueryResult(
    query='机械动力',
    resolved_query='Create',
    detail=ModDetail(
        source='Modrinth',
        project_id='LNytGWDc',
        slug='create',
        title='Create',
        zh_name='机械动力',
        description='Aesthetic Technology that empowers the Player',
        zh_description='美学技术，赋能玩家。',
        intro=ModIntro(lead='以旋转应力为核心的科技模组', source_label='本地模组简述', translated=True),
        downloads=29016937,
        followers=7612,
        updated_date='2026-04-21',
        loaders=('forge', 'neoforge'),
        game_versions=('1.18.2', '1.21.1'),
        categories=('technology',),
        client_side='optional',
        server_side='required',
        license_id='MIT',
        project_url='https://modrinth.com/mod/create',
    ),
    used_mcim_translation=True,
)

LIST_RESULT = ModQueryResult(
    query='机械动力',
    resolved_query='Create',
    items=(
        ModSummary(
            source='Modrinth',
            project_id='LNytGWDc',
            slug='create',
            title='Create',
            zh_name='机械动力',
            description='Aesthetic Technology',
            zh_description='美学技术，赋能玩家。',
            downloads=29016937,
            loaders=('forge', 'neoforge'),
            game_versions=('1.18.2', '1.21.1'),
            project_url='https://modrinth.com/mod/create',
        ),
        ModSummary(
            source='Modrinth',
            project_id='ZzjhlDgM',
            slug='create-steam-n-rails',
            title="Create: Steam 'n' Rails",
            zh_name='机械动力：蒸汽与铁轨',
            description='Rail network',
            zh_description='为 Create 的铁路网络增添深度',
            downloads=13853552,
            loaders=('fabric', 'forge'),
            game_versions=('1.18.2', '1.20.1'),
            project_url='https://modrinth.com/mod/create-steam-n-rails',
        ),
    ),
    used_mcim_translation=True,
)

PNG_STUB = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32


async def main():
    # 1. /资料 已下线，不触发回复
    assert await say('/资料 铁锭') == []

    # 2. 缺参返回用法提示（带 <模组名> 且经 Text 转义为 &lt;模组名&gt;，不被 Satori XML 吞掉）
    usage = await say('/mod')
    assert usage == ['用法：/mod &lt;模组名&gt; [数量（1–10）]'], usage

    # 3. 正常出图（/mod 和 /模组 均可）
    with patch.object(mcmod, 'query_mods', AsyncMock(return_value=DETAIL_RESULT)) as qm, \
         patch.object(mcmod, 'render_mod_query_card', AsyncMock(return_value=PNG_STUB)):
        for text in ('/mod 机械动力', '/模组 机械动力'):
            sent = await say(text)
            assert len(sent) == 1 and '<img ' in sent[0], (text, sent)
            assert qm.await_args.args == ('机械动力',)
            assert qm.await_args.kwargs['explicit_count'] is None

        # 带空格且末尾是数字的已知别名（Applied Energistics 2）不误拆数量
        sent = await say('/mod Applied Energistics 2')
        assert len(sent) == 1 and '<img ' in sent[0]
        assert qm.await_args.args == ('Applied Energistics 2',)
        assert qm.await_args.kwargs['explicit_count'] is None

    # 4. 指定数量范围钳制 1..10 且支持带空格的搜索词
    with patch.object(mcmod, 'query_mods', AsyncMock(return_value=LIST_RESULT)) as qm, \
         patch.object(mcmod, 'render_mod_query_card', AsyncMock(return_value=PNG_STUB)):
        for suffix, expected in ((' -5', 1), (' 0', 1), (' 2', 2), (' 10', 10), (' 99', 10)):
            sent = await say('/模组 Create Steam' + suffix)
            assert len(sent) == 1 and '<img ' in sent[0]
            assert qm.await_args.args == ('Create Steam',)
            assert qm.await_args.kwargs['explicit_count'] == expected

    # 5. 出图服务不可用时降级为纯文本摘要
    with patch.object(mcmod, 'query_mods', AsyncMock(return_value=DETAIL_RESULT)), \
         patch.object(mcmod, 'render_mod_query_card', AsyncMock(side_effect=RenderUnavailable('down'))):
        sent = await say('/mod 机械动力')
        assert len(sent) == 1 and '机械动力（Create）' in sent[0] and 'https://modrinth.com/mod/create' in sent[0], sent

    # 6. 无结果 / 超时 / 服务异常分别提示
    with patch.object(mcmod, 'query_mods', AsyncMock(return_value=ModQueryResult(query='不存在'))):
        assert await say('/mod 不存在') == ['未找到相关模组，建议换用英文原名或常见简称重试。']
    with patch.object(mcmod, 'query_mods', AsyncMock(side_effect=ModQueryError('timeout', timeout=True))):
        assert await say('/mod x') == ['模组查询请求超时，请稍后再试。']
    with patch.object(mcmod, 'query_mods', AsyncMock(side_effect=ModQueryError('err', timeout=False))):
        assert await say('/mod x') == ['模组查询服务暂时不可用，请稍后重试。']

    print('ALL-OK')

run(main())
'''


class McModDispatchTests(unittest.TestCase):
    def test_commands_through_the_real_event_path(self):
        result = run_scenarios(SCENARIOS)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output[-6000:])
        self.assertIn("ALL-OK", result.stdout)


class McModUnitTests(unittest.TestCase):
    def test_parse_mod_args(self):
        self.assertEqual(parse_mod_args("  "), ("", None))
        self.assertEqual(parse_mod_args("机械动力"), ("机械动力", None))
        self.assertEqual(parse_mod_args("机械动力 5"), ("机械动力", 5))
        self.assertEqual(parse_mod_args("Create Steam Rails 20"), ("Create Steam Rails", 10))
        self.assertEqual(parse_mod_args("Create Steam Rails 0"), ("Create Steam Rails", 1))
        self.assertEqual(
            parse_mod_args("Applied Energistics 2", is_exact_name=lambda s: s == "Applied Energistics 2"),
            ("Applied Energistics 2", None),
        )

    def test_alias_index_and_external_csv_and_cfpa_tsv(self):
        idx = load_alias_index()
        self.assertEqual(idx.exact_match("机械动力").modrinth_slug, "create")
        self.assertEqual(idx.exact_match("AE2").modrinth_slug, "ae2")
        self.assertEqual(idx.exact_match("暮色森林").curseforge_id, 227639)

        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "extra.csv"
            csv_path.write_text(
                "zh_name,en_name,aliases,modrinth_slug,curseforge_id,zh_intro\n"
                "测试模组,Test Mod,tm|测模,test-mod,12345,这是一段测试简述\n",
                encoding="utf-8",
            )
            idx2 = load_alias_index((str(csv_path),))
            hit = idx2.exact_match("测模")
            self.assertIsNotNone(hit)
            self.assertEqual(hit.modrinth_slug, "test-mod")
            self.assertEqual(hit.zh_intro, "这是一段测试简述")

            tsv_path = Path(td) / "cfpa.tsv"
            tsv_path.write_text(
                "Term\tTranslation\tRemark\n"
                "Quantum Entangloporter\t量子纠缠传送机\tMekanism\n"
                "End\t末地\tToo short\n",
                encoding="utf-8",
            )
            gloss = load_glossary((str(tsv_path),))
            self.assertEqual(gloss.terms.get("Quantum Entangloporter"), "量子纠缠传送机")
            self.assertNotIn("End", gloss.terms)

    def test_body_cleaner_strips_ads_iframes_and_patrons(self):
        raw = """
        <h3>Need a server host? Grab Bloom Host!</h3>
        [![bloom](https://bloom.host/ad.gif)](https://bloom.host)
        <iframe src="https://youtube.com/embed/123"></iframe>

        **Create: Steam & Rails**

        All aboard a mod dedicated to expanding the possibilities of Create's railway system into Minecraft.

        **Tracks**
        - Decorate your builds with eight new rail types compatible with existing rails.

        **Semaphores**
        - Make your train yards pop with new Semaphore blocks for signaling.

        ## Our Patrons
        Alice · Bob · Carol · Dave · Eve · Frank
        """
        intro = clean_mod_body(raw, mod_title="Create: Steam & Rails")
        self.assertIn("expanding the possibilities", intro.lead)
        self.assertNotIn("Bloom", intro.lead)
        self.assertEqual(len(intro.bullets), 2)
        self.assertEqual(intro.bullets[0][0], "Tracks")
        self.assertEqual(intro.bullets[1][0], "Semaphores")
        self.assertEqual(normalize_pangu("为Create添加8种轨道"), "为 Create 添加 8 种轨道")

    def test_glossary_protection_and_content_hash_cache(self):
        gloss = load_glossary()
        protected, tok_map = protect_terms(
            ["Create adds Shaped Recipe blocks for Fabric in Cherry Grove."],
            gloss,
            extra_protect=("Create",),
        )
        self.assertNotIn("Shaped Recipe", protected[0])
        self.assertNotIn("Cherry Grove", protected[0])
        self.assertNotIn("Fabric", protected[0])

        # 模拟机翻返回：占位符被保留且夹杂不规范译词
        fake_mt = [protected[0].replace("adds", "添加了").replace("blocks for", "方块，适用于") + " 生物群落"]
        restored = restore_terms(fake_mt, tok_map, gloss)
        self.assertIn("Create", restored[0])
        self.assertIn("有序配方", restored[0])
        self.assertIn("Fabric", restored[0])
        self.assertIn("樱花树林", restored[0])
        self.assertIn("生物群系", restored[0])
        self.assertNotIn("生物群落", restored[0])

        # 测试内容哈希缓存：未改正文命中、改了正文自动刷新、超限按 LRU 淘汰
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cache.sqlite3"
            settings = McModQuerySettings(
                translate_provider="tencent",
                tencent_secret_id="sid",
                tencent_secret_key="skey",
                translate_cache_path=str(db),
                translate_cache_max_entries=100,
            )
            intro_v1 = ModIntro(lead="All aboard expanding Create railway system.", bullets=(("Tracks", "Eight new rail types."),))
            intro_v2 = ModIntro(lead="Updated description with twelve new rail types.", bullets=(("Tracks", "Twelve new rail types."),))

            mock_mt = AsyncMock(side_effect=[["翻译版本一", "轨道", "八种新轨道"], ["翻译版本二", "轨道", "十二种新轨道"]])
            with patch("plugins.McModQuery.translator._translate_tencent", mock_mt):
                out1 = asyncio.run(translate_intro(intro_v1, source="Modrinth", project_id="p1", mod_title="Create", settings=settings))
                out1_again = asyncio.run(translate_intro(intro_v1, source="Modrinth", project_id="p1", mod_title="Create", settings=settings))
                out2 = asyncio.run(translate_intro(intro_v2, source="Modrinth", project_id="p1", mod_title="Create", settings=settings))

            self.assertTrue(out1.translated)
            self.assertEqual(out1.lead, out1_again.lead)
            self.assertEqual(out2.lead, "翻译版本二")
            self.assertEqual(mock_mt.await_count, 2)  # v1 第二次命中缓存，v2 改了正文自动重翻

        # TC3 签名格式校验
        headers = _tc3_sign("sid", "skey", '{"Source":"en"}', timestamp=1700000000)
        self.assertTrue(headers["Authorization"].startswith("TC3-HMAC-SHA256 Credential=sid/"))
        self.assertEqual(headers["X-TC-Action"], "TextTranslateBatch")

    def test_query_mods_curseforge_exclusive_and_list_card(self):
        cf_payload = {
            "id": 227639,
            "slug": "the-twilight-forest",
            "name": "The Twilight Forest",
            "summary": "A realm of twilight and bosses.",
            "downloadCount": 85000000,
            "dateModified": "2026-03-10T00:00:00Z",
            "latestFilesIndexes": [{"gameVersion": "1.21.1", "modLoader": 6}],
            "categories": [{"slug": "adventure"}],
            "logo": {"thumbnailUrl": "https://mediafilez.forgecdn.net/avatars/1.png"},
            "screenshots": [{"url": "https://mediafilez.forgecdn.net/attachments/1.png"}],
            "links": {"websiteUrl": "https://www.curseforge.com/minecraft/mc-mods/the-twilight-forest"},
        }
        with patch("plugins.McModQuery.client.fetch_mcim_curseforge_mod", AsyncMock(return_value=cf_payload)), \
             patch("plugins.McModQuery.client.fetch_mcim_translation_curseforge", AsyncMock(return_value="暮色与 Boss 的维度。")):
            res = asyncio.run(query_mods("暮色森林", settings=McModQuerySettings()))
            self.assertIsNotNone(res.detail)
            self.assertEqual(res.detail.source, "CurseForge")
            self.assertEqual(res.detail.zh_name, "暮色森林")
            self.assertEqual(res.detail.zh_description, "暮色与 Boss 的维度。")
            self.assertIn("永暮森林", res.detail.intro.lead)

    def test_document_builders_and_text_fallback(self):
        self.assertEqual(
            extract_release_versions(("1.18.2", "1.20.1", "24w14a", "1.19.2", "1.21.1-rc1")),
            ["1.20.1", "1.19.2", "1.18.2"],
        )
        self.assertEqual(
            fmt_versions_compact(("1.18.2", "1.19.2", "1.20.1", "1.20.4", "1.21.1"), max_show=4),
            ["1.21.1", "1.20.4", "1.20.1", "等 5 版"],
        )
        self.assertEqual(select_biome(datetime.datetime(2026, 6, 1, 8, 0)), "cherry_morning")
        self.assertEqual(select_biome(datetime.datetime(2026, 6, 1, 14, 0)), "plains_afternoon")
        self.assertEqual(select_biome(datetime.datetime(2026, 6, 1, 18, 0)), "lush_dusk")
        self.assertEqual(select_biome(datetime.datetime(2026, 6, 1, 22, 0)), "aurora_night")

        detail = ModDetail(
            source="Modrinth",
            project_id="LNytGWDc",
            slug="create",
            title="Create",
            zh_name="机械动力",
            description="Aesthetic Technology",
            zh_description="美学技术，赋能玩家。",
            intro=ModIntro(lead="旋转应力科技模组", bullets=(("铁路", "蒸汽列车"),), source_label="本地模组简述", translated=True),
            downloads=29016937,
            followers=7612,
            updated_date="2026-04-21",
            loaders=("forge", "neoforge"),
            game_versions=("1.18.2", "1.21.1"),
            categories=("technology",),
            client_side="optional",
            server_side="required",
            license_id="LicenseRef-Create-Mod-License",
            project_url="https://modrinth.com/mod/create",
        )
        doc_d = build_detail_document(
            detail,
            icon_uri_str="data:image/png;base64,AA==",
            backdrop_uri="data:image/jpeg;base64,AA==",
            gallery_thumb_uris=["data:image/jpeg;base64,AA=="],
            biome_key="plains_afternoon",
        )
        self.assertIsNotNone(doc_d.to_dict())

        list_res = ModQueryResult(
            query="机械动力",
            resolved_query="Create",
            items=(
                ModSummary(
                    source="Modrinth",
                    project_id="LNytGWDc",
                    slug="create",
                    title="Create",
                    zh_name="机械动力",
                    description="Aesthetic Technology",
                    zh_description="美学技术，赋能玩家。",
                    downloads=29016937,
                    loaders=("forge", "neoforge"),
                    game_versions=("1.18.2", "1.21.1"),
                    project_url="https://modrinth.com/mod/create",
                ),
            ),
            used_mcim_translation=True,
        )
        doc_l = build_list_document(list_res, icons={}, biome_key="aurora_night")
        self.assertIsNotNone(doc_l.to_dict())
        txt = format_result_text(list_res)
        self.assertIn("机械动力（Create）", txt)
        self.assertIn("https://modrinth.com/mod/create", txt)


if __name__ == "__main__":
    unittest.main()
