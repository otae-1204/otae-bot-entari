"""Render the Endfield gacha analysis card (/ef 抽卡, v3) offline from synthetic accounts.

Usage: .venv/bin/python scripts/render/render_endfield_gacha_preview.py [--cases mockup heavy ...]

Outputs PNGs (``<case>.png`` or ``<case>-<page>.png``) and ``validation.json`` (page sizes, predicted vs rendered
heights, request bytes, render time) under output/gacha-analysis-card. Needs the render-server (otae.render.url,
see docs/operations/render_server.md). No credentials, no network, no database: plugins/endfield is loaded as a
stand-alone package (its __init__ would open the account store), and every account goes through the real
``build_gacha_analysis`` → ``rendering.gacha_analysis.gacha_pages`` path.

Records are synthetic (seeded); art is AKEData's real art, read from --art-dir (default
output/gacha-analysis-real-art): ``icons/`` holds the asset lane's icons (``charremote_<id>.png`` /
``char_<id>.png`` for operators, ``item_<id>.png`` / ``<id>.png`` for weapons and keepsakes) and ``banners/``
the cache's cropped busts (``banner_bust_v2_<id>.webp``) and keepsake icons (``keepsake_v1_<id>.png``).
Synthetic item ids borrow a real icon by hash. The "mockup" case is the approved design's account
(style_audit render_c_gacha_real.py: same seed, pools, UPs and art) for a side-by-side check.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import random
import sys
import types
import zlib
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_gacha_analysis_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
store = importlib.import_module(f"{PACKAGE}.account.store")
assets = importlib.import_module(f"{PACKAGE}.gacha.assets")
service = importlib.import_module(f"{PACKAGE}.gacha.service")
card = importlib.import_module(f"{PACKAGE}.rendering.gacha_analysis")

from otae_bot.config import settings
from otae_bot.infrastructure.rendering.afterglow import close_render_client

EndfieldRole, GachaRecord, SyncState = store.EndfieldRole, store.GachaRecord, store.SyncState
GachaItemMetadata, GachaPoolBanner, GachaPoolRule = assets.GachaItemMetadata, assets.GachaPoolBanner, assets.GachaPoolRule

SPECIAL, RERUN, JOINT, STANDARD, BEGINNER = (
    f"E_CharacterGachaPoolType_{name}" for name in ("Special", "Rerun", "Joint", "Standard", "Beginner")
)
#: The design's clock (style_audit render_c_gacha_real.NOW).
NOW = datetime(2026, 11, 18, 8, 23)
#: Standard six-stars (the base pool and the off-rate of the event pools), real ids and names.
STD_CHARS = {"chr_0009_azrila": "余烬", "chr_0015_lifeng": "黎风", "chr_0025_ardelia": "艾尔黛拉",
             "chr_0026_lastrite": "别礼", "chr_0029_pograni": "骏卫"}
STD_WEAPONS = {"wpn_claym_0004": "典范", "wpn_lance_0010": "骁勇", "wpn_pistol_0008": "楔子", "wpn_claym_0006": "昔日精品"}
#: Operators with a cropped bust in the banner cache.
BUSTS = ("chr_0037_minghe", "chr_0036_jsspsi", "chr_0034_typhoea", "chr_0017_yvonne")

CASES = {
    "mockup": "定稿同数据（三栏）",
    "real-categories": "线上全部池类型（含特殊寻访、未识别池）",
    "no-rerun": "无重构记录（两栏）",
    "rerun-left": "重构栏在左（gacha_rerun_side: left）",
    "single-pool": "只有一个卡池",
    "heavy": "重度账号（多池多六星，分页）",
    "long-names": "超长昵称 / 卡池名 / 物品名",
    "missing-art": "立绘与图标全部缺失",
    "sparse": "新号：只抽了几十抽、未出六星",
    "standard-hidden": "隐藏基础寻访（gacha_show_standard: false）",
    "partial": "部分卡池同步失败 + 小黑盒补齐",
    "empty": "没有任何抽卡记录",
}


# ============================================================ art


@dataclass
class Art:
    root: Path
    missing: bool = False

    def _real(self, names: list[str]) -> str:
        if self.missing:
            return ""
        for name in names:
            path = self.root / "icons" / name
            if path.is_file():
                return str(path)
        return ""

    def icon(self, item_id: str, item_type: str) -> str:
        if item_type == "角色":
            found = self._real([f"charremote_{item_id}.png", f"char_{item_id}.png"])
            pool = sorted(self.root.glob("icons/char_chr_*.png"))
        else:
            found = self._real([f"item_{item_id}.png", f"{item_id}.png"])
            pool = sorted(self.root.glob("icons/wpn_*.png"))
        if found or self.missing or not pool:
            return found
        return str(pool[zlib.crc32(item_id.encode()) % len(pool)])

    def bust(self, item_id: str) -> str:
        if self.missing:
            return ""
        real = item_id if item_id in BUSTS else BUSTS[zlib.crc32(item_id.encode()) % len(BUSTS)]
        path = self.root / "banners" / f"banner_bust_v2_{real}.webp"
        return str(path) if path.is_file() else ""

    def keepsake(self, item_id: str) -> str:
        if self.missing:
            return ""
        real = item_id if item_id in BUSTS else BUSTS[zlib.crc32(item_id.encode()) % len(BUSTS)]
        path = self.root / "banners" / f"keepsake_v1_item_charpotentialup_{real}.png"
        return str(path) if path.is_file() else ""


# ============================================================ synthetic records (the old preview's generator)


@dataclass
class PoolPlan:
    pool_id: str
    name: str
    pool_type: str          # 角色：官方枚举；武器：weapon
    item_type: str
    paid: int               # 角色：付费抽数；武器：申领次数（每次 10 抽）
    days: int
    up_id: str = ""
    version: int = 0
    series: str = ""        # 重构寻访：系列状态键（加急招募按系列累计 30/60/90）
    ups: tuple[str, ...] = ()   # 联合池的多个 UP


@dataclass
class Synth:
    seed: int
    art: Art
    records: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    keepsakes: dict = field(default_factory=dict)
    rules: dict = field(default_factory=dict)
    banners: dict = field(default_factory=dict)
    chains: Counter = field(default_factory=Counter)
    series_paid: Counter = field(default_factory=Counter)
    series_rush: dict = field(default_factory=dict)
    seq: int = 0

    def __post_init__(self):
        self.rng = random.Random(self.seed)
        # The design's generator keys the standard six-stars chr_std_{i} / wpn_std_{i} with real names and icons.
        for index, (item_id, name) in enumerate(STD_CHARS.items()):
            self.metadata[f"chr_std_{index}"] = GachaItemMetadata(item_id, name, 6, "角色",
                                                                  icon_path=self.art.icon(item_id, "角色"))
        for index, (item_id, name) in enumerate(STD_WEAPONS.items()):
            self.metadata[f"wpn_std_{index}"] = GachaItemMetadata(item_id, name, 6, "武器",
                                                                  icon_path=self.art.icon(item_id, "武器"))

    def item(self, item_id: str, name: str, item_type: str) -> str:
        if item_id not in self.metadata:
            self.metadata[item_id] = GachaItemMetadata(item_id, name, 6, item_type,
                                                       icon_path=self.art.icon(item_id, item_type))
        return item_id

    def up(self, item_id: str, name: str, item_type: str, *, keepsake: bool = True) -> str:
        self.item(item_id, name, item_type)
        if item_type == "角色" and keepsake and item_id not in self.keepsakes:
            self.keepsakes[item_id] = GachaItemMetadata(f"item_charpotentialup_{item_id}", f"{name}的信物", 6, "信物",
                                                        icon_path=self.art.keepsake(item_id))
        return item_id

    def _add(self, plan: PoolPlan, ts: int, item_id: str, rarity: int, *, free: bool = False) -> None:
        self.seq += 1
        name = self.metadata[item_id].name if item_id in self.metadata else ("五星" if rarity == 5 else "四星")
        self.records.append(GachaRecord(
            "100000001234", "1", plan.pool_id, plan.name, plan.pool_type, str(self.seq), ts,
            item_id, name, rarity, plan.item_type, is_free=free, pool_version=plan.version,
        ))

    def _register(self, plan: PoolPlan) -> None:
        ups = plan.ups or ((plan.up_id,) if plan.up_id else ())
        if not ups:
            return
        self.rules[plan.pool_id] = GachaPoolRule(plan.pool_id, ups, 0, plan.name)
        # 线上 prepare_pool_banners：凡有 UP 的池都配横幅（角色 = 立绘裁切，武器 = 物品大图标）
        banners = []
        for up in ups:
            meta = self.metadata[up]
            image = self.art.bust(up) if plan.item_type == "角色" else meta.icon_path
            if image:
                banners.append(GachaPoolBanner(up, meta.name, plan.item_type, image))
        if banners:
            self.banners[plan.pool_id] = tuple(banners)

    def timeline(self, plans: list[PoolPlan], *, end: datetime = NOW, gap_days: int = 2) -> None:
        """按给定顺序（旧 → 新）生成；最后一个池结束于 end，之前的池依次往前排，互不重叠。"""
        windows = []
        cursor = end
        for plan in reversed(plans):
            windows.append((plan, cursor - timedelta(days=plan.days), cursor))
            cursor -= timedelta(days=plan.days + gap_days)
        for plan, start, stop in reversed(windows):
            self._register(plan)
            if plan.item_type == "武器":
                self._weapon(plan, start, stop)
            else:
                self._character(plan, start, stop)

    def _character(self, plan: PoolPlan, start: datetime, stop: datetime) -> None:
        family = {SPECIAL: "special", RERUN: "rerun", STANDARD: "standard"}.get(plan.pool_type, plan.pool_id)
        batches = max(1, (plan.paid + 9) // 10)
        step = max(60, int((stop - start).total_seconds() // (batches + 4)))
        ts = int(start.timestamp())
        position = 0
        got_up = False
        pool_six = False
        free_ten_done = False
        while position < plan.paid:
            for _ in range(min(10, plan.paid - position)):
                position += 1
                self.chains[family] += 1
                since = self.chains[family]
                rate = 1.0 if since >= 80 else 0.008 + max(0, since - 65) * 0.06
                forced_up = bool(plan.up_id) and not got_up and position == 120
                beginner_guarantee = plan.pool_type == BEGINNER and position == 40 and not pool_six
                six = forced_up or beginner_guarantee or self.rng.random() < rate
                if six:
                    is_up = bool(plan.up_id) and (forced_up or self.rng.random() < 0.5)
                    got_up = got_up or is_up
                    pool_six = True
                    item_id = plan.up_id if is_up else f"chr_std_{self.rng.randrange(len(STD_CHARS))}"
                    self.chains[family] = 0
                    self._add(plan, ts, item_id, 6)
                else:
                    rarity = 5 if self.rng.random() < 0.08 else 4
                    self._add(plan, ts, f"filler_{rarity}", rarity)
            ts += step
            if plan.pool_type == SPECIAL and not free_ten_done and position >= 30:
                self._free_ten(plan, ts, up_rate=0.02)
                free_ten_done = True
                ts += step
            if plan.series:
                total = self.series_paid[plan.series] + position
                granted = self.series_rush.setdefault(plan.series, set())
                for threshold in (30, 60, 90):
                    if total >= threshold and threshold not in granted:
                        granted.add(threshold)
                        self._free_ten(plan, ts, up_rate=0.04)
                        ts += step
        if plan.series:
            self.series_paid[plan.series] += plan.paid

    def _free_ten(self, plan: PoolPlan, ts: int, *, up_rate: float) -> None:
        for _ in range(10):
            if self.rng.random() < up_rate:
                item_id = plan.up_id if plan.up_id and self.rng.random() < 0.5 else \
                    f"chr_std_{self.rng.randrange(len(STD_CHARS))}"
                self._add(plan, ts, item_id, 6, free=True)
            else:
                self._add(plan, ts, "filler_4", 4, free=True)

    def _weapon(self, plan: PoolPlan, start: datetime, stop: datetime) -> None:
        step = max(60, int((stop - start).total_seconds() // (plan.paid + 2)))
        ts = int(start.timestamp())
        position = 0
        got_up = False
        dry = 0
        for _ in range(plan.paid):
            batch_six = False
            for slot in range(10):
                position += 1
                forced_up = bool(plan.up_id) and not got_up and position == 80
                six = forced_up or self.rng.random() < 0.04 or (dry == 3 and slot == 9 and not batch_six)
                if six:
                    is_up = bool(plan.up_id) and (forced_up or self.rng.random() < 0.5)
                    got_up = got_up or is_up
                    item_id = plan.up_id if is_up else f"wpn_std_{self.rng.randrange(len(STD_WEAPONS))}"
                    batch_six = True
                    self._add(plan, ts, item_id, 6)
                else:
                    self._add(plan, ts, "filler_w", 5 if self.rng.random() < 0.1 else 4)
            dry = 0 if batch_six else dry + 1
            ts += step


def _char(pool_id, name, pool_type, paid, days, up="", **kwargs) -> PoolPlan:
    return PoolPlan(pool_id, name, pool_type, "角色", paid, days, up, **kwargs)


def _weapon(pool_id, name, claims, days, up="", **kwargs) -> PoolPlan:
    return PoolPlan(pool_id, name, "weapon", "武器", claims, days, up, **kwargs)


# ============================================================ accounts


def _design_account(synth: Synth) -> None:
    """style_audit render_c_gacha_real.build: real pools and UPs of AKEData 1.6.4."""
    mh = synth.up("chr_0037_minghe", "明河", "角色")
    js = synth.up("chr_0036_jsspsi", "祀", "角色")
    ty = synth.up("chr_0034_typhoea", "提弗洛斯", "角色")
    yv = synth.up("chr_0017_yvonne", "伊冯", "角色")
    hy = synth.up("wpn_sword_0025", "唤月", "武器")
    art = synth.up("wpn_pistol_0010", "艺术暴君", "武器")
    hl = synth.up("wpn_claym_0013", "赫拉芬格", "武器")
    synth.timeline([
        _char("special_1_5_1", "冬猎", SPECIAL, 140, 9, ty),
        _char("special_1_6_1", "万物更新", SPECIAL, 75, 2, js),
        _char("special_1_6_2", "烟火邀星河", SPECIAL, 132, 6, mh),
    ])
    synth.timeline([_char("rerun_chr_yvonne", "绚丽异彩", RERUN, 64, 5, yv, version=1, series="rr")])
    synth.timeline([_char("beginner", "启程寻访", BEGINNER, 40, 1)], end=NOW - timedelta(days=38))
    synth.timeline([_char("standard", "基础寻访", STANDARD, 210, 25)], end=NOW - timedelta(days=3))
    synth.timeline([
        _weapon("weaponbox_constant_1", "坚冰申领", 3, 3, hl),
        _weapon("rerun_wpn_yvonne", "点绘申领", 11, 4, art, version=1),
        _weapon("weaponbox_1_6_2", "月映申领", 6, 1, hy),
    ])


def _no_rerun_account(synth: Synth) -> None:
    a = synth.up("chr_0037_minghe", "明河", "角色")
    b = synth.up("chr_0036_jsspsi", "祀", "角色")
    wa = synth.up("wpn_sword_0025", "唤月", "武器")
    wb = synth.up("wpn_claym_0013", "赫拉芬格", "武器")
    synth.timeline([
        _char("special_1_6_1", "万物更新", SPECIAL, 160, 8, b),
        _char("special_1_6_2", "烟火邀星河", SPECIAL, 96, 6, a),
    ])
    synth.timeline([_char("joint_1_2_2", "辉光庆典", JOINT, 60, 6, synth.up("chr_0016_laevat", "莱万汀", "角色",
                                                                           keepsake=False))],
                   end=NOW - timedelta(days=20))
    synth.timeline([_char("beginner", "启程寻访", BEGINNER, 40, 1)], end=NOW - timedelta(days=40))
    synth.timeline([_char("standard", "基础寻访", STANDARD, 150, 25)], end=NOW - timedelta(days=3))
    synth.timeline([
        _weapon("weaponbox_constant_1", "坚冰申领", 4, 3),
        _weapon("weaponbox_1_6_1", "熔铸申领", 5, 2, wb),
        _weapon("weaponbox_1_6_2", "月映申领", 7, 2, wa),
    ])


def _real_categories_account(synth: Synth) -> None:
    """Every pool kind production knows, with real names where AKEData has them: 特许（当期 + 历史）、重构（当期，
    含加急招募）、特殊寻访（两名 UP）、基础、启程、限时 / 点绘 / 常驻申领，加一个识别不了的池。"""
    _design_account(synth)
    laevat = synth.up("chr_0016_laevat", "莱万汀", "角色", keepsake=False)
    aglina = synth.up("chr_0013_aglina", "洁尔佩塔", "角色", keepsake=False)
    synth.timeline([_char("joint_1_2_2", "辉光庆典", JOINT, 90, 6, laevat, ups=(laevat, aglina))],
                   end=NOW - timedelta(days=60))
    synth.timeline([_char("mystery_pool_x", "神秘寻访", "E_CharacterGachaPoolType_Mystery", 30, 2)],
                   end=NOW - timedelta(days=70))


def _heavy_account(synth: Synth) -> str:
    rng = random.Random(98)
    cur = synth.up("chr_0037_minghe", "明河", "角色")
    special = [_char("special_long", "特许寻访·熔火灼痕", SPECIAL, 860, 18, synth.up("chr_0016_laevat", "莱万汀", "角色"))]
    special += [
        _char(f"special_h{index:02d}", f"特许寻访·历史{index:02d}", SPECIAL, count * 62, 18,
              synth.up(f"chr_up_{index:02d}", f"历史UP角色{index:02d}", "角色"))
        for index, count in enumerate((13, 12, 12, 11, 11, 10, 10, 10, 10, 10), start=2)
    ]
    special.append(_char("special_1_6_2", "烟火邀星河", SPECIAL, 1180, 20, cur))
    synth.timeline(special)
    yv = synth.up("chr_0017_yvonne", "伊冯", "角色")
    synth.timeline([
        _char("rerun_chr_yvonne", "绚丽异彩", RERUN, 150, 6, yv, version=1, series="rr"),
        _char("rerun_chr_tangtang", "示例重构·流光回响", RERUN, 190, 10,
              synth.up("chr_0027_tangtang", "汤汤", "角色"), version=1, series="r1"),
        _char("rerun_chr_yvonne", "绚丽异彩", RERUN, 380, 6, yv, version=2, series="rr"),
    ])
    synth.timeline([_char("joint_glow", "辉光庆典", JOINT, 120, 8, synth.up("chr_0013_aglina", "洁尔佩塔", "角色",
                                                                           keepsake=False))],
                   end=NOW - timedelta(days=120))
    synth.timeline([_char("standard", "基础寻访", STANDARD, 46 * 62, 300)], end=NOW - timedelta(days=2))
    synth.timeline([_char("beginner", "启程寻访", BEGINNER, 40, 1)], end=NOW - timedelta(days=314))
    art = synth.up("wpn_pistol_0010", "艺术暴君", "武器")
    weapons = [
        _weapon(f"weaponbox_h{index:02d}", f"武库申领·历史{index:02d}", rng.randint(22, 32), 15,
                synth.up(f"wpn_up_{index:02d}", f"历史UP武器{index:02d}", "武器"))
        for index in range(1, 11)
    ]
    weapons += [
        _weapon("weaponbox_constant_1", "坚冰申领", 10, 30, synth.up("wpn_claym_0013", "赫拉芬格", "武器")),
        _weapon("rerun_wpn_yvonne", "点绘申领", 12, 5, art, version=1),
        _weapon("rerun_wpn_yvonne", "点绘申领", 28, 5, art, version=2),
        _weapon("weaponbox_1_6_2", "月映申领", 36, 20, synth.up("wpn_sword_0025", "唤月", "武器")),
    ]
    synth.timeline(weapons)
    return "重度测试账号"


def _long_names_account(synth: Synth) -> str:
    a = synth.up("chr_0037_minghe", "明河·超长名字用来测试一行放不下的情况", "角色")
    synth.metadata["chr_std_0"] = replace(synth.metadata["chr_std_0"], name="余烬与很长很长很长很长的称号")
    synth.metadata["wpn_std_3"] = replace(synth.metadata["wpn_std_3"], name="昔日精品·超长武器名称测试")
    wa = synth.up("wpn_sword_0025", "唤月·非常非常长的武器名称", "武器")
    synth.timeline([
        _char("special_1_6_1", "特许寻访·名字非常非常长的历史卡池用于换行测试再长一点", SPECIAL, 140, 9,
              synth.up("chr_0036_jsspsi", "祀", "角色")),
        _char("special_1_6_2", "烟火邀星河·特别长的当期卡池名称用于测试", SPECIAL, 132, 6, a),
    ])
    synth.timeline([_char("rerun_chr_yvonne", "绚丽异彩·重构寻访名字也很长很长很长", RERUN, 95, 5,
                          synth.up("chr_0017_yvonne", "伊冯", "角色"), version=1, series="rr")])
    synth.timeline([_char("standard", "基础寻访", STANDARD, 120, 25)], end=NOW - timedelta(days=3))
    synth.timeline([_weapon("weaponbox_1_6_2", "月映申领·超长名称的限时武器申领卡池测试", 9, 3, wa)])
    return "很长的终末地角色昵称用于布局测试再长一点点"


def _sparse_account(synth: Synth) -> str:
    a = synth.up("chr_0037_minghe", "明河", "角色")
    synth.timeline([_char("beginner", "启程寻访", BEGINNER, 10, 1)], end=NOW - timedelta(days=1))
    synth.timeline([_char("special_1_6_2", "烟火邀星河", SPECIAL, 25, 1, a)])
    synth.records = [
        record if record.rarity < 6 else GachaRecord(
            record.role_id, record.server_id, record.pool_id, record.pool_name, record.pool_type,
            record.seq_id, record.gacha_ts, "filler_4", "四星", 4, record.item_type,
            is_free=record.is_free, pool_version=record.pool_version,
        )
        for record in synth.records
    ]
    return "示例新玩家"


def _single_pool_account(synth: Synth) -> str:
    synth.timeline([_char("special_1_6_2", "烟火邀星河", SPECIAL, 132, 6, synth.up("chr_0037_minghe", "明河", "角色"))])
    return "示例玩家"


def build_case(name: str, art_dir: Path):
    art = Art(art_dir, missing=name == "missing-art")
    synth = Synth(20261001, art)
    nickname = "示例玩家"
    show_standard = name != "standard-hidden"
    if name in ("mockup", "rerun-left", "missing-art", "standard-hidden", "partial", "empty"):
        _design_account(synth)
    elif name == "real-categories":
        _real_categories_account(synth)
    elif name == "no-rerun":
        synth = Synth(20261003, art)
        _no_rerun_account(synth)
        nickname = "示例无重构玩家"
    elif name == "heavy":
        nickname = _heavy_account(synth)
    elif name == "long-names":
        nickname = _long_names_account(synth)
    elif name == "sparse":
        synth = Synth(20261002, art)
        nickname = _sparse_account(synth)
    elif name == "single-pool":
        nickname = _single_pool_account(synth)
    else:
        raise ValueError(name)
    if name == "empty":
        synth.records = []
    role = EndfieldRole(1, 1, "preview", "preview", "100000001234", "1", nickname, "示例服务器", True)
    synced = int(NOW.timestamp())
    states = [SyncState(role.role_id, role.server_id, stream, last_sync_at=synced)
              for stream in (f"char:{SPECIAL}", f"char:{RERUN}", f"char:{JOINT}", f"char:{STANDARD}",
                             f"char:{BEGINNER}", "weapon:all")]
    analysis = service.build_gacha_analysis(role, synth.records, states, synth.metadata, synth.rules,
                                            keepsake_metadata=synth.keepsakes, pool_banners=synth.banners,
                                            show_standard=show_standard)
    if name == "partial":
        pools = tuple(replace(pool, sync_error="接口超时") if pool.name == "启程寻访" else
                      replace(pool, history_missing_count=40, recorded_total=pool.total - 40)
                      if pool.name == "基础寻访" else pool for pool in analysis.pools)
        analysis = replace(analysis, pools=pools, errors=("启程寻访：接口超时",), complete=False,
                           xhh_imported_at=synced - 86400, history_missing_count=40,
                           recorded_total=analysis.total - 40)
    return analysis


# ============================================================ render


def _png_size(content: bytes) -> tuple[int, int]:
    return int.from_bytes(content[16:20], "big"), int.from_bytes(content[20:24], "big")


async def render_case(name: str, args) -> dict:
    analysis = build_case(name, args.art_dir)
    started = perf_counter()
    with settings.override({"plugins": {"plugins.endfield": {
        "gacha_rerun_side": "left" if name == "rerun-left" else "right",
    }}}):
        pages = await asyncio.to_thread(card.gacha_pages, analysis, uid=analysis.role.masked_uid)
    built = perf_counter() - started
    for stale in [*args.output_dir.glob(f"{name}.png"), *args.output_dir.glob(f"{name}-[0-9]*.png")]:
        stale.unlink()
    report: dict = {"title": CASES[name], "columns": pages.info["columns"], "pages": [], "build_s": round(built, 3),
                    "level": pages.info.get("level")}
    from afterglow_frame.client import _render_body

    for index, (document, predicted) in enumerate(zip(pages.documents, pages.heights), start=1):
        profile = card.ef.profile(card.WIDTH, card.PADDING, card.PIXEL_RATIO)
        body = _render_body(document, theme=card.ef.theme(), profile=profile,
                            width=None, pixel_ratio=None, intent_labels=None, describe_intent=None)
        tick = perf_counter()
        png = await card.ef.render(document, width=card.WIDTH, padding=card.PADDING, pixel_ratio=card.PIXEL_RATIO,
                                   label=f"preview {name} {index}")
        elapsed = perf_counter() - tick
        stem = name if len(pages.documents) == 1 else f"{name}-{index}"
        (args.output_dir / f"{stem}.png").write_bytes(png)
        width, height = _png_size(png)
        report["pages"].append({"file": f"{stem}.png", "size": [width, height],
                                "predicted": round(predicted * card.PIXEL_RATIO),
                                "requestBytes": len(body), "pngBytes": len(png), "render_s": round(elapsed, 3)})
    return report


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/gacha-analysis-card")
    parser.add_argument("--art-dir", type=Path, default=ROOT / "output/gacha-analysis-real-art")
    parser.add_argument("--cases", nargs="*", choices=list(CASES), default=list(CASES))
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reports = {}
    try:
        for name in args.cases:
            reports[name] = await render_case(name, args)
            print(f"{name}: " + ", ".join(
                f"{page['size'][0]}x{page['size'][1]} (predicted {page['predicted']}, "
                f"{page['requestBytes'] / 1024:.0f} KiB, {page['render_s']:.2f}s)" for page in reports[name]["pages"]))
    finally:
        await close_render_client()
    path = args.output_dir / "validation.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    previous.update(reports)
    path.write_text(json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
