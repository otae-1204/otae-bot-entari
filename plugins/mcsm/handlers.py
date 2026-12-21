"""MCSManager 面板插件 - 每群独立面板绑定 + 实例管理与权限。"""

from __future__ import annotations

import asyncio as _asyncio
import re
import shlex
import tempfile
import time
from contextlib import ExitStack
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from arclet.entari import (
    Account as Bot, At, Event, MessageChain, MessageCreatedEvent, Session, Text, command, listen,
)
from arclet.entari.command import Match
from loguru import logger
from arclet.letoderea import ExitState
from satori import ChannelType
from otae_bot.accounts.runtime import accepts_proactive, account_key
from otae_bot.delivery import Target, deliver
from otae_bot.groups.features import scope_from_event
from otae_bot.groups.permissions import can_manage
from otae_bot.pipeline.message_log import sensitive_input
from otae_bot.messaging.inbound import event_chain, event_plain_text, event_user_id, get_rest
from otae_bot.messaging.media import png
from otae_bot.messaging.prompts import prompt

from arclet.alconna import Alconna, Args, MultiVar
from nepattern import AnyString
from otae_bot.infrastructure.rendering.executor import run_image_render

from otae_bot.config.settings import Config as GlobalConfig

from plugins.mcsm.client import MCSMClient, OPERATION_NAMES, STATUS_MAP, STATUS_EMOJI
from plugins.mcsm.config import mcsm_settings
from plugins.mcsm.client import redact_sensitive_text as redact_mcsm_sensitive_text
from otae_bot.infrastructure.lazy import make_lazy_loader as _make_lazy_loader

_LAZY_IMPORTS = {
    'DeployOptions': ('plugins.mcsm.deploy', 'DeployOptions'),
    'apply_auto_port_alias': ('plugins.mcsm.deploy', 'apply_auto_port_alias'),
    'apply_archive_start_fallback': ('plugins.mcsm.deploy', 'apply_archive_start_fallback'),
    'choose_deploy_port': ('plugins.mcsm.deploy', 'choose_deploy_port'),
    'daemon_id': ('plugins.mcsm.deploy', 'daemon_id'),
    'daemon_name': ('plugins.mcsm.deploy', 'daemon_name'),
    'detect_archive_start_command': ('plugins.mcsm.deploy', 'detect_archive_start_command'),
    'detect_deploy_start_command': ('plugins.mcsm.deploy', 'detect_deploy_start_command'),
    'diagnose_deploy_failure': ('plugins.mcsm.deploy', 'diagnose_deploy_failure'),
    'EULA_REMEDIATION_TEXT': ('plugins.mcsm.deploy', 'EULA_REMEDIATION_TEXT'),
    'extract_frp_candidate_ports': ('plugins.mcsm.deploy', 'extract_frp_candidate_ports'),
    'extract_created_instance_uuid': ('plugins.mcsm.deploy', 'extract_created_instance_uuid'),
    'find_instance_toml_paths': ('plugins.mcsm.deploy', 'find_instance_toml_paths'),
    'find_daemon': ('plugins.mcsm.deploy', 'find_daemon'),
    'find_images': ('plugins.mcsm.deploy', 'find_images'),
    'image_display_name': ('plugins.mcsm.deploy', 'image_display_name'),
    'is_frp_instance': ('plugins.mcsm.deploy', 'is_frp_instance'),
    'is_extract_gateway_timeout_error': ('plugins.mcsm.deploy', 'is_extract_gateway_timeout_error'),
    'is_permission_repair_instance': ('plugins.mcsm.deploy', 'is_permission_repair_instance'),
    'is_upload_permission_error': ('plugins.mcsm.deploy', 'is_upload_permission_error'),
    'java_runtime_image_labels': ('plugins.mcsm.deploy', 'java_runtime_image_labels'),
    'log_looks_suspicious': ('plugins.mcsm.deploy', 'log_looks_suspicious'),
    'needs_eula_remediation': ('plugins.mcsm.deploy', 'needs_eula_remediation'),
    'option_lines': ('plugins.mcsm.deploy', 'option_lines'),
    'parse_deploy_args': ('plugins.mcsm.deploy', 'parse_deploy_args'),
    'parse_selection_index': ('plugins.mcsm.deploy', 'parse_selection_index'),
    'remediation_summary': ('plugins.mcsm.deploy', 'remediation_summary'),
    'running_instance_host_ports': ('plugins.mcsm.deploy', 'running_instance_host_ports'),
    'choose_default_java_images': ('plugins.mcsm.deploy', 'choose_default_java_images'),
    'redact_sensitive_text': ('plugins.mcsm.deploy', 'redact_sensitive_text'),
    'wait_for_deploy_start_command': ('plugins.mcsm.deploy', 'wait_for_deploy_start_command'),
    'QFlashArchive': ('plugins.mcsm.qflash', 'QFlashArchive'),
    'QFlashError': ('plugins.mcsm.qflash', 'QFlashError'),
    'download_qflash_archive': ('plugins.mcsm.qflash', 'download_qflash_archive'),
    'is_qflash_url': ('plugins.mcsm.qflash', 'is_qflash_url'),
    'preflight_qflash_archive': ('plugins.mcsm.qflash', 'preflight_qflash_archive'),
    'qflash_archive_label': ('plugins.mcsm.qflash', 'qflash_archive_label'),
    'qflash_download_url_candidates': ('plugins.mcsm.qflash', 'qflash_download_url_candidates'),
    'qflash_download_url': ('plugins.mcsm.qflash', 'qflash_download_url'),
    'refresh_qflash_archive': ('plugins.mcsm.qflash', 'refresh_qflash_archive'),
    'resolve_qflash_archives': ('plugins.mcsm.qflash', 'resolve_qflash_archives'),
    'safe_archive_filename': ('plugins.mcsm.qflash', 'safe_archive_filename'),
    'draw_admin_list': ('plugins.mcsm.draw', 'draw_admin_list'),
    'draw_bind_result': ('plugins.mcsm.draw', 'draw_bind_result'),
    'draw_console_output': ('plugins.mcsm.draw', 'draw_console_output'),
    'draw_error': ('plugins.mcsm.draw', 'draw_error'),
    'draw_notice': ('plugins.mcsm.draw', 'draw_notice'),
    'draw_panel_overview': ('plugins.mcsm.draw', 'draw_panel_overview'),
    'draw_status': ('plugins.mcsm.draw', 'draw_status'),
    'extract_command_output': ('plugins.mcsm.draw', 'extract_command_output'),
    'merge_status_detail': ('plugins.mcsm.draw', 'merge_status_detail'),
    'render_console_text': ('plugins.mcsm.draw', 'render_console_text'),
    'status_summary': ('plugins.mcsm.draw', 'status_summary'),
}
__getattr__, _ensure = _make_lazy_loader(globals(), __package__, _LAZY_IMPORTS)
from plugins.mcsm.store import MCSMStore

# 持久化存储
_store = MCSMStore()

# 客户端缓存（per-group）
_clients: Dict[str, MCSMClient] = {}
LOG_DEFAULT_ENTRIES = 10
LOG_MAX_ENTRIES = 200
LOG_USAGE = "命令格式：/mcsm log <别名> [-a | -n 数量]"

# 超级用户
SUPERUSERS: List[str] = list(GlobalConfig.SUPERUSERS) if GlobalConfig.SUPERUSERS else []


def _is_superuser(user_id: str) -> bool:
    return str(user_id) in [str(u) for u in SUPERUSERS]


def get_client(group_id: str) -> MCSMClient | None:
    """获取群对应的 MCSM 客户端（按 group_id 缓存）。"""
    gid = str(group_id)
    if gid in _clients:
        return _clients[gid]
    panel = _store.get_panel(gid)
    if not panel:
        return None
    url, api_key = panel
    client = MCSMClient(panel_url=url, api_key=api_key)
    _clients[gid] = client
    return client


def _clear_client(group_id: str) -> None:
    _clients.pop(str(group_id), None)


# helpers

def _get_group_id(event: Event) -> str:
    guild = getattr(event, "guild", None)
    return str(guild.id) if (guild and guild.id) else ""


def _get_user_id(event: Event) -> str:
    return str(event_user_id(event))


def _mcsm_status_code(value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _mcsm_status_text(value: object) -> str:
    status = _mcsm_status_code(value)
    name = STATUS_MAP.get(status, f"UNKNOWN({value})")
    emoji = STATUS_EMOJI.get(status, "❓")
    return f"{emoji} {name}"


def _extract_at_users(event: Event, bot: Bot) -> list[str]:
    return [seg.id for seg in event_chain(event) if isinstance(seg, At) and seg.id and seg.id != bot.self_id]


async def _is_group_manager(bot: Bot, event: Event, group_id: str, user_id: str) -> bool:
    scope = scope_from_event(bot, event)
    if not scope or scope.group_id != group_id or user_id != event_user_id(event):
        return False
    if _is_superuser(user_id) or await _asyncio.to_thread(_store.is_admin, group_id, user_id):
        return True
    return await can_manage(bot, event, scope)


async def _require_group_manager(bot: Bot, event: Event, group_id: str, user_id: str) -> Optional[str]:
    if await _is_group_manager(bot, event, group_id, user_id):
        return None
    return "权限不足：该指令仅限当前群 MCSM 管理员、QQ 群管理员、群主或 SUPERUSER 运行。"


async def _can_view_instance(bot: Bot, event: Event, group_id: str, alias: str, user_id: str) -> bool:
    """隐藏实例仅群级管理员可见。"""
    inst = _store.get_instance(group_id, alias)
    if not inst or not inst.get("hidden"):
        return True
    return await _is_group_manager(bot, event, group_id, user_id)


def _help_tip() -> str:
    return "发送 /help mcsm 获取 MCSM 详细指令说明。"


async def _finish_image_or_text(
    session: Session,
    renderer: Callable[..., BytesIO],
    fallback: str,
    *args: Any,
    **kwargs: Any,
) -> None:
    try:
        output = await run_image_render(renderer, *args, **kwargs)
        message = MessageChain([png(output.getvalue())])
    except (ExitState, _asyncio.CancelledError):
        raise
    except Exception as exc:
        logger.warning(f"[MCSM] render image failed, fallback to text: {exc}")
        await session.send(MessageChain([Text(fallback)]))
        session.stop()
        return
    await session.send(message)
    session.stop()


async def _send_private(bot: Bot, user_id: str, message: MessageChain) -> None:
    """Private message through the command's account; a failed send raises."""
    result = await deliver(Target.private(user_id), message, account=bot)
    result.raise_for_failure()
    if not result.sent:
        raise RuntimeError("MCSM private message was not sent")


async def _finish_notice(session: Session, title: str, lines: List[str] | tuple[str, ...], level: str = "info") -> None:
    _ensure('draw_notice')
    fallback = title
    if lines:
        fallback += "\n" + "\n".join(lines)
    await _finish_image_or_text(session, draw_notice, fallback, title, lines, level=level)


async def _finish_error(session: Session, message: str) -> None:
    _ensure('draw_error')
    await _finish_image_or_text(session, draw_error, message, message)


async def _finish_dm_notice(
    session: Session,
    title: str,
    lines: List[str] | tuple[str, ...],
    level: str = "info",
) -> None:
    _ensure('draw_notice')
    try:
        output = await run_image_render(draw_notice, title, lines, level=level)
        await session.send(MessageChain([png(output.getvalue())]))
    except (ExitState, _asyncio.CancelledError):
        raise
    except Exception as exc:
        logger.warning("[MCSM] DM card unavailable: {}", type(exc).__name__)
        await session.send(MessageChain([Text("\n".join((title, *lines)))]))
    session.stop()


_BindScope = tuple[str, str, str]
_BIND_TIMEOUT = 300


@dataclass
class _PendingBinding:
    group_id: str
    panel_url: str = ""
    daemon_id: str = ""
    instances: list[dict] = field(default_factory=list)
    cleanup: ExitStack = field(default_factory=ExitStack)


_pending_bindings: dict[_BindScope, _PendingBinding] = {}


def _end_binding(scope: _BindScope, pending: _PendingBinding) -> None:
    if _pending_bindings.get(scope) is pending:
        del _pending_bindings[scope]
        pending.cleanup.close()


def _start_binding(scope: _BindScope, pending: _PendingBinding) -> None:
    previous = _pending_bindings.get(scope)
    if previous is not None:
        _end_binding(scope, previous)
    if pending.panel_url:
        pending.cleanup.enter_context(sensitive_input(scope[2]))
    timer = _asyncio.get_running_loop().call_later(_BIND_TIMEOUT, _end_binding, scope, pending)
    pending.cleanup.callback(timer.cancel)
    _pending_bindings[scope] = pending


async def _handle_dm_key(session: Session, scope: _BindScope, pending: _PendingBinding):
    group_id, panel_url = pending.group_id, pending.panel_url
    event = session.event
    api_key = event_plain_text(event).strip()

    # 取消绑定
    if api_key in ("取消", "cancel", "Cancel", "q", "Q"):
        _end_binding(scope, pending)
        await _finish_dm_notice(session, "MCSM 面板绑定已取消", (), "warning")
        return

    # 去除可能的前缀
    for prefix in ("api key:", "apikey:", "key:", "密钥:", "API Key:"):
        if api_key.lower().startswith(prefix.lower()):
            api_key = api_key[len(prefix):].strip()

    if not api_key or len(api_key) < 8:
        await _finish_dm_notice(
            session,
            "API Key 格式无效",
            ("密钥长度过短，请重新输入完整的 API Key。", "若要放弃本次操作，请回复“取消”。"),
            "warning",
        )
        return

    # 验证 Key 是否有效
    await session.send(MessageChain([Text("正在核对 API Key...")]))
    test_client = MCSMClient(panel_url=panel_url, api_key=api_key)
    try:
        daemons = await test_client.get_daemon_list()
    except (ExitState, _asyncio.CancelledError):
        raise
    except Exception as e:
        await _finish_dm_notice(
            session,
            "API Key 校验未通过",
            (str(e), "请核对密钥后重新输入。"),
            "error",
        )
        return

    if not daemons:
        await _finish_dm_notice(
            session,
            "面板下暂无在线节点",
            ("请确认面板网络与节点状态无误。", "未保存当前密钥，请重新发送有效 Key，或回复“取消”。"),
            "warning",
        )
        return

    # A newer request or cancellation can supersede this one during verification.
    if _pending_bindings.get(scope) is not pending:
        return
    _end_binding(scope, pending)
    if not await _store.bind_panel(group_id, panel_url, api_key, scope[2]):
        await _finish_dm_notice(session, "本群已关联面板", (), "warning")
        return
    _clear_client(group_id)

    node_count = len(daemons)
    await _finish_dm_notice(
        session,
        "MCSM 面板绑定已完成",
        (f"面板：{panel_url}", f"可用节点：{node_count}", "后续可在群内通过 /mcsm bind <节点 ID> 绑定具体实例。"),
        "success",
    )


def _instance_match_values(inst: dict) -> set[str]:
    cfg = inst.get("config", {}) or {}
    values = {
        _instance_display_name(inst),
        str(inst.get("instanceName") or ""),
        str(inst.get("name") or ""),
        str(cfg.get("nickname") or ""),
        _instance_uuid(inst),
        _instance_uuid(inst)[:8],
    }
    return {value.lower() for value in values if value}


def _find_candidate_by_token(instances: List[dict], token: str) -> tuple[int, dict] | None:
    token = token.strip()
    if not token:
        return None
    if token.isdigit():
        index = int(token)
        if 1 <= index <= len(instances):
            return index, instances[index - 1]
        return None
    lowered = token.lower()
    for index, inst in enumerate(instances, 1):
        if lowered in _instance_match_values(inst):
            return index, inst
    return None


def _parse_bind_selection(text: str, instances: List[dict]) -> tuple[list[tuple[int, dict, str]], list[str]]:
    selected: list[tuple[int, dict, str]] = []
    errors: list[str] = []
    for raw_line in text.replace(",", " ").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if any("=" in part for part in parts):
            for part in parts:
                if "=" not in part:
                    match = _find_candidate_by_token(instances, part)
                    if match:
                        selected.append((match[0], match[1], _default_alias(match[1])))
                    else:
                        errors.append(f"未找到 {part}")
                    continue
                left, alias = part.split("=", 1)
                match = _find_candidate_by_token(instances, left.strip())
                if match:
                    selected.append((match[0], match[1], alias.strip() or _default_alias(match[1])))
                else:
                    errors.append(f"未找到 {left.strip()}")
            continue
        if parts[0].isdigit() and len(parts) > 1 and not all(part.isdigit() for part in parts):
            match = _find_candidate_by_token(instances, parts[0])
            if match:
                selected.append((match[0], match[1], " ".join(parts[1:]).strip() or _default_alias(match[1])))
            else:
                errors.append(f"未找到 {parts[0]}")
            continue
        for part in parts:
            match = _find_candidate_by_token(instances, part)
            if match:
                selected.append((match[0], match[1], _default_alias(match[1])))
            else:
                errors.append(f"未找到 {part}")
    return selected, errors


def _split_command_text(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


async def _prompt_select(session: Session, title: str, items: list[Any], label_func) -> Any | None:
    _ensure('option_lines', 'parse_selection_index')
    lines = [title, *option_lines(items, label_func), "请发送对应序号选择，发送 cancel 取消。"]
    answer = await prompt(session, "\n".join(lines), timeout=60)
    plain = answer.extract_plain_text() if hasattr(answer, "extract_plain_text") else str(answer or "")
    if plain.strip().lower() in {"cancel", "q", "取消"}:
        return None
    index = parse_selection_index(answer, len(items))
    if index is None:
        return None
    return items[index]


async def _resolve_deploy_download(session: Session, options: DeployOptions, summary: dict[str, Any]) -> tuple[str, str, QFlashArchive | None]:
    _ensure('DeployOptions', 'QFlashArchive', 'QFlashError', 'is_qflash_url', 'preflight_qflash_archive', 'qflash_archive_label', 'qflash_download_url', 'resolve_qflash_archives')
    if not is_qflash_url(options.url):
        summary["package"] = "direct URL"
        return options.url, "server package", None

    archives = await resolve_qflash_archives(options.url)
    if len(archives) == 1:
        selected = archives[0]
    else:
        selected = await _prompt_select(session, "检测到闪传包含多个压缩包，请选择部署目标：", archives, qflash_archive_label)
        if selected is None:
            raise QFlashError("已取消闪传压缩包选择")

    assert isinstance(selected, QFlashArchive)
    summary["package"] = qflash_archive_label(selected)
    summary["package_size"] = qflash_archive_label(selected)
    if selected.expired_time:
        summary["package_expired_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(selected.expired_time))
    await preflight_qflash_archive(selected)
    fresh = await _refresh_qflash_download(options.url, selected, summary)
    return qflash_download_url(fresh), fresh.name, fresh


def _large_package_threshold_bytes() -> int:
    return max(1, mcsm_settings().deploy_large_package_mb) * 1024 * 1024


def _is_large_qflash_archive(item: QFlashArchive | None) -> bool:
    _ensure('QFlashArchive')
    return bool(item and int(item.size or 0) >= _large_package_threshold_bytes())


async def _refresh_qflash_download(source_url: str, selected: QFlashArchive, summary: dict[str, Any]) -> QFlashArchive:
    _ensure('QFlashArchive', 'refresh_qflash_archive')
    fresh = await refresh_qflash_archive(source_url, selected)
    summary["qflash_refresh_count"] = int(summary.get("qflash_refresh_count") or 0) + 1
    return fresh


def _daemon_label(daemon: dict) -> str:
    _ensure('daemon_id', 'daemon_name', 'java_runtime_image_labels')
    images = daemon.get("_dockerImages") or []
    image_preview = ", ".join(java_runtime_image_labels(images))
    suffix = f" | JDK/JRE: {image_preview or '无'}"
    return f"{daemon_name(daemon)} ({daemon_id(daemon)[:8]}){suffix}"


async def _select_deploy_daemon(session: Session, client: MCSMClient, options: DeployOptions) -> dict | None:
    _ensure('DeployOptions', 'find_daemon')
    daemons = await client.list_supported_docker_daemons()
    if not daemons:
        await _finish_notice(
            session,
            "未发现支持 Docker 部署的节点",
            ("请排查节点是否保持在线、Docker 环境是否就绪以及 daemon 守护进程权限是否充足。",),
            "warning",
        )
        return None
    if options.node:
        matches = find_daemon(daemons, options.node)
        if not matches:
            await _finish_notice(session, "未检索到匹配的 Docker 节点", (f"节点关键词: {options.node}",), "warning")
            return None
        if len(matches) == 1:
            return matches[0]
        selected = await _prompt_select(session, "符合条件的 Docker 节点较多，请选择目标：", matches, _daemon_label)
        if selected is None:
            await _finish_notice(session, "Docker 节点选择已取消", (), "warning")
        return selected
    if len(daemons) == 1:
        return daemons[0]
    selected = await _prompt_select(session, "请选择用于部署服务的 Docker 节点：", daemons, _daemon_label)
    if selected is None:
        await _finish_notice(session, "Docker 节点选择已取消", (), "warning")
    return selected


async def _select_deploy_image(session: Session, client: MCSMClient, daemon: dict, options: DeployOptions) -> dict | None:
    _ensure('DeployOptions', 'choose_default_java_images', 'daemon_id', 'find_images', 'image_display_name')
    did = daemon_id(daemon)
    images = list(daemon.get("_dockerImages") or [])
    if not images:
        images = await client.list_docker_images(did)
    if options.image:
        matches = find_images(images, options.image)
        if not matches:
            await _finish_notice(session, "未检索到匹配的 Docker 镜像", (f"镜像关键词: {options.image}",), "warning")
            return None
    else:
        matches = choose_default_java_images(images)
        if not matches:
            await _finish_notice(
                session,
                "当前节点缺失可用 Java 镜像",
                ("建议在面板预先拉取 Java 21 或 Java 17 镜像，亦可通过 --image 参数直接指定其他已有镜像。",),
                "warning",
            )
            return None
    if len(matches) == 1:
        return matches[0]
    selected = await _prompt_select(session, "请挑选所使用的 Docker 镜像：", matches, image_display_name)
    if selected is None:
        await _finish_notice(session, "Docker 镜像选择已取消", (), "warning")
    return selected


async def _toml_paths_for_instance(client: MCSMClient, uuid: str, daemon_id_value: str) -> list[str]:
    _ensure('find_instance_toml_paths')
    return await find_instance_toml_paths(client, uuid, daemon_id_value)


async def _frp_candidate_ports_for_instance(client: MCSMClient, uuid: str, daemon_id_value: str) -> tuple[set[int], list[str]]:
    _ensure('extract_frp_candidate_ports')
    ports: set[int] = set()
    targets = await _toml_paths_for_instance(client, uuid, daemon_id_value)
    for target in targets:
        try:
            content = await client.read_instance_file(uuid, daemon_id_value, target)
        except Exception as exc:
            logger.debug(f"[MCSM] 读取 FRP TOML {target} 失败: {type(exc).__name__}: {exc}")
            continue
        ports.update(extract_frp_candidate_ports(content))
    return ports, targets


async def _auto_deploy_port(client: MCSMClient, daemon_id_value: str) -> tuple[int, str]:
    _ensure('choose_deploy_port', 'is_frp_instance', 'running_instance_host_ports')
    instances = await client.get_daemon_instances(daemon_id_value)
    frp_instances = [
        inst for inst in instances
        if is_frp_instance(inst)
    ]
    if not frp_instances:
        raise RuntimeError("未指定 --port，且当前节点未找到名称包含 Frp 的实例，无法自动分配端口")

    candidates: set[int] = set()
    toml_paths: list[str] = []
    parsed_toml_paths: list[str] = []
    for inst in frp_instances:
        uuid = _instance_uuid(inst)
        if uuid:
            ports, paths = await _frp_candidate_ports_for_instance(client, uuid, daemon_id_value)
            candidates.update(ports)
            toml_paths.extend(paths)
            if ports:
                parsed_toml_paths.extend(paths)
    occupied = running_instance_host_ports(instances)
    if not candidates:
        instance_names = ", ".join(_instance_display_name(inst) for inst in frp_instances[:5])
        if len(frp_instances) > 5:
            instance_names += f" 等 {len(frp_instances)} 个"
        path_summary = "未扫描到 TOML" if not toml_paths else ", ".join(toml_paths[:5])
        if len(toml_paths) > 5:
            path_summary += f" 等 {len(toml_paths)} 个"
        raise RuntimeError(
            "未指定 --port，FRP 实例的 TOML 中未找到 remotePort/allowPorts/parseNumberRangePair 可用端口；"
            f"FRP 实例: {instance_names or '未知'}；TOML: {path_summary}；"
            f"候选端口: 0；当前节点运行中占用端口: {len(occupied)} 个"
        )

    port = choose_deploy_port(candidates, occupied)
    if not port:
        raise RuntimeError(
            "未指定 --port，FRP 候选端口均已被当前节点运行中的实例占用；"
            f"候选 {len(candidates)} 个，占用 {len(candidates & occupied)} 个"
        )
    source_paths = parsed_toml_paths or toml_paths
    source = ", ".join(source_paths[:3]) if source_paths else "未记录"
    if len(source_paths) > 3:
        source += f" 等 {len(source_paths)} 个"
    return port, f"FRP 自动分配: {port}，候选 {len(candidates)} 个，已占用 {len(candidates & occupied)} 个，TOML: {source}"


async def _finish_deploy_failure(
    session: Session,
    stage: str,
    error: str,
    summary: dict[str, Any],
    log_text: str = "",
) -> None:
    _ensure('diagnose_deploy_failure', 'redact_sensitive_text')
    lines = [
        f"阶段: {stage}",
        f"错误: {redact_sensitive_text(error)}",
    ]
    if summary.get("uuid"):
        lines.append("已保留现场，可在 MCSM 面板继续排查。")
    else:
        lines.append("未创建实例，请修正后重新执行部署。")
    if summary.get("transfer_package"):
        lines.append(f"中转压缩包: {redact_mcsm_sensitive_text(summary['transfer_package'])}")
    if summary.get("transfer_status"):
        lines.append(f"中转状态: {redact_mcsm_sensitive_text(summary['transfer_status'])}")
    if summary.get("extract_status"):
        lines.append(f"解压状态: {redact_mcsm_sensitive_text(summary['extract_status'])}")
    if summary.get("cleanup_status"):
        lines.append(f"清理状态: {redact_mcsm_sensitive_text(summary['cleanup_status'])}")
    if summary.get("deploy_cleanup_status"):
        lines.append(f"失败清理: {redact_mcsm_sensitive_text(summary['deploy_cleanup_status'])}")
    if summary.get("upload_repair_instance"):
        lines.append(f"权限修复实例: {redact_mcsm_sensitive_text(summary['upload_repair_instance'])}")
    if summary.get("upload_repair_status"):
        lines.append(f"权限修复状态: {redact_mcsm_sensitive_text(summary['upload_repair_status'])}")
    if summary.get("large_package_strategy"):
        lines.append(f"大包策略: {redact_mcsm_sensitive_text(summary['large_package_strategy'])}")
    if summary.get("large_package_remote_retry"):
        lines.append(f"大包远程重试: {redact_mcsm_sensitive_text(summary['large_package_remote_retry'])}")
    if summary.get("qflash_refresh_count"):
        lines.append(f"闪传直链刷新: {summary['qflash_refresh_count']} 次")
    if summary.get("remote_install_url_variant"):
        lines.append(f"直链候选: {redact_mcsm_sensitive_text(summary['remote_install_url_variant'])}")
    if summary.get("remote_install_retry_status"):
        lines.append(f"远程直链安装: {redact_mcsm_sensitive_text(summary['remote_install_retry_status'])}")
    advice = await diagnose_deploy_failure(stage, error, log_text=log_text, summary=summary)
    if advice:
        lines.append("LLM 诊断建议:")
        lines.extend(advice.splitlines()[:8])
    await _finish_notice(session, "MCSM Docker 部署失败", tuple(lines), "error")


async def _auto_remediate_deploy_start(
    client: MCSMClient,
    uuid: str,
    daemon_id_value: str,
    start_error: str,
    log_text: str,
    summary: dict[str, Any],
) -> tuple[bool, str, list[str]]:
    """Apply deterministic automatic repairs after a new Minecraft instance starts."""
    _ensure('EULA_REMEDIATION_TEXT', 'needs_eula_remediation', 'remediation_summary')
    actions: list[str] = []
    if not needs_eula_remediation(start_error, log_text):
        return False, log_text, actions

    await client.write_instance_file(uuid, daemon_id_value, "eula.txt", EULA_REMEDIATION_TEXT)
    actions.append("已写入 eula.txt=eula=true")

    restart_result = await client.start_instance(uuid, daemon_id_value)
    if restart_result.get("status") != 200:
        error = MCSMClient._api_error_message(restart_result)
        actions.append(f"重启失败: {error}")
        summary["auto_remediation"] = remediation_summary(actions)
        return False, log_text, actions

    actions.append("已重新启动实例")
    await _asyncio.sleep(8)
    fixed_log = await client.get_instance_output(uuid, daemon_id_value, size=128)
    summary["auto_remediation"] = remediation_summary(actions)
    return True, fixed_log, actions


def _instance_uuid(instance: dict[str, Any]) -> str:
    return str(instance.get("instanceUuid") or instance.get("uuid") or instance.get("id") or "").strip()


def _instance_label(instance: dict[str, Any]) -> str:
    config = instance.get("config")
    if isinstance(config, dict):
        name = config.get("nickname") or config.get("name") or config.get("remarks")
        if name:
            return str(name)
    return str(instance.get("nickname") or instance.get("instanceName") or instance.get("name") or instance.get("remarks") or _instance_uuid(instance)[:8])


async def _retry_upload_after_permission_repair(
    session: Session,
    client: MCSMClient,
    uuid: str,
    daemon_id_value: str,
    local_file: Path,
    summary: dict[str, Any],
) -> str:
    _ensure('is_permission_repair_instance', 'remediation_summary')
    try:
        instances = await client.get_daemon_instances(daemon_id_value)
    except Exception as exc:
        summary["upload_repair_status"] = f"查找权限修复实例失败: {type(exc).__name__}: {redact_mcsm_sensitive_text(exc)}"
        raise

    repair = next((inst for inst in instances if is_permission_repair_instance(inst)), None)
    if not repair:
        summary["upload_repair_status"] = "未找到同节点权限修复实例"
        raise RuntimeError("上传权限修复失败: 未找到同节点权限修复实例 0-AAA卡权限解决脚本")

    repair_uuid = _instance_uuid(repair)
    repair_name = _instance_label(repair)
    if not repair_uuid:
        summary["upload_repair_status"] = f"权限修复实例 {repair_name} 缺少 UUID"
        raise RuntimeError(f"上传权限修复失败: 权限修复实例 {repair_name} 缺少 UUID")

    await session.send(f"检测到上传权限受限，正在调用同节点权限修复实例：{repair_name}...")
    summary["upload_repair_instance"] = repair_name
    summary["upload_repair_status"] = "已启动权限修复实例，准备重试上传"
    start_result = await client.start_instance(repair_uuid, daemon_id_value)
    if start_result.get("status") != 200:
        err = MCSMClient._api_error_message(start_result)
        summary["upload_repair_status"] = f"启动权限修复实例失败: {err}"
        raise RuntimeError(f"上传权限修复失败: 启动 {repair_name} 失败: {err}")

    await _asyncio.sleep(12)
    summary["upload_repair_status"] = "已执行权限修复实例并重试上传"
    uploaded_name = await client.upload_file_to_instance(uuid, daemon_id_value, local_file, upload_dir="/")
    summary["auto_remediation"] = remediation_summary(
        [str(summary.get("auto_remediation", "")), "已执行权限修复实例并重试上传"]
    )
    return uploaded_name


async def _retry_remote_install_after_upload_failure(
    client: MCSMClient,
    uuid: str,
    daemon_id_value: str,
    install_url: str,
    package_name: str,
    alias: str,
    summary: dict[str, Any],
    upload_error: Exception,
    qflash_source_url: str = "",
    qflash_archive: QFlashArchive | None = None,
) -> None:
    _ensure('QFlashArchive', 'qflash_download_url_candidates')
    summary["remote_install_retry_status"] = "上传失败后尝试 daemon 远程下载直链安装"
    install_urls = [install_url]
    if qflash_source_url and qflash_archive is not None:
        qflash_archive = await _refresh_qflash_download(qflash_source_url, qflash_archive, summary)
        install_urls = qflash_download_url_candidates(qflash_archive)
        package_name = qflash_archive.name
    last_remote_exc: Exception | None = None
    last_attempt = 0
    for index, candidate_url in enumerate(install_urls, 1):
        try:
            await client.install_instance_from_url(uuid, daemon_id_value, candidate_url, title=f"{alias} {package_name}")
        except Exception as remote_exc:
            last_remote_exc = remote_exc
            last_attempt = index
            summary["remote_install_retry_status"] = (
                f"远程下载直链安装第 {index}/{len(install_urls)} 次失败: "
                f"{type(remote_exc).__name__}: {redact_mcsm_sensitive_text(remote_exc)}"
            )
            continue
        summary["remote_install_retry_status"] = "远程下载直链安装成功"
        if len(install_urls) > 1:
            summary["remote_install_url_variant"] = f"{index}/{len(install_urls)}"
        summary["transfer_status"] = "Bot 上传失败，已改用 daemon 远程下载直链安装"
        return

    assert last_remote_exc is not None
    remote_exc = last_remote_exc
    if len(install_urls) > 1:
        summary["remote_install_url_variant"] = f"全部失败 ({last_attempt}/{len(install_urls)})"
    upload_text = redact_mcsm_sensitive_text(upload_error)
    remote_text = redact_mcsm_sensitive_text(remote_exc)
    summary["remote_install_retry_status"] = (
        f"远程下载直链安装失败: {type(remote_exc).__name__}: {remote_text}"
    )
    raise RuntimeError(
        "上传到 daemon 失败，且远程下载直链安装也失败: "
        f"上传错误={type(upload_error).__name__}: {upload_text}; "
        f"远程安装错误={type(remote_exc).__name__}: {remote_text}"
    ) from upload_error


async def _retry_large_qflash_remote_install(
    client: MCSMClient,
    uuid: str,
    daemon_id_value: str,
    source_url: str,
    selected: QFlashArchive,
    alias: str,
    summary: dict[str, Any],
    first_error: Exception,
) -> tuple[bool, str, QFlashArchive]:
    _ensure('QFlashArchive', 'qflash_download_url', 'qflash_download_url_candidates')
    if not _is_large_qflash_archive(selected):
        return False, qflash_download_url(selected), selected

    summary["large_package_strategy"] = f"启用大包直链刷新重试，阈值 {_large_package_threshold_bytes() // 1024 // 1024} MiB"
    fresh = await _refresh_qflash_download(source_url, selected, summary)
    install_urls = qflash_download_url_candidates(fresh)
    last_exc: Exception | None = None
    for index, install_url in enumerate(install_urls, 1):
        try:
            await client.install_instance_from_url(uuid, daemon_id_value, install_url, title=f"{alias} {fresh.name}")
        except Exception as retry_exc:
            last_exc = retry_exc
            summary["large_package_remote_retry"] = (
                f"大包远程安装刷新重试第 {index}/{len(install_urls)} 次失败: "
                f"{type(retry_exc).__name__}: {redact_mcsm_sensitive_text(retry_exc)}"
            )
            logger.warning(
                f"[MCSM] 大包远程安装刷新重试失败: first={type(first_error).__name__}: "
                f"{redact_mcsm_sensitive_text(first_error)}; retry={type(retry_exc).__name__}: "
                f"{redact_mcsm_sensitive_text(retry_exc)}"
            )
            continue

        summary["large_package_remote_retry"] = "大包远程安装刷新重试成功"
        if len(install_urls) > 1:
            summary["remote_install_url_variant"] = f"{index}/{len(install_urls)}"
        return True, install_url, fresh

    install_url = install_urls[-1] if install_urls else qflash_download_url(fresh)
    if last_exc is not None:
        summary["large_package_remote_retry"] = (
            f"大包远程安装刷新重试失败: {type(last_exc).__name__}: {redact_mcsm_sensitive_text(last_exc)}"
        )
    if len(install_urls) > 1:
        summary["remote_install_url_variant"] = f"全部失败 ({len(install_urls)}/{len(install_urls)})"
    return False, install_url, fresh


async def _cleanup_failed_deploy_instance(
    client: MCSMClient,
    uuid: str,
    daemon_id_value: str,
    summary: dict[str, Any],
) -> None:
    if not uuid or not daemon_id_value:
        return
    if summary.get("deploy_cleanup_status"):
        return
    try:
        await client.delete_instance(uuid, daemon_id_value, delete_files=False)
        summary["deploy_cleanup_status"] = "已自动删除本次创建的实例配置，实例文件已保留"
    except Exception as cleanup_exc:
        summary["deploy_cleanup_status"] = (
            "自动删除本次创建的实例失败，已保留现场: "
            f"{type(cleanup_exc).__name__}: {redact_mcsm_sensitive_text(cleanup_exc)}"
        )
        logger.warning(
            f"[MCSM] deploy 失败后自动删除实例失败: {type(cleanup_exc).__name__}: "
            f"{redact_mcsm_sensitive_text(cleanup_exc)}"
        )


async def _cmd_deploy(session: Session, group_id: str, user_id: str, args_text: str) -> None:
    _ensure('apply_archive_start_fallback', 'apply_auto_port_alias', 'daemon_id', 'daemon_name', 'detect_archive_start_command', 'detect_deploy_start_command', 'diagnose_deploy_failure', 'download_qflash_archive', 'extract_created_instance_uuid', 'image_display_name', 'is_extract_gateway_timeout_error', 'is_upload_permission_error', 'log_looks_suspicious', 'needs_eula_remediation', 'parse_deploy_args', 'remediation_summary', 'safe_archive_filename', 'wait_for_deploy_start_command')
    bot = session.account
    event = session.event
    permission_error = await _require_group_manager(bot, event, group_id, user_id)
    if permission_error:
        await _finish_error(session, permission_error)
        return

    parsed = parse_deploy_args(_split_command_text(args_text))
    if parsed.errors or parsed.options is None:
        await _finish_notice(session, "deploy 指令参数有误", tuple(parsed.errors), "warning")
        return
    options = parsed.options
    if not options.alias:
        await _finish_notice(session, "deploy 指令参数有误", ("实例别名不可为空。",), "warning")
        return

    client = get_client(group_id)
    if client is None:
        await _finish_notice(session, "本群尚未关联 MCSM 面板", ("请先执行 /mcsm bind <面板地址> 进行面板关联。",), "warning")
        return

    summary: dict[str, Any] = {
        "alias": options.alias,
        "requested_alias": options.alias,
        "port": options.port,
        "memory_mb": options.memory_mb,
    }
    start_command = ""
    start_source = ""
    archive_start_command = ""
    archive_start_source = ""
    uuid = ""
    did = ""
    stage = "部署准备"
    try:
        stage = "解析下载链接"
        await session.send("开始部署流程：正在解析资源链接并检测节点与环境...")
        install_url, package_name, qflash_archive = await _resolve_deploy_download(session, options, summary)

        stage = "检测 Docker 节点"
        daemon = await _select_deploy_daemon(session, client, options)
        if daemon is None:
            return
        did = daemon_id(daemon)
        summary["daemon"] = _daemon_label(daemon)

        if not options.port:
            stage = "自动分配端口"
            allocated_port, port_source = await _auto_deploy_port(client, did)
            options.port = allocated_port
            final_alias = apply_auto_port_alias(options.alias, allocated_port)
            if final_alias != options.alias:
                summary["alias_change"] = f"{options.alias} -> {final_alias}"
                options.alias = final_alias
            summary["port"] = allocated_port
            summary["alias"] = options.alias
            summary["port_source"] = port_source

        if _store.alias_exists(group_id, options.alias):
            lines = [f"别名: {options.alias}"]
            if summary.get("alias_change"):
                lines.append(f"别名调整: {summary['alias_change']}")
            await _finish_notice(session, "该实例别名已被占用", tuple(lines), "warning")
            return

        stage = "选择 Docker 镜像"
        image = await _select_deploy_image(session, client, daemon, options)
        if image is None:
            return
        image_name = image_display_name(image)
        summary["image"] = image_name

        if options.dry_run:
            await _finish_notice(
                session,
                "MCSM Docker 部署预检通过",
                (
                    f"别名: {options.alias}",
                    *((f"别名调整: {summary['alias_change']}",) if summary.get("alias_change") else ()),
                    f"节点: {_daemon_label(daemon)}",
                    f"镜像: {image_name}",
                    f"压缩包: {summary.get('package', package_name)}",
                    f"端口: {options.port}:25565/tcp",
                    f"端口来源: {summary.get('port_source', '用户指定')}",
                    "当前仅为预检模拟；若确认无误，请移除 --dry-run 参数正式执行部署。",
                ),
                "success",
            )
            return

        stage = "创建 Docker 实例"
        await session.send("正在创建容器实例并部署文件包...")
        create_data = await client.create_docker_instance(
            did,
            options.alias,
            image_name,
            options.command or "sh ./start.sh",
            options.port,
            options.memory_mb,
        )
        uuid = extract_created_instance_uuid(create_data)
        if not uuid:
            raise RuntimeError(f"创建实例成功但无法解析实例 UUID: {create_data}")
        summary["uuid"] = uuid[:8]

        stage = "安装压缩包"
        try:
            await client.install_instance_from_url(uuid, did, install_url, title=f"{options.alias} {package_name}")
        except Exception as exc:
            if qflash_archive is None:
                raise
            remote_retry_succeeded, install_url, qflash_archive = await _retry_large_qflash_remote_install(
                client,
                uuid,
                did,
                options.url,
                qflash_archive,
                options.alias,
                summary,
                exc,
            )
            if remote_retry_succeeded:
                package_name = qflash_archive.name
            else:
                package_name = qflash_archive.name
            if remote_retry_succeeded:
                await _asyncio.sleep(2)
                stage = "扫描启动脚本"
                if not start_command:
                    start_command, start_source = await detect_deploy_start_command(
                        client,
                        uuid,
                        did,
                        options.memory_mb,
                        options.command,
                    )
                start_command, start_source, used_archive_fallback = apply_archive_start_fallback(
                    start_command,
                    start_source,
                    archive_start_command,
                    archive_start_source,
                )
                if not start_command:
                    summary["start_source"] = start_source
                    raise RuntimeError(start_source)
                summary["start_command"] = start_command
                summary["start_source"] = start_source
                stage = "更新启动命令"
                await client.update_instance_start_command(uuid, did, start_command)

                stage = "启动实例"
                start_result = await client.start_instance(uuid, did)
                if start_result.get("status") != 200:
                    start_error = MCSMClient._api_error_message(start_result)
                    remediated, log_text, actions = await _auto_remediate_deploy_start(
                        client,
                        uuid,
                        did,
                        start_error,
                        "",
                        summary,
                    )
                    if not remediated:
                        if actions:
                            raise RuntimeError(f"{start_error}; 自动修复: {remediation_summary(actions)}")
                        raise RuntimeError(start_error)
                else:
                    await _asyncio.sleep(5)
                    log_text = await client.get_instance_output(uuid, did, size=64)
                    if needs_eula_remediation("", log_text):
                        remediated, log_text, actions = await _auto_remediate_deploy_start(
                            client,
                            uuid,
                            did,
                            "",
                            log_text,
                            summary,
                        )
                        if not remediated and actions:
                            raise RuntimeError(f"启动后自动修复失败: {remediation_summary(actions)}")

                await _store.bind_instance(group_id, options.alias, uuid, did)
                lines = [
                    f"别名: {options.alias}",
                    f"节点: {daemon_name(daemon)} ({did[:8]})",
                    f"镜像: {image_name}",
                    f"压缩包: {summary.get('package', package_name)}",
                    f"端口: {options.port}:25565/tcp",
                    f"启动命令: {start_command}",
                    f"实例: {uuid[:8]}",
                ]
                if summary.get("alias_change"):
                    lines.insert(1, f"别名调整: {summary['alias_change']}")
                if summary.get("port_source"):
                    lines.append(f"端口来源: {summary['port_source']}")
                if summary.get("package_expired_at"):
                    lines.append(f"闪传过期: {summary['package_expired_at']}")
                if summary.get("large_package_remote_retry"):
                    lines.append(f"大包远程重试: {summary['large_package_remote_retry']}")
                if summary.get("qflash_refresh_count"):
                    lines.append(f"闪传直链刷新: {summary['qflash_refresh_count']} 次")
                if summary.get("remote_install_url_variant"):
                    lines.append(f"直链候选: {summary['remote_install_url_variant']}")
                if summary.get("auto_remediation"):
                    lines.append(f"自动修复: {summary['auto_remediation']}")
                await _finish_notice(session, "MCSM Docker 部署完成", tuple(lines), "success")
                return
            logger.warning(
                f"[MCSM] 闪传远程安装失败，切换 Bot 中转上传: {type(exc).__name__}: "
                f"{redact_mcsm_sensitive_text(exc)}"
            )
            stage = "下载中转"
            await session.send("远程拉取失败，正在切换至机器人中转上传模式...")
            filename = safe_archive_filename(qflash_archive.name)
            with tempfile.TemporaryDirectory(prefix="mcsm-qflash-") as temp_dir:
                local_file = Path(temp_dir) / filename
                qflash_archive = await _refresh_qflash_download(options.url, qflash_archive, summary)
                await download_qflash_archive(qflash_archive, local_file)
                summary["transfer_status"] = "已下载到 Bot 临时目录"
                archive_start_command, archive_start_source = await _asyncio.to_thread(
                    detect_archive_start_command,
                    local_file,
                    options.memory_mb,
                    options.command,
                )
                if archive_start_command:
                    summary["archive_start_source"] = archive_start_source

                stage = "上传到 daemon"
                remote_install_fallback_succeeded = False
                try:
                    uploaded_name = await client.upload_file_to_instance(uuid, did, local_file, upload_dir="/")
                except Exception as upload_exc:
                    if is_upload_permission_error(upload_exc):
                        summary["upload_repair_status"] = f"上传权限异常，准备执行修复实例: {redact_mcsm_sensitive_text(upload_exc)}"
                        try:
                            uploaded_name = await _retry_upload_after_permission_repair(session, client, uuid, did, local_file, summary)
                        except Exception as repair_exc:
                            stage = "远程直链安装重试"
                            await _retry_remote_install_after_upload_failure(
                                client,
                                uuid,
                                did,
                                install_url,
                                package_name,
                                options.alias,
                                summary,
                                repair_exc,
                                options.url,
                                qflash_archive,
                            )
                            remote_install_fallback_succeeded = True
                    else:
                        stage = "远程直链安装重试"
                        await _retry_remote_install_after_upload_failure(
                            client,
                            uuid,
                            did,
                            install_url,
                            package_name,
                            options.alias,
                            summary,
                            upload_exc,
                            options.url,
                            qflash_archive,
                        )
                        remote_install_fallback_succeeded = True

                if not remote_install_fallback_succeeded:
                    summary["transfer_package"] = uploaded_name
                    summary["transfer_status"] = "已上传到 daemon"

                    stage = "解压压缩包"
                    try:
                        await client.extract_instance_archive(uuid, did, uploaded_name, target="/")
                        summary["extract_status"] = "解压接口已返回成功"
                    except Exception as extract_exc:
                        if not is_extract_gateway_timeout_error(extract_exc):
                            raise
                        summary["extract_timeout_waited"] = True
                        summary["extract_status"] = "解压接口超时，已进入后台轮询"
                        stage = "等待后台解压"
                        start_command, start_source = await wait_for_deploy_start_command(
                            client,
                            uuid,
                            did,
                            options.memory_mb,
                            options.command,
                            wait_seconds=180,
                            interval_seconds=5,
                        )
                        start_command, start_source, used_archive_fallback = apply_archive_start_fallback(
                            start_command,
                            start_source,
                            archive_start_command,
                            archive_start_source,
                            api_label="API 等待结果",
                        )
                        if used_archive_fallback:
                            logger.warning("[MCSM] 后台解压等待未识别启动命令，使用压缩包内容推断: {}", archive_start_source)
                        if not start_command:
                            raise RuntimeError(start_source)

                    stage = "删除临时压缩包"
                    try:
                        await client.delete_instance_file(uuid, did, uploaded_name)
                        summary["cleanup_status"] = "已删除上传压缩包"
                    except Exception as cleanup_exc:
                        summary["cleanup_status"] = "删除上传压缩包失败，已保留现场"
                        logger.warning(
                            f"[MCSM] 删除中转压缩包失败，已保留现场: {type(cleanup_exc).__name__}: "
                            f"{redact_mcsm_sensitive_text(cleanup_exc)}"
                        )
        await _asyncio.sleep(2)

        stage = "扫描启动脚本"
        await session.send("正在匹配启动命令并尝试启动服务...")
        if not start_command:
            start_command, start_source = await detect_deploy_start_command(
                client,
                uuid,
                did,
                options.memory_mb,
                options.command,
            )
        start_command, start_source, used_archive_fallback = apply_archive_start_fallback(
            start_command,
            start_source,
            archive_start_command,
            archive_start_source,
        )
        if used_archive_fallback:
            logger.warning("[MCSM] API 文件扫描未识别启动命令，使用压缩包内容推断: {}", archive_start_source)
        if not start_command:
            summary["start_source"] = start_source
            raise RuntimeError(start_source)
        summary["start_command"] = start_command
        summary["start_source"] = start_source
        stage = "更新启动命令"
        await client.update_instance_start_command(uuid, did, start_command)

        stage = "启动实例"
        start_result = await client.start_instance(uuid, did)
        if start_result.get("status") != 200:
            start_error = MCSMClient._api_error_message(start_result)
            remediated, log_text, actions = await _auto_remediate_deploy_start(
                client,
                uuid,
                did,
                start_error,
                "",
                summary,
            )
            if not remediated:
                if actions:
                    raise RuntimeError(f"{start_error}; 自动修复: {remediation_summary(actions)}")
                raise RuntimeError(start_error)
        else:
            await _asyncio.sleep(5)
            log_text = await client.get_instance_output(uuid, did, size=64)
            if needs_eula_remediation("", log_text):
                remediated, log_text, actions = await _auto_remediate_deploy_start(
                    client,
                    uuid,
                    did,
                    "",
                    log_text,
                    summary,
                )
                if not remediated and actions:
                    raise RuntimeError(f"启动后自动修复失败: {remediation_summary(actions)}")

        await _store.bind_instance(group_id, options.alias, uuid, did)
        lines = [
            f"别名: {options.alias}",
            f"节点: {daemon_name(daemon)} ({did[:8]})",
            f"镜像: {image_name}",
            f"压缩包: {summary.get('package', package_name)}",
            f"端口: {options.port}:25565/tcp",
            f"启动命令: {start_command}",
            f"实例: {uuid[:8]}",
        ]
        if summary.get("alias_change"):
            lines.insert(1, f"别名调整: {summary['alias_change']}")
        if summary.get("port_source"):
            lines.append(f"端口来源: {summary['port_source']}")
        if summary.get("package_expired_at"):
            lines.append(f"闪传过期: {summary['package_expired_at']}")
        if summary.get("extract_timeout_waited"):
            lines.append("解压接口曾超时，已通过后台轮询确认完成。")
        if summary.get("remote_install_retry_status") == "远程下载直链安装成功":
            lines.append("安装方式: daemon 远程下载直链")
        if summary.get("remote_install_url_variant"):
            lines.append(f"直链候选: {summary['remote_install_url_variant']}")
        if summary.get("archive_start_source") and str(summary.get("start_source", "")).startswith(str(summary["archive_start_source"])):
            lines.append("启动命令来源: 压缩包内容推断。")
        if summary.get("auto_remediation"):
            lines.append(f"自动修复: {summary['auto_remediation']}")
        if log_looks_suspicious(log_text):
            advice = await diagnose_deploy_failure("启动日志检查", "启动后日志疑似异常", log_text=log_text, summary=summary)
            if advice:
                lines.append("启动日志疑似异常，LLM 建议:")
                lines.extend(advice.splitlines()[:6])
        await _finish_notice(session, "MCSM Docker 部署完成", tuple(lines), "success")
        return
    except ExitState:
        raise
    except Exception as exc:
        logger.warning(f"[MCSM] Docker deploy failed: {type(exc).__name__}: {redact_mcsm_sensitive_text(exc)}")
        if uuid and did:
            await _cleanup_failed_deploy_instance(client, uuid, did, summary)
        await _finish_deploy_failure(session, stage, str(exc), summary)


@listen(MessageCreatedEvent)
async def handle_dm_binding(session: Session):
    event = session.event
    if event.channel.type != ChannelType.DIRECT:
        return
    scope = (*account_key(session.account), event_user_id(event))
    pending = _pending_bindings.get(scope)
    if pending is None:
        return
    if pending.panel_url:
        await _handle_dm_key(session, scope, pending)
    else:
        await _handle_dm_bind(session, scope, pending)


async def _handle_dm_bind(session: Session, scope: _BindScope, pending: _PendingBinding):
    _ensure('daemon_id')
    event = session.event
    text = event_plain_text(event).strip()
    if text in ("取消", "cancel", "Cancel", "q", "Q"):
        _end_binding(scope, pending)
        await _finish_dm_notice(session, "实例批量关联已取消", (), "warning")
        return

    instances = pending.instances
    selected, errors = _parse_bind_selection(text, instances)
    if not selected:
        await _finish_dm_notice(
            session,
            "未能匹配到有效实例",
            tuple(errors[:8]) or ("请发送需要绑定的实例编号或名称，输入“取消”可中止操作。",),
            "error",
        )
        return

    _end_binding(scope, pending)
    group_id = pending.group_id
    daemon_id = pending.daemon_id
    seen_uuid: set[str] = set()
    added: list[str] = []
    skipped: list[str] = []

    for index, inst, alias in selected:
        uuid = _instance_uuid(inst)
        alias = re.sub(r"\s+", "_", alias.strip())[:64]
        if not uuid:
            skipped.append(f"{index}: 缺少 UUID")
            continue
        if uuid in seen_uuid:
            continue
        seen_uuid.add(uuid)
        existing_alias = _store.find_instance_by_uuid(group_id, uuid)
        if existing_alias:
            skipped.append(f"{index}: 已绑定为 {existing_alias}")
            continue
        if not alias:
            alias = _default_alias(inst)
        if _store.alias_exists(group_id, alias):
            skipped.append(f"{index}: 别名 {alias} 已存在")
            continue
        await _store.bind_instance(group_id, alias, uuid, daemon_id)
        added.append(f"{alias} ({uuid[:8]})")

    lines: list[str] = []
    if added:
        lines.append("成功绑定:")
        lines.extend(added[:20])
    if skipped or errors:
        lines.append("跳过:")
        lines.extend((skipped + errors)[:20])
    await _finish_dm_notice(
        session,
        f"批量绑定完成：共 {len(added)} 个实例添加成功",
        tuple(lines) if lines else ("未产生任何变更。",),
        "success" if added else "warning",
    )
mcsm = Alconna(["mcsm"], Args["rest;?", MultiVar(AnyString)])


@command.on(mcsm)
async def handle_mcsm(session: Session, rest: Match[tuple[str, ...]]):
    """MCSM 主命令 - 子命令路由。"""
    event = session.event
    text = get_rest(rest)
    parts = text.split() if text else []
    subcmd = parts[0].lower() if parts else ""

    group_id = _get_group_id(event)
    user_id = _get_user_id(event)

    # 无子命令 -> list
    if not subcmd:
        return await _cmd_list(session, group_id, user_id)

    # help
    if subcmd in ("help", "帮助"):
        await session.send(_help_tip())
        return

    # bind <panel_url>
    if subcmd == "bind":
        arg1 = parts[1] if len(parts) > 1 else ""
        if arg1 and ("://" in arg1 or arg1.startswith("http") or (":" in arg1 and "/" in arg1)):
            return await _cmd_bind_panel(session, group_id, user_id, arg1)
        return await _cmd_bind_instance(session, group_id, user_id, parts)

    # unbindpanel
    if subcmd in ("unbindpanel", "解绑面板"):
        return await _cmd_unbind_panel(session, group_id, user_id)

    # 以下需要面板已绑定
    if not _store.has_panel(group_id):
        await _finish_notice(
            session,
            "本群尚未关联 MCSM 面板",
            ("请发送 /mcsm bind <面板地址> 完成面板关联。", _help_tip()),
            "warning",
        )
        return

    # deploy <alias> <url> --port <host_port>
    if subcmd in ("deploy", "部署"):
        deploy_text = text.split(None, 1)[1] if len(text.split(None, 1)) > 1 else ""
        return await _cmd_deploy(session, group_id, user_id, deploy_text)

    # list
    if subcmd in ("list", "列表"):
        show_all = any(p in ("-a", "--all", "all", "全部") for p in parts[1:])
        return await _cmd_list(session, group_id, user_id, show_all=show_all)

    # status
    if subcmd in ("status", "info"):
        alias = parts[1] if len(parts) > 1 else ""
        return await _cmd_status(session, group_id, alias)

    # start
    if subcmd in ("start", "启动", "open"):
        alias = parts[1] if len(parts) > 1 else ""
        return await _cmd_instance_action(session, group_id, user_id, "open", alias)

    # stop
    if subcmd in ("stop", "停止"):
        alias = parts[1] if len(parts) > 1 else ""
        return await _cmd_instance_action(session, group_id, user_id, "stop", alias)

    # start
    if subcmd in ("restart", "重启"):
        alias = parts[1] if len(parts) > 1 else ""
        return await _cmd_instance_action(session, group_id, user_id, "restart", alias)

    # kill
    if subcmd in ("kill", "强制结束", "强杀"):
        alias = parts[1] if len(parts) > 1 else ""
        return await _cmd_instance_action(session, group_id, user_id, "kill", alias)

    # cmd
    if subcmd in ("cmd", "命令", "exec"):
        cmd_parts = text.split(None, 2)
        alias = cmd_parts[1] if len(cmd_parts) > 1 else ""
        command = cmd_parts[2] if len(cmd_parts) > 2 else ""
        return await _cmd_instance_action(session, group_id, user_id, "command", alias, extra=command)

    # log
    if subcmd in ("log", "日志"):
        alias, log_limit, log_error = _parse_log_args(parts)
        if log_error:
            await _finish_error(session, log_error)
            return
        return await _cmd_log(session, group_id, user_id, alias, log_limit=log_limit)

    # ── hide / unhide
    if subcmd in ("hide", "隐藏"):
        alias = parts[1] if len(parts) > 1 else ""
        return await _cmd_hide(session, group_id, user_id, alias, True)
    if subcmd in ("unhide", "取消隐藏", "显示"):
        alias = parts[1] if len(parts) > 1 else ""
        return await _cmd_hide(session, group_id, user_id, alias, False)

    # helpers
    if subcmd == "unbind":
        alias = parts[1] if len(parts) > 1 else ""
        return await _cmd_unbind(session, group_id, user_id, alias)
    if subcmd in ("delete", "del", "remove", "删除"):
        alias = parts[1] if len(parts) > 1 else ""
        delete_files = any(p in ("--files", "--delete-files", "--file", "文件") for p in parts[2:])
        return await _cmd_delete_instance(session, group_id, user_id, alias, delete_files=delete_files)

    # admin
    if subcmd == "admin":
        return await _cmd_admin(session, group_id, user_id, parts)

    # 模糊匹配 -> 查状态
    instances = _store.get_group_instances(group_id)
    if text in instances:
        return await _cmd_status(session, group_id, text)
    matches = _store.find_instance_by_name(group_id, text)
    if len(matches) == 1:
        return await _cmd_status(session, group_id, matches[0])
    if len(matches) > 1:
        lines = [f"匹配到多个同名实例：{text}"]
        for m in matches:
            lines.append(f"  {m}")
        lines.append("请提供完整的实例别名。")
        await _finish_notice(session, "匹配到多个实例", lines[1:], "warning")
        return

    await _finish_notice(
        session,
        f"未知指令：{text}",
        ("可用指令：list | status | start | stop | restart | kill", "cmd | log | bind | unbind | delete | admin | hide | unhide | deploy", _help_tip()),
        "warning",
    )


#  命令实现

# bind panel

async def _cmd_bind_panel(
    session: Session, group_id: str, user_id: str, panel_url: str,
):
    """绑定 MCSM 面板到当前群。"""
    bot = session.account
    event = session.event
    if not group_id:
        await _finish_error(session, "该指令须在群聊环境中运行。")
        return
    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return

    if _store.has_panel(group_id):
        existing = _store.get_panel(group_id)
        await _finish_notice(
            session,
            "本群已关联面板",
            (
                f"面板地址: {existing[0] if existing else '/'}",
                "面板已完成绑定；可使用 /mcsm bind <节点ID> 关联具体实例。",
                "如需更换关联面板，请先执行 /mcsm unbindpanel 解绑当前配置。",
            ),
            "warning",
        )
        return

    url = panel_url.rstrip("/")
    if not url.startswith("http"):
        url = f"http://{url}"

    scope = (*account_key(bot), user_id)
    pending = _PendingBinding(group_id, panel_url=url)
    _start_binding(scope, pending)
    try:
        if not accepts_proactive(bot):
            await _finish_notice(
                session,
                "面板地址已记录",
                (f"面板：{url}", "当前机器人无法主动发私信，请主动私聊机器人发送对应的 API Key（5 分钟内有效，发送「取消」放弃）。"),
                "success",
            )
            return
        await _send_private(bot, user_id, MessageChain([Text(str(
            f"请直接回复本条私聊消息以提供 MCSM API Key：\n"
            f"面板地址：{url}\n\n"
            f"可在 MCSM 控制面板的“API 密钥”管理页获取。\n"
            f"若需放弃本次关联，请回复“取消”。"
        ))]))
    except ExitState:
        raise
    except _asyncio.CancelledError:
        _end_binding(scope, pending)
        raise
    except Exception as e:
        logger.warning("[MCSM] 发送 API Key 提示失败: {}", type(e).__name__)
        _end_binding(scope, pending)
        await _finish_notice(session, "私聊消息发送失败", ("请先添加机器人为好友，再重试接收私信。",), "error")
        return

    await _finish_notice(session, "面板地址已记录", (f"面板：{url}", "请前往机器人私聊窗口发送对应的 API Key。"), "success")


# bind panel

async def _cmd_unbind_panel(session: Session, group_id: str, user_id: str):
    bot = session.account
    event = session.event
    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return
    if not _store.has_panel(group_id):
        await _finish_notice(session, "本群尚未关联 MCSM 面板", (), "warning")
        return
    await _store.clear_panel(group_id)
    _clear_client(group_id)
    await _finish_notice(session, "MCSM 面板解绑成功", ("已清除当前群聊的所有实例关联数据。",), "success")


def _instance_uuid(inst: dict) -> str:
    return str(inst.get("instanceUuid") or inst.get("uuid") or "")


def _instance_display_name(inst: dict) -> str:
    cfg = inst.get("config", {}) or {}
    return str(
        cfg.get("nickname")
        or inst.get("instanceName")
        or inst.get("name")
        or _instance_uuid(inst)[:8]
        or "unknown"
    )


def _default_alias(inst: dict) -> str:
    alias = re.sub(r"\s+", "_", _instance_display_name(inst).strip())
    alias = alias.strip("_")
    return alias[:64] or _instance_uuid(inst)[:8] or "instance"


def _match_daemon(daemons: List[dict], value: str) -> dict | None:
    value_lower = value.lower()
    for daemon in daemons:
        candidates = {
            str(daemon.get("uuid", "")).lower(),
            str(daemon.get("id", "")).lower(),
            str(daemon.get("remarks", "")).lower(),
            str(daemon.get("name", "")).lower(),
        }
        if value_lower in candidates:
            return daemon
    return None


async def _send_private_text(bot: Bot, user_id: str, text: str) -> None:
    await _send_private(bot, user_id, MessageChain([Text(str(text))]))


def _candidate_line(index: int, inst: dict) -> str:
    uuid = _instance_uuid(inst)
    status = STATUS_MAP.get(inst.get("status", inst.get("state", -1)), "UNKNOWN")
    return f"{index}. {_instance_display_name(inst)} [{status}] {uuid[:8]}"


async def _cmd_bind_node_private(session: Session, group_id: str, user_id: str, daemon_arg: str):
    _ensure('daemon_id', 'daemon_name')
    bot = session.account
    client = get_client(group_id)
    if not client:
        await _finish_error(session, "本群尚未关联 MCSM 面板。")
        return
    if not accepts_proactive(bot):
        await _finish_notice(
            session,
            "当前机器人无法主动发私信",
            ("请改用 /mcsm bind <实例UUID> <别名> [节点ID] 直接绑定，或通过支持私信的机器人执行批量绑定。",),
            "warning",
        )
        return

    try:
        daemons = await client.get_daemon_list()
    except Exception as exc:
        await _finish_notice(session, "拉取节点列表失败", (str(exc),), "error")
        return

    daemon = _match_daemon(daemons, daemon_arg)
    if not daemon:
        await _finish_notice(
            session,
            "未检索到目标节点",
            ("请核对节点 ID 是否准确无误。", "若直接绑定具体实例，可使用：/mcsm bind <实例UUID> <别名> [节点ID]"),
            "error",
        )
        return

    daemon_id = str(daemon.get("uuid") or daemon.get("id") or daemon_arg)
    try:
        instances = await client.get_daemon_instances(daemon_id)
    except Exception as exc:
        await _finish_notice(
            session,
            "获取节点实例列表失败",
            (
                str(exc),
                "请确认节点 ID 正确、daemon 保持在线，且当前 API Key 具备实例查看权限。",
            ),
            "error",
        )
        return

    if not instances:
        await _finish_notice(session, "该节点下暂无可用实例", (), "warning")
        return

    scope = (*account_key(bot), user_id)
    pending = _PendingBinding(group_id, daemon_id=daemon_id, instances=instances)

    daemon_name = str(daemon.get("remarks") or daemon.get("name") or daemon_id[:12])
    lines = [
        "MCSM 实例批量绑定向导",
        f"目标群：{group_id}",
        f"关联节点：{daemon_name} ({daemon_id[:8]})",
        "",
        "回复格式示例：",
        "1 2 3",
        "1=survival 2=lobby",
        "取消",
        "",
        "候选实例列表：",
    ]
    for index, inst in enumerate(instances[:80], 1):
        lines.append(_candidate_line(index, inst))
    if len(instances) > 80:
        lines.append(f"... 另有 {len(instances) - 80} 个实例未折叠显示，可直接输入名称精准匹配。")

    _start_binding(scope, pending)
    try:
        await _send_private_text(bot, user_id, "\n".join(lines))
    except (ExitState, _asyncio.CancelledError):
        _end_binding(scope, pending)
        raise
    except Exception as exc:
        logger.warning("[MCSM] 发送私聊绑定向导失败: {}", type(exc).__name__)
        _end_binding(scope, pending)
        await _finish_notice(session, "私聊向导推送失败", ("请先添加机器人为好友，再重试接收私信。",), "error")
        return

    await _finish_notice(session, "绑定向导已私信送达", ("候选实例清单及关联结果已发送至私聊窗口。",), "success")


# bind instance

async def _cmd_bind_instance(
    session: Session, group_id: str, user_id: str, parts: List[str],
):
    """绑定实例别名: /mcsm bind <uuid> <别名> [节点ID]。"""
    _ensure('daemon_id', 'draw_bind_result')
    bot = session.account
    event = session.event
    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return

    if len(parts) == 2:
        return await _cmd_bind_node_private(session, group_id, user_id, parts[1])

    if len(parts) < 3:
        await _finish_notice(
            session,
            "绑定指令用法",
            ("关联面板：/mcsm bind <面板地址>", "关联节点实例：/mcsm bind <节点 ID>", "直接关联实例：/mcsm bind <实例 UUID> <别名> [节点 ID]"),
            "error",
        )
        return

    uuid = parts[1]
    alias = parts[2]

    if _store.alias_exists(group_id, alias):
        await _finish_error(session, f"别名冲突：别名 {alias} 已被使用。")
        return

    existing = _store.find_instance_by_uuid(group_id, uuid)
    if existing:
        await _finish_error(session, f"实例已绑定：该实例已命名为 {existing}。")
        return

    client = get_client(group_id)
    if not client:
        await _finish_error(session, "本群尚未关联 MCSM 面板。")
        return

    daemon_id = parts[3] if len(parts) > 3 else ""
    if not daemon_id:
        await session.send("正在检索实例归属节点...")
        try:
            daemon_id = await client.find_instance_daemon(uuid) or ""
        except Exception as e:
            logger.warning(f"[MCSM] 自动探测实例 {uuid} 所在节点失败: {e}")
            daemon_id = ""
        if not daemon_id:
            await _finish_notice(
                session,
                "未检索到指定实例",
                ("全节点遍历均未发现此实例，请手动附带节点ID：", "/mcsm bind <UUID> <别名> <节点ID>"),
                "error",
            )
            return

    await _store.bind_instance(group_id, alias, uuid, daemon_id)
    fallback = f"实例绑定成功\n别名：{alias}\nUUID：{uuid}\n节点：{daemon_id[:24]}...\n\n/mcsm admin add @某人  添加本群 MCSM 管理员"
    await _finish_image_or_text(session, draw_bind_result, fallback, alias, uuid, daemon_id)


# bind instance

async def _cmd_unbind(
    session: Session, group_id: str, user_id: str, alias: str,
):
    bot = session.account
    event = session.event
    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return
    if not alias:
        await _finish_error(session, "指令格式：/mcsm unbind <别名>")
        return
    if not _store.alias_exists(group_id, alias):
        await _finish_error(session, f"未找到别名为 {alias} 的实例。")
        return
    await _store.unbind_instance(group_id, alias)
    await _finish_notice(session, "实例关联已解除", (f"实例：{alias}",), "success")


async def _cmd_delete_instance(
    session: Session,
    group_id: str,
    user_id: str,
    alias: str,
    *,
    delete_files: bool = False,
):
    bot = session.account
    event = session.event
    if not alias:
        await _finish_error(session, "指令格式：/mcsm delete <别名> [--files]")
        return

    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return

    info = _store.get_instance(group_id, alias)
    if info is None:
        matches = _store.find_instance_by_name(group_id, alias)
        if not matches:
            await _finish_error(session, f"未检索到实例：{alias}。")
            return
        if len(matches) > 1:
            await _finish_notice(
                session,
                "匹配到多个同名实例",
                tuple(f"  {match}" for match in matches),
                "warning",
            )
            return
        alias = matches[0]
        info = _store.get_instance(group_id, alias)
        if info is None:
            await _finish_error(session, "处理异常：无法读取实例信息。")
            return

    client = get_client(group_id)
    if not client:
        await _finish_error(session, "本群尚未关联 MCSM 面板。")
        return

    daemon_id_value = str(info.get("daemonId") or "")
    uuid = str(info.get("uuid") or "")
    try:
        await client.delete_instance(uuid, daemon_id_value, delete_files=delete_files)
    except Exception as exc:
        await _finish_notice(session, "删除实例失败", (str(exc),), "error")
        return

    await _store.unbind_instance(group_id, alias)
    lines = [
        f"别名：{alias}",
        f"实例：{uuid[:8]}",
        f"文件：{'已请求删除' if delete_files else '已保留'}",
    ]
    await _finish_notice(session, "实例已彻底删除", tuple(lines), "success")


# list

async def _cmd_list(
    session: Session,
    group_id: str,
    user_id: str,
    show_all: bool = False,
):
    """列出本群已绑定实例状态。"""
    _ensure('daemon_id', 'draw_panel_overview')
    bot = session.account
    event = session.event
    if not _store.has_panel(group_id):
        await _finish_notice(
            session,
            "本群尚未关联 MCSM 面板",
            ("发送 /mcsm bind <面板地址> 进行关联。", _help_tip()),
            "warning",
        )
        return

    bindings = _store.get_group_instances(group_id)
    can_manage_group = await _is_group_manager(bot, event, group_id, user_id)
    can_see_hidden = show_all and can_manage_group
    visible_bindings = {
        alias: info
        for alias, info in bindings.items()
        if can_see_hidden or not info.get("hidden")
    }
    if not visible_bindings:
        details = ["本群暂未添加任何可见实例。"]
        if can_manage_group:
            details.append("管理员可使用 /mcsm bind <节点ID> 在私聊向导中挑选实例添加。")
        await _finish_notice(session, "当前暂无实例", tuple(details), "warning")
        return

    client = get_client(group_id)
    if not client:
        await _finish_error(session, "处理异常：无法创建面板客户端。")
        return

    daemon_names: Dict[str, str] = {}
    try:
        for daemon in await client.get_daemon_list():
            daemon_id = str(daemon.get("uuid") or daemon.get("id") or "")
            if daemon_id:
                daemon_names[daemon_id] = str(daemon.get("remarks") or daemon.get("ip") or daemon_id[:12])
    except Exception as e:
        logger.debug(f"[MCSM] 获取节点列表失败，继续使用本地绑定信息: {e}")

    snapshots_by_uuid: Dict[str, dict] = {}
    daemon_ids = sorted({str(info.get("daemonId") or "") for info in visible_bindings.values() if info.get("daemonId")})
    for daemon_id in daemon_ids:
        try:
            for inst in await client.get_daemon_instances(daemon_id):
                inst_uuid = str(inst.get("instanceUuid") or inst.get("uuid") or "")
                if inst_uuid:
                    snapshots_by_uuid[inst_uuid] = inst
        except Exception as e:
            logger.debug(f"[MCSM] 获取节点 {daemon_id} 实例快照失败，继续使用本地绑定信息: {e}")

    daemon_map: Dict[str, dict] = {}
    for alias, info in visible_bindings.items():
        daemon_id = str(info.get("daemonId") or "unknown")
        if daemon_id not in daemon_map:
            daemon_map[daemon_id] = {
                "name": daemon_names.get(daemon_id, daemon_id[:12] if daemon_id != "unknown" else "Unknown Daemon"),
                "uuid": daemon_id,
                "instances": [],
                "online": 0,
                "total": 0,
            }

        inst_uuid = str(info.get("uuid") or "")
        snapshot = snapshots_by_uuid.get(inst_uuid, {})
        cfg = snapshot.get("config", {}) or {}
        inst_name = (
            cfg.get("nickname", "")
            or snapshot.get("instanceName", "")
            or snapshot.get("name", "")
            or alias
            or inst_uuid[:8]
        )
        status = _mcsm_status_code(snapshot.get("status", snapshot.get("state", -1)))
        hidden = bool(info.get("hidden"))
        daemon_map[daemon_id]["instances"].append({
            "uuid": inst_uuid,
            "name": inst_name,
            "alias": alias,
            "status": status,
            "hidden": hidden,
        })
        daemon_map[daemon_id]["total"] += 1
        if status == 3:
            daemon_map[daemon_id]["online"] += 1

    panel = _store.get_panel(group_id)
    panel_url = panel[0] if panel else ""
    fallback_lines = ["MCSM 本群实例"]
    if panel_url:
        fallback_lines.append(f"面板：{panel_url[:60]}{'...' if len(panel_url) > 60 else ''}")
    for dm in daemon_map.values():
        fallback_lines.append(f"{dm['name']} [{dm['online']}/{dm['total']} 在线]")
        for inst in dm["instances"][:10]:
            label = inst["alias"] or inst["name"]
            hidden_tag = " [hidden]" if inst.get("hidden") else ""
            status_text = _mcsm_status_text(inst.get("status", -1))
            fallback_lines.append(f"  {status_text} {label}{hidden_tag}")
    fallback = "\n".join(fallback_lines)
    await _finish_image_or_text(
        session,
        draw_panel_overview,
        fallback,
        daemon_map,
        panel_url,
        is_superuser=can_manage_group,
        show_all=show_all,
    )
# status

async def _cmd_status(session: Session, group_id: str, alias: str):
    """查询实例详情。"""
    _ensure('draw_status', 'merge_status_detail', 'status_summary')
    bot = session.account
    event = session.event
    instances = _store.get_group_instances(group_id)

    if not alias:
        return await _cmd_list(session, group_id, _get_user_id(event))

    info = instances.get(alias)
    if info is None:
        matches = _store.find_instance_by_name(group_id, alias)
        if not matches:
            await _finish_notice(session, f"未检索到实例：{alias}", ("发送 /mcsm list 可查阅本群所有实例。",), "error")
            return
        if len(matches) > 1:
            lines = [f"匹配到多个同名实例：{alias}"]
            for m in matches:
                lines.append(f"  {m}")
            await _finish_notice(session, "匹配到多个实例", lines[1:], "warning")
            return
        alias = matches[0]
        info = instances[alias]

    user_id = _get_user_id(event)
    if not await _can_view_instance(bot, event, group_id, alias, user_id):
        await _finish_notice(session, f"未检索到实例：{alias}", ("发送 /mcsm list 可查阅本群所有实例。",), "error")
        return

    client = get_client(group_id)
    if not client:
        await _finish_error(session, "本群尚未关联 MCSM 面板。")
        return

    try:
        detail = await client.get_instance_detail(info["uuid"], info["daemonId"])
    except Exception as e:
        await _finish_notice(session, "连接面板失败", (str(e),), "error")
        return

    if detail is None:
        await _finish_notice(session, f"无法获取实例详情：{alias}", ("请检查面板中该实例是否仍然存在。",), "error")
        return

    try:
        snapshots = await client.get_daemon_instances(info["daemonId"])
    except Exception as e:
        logger.debug(f"[MCSM] 获取实例 {alias} 实时快照失败，继续使用详情数据: {e}")
    else:
        target_uuid = str(info["uuid"]).lower()
        target_names = {
            str(alias).lower(),
            str(detail.get("instanceName") or "").lower(),
            str((detail.get("config", {}) or {}).get("nickname") or "").lower(),
            str(detail.get("name") or "").lower(),
        }
        target_names.discard("")
        for snapshot in snapshots:
            snapshot_uuid = str(snapshot.get("instanceUuid") or snapshot.get("uuid") or "").lower()
            snapshot_cfg = snapshot.get("config", {}) or {}
            snapshot_names = {
                str(snapshot.get("instanceName") or "").lower(),
                str(snapshot.get("name") or "").lower(),
                str(snapshot_cfg.get("nickname") or "").lower(),
            }
            snapshot_names.discard("")
            if snapshot_uuid == target_uuid or bool(target_names & snapshot_names):
                detail = merge_status_detail(detail, snapshot)
                break

    status_code = detail.get("status", -1)
    cfg = detail.get("config", {}) or {}
    display_name = cfg.get("nickname", "") or detail.get("instanceName", "") or alias
    status_bind_info = {**info, "admins": _store.get_admins(group_id)}
    summary = status_summary(detail, status_bind_info)

    lines = [f"MCSM  {alias}", "", f"{STATUS_MAP.get(status_code, 'UNKNOWN')}"]
    if display_name != alias:
        lines.append(f"面板名称：{display_name}")
    lines.append(f"CPU：{summary['cpu']}")
    lines.append(f"内存：{summary['memory']}")
    lines.append(f"磁盘：{summary['disk']}")
    lines.append(f"玩家数：{summary['players']}")
    lines.append(f"游戏版本：{summary['version']}")
    lines.append(f"启动次数：{summary['started']}")
    lines.append(f"自动重启：{summary['auto_restart']}")
    lines.append(f"可用端口：{summary['ports']}")
    lines.append(f"到期时间：{summary['end_time']}")
    lines.append(f"最后启动：{summary['last_datetime']}")
    lines.append(f"UUID：{info['uuid']}")
    lines.append(f"节点：{info['daemonId'][:24]}...")
    if cfg.get("startCommand"):
        lines.append(f"启动命令：{cfg['startCommand'][:60]}")
    if summary["type"]:
        lines.append(f"实例类型：{summary['type']}")
    lines.append(f"管理员：{summary['admins']}")
    lines.append("")
    lines.append("/mcsm start|stop|restart|kill|cmd|log")

    await _finish_image_or_text(
        session,
        draw_status,
        "\n".join(lines),
        alias,
        detail,
        status_bind_info,
    )


# instance action (start/stop/restart/kill/cmd)

async def _cmd_instance_action(
    session: Session, group_id: str, user_id: str,
    action: str, alias: str, extra: str = "",
):
    """通用实例操作。"""
    _ensure('daemon_id', 'draw_console_output', 'extract_command_output', 'render_console_text')
    bot = session.account
    event = session.event
    op_name = OPERATION_NAMES.get(action, action)

    if not alias:
        await _finish_error(session, f"指令格式：/mcsm {action} <别名>")
        return

    info = _store.get_instance(group_id, alias)
    if info is None:
        matches = _store.find_instance_by_name(group_id, alias)
        if not matches:
            await _finish_error(session, f"未检索到实例：{alias}。")
            return
        if len(matches) > 1:
            lines = [f"匹配到多个同名实例：{alias}"]
            for m in matches:
                lines.append(f"  {m}")
            await _finish_notice(session, "匹配到多个实例", lines[1:], "warning")
            return
        alias = matches[0]
        info = _store.get_instance(group_id, alias)
        if info is None:
            await _finish_error(session, "处理异常：无法读取实例信息。")
            return

    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return

    client = get_client(group_id)
    if not client:
        await _finish_error(session, "本群尚未关联 MCSM 面板。")
        return

    daemon_id = info["daemonId"]
    uuid = info["uuid"]

    await session.send(f"正在对实例 {alias} 执行「{op_name}」操作...")

    try:
        if action == "command":
            if not extra:
                await _finish_error(session, "请输入要在控制台执行的具体命令。")
                return
            try:
                before_output = await client.get_instance_output(uuid, daemon_id, size=500)
            except Exception:
                before_output = ""
            result = await client.send_command(uuid, daemon_id, extra)
        else:
            result = await client._instance_action(action, uuid, daemon_id)
    except ExitState:
        raise
    except Exception as e:
        await _finish_notice(session, "操作失败", (str(e),), "error")
        return

    status_code = result.get("status", -1)
    if status_code == 200:
        if action == "command":
            await _asyncio.sleep(3.0)
            try:
                after_output = await client.get_instance_output(uuid, daemon_id, size=500)
            except Exception:
                after_output = "(获取输出失败)"
            raw_output = extract_command_output(before_output, after_output, extra)
            # 截断输出
            if len(raw_output) > 7000:
                raw_output = raw_output[-7000:]
            fallback_output = render_console_text(raw_output, command=extra, show_command=True, empty_text="(无新增输出)")
            fallback = f"{alias} 控制台输出\n{'-' * 30}\n{fallback_output}"
            await _finish_image_or_text(
                session,
                draw_console_output,
                fallback,
                alias,
                extra,
                raw_output,
                show_command=True,
                empty_text="(无新增输出)",
            )
        else:
            await _finish_notice(session, "操作成功执行", (f"实例 {alias} 的「{op_name}」已完成。",), "success")
    else:
        err = result.get("error", f"状态码 {status_code}")
        await _finish_notice(session, f"实例 {alias}「{op_name}」执行失败", (str(err),), "error")


# log

def _parse_log_args(parts: List[str]) -> tuple[str, Optional[int], Optional[str]]:
    alias = parts[1] if len(parts) > 1 else ""
    args = parts[2:]
    log_limit: Optional[int] = LOG_DEFAULT_ENTRIES
    seen_all = False
    seen_num = False
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-a", "--all"):
            if seen_num:
                return alias, log_limit, f"{LOG_USAGE}\n参数冲突：-a 与 -n 选项不可同时使用。"
            seen_all = True
            log_limit = None
            i += 1
            continue
        value = ""
        if arg in ("-n", "--num"):
            if i + 1 >= len(args):
                return alias, log_limit, LOG_USAGE
            value = args[i + 1]
            i += 2
        elif arg.startswith("-n") and len(arg) > 2:
            value = arg[2:]
            i += 1
        elif arg.startswith("--num="):
            value = arg.split("=", 1)[1]
            i += 1
        else:
            return alias, log_limit, f"{LOG_USAGE}\n不支持的选项参数：{arg}。"
        if seen_all:
            return alias, log_limit, f"{LOG_USAGE}\n参数冲突：-a 与 -n 选项不可同时使用。"
        try:
            parsed = int(value)
        except ValueError:
            return alias, log_limit, LOG_USAGE
        if parsed < 1:
            return alias, log_limit, LOG_USAGE
        if parsed > LOG_MAX_ENTRIES:
            return alias, log_limit, f"单次日志条数上限为 {LOG_MAX_ENTRIES} 行。"
        seen_num = True
        log_limit = parsed
    return alias, log_limit, None


async def _cmd_log(session: Session, group_id: str, user_id: str, alias: str, *, log_limit: Optional[int] = LOG_DEFAULT_ENTRIES):
    """查看实例控制台日志。"""
    _ensure('draw_console_output', 'render_console_text')
    bot = session.account
    event = session.event
    if not alias:
        await _finish_error(session, LOG_USAGE)
        return

    info = _store.get_instance(group_id, alias)
    if info is None:
        matches = _store.find_instance_by_name(group_id, alias)
        if not matches:
            await _finish_error(session, f"未检索到实例：{alias}。")
            return
        if len(matches) > 1:
            await _finish_notice(session, "匹配到多个实例", (f"别名 {alias} 命中多个实例，请输入完整名称。",), "warning")
            return
        alias = matches[0]
        info = _store.get_instance(group_id, alias)
        if info is None:
            await _finish_error(session, "处理异常：无法读取实例信息。")
            return

    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return

    client = get_client(group_id)
    if not client:
        await _finish_error(session, "本群尚未关联 MCSM 面板。")
        return

    try:
        raw = await client.get_instance_output(info["uuid"], info["daemonId"], size=2048)
    except Exception as e:
        await _finish_notice(session, "获取日志失败", (str(e),), "error")
        return

    if not raw:
        raw = "(无输出)"

    fallback_output = render_console_text(raw, max_entries=log_limit, mode="log", empty_text="(无输出)")
    fallback = f"{alias} 控制台日志\n{'-' * 30}\n{fallback_output}"
    await _finish_image_or_text(
        session,
        draw_console_output,
        fallback,
        alias,
        "",
        raw,
        max_entries=log_limit,
        display_line_limit=None,
        mode="log",
    )


# ── hide / unhide

async def _cmd_hide(
    session: Session, group_id: str, user_id: str,
    alias: str, hidden: bool,
):
    bot = session.account
    event = session.event
    action_text = "隐藏" if hidden else "取消隐藏"
    if not alias:
        await _finish_error(session, f"指令格式：/mcsm {'hide' if hidden else 'unhide'} <别名>")
        return

    info = _store.get_instance(group_id, alias)
    if info is None:
        matches = _store.find_instance_by_name(group_id, alias)
        if not matches:
            await _finish_error(session, f"未检索到实例：{alias}。")
            return
        if len(matches) > 1:
            await _finish_notice(session, "匹配到多个实例", (f"别名 {alias} 命中多个实例，请输入完整名称。",), "warning")
            return
        alias = matches[0]

    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return

    ok = await _store.set_hidden(group_id, alias, hidden)
    if ok:
        await _finish_notice(session, f"实例已设定为{action_text}", (f"实例：{alias}",), "success")
    else:
        await _finish_error(session, "更新实例隐藏状态失败，请稍后重试。")


async def _cmd_admin(
    session: Session, group_id: str, user_id: str, parts: List[str],
):
    """Manage per-group MCSM administrators."""
    _ensure('draw_admin_list')
    bot = session.account
    event = session.event
    admin_parts = parts[1:]
    action = admin_parts[0].lower() if admin_parts else ""

    if action not in ("add", "del", "list", "delete", "remove"):
        await _finish_notice(
            session,
            "管理员指令用法",
            ("/mcsm admin add @某人", "/mcsm admin del @某人", "/mcsm admin list"),
            "error",
        )
        return

    if action in ("delete", "remove"):
        action = "del"

    if action == "list":
        admins = _store.get_admins(group_id)
        fallback = "本群 MCSM 管理员\n" + ("\n".join(f"  {a}" for a in admins) if admins else "  (未设置)")
        await _finish_image_or_text(session, draw_admin_list, fallback, "本群", admins)
        return

    perm_err = await _require_group_manager(bot, event, group_id, user_id)
    if perm_err:
        await _finish_error(session, perm_err)
        return

    at_users = _extract_at_users(event, bot)
    if not at_users:
        target_text = admin_parts[1] if len(admin_parts) > 1 else ""
        if target_text and target_text != bot.self_id and not any(isinstance(seg, At) for seg in event_chain(event)):
            at_users = [target_text]
        else:
            await _finish_notice(session, "未指定目标成员", (f"请 @ 目标成员，或指定其 QQ 号：/mcsm admin {action} @某人",), "error")
            return

    if action == "add":
        added, skipped = [], []
        for target_uid in at_users:
            if await _store.add_admin(group_id, target_uid):
                added.append(target_uid)
            else:
                skipped.append(target_uid)
        msg = []
        if added:
            msg.append(f"已授权群管理员：{', '.join(added)}")
        if skipped:
            msg.append(f"原已具备管理员权限：{', '.join(skipped)}")
        await _finish_notice(session, "MCSM 群管理员已更新", msg if msg else ["没有产生变更。"], "success")
        return

    if action == "del":
        removed, skipped = [], []
        for target_uid in at_users:
            if not _is_superuser(user_id) and target_uid == user_id:
                skipped.append(f"{target_uid}（不可移除当前执行者自身）")
                continue
            if await _store.remove_admin(group_id, target_uid):
                removed.append(target_uid)
            else:
                skipped.append(target_uid)
        msg = []
        if removed:
            msg.append(f"已解除群管理员：{', '.join(removed)}")
        if skipped:
            msg.append(f"跳过处理：{', '.join(skipped)}")
        await _finish_notice(session, "MCSM 群管理员已更新", msg if msg else ["没有产生变更。"], "success")
        return


# 插件加载
logger.info("[MCSM] plugin loaded (per-group panel mode, image UI)")
