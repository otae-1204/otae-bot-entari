"""Forkout image command and per-group ranking."""

import asyncio
import io
import os
import re
from pathlib import Path

import httpx
from arclet.alconna import Alconna, Args, MultiVar
from arclet.entari import (
    Account,
    At,
    Event,
    MessageChain,
    MessageCreatedEvent,
    Quote,
    Session,
    Text,
    command,
    listen,
)
from arclet.letoderea import ExitState
from nepattern import AnyString
from PIL import Image

from otae_bot.config.paths import IMAGE_PATH
from otae_bot.infrastructure.http.tls import ashared_ssl_context
from otae_bot.infrastructure.rendering.executor import run_image_render
from otae_bot.infrastructure.storage.json_store import JsonStore
from otae_bot.messaging import media
from otae_bot.messaging.inbound import get_group_id


_FORKOUT_TEXT_RE = re.compile(r"/(?:forkout|叉出去|叉|[Xx])(?=$|\s)")

fork_rank = Alconna(
    ["forkrank", "叉排行", "被叉排行榜", "叉人排行", "Xrank", "XR", "xrank", "xr"],
    Args["rest;?", MultiVar(AnyString)],
)

imgpath = IMAGE_PATH + "forkout/"
os.makedirs(imgpath, exist_ok=True)

_fork_store = JsonStore("data/forkout_counts.json")


def _event_message(event: Event) -> MessageChain:
    message = getattr(event, "message", None)
    if message is not None:
        return MessageChain(getattr(message, "message", message))
    content = getattr(event, "content", None)
    if content is not None:
        return MessageChain(content)
    return MessageChain()


def _text_of(seg: object) -> str:
    return str(getattr(seg, "text", None) or getattr(seg, "content", None) or seg)


def _message_has_command(message: MessageChain) -> bool:
    return any(isinstance(seg, Text) and _FORKOUT_TEXT_RE.search(_text_of(seg)) for seg in message)


def _extract_at_users(message: MessageChain, self_id: str) -> list[str]:
    return [seg.id for seg in message if isinstance(seg, At) and seg.id and seg.id != self_id]


async def _extract_reply_id(event: Event) -> str | None:
    for seg in _event_message(event):
        if isinstance(seg, Quote):
            reply_id = getattr(seg, "id", "") or getattr(seg, "message_id", "")
            if reply_id:
                return str(reply_id)
    return None


async def _increment_fork_count(group_id: str | None, user_id: str):
    if not group_id:
        return
    key = f"{group_id}.{user_id}"
    current = _fork_store.get(key, 0)
    await _fork_store.set_async(key, current + 1)


_QQ_AVATAR_APIS = [
    "https://api.qqsuu.cn/api/dm-qtouxiang?qq={qq}",
    "https://q.qlogo.cn/headimg_dl?dst_uin={qq}&spec=640",
    "https://q1.qlogo.cn/g?b=qq&nk={qq}&s=640",
    "https://q2.qlogo.cn/headimg_dl?dst_uin={qq}&spec=640",
    "https://q4.qlogo.cn/g?b=qq&nk={qq}&s=640",
]


async def _download_avatar(account: Account | None, satori_url: str | None, qq_number: str) -> bytes | None:
    if satori_url and account is not None:
        try:
            return await account.download(satori_url)
        except (ExitState, asyncio.CancelledError):
            raise
        except Exception:
            pass

    if not qq_number.isdigit():
        return None
    for api in _QQ_AVATAR_APIS:
        try:
            url = api.format(qq=qq_number)
            async with httpx.AsyncClient(timeout=8, verify=await ashared_ssl_context()) as client:
                resp = await client.get(url, follow_redirects=True)
            if resp.status_code == 200 and len(resp.content) > 100:
                return resp.content
        except (ExitState, asyncio.CancelledError):
            raise
        except Exception:
            continue

    return None


def _compose_fork_image(base_path: str, avatar_data: bytes | None) -> bytes:
    """The base image with the avatar pasted on, as JPEG bytes (runs in the image executor)."""
    if not avatar_data:
        return Path(base_path).read_bytes()
    with Image.open(base_path) as base:
        img = base.copy()
    avatar = Image.open(io.BytesIO(avatar_data))
    avatar = avatar.resize((192, 192), Image.LANCZOS)
    img.paste(avatar, (40, 263))
    out = io.BytesIO()
    img.save(out, format="JPEG")
    return out.getvalue()


async def _make_fork_image(qq_number: str, satori_url: str | None, account: Account | None = None) -> bytes | None:
    fork_img_path = imgpath + "forkout.jpg"
    if not os.path.exists(fork_img_path):
        return None
    avatar_data = await _download_avatar(account, satori_url, qq_number)
    return await run_image_render(_compose_fork_image, fork_img_path, avatar_data)


async def _send_fork_image(session: Session, data: bytes, reply_id: str | None = None):
    segments = []
    if reply_id:
        segments.append(Quote(reply_id))
    segments.append(media.image(data))
    await session.send(MessageChain(segments))
    session.stop()


@listen(MessageCreatedEvent)
async def handle_forkout(session: Session, account: Account):
    event = session.event
    message = _event_message(event)
    has_command = _message_has_command(message)
    if not has_command:
        return

    group_id = get_group_id(event)
    if not group_id:
        return
    at_users = _extract_at_users(message, account.self_id)
    reply_id = await _extract_reply_id(event)
    if not at_users and not reply_id:
        return

    if at_users:
        target_uid = at_users[0]
        avatar_url = None
        try:
            member = await account.guild_member_get(guild_id=group_id, user_id=target_uid)
            avatar_url = member.user.avatar if member and member.user else None
        except (ExitState, asyncio.CancelledError):
            raise
        except Exception:
            pass

        result = await _make_fork_image(target_uid, avatar_url, account)
        if not result:
            await session.send("底图资源缺失，无法生成叉出去图片。")
            session.stop()
            return

        await _increment_fork_count(group_id, target_uid)
        await _send_fork_image(session, result, reply_id)
        return

    fork_img = imgpath + "forkout.jpg"
    if not os.path.exists(fork_img):
        await session.send("底图资源缺失，无法生成叉出去图片。")
        session.stop()
        return
    await _send_fork_image(session, await asyncio.to_thread(Path(fork_img).read_bytes), reply_id)


@command.on(fork_rank)
async def handle_fork_rank(session: Session):
    event, bot = session.event, session.account
    group_id = get_group_id(event)
    if not group_id:
        await session.send("该指令仅支持在群聊或频道中使用。")
        return

    prefix = f"{group_id}."
    records: list[tuple[str, int]] = []
    for key, count in _fork_store.items():
        if key.startswith(prefix):
            uid = key[len(prefix):]
            records.append((uid, count))

    if not records:
        await session.send("本群暂无被叉记录。")
        return

    records.sort(key=lambda x: x[1], reverse=True)
    top = records[:15]

    names: dict[str, str] = {}
    for uid, _ in top:
        try:
            member = await bot.guild_member_get(guild_id=group_id, user_id=uid)
            name = getattr(member, "nick", None) or getattr(getattr(member, "user", None), "name", None)
        except (ExitState, asyncio.CancelledError):
            raise
        except Exception:
            name = None
        suffix = uid[-4:] if len(uid) > 4 else ""
        names[uid] = name if name and name != uid else f"成员 ****{suffix}"

    lines = ["=== 被叉排行榜 ==="]
    for i, (uid, count) in enumerate(top, 1):
        medal = {1: "1ST", 2: "2ND", 3: "3RD"}.get(i, f"{i}.")
        lines.append(f"{medal} {names[uid]} - 被叉 {count} 次")

    await session.send("\n".join(lines))
