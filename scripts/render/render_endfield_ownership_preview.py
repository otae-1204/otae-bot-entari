"""Render synthetic Endfield ownership cards (/ef 持有率) offline, without credentials or the account store.

Usage: .venv/bin/python scripts/render/render_endfield_ownership_preview.py [--only CASE] [--agg prod_agg.json]
Outputs PNGs (``<case>-<page>.png``) and a size report under output/ownership-card. Needs the render-server
(otae.render.url, see docs/operations/render_server.md).

"mockup" has the data of the approved design (style_audit render_b_ownership_prod.py: a read-only aggregate of
operator counts and the per-sample 6★ distribution, 国服 only, from ``--agg``; without the file a synthetic
aggregate of the same shape); "real-categories" goes through the statistics code itself (service._build_segment on
synthetic rosters of two servers: professions in the service's order, an observed operator without a name, art or
rarity, a new 6★ the catalog only knows by its observed name); the others are edge cases. Avatars are the
style_audit AKEData icons when that folder exists, else initials. No network.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import io
import json
import random
import sys
import types
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_ownership_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
service = importlib.import_module(f"{PACKAGE}.ownership.service")
store = importlib.import_module(f"{PACKAGE}.account.store")
card = importlib.import_module(f"{PACKAGE}.rendering.ownership")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AGG = Path("/home/otae/style_audit/prod/prod_agg.json")
ICONS = Path("/home/otae/style_audit/akedata/b_real/icons")
#: The design's clock: 快照更新 2026-11-18 14:18 (local time of the machine that drew it).
NOW = 1795011480
ORDER = card.BUCKET_ORDER


# --- data ---------------------------------------------------------------------------------------------------------


#: AKEData 1.6 CharProfessionTable.sortId, what the catalog stores as profession_order.
PROFESSION_ORDER = {"近卫": 1, "术师": 2, "突击": 3, "先锋": 4, "重装": 5, "辅助": 6}


def synthetic_agg() -> dict:
    """An aggregate shaped like prod_agg.json when the style_audit file is not there."""
    rng = random.Random(20261118)
    roster = [("chr_0013_aglina", "艾尔黛拉", 6, "辅助"), ("chr_0010_pograni", "骏卫", 6, "先锋"),
              ("chr_0015_lifeng", "黎风", 6, "近卫"), ("chr_0009_azrila", "余烬", 6, "重装"),
              ("chr_0016_laevat", "莱万汀", 6, "突击"), ("chr_0002_endminm", "管理员·男", 6, "近卫"),
              ("chr_0003_endminf", "管理员·女", 6, "近卫"), ("chr_0021_xx", "明河", 6, "近卫"),
              ("chr_0004_pelica", "佩丽卡", 5, "术师"), ("chr_0005_chen", "陈千语", 5, "近卫"),
              ("chr_0006_wolfgd", "狼卫", 5, "术师"), ("chr_0020_x", "秋栗", 4, "辅助")]
    n = 418
    catalog, hist = {}, {}
    for sort, (src, name, rarity, prof) in enumerate(roster):
        key = hashlib.md5(src.encode()).hexdigest()
        catalog[key] = {"name": name, "rarity": rarity, "prof": prof, "src": src, "sort": sort}
        owned = int(n * rng.uniform(0.6, 1.0))
        cuts = sorted(rng.sample(range(owned), 5))
        hist[f"cn|{key}"] = {str(level): b - a for level, (a, b) in enumerate(zip([0, *cuts], [*cuts, owned]))}
    return {"samples": {"cn": n}, "catalog": catalog, "hist": hist,
            "own_hist": {"cn": {"six": {"0": 3, "2": 20, "3": 70, "4": 120, "5": 205},
                                "lim": {"0": 10, "1": 120, "2": 288}}}}


def load_agg(path: Path | None) -> dict:
    path = path or AGG
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else synthetic_agg()


def summarize(kind: str, operators, sample_count: int):
    """CollectionSummary rows in first-seen order, as the design's generator made them."""
    groups: dict[str, list] = {}
    for operator in operators:
        groups.setdefault(operator.profession if kind == "profession" else str(operator.rarity), []).append(operator)
    return tuple(
        service.CollectionSummary(kind, label, len(items), sum(item.owned_count for item in items),
                                  sample_count * len(items),
                                  sum(item.owned_count for item in items) / (sample_count * len(items))
                                  if sample_count else None)
        for label, items in groups.items())


def make_operator(key, source_id, name, rarity, profession, sort, counts: dict[str, int], n: int):
    owned = sum(counts.get(level, 0) for level in ORDER if level != "unowned")
    full = {**dict.fromkeys(ORDER, 0), **counts, "unowned": n - owned}
    return service.OperatorOwnership(
        key, source_id, name, rarity, profession, sort, owned, n, owned / n if n else None,
        tuple(service.PotentialBucket(level, level, full[level], full[level] / n if n else None) for level in ORDER))


def mockup_segment(agg: dict, region: str = "cn") -> object:
    n = agg["samples"]["cn"]
    operators = []
    for key, entry in agg["catalog"].items():
        counts = dict.fromkeys(ORDER, 0)
        for level, count in agg["hist"].get(f"cn|{key}", {}).items():
            counts["unknown" if level == "u" else f"potential_{min(int(level), 5)}"] += count
        operators.append(make_operator(key, entry["src"], entry["name"], entry["rarity"], entry["prof"],
                                       entry["sort"], counts, n))
    operators.sort(key=lambda item: (-item.rarity, -item.owned_count, item.sort_order))
    distributions = []
    for key, label in service.HOLDING_GROUPS:
        keys = tuple(item.operator_key for item in operators
                     if service.holding_group(key, item.rarity, item.source_id, item.name))
        counts = agg["own_hist"]["cn"]["six" if key == "six_star" else "lim"]
        distributions.append(service.HoldingDistribution(
            key, label, keys, tuple(counts.get(str(owned), 0) for owned in range(len(keys) + 1))))
    return service.OwnershipStatsSegment(region, n, n, 0, tuple(operators), summarize("profession", operators, n),
                                         summarize("rarity", operators, n), tuple(distributions))


def empty_segment(region: str, eligible: int = 0):
    return service.OwnershipStatsSegment(region, eligible, 0, eligible, (), (), ())


def report_of(*segments, scope="global", **overrides):
    values = {"scope": scope, "generated_at": NOW, "catalog_version": "v20261112",
              "snapshot_updated_at": NOW - 3600, "segments": segments, "refresh": None}
    values.update(overrides)
    return service.OwnershipStatsReport(**values)


def mockup(agg: dict):
    """The design: 国服 only; the total equals it, 亚服 has no binding."""
    cn = mockup_segment(agg)
    return report_of(replace(cn, region="all"), cn, empty_segment("asia"))


def real_categories(agg: dict):
    """Through the statistics code: rosters drawn from the aggregate's rates for 60 国服 and 12 亚服 roles; the catalog
    as the store keeps it (professions sorted by the service), an observed operator without name or rarity, and a
    new 6★ known only by its observed name (counts as non-permanent)."""
    rng = random.Random(7)
    n = agg["samples"]["cn"]
    entries = [store.OperatorCatalogEntry(key, entry["src"], entry["name"], entry["rarity"], entry["prof"],
                                          entry["sort"], profession_order=PROFESSION_ORDER.get(entry["prof"], -1))
               for key, entry in agg["catalog"].items()]
    entries.append(store.OperatorCatalogEntry("observed-a", "", "未知干员", 0, "未知职业", 1_000_000, source="observed"))
    entries.append(store.OperatorCatalogEntry("observed-b", "chr_0099_newsix", "新六星", 6, "术师", 1_000_000,
                                              source="observed", available_cn=False))
    weights = {}
    for key in agg["catalog"]:
        hist = agg["hist"].get(f"cn|{key}", {})
        weights[key] = (sum(hist.values()) / n, [hist.get(str(level), 0) + 0.01 for level in range(6)])

    def roster(asia: bool):
        members = []
        for key, (rate, levels) in weights.items():
            if rng.random() < (rate * (0.8 if asia else 1)):
                level = rng.choices(range(6), levels)[0] if rng.random() > 0.02 else None
                members.append(store.OperatorSnapshotMember(key, level))
        if rng.random() < 0.3:
            members.append(store.OperatorSnapshotMember("observed-a", None))
        if asia and rng.random() < 0.5:
            members.append(store.OperatorSnapshotMember("observed-b", rng.randrange(3)))
        return members

    valid, regions = {}, {}
    for index in range(72):
        asia = index >= 60
        key = ("asia" if asia else "1", f"role-{index}")
        members = roster(asia)
        valid[key] = store.OperatorRosterSnapshot(key[1], key[0], "asia" if asia else "cn", NOW, NOW, NOW, "",
                                                  len(members), members=tuple(members))
        regions[key] = "asia" if asia else "cn"
    stale = {("1", "stale-1"): "cn", ("1", "stale-2"): "cn", ("asia", "stale-3"): "asia"}
    regions.update(stale)
    keys = set(regions)
    segments = tuple(service._build_segment(region, {key for key in keys if region == "all" or regions[key] == region},
                                            valid, entries) for region in ("all", "cn", "asia"))
    return report_of(*segments)


def without_distribution(report):
    return replace(report, segments=tuple(replace(segment, holding_distributions=()) for segment in report.segments))


def tiny(agg: dict):
    """Three samples: whole-sample steps, columns of 33 % and 0."""
    entries = [store.OperatorCatalogEntry(key, entry["src"], entry["name"], entry["rarity"], entry["prof"],
                                          entry["sort"], profession_order=PROFESSION_ORDER.get(entry["prof"], -1))
               for key, entry in agg["catalog"].items()]
    rng = random.Random(3)
    valid = {}
    for index in range(3):
        members = tuple(store.OperatorSnapshotMember(entry.operator_key, rng.randrange(6))
                        for entry in entries if rng.random() < 0.75)
        valid[("1", f"t{index}")] = store.OperatorRosterSnapshot(f"t{index}", "1", "cn", NOW, NOW, NOW, "",
                                                                 len(members), members=members)
    eligible = set(valid) | {("1", "gone")}
    segments = (service._build_segment("all", eligible, valid, entries),
                service._build_segment("cn", eligible, valid, entries),
                service._build_segment("asia", set(), valid, entries))
    return report_of(*segments, scope="group")


def with_operators(report, extra):
    """Each segment with extra operators added (and re-sorted), the summaries kept."""
    def grow(segment):
        if not segment.valid_sample_count:
            return segment
        n = segment.valid_sample_count
        added = [make_operator(*item[:6], item[6], n) for item in extra]
        operators = sorted((*segment.operators, *added), key=lambda item: (-item.rarity, -item.owned_count,
                                                                           item.sort_order))
        distributions = tuple(
            replace(item, operator_keys=item.operator_keys + tuple(
                op.operator_key for op in added if service.holding_group(item.key, op.rarity, op.source_id, op.name)),
                holders=item.holders + (0,) * sum(
                    1 for op in added if service.holding_group(item.key, op.rarity, op.source_id, op.name)))
            for item in segment.holding_distributions)
        return replace(segment, operators=tuple(operators), holding_distributions=distributions)

    return replace(report, segments=tuple(grow(segment) for segment in report.segments))


def renamed(report, names: dict[str, tuple[str, str]]):
    def change(segment):
        return replace(segment, operators=tuple(
            replace(op, name=names[op.name][0], profession=names[op.name][1]) if op.name in names else op
            for op in segment.operators))

    return replace(report, segments=tuple(change(segment) for segment in report.segments))


def shortening(agg: dict):
    """Bars that make the labels shorten: thin segments everywhere, an 未知 share (stripes), a 100 % 0潜."""
    base = mockup(agg)
    n = base.segments[1].valid_sample_count
    extra = [
        ("short-a", "", "碎段甲", 6, "术师", 900, {"potential_0": 30, "potential_1": 25, "potential_2": 20,
                                                 "potential_3": 22, "potential_4": 18, "potential_5": 21,
                                                 "unknown": 40}),
        ("short-b", "", "碎段乙", 6, "先锋", 901, {"potential_0": n - 60, "potential_5": 14, "unknown": 9}),
        ("short-c", "", "满员零潜", 6, "辅助", 902, {"potential_0": n}),
        ("short-d", "", "全是未知", 6, "重装", 903, {"unknown": 210}),
    ]
    return with_operators(base, extra)


def many(agg: dict):
    """75 6★ rows: the list goes on over two pages."""
    base = mockup(agg)
    n = base.segments[1].valid_sample_count
    rng = random.Random(9)
    extra = []
    for index in range(55):
        owned = rng.randrange(n)
        cuts = sorted(rng.sample(range(owned + 1), 5))
        counts = {f"potential_{level}": b - a for level, (a, b) in enumerate(zip([0, *cuts], [*cuts, owned]))}
        extra.append((f"many-{index}", "", f"测试干员{index + 1:02d}", 6, "术师", 1000 + index, counts))
    return with_operators(base, extra)


def avatar_contents(report) -> dict[str, bytes]:
    contents = {}
    for segment in report.segments:
        for operator in segment.operators:
            url = card.operator_avatar_url(operator)
            path = ICONS / f"char_{operator.source_id}.png"
            if url and path.exists():
                contents[url] = path.read_bytes()
    return contents


def cases(agg: dict) -> dict:
    base = mockup(agg)
    return {
        "mockup": base,
        "real-categories": real_categories(agg),
        "two-servers": report_of(*mockup_segments_two(agg)),
        "tiny-sample": tiny(agg),
        "old-stats": without_distribution(base),
        "missing-avatars": base,
        "long-names": renamed(base, {"艾尔黛拉": ("一个名字特别特别长的干员", "辅助"),
                                     "佩丽卡": ("名字很长很长的五星干员", "术师"),
                                     "明河": ("明河·长长长长长长名字", "近卫")}),
        "new-operator": with_operators(base, [("new-6", "", "新干员", 6, "术师", 999, {}),
                                              ("new-5", "", "新五星", 5, "突击", 998, {})]),
        "bar-shortening": shortening(agg),
        "empty": report_of(empty_segment("all", 5), empty_segment("cn", 5), empty_segment("asia"),
                           snapshot_updated_at=None),
        "many": many(agg),
    }


def mockup_segments_two(agg: dict):
    """The design's 国服 next to a small 亚服 (37 samples, scaled counts): uneven columns side by side."""
    cn = mockup_segment(agg)
    rng = random.Random(11)
    m = 37

    def scale(op):
        counts = {bucket.key: bucket.count for bucket in op.potential_buckets if bucket.key != "unowned"}
        scaled = {key: int(count * m / cn.valid_sample_count + rng.random()) for key, count in counts.items()}
        return make_operator(op.operator_key, op.source_id, op.name, op.rarity, op.profession, op.sort_order,
                             scaled, m)

    asia_ops = sorted((scale(op) for op in cn.operators), key=lambda item: (-item.rarity, -item.owned_count,
                                                                             item.sort_order))
    asia = service.OwnershipStatsSegment(
        "asia", m + 2, m, 2, tuple(asia_ops), summarize("profession", asia_ops, m), summarize("rarity", asia_ops, m),
        tuple(replace(item, holders=tuple(round(count * m / cn.valid_sample_count) for count in item.holders))
              for item in cn.holding_distributions))
    total_n = cn.valid_sample_count + m
    total_ops = []
    for op in cn.operators:
        other = next(item for item in asia_ops if item.operator_key == op.operator_key)
        counts = {bucket.key: bucket.count for bucket in op.potential_buckets if bucket.key != "unowned"}
        for bucket in other.potential_buckets:
            if bucket.key != "unowned":
                counts[bucket.key] += bucket.count
        total_ops.append(make_operator(op.operator_key, op.source_id, op.name, op.rarity, op.profession,
                                       op.sort_order, counts, total_n))
    total_ops.sort(key=lambda item: (-item.rarity, -item.owned_count, item.sort_order))
    total = service.OwnershipStatsSegment(
        "all", total_n + 2, total_n, 2, tuple(total_ops), summarize("profession", total_ops, total_n),
        summarize("rarity", total_ops, total_n),
        tuple(replace(a, holders=tuple(x + y for x, y in zip(a.holders, b.holders)))
              for a, b in zip(cn.holding_distributions, asia.holding_distributions)))
    return total, cn, asia


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/ownership-card")
    parser.add_argument("--only", help="render just this case")
    parser.add_argument("--agg", type=Path, help=f"aggregate JSON (default {AGG}, else synthetic)")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    agg = load_agg(args.agg)
    report = {}
    try:
        for name, data in cases(agg).items():
            if args.only and name != args.only:
                continue
            contents = {} if name == "missing-avatars" else avatar_contents(data)
            art = await asyncio.to_thread(card.prepare_art, contents)
            pngs = await card.render_ownership_pages(data, art)
            for index, png in enumerate(pngs, 1):
                key = f"{name}-{index}"
                path = args.output_dir / f"{key}.png"
                path.write_bytes(png)
                with Image.open(io.BytesIO(png)) as image:
                    report[key] = list(image.size)
                print(f"{path.relative_to(ROOT)} {report[key]}")
    finally:
        await close_render_client()
    if not args.only:
        (args.output_dir / "sizes.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                                                    encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
