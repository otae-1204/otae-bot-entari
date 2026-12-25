from dataclasses import replace
from hashlib import md5
from types import SimpleNamespace

import pytest

from plugins.endfield.account.build.catalog import build_catalog
from plugins.endfield.account.build.estimator import estimate
from plugins.endfield.account.build.evaluator import evaluate_operator
from plugins.endfield.account.build.models import BuildEntry
from plugins.endfield.account.build.service import build_report, rank_builds
from plugins.endfield.account.crypto import CredentialCipher
from plugins.endfield.account.detail.names import AccountDetailNameMap
from plugins.endfield.account.investment.models import AccountInvestmentView
from plugins.endfield.account.store import EndfieldRole, EndfieldStore, RoleCandidate
from plugins.endfield.catalog.commands import parse_command
from plugins.endfield.rendering.build_operator import operator_document
from plugins.endfield.rendering.build_overview import overview_document
from plugins.endfield.rendering.build_ranking import ranking_document
from plugins.endfield.rendering.investment import summary_document

JUE = "chr_0032_lizhiyan"
LAEVATAIN = "chr_0016_laevat"
ADMIN = "chr_0002_endminm"
SHARED = "chr_9000_endmin"
NAMES = AccountDetailNameMap()


def catalog():
    chars, growth = {}, {}
    for key in (JUE, LAEVATAIN, ADMIN, SHARED):
        levels = []
        for lv, phase in ((90, 4), (20, 0)):
            attrs = {0: lv, 1: 5000, 2: 320, 3: 0, 39: 90, 40: 96, 41: 100, 42: 140}
            levels.append({"breakStage": phase, "Attribute": {
                "attrs": [{"attrType": k, "attrValue": v} for k, v in attrs.items()]}})
        chars[key] = {"attributes": levels, "mainAttrType": 41, "subAttrType": 42, "charBattleTagIds": []}
        nodes = {
            key + "_1": {"nodeType": 3, "attributeNodeInfo": {"attributeModifiers": []}},
            key + "_passive_skill_0_2": {"nodeType": 4, "passiveSkillNodeInfo":
                                          {"index": 0, "level": 2, "name": "战斗天赋", "iconId": ""}},
        }
        growth[key] = {"talentNodeMap": nodes, "skillGroupMap": {}}
    mods = [{"attrType": t, "packAttrType": name, "attrValue": 10, "modifierType": 5,
             "enhancedAttrIndex": i, "enhancedAttrValues": [15, 20, 25]}
            for i, (t, name) in enumerate(((41, "Wisd"), (42, "Will")), 1)]
    equipment = {"body": {"displayAttrModifiers": mods, "suitID": "a"}}
    suit = {"a": {"list": [{"equipCnt": 3, "suitName": "清波", "skillID": "a", "skillLv": 1}]}}
    stages = {"4": {"level": 90, "weaponLevel": 90, "skillLevel": [12]*4,
                    "containTalent": True, "breakStage": 4, "stageId": 4}}
    potentials = {JUE: {"potentialUnlockBundle": [{"level": 2, "potentialEffectId": "p2"}]}}
    effects = {"p2": {"dataList": [{"modifyType": 4, "activeCondition": [],
                                    "attrModifier": {"attrType": 42, "attrValue": 15, "modifierType": 5}}]}}
    return build_catalog("test", chars, growth, {}, {}, equipment, suit, {}, stages, {}, potentials, effects)


def character(key=JUE):
    skills = [{"id": str(i), "name": f"技能{i}"} for i in range(4)]
    equip = {"equipData": {"id": "body", "name": "清波"}, "canEnhance": True, "enhance": {"2": 3}}
    return {
        "charData": {"id": md5(key.encode()).hexdigest(), "name": "诀" if key == JUE else "莱万汀",
                     "skills": skills, "rarity": {"value": "6"}},
        "level": 90, "evolvePhase": 4, "potentialLevel": 0,
        "userSkills": {s["id"]: {"level": 12, "maxLevel": 12} for s in skills},
        "talent": {"attrNodes": [key + "_1"], "latestPassiveSkillNodes": [key + "_passive_skill_0_2"]},
        "weapon": {
            "weaponData": {"id": "wpn", "name": "武器", "rarity": {"value": "6"}},
            "level": 90, "breakthroughLevel": 4, "refineLevel": 0,
            "gem": {"terms": [{"id": "b", "cost": 6}, {"id": "c", "cost": 3}]},
            "skills": [{"key": name, "name": name, "level": lv, "currentMaxLevel": cap, "currentBaseLevel": base,
                        "gemTermId": term} for term, name, lv, base, cap in
                       (("a", "智识提升", 3, 3, 9), ("b", "充能", 9, 3, 9), ("c", "迸发", 4, 1, 4))],
        },
        "bodyEquip": equip, "armEquip": equip, "firstAccessory": equip, "secondAccessory": equip,
    }


def report():
    role = EndfieldRole(1, 1, "u", "", "234567890", "1", "甲", "国服", True)
    return build_report(role, {"chars": [character()], "base": {"name": "甲"}}, catalog(), NAMES, None, True)


def content(document):
    def walk(node):
        if node["type"] == "Text":
            yield node.get("content", "")
        for child in node.get("children", ()):
            yield from walk(child)
    return "\n".join(walk(document.to_dict()["root"]))


def test_form_depends_on_equipped_stats_and_does_not_penalize_intentionally_missing_intellect():
    data = report()
    build = data.operators[0]
    assert (build.score.active_form, build.score.gear_pct, build.score.forge_max) == ("阵诀·意", 100, 12)
    assert build.required == build.matched == 2
    assert not build.suggestions
    text = content(operator_document(data, build, {}))
    assert "基质 2/2（意诀）" in text and "无需蚀刻" in text and "无需精锻" in text
    assert "****7890" in text and "234567890" not in text
    assert "100%" in content(overview_document(data, {}))

    raw = character()
    partial = evaluate_operator({**raw, "bodyEquip": None}, catalog(), NAMES)
    assert partial.score.active_form == "阵诀·意"
    assert partial.required == partial.matched == 2
    assert partial.score.gear_pct == 90
    for key in ("bodyEquip", "armEquip", "firstAccessory", "secondAccessory"):
        raw[key] = dict(raw[key], enhance={"1": 3})
    intelligence = evaluate_operator(raw, catalog(), NAMES)
    assert intelligence.score.active_form == "阵诀·智"
    assert intelligence.required == 3
    other = evaluate_operator(character(LAEVATAIN), catalog(), NAMES)
    assert other.required == 3 and other.score.forge_max == 24
    assert other.score.gear_pct < 100


def test_gem_progress_counts_only_available_etch_levels_and_requires_matching_terms():
    raw = character()
    weapon = raw["weapon"]
    data = catalog()
    for i in (1, 2):
        # 两条有效词条分别达到基础等级上限，先验证部分无升级空间，再验证全部无升级空间。
        term = weapon["skills"][i]
        term["currentBaseLevel"] = term["currentMaxLevel"]
        build = evaluate_operator(raw, data, NAMES)
        assert build.gem_maxed and build.score.gear_pct == 100
    weapon["gem"]["terms"].pop()
    partial = evaluate_operator(raw, data, NAMES)
    assert not partial.gem_maxed and partial.score.gear_pct < 100
    del raw["weapon"]
    empty = evaluate_operator(raw, data, NAMES)
    assert not empty.gem_maxed and empty.score.gear_pct == 40


def test_mastery_cap_and_shared_administrator_talents():
    raw = character(ADMIN)
    raw["talent"]["latestPassiveSkillNodes"] = [SHARED + "_passive_skill_0_2"]
    full = evaluate_operator(raw, catalog(), NAMES)
    assert (full.score.stage, full.score.body_pct) == (4, 100)
    raw.update(level=20, evolvePhase=0)
    raw["userSkills"] = {str(i): {"level": 3, "maxLevel": 3} for i in range(4)}
    low = evaluate_operator(raw, catalog(), NAMES)
    assert low.score.stage == 0
    assert low.score.body_pct == round(25 * .7 * 20 / 90 + 25 + 50 * 3 / 12, 1)


@pytest.mark.parametrize(("stars", "rank"), [(6, 120), (5, 104.5), (4, 97)])
def test_only_ranking_uses_character_and_weapon_potential(stars, rank):
    raw = character()
    raw["charData"]["rarity"] = raw["weapon"]["weaponData"]["rarity"] = {"value": str(stars)}
    raw["potentialLevel"] = raw["weapon"]["refineLevel"] = 5
    build = evaluate_operator(raw, catalog(), NAMES)
    assert build.panel.abilities["Will"] == 255
    s = build.score
    assert (s.body_pct, s.gear_pct, s.rank_score) == (100, 100, rank)

def test_weapon_rarity_offset_prevents_lower_star_inversion_and_unequip_gain():
    data = catalog()
    def rank_for(stars, refine, *, level=90, equipped=True):
        raw = character()
        if not equipped:
            del raw["weapon"]
        else:
            raw["weapon"]["weaponData"]["rarity"] = {"value": str(stars)}
            raw["weapon"]["refineLevel"] = refine
            raw["weapon"]["level"] = level
            if level < 90:
                raw["weapon"]["breakthroughLevel"] = 0
                raw["weapon"]["gem"]["terms"] = []
        return evaluate_operator(raw, data, NAMES).score

    s6_0 = rank_for(6, 0)
    s5_5 = rank_for(5, 5)
    s5_0 = rank_for(5, 0)
    s4_5 = rank_for(4, 5)
    s4_0 = rank_for(4, 0)
    assert (s6_0.rank_score, s5_5.rank_score, s5_0.rank_score, s4_5.rank_score, s4_0.rank_score) == (
        100.0, 99.5, 96.5, 95.0, 94.0
    )
    assert all(s.gear_pct == 100 for s in (s6_0, s5_5, s5_0, s4_5, s4_0))
    # 卸下低星低级武器不能涨分
    lv1_4 = rank_for(4, 0, level=1)
    unequipped = rank_for(4, 0, equipped=False)
    assert unequipped.rank_score < lv1_4.rank_score

def test_weapon_potential_labels_and_dual_layer_overview():
    data = report()
    build = data.operators[0]
    # 0 潜武器不显示“潜能 0”或“0 潜”
    op_text = content(operator_document(data, build, {}))
    assert "潜能 0" not in op_text and "基础攻击" in op_text
    # 单干员榜 0 潜、中间潜、满潜、未装备与负潜/武分
    entries = [
        BuildEntry(replace(data.account, nickname="零潜"), replace(build.score, potential=1, weapon_potential=0), False, 1),
        BuildEntry(replace(data.account, nickname="二潜"), replace(build.score, potential=2, weapon_potential=2, pot_bonus=8.0), False, 2),
        BuildEntry(replace(data.account, nickname="满潜"), replace(build.score, potential=5, weapon_potential=5, pot_bonus=20.0), False, 3),
        BuildEntry(replace(data.account, nickname="五星"), replace(build.score, potential=0, weapon_potential=0, pot_bonus=-3.5, rank_score=96.5), False, 4),
        BuildEntry(replace(data.account, nickname="空武"), replace(build.score, potential=0, weapon_name="未装备", weapon_potential=0, pot_bonus=-6.0, rank_score=64.0), False, 5),
    ]
    rank_text = content(ranking_document(rank_builds(entries, "", "group", 5), {}))
    assert "干员 1 潜 · 武器" in rank_text and "潜能 0" not in rank_text and "0 潜）" not in rank_text
    assert "干员 2 潜 · 武器（2 潜）" in rank_text
    assert "干员 5 潜 · 武器（满潜）" in rank_text
    assert "干员 0 潜 · 未装备武器" in rank_text
    assert "潜/武 -3.5" in rank_text and "+-3.5" not in rank_text
    # 少于等于 9 人单层，超过 9 人双层（主力 9 人 + 全 N 位）
    single_text = content(overview_document(data, {}))
    assert "主力 1 人" in single_text and "全 1 位" not in single_text
    many_ops = tuple(build for _ in range(10))
    dual_doc = overview_document(replace(data, operators=many_ops), {})
    dual_text = content(dual_doc)
    assert "主力 9 人" in dual_text and "全 10 位" in dual_text and "/ 100%" in dual_text


def test_rank_ties_and_sender_below_visible_rows():
    data = report()
    rows = [BuildEntry(replace(data.account, nickname=f"成员{i}"), replace(data.operators[0].score, rank_score=score),
                       i == 9, i) for i, score in enumerate([120,115,110,108,105,105,102,101,100,99])]
    ranking = rank_builds(rows[::-1], "", "group", 10)
    assert [r.rank for r in ranking.rows] == [1,2,3,4,5,5,7,8]
    assert ranking.rows[4].account.nickname == "成员4"
    assert ranking.mine.rank == 10
    text = content(ranking_document(ranking, {}))
    assert text.count("成员9") == 1 and "成员8" not in text
    assert "成员7" in text and "我的排名" in text


def test_account_ranking_modes_use_the_visible_metric_and_skip_unknown_stamina():
    a = report().account
    rows = [BuildEntry(replace(a, nickname=name, stamina=cost, stage_90p=stage, team_rank_avg=score), None, False, 0)
            for name, cost, stage, score in (("甲", 120, 1, 95), ("乙", 200, 2, 85), ("丙", None, 4, 80))]
    for mode, order in (("", "甲乙丙"), ("理智", "乙甲"), ("评级", "丙乙甲")):
        ranking = rank_builds(rows, mode, "group", 3)
        assert "".join(row.account.nickname for row in ranking.rows) == order
        assert "群内账号练度榜" in content(ranking_document(ranking, {}))


def test_global_ranking_hides_other_accounts_before_images_are_loaded():
    data = report()
    other = replace(data.account, nickname="其他成员", avatar="https://example.org/other.png", stamina=100)
    mine = replace(data.account, nickname="本人", avatar="https://example.org/me.png", stamina=90)
    for mode, op in (("", None), ("评级", None), ("理智", None), ("", data.operators[0].score)):
        rows = [BuildEntry(other, op, False, 1), BuildEntry(mine, op, True, 2)]
        group = rank_builds(rows, mode, "group", 2)
        public = rank_builds(rows, mode, "global", 2)
        assert public.mine.account == mine
        assert [r.rank for r in public.rows] == [r.rank for r in group.rows]
        anonymous = next(r.account for r in public.rows if not r.mine)
        assert anonymous.avatar == "" and "其他成员" not in anonymous.nickname
        assert anonymous.stamina == other.stamina
        assert next(r.account for r in group.rows if not r.mine) == other


def test_unequipping_an_unforged_piece_cannot_improve_gear_or_ranking():
    raw = character(LAEVATAIN)
    for key in ("armEquip", "firstAccessory", "secondAccessory"):
        raw[key] = dict(raw[key], enhance={"1": 3, "2": 3})
    raw["bodyEquip"] = dict(raw["bodyEquip"], enhance={})
    data = catalog()
    equipped = evaluate_operator(raw, data, NAMES).score
    del raw["bodyEquip"]
    empty = evaluate_operator(raw, data, NAMES).score
    assert empty.gear_pct < equipped.gear_pct and empty.rank_score < equipped.rank_score


def test_forge_score_excludes_irrelevant_gold_pieces_but_counts_unforgeable_slots():
    raw, data = character(), catalog()
    base = data.equipment["body"]
    unrelated = dict(base["displayAttrModifiers"][0], attrType=39, packAttrType="Str")
    data.equipment["other"] = {**base, "displayAttrModifiers": [unrelated]}
    piece = {"equipData": {"id": "other", "name": "配件"}, "canEnhance": True, "enhance": {}}
    raw["firstAccessory"] = raw["secondAccessory"] = piece
    build = evaluate_operator(raw, data, NAMES)
    assert build.score.gear_pct == 100 and build.score.forge == build.score.forge_max == 6
    assert not build.suggestions

    raw["secondAccessory"] = dict(raw["bodyEquip"], canEnhance=False, enhance={})
    blocked = evaluate_operator(raw, data, NAMES)
    assert blocked.score.gear_pct < 100
    assert "配件Ⅱ" in blocked.suggestions[0][1] and "不可精锻" in blocked.suggestions[0][2]

    for slot in ("bodyEquip", "armEquip", "firstAccessory", "secondAccessory"):
        raw[slot] = piece
    assert evaluate_operator(raw, data, NAMES).score.gear_pct == 100


def test_unrelated_weapon_attribute_does_not_require_matching_or_etching():
    raw = character(LAEVATAIN)
    term = raw["weapon"]["skills"][0]
    term.update(key="wpn_attr_agi_high", name="敏捷提升")
    data = catalog()
    missing = evaluate_operator(raw, data, NAMES)
    raw["weapon"]["gem"]["terms"].append({"id": "a", "cost": 6})
    term["level"] = 9
    full = evaluate_operator(raw, data, NAMES)
    assert missing.gem_maxed and missing.matched == missing.required == 2
    assert missing.score.gear_pct == full.score.gear_pct
    assert not any("基质" in text for _, text, _ in missing.suggestions)


def test_unknown_operator_does_not_block_other_cards_or_snapshot_updates(tmp_path):
    store = EndfieldStore(tmp_path / "partial.db")
    try:
        role, = store.bind_roles("u", "test", [RoleCandidate("b", "1234", "1", "甲")], CredentialCipher(b"k" * 32))
        unknown = {"charData": {"id": "new", "name": "新干员"}}
        detail = {"chars": [unknown, character()], "base": {"name": "甲", "charNum": 2}}
        data = build_report(role, detail, catalog(), NAMES, None, True)
        assert "新干员" in content(overview_document(data, {}))
        assert "诀" in content(operator_document(data, data.operators[0], {}))
        store.replace_build_snapshot(role, data, 1)
        assert store.list_build_entries([role], role, JUE)[0].operator.name == "诀"
        assert store.list_build_entries([role], role)[0].account.team_rank_avg == 100
    finally:
        store.close()


def test_scope_and_last_unbind_control_snapshot_visibility(tmp_path):
    store = EndfieldStore(tmp_path / "test.db")
    try:
        cipher = CredentialCipher(b"k" * 32)
        role, other = store.bind_roles("u", "test", [RoleCandidate("b", str(i), "1", "甲") for i in (1, 2)], cipher)
        data = report()
        store.replace_build_snapshot(role, data, 30)
        store.replace_build_snapshot(role, replace(data, account=replace(data.account, nickname="旧")), 20)
        assert not store.list_build_entries([other], role)
        result = store.list_build_entries([role, role], role, JUE)
        assert len(result) == 1 and result[0].mine and result[0].account.nickname == "甲"
        assert result[0].operator == data.operators[0].score
        store.unbind("u", "1")
        store.replace_build_snapshot(role, data, 40)
        assert not store.list_build_entries([role], None)
        assert not store.build_operator_names()
    finally:
        store.close()


def test_estimates_use_refunded_dust_and_each_regions_material_quantity():
    def equip(key):
        return {"equipData": {"id": key}, "enhance": {"1": 1}}

    gem = {"gemData": {"id": "gem"}, "terms": [{"cost": 2}]}
    raw = {"weapon": {"gem": gem}, "bodyEquip": equip("a"), "armEquip": equip("b")}
    mod = {"enhanceGuaranteeTimesRuleId": "rule", "enhancedAttrIndex": 1}
    equipment = {key: {"domainId": key, "displayAttrModifiers": [mod]} for key in "ab"}
    costs = {key: {"consumeItemId": key, "consumeItemCnt": n} for n,key in enumerate("ab", 1)}
    result = estimate([raw], equipment, {"gemEnhancementItemRefundNum": 10, "enhanceCostGemRarity": 5},
                      {"0": {"list": [{"termCost": 2, "successProbality": 600, "costEnhancementItem": 30}]}},
                      {"rule": {"GuaranteeTimes1": 1}}, costs, {k: SimpleNamespace(name=k) for k in "ab"})
    assert result.gem_expected == pytest.approx(1 / (.6 + .4 / 3))
    assert result.gem_limit == 3 and result.forge_limit == 4
    assert dict(result.materials) == pytest.approx({"a": 1.572, "b": 3.144})
    view = AccountInvestmentView("甲", "****0000", stamina=240, estimate=result)
    text = content(summary_document(view))
    assert "金色基质（期望）" in text and "240.0" in text


def test_nested_ranking_and_account_selection():
    cmd = parse_command("练度 诀 2")
    assert (cmd.action, cmd.query, cmd.account_selector) == ("build", "诀", "2")
    cmd = parse_command("练度 排行 莱万汀 群内 刷新")
    assert (cmd.action, cmd.query, cmd.scope) == ("build_refresh", "莱万汀", "group")
    assert parse_command("练度 排行 全局 群内").error
