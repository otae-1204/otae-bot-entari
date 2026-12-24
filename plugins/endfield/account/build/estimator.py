"""按现有词条回推材料消耗，历史失败记录和库存不在账号档案内。"""

from __future__ import annotations

import math
from collections import Counter

from ...providers.repository import snapshot
from ..detail.service import EQUIP_SLOTS
from ..investment.models import InvestmentEstimate
from ..investment.service import InvestmentCatalog
from .catalog import indexed

# Homura 的 499 个精锻助剂实测（https://note.com/tkmed4/n/ndc20eceb680c）。
# 排除保底后取标准、较好适配两组直升率的均值，仅用于估算，保底次数另查游戏配置。
FORGE_RATES = (0.428, 0.188, 0.098)


def estimate(chars, equipment, const, gem_table, guarantees, costs, items) -> InvestmentEstimate:
    refund = const["gemEnhancementItemRefundNum"]
    rarity = const["enhanceCostGemRarity"]
    label = {5: "金色基质", 4: "紫色基质", 3: "蓝色基质"}.get(rarity, "基质")
    gems = gem_steps = gem_limit = equips = forge_steps = forge_limit = 0
    gem_expected = forge_expected = 0.0
    materials = Counter()
    incomplete = False
    for char in chars:
        gem = (char.get("weapon") or {}).get("gem") or {}
        if gem.get("gemData"):
            gems += 1
            for index, term in enumerate(gem.get("terms") or []):
                level = int(term.get("cost") or 1)
                steps = [s for s in gem_table.get(str(index), {}).get("list", []) if s["termCost"] <= level]
                incomplete |= len(steps) != level - 1
                for step in steps:
                    p = step["successProbality"] / 1000
                    dust = step["costEnhancementItem"]
                    # 每次失败返还的冷却脂可跨阶用于保底，按长期平均升级数折算。
                    gem_expected += 1 / (p + (1 - p) * refund / dust)
                    gem_limit += math.ceil(dust / refund)
                    gem_steps += 1
        for key, _ in EQUIP_SLOTS:
            equip = char.get(key) or {}
            levels = equip.get("enhance") or {}
            if not any(int(value) > 0 for value in levels.values()):
                continue
            equips += 1
            eid = (equip.get("equipData") or {}).get("id") or equip.get("equipId")
            row = equipment.get(eid, {})
            cost = costs.get(row.get("domainId"))
            done = 0
            for mod in row.get("displayAttrModifiers", ()):
                rule = guarantees.get(mod["enhanceGuaranteeTimesRuleId"], {})
                level = int(levels.get(str(mod["enhancedAttrIndex"])) or 0)
                for stage, p in enumerate(FORGE_RATES[:level], 1):
                    failures = rule.get(f"GuaranteeTimes{stage}")
                    if failures is None:
                        continue
                    cap = failures + 1
                    attempts = (1 - (1 - p) ** cap) / p
                    forge_expected += attempts
                    forge_limit += cap
                    done += 1
                    if cost:
                        materials[cost["consumeItemId"]] += attempts * cost["consumeItemCnt"]
            incomplete |= not cost or done != sum(map(int, levels.values()))
            forge_steps += done
    named = tuple((items[k].name, count) for k, count in materials.items() if k in items)
    return InvestmentEstimate(label, gems, gem_steps, gem_expected, gem_limit, equips, forge_steps,
                              forge_expected, forge_limit, named, incomplete or len(named) != len(materials))


async def estimate_investment(detail: dict, catalog: InvestmentCatalog) -> InvestmentEstimate:
    source = await snapshot(catalog.version)
    equipment, *tables = await source.tables(
        "EquipTable", "GemConst", "GemEnhanceTable", "EquipEnhanceGuaranteeTimesRuleTable", "EquipEnhanceCostTable"
    )
    return estimate(detail.get("chars") or (), indexed(equipment), *tables, catalog.items)
