"""终末地 /ef 抽卡、抽卡记录、小黑盒导入与 AKEGF 导出的实现，及抽卡分析图的合并转发投递。"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime
from time import perf_counter

from arclet.entari import File, MessageChain, Session, Text
from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.accounts.runtime import account_profile
from otae_bot.infrastructure.changelog import ChangelogDataError, load_changelog
from otae_bot.messaging.media import PartialPageDelivery, download, file, png
from otae_bot.messaging.prompts import prompt

from ..account.crypto import CredentialCipher
from ..account.i18n import role_server_label
from ..catalog.commands import ParsedEndfieldCommand
from ..catalog.models import GachaHistoryItemView, GachaHistoryView
from ..config import endfield_settings, EndfieldSettings
from ..rendering.cards import draw_gacha_analysis_cards, draw_gacha_history_card
from ..replies import _finish_png, _finish_pngs, _send_forward_pngs
from ..state import account_store, gacha_asset_cache, official_client
from . import akegf
from .akegf import v1 as akegf_v1
from .akegf.verify import VerificationError, verify_document
from .assets import apply_gacha_metadata
from .service import EndfieldGachaService, filter_xhh_import_six_stars, format_timestamp, ROLE_TASKS, TaskAlreadyRunning
from .xhh import XhhLoginSession


# 抽卡分析：超过 N 张图改为一条合并转发（每节点 1 张）；plugins.endfield.gacha_forward_above: 0 关闭转发。
GACHA_FORWARD_ABOVE_DEFAULT = EndfieldSettings().gacha_forward_above
GACHA_FALLBACK_BATCH = 3                # 合并转发不可用时，每条消息最多几张图
FORWARD_MAX_NODES = 50                  # 单条合并转发的节点上限，超出拆成多条
_GACHA_FORWARD_SENDER_NAME = "终末地抽卡分析"


def _gacha_forward_above() -> int:
    """抽卡分析超过多少张图改为合并转发；0 = 关闭合并转发（回滚开关）。"""
    return max(0, endfield_settings().gacha_forward_above)


async def _finish_gacha_pngs(session, event, bot, pngs: tuple[bytes, ...]) -> None:
    """抽卡分析投递：≤ 阈值与其他命令一样一条消息发出；超过阈值发 QQ 合并转发（每节点 1 张）。

    回退链：Satori ``<message forward>`` → 逐张普通图片消息 → 每条 ≤3 张分批发送（逐张发送也失败时）。
    抽卡没有分页命令，所以最后一级是分批而不是文字提示（影拓历史仍按原规则：>2 页转发，失败回文字）。
    """
    threshold = _gacha_forward_above()
    if not threshold or len(pngs) <= threshold:
        return await _finish_pngs(session, pngs)
    started = perf_counter()
    sent = 0
    vias: list[str] = []
    try:
        for start in range(0, len(pngs), FORWARD_MAX_NODES):
            chunk = pngs[start:start + FORWARD_MAX_NODES]
            vias.append(await _send_forward_pngs(
                session, bot, chunk, sender_name=_GACHA_FORWARD_SENDER_NAME, log_tag="endfield-gacha",
            ))
            sent += len(chunk)
    except (ExitState, asyncio.CancelledError):
        raise
    except PartialPageDelivery as exc:
        sent += exc.sent
        logger.warning("[endfield-gacha] partial delivery, resuming at page {} of {}", sent + 1, len(pngs))
    except Exception as exc:
        logger.warning(
            f"[endfield-gacha] merged forward unavailable, fallback=batches sent={sent}/{len(pngs)}: "
            f"{type(exc).__name__}: {exc}"
        )
    else:
        logger.info(
            f"[endfield-gacha] deliver mode=forward via={'+'.join(vias)} pages={len(pngs)} forwards={len(vias)} "
            f"bytes={sum(map(len, pngs))} elapsed={perf_counter() - started:.2f}s"
        )
        return
    remaining = pngs[sent:]
    batches = [remaining[index:index + GACHA_FALLBACK_BATCH] for index in range(0, len(remaining), GACHA_FALLBACK_BATCH)]
    notice = (
        f"抽卡分析长图共 {len(pngs)} 页，当前环境无法合并转发，已分 {len(batches)} 条消息发送。" if not sent
        else f"抽卡分析长图共 {len(pngs)} 页，第 {sent + 1}–{len(pngs)} 页转发异常，已分 {len(batches)} 条消息补发。"
    )
    for index, batch in enumerate(batches):
        prefix = [Text(notice)] if index == 0 else []
        await session.send(MessageChain([*prefix, *(png(page) for page in batch)]))
    logger.info(
        f"[endfield-gacha] deliver mode=batches pages={len(pngs)} forwarded={sent} batches={len(batches)} "
        f"elapsed={perf_counter() - started:.2f}s"
    )


async def _handle_gacha(
    session, qq_user_id: str, command: ParsedEndfieldCommand, cipher: CredentialCipher, *, group: bool,
    event=None, bot=None,
) -> None:
    role = await asyncio.to_thread(account_store.resolve_role, qq_user_id, command.account_selector)
    if role is None:
        await session.send("未找到对应的终末地账号，请先私聊发送 /ef 绑定 进行添加。")
        return
    gacha_service = EndfieldGachaService(account_store, official_client, cipher)
    states = await asyncio.to_thread(account_store.list_sync_states, role)
    effective_full = command.full or not states
    existing_records = await asyncio.to_thread(account_store.list_gacha_records, role, limit=100000)
    existing_pool_rules = await gacha_asset_cache.prepare_pool_rules(existing_records)
    result = await gacha_service.sync(
        role, full=effective_full, pool_rules=existing_pool_rules,
    )
    if command.action == "gacha_sync":
        failed = f"，{len(result.failed)} 个卡池拉取失败" if result.failed else ""
        mode = "近 90 天全量窗口" if effective_full else "增量"
        suffix = "；本地已同步记录将持续保留" if effective_full else ""
        await session.send(f"{role.nickname} 抽卡记录{mode}同步完毕：新增收录 {result.inserted} 条{failed}{suffix}。")
        return
    records = await asyncio.to_thread(account_store.list_gacha_records, role, limit=100000)
    xhh_import = await asyncio.to_thread(account_store.get_xhh_gacha_import, role)
    xhh_names = [item.item_name for item in xhh_import.six_stars] if xhh_import else []
    metadata, pool_rules, xhh_metadata = await asyncio.gather(
        gacha_asset_cache.prepare(records),
        gacha_asset_cache.prepare_pool_rules(records),
        gacha_asset_cache.prepare_names(xhh_names),
    )
    keepsake_metadata, pool_banners = await asyncio.gather(
        gacha_asset_cache.prepare_keepsakes(pool_rules),
        gacha_asset_cache.prepare_pool_banners(pool_rules),
    )
    # Re-reads every record and builds the whole analysis: keep it off the event loop.
    analysis = await asyncio.to_thread(
        gacha_service.analysis,
        role, metadata, pool_rules, xhh_metadata, keepsake_metadata, pool_banners,
    )
    if result.failed:
        await session.send(f"有 {len(result.failed)} 项抽卡数据未能更新，分析仅包含本地已保存的记录。")
    pngs = await draw_gacha_analysis_cards(analysis, uid=role.masked_uid)
    return await _finish_gacha_pngs(session, event, bot, pngs)


async def _handle_gacha_history(session, qq_user_id: str, command: ParsedEndfieldCommand, *, group: bool) -> None:
    role = await asyncio.to_thread(account_store.resolve_role, qq_user_id, command.account_selector)
    if role is None:
        await session.send("未找到对应的终末地账号，请先私聊发送 /ef 绑定 进行添加。")
        return
    total = await asyncio.to_thread(account_store.count_gacha_records, role, command.pool_filter)
    total_pages = max(1, (total + 19) // 20)
    if command.page > total_pages and total:
        await session.send(f"页码超出有效范围，当前记录共 {total_pages} 页。")
        return
    records = await asyncio.to_thread(
        account_store.list_gacha_records,
        role, page=command.page, page_size=20, pool_filter=command.pool_filter,
    )
    metadata = await gacha_asset_cache.prepare(records, download_all=True)
    records = apply_gacha_metadata(records, metadata)
    view = GachaHistoryView(
        nickname=role.nickname, uid=role.masked_uid,
        server_name=role_server_label(role), page=command.page, total_pages=total_pages, total=total,
        pool_filter=command.pool_filter,
        items=[
            GachaHistoryItemView(
                time=format_timestamp(item.gacha_ts), pool_name=item.pool_name,
                item_name=item.item_name, rarity=item.rarity, item_type=item.item_type,
                detail=item.weapon_type,
                icon_path=metadata.get(item.item_id).icon_path if item.item_id in metadata else "",
            )
            for item in records
        ],
    )
    return await _finish_png(session, await draw_gacha_history_card(view))


async def _handle_gacha_import(session, qq_user_id: str, command: ParsedEndfieldCommand) -> None:
    """/ef 抽卡导入：先选来源，和绑定一样的二级选择。"""
    choice = await _prompt_text(
        session,
        "请选择导入来源：\n1. AKEGF 文件（其他抽卡工具导出的逐抽记录）\n2. 小黑盒（手机验证码，导入卡池统计）\n"
        "回复数字 1 或 2，如需放弃请回复“取消”。",
        timeout=90,
    )
    if choice is None:
        await session.send("导入流程已取消或等待超时。")
        return
    normalized = choice.casefold()
    if normalized in {"1", "akegf", "文件"}:
        return await _handle_akegf_import(session, qq_user_id)
    if normalized in {"2", "小黑盒", "xhh"}:
        return await _handle_xhh_import(session, qq_user_id, command)
    await session.send("无法识别所选来源，导入已取消。")


async def _handle_akegf_import(session, qq_user_id: str) -> None:
    roles = await asyncio.to_thread(account_store.list_roles, qq_user_id)
    if not roles:
        await session.send("未找到对应的终末地账号，请先私聊发送 /ef 绑定 进行添加。")
        return
    answer = await prompt(
        session,
        f"请在 2 分钟内发送 AKEGF 文件（.json），需为导出工具签名的 {akegf_v1.SIGNED} 文件。如需放弃请回复“取消”。",
        timeout=120,
    )
    if answer is None:
        await session.send("导入流程已取消或等待超时。")
        return
    files = list(answer.get(File)) if isinstance(answer, MessageChain) else []
    if not files:
        await session.send("没有收到文件，导入已取消。需要时重新发送 /ef 抽卡导入。")
        return
    try:
        data = await download(session.account, files[0].src)
    except ExitState:
        raise
    except Exception as exc:
        logger.warning(f"[endfield-akegf] import download failed user={qq_user_id}: {type(exc).__name__}: {exc}")
        await session.send("文件下载失败，可能已过期。请重新发送 /ef 抽卡导入 再试一次。")
        return
    try:
        doc = akegf_v1.load(data)
        version = akegf_v1.validate(doc)
        if version != akegf_v1.SIGNED:
            await session.send(
                f"这是未签名的 AKEGF {version} 文件，无法确认记录没有被改动过。"
                f"请在导出工具里选择导出 {akegf_v1.SIGNED}（带签名）后再导入。"
            )
            return
        provider = await verify_document(doc)
    except (akegf_v1.DocumentError, VerificationError) as exc:
        await session.send(str(exc))
        return
    bound = {(role.server_id, role.role_id): role for role in roles}
    lines: list[str] = []
    foreign: list[str] = []
    for account in doc["endfield"]:
        server_id, uid = akegf_v1.account_key(account)
        role = bound.get((server_id, uid))
        if role is None:
            foreign.append(f"****{uid[-4:]}")
            continue
        records, skipped = akegf_v1.parse_records(account, role)
        draws, gifts = await asyncio.to_thread(account_store.import_gacha_records, records)
        existing = len(records) - draws - gifts
        line = f"{role.nickname}（UID {role.masked_uid}）：新增抽取 {draws} 条"
        if gifts:
            line += f"、赠礼 {gifts} 条"
        if existing:
            line += f"；{existing} 条已有，未改动"
        if skipped:
            line += f"；{skipped} 条缺少卡池或流水号，已跳过"
        lines.append(line)
        logger.info(
            f"[endfield-akegf] import user={qq_user_id} role={role.id} provider={provider} "
            f"draws={draws} gifts={gifts} existing={existing} skipped={skipped}"
        )
    if not lines:
        await session.send(
            f"文件里的角色（UID {'、'.join(foreign)}）都不是你绑定的账号。只能导入自己已绑定角色的记录，"
            "请先私聊发送 /ef 绑定 添加对应账号。"
        )
        return
    if foreign:
        lines.append(f"UID {'、'.join(foreign)} 不是你绑定的角色，已跳过。")
    await session.send(f"已导入「{provider}」导出的抽卡记录：\n" + "\n".join(lines))


async def _handle_xhh_import(session, qq_user_id: str, command: ParsedEndfieldCommand) -> None:
    role = await asyncio.to_thread(account_store.resolve_role, qq_user_id, command.account_selector)
    if role is None:
        await session.send("未找到对应的终末地账号，请先私聊发送 /ef 绑定 进行添加。")
        return
    phone = await _prompt_text(session, "请输入小黑盒账号绑定的 11 位手机号，如需放弃请回复“取消”。", timeout=90)
    if phone is None:
        await session.send("导入流程已取消或等待超时。")
        return
    if not re.fullmatch(r"1\d{10}", phone):
        await session.send("手机号格式不符合规范，导入已取消。")
        return

    xhh_session: XhhLoginSession | None = None
    try:
        async with ROLE_TASKS.claim(role):
            xhh_session = await XhhLoginSession.start(phone)
            code = await _prompt_text(
                session, "小黑盒短信验证码已发送，请输入验证码，如需放弃请回复“取消”。", timeout=120
            )
            if code is None:
                await session.send("导入流程已取消或等待超时。")
                return
            if not re.fullmatch(r"\d{4,8}", code):
                await session.send("验证码格式输入有误，导入已取消。")
                return
            imported = await xhh_session.login_and_fetch(code)
            if imported.source_uid != role.role_id:
                await session.send(
                    f"小黑盒绑定的终末地 UID 与当前所选账号不一致，请切换对应账号后再试。当前账号 UID：{role.masked_uid}。"
                )
                return
            candidate_names = [item.item_name for item in imported.six_stars]
            xhh_metadata = await gacha_asset_cache.prepare_names(candidate_names)
            unresolved_names = {
                item.item_name
                for item in imported.six_stars
                if "".join(item.item_name.split()).casefold() not in xhh_metadata
            }
            if unresolved_names:
                await session.send(
                    "FZ Wiki 星级数据暂未覆盖本次小黑盒记录，为避免星级误判已终止导入，请稍后再试。"
                )
                return
            imported = filter_xhh_import_six_stars(imported, xhh_metadata)
            await asyncio.to_thread(account_store.replace_xhh_gacha_import, role, imported)
    finally:
        if xhh_session is not None:
            await xhh_session.close()

    await session.send(
        f"{role.nickname} 小黑盒历史抽卡统计导入成功：涵盖 {len(imported.pools)} 个卡池，"
        f"累计 {imported.total_count} 抽，共包含 {len(imported.six_stars)} 条六星记录。\n"
        "发送 /ef 抽卡 即可查阅合并统计后的分析卡片；逐抽明细页仍以官方接口记录为准。"
    )


async def _handle_gacha_export(session, qq_user_id: str, command: ParsedEndfieldCommand, cipher: CredentialCipher) -> None:
    if not account_profile(session.account).files:
        await session.send("当前机器人暂不支持发送文件，无法在此处导出 AKEGF 抽卡记录。")
        return
    roles = await asyncio.to_thread(account_store.resolve_roles, qq_user_id, command.account_selector)
    if not roles:
        await session.send("未找到对应的终末地账号，请先私聊发送 /ef 绑定 进行添加。")
        return
    gacha_service = EndfieldGachaService(account_store, official_client, cipher)
    exports: list[akegf.RoleExport] = []
    stale: list[str] = []
    for role in roles:
        # 先增量同步，失败（凭据失效等）时照样导出库里已有的记录。
        try:
            states = await asyncio.to_thread(account_store.list_sync_states, role)
            result = await gacha_service.sync(role, full=not states)
            if result.failed:
                stale.append(role.nickname)
        except (ExitState, TaskAlreadyRunning):
            raise
        except Exception as exc:
            logger.warning(f"[endfield-gacha] export sync failed role={role.id}: {type(exc).__name__}: {exc}")
            stale.append(role.nickname)
        records = await asyncio.to_thread(account_store.list_gacha_events, role)
        exports.append(akegf.RoleExport(role, records, await gacha_service.account_region(role)))
    total = sum(len(item.records) for item in exports)
    gifts = sum(record.kind != "draw" for item in exports for record in item.records)
    if not total:
        await session.send("还没有可导出的抽卡记录。发送 /ef 抽卡同步 拉取近 90 天记录后再导出。")
        return
    try:
        doc = akegf.export_document(
            exports,
            signing_key=endfield_settings().akegf_signing_key,
            app_version=await asyncio.to_thread(_app_version),
            timestamp_ms=int(time.time() * 1000),
        )
    except akegf.SigningKeyError as exc:
        logger.error(f"[endfield-gacha] AKEGF signing key unusable: {exc}")
        await session.send("导出签名密钥配置有误，暂时无法导出。请联系机器人管理员检查 akegf_signing_key。")
        return
    version = doc["info"]["version"]
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    owner = roles[0].role_id if len(roles) == 1 else "all"
    await session.send(MessageChain([file(akegf.dumps(doc), f"AKEGF-{version}-{owner}-{stamp}.json", "application/json")]))
    gift_note = f"，含赠礼 {gifts} 条" if gifts else ""
    lines = [f"已导出 {len(exports)} 个角色共 {total} 条抽卡记录{gift_note}（AKEGF {version}）。"]
    if stale:
        lines.append(f"{'、'.join(stale)} 存在同步失败的卡池，导出仅包含本地已保存的记录。")
    lines.append(f"AKEGF 格式说明与支持导入的工具：{akegf.HOMEPAGE}")
    await session.send("\n".join(lines))


def _app_version() -> str:
    try:
        return load_changelog().latest.version
    except ChangelogDataError:
        return ""


async def _prompt_text(session: Session, message: str, *, timeout: int) -> str | None:
    answer = await prompt(session, message, timeout=timeout)
    if answer is None:
        return None
    text = answer.extract_plain_text() if hasattr(answer, "extract_plain_text") else str(answer or "")
    text = text.strip()
    if not text or text.casefold() in {"取消", "cancel", "q", "quit"}:
        return None
    return text
