"""Render the Endfield 战争回响 cards (/ef 回响 总览 / 单关详情 / 历史) and the challenge empty-state receipt offline
from synthetic payloads.

Usage: .venv/bin/python scripts/render/render_endfield_war_preview.py [--cases mockup-overview ...]

Outputs PNGs (``<case>.png`` or ``<case>-<page>.png``) and ``validation.json`` (sizes, request bytes, render time)
under output/war-card. Needs the render-server (otae.render.url, see docs/operations/render_server.md). No
credentials, no network, no database: plugins/endfield is loaded as a stand-alone package (its __init__ would open
the account store), and every payload goes through the real ``parse_war_echoes`` → ``rendering.war_echoes`` path.

The "mockup-*" cases are the approved designs' payload (style_audit render_c_war_real.py for the overview,
render_c_war_subviews.py for the detail and the history: same season, rotations, groups, times, teams, ten honours
and AKEData 1.6.4 art), drawn at the designs' moment (2026-11-21 12:00, the season running); "real-categories"
mixes every state the API can produce; the others are edge cases. Art is the style_audit AKEData folder when it
exists, else every image is missing. Dates are formatted in Asia/Shanghai, like production.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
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
PACKAGE = "endfield_war_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
draw = importlib.import_module(f"{PACKAGE}.account.challenge.draw")
card = importlib.import_module(f"{PACKAGE}.rendering.war_echoes")
common = importlib.import_module(f"{PACKAGE}.rendering.challenge_common")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AK = Path("/home/otae/style_audit/akedata")
ICONS = AK / "b_real/icons"
MON = AK / "monument_real"
ART = {
    "asset://enemy/bigents": MON / "eny_0127_bigents.png",
    "asset://enemy/babyents": MON / "eny_0128_babyents.png",
    "asset://enemy/rodin": AK / "stages_real/icons/eny_0051_rodin.png",
}
IDENTITY = draw.ChallengeIdentity(nickname="夜岚", uid="****1024", server_name="国服", updated_at="2026-11-21 12:00")
#: The designs' moment: 2026-11-21 12:00 (Asia/Shanghai), 错视赛季 running, 错视轮换 III its latest rotation.
DESIGN_NOW = 1795233600

TEAMS = [
    [("chr_0032_lizhiyan", 5), ("chr_0036_jsspsi", 2), ("chr_0035_liino", 1), ("chr_0016_laevat", 0)],
    [("chr_0032_lizhiyan", 5), ("chr_0035_liino", 1), ("chr_0034_typhoea", 3), ("chr_0027_tangtang", 2)],
    [("chr_0032_lizhiyan", 5), ("chr_0036_jsspsi", 2), ("chr_0004_pelica", 5), ("chr_0013_aglina", 1)],
    [("chr_0032_lizhiyan", 5), ("chr_0034_typhoea", 3), ("chr_0037_minghe", 0), ("chr_0029_pograni", 4)],
]
DESC = "在错视回廊的尽头，残响化的巨兽仍在重复着昔日防线崩溃前的最后一次咆哮。"
FEATURES = {
    "normalDungeon": (
        " - 战斗开始后，干员技力上限提升至400。\n"
        " - 敌人每隔一段时间会进入蓄力状态并获得<@ba.key>层叠护盾</>，击破护盾可打断终极技能。\n"
        " - 场内存在干扰力场，周期性降低干员技力恢复效率。\n\n"
        "<@ba.info> - 敌人所有属性抗性被调整至相同。</>"
    ),
    "hardDungeon": (
        " - 战斗开始后，干员技力上限提升至400。\n"
        " - 敌人每隔一段时间会进入蓄力状态并获得<@ba.key>层叠护盾</>，击破护盾可打断终极技能。\n"
        " - 场内存在干扰力场，周期性降低干员技力恢复效率，且护盾层数随波次提升。\n\n"
        "<@ba.info> - 敌人所有属性抗性被调整至相同。</>"
    ),
    "cruelDungeon": (
        " - 战斗开始后，干员技力上限提升至400。\n"
        " - 敌人每隔一段时间会进入蓄力状态并获得<@ba.key>层叠护盾</>，击破护盾可打断终极技能。\n"
        " - 场内存在干扰力场，周期性降低干员技力恢复效率，且护盾层数随波次提升。\n"
        " - 敌人被<@ba.key>层叠护盾</>保护时，<@ba.key>干员不再自然恢复技力，重击与处决不再恢复技力</>。\n\n"
        "<@ba.info> - 禁止使用战术物品和消耗品。</>\n"
        "<@ba.info> - 敌人所有属性抗性被调整至相同。</>"
    ),
}
ENEMIES = [
    {"name": "幽林之怒", "level": 90, "imageUrl": "asset://enemy/bigents",
     "ability": "幽林之怒会在地面留下藤蔓，干员踏入其中会持续受到伤害并减速。蓄力期间召唤徘徊树傀协助战斗。",
     "desc": "由雪祀制造的巨型战争傀儡。"},
    {"name": "徘徊树傀", "level": 90, "imageUrl": "asset://enemy/babyents",
     "ability": "徘徊树傀不处于护盾覆盖状态时，会束缚干员吸取能量以恢复层叠护盾。",
     "desc": "由雪祀制造的小型战争傀儡。"},
]
HONORS_4 = [{"name": "战争简史", "star": 3}, {"name": "野性旧事", "star": 3}, {"name": "死兽鸣吼", "star": 3},
            {"name": "掩埋阵线", "star": 2}]
HONORS_10 = HONORS_4 + [{"name": "白刃穿水", "star": 3}, {"name": "弓弩表象", "star": 3},
                        {"name": "斧柄纪年", "star": 3}, {"name": "铳弹砺石", "star": 3},
                        {"name": "裂地旧创", "star": 3}, {"name": "霜垒残声", "star": 1}]


def _chars(team, *, level: int = 90):
    return [{"charId": cid, "avatarUrl": f"asset://char/{cid}", "level": level, "potentialLevel": pot,
             "rarity": {"value": "6"}, "property": {"value": "physical"}} for cid, pot in team]


def _dungeon(did: str, name: str, level: int, passed: bool, seconds: int, team, ts: int = 1793200000) -> dict:
    """render_c_war_real.make_dungeon."""
    item: dict[str, Any] = {"id": did, "name": name, "isPass": passed, "recommendLevel": level}
    if passed and team:
        item["bestRecord"] = {"chars": _chars(team), "ts": str(ts), "passTs": str(seconds)}
    elif passed:
        item["bestRecord"] = {"chars": [], "ts": str(ts), "passTs": str(seconds)}
    return item


def _group(name: str, star: int, plus: bool, code: str, times: tuple[int, int, int], team, *,
           cruel: bool = True, hard: bool = True) -> dict:
    normal_s, hard_s, cruel_s = times
    return {
        "name": name, "star": star, "plusTask": plus,
        "normalDungeon": _dungeon(code, f"{name}·普通", 60, True, normal_s, team),
        "hardDungeon": _dungeon(f"{code}_s", f"{name}·困难", 75, hard, hard_s if hard else 0, team if hard else None),
        "cruelDungeon": _dungeon(f"{code}_ex", f"{name}·残酷", 90, cruel, cruel_s if cruel else 0,
                                 team if cruel else None),
    }


def design_raw(*, honors=HONORS_10) -> dict:
    """The designs' payload: render_c_war_real.build_war_payload_and_assets plus the enrichment of
    render_c_war_subviews.build_rich_war_payload_and_assets (死兽鸣吼's text and enemies, ten honours)."""
    week3 = [
        _group("死兽鸣吼", 3, True, "bt007", (68, 114, 178), TEAMS[0]),
        _group("战争简史", 3, False, "bt008", (76, 132, 205), TEAMS[1]),
        _group("掩埋阵线", 2, False, "bt009", (89, 158, 0), TEAMS[2], cruel=False),
    ]
    week1 = [
        _group("白刃穿水", 3, True, "bt001", (61, 108, 165), TEAMS[0]),
        _group("野性旧事", 3, True, "bt002", (70, 122, 192), TEAMS[1]),
        _group("弓弩表象", 3, False, "bt003", (82, 141, 214), TEAMS[3]),
    ]
    week2 = [
        _group("斧柄纪年", 3, True, "bt004", (65, 118, 184), TEAMS[0]),
        _group("铳弹砺石", 3, False, "bt005", (79, 136, 210), TEAMS[2]),
        _group("裂地旧创", 3, True, "bt006", (74, 129, 198), TEAMS[3]),
    ]
    for key, feature in FEATURES.items():
        week3[0][key].update(desc=DESC, feature=feature, enemies=copy.deepcopy(ENEMIES))
    return {
        "seasons": [{
            "id": "war_s1", "name": "错视赛季", "isCurrent": True, "startTs": "1790000000", "endTs": "1795622400",
            "stars": 8, "allPlusTasks": False,
            "weeks": [
                {"id": "w1", "name": "错视轮换 I", "startTs": "1790000000", "endTs": "1791200000", "stars": 9,
                 "isCurrent": False, "dungeonGroups": week1},
                {"id": "w2", "name": "错视轮换 II", "startTs": "1791200000", "endTs": "1792400000", "stars": 9,
                 "isCurrent": False, "dungeonGroups": week2},
                {"id": "w3", "name": "错视轮换 III", "startTs": "1792400000", "endTs": "1793600000", "stars": 8,
                 "isCurrent": True, "dungeonGroups": week3},
            ],
        }],
        "achieves": copy.deepcopy(honors),
    }


def art_for(*, missing: bool = False):
    """Every image the payloads name, read from the AKEData folder (``missing``: none of them)."""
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


def real_categories_raw() -> dict:
    """Every state a group can come back in: each potential, plus-task gold stars, 0–3 stars, cleared on each
    tier, cleared without a team or a time, a short team, nothing cleared; a normal-only rotation; honours 0–3."""
    pots = [("chr_0032_lizhiyan", 0), ("chr_0036_jsspsi", 1), ("chr_0035_liino", 2), ("chr_0016_laevat", 3)]
    pots2 = [("chr_0034_typhoea", 4), ("chr_0027_tangtang", 5), ("chr_0004_pelica", 5), ("chr_0013_aglina", 0)]
    raw = design_raw()
    weeks = raw["seasons"][0]["weeks"]
    week3 = [
        _group("潜能全档", 3, True, "rc1", (61, 108, 165), pots),
        _group("困难封顶", 2, False, "rc2", (70, 122, 0), pots2, cruel=False),
        _group("只过普通", 1, False, "rc3", (82, 0, 0), TEAMS[1][:2], cruel=False, hard=False),
    ]
    week3[1]["cruelDungeon"]["isPass"] = False
    week2 = [
        _group("队伍未返回", 3, False, "rc4", (65, 118, 184), None),
        _group("用时未返回", 2, False, "rc5", (79, 136, 0), TEAMS[2], cruel=False),
        _group("尚未挑战", 0, False, "rc6", (0, 0, 0), None, cruel=False, hard=False),
    ]
    week2[1]["hardDungeon"]["bestRecord"].pop("passTs")
    week2[2]["normalDungeon"].update(isPass=False)
    week2[2]["normalDungeon"].pop("bestRecord", None)
    weeks[2]["dungeonGroups"] = week3
    weeks[2]["stars"] = 6
    weeks[1]["dungeonGroups"] = week2
    weeks[1]["stars"] = 5
    for key, feature in FEATURES.items():
        week3[1][key].update(desc=DESC, feature=feature, enemies=copy.deepcopy(ENEMIES))
    # A rule only 困难 has (残酷 drops it), and an official grey note only 困难 has.
    week3[1]["hardDungeon"]["feature"] = FEATURES["hardDungeon"].replace(
        "\n\n<@ba.info>", "\n - 每波敌人出现前，场地边缘会生成可破坏的护盾发生器。\n\n"
        "<@ba.info> - 困难档的护盾发生器不会再生。</>\n<@ba.info>")
    raw["achieves"] = [{"name": "战争简史", "star": 3}, {"name": "野性旧事", "star": 2},
                       {"name": "掩埋阵线", "star": 1}, {"name": "霜垒残声", "star": 0},
                       {"name": "白刃穿水", "star": 3}]
    raw["seasons"][0]["allPlusTasks"] = False
    raw["seasons"][0]["stars"] = 5
    return raw


def many_raw() -> dict:
    """Three seasons (three history pages), four groups in one rotation (the grid wraps)."""
    raw = design_raw()
    season = raw["seasons"][0]
    season["weeks"][2]["dungeonGroups"].append(_group("霜垒残声", 1, False, "bt010", (99, 0, 0), TEAMS[3],
                                                      cruel=False, hard=False))
    seasons = [season]
    for offset, (name, stars, plus) in enumerate([("谵妄赛季", 9, True), ("初响赛季", 4, False)], 1):
        start = 1790000000 - offset * 6000000
        old = copy.deepcopy(season)
        old.update(id=f"war_s{offset + 1}", name=name, isCurrent=False, startTs=str(start),
                   endTs=str(start + 5000000), stars=stars, allPlusTasks=plus)
        for index, week in enumerate(old["weeks"]):
            week.update(id=f"{old['id']}w{index}", name=f"{name[:2]}轮换 {'I' * (index + 1)}",
                        startTs=str(start + index * 1200000), endTs=str(start + (index + 1) * 1200000),
                        isCurrent=False)
        seasons.append(old)
    raw["seasons"] = seasons
    return raw


def long_raw() -> dict:
    raw = design_raw()
    group = raw["seasons"][0]["weeks"][2]["dungeonGroups"][0]
    group["name"] = "死兽鸣吼于荒原尽头"
    for key in ("normalDungeon", "hardDungeon", "cruelDungeon"):
        group[key]["enemies"] = [dict(ENEMIES[0], name="幽林之怒·极其漫长的敌人名称示例"), ENEMIES[1],
                                 {"name": "白垩界卫", "level": 90, "imageUrl": "asset://enemy/rodin",
                                  "ability": "白垩界卫会周期性展开护盾，护盾存在期间受到的伤害大幅降低，击破护盾后陷入短暂的失衡状态。"}]
    raw["seasons"][0]["name"] = "错视与回响交织的漫长赛季"
    raw["seasons"][0]["weeks"][2]["name"] = "错视轮换 III · 终章特别轮换"
    raw["achieves"][0]["name"] = "战争简史与漫长的回声"
    return raw


def fresh_raw() -> dict:
    """The current rotation has no clear yet (older ones do)."""
    raw = design_raw()
    for group in raw["seasons"][0]["weeks"][2]["dungeonGroups"]:
        group.update(star=0, plusTask=False)
        for key in ("normalDungeon", "hardDungeon", "cruelDungeon"):
            group[key]["isPass"] = False
            group[key].pop("bestRecord", None)
    raw["seasons"][0]["weeks"][2]["stars"] = 0
    return raw


def all_stars_raw() -> dict:
    raw = design_raw()
    season = raw["seasons"][0]
    season.update(stars=9, allPlusTasks=True)
    for week in season["weeks"]:
        week["stars"] = 9
        for group in week["dungeonGroups"]:
            group.update(star=3, plusTask=True)
            group["cruelDungeon"] = _dungeon(group["cruelDungeon"]["id"], group["cruelDungeon"]["name"], 90, True,
                                             233, TEAMS[3])
    raw["achieves"] = [dict(item, star=3) for item in raw["achieves"]]
    return raw


MENTION = draw.ChallengeIdentity(nickname="群友小林", uid="****7731", server_name="国服", updated_at="2026-11-21 12:00")
PRIVATE = draw.ChallengeIdentity(nickname="夜岚", uid="1120917341024", server_name="国服",
                                 updated_at="2026-11-21 12:00")

#: name → (description, payload, view, options)
CASES: dict[str, tuple[str, Any, str, dict]] = {}


def _cases() -> dict:
    return {
        "mockup-overview": ("定稿数据 · 总览（四项荣誉）", lambda: design_raw(honors=HONORS_4), "overview", {}),
        "mockup-detail": ("定稿数据 · 单关详情（死兽鸣吼·残酷）", design_raw, "detail", {"group": 0, "tier": "cruel"}),
        "mockup-history": ("定稿数据 · 历史（三期轮换、十项荣誉）", design_raw, "history-all", {}),
        "real-categories-overview": ("真实分类 · 总览：潜能 0–5、金星、各档封顶、缺员、只过普通、五项荣誉 0–3 星",
                                     real_categories_raw, "overview", {}),
        "real-categories-detail": ("真实分类 · 单关详情：看困难档（困难独有条目按回响蓝标出），残酷未通关",
                                   real_categories_raw, "detail", {"group": 1, "tier": "hard"}),
        "real-categories-history": ("真实分类 · 历史：队伍未返回、用时未返回、尚未挑战、0 星",
                                    real_categories_raw, "history-all", {}),
        "detail-normal": ("单关详情 · 看普通档（普通独有条目按 --fill 标出）", design_raw, "detail",
                          {"group": 0, "tier": "normal"}),
        "detail-uncleared": ("单关详情 · 看未通关的残酷档，无描述无机制无敌人", design_raw, "detail",
                             {"group": 2, "tier": "cruel", "strip": True}),
        "detail-no-clear": ("单关详情 · 本组三档都没过（表头 --:-- / 暂无通关记录）", fresh_raw, "detail",
                            {"group": 0, "tier": "cruel"}),
        "many-history": ("三个赛季 · 历史全部 3 页（页脚右侧页码；一组轮换四个关卡组换行）", many_raw,
                         "history-all", {}),
        "many-overview": ("四个关卡组 · 总览（第四张换行）", many_raw, "overview", {}),
        "fresh-rotation": ("当前轮换还没有通关 · 总览", fresh_raw, "overview", {}),
        "all-stars": ("全部满星且追加目标全完成 · 总览（金星、S+ 评级）", all_stars_raw, "overview", {}),
        "few-honors": ("只有两项荣誉 · 总览（荣誉横带按两列铺满，定稿行为）",
                       lambda: design_raw(honors=HONORS_4[:2]), "overview", {}),
        "missing-art": ("素材全缺（头像 / 敌人图） · 总览", lambda: design_raw(honors=HONORS_4), "overview",
                        {"missing": True}),
        "missing-art-detail": ("素材全缺 · 单关详情", design_raw, "detail",
                               {"group": 0, "tier": "cruel", "missing": True}),
        "long-names": ("超长赛季 / 轮换 / 关卡组 / 荣誉名 · 总览", long_raw, "overview", {}),
        "long-names-detail": ("超长名字、三个敌人 · 单关详情", long_raw, "detail", {"group": 0, "tier": "cruel"}),
        "mention": ("@群友查询（打码 UID）· 单关详情", design_raw, "detail",
                    {"group": 1, "tier": "cruel", "identity": MENTION}),
        "private-uid": ("私聊（完整 UID）· 历史", design_raw, "history-all", {"identity": PRIVATE}),
        "past-season": ("历史赛季（无「当期」，日期带年份）· 历史第 3 / 3 页", many_raw, "history-page",
                        {"page": 3, "now": 1830000000}),
        "empty-war": ("空态回执 · 战争回响（暂无历史赛季）", None, "empty", {"kind": "战争回响", "query": "暂无历史赛季"}),
        "empty-monument": ("空态回执 · 影拓丰碑（无查询说明）", None, "empty", {"kind": "影拓丰碑", "query": ""}),
    }


def _png_size(content: bytes) -> tuple[int, int]:
    return int.from_bytes(content[16:20], "big"), int.from_bytes(content[20:24], "big")


def build_case(name: str):
    """(description, [document])."""
    description, factory, view, options = CASES[name]
    identity = options.get("identity", IDENTITY)
    if view == "empty":
        return description, [common.empty_document(identity, options["kind"], query=options["query"])]
    raw = factory()
    payload = draw.parse_war_echoes(raw)
    now = options.get("now", DESIGN_NOW)
    season = payload.current(now)
    art = art_for(missing=options.get("missing", False))
    if view == "overview":
        return description, [card.overview_document(identity, payload, season, art, now_ts=now)]
    if view == "detail":
        week = card.current_week(season, now)
        group = week.groups[options["group"]]
        if options.get("strip"):
            for item in card.tiers(group):
                object.__setattr__(item, "desc", "")
                object.__setattr__(item, "feature", "")
                object.__setattr__(item, "enemies", ())
        dungeon = group.dungeon(options["tier"])
        return description, [card.detail_document(identity, season, week, group, dungeon, art, now_ts=now)]
    seasons = [season for (season,) in payload.history_pages()]
    if view == "history-page":
        index = options["page"]
        return description, [card.history_document(identity, seasons[index - 1], payload.achievements, art,
                                                   page=index, page_count=len(seasons), now_ts=now)]
    return description, [card.history_document(identity, item, payload.achievements, art, page=index,
                                               page_count=len(seasons), now_ts=now)
                         for index, item in enumerate(seasons, 1)]


async def render_case(name: str, output: Path) -> dict:
    from afterglow_frame.client import _render_body

    started = perf_counter()
    description, documents = await asyncio.to_thread(build_case, name)
    built = perf_counter() - started
    for stale in [*output.glob(f"{name}.png"), *output.glob(f"{name}-[0-9]*.png")]:
        stale.unlink()
    report: dict = {"title": description, "build_s": round(built, 3), "pages": []}
    for index, document in enumerate(documents, 1):
        body = _render_body(document, theme=card.ef.theme(), profile=card.ef.profile(card.WIDTH, card.PADDING),
                            width=None, pixel_ratio=None, intent_labels=None, describe_intent=None)
        tick = perf_counter()
        png = await card.ef.render(document, width=card.WIDTH, padding=card.PADDING, label=f"preview {name} {index}")
        elapsed = perf_counter() - tick
        stem = name if len(documents) == 1 else f"{name}-{index}"
        (output / f"{stem}.png").write_bytes(png)
        report["pages"].append({"file": f"{stem}.png", "size": list(_png_size(png)), "requestBytes": len(body),
                                "pngBytes": len(png), "render_s": round(elapsed, 3)})
    return report


async def main() -> None:
    CASES.update(_cases())
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/war-card")
    parser.add_argument("--cases", nargs="*", choices=list(CASES), default=list(CASES))
    args = parser.parse_args()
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
