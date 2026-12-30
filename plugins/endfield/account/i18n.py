from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta, timezone
from typing import Any, Literal


# The account APIs return these labels as a ``{key, value}`` envelope.  The
# value is not guaranteed to use the CN locale, so the stable key is the
# source of truth for the account cards.
SEMANTIC_LABELS: dict[str, str] = {
    "profession_vanguard": "先锋",
    "profession_guard": "近卫",
    "profession_defender": "重装",
    "profession_caster": "术师",
    "profession_supporter": "辅助",
    "profession_assault": "突击",
    "char_property_physical": "物理",
    "char_property_fire": "灼热",
    "char_property_cryst": "寒冷",
    "char_property_pulse": "电磁",
    "char_property_natural": "自然",
    "char_property_alien": "异质",
    "skill_property_physical": "物理",
    "skill_property_fire": "灼热",
    "skill_property_cryst": "寒冷",
    "skill_property_pulse": "电磁",
    "skill_property_natural": "自然",
    "skill_property_alien": "异质",
    "skill_type_normal_attack": "普通攻击",
    "skill_type_normal_skill": "战技",
    "skill_type_combo_skill": "连携技",
    "skill_type_ultimate_skill": "终结技",
    "weapon_type_sword": "单手剑",
    "weapon_type_claymores": "双手剑",
    "weapon_type_pistol": "手铳",
    "weapon_type_lance": "长柄武器",
    "weapon_type_wand": "施术单元",
    "equip_type_body": "护甲",
    "equip_type_hand": "护手",
    "equip_type_edc": "配件",
}

# Older/provider-specific payloads sometimes omit ``key`` and only return the
# English display value.  These aliases keep those payloads localized too.
_VALUE_LABELS: dict[str, str] = {
    "vanguard": "先锋",
    "guard": "近卫",
    "defender": "重装",
    "caster": "术师",
    "supporter": "辅助",
    "assault": "突击",
    "physical": "物理",
    "fire": "灼热",
    "cryst": "寒冷",
    "pulse": "电磁",
    "natural": "自然",
    "alien": "异质",
    "normal attack": "普通攻击",
    "normal skill": "战技",
    "combo skill": "连携技",
    "ultimate skill": "终结技",
    "sword": "单手剑",
    "claymores": "双手剑",
    "pistol": "手铳",
    "lance": "长柄武器",
    "wand": "施术单元",
    "body": "护甲",
    "hand": "护手",
    "edc": "配件",
}

Region = Literal["cn", "asia", "americas_europe"]
SERVER_REGIONS: dict[str, Region] = {"1": "cn", "2": "asia", "3": "americas_europe"}
REGION_LABELS = {"all": "总计", "cn": "国服", "asia": "亚服", "americas_europe": "欧美服"}
_UTC_PLUS_8 = timezone(timedelta(hours=8))
_UTC_MINUS_5 = timezone(timedelta(hours=-5))

_REGION_ALIASES: dict[Region, tuple[str, ...]] = {
    "cn": ("cn", "china", "official", "official_cn", "国服"),
    "asia": (
        "asia", "asia server", "亚服", "亞服", "亚洲", "亞洲", "亚洲服", "亞洲服",
        "日服", "jp", "アジア", "アジアサーバー", "아시아",
    ),
    "americas_europe": (
        "americas / europe", "americas/europe", "americas / europe server", "americas", "europe",
        "欧美服", "歐美服", "欧美", "歐美", "美服", "欧服", "歐服", "eu", "us",
    ),
}
_SERVER_NAMES: dict[str, Region] = {
    alias: region for region, aliases in _REGION_ALIASES.items() for alias in aliases
}
_SERVER_LABELS = {
    **{key: REGION_LABELS[region] for key, region in (SERVER_REGIONS | _SERVER_NAMES).items()},
    "skport": "国际服", "gryphline": "国际服",
}

_LOCALE_KEYS = (
    "zh-CN", "zh-cn", "zh_cn", "zhCN", "zh_Hans", "zh-Hans", "zh", "cn", "chs", "简体中文",
    "zh_Hant", "zh-Hant", "zh-tw",
)


def localized_text(
    value: Any,
    translations: Mapping[str, Any] | None = None,
    default: str = "",
) -> str:
    """Return the best available Chinese text from a mixed API text value.

    Endfield data uses several shapes for the same field: a bare string, a
    ``{zh, en}`` object, or an AKEData ``{id, text}`` reference.  Keep this
    parsing in one place so every card follows the same CN-first fallback.
    """
    if value is None or isinstance(value, (list, tuple, set)):
        return default
    if not isinstance(value, Mapping):
        text = str(value).strip()
        if translations and text in translations:
            return localized_text(translations[text], default=default) or text
        return text or default

    for key in _LOCALE_KEYS:
        candidate = value.get(key)
        text = localized_text(candidate, translations, "")
        if text:
            return text

    text_id = value.get("id")
    if text_id is not None and translations:
        candidate = translations.get(str(text_id))
        text = localized_text(candidate, None, "")
        if text:
            return text

    text_key = value.get("key")
    if text_key is not None and translations:
        text = localized_text(translations.get(str(text_key)), default="")
        if text:
            return text

    for key in ("text", "value", "name", "label", "en", "default"):
        text = localized_text(value.get(key), translations, "")
        if text:
            return text
    return default


def semantic_key(value: Any) -> str:
    if isinstance(value, Mapping):
        return localized_text(value.get("key"))
    raw = localized_text(value)
    return raw if raw in SEMANTIC_LABELS else ""


def semantic_label(value: Any, default: str = "") -> str:
    key = semantic_key(value)
    if key:
        return SEMANTIC_LABELS.get(key, _semantic_value(value, default))
    raw = _semantic_value(value, default)
    return _VALUE_LABELS.get(raw.casefold(), raw)


def role_region(role: Any) -> Region:
    """优先使用区服编号。兼容没有标准编号、仅存区服名称的旧记录。"""
    server_id = str(getattr(role, "server_id", "") or "").strip().casefold()
    if server_id in SERVER_REGIONS:
        return SERVER_REGIONS[server_id]
    if server_id in _SERVER_NAMES:
        return _SERVER_NAMES[server_id]
    name = localized_text(getattr(role, "server_name", "")).casefold()
    return _SERVER_NAMES.get(name, "cn")

def is_asia_role(role: Any) -> bool:
    return role_region(role) == "asia"

def is_skport_role(role: Any) -> bool:
    server_id = str(getattr(role, "server_id", "") or "").strip()
    if server_id.isdecimal() and server_id not in SERVER_REGIONS:
        return False
    return role_region(role) in {"asia", "americas_europe"}

def server_timezone(server: str = "") -> timezone:
    """接受区服编号或卡片上的区服名。欧美服全年固定 UTC−5。"""
    key = str(server).strip().casefold()
    region = SERVER_REGIONS.get(key) or _SERVER_NAMES.get(key)
    return _UTC_MINUS_5 if region == "americas_europe" else _UTC_PLUS_8

def community_source(*servers: str) -> str:
    """卡片按实际展示的服务器注明数据来源。"""
    sources = {"SKPORT" if server_label(s) in {"亚服", "欧美服", "国际服"} else "森空岛" for s in servers}
    if len(sources) > 1:
        return "森空岛 / SKPORT"
    return next(iter(sources), "森空岛")

def role_server_label(role: Any, *, channel: bool = False) -> str:
    region = role_region(role)
    if region != "cn":
        return REGION_LABELS[region]
    if channel and getattr(role, "channel_name", ""):
        return role.channel_name
    label = server_label(role.server_name or role.server_id)
    if str(getattr(role, "server_id", "")) == "1" and label in {"亚服", "欧美服", "国际服"}:
        return "国服"
    return label

def server_label(value: Any, default: str = "") -> str:
    raw = localized_text(value) or default
    return _SERVER_LABELS.get(raw.casefold(), raw)


def _semantic_value(value: Any, default: str = "") -> str:
    return localized_text(value, default=default)


def _text(value: Any) -> str:
    return localized_text(value)
