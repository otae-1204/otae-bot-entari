"""物品索引与物品卡视图。

`/ef 物品` 只读 `ItemTable` / `ItemTypeTable` / `ItemShowingTypeTable` /
`UseItemTable`（判道具）/ `WikiEntryDataTable`（同名副本去重）/ `I18nTextTable_CN`；
不读 `SkillPatchTable`。
`/ef 物品 <名称>` 才去 `SystemJumpTable` 取获取途径。
"""

from __future__ import annotations

from ..providers.assets import item_icon_urls
from ..providers.repository import AkeDataIncomplete, AkeSnapshot
from . import akedata, classify
from .models import (
    EncyclopediaIndex,
    IndexEntry,
    ItemUseView,
    ItemView,
    RecipeItemView,
    RecipeView,
)

SUMMARY_LIMIT = 42


async def build_item_index(snapshot: AkeSnapshot) -> EncyclopediaIndex:
    rows = await akedata.items(snapshot)
    texts = await akedata.texts(snapshot)
    use_ids = set(await akedata.use_items(snapshot))
    type_names = await akedata.item_type_names(snapshot)
    showing_names = await akedata.showing_type_names(snapshot)
    entries: list[IndexEntry] = []
    descriptions: dict[str, str] = {}
    redirects: set[str] = set()
    for item_id, row in rows.items():
        if not isinstance(row, dict):
            continue
        type_id = _int(row.get("type"))
        name = akedata.text_of(row.get("name"), texts)
        if type_id in classify.EXCLUDED_TYPES:
            # 蚀刻章的规范化名字进旁路集合；武器与装备不进。
            if classify.EXCLUDED_TYPES[type_id] == "medal" and name:
                from ..catalog.aliases import normalize_alias_text

                redirects.add(normalize_alias_text(name))
            continue
        if classify.kind_for_item(type_id, str(item_id), use_ids) != "item":
            continue
        if not name:
            continue
        showing = _int(row.get("showingType"))
        descriptions[str(item_id)] = akedata.text_of(row.get("desc"), texts)
        entries.append(
            IndexEntry(
                kind="item",
                key=str(item_id),
                display_name=name,
                extra_names=(str(item_id),),
                summary=_summary(descriptions[str(item_id)]),
                group=str(type_id) if type_id is not None else "",
                icon_url=_icon(str(item_id), row.get("iconId")),
                rarity=_int(row.get("rarity")) or 0,
                subtitle=showing_names.get(showing, "") if showing else "",
            )
        )
    entries = _drop_unlisted_copies(entries, descriptions, await akedata.wiki_item_ids(snapshot))
    entries.sort(key=lambda entry: entry.display_name)
    return EncyclopediaIndex(
        kind="item",
        revision=snapshot.revision,
        entries=tuple(entries),
        types=_present_types(entries, type_names),
        redirects=frozenset(redirects),
    )


async def build_item_view(snapshot: AkeSnapshot, item_id: str) -> ItemView:
    rows = await akedata.items(snapshot)
    row = rows.get(str(item_id))
    if not isinstance(row, dict):
        raise AkeDataIncomplete(f"AKE ItemTable is missing {item_id}")
    texts = await akedata.texts(snapshot)
    type_names = await akedata.item_type_names(snapshot)
    type_id = _int(row.get("type"))
    ways = await akedata.translate_field(
        snapshot, akedata.OBTAIN_WAY_TABLE, row.get("obtainWayIds"), "desc"
    )
    recipes, uses = await _crafting(snapshot, str(item_id), rows, texts)
    spec_title, specs = await _specs(snapshot, str(item_id))
    return ItemView(
        item_id=str(item_id),
        name=akedata.text_of(row.get("name"), texts),
        type_name=type_names.get(type_id, "") if type_id is not None else "",
        rarity=_int(row.get("rarity")) or 0,
        icon_url=_icon(str(item_id), row.get("iconId")),
        description=akedata.text_of(row.get("desc"), texts),
        deco_description=akedata.text_of(row.get("decoDesc"), texts),
        obtain_ways=tuple(ways),
        no_obtain_hint=akedata.text_of(row.get("noObtainWayHint"), texts),
        recipes=recipes,
        uses=uses,
        specs=specs,
        spec_title=spec_title,
        revision=snapshot.revision,
    )


async def _specs(snapshot: AkeSnapshot, item_id: str) -> tuple[str, tuple[tuple[str, str], ...]]:
    """看情况才有的数值：燃料（电池、源石矿）的供电功率与一份的持续时间；设备的耗电、占地与能加工的
    配方数。都没有时返回空。"""
    fuel = (await akedata.fuel_items(snapshot)).get(item_id)
    if isinstance(fuel, dict):
        power, seconds = _int(fuel.get("powerProvide")), _int(fuel.get("progressRound"))
        specs = (("供电功率", str(power) if power else ""), ("持续时间", f"{seconds} 秒" if seconds else ""))
        specs = tuple(spec for spec in specs if spec[1])
        if specs:
            return "供电参数", specs
    link = (await akedata.building_items(snapshot)).get(item_id)
    building_id = str(link.get("buildingId") or "") if isinstance(link, dict) else ""
    building = (await akedata.buildings(snapshot)).get(building_id) if building_id else None
    if not isinstance(building, dict):
        return "", ()
    consume = _int(building.get("powerConsume"))
    area = building.get("range") if isinstance(building.get("range"), dict) else {}
    width, depth = _int(area.get("width")), _int(area.get("depth"))
    recipes = sum(
        1 for recipe in (await akedata.machine_recipes(snapshot)).values()
        if isinstance(recipe, dict) and str(recipe.get("machineId") or "") == building_id
    )
    specs = (
        ("耗电", str(consume) if consume and building.get("needPower") else ""),
        ("占地", f"{width}×{depth}" if width and depth else ""),
        ("可加工配方", f"{recipes} 条" if recipes else ""),
    )
    specs = tuple(spec for spec in specs if spec[1])
    return ("设备参数", specs) if specs else ("", ())


async def _crafting(
    snapshot: AkeSnapshot, item_id: str, rows: dict, texts: dict
) -> tuple[tuple[RecipeView, ...], tuple[ItemUseView, ...]]:
    """设备配方：产出本物品的（生产配方），与用本物品作原料的（下游用途，按产物去重）。

    ``FactoryMachineCraftTable`` 两项都看；``FactoryHubCraftTable``（设备在中枢制作）只补生产配方；
    手工合成不在这里。表缺失时按空表。
    """
    table = await akedata.machine_recipes(snapshot)
    buildings = await akedata.buildings(snapshot)

    def machine_name(machine_id: str) -> str:
        building = buildings.get(machine_id)
        name = akedata.text_of(building.get("name"), texts) if isinstance(building, dict) else ""
        return name or machine_id

    def stacks(groups: object) -> tuple[RecipeItemView, ...]:
        """Machine recipes nest stacks in ``[{"group": [...]}]``; hub recipes list them flat."""
        result: list[RecipeItemView] = []
        flat = [entry for entry in groups if isinstance(entry, dict) and "group" not in entry] \
            if isinstance(groups, list) else []
        nested = [entry.get("group") for entry in groups if isinstance(entry, dict) and "group" in entry] \
            if isinstance(groups, list) else []
        for group in (flat, *nested):
            for stack in group or ():
                if not isinstance(stack, dict) or not stack.get("id"):
                    continue
                stack_id = str(stack["id"])
                stack_row = rows.get(stack_id) if isinstance(rows.get(stack_id), dict) else {}
                result.append(RecipeItemView(
                    item_id=stack_id,
                    name=akedata.text_of(stack_row.get("name"), texts) or stack_id,
                    count=_int(stack.get("count")) or 1,
                    icon_url=_icon(stack_id, stack_row.get("iconId")),
                    rarity=_int(stack_row.get("rarity")) or 0,
                ))
        return tuple(result)

    ordered = sorted(
        (recipe for recipe in table.values() if isinstance(recipe, dict)),
        key=lambda recipe: (_int(recipe.get("sortId")) or 0, str(recipe.get("id") or "")),
    )
    recipes: list[RecipeView] = []
    uses: dict[str, ItemUseView] = {}
    for recipe in ordered:
        inputs, outputs = stacks(recipe.get("ingredients")), stacks(recipe.get("outcomes"))
        machine = machine_name(str(recipe.get("machineId") or ""))
        if any(stack.item_id == item_id for stack in outputs):
            seconds = recipe.get("progressRound")
            recipes.append(RecipeView(machine, float(seconds) if isinstance(seconds, (int, float)) else None,
                                      inputs, outputs))
        if any(stack.item_id == item_id for stack in inputs):
            for product in outputs:
                if product.item_id != item_id and product.item_id not in uses:
                    uses[product.item_id] = ItemUseView(product, machine)
    # 设备本身在中枢制作：只补「生产配方」（下游用途仍只看设备配方，与定稿的口径一致）。
    for recipe in sorted(
        (row for row in (await akedata.hub_recipes(snapshot)).values() if isinstance(row, dict)),
        key=lambda row: (_int(row.get("sortId")) or 0, str(row.get("id") or "")),
    ):
        outputs = stacks(recipe.get("outcomes"))
        if any(stack.item_id == item_id for stack in outputs):
            recipes.append(RecipeView("中枢制作", None, stacks(recipe.get("ingredients")), outputs))
    return tuple(recipes), tuple(uses.values())


def _drop_unlisted_copies(
    entries: list[IndexEntry], descriptions: dict[str, str], wiki_ids: frozenset[str]
) -> list[IndexEntry]:
    """Drop an entry the in-game 图鉴 has no page for when an entry of the same group that it does list has the same
    name, icon and description: nothing would tell the two apart (``item_port_travel_pole_nop_1`` is the
    unpowered, pre-placed 滑索架 next to the buildable ``item_port_travel_pole_1``). Same-name entries that the 图鉴
    lists more than once, or not at all, all stay; so does everything without ``WikiEntryDataTable``."""
    if not wiki_ids:
        return entries

    def look(entry: IndexEntry) -> tuple[str, str, str, str]:
        return entry.group, entry.display_name, entry.icon_url, descriptions.get(entry.key, "")

    listed = {look(entry) for entry in entries if entry.key in wiki_ids}
    return [entry for entry in entries if entry.key in wiki_ids or look(entry) not in listed]


def _present_types(
    entries: list[IndexEntry], type_names: dict[int, str]
) -> tuple[tuple[str, str], ...]:
    seen: list[str] = []
    for entry in entries:
        if entry.group and entry.group not in seen:
            seen.append(entry.group)
    seen.sort(key=lambda key: _int(key) if _int(key) is not None else 10**6)
    return tuple((key, type_names.get(_int(key) or -1, f"类型{key}")) for key in seen)


def _icon(item_id: str, icon_id: object) -> str:
    """The sprite named by ``ItemTable.iconId`` (variants share art: ``item_port_travel_pole_nop_1`` draws
    ``item_port_travel_pole_1``); the item id only when there is none."""
    urls = item_icon_urls(str(icon_id or "").strip() or item_id)
    return urls[0] if urls else ""


def _summary(text: str) -> str:
    clean = " ".join(str(text or "").split())
    return clean[:SUMMARY_LIMIT]


def _int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
