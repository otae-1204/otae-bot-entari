"""Render the Endfield 影拓丰碑 cards (/ef 影拓 总览 / 单关详情 / 历史) offline from synthetic payloads.

Usage: .venv/bin/python scripts/render/render_endfield_monument_preview.py [--cases mockup-overview ...]

Outputs PNGs (``<case>.png`` or ``<case>-<page>.png``) and ``validation.json`` (sizes, request bytes, render time)
under output/monument-card. Needs the render-server (otae.render.url, see docs/operations/render_server.md). No
credentials, no network, no database: plugins/endfield is loaded as a stand-alone package (its __init__ would open
the account store), and every payload goes through the real ``parse_monument`` → ``rendering.monument`` path.

The "mockup-*" cases are the approved designs' payload (style_audit render_c_monument_real.py and
render_c_monument_subviews.py: same themes, stages, times, teams and AKEData 1.6.4 art); "real-categories" mixes
every state the API can produce (each potential, the four empty-cell reasons, a short team, plated / plain / no
medal); the others are edge cases. Art is the style_audit AKEData folder when it exists, else every image is
missing. Dates are formatted in Asia/Shanghai, like production.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import sys
import time
import types
from pathlib import Path
from time import perf_counter
from typing import Any

os.environ["TZ"] = "Asia/Shanghai"
time.tzset()

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_monument_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
draw = importlib.import_module(f"{PACKAGE}.account.challenge.draw")
card = importlib.import_module(f"{PACKAGE}.rendering.monument")
common = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")

from otae_bot.infrastructure.rendering.afterglow import close_render_client  # noqa: E402

AK = Path("/home/otae/style_audit/akedata")
ICONS = AK / "b_real/icons"
MON = AK / "monument_real"
ART = {
    "asset://poster/h08": MON / "deco_highdifficulty_challenge_poster_v1d6.png",
    "asset://medal/h08": AK / "medals_real/icons/achv_bat_hard_8_lv02.png",
    "asset://medal/h08_plated": MON / "achv_bat_hard_8_lv02_plating.png",
    "asset://medal/h07": MON / "achv_bat_hard_7_lv02.png",
    "asset://medal/h07_plated": MON / "achv_bat_hard_7_lv02_plating.png",
    "asset://enemy/bigents": MON / "eny_0127_bigents.png",
    "asset://enemy/babyents": MON / "eny_0128_babyents.png",
    "asset://enemy/rodin": AK / "stages_real/icons/eny_0051_rodin.png",
}
IDENTITY = draw.ChallengeIdentity(nickname="夜岚", uid="****1024", server_name="国服", updated_at="2026-11-21 10:20")

TEAMS = [
    [("chr_0032_lizhiyan", 5), ("chr_0036_jsspsi", 2), ("chr_0035_liino", 1), ("chr_0016_laevat", 0)],
    [("chr_0032_lizhiyan", 5), ("chr_0035_liino", 1), ("chr_0034_typhoea", 3), ("chr_0027_tangtang", 2)],
    [("chr_0032_lizhiyan", 5), ("chr_0036_jsspsi", 2), ("chr_0004_pelica", 5), ("chr_0013_aglina", 1)],
    [("chr_0032_lizhiyan", 5), ("chr_0034_typhoea", 3), ("chr_0037_minghe", 0), ("chr_0029_pograni", 4)],
]
STAGES = [
    ("虫傀呼应", 85, 65, 180, True, TEAMS[0], TEAMS[0]),
    ("怨怒延展", 85, 102, 221, True, TEAMS[1], TEAMS[1]),
    ("相引之骸", 90, 139, 0, False, TEAMS[2], None),
    ("受缚之影", 90, 176, 0, False, TEAMS[3], None),
]
DESC = "向天际延展根须吧，向大地扩散怒火吧……就让被弃置许多年的怨恨在每一个传说中回荡。"
FEATURE_NORMAL = (
    " - 战斗开始后，干员技力上限提升至400。\n"
    " - 每隔一段时间，幽林之怒会进入蓄力状态，并获得大量<@ba.key>层叠护盾</>，蓄力完成后会释放终极技能，对所有干员造成大量伤害。"
    "击破全部的<@ba.key>层叠护盾</>可以打断蓄力状态。\n"
    " - 幽林之怒进入蓄力状态时，召唤4只徘徊树傀。徘徊树傀的<@ba.key>层叠护盾</>被击破后会立刻消失并为干员恢复200技力。\n"
    " - 幽林之怒被<@ba.key>层叠护盾</>保护时，<@ba.key>干员不再自然恢复技力，重击、处决攻击不再恢复技力</>。\n\n"
    "<@ba.info> - 敌人所有属性抗性被调整至相同。</>"
)
FEATURE_HARD = (
    " - 战斗开始后，干员技力上限提升至400。\n"
    " - 每隔一段时间，幽林之怒会进入蓄力状态，并获得大量<@ba.key>层叠护盾</>，蓄力完成后会释放终极技能，对所有干员造成大量伤害。"
    "击破全部的<@ba.key>层叠护盾</>可以打断蓄力状态。\n"
    " - 幽林之怒进入蓄力状态时，召唤4只徘徊树傀。徘徊树傀的<@ba.key>层叠护盾</>被击破后会立刻消失并为干员恢复200技力。\n"
    " - 幽林之怒被<@ba.key>层叠护盾</>保护时，<@ba.key>干员不再自然恢复技力，重击、处决攻击不再恢复技力</>。"
    "幽林之怒获得的<@ba.key>层叠护盾</>层数会逐渐提升。\n\n"
    "<@ba.info> - 禁止使用战术物品和消耗品。</>\n"
    "<@ba.info> - 敌人所有属性抗性被调整至相同。</>"
)
ENEMIES = [
    {"name": "幽林之怒", "level": 90, "imageUrl": "asset://enemy/bigents",
     "ability": "幽林之怒会在地面留下藤蔓，干员踏入其中会持续受到伤害并减速。蓄力期间召唤徘徊树傀协助战斗。",
     "desc": "由雪祀制造的巨型战争傀儡。"},
    {"name": "徘徊树傀", "level": 90, "imageUrl": "asset://enemy/babyents",
     "ability": "徘徊树傀不处于护盾覆盖状态时，会束缚干员吸取能量以恢复层叠护盾。",
     "desc": "由雪祀制造的小型战争傀儡。"},
]


def _chars(team, *, level: int = 90):
    return [{"charId": cid, "avatarUrl": f"asset://char/{cid}", "level": level, "potentialLevel": pot,
             "rarity": {"value": "6"}, "property": {"value": "physical"}} for cid, pot in team]


def _record(team, ts: int, seconds: int) -> dict:
    return {"chars": _chars(team), "ts": str(ts), "passTs": str(seconds)}


def _dummy(total: int, normal: int, hard: int) -> list[dict]:
    return [{"normalDungeon": {"id": f"n{i}", "name": f"关{i}", "isPass": i < normal, "recommendLevel": 80},
             "hardDungeon": {"id": f"h{i}", "name": f"关{i}·苦难", "isPass": i < hard, "recommendLevel": 90}}
            for i in range(total)]


def design_raw() -> dict:
    """The designs' payload: render_c_monument_real.build_raw_payload_and_assets plus the enrichment of
    render_c_monument_subviews.build_rich_payload_and_assets (stage 2 text and enemies, 幽影刻形's records)."""
    stages = []
    for idx, (name, level, n_sec, h_sec, h_pass, n_team, h_team) in enumerate(STAGES):
        normal = {"id": f"indie_hard03{idx}", "name": name, "isPass": True, "recommendLevel": level,
                  "desc": "在限定时间内击败全部敌人。", "feature": "敌方单位周期性获得护盾。",
                  "bestRecord": _record(n_team, 1792000000 + idx * 86400, n_sec), "enemies": []}
        hard = {"id": f"indie_hard03{idx}_s", "name": f"{name}·苦难", "isPass": h_pass, "recommendLevel": 90,
                "desc": "苦难难度。", "feature": "敌方攻击力提升。", "enemies": []}
        if h_pass and h_team:
            hard["bestRecord"] = _record(h_team, 1793000000 + idx * 86400, h_sec)
        stages.append({"normalDungeon": normal, "hardDungeon": hard})
    stages[1]["normalDungeon"].update(desc=DESC, feature=FEATURE_NORMAL, enemies=ENEMIES)
    stages[1]["hardDungeon"].update(desc=DESC, feature=FEATURE_HARD, enemies=ENEMIES)
    past = []
    for idx, (name, n_sec, h_sec, n_team, h_team) in enumerate([
        ("雾林潜影", 72, 168, TEAMS[0], TEAMS[0]), ("裂隙回声", 95, 198, TEAMS[1], TEAMS[1]),
        ("寒锋试炼", 118, 234, TEAMS[2], TEAMS[2]), ("寂灭之冠", 146, 289, TEAMS[3], TEAMS[0]),
    ]):
        past.append({
            "normalDungeon": {"id": f"indie_hard02{idx}", "name": name, "isPass": True, "recommendLevel": 85,
                              "bestRecord": _record(n_team, 1788200000 + idx * 86400, n_sec)},
            "hardDungeon": {"id": f"indie_hard02{idx}_s", "name": f"{name}·苦难", "isPass": True,
                            "recommendLevel": 90, "bestRecord": _record(h_team, 1789000000 + idx * 86400, h_sec)},
        })
    return {"indieHardGroups": [
        {"id": "indie_group_h08", "name": "深林呓语", "activityName": "常驻挑战", "pic": "asset://poster/h08",
         "isInActivity": True, "activityStartTs": "1791993600", "activityEndTs": "1795622400",
         "achieve": {"level": 2, "isPlated": False, "achievementData": {
             "id": "achv_bat_hard_8", "name": "“深林呓语”", "initIcon": "asset://medal/h08",
             "platedIcon": "asset://medal/h08"}},
         "dungeonGroups": stages},
        {"id": "indie_group_h07", "name": "幽影刻形", "isInActivity": False, "activityStartTs": "1788000000",
         "activityEndTs": "1791000000",
         "achieve": {"level": 2, "isPlated": True, "achievementData": {
             "id": "achv_bat_hard_7", "name": "“幽影刻形”", "initIcon": "asset://medal/h07",
             "platedIcon": "asset://medal/h07_plated"}},
         "dungeonGroups": past},
        {"id": "indie_group_h06", "name": "山中见犼", "isInActivity": False, "activityStartTs": "1784000000",
         "activityEndTs": "1787000000", "dungeonGroups": _dummy(4, 4, 3)},
        {"id": "indie_group_h05", "name": "死寂争鸣", "isInActivity": False, "activityStartTs": "1780000000",
         "activityEndTs": "1783000000", "dungeonGroups": _dummy(6, 6, 6)},
    ]}


def art_for(raw: dict, *, missing: bool = False):
    """Every image the payload names, read from the AKEData folder (``missing``: none of them)."""
    contents: dict[str, bytes] = {}
    if missing:
        return common.ChallengeArt(contents)
    for url, path in ART.items():
        if path.is_file():
            contents[url] = path.read_bytes()
    for path in ICONS.glob("char_chr_*.png"):
        contents[f"asset://char/{path.stem[5:]}"] = path.read_bytes()
    return common.ChallengeArt(contents)


# --- cases --------------------------------------------------------------------------------------------------------


def _stage(name: str, normal: dict, hard: dict) -> dict:
    return {"normalDungeon": {"id": f"{name}-n", "name": name, "recommendLevel": 85, **normal},
            "hardDungeon": {"id": f"{name}-h", "name": f"{name}·苦难", "recommendLevel": 90, **hard}}


def real_categories_raw() -> dict:
    """Every state a stage tier can come back in, every potential, a short team, medal plain / plated / none."""
    pots = [("chr_0032_lizhiyan", 0), ("chr_0036_jsspsi", 1), ("chr_0035_liino", 2), ("chr_0016_laevat", 3)]
    pots2 = [("chr_0034_typhoea", 4), ("chr_0027_tangtang", 5), ("chr_0004_pelica", 5), ("chr_0013_aglina", 0)]
    stages = [
        _stage("潜能全档", {"isPass": True, "bestRecord": _record(pots, 1792000000, 75)},
               {"isPass": True, "bestRecord": _record(pots2, 1793000000, 201)}),
        _stage("缺员配队", {"isPass": True, "bestRecord": _record(TEAMS[1][:2], 1792100000, 133)},
               {"isPass": True, "bestRecord": {"chars": [], "ts": "1793100000", "passTs": "240"}}),
        _stage("用时未返回", {"isPass": True, "bestRecord": {"chars": _chars(TEAMS[2]), "ts": "1792200000"}},
               {"isPass": True}),
        _stage("尚未挑战", {"isPass": False}, {"isPass": False}),
    ]
    raw = design_raw()
    raw["indieHardGroups"][0]["dungeonGroups"] = stages
    raw["indieHardGroups"][0]["achieve"]["isPlated"] = True
    raw["indieHardGroups"][0]["achieve"]["achievementData"]["platedIcon"] = "asset://medal/h08_plated"
    return raw


def many_raw() -> dict:
    """Eight themes (h01–h08, as on the live server): two rows of history cards, four history pages."""
    raw = design_raw()
    names = ["荒原初响", "铁幕余烬", "寂静回廊", "残光之冠"]
    for offset, name in enumerate(names):
        start = 1764000000 + offset * 4000000
        raw["indieHardGroups"].append({
            "id": f"indie_group_h0{4 - offset}", "name": name, "isInActivity": False,
            "activityStartTs": str(start), "activityEndTs": str(start + 3000000),
            "achieve": {"level": 1, "isPlated": offset % 2 == 0, "achievementData": {
                "id": f"achv_bat_hard_{4 - offset}", "name": name, "initIcon": "asset://medal/h07",
                "platedIcon": "asset://medal/h07_plated"}},
            "dungeonGroups": [
                _stage(f"{name}{index + 1}", {"isPass": True, "bestRecord": _record(TEAMS[index % 4],
                                                                                    start + index * 86400,
                                                                                    80 + index * 17)},
                       {"isPass": index < 2 + offset % 3,
                        **({"bestRecord": _record(TEAMS[(index + 1) % 4], start + 400000 + index * 86400,
                                                  190 + index * 23)} if index < 2 + offset % 3 else {})})
                for index in range(4)],
        })
    return raw


def long_raw() -> dict:
    raw = design_raw()
    group = raw["indieHardGroups"][0]
    group["name"] = "深林呓语与漫长的回声之歌"
    group["activityName"] = "常驻挑战 · 第八期特别活动"
    first = group["dungeonGroups"][0]
    first["normalDungeon"]["name"] = "虫傀呼应于荒废之城的最深处"
    first["hardDungeon"]["name"] = "虫傀呼应于荒废之城的最深处·苦难"
    second = group["dungeonGroups"][1]
    many = [dict(ENEMIES[0], name="幽林之怒·极其漫长的敌人名称示例"), ENEMIES[1],
            {"name": "白垩界卫", "level": 90, "imageUrl": "asset://enemy/rodin",
             "ability": "白垩界卫会周期性展开护盾，护盾存在期间受到的伤害大幅降低，击破护盾后陷入短暂的失衡状态。"}]
    second["hardDungeon"]["enemies"] = many
    second["normalDungeon"]["enemies"] = many
    return raw


def six_stage_raw() -> dict:
    """A six-stage current theme: the right column outgrows the rail, which stretches (the design's flex)."""
    raw = design_raw()
    group = raw["indieHardGroups"][0]
    extra = [
        _stage("林间回响", {"isPass": True, "bestRecord": _record(TEAMS[0], 1792500000, 151)}, {"isPass": False}),
        _stage("最终之碑", {"isPass": False}, {"isPass": False}),
    ]
    group["dungeonGroups"] = group["dungeonGroups"] + extra
    return raw


def fresh_raw() -> dict:
    """The current theme has no record yet (older ones do): the overview still draws it, every tier 未通关."""
    raw = design_raw()
    group = raw["indieHardGroups"][0]
    for pair in group["dungeonGroups"]:
        for key in ("normalDungeon", "hardDungeon"):
            pair[key]["isPass"] = False
            pair[key].pop("bestRecord", None)
    group.pop("achieve")
    return raw


def all_cleared_raw() -> dict:
    raw = design_raw()
    group = raw["indieHardGroups"][0]
    for idx, pair in enumerate(group["dungeonGroups"]):
        pair["hardDungeon"]["isPass"] = True
        pair["hardDungeon"]["bestRecord"] = _record(TEAMS[idx], 1793000000 + idx * 86400, 180 + idx * 40)
    group["achieve"]["isPlated"] = True
    group["achieve"]["achievementData"]["platedIcon"] = "asset://medal/h08_plated"
    return raw


MENTION = draw.ChallengeIdentity(nickname="群友小林", uid="****7731", server_name="国服", updated_at="2026-11-21 10:20")
PRIVATE = draw.ChallengeIdentity(nickname="夜岚", uid="1120917341024", server_name="国服",
                                 updated_at="2026-11-21 10:20")

#: name → (description, payload, view, options)
# --- ladder themes (1.7 暴君武装) -------------------------------------------------------------------------------
# Structure as the Skland indie-hard endpoint returns it (2026-12-03); rules are AKEData 1.7.2's 三位一体 tiers
# (each tier adds one), records made up. Poster, medal and boss art are the public images that response named,
# downloaded once into output/monument-card/remote (``--offline``: missing).

LADDER_ART = {
    "asset://poster/h09": "https://bbs.hycdn.cn/image/2026/12/02/c0ae1e7c5e59d9f548bc5a14b75903ad.png",
    "asset://medal/h09": "https://bbs.hycdn.cn/image/2026/11/19/b03bdb6d34916b545b2b050ad0d1f7e4.png",
    "asset://enemy/trinit": "https://bbs.hycdn.cn/image/2026/01/19/37af21edb9a74501334cae3a05d17c10.png",
}
LADDER_RULES = [
    "- 便携工具新增功能：使用便捷工具键后，在主控干员位置创造一棵<@ba.key>源石树苗</>，干员处于"
    "<@ba.key>源石树苗</>保护范围内时免疫所有伤害。\n - 锚点冲击波无法被闪避。",
    "- 三位一体每次进入失衡状态时，移除自身全部<@ba.key>法术附着</>和<@ba.phy>破防</>并永久提高一定攻击力。",
    "- <@ba.key>搜查形态</>中，三位一体会召唤更强大的天使。",
    "- 三位一体每次重组时永久提高自身最大生命值与失衡值上限。",
    "- 任意干员施放战技、连携技累计<@ba.key>3</>次后，三位一体会向主控干员施放<@ba.key>1</>颗陨石。",
    "- <@ba.key>诡计形态</>中，三位一体的技能大幅强化。",
    "- 三位一体累计施放<@ba.key>3</>颗陨石后，会施放终极技能对主控干员造成巨额伤害，该伤害无法被闪避。",
    "- <@ba.key>无法进行极限闪避</>。",
]
LADDER_NOTES = "\n\n <@ba.info>- 禁止使用战术物品和消耗品。</>\n <@ba.info>- 敌人所有属性抗性被调整至相同。</>"
LADDER_RECOMMEND = [60, 60, 60, 75, 75, 90, 90, 90]
LADDER_ENEMY = [60, 65, 70, 75, 80, 90, 95, 100]
ROMAN = "ⅠⅡⅢⅣⅤⅥⅦⅧ"
ABILITY = "拥有三种形态。突袭形态：持续发动近战攻击；搜查形态：召唤天使协同作战；锚点形态：释放无法闪避的锚点冲击波。"


def _ladder_tier(boss: str, boss_key: str, level: int, passed: bool, seconds: int, team) -> dict:
    tier = {"id": f"indie_hard0{boss_key}_n{level}", "name": f"凶行揭明·{boss}{ROMAN[level - 1]}",
            "isPass": passed, "bestRecord": None, "desc": "",
            "feature": " " + "\n ".join(LADDER_RULES[:level]) + LADDER_NOTES,
            "enemies": [{"id": boss_key, "name": boss, "level": LADDER_ENEMY[level - 1],
                         "imageUrl": "asset://enemy/trinit" if boss == "三位一体" else "", "ability": ABILITY}],
            "recommendLevel": LADDER_RECOMMEND[level - 1], "difficultyLevel": level, "isUnlocked": True}
    if seconds:
        tier["bestRecord"] = _record(team, 1796500000 + level * 3600, seconds)
    return tier


def _ladder_boss(boss: str, key: str, cleared: int, times: dict[int, int], open_ts: int) -> dict:
    return {"normalDungeon": None, "hardDungeon": None, "id": f"indie_group_h{key}", "name": boss,
            "dungeons": [_ladder_tier(boss, key, level, level <= cleared, times.get(level, 0) if level <= cleared
                                      else 0, TEAMS[level % 4]) for level in range(1, 9)],
            "openAtTs": str(open_ts), "keyDifficultyLevels": [3, 5, 8]}


def ladder_raw(*, second_open: bool = True) -> dict:
    """暴君武装 as the current theme (三位一体 all eight tiers, 聂菲斯 four or not open yet) before the design's."""
    opened = int(time.time()) - 86400
    bosses = [_ladder_boss("三位一体", "34", 8, {3: 72, 5: 118, 8: 243}, opened),
              _ladder_boss("聂菲斯", "35", 4 if second_open else 0, {3: 95},
                           opened if second_open else int(time.time()) + 13 * 86400)]
    base = design_raw()
    for group in base["indieHardGroups"]:
        group["isInActivity"] = False
    ladder = {"id": "indie_group_h09", "name": "暴君武装", "activityName": "限时挑战", "pic": "asset://poster/h09",
              "isInActivity": True, "activityStartTs": str(opened), "activityEndTs": str(opened + 42 * 86400),
              "seriesType": "INDIE_HARD_SERIES_TYPE_STAGE_LADDER",
              "achieve": {"level": 0, "isPlated": False, "achievementData": {
                  "id": "achv_bat_hard_9", "name": "“暴君之怒”", "initIcon": "asset://medal/h09",
                  "platedIcon": "asset://medal/h09"}},
              "dungeonGroups": bosses}
    return {"indieHardGroups": [ladder, *base["indieHardGroups"]]}


def ladder_art(contents: dict[str, bytes]) -> None:
    folder = ROOT / "output/monument-card/remote"
    for name, url in LADDER_ART.items():
        cached = folder / url.rsplit("/", 1)[-1]
        if not cached.is_file() and not OFFLINE:
            import httpx

            try:
                response = httpx.get(url, timeout=20, follow_redirects=True)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                print(f"image unavailable {name}: {exc}")
                continue
            folder.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(response.content)
        if cached.is_file():
            contents[name] = cached.read_bytes()


OFFLINE = False
CASES: dict[str, tuple[str, Any, str, dict]] = {}


def _cases() -> dict:
    return {
        "mockup-overview": ("定稿数据 · 总览", design_raw, "overview", {}),
        "mockup-detail": ("定稿数据 · 单关详情（怨怒延展·苦难）", design_raw, "detail", {"stage": 1, "tier": 1}),
        "mockup-history": ("定稿数据 · 历史第 1 / 2 页", design_raw, "history-page", {"page": 1}),
        "real-categories-overview": ("真实分类 · 总览：潜能 0–5、缺员、队伍未返回、用时未返回、没打过、镀层奖章",
                                     real_categories_raw, "overview", {}),
        "real-categories-detail": ("真实分类 · 单关详情：看普通档，苦难档有记录无队伍", real_categories_raw, "detail",
                                   {"stage": 1, "tier": 0}),
        "real-categories-history": ("真实分类 · 历史全部页：本期各种格子状态 + 镀层 / 未镀层 / 无奖章",
                                    real_categories_raw, "history-all", {}),
        "detail-normal": ("单关详情 · 看普通档（苦难档未通关，无独有条目差异时不出图例）", design_raw, "detail",
                          {"stage": 2, "tier": 0}),
        "detail-no-enemies": ("单关详情 · 苦难未通关、无描述无机制无敌人", design_raw, "detail",
                              {"stage": 3, "tier": 1, "strip": True}),
        "many-history": ("八期主题 · 历史全部 4 页（每页 2 个主题，页脚右侧页码）", many_raw, "history-all", {}),
        "many-overview": ("八期主题 · 总览（历届主题两行）", many_raw, "overview", {}),
        "six-stages": ("六关主题 · 总览（右栏比海报栏高，左栏拉伸，进度块居中）", six_stage_raw, "overview", {}),
        "fresh-theme": ("当期没有记录、无奖章 · 总览（旧主题有记录）", fresh_raw, "overview", {}),
        "all-cleared": ("全部通关、奖章已镀层 · 总览", all_cleared_raw, "overview", {}),
        "missing-art": ("素材全缺（海报 / 奖章 / 头像 / 敌人图） · 总览", design_raw, "overview", {"missing": True}),
        "missing-art-detail": ("素材全缺 · 单关详情", design_raw, "detail", {"stage": 1, "tier": 1, "missing": True}),
        "long-names": ("超长主题 / 关卡 / 敌人名 · 总览", long_raw, "overview", {}),
        "long-names-detail": ("超长名字、三个敌人 · 单关详情", long_raw, "detail", {"stage": 1, "tier": 1}),
        "mention": ("@群友查询（打码 UID）· 单关详情", design_raw, "detail",
                    {"stage": 0, "tier": 1, "identity": MENTION}),
        "private-uid": ("私聊（完整 UID）· 历史第 2 / 2 页", design_raw, "history-page",
                        {"page": 2, "identity": PRIVATE}),
        "ladder-overview": ("阶梯主题（暴君武装）· 总览：两个首领都开放", ladder_raw, "overview", {}),
        "ladder-locked": ("阶梯主题 · 总览：第二个首领未开放", lambda: ladder_raw(second_open=False), "overview", {}),
        "ladder-detail-key": ("阶梯主题 · 单关：第 Ⅴ 档（关键档、已通关、本档新增一条）", ladder_raw, "detail",
                              {"stage": 0, "tier": 4}),
        "ladder-detail-open": ("阶梯主题 · 单关：第 Ⅶ 档（未通关）", ladder_raw, "detail", {"stage": 0, "tier": 6}),
        "ladder-detail-first": ("阶梯主题 · 单关：聂菲斯第 Ⅰ 档（无下一档对比、无敌人图）", ladder_raw, "detail",
                                {"stage": 1, "tier": 0}),
        "ladder-history": ("阶梯主题 · 历史第 1 页（阶梯主题 + 旧主题）", ladder_raw, "history-page", {"page": 1}),
    }


def _png_size(content: bytes) -> tuple[int, int]:
    return int.from_bytes(content[16:20], "big"), int.from_bytes(content[20:24], "big")


def build_case(name: str):
    """(description, [(document, width)]) of a case."""
    description, factory, view, options = CASES[name]
    raw = factory()
    if options.get("strip"):
        pair = raw["indieHardGroups"][0]["dungeonGroups"][options["stage"]]
        for key in ("normalDungeon", "hardDungeon"):
            pair[key].update(desc="", feature="", enemies=[])
    payload = draw.parse_monument(raw)
    art = art_for(raw, missing=options.get("missing", False))
    if not options.get("missing"):
        ladder_art(art.contents)
    identity = options.get("identity", IDENTITY)
    if view == "overview":
        return description, [(card.overview_document(identity, payload, payload.current(), art), card.OVERVIEW_WIDTH)]
    if view == "detail":
        group = payload.groups[0]
        if group.is_ladder:
            dungeon = group.ladders[options["stage"]].tiers[options["tier"]]
        else:
            dungeon = group.stages[options["stage"]][options["tier"]]
        return description, [(card.detail_document(identity, group, dungeon, art), card.WIDTH)]
    pages = payload.history_pages()
    if view == "history-page":
        index = options["page"]
        return description, [(card.history_document(identity, pages[index - 1], art, page=index,
                                                    page_count=len(pages)), card.WIDTH)]
    return description, [(card.history_document(identity, groups, art, page=index, page_count=len(pages)),
                          card.WIDTH) for index, groups in enumerate(pages, 1)]


async def render_case(name: str, output: Path) -> dict:
    from afterglow_frame.client import _render_body

    started = perf_counter()
    description, documents = await asyncio.to_thread(build_case, name)
    built = perf_counter() - started
    for stale in [*output.glob(f"{name}.png"), *output.glob(f"{name}-[0-9]*.png")]:
        stale.unlink()
    report: dict = {"title": description, "build_s": round(built, 3), "pages": []}
    for index, (document, width) in enumerate(documents, 1):
        body = _render_body(document, theme=card.ef.theme(), profile=card.ef.profile(width, card.PADDING),
                            width=None, pixel_ratio=None, intent_labels=None, describe_intent=None)
        tick = perf_counter()
        png = await card.ef.render(document, width=width, padding=card.PADDING, label=f"preview {name} {index}")
        elapsed = perf_counter() - tick
        stem = name if len(documents) == 1 else f"{name}-{index}"
        (output / f"{stem}.png").write_bytes(png)
        report["pages"].append({"file": f"{stem}.png", "size": list(_png_size(png)), "requestBytes": len(body),
                                "pngBytes": len(png), "render_s": round(elapsed, 3)})
    return report


async def main() -> None:
    CASES.update(_cases())
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/monument-card")
    parser.add_argument("--cases", nargs="*", choices=list(CASES), default=list(CASES))
    parser.add_argument("--offline", action="store_true", help="do not download the ladder theme's images")
    args = parser.parse_args()
    global OFFLINE
    OFFLINE = args.offline
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reports = {}
    try:
        for name in args.cases:
            reports[name] = await render_case(name, args.output_dir)
            print(f"{name}: " + ", ".join(
                f"{page['size'][0]}x{page['size'][1]} ({page['requestBytes'] / 1024:.0f} KiB, "
                f"{page['render_s']:.2f}s)" for page in reports[name]["pages"]))
    finally:
        await close_render_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
