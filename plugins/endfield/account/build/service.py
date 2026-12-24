from __future__ import annotations

import asyncio
from dataclasses import replace
from functools import partial
from statistics import mean

from arclet.letoderea import ExitState
from loguru import logger

from ...catalog.commands import (
    CANDIDATE_SCORE_THRESHOLD,
    EndfieldCandidate,
    choose_candidate,
    score_entity_candidate,
)
from ..client import is_asia_role
from ..detail.names import fetch_account_detail_name_map
from ..i18n import server_label
from ..investment.service import (
    InvestmentDataUnavailable,
    build_account_investment_view,
    fetch_account_investment_catalog,
)
from ..store import EndfieldRole, EndfieldStore
from .catalog import fetch_build_catalog
from .evaluator import MissingOperator, account_score, evaluate_operator
from .models import BuildEntry, BuildReport, Ranking


def operator_match(query: str, operators: dict[str, tuple[str, str]]) -> tuple[str, str]:
    candidates = [
        EndfieldCandidate("operator", key, name, score_entity_candidate("operator", query, name, english))
        for key, (name, english) in operators.items()
    ]
    best, others = choose_candidate(candidates)
    if best:
        return best.key, ""
    choices = "、".join(c.display_name for c in others[:5] if c.score >= CANDIDATE_SCORE_THRESHOLD)
    return "", f"请指定干员，可选 {choices}。" if choices else "未找到该干员的练度数据。"


def build_report(role, detail, catalog, names, investment, group: bool) -> BuildReport:
    chars = detail["chars"]
    expected = int((detail.get("base") or {}).get("charNum") or 0)
    if not chars or expected and len(chars) != expected:
        raise InvestmentDataUnavailable("干员档案不完整")
    ops, missing = [], []
    for raw in chars:
        try:
            ops.append(evaluate_operator(raw, catalog, names))
        except MissingOperator as exc:
            missing.append(str(exc))
    if not ops:
        raise InvestmentDataUnavailable("养成表暂未收录这些干员")
    ops.sort(key=lambda o: (o.score.body_pct, o.score.gear_pct, o.operator.level or 0, o.operator.rarity), reverse=True)
    base = detail.get("base") or {}
    stamina = investment.stamina if investment and investment.complete else None
    score = account_score(tuple(ops), base, stamina)
    return BuildReport(role.masked_uid if group else role.role_id, server_label(role.server_name or role.server_id),
                       int(base.get("worldLevel") or 0), catalog.version, score, tuple(ops), tuple(missing))


async def sync_build(store: EndfieldStore, role: EndfieldRole, detail: dict, *, group=True, investment=None) -> BuildReport:
    catalog, names = await asyncio.gather(fetch_build_catalog(), fetch_account_detail_name_map())
    if investment is None and not is_asia_role(role):
        try:
            costs = await fetch_account_investment_catalog()
            investment = await asyncio.to_thread(
                build_account_investment_view, detail, uid=role.masked_uid, catalog=costs, name_map=names
            )
        except InvestmentDataUnavailable:
            logger.warning("[endfield] 养成消耗表暂不可用，本次练度不计理智")
    report = await asyncio.to_thread(build_report, role, detail, catalog, names, investment, group)
    saved = int((detail.get("base") or {}).get("saveTime") or 0)
    await asyncio.to_thread(store.replace_build_snapshot, role, report, saved)
    return report


async def persist_build(store: EndfieldStore, role: EndfieldRole, detail: dict, *, investment=None) -> int | None:
    """返回缺表干员数。未更新练度快照时返回 None。"""
    if not detail.get("chars"):
        return
    try:
        report = await sync_build(store, role, detail, investment=investment)
        return len(report.missing)
    except ExitState:
        raise
    except Exception as exc:  # noqa: BLE001 - 旁路统计失败不影响账号查询和持有率刷新
        logger.warning("[endfield] 练度快照更新失败 ({})", type(exc).__name__)
        return None


def _rank_key(mode: str, row: BuildEntry) -> tuple:
    account = row.account
    if row.operator:
        return (row.operator.rank_score,)
    if mode == "理智":
        return (account.stamina,)
    if mode == "评级":
        return account.stages
    return (account.team_rank_avg, account.high_count, account.m3_total, account.gem_maxed,
            account.full_equips, account.stamina or 0)


def _display_order(row: BuildEntry):
    # 同分保留相同名次。全词条精锻、潜能和最早达成时间只影响并列行的先后。
    op = row.operator
    if not op:
        return (row.account.nickname,)
    return (-op.all_forge / max(1, op.all_max), -op.pot_bonus, row.achieved_at, row.account.nickname)


def rank_builds(rows: list[BuildEntry], mode: str, scope: str, bindings: int) -> Ranking | None:
    if mode == "理智":
        rows = [row for row in rows if row.account.stamina is not None]
    if not rows:
        return None
    key = partial(_rank_key, mode)
    ordered = sorted(sorted(rows, key=_display_order), key=key, reverse=True)
    mine = None
    shown = []
    previous = None
    rank = 0
    for i, row in enumerate(ordered, 1):
        if key(row) != previous:
            previous = key(row)
            rank = i
        if i <= 8 or row.mine:
            account = row.account
            if scope == "global" and not row.mine:
                account = replace(account, nickname="匿名管理员", avatar="")
            entry = replace(row, rank=rank, account=account)
            if row.mine:
                mine = entry
            if i <= 8:
                shown.append(entry)
    if rows[0].operator:
        stages = tuple(sum(r.operator.stage == s for r in rows) for s in (4, 3, 2, 1))
    else:
        stages = tuple(map(sum, zip(*(r.account.stages for r in rows))))
    return Ranking(scope, mode, bindings, len(rows), mean(key(r)[0] for r in rows), stages, tuple(shown), mine)
