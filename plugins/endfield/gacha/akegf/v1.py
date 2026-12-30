"""AKEGF v1（v1.1 无签名 / v1.2 签名）：库内抽卡记录与档案互转。

库里存的是官方接口的结构，协议格式只在这一层出现；新版本另写一个文件，只改差异。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema
from loguru import logger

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


# ── 导入 ──

SCHEMA_DIR = Path(__file__).with_name("schemas")
_ITEM_TYPES = {value: key for key, value in _RECORD_TYPES.items()}
MAX_FILE_BYTES = 20 * 1024 * 1024


class DocumentError(ValueError):
    """文件读不了或不符合格式；``str(exc)`` 是给用户看的原因与处理办法。"""


def load(data: bytes) -> dict[str, Any]:
    """读文件：UTF-8 JSON，拒绝重复成员名与孤立代理项（标准签名一节的要求）。"""
    if len(data) > MAX_FILE_BYTES:
        raise DocumentError(f"文件超过 {MAX_FILE_BYTES // 1024 // 1024} MB，不像是抽卡记录文件。")
    try:
        text = data.decode("utf-8-sig")
        doc = json.loads(text, object_pairs_hook=_unique_members)
        _check_strings(doc)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise DocumentError("文件不是有效的 AKEGF JSON。请发送导出工具生成的原文件。") from error
    if not isinstance(doc, dict):
        raise DocumentError("文件不是有效的 AKEGF JSON。请发送导出工具生成的原文件。")
    return doc


def validate(doc: dict[str, Any]) -> str:
    """按文件声明的版本过 schema，返回版本号。"""
    info = doc.get("info")
    version = str(info.get("version") or "") if isinstance(info, dict) else ""
    if version not in (UNSIGNED, SIGNED):
        shown = f"「{version}」" if version else "未知版本"
        raise DocumentError(f"不支持 {shown} 的 AKEGF 文件，目前只支持 {SIGNED}。")
    errors = sorted(_validator(version).iter_errors(doc), key=lambda error: list(error.absolute_path))
    if errors:
        first = errors[0]
        logger.info(f"[endfield-akegf] schema {version} rejected at {list(first.absolute_path)}: {first.message}")
        raise DocumentError(f"文件不符合 AKEGF {version} 格式。请用导出工具重新导出后再发送。")
    for account in doc["endfield"]:
        region = account.get("region", "cn")
        server_id = str(account.get("server_id") or "")
        if (region == "cn" and server_id in {"2", "3"}) or (region == "global" and server_id == "1"):
            raise DocumentError("文件中的账号地区和区服编号不一致，请核对导出账号后重试。")
    return version


def account_key(account: dict[str, Any]) -> tuple[str, str]:
    """角色分组键里与我们相关的 (server_id, uid)；国服缺 server_id 时默认 "1"。"""
    region = str(account.get("region") or "cn")
    server_id = str(account.get("server_id") or ("1" if region == "cn" else ""))
    return server_id, str(account.get("uid") or "")


def parse_records(account: dict[str, Any], role: EndfieldRole) -> tuple[list[GachaRecord], int]:
    """一个角色分组 → 库内记录，以及跳过的条数（缺 record_type / seq_id / pool_id 的无法与官方记录对齐）。"""
    records: list[GachaRecord] = []
    skipped = 0
    for entry in account.get("list") or []:
        record = _record(entry, role)
        if record is None:
            skipped += 1
        else:
            records.append(record)
    return records, skipped


def _record(entry: dict[str, Any], role: EndfieldRole) -> GachaRecord | None:
    item_type = _ITEM_TYPES.get(str(entry.get("record_type") or ""))
    seq_id = str(entry.get("seq_id") or "").strip()
    pool_id = str(entry.get("pool_id") or "").strip()
    if not item_type or not seq_id or not pool_id:
        return None
    timestamp_ms = int(entry.get("gacha_ts") or 0)
    return GachaRecord(
        role_id=role.role_id,
        server_id=role.server_id,
        pool_id=pool_id,
        pool_name=str(entry.get("pool_name") or ""),
        # 武器沿用库里的约定 weapon（同步时自填）；角色存文件给的值，缺省为空，卡池类型按 pool_id 识别。
        pool_type="weapon" if item_type == "武器" else str(entry.get("pool_type") or ""),
        seq_id=seq_id,
        gacha_ts=timestamp_ms // 1000,
        item_id=str(entry.get("item_id") or ""),
        item_name=str(entry.get("item_name") or ""),
        rarity=int(entry.get("rarity") or 0),
        item_type=item_type,
        weapon_type=str(entry.get("weapon_type") or ""),
        is_new=bool(entry.get("is_new", False)),
        is_free=bool(entry.get("is_free", False)),
        kind=str(entry.get("kind") or "unknown"),
        name_text=str(entry.get("name_text") or ""),
        gacha_ts_ms=timestamp_ms,
        gift_reward_label=str(entry.get("gift_reward_label") or ""),
    )


def _unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate member name")
    return dict(pairs)


def _check_strings(value: Any) -> None:
    if isinstance(value, str):
        value.encode("utf-8")  # 孤立代理项抛 UnicodeEncodeError（ValueError 子类）
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_strings(key)
            _check_strings(item)
    elif isinstance(value, list):
        for item in value:
            _check_strings(item)


@lru_cache(maxsize=2)
def _validator(version: str) -> jsonschema.Draft202012Validator:
    schema = json.loads((SCHEMA_DIR / f"akegf-{version}.schema.json").read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema)
