from __future__ import annotations

import asyncio

from otae_bot.identity import resolve_user_id
from otae_bot.infrastructure.http.asset_policy import asset_render_budget
from otae_bot.messaging.inbound import event_user_id, get_group_id, is_group

from ...cold_start import cold_start_command, notice_default_ake_public
from ...ownership.service import (
    GroupMemberListError,
    group_stat_members,
    is_group_manager,
)
from ...rendering.build_operator import draw_operator
from ...rendering.build_overview import draw_overview
from ...rendering.build_ranking import draw_ranking
from ...replies import _finish_pngs, _is_endfield_superuser, interaction_note
from ...state import account_store, ownership_stats_service
from ...usage.handlers import _challenge_mention_targets
from ..crypto import CredentialCipher
from ..handlers import _card_detail_with_snapshot, _render_account_pages
from .service import operator_match, rank_builds, sync_build


async def _handle_build(session, event, user_id, command, *, bot=None):
    bot = bot or session.account
    if command.action != "build":
        return await _ranking(session, event, user_id, command, bot)
    group = is_group(event)
    targets = _challenge_mention_targets(event, bot)
    if targets and (not group or len(targets) > 1):
        await session.send("请在群聊中 @ 一位群友查询练度。")
        return
    target = await resolve_user_id(bot, targets[0]) if targets else user_id
    selector = "" if targets else command.account_selector
    role = await asyncio.to_thread(account_store.resolve_role, target, selector)
    if not role:
        if targets:
            await session.send("所选群友尚未绑定终末地账号。")
        elif selector:
            await session.send("未找到指定账号，请发送 /ef 账号 查看编号。")
        else:
            await session.send("请先私聊发送 /ef 绑定 添加终末地账号。")
        return
    with cold_start_command(session):
        token = await asyncio.to_thread(account_store.decrypt_token, role, CredentialCipher.from_settings())
        await notice_default_ake_public()
        detail = await _card_detail_with_snapshot(token, role)
        if not detail.get("chars"):
            await session.send("当前账号没有可用的干员数据。")
            return
        report = await sync_build(account_store, role, detail, group=group)
        selected = None
        if command.query:
            names = {o.score.operator_key: (o.score.name, o.score.english) for o in report.operators}
            names.update((name, (name, "")) for name in report.missing)
            key, error = operator_match(command.query, names)
            if key in report.missing:
                await session.send(f"养成表暂未收录“{key}”，请在资料更新后重试。")
                return
            if error:
                await session.send(error)
                return
            selected = next(o for o in report.operators if o.score.operator_key == key)

        async def render():
            png = await draw_operator(report, selected) if selected else await draw_overview(report)
            return (png,)

        kind = "build-" + selected.score.operator_key if selected else "build"
        pages = await _render_account_pages(kind, role, group, report, render)
        return await _finish_pngs(session, pages)


async def _ranking(session, event, user_id, command, bot):
    group = is_group(event)
    scope = command.scope if command.scope != "auto" else ("group" if group else "global")
    if scope == "group" and not group:
        await session.send("请在群聊中查询群内排行，或发送 /ef 练度 排行 全局。")
        return
    refresh = command.action == "build_refresh"
    raw_id = str(event_user_id(event))
    if refresh and not _is_endfield_superuser(raw_id):
        if scope == "global":
            await session.send("仅机器人管理员可刷新全局练度榜。")
            return
        if not await is_group_manager(bot, event, get_group_id(event), raw_id):
            await session.send("仅群主、群管理员或机器人管理员可刷新本群练度榜。")
            return
    ids, observed = None, False
    if scope == "group":
        try:
            ids, observed = await group_stat_members(bot, get_group_id(event))
        except GroupMemberListError:
            await session.send("获取本群成员列表失败，请稍后重试。")
            return
    roles = await asyncio.to_thread(account_store.list_all_roles, ids)
    if not roles:
        await session.send("当前范围内没有已绑定的终末地账号。")
        return
    with cold_start_command(session):
        notes = [interaction_note("练度 排行")] if observed else []
        if refresh:
            result = await ownership_stats_service.refresh_roles(
                roles, CredentialCipher.from_settings(), force=True, trigger=f"build-{scope}"
            )
            failed = result.failed + result.succeeded - result.build_updated
            partial = f"（其中 {result.build_partial} 份缺少部分干员资料）" if result.build_partial else ""
            notes.append(f"已更新 {result.build_updated} 份练度档案{partial}，失败 {failed} 份，跳过 {result.skipped} 份。")
            if result.stopped_early:
                notes.append(result.stop_reason)
        mode = command.query if command.query in ("理智", "评级") else ""
        key = ""
        if command.query and not mode:
            names = await asyncio.to_thread(account_store.build_operator_names)
            if not names:
                await session.send("\n".join([*notes, "暂无练度数据，请先发送 /ef 练度。"]))
                return
            key, error = operator_match(command.query, names)
            if error:
                await session.send(error)
                return
        mine = await asyncio.to_thread(account_store.resolve_role, user_id)
        rows = await asyncio.to_thread(account_store.list_build_entries, roles, mine, key)
        total = len({(r.role_id, r.server_id) for r in roles})
        ranking = rank_builds(rows, mode, scope, total)
        if not ranking:
            await session.send("\n".join([*notes, "当前范围内暂无该榜单的数据，请先发送 /ef 练度。"]))
            return
        with asset_render_budget():
            png = await draw_ranking(ranking)
        return await _finish_pngs(session, (png,), note="\n".join(notes))
