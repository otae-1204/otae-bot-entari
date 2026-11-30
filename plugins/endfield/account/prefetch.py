"""Prefetch the public images an account card will need, as soon as card/detail returns.

The URLs come straight from the detail payload (same fields the detail view
reads), so the download overlaps with the name tables and view building. The
broker only fills the disk cache, skips hosts behind the asset proxy and keeps
to the daily budget; nothing here waits for it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from otae_bot.infrastructure.http.assets import broker

from ..cold_start import REMOTE_ASSET_NAMESPACE, shared_image_namespaces
from ..providers.assets import sprite_png
from .detail.service import EQUIP_SLOTS
from .i18n import localized_text


#: Skland's profession / property keys → the AKEData sprites (profession icon id, element icon name)
PROFESSION_ICON_IDS = {
    "profession_guard": 0,
    "profession_defender": 2,
    "profession_supporter": 4,
    "profession_caster": 5,
    "profession_vanguard": 7,
    "profession_assault": 8,
}
PROPERTY_ICON_NAMES = {
    "char_property_cryst": "icon_charattrtype_cold",
    "char_property_fire": "icon_charattrtype_fire",
    "char_property_natural": "icon_charattrtype_nature",
    "char_property_physical": "icon_charattrtype_physical",
    "char_property_pulse": "icon_charattrtype_pulse",
}


def _semantic_key(value: Any) -> str:
    if isinstance(value, Mapping):
        return str(value.get("key") or "")
    return str(value or "")


def _profession_icon_url(key: str) -> str:
    profession_id = PROFESSION_ICON_IDS.get(key)
    if profession_id is None:
        return ""
    return sprite_png("charprofessionicon", f"icon_profession_{profession_id}_s")


def _property_icon_url(key: str) -> str:
    icon_name = PROPERTY_ICON_NAMES.get(key)
    if not icon_name:
        return ""
    return sprite_png("elementicon", icon_name)


def _character_semantic_icon_urls(character: Mapping[str, Any]) -> tuple[str, ...]:
    """A character's profession and element icons (Skland keys → AKEData sprites)."""
    data = _mapping(character.get("charData"))
    return tuple(
        url
        for url in (
            _profession_icon_url(_semantic_key(data.get("profession"))),
            _property_icon_url(_semantic_key(data.get("property"))),
        )
        if url
    )


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _sequence(value: Any) -> tuple[Any, ...]:
    return tuple(value) if isinstance(value, (list, tuple)) else ()


def detail_asset_urls(detail: Mapping[str, Any]) -> tuple[str, ...]:
    """Remote images of the account detail card, plus each operator's AKE class/element icon."""
    urls: list[str] = [localized_text(_mapping(detail.get("base")).get("avatarUrl"))]
    for entry in _sequence(detail.get("chars")):
        character = _mapping(entry)
        data = _mapping(character.get("charData"))
        urls.append(localized_text(data.get("avatarSqUrl")))
        tactical = _mapping(_mapping(character.get("tacticalItem")).get("tacticalItemData"))
        urls.append(localized_text(tactical.get("iconUrl")))
        urls.extend(localized_text(_mapping(skill).get("iconUrl")) for skill in _sequence(data.get("skills")))
        weapon = _mapping(_mapping(character.get("weapon")).get("weaponData"))
        urls.append(localized_text(weapon.get("iconUrl")))
        for key, _label in EQUIP_SLOTS:
            urls.append(localized_text(_mapping(_mapping(character.get(key)).get("equipData")).get("iconUrl")))
        urls.extend(_character_semantic_icon_urls(dict(character)))
    return tuple(dict.fromkeys(url for url in urls if url.startswith(("https://", "http://"))))


def prefetch_detail_assets(detail: Mapping[str, Any], *, source: str) -> None:
    """Queue the detail's public images for a background disk prefetch (never waits)."""
    broker.prefetch_soon(
        detail_asset_urls(detail),
        namespace=REMOTE_ASSET_NAMESPACE,
        source=source,
        disk_aliases=shared_image_namespaces(REMOTE_ASSET_NAMESPACE),
    )
