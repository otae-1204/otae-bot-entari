"""Render synthetic Endfield usage-rate cards (/ef 影拓 使用率, /ef 回响 使用率) offline, without credentials or the
account store.

Usage: .venv/bin/python scripts/render/render_endfield_usage_preview.py [--only CASE]
Outputs PNGs (``<case>-<page>.png``) and a size report under output/usage-card. Needs the render-server
(otae.render.url, see docs/operations/render_server.md).

The "mockup-*" cases have the data of the approved designs (style_audit render_b_usage_prod.py and
usage_matrix_html.py: read-only aggregates of the production records, role ids replaced by numbers): the stage and
history reports pickled from that run, the overview tables from its matrix JSONs. Without those files a synthetic
report of the same shape stands in. "real-categories" mixes what the statistics can produce (every rarity, an
unknown operator, 管理员, a short team, a team without pass times); the others are edge cases. Avatars are the
style_audit AKEData icons when that folder exists, else initials. No network.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import io
import json
import pickle
import random
import sys
import types
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load plugins/endfield as a stand-alone package: its __init__ opens the account store.
PACKAGE = "endfield_usage_preview"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / "plugins/endfield")]
sys.modules[PACKAGE] = package
models = importlib.import_module(f"{PACKAGE}.usage.models")
card = importlib.import_module(f"{PACKAGE}.rendering.usage")

from otae_bot.infrastructure.rendering.afterglow import close_render_client

AUDIT = Path("/home/otae/style_audit")
REPORTS = AUDIT / "out/restyle_B/usage_prod/reports_monument.pkl"
ROWS = AUDIT / "prod/usage_rows.json"
MATRICES = {"m4": AUDIT / "prod/usage_matrix.json", "m6": AUDIT / "prod/usage_matrix_m6.json",
            "w9": AUDIT / "prod/usage_matrix_w9.json", "w9h": AUDIT / "prod/usage_matrix_w9h.json"}
ICONS = AUDIT / "akedata/b_real/icons"
SPRITES = "https://data.akedata.wiki/public/images/assets/beyond/dynamicassets/gameplay/ui/sprites/charremoteicon"
#: The designs' clock: 最新记录 11-18 10:33, 快照 11-19 15:00 (local time of the machine that drew them).
RECORD_TS = 1794994422
SNAPSHOT_TS = 1795096801

Operator = models.UsageOperator
Team = models.UsageTeam
Member = models.UsageTeamMember
Summary = models.UsageStageSummary


# --- data ---------------------------------------------------------------------------------------------------------


class _Unpickler(pickle.Unpickler):
    def find_class(self, module, name):
        if module.startswith("plugins.endfield"):
            module = module.replace("plugins.endfield", PACKAGE, 1)
        return super().find_class(module, name)


def catalog() -> dict[str, tuple[str, str, int, str, int]]:
    """name → (key, source id, rarity, profession, sort) from the design's catalog, else a small synthetic one."""
    if ROWS.exists():
        rows = json.loads(ROWS.read_text(encoding="utf-8"))["catalog"]
        return {row[2]: (row[0], row[1], row[3], row[4], row[5]) for row in rows}
    names = [("诀", "chr_0032_lizhiyan", 6, "术师"), ("祀", "chr_0036_jsspsi", 6, "辅助"),
             ("梨诺", "chr_0030_lino", 6, "辅助"), ("提弗洛斯", "chr_0031_tiflos", 6, "突击"),
             ("佩丽卡", "chr_0004_pelica", 5, "术师"), ("汤汤", "chr_0026_tangtang", 6, "术师"),
             ("莱万汀", "chr_0016_laevat", 6, "突击"), ("卡缪", "chr_0033_camille", 6, "先锋"),
             ("洁尔佩塔", "chr_0013_aglina", 6, "辅助"), ("庄方宜", "chr_0029_zhuang", 6, "突击"),
             ("别礼", "chr_0027_bieli", 6, "近卫"), ("狼卫", "chr_0006_wolfgd", 5, "术师"),
             ("秋栗", "chr_0019_karin", 4, "辅助"), ("艾尔黛拉", "chr_0025_ardelia", 6, "辅助")]
    return {name: (f"key-{src}", src, rarity, prof, index) for index, (name, src, rarity, prof) in enumerate(names)}


CATALOG = catalog()


def avatar_url(source_id: str) -> str:
    return f"{SPRITES}/icon_{source_id}.png" if source_id else ""


def make_operator(name: str, used: int, sample: int, *, rarity: int | None = None, profession: str | None = None,
                  avatar: bool = True) -> models.UsageOperator:
    key, src, cat_rarity, cat_prof, sort = CATALOG.get(name, (f"key-{name}", "", 6, "术师", 999))
    return Operator(key, name, cat_rarity if rarity is None else rarity, cat_prof if profession is None else profession,
                    sort, avatar_url(src) if avatar else "", used, sample, used / sample if sample else None)


def member(name: str) -> models.UsageTeamMember:
    key, src, rarity, _, _ = CATALOG.get(name, (f"key-{name}", "", 6, "", 0))
    return Member(key, name, rarity, avatar_url(src))


def synthetic_ranking(sample: int, names: list[str], seed: int) -> tuple:
    rng = random.Random(seed)
    used = sorted((int(sample * rng.uniform(0.05, 0.9)) for _ in names), reverse=True)
    return tuple(make_operator(name, count, sample) for name, count in zip(names, used))


def load_reports() -> dict:
    if REPORTS.exists():
        with REPORTS.open("rb") as handle:
            return _Unpickler(handle).load()
    names = list(CATALOG)
    key = models.UsageStageKey("monument", "a1", "", "s1", "hard")
    teams = tuple(Team(tuple(member(name) for name in names[i:i + 4]), 50 - i * 6, (50 - i * 6) / 377, 0, 74 - i)
                  for i in range(3))
    stage = models.UsageStageReport(key, "虫傀呼应", "丰碑留名·魇林", "", "hard", "global", 377, 455, 377 / 455, False,
                                    synthetic_ranking(377, names, 1), teams, 69, RECORD_TS, ("cn",),
                                    snapshot_updated_at=SNAPSHOT_TS)
    history = models.UsageHistoryReport("monument", "global", "hard", 455, 12825, 419, 8,
                                        synthetic_ranking(12825, names, 2), teams, 666, RECORD_TS, (), ("cn",),
                                        snapshot_updated_at=SNAPSHOT_TS)
    return {"stage": stage, "history": history}


def matrix_stages(path: Path, bound: int, difficulty: str) -> tuple:
    """The design generator's per-stage table (name, samples, operators by name) as stage summaries."""
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        rng = random.Random(len(path.name))
        data = [{"name": f"关卡{index + 1}", "n": 300 + index, "ops": {name: {"rate": rng.random(), "cnt": 0}
                                                                         for name in list(CATALOG)[:10]}}
                for index in range(4 if "matrix.json" in path.name else 9)]
    stages = []
    for item in data:
        n = item["n"]
        operators = sorted((make_operator(name, op["cnt"] or round(op["rate"] * n), n)
                            for name, op in item["ops"].items()),
                           key=lambda operator: (-operator.usage_rate, operator.name))
        # The generator's rates are the counts over the stage's samples; keep its exact rate.
        operators = [replace(operator, usage_rate=item["ops"][operator.name]["rate"]) for operator in operators]
        stages.append(Summary(item["name"], item["name"], difficulty, n, n < 3, tuple(operators[:3]), bound,
                              tuple(operators)))
    return tuple(stages)


def overview(family: str, activity: str, difficulty: str, stages: tuple, recorded: int, *, bound: int = 455,
             scope: str = "global", subject: str = "", regions=("cn",)) -> models.UsageOverviewReport:
    return models.UsageOverviewReport(family, activity, "", difficulty, scope, bound, stages, recorded, regions,
                                      snapshot_updated_at=SNAPSHOT_TS, latest_record_ts=RECORD_TS,
                                      subject_label=subject)


def mockups(reports: dict) -> dict:
    stage, history = reports["stage"], reports["history"]
    return {
        "mockup-stage": stage,
        "mockup-history": history,
        "mockup-overview": overview("monument", "丰碑留名·魇林", "hard", matrix_stages(MATRICES["m4"], 455, "hard"), 391),
        "mockup-overview-6": overview("monument", "死寂争鸣", "hard", matrix_stages(MATRICES["m6"], 455, "hard"), 403),
        "mockup-overview-9": overview("war_echo", "错视赛季", "cruel", matrix_stages(MATRICES["w9"], 455, "cruel"), 400),
    }


def real_categories(reports: dict):
    """Every rarity the ranking can meet (6 / 5 / 4, an unknown operator without rarity or art, 管理员), a team of
    two, a team without pass times; for 回响 too (the blue family)."""
    stage = reports["stage"]
    n = stage.sample_count
    operators = (
        make_operator("诀", 341, n), make_operator("管理员·男", 260, n, profession="管理员"),
        make_operator("佩丽卡", 210, n), make_operator("秋栗", 160, n),
        make_operator("未知干员", 120, n, rarity=0, profession="", avatar=False),
        make_operator("狼卫", 90, n), make_operator("汤汤", 70, n), make_operator("弧光", 50, n),
        *stage.operators[8:],
    )
    teams = (Team(tuple(member(name) for name in ("诀", "佩丽卡", "秋栗", "狼卫")), 51, 51 / n, 0, 74),
             Team(tuple(member(name) for name in ("管理员·男", "诀")), 30, 30 / n, 0, 0),
             Team(tuple(member(name) for name in ("汤汤", "弧光", "未知干员")), 22, 22 / n, 0, 95))
    monument = replace(stage, operators=operators, teams=teams)
    echo = replace(monument, key=replace(stage.key, family="war_echo"), stage_name="无机狂热",
                   activity_name="错视赛季", difficulty="cruel")
    return monument, echo


def rescaled(operator, sample: int):
    """The operator in a smaller pool: its count scaled down, the rate recomputed from it."""
    used = max(1, round(operator.usage_rate * sample))
    return replace(operator, used_count=used, sample_count=sample, usage_rate=used / sample)


def with_teams(summary, shift: int):
    """The overview stage with common teams (few-stage overviews list them): teams of its own leading operators,
    counted over its samples."""
    names = [operator.name for operator in summary.operators[:8]]
    n = summary.sample_count
    teams = []
    for index, share in enumerate((0.31, 0.18, 0.09)):
        picked = [names[(shift + index + offset) % len(names)] for offset in (0, 1, 3, 5)]
        count = max(1, round(n * share))
        teams.append(Team(tuple(member(name) for name in picked), count, count / n, 0, 70 + 9 * index - shift))
    return replace(summary, teams=tuple(teams), team_combo_total=41 + shift)


def cases() -> dict:
    reports = load_reports()
    stage, history = reports["stage"], reports["history"]
    out = mockups(reports)
    monument, echo = real_categories(reports)
    out["real-categories"] = monument
    out["real-categories-echoes"] = echo
    out["echoes-history"] = replace(history, family="war_echo", difficulty="cruel")
    out["group-scope"] = replace(stage, scope="group", sample_count=14, bound_role_count=19, coverage=14 / 19,
                                 operators=tuple(rescaled(op, 14) for op in stage.operators[:6]),
                                 teams=stage.teams[:2], team_combo_total=9, regions=("cn", "asia"))
    # One player over six periods: 18 best records, rates over that player's records.
    out["personal-history"] = replace(history, scope="group", subject_label="个人统计", sample_count=18,
                                      recorded_role_count=1, bound_role_count=1, period_count=6,
                                      operators=tuple(rescaled(op, 18) for op in history.operators[:8]),
                                      teams=(replace(history.teams[0], count=3, rate=3 / 18),), team_combo_total=9)
    out["stage-insufficient"] = replace(stage, scope="group", sample_count=2, bound_role_count=17, coverage=2 / 17,
                                        insufficient=True, team_combo_total=2,
                                        teams=(replace(stage.teams[0], count=1), replace(stage.teams[2], count=1,
                                                                                         avg_pass_time=0)))
    out["history-insufficient"] = replace(history, scope="group", sample_count=2, recorded_role_count=2,
                                          bound_role_count=17, period_count=1)
    out["stage-empty"] = replace(stage, operators=(), teams=(), team_combo_total=0)
    out["long-names"] = replace(stage, stage_name="一个名字特别特别长的关卡名", operators=(
        replace(stage.operators[0], name="一个名字特别特别长的干员"), replace(stage.operators[1], name="明河·长长长长名字"),
        *stage.operators[2:]), teams=(Team(tuple(replace(member(name), name=f"{name}·很长的名字") for name in
                                                 ("莱万汀", "祀", "诀", "卡缪")), 51, 51 / 377, 0, 74),
                                      *stage.teams[1:]))
    out["missing-avatars"] = stage
    out["ties-few"] = replace(stage, operators=tuple(replace(op, used_count=120, usage_rate=120 / 377)
                                                     for op in stage.operators[:5]), team_combo_total=1,
                              teams=stage.teams[:1])
    w9h = overview("war_echo", "错视赛季", "hard", matrix_stages(MATRICES["w9h"], 455, "hard"), 54)
    out["overview-hidden"] = w9h
    m6 = matrix_stages(MATRICES["m6"], 455, "hard")
    out["overview-5"] = overview("monument", "死寂争鸣", "hard", m6[:5], 403)
    # 暴君武装: each boss's top tier, two stages, so the common teams are listed too.
    out["overview-ladder"] = overview("monument", "暴君武装", "ladder", tuple(
        with_teams(replace(summary, stage_name=f"凶行揭明·{boss}Ⅷ", stage_id=boss, difficulty="ladder"), shift)
        for summary, boss, shift in zip(m6, ("三位一体", "聂菲斯"), (0, 2))), 402)
    out["overview-single"] = overview("monument", "丰碑留名·魇林", "hard", (
        with_teams(matrix_stages(MATRICES["m4"], 455, "hard")[0], 0),), 377)
    out["overview-echoes-2"] = overview("war_echo", "错视赛季", "cruel", tuple(
        with_teams(summary, shift) for summary, shift in zip(matrix_stages(MATRICES["w9"], 455, "cruel"), (1, 3))), 400)
    out["overview-group"] = overview("monument", "丰碑留名·魇林", "hard", tuple(
        replace(s, sample_count=max(1, s.sample_count // 30), bound_role_count=19,
                operators=tuple(rescaled(op, max(1, s.sample_count // 30)) for op in s.operators))
        for s in matrix_stages(MATRICES["m4"], 19, "hard")) + (
        Summary("受缚之影·残", "x-low", "hard", 2, True, (), 19, ()),), 14, bound=19, scope="group",
        regions=("cn", "asia"))
    out["overview-empty"] = overview("monument", "丰碑留名·魇林", "hard", tuple(
        replace(s, sample_count=2, insufficient=True) for s in matrix_stages(MATRICES["m4"], 455, "hard")), 5)
    nine = matrix_stages(MATRICES["w9"], 455, "cruel")
    out["overview-paged"] = overview("war_echo", "错视赛季", "cruel", nine + tuple(
        replace(s, stage_name=f"追加关卡{index + 1}", stage_id=f"extra-{index}") for index, s in enumerate(nine[:3])),
        400)
    out["overview-long-names"] = overview("monument", "丰碑留名·魇林", "hard", tuple(
        replace(s, stage_name=s.stage_name + "·特别长的名字", operators=tuple(
            replace(op, name="一个名字特别长的干员") if op.name == "诀" else op for op in s.operators))
        for s in matrix_stages(MATRICES["m4"], 455, "hard")), 391)
    return out


def avatar_contents(urls) -> dict[str, bytes]:
    contents = {}
    for url in urls:
        source = url.rsplit("/icon_", 1)[-1].removesuffix(".png")
        path = ICONS / f"char_{source}.png"
        if path.exists():
            contents[url] = path.read_bytes()
    return contents


async def render(name: str, report) -> tuple[bytes, ...]:
    if isinstance(report, models.UsageStageReport):
        urls, size, draw = card.stage_urls(report), 56, card.render_stage
    elif isinstance(report, models.UsageHistoryReport):
        urls, size, draw = card.history_urls(report), 56, card.render_history
    else:
        urls, size, draw = card.overview_urls(report), card.overview_avatar_size(report), card.render_overview
    contents = {} if name == "missing-avatars" else avatar_contents(urls)
    art = await asyncio.to_thread(card.prepare_art, contents, size)
    return await draw(report, art)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "output/usage-card")
    parser.add_argument("--only", help="render just this case")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    sizes = {}
    try:
        for name, report in cases().items():
            if args.only and name != args.only:
                continue
            for index, png in enumerate(await render(name, report), 1):
                key = f"{name}-{index}"
                path = args.output_dir / f"{key}.png"
                path.write_bytes(png)
                with Image.open(io.BytesIO(png)) as image:
                    sizes[key] = list(image.size)
                print(f"{path.relative_to(ROOT)} {sizes[key]}")
    finally:
        await close_render_client()
    if not args.only:
        (args.output_dir / "sizes.json").write_text(json.dumps(sizes, indent=2, ensure_ascii=False) + "\n",
                                                    encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
