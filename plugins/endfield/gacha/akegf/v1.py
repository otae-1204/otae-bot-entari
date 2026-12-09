"""AKEGF v1（v1.1 无签名 / v1.2 签名）：库内抽卡记录 → 档案。

库里存的是官方接口的结构，协议格式只在这一层出现；新版本另写一个文件，只改差异。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from ...account.store import EndfieldRole, GachaRecord

UNSIGNED = "v1.1"
SIGNED = "v1.2"
LANG = "zh-CN"
_RECORD_TYPES = {"角色": "char", "武器": "weapon"}
# 武器的 pool_type 是我们入库时自填的，不是官方值，导出时省略。
_SYNTHETIC_POOL_TYPES = {"weapon"}


@dataclass(frozen=True, slots=True)
class RoleExport:
    role: EndfieldRole
    records: Sequence[GachaRecord]
    region: str = "cn"  # cn：鹰角网络；global：SKPort


def build(
    exports: Iterable[RoleExport], *, app: str, app_version: str, timestamp_ms: int,
) -> dict[str, Any]:
    """未签名的 v1.1 档案；要 v1.2 时交给 ``signing.sign``。"""
    info: dict[str, Any] = {"version": UNSIGNED, "export_app": app, "export_timestamp": int(timestamp_ms)}
    if app_version:
        info["export_app_version"] = app_version
    return {"info": info, "endfield": [_account(item) for item in exports]}


def _account(item: RoleExport) -> dict[str, Any]:
    role = item.role
    account: dict[str, Any] = {"region": item.region}
    if role.server_id:
        account["server_id"] = role.server_id
    account["uid"] = role.role_id
    if role.binding_uid:
        account["account_uid"] = role.binding_uid
    account["lang"] = LANG
    account["list"] = [pull(record) for record in sorted(item.records, key=_order)]
    return account


def _order(record: GachaRecord) -> tuple[Any, ...]:
    # 角色在前、武器在后，各自按时间；同一秒内按流水号（数字串先比长度，不转 int）。
    return (
        _RECORD_TYPES.get(record.item_type) != "char",
        record.gacha_ts_ms or record.gacha_ts * 1000,
        len(record.seq_id),
        record.seq_id,
    )


def pull(record: GachaRecord) -> dict[str, Any]:
    record_type = _RECORD_TYPES.get(record.item_type)
    draw = record.kind == "draw"
    entry: dict[str, Any] = {"kind": record.kind or "unknown"}
    if record_type:
        entry["record_type"] = record_type
    _put(entry, "seq_id", record.seq_id)
    _put(entry, "pool_id", record.pool_id)
    _put(entry, "pool_name", record.pool_name)
    if record.pool_type not in _SYNTHETIC_POOL_TYPES:
        _put(entry, "pool_type", record.pool_type)
    _put(entry, "item_id", record.item_id)
    # 赠礼没有 charName / weaponName，标准允许用 nameText 作获得物名称。
    _put(entry, "item_name", record.item_name or ("" if draw else record.name_text))
    _put(entry, "name_text", record.name_text)
    if 1 <= record.rarity <= 99:
        entry["rarity"] = record.rarity
    if record.gacha_ts_ms > 0:
        entry["gacha_ts"] = record.gacha_ts_ms
    elif record.gacha_ts > 0:
        entry["gacha_ts"] = record.gacha_ts * 1000  # 补齐前入库的旧记录只有秒
    if draw:
        # 赠礼的这两项官方不给，库里是默认的 0，写出去就成了「明确为否」，所以只给抽取写。
        entry["is_new"] = bool(record.is_new)
        if record_type == "char":
            entry["is_free"] = bool(record.is_free)
    if record_type == "weapon":
        _put(entry, "weapon_type", record.weapon_type)
    _put(entry, "gift_reward_label", record.gift_reward_label)
    return entry


def _put(entry: dict[str, Any], key: str, value: str) -> None:
    if value and value.strip():
        entry[key] = value
