from mcstatus import JavaServer, BedrockServer
import asyncio
import logging
import re
import time
from dns.exception import DNSException


ANONYMOUS_PLAYER_NAMES = {"anonymous player"}
logger = logging.getLogger(__name__)


def _extract_player_sample(players_data: dict) -> tuple[list[str], bool]:
    """Extract visible player names and detect anonymized sample placeholders."""
    sample = players_data.get("sample") if isinstance(players_data, dict) else None
    if not isinstance(sample, list):
        return [], False

    players: list[str] = []
    seen = set()
    anonymous_count = 0
    for item in sample:
        if isinstance(item, dict):
            name = str(item.get("name", "")).strip()
        else:
            name = str(item or "").strip()
        if not name:
            continue
        if name.casefold() in ANONYMOUS_PLAYER_NAMES:
            anonymous_count += 1
            continue
        if name not in seen:
            players.append(name)
            seen.add(name)

    return players, bool(sample) and anonymous_count > 0 and not players


def _extract_player_uuids(players_data: dict) -> dict[str, str]:
    """{玩家名: sample 里给的 UUID 原文}，同名取第一个；是否正版由取头像时判断。"""
    sample = players_data.get("sample") if isinstance(players_data, dict) else None
    if not isinstance(sample, list):
        return {}
    uuids: dict[str, str] = {}
    for item in sample:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()
        raw_id = item.get("id")
        if not name or name.casefold() in ANONYMOUS_PLAYER_NAMES or not isinstance(raw_id, str):
            continue
        uuids.setdefault(name, raw_id.strip())
    return uuids


_FORMAT_CODE = re.compile(r"§.?", re.S)
_VERSION = r"\d+\.\d+(?:\.(?:\d+|x))?"
_VERSION_SPAN = re.compile(rf"({_VERSION})(?:\s*[-~–]\s*({_VERSION}))?", re.IGNORECASE)
# 服务端核心名：Paper、Spigot、Purpur、Velocity、BungeeCord、Waterfall、Folia、Leaves ……
_CORE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{1,23}")
EDITION_LABELS = {"java": "Java 版", "bedrock": "基岩版"}
BEDROCK_BRAND_LABELS = {"MCPE": "基岩版", "MCEE": "教育版"}


def _version_span(match: re.Match) -> str:
    low, high = match.group(1), match.group(2)
    return f"{low}-{high}" if high else low


def split_server_version(version_name: object) -> tuple[str, str]:
    """把 ``version.name`` 拆成（核心名, 游戏版本）；认不出核心名时核心名为空、版本保留原文.

    ``Paper 1.21.4`` → (Paper, 1.21.4)；``Velocity 1.7.2-1.21.4`` → (Velocity, 1.7.2-1.21.4)；
    ``BungeeCord 1.8.x-1.21.x`` → (BungeeCord, 1.8.x-1.21.x)；``1.21.4`` → ("", 1.21.4)。
    """
    text = " ".join(_FORMAT_CODE.sub("", str(version_name or "")).split())
    if not text:
        return "", ""
    head, _, rest = text.partition(" ")
    if rest and _CORE_NAME.fullmatch(head):
        match = _VERSION_SPAN.match(rest)
        if match:
            return head, _version_span(match)
    match = _VERSION_SPAN.fullmatch(text)
    if match:
        return "", _version_span(match)
    return "", text


def server_identity(edition: str, status: dict) -> dict[str, str]:
    """卡片用的核心名、游戏版本与类型标签；类型标签不会是小写的 ``java`` / ``bedrock``."""
    version = status.get("version") if isinstance(status.get("version"), dict) else {}
    software, game_version = split_server_version(version.get("name"))
    if not software and edition == "java" and ("forgeData" in status or "modinfo" in status):
        software = "Forge"
    if software:
        label = software
    elif edition == "bedrock":
        label = BEDROCK_BRAND_LABELS.get(str(version.get("brand") or "").upper(), EDITION_LABELS["bedrock"])
    else:
        label = EDITION_LABELS.get(edition, "Java 版")
    return {"software": software, "game_version": game_version, "server_type": label}


# --- JSON 文本组件形态的 MOTD → § 代码串 ---------------------------------------------------------

NAMED_COLOR_CODES = {
    "black": "0", "dark_blue": "1", "dark_green": "2", "dark_aqua": "3",
    "dark_red": "4", "dark_purple": "5", "gold": "6", "gray": "7",
    "dark_gray": "8", "blue": "9", "green": "a", "aqua": "b",
    "red": "c", "light_purple": "d", "yellow": "e", "white": "f",
}
# 原版 16 色的 RGB，十六进制颜色就近归到其中之一（卡片只认这 16 个代码）。
_CODE_RGB = {
    "0": (0x00, 0x00, 0x00), "1": (0x00, 0x00, 0xAA), "2": (0x00, 0xAA, 0x00), "3": (0x00, 0xAA, 0xAA),
    "4": (0xAA, 0x00, 0x00), "5": (0xAA, 0x00, 0xAA), "6": (0xFF, 0xAA, 0x00), "7": (0xAA, 0xAA, 0xAA),
    "8": (0x55, 0x55, 0x55), "9": (0x55, 0x55, 0xFF), "a": (0x55, 0xFF, 0x55), "b": (0x55, 0xFF, 0xFF),
    "c": (0xFF, 0x55, 0x55), "d": (0xFF, 0x55, 0xFF), "e": (0xFF, 0xFF, 0x55), "f": (0xFF, 0xFF, 0xFF),
}
# 组件的样式键 → § 格式代码；输出时按这个顺序写在颜色代码后面。
FORMAT_CODES = {"obfuscated": "k", "bold": "l", "strikethrough": "m", "underlined": "n", "italic": "o"}
_HEX_COLOR = re.compile(r"#?([0-9a-fA-F]{6})")
_TRANSLATE_ARG = re.compile(r"%(?:(\d+)\$)?s|%%")
# 形如 "multiplayer.status.unknown" 的客户端翻译键：服务器这边解不出来，没有 fallback 就不显示。
_TRANSLATION_KEY = re.compile(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)+")
MOTD_MAX_DEPTH = 24
MOTD_MAX_CHARS = 2048


def _color_code(value: object) -> str | None:
    """组件 ``color`` 的 § 代码；``None`` 表示默认色（含 ``reset`` 与认不出的值）."""
    if not isinstance(value, str):
        return None
    name = value.strip().lower()
    if name in NAMED_COLOR_CODES:
        return NAMED_COLOR_CODES[name]
    match = _HEX_COLOR.fullmatch(name)
    if not match:
        return None
    rgb = int(match.group(1), 16)
    r, g, b = rgb >> 16 & 0xFF, rgb >> 8 & 0xFF, rgb & 0xFF
    return min(
        _CODE_RGB,
        key=lambda code: (r - _CODE_RGB[code][0]) ** 2 + (g - _CODE_RGB[code][1]) ** 2 + (b - _CODE_RGB[code][2]) ** 2,
    )


_DEFAULT_STYLE: tuple[str | None, frozenset[str]] = (None, frozenset())


def _derive_style(component: dict, inherited: tuple[str | None, frozenset[str]]):
    color, formats = inherited
    if "color" in component:
        color = _color_code(component.get("color"))
    if any(key in component for key in FORMAT_CODES):
        active = set(formats)
        for key, code in FORMAT_CODES.items():
            if key in component:
                (active.add if component.get(key) is True else active.discard)(code)
        formats = frozenset(active)
    return color, formats


class _MotdWriter:
    """Emits text runs with the fewest § codes; every line starts from the default style."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.size = 0
        self.current: tuple[str | None, frozenset[str]] | None = _DEFAULT_STYLE

    @property
    def full(self) -> bool:
        return self.size >= MOTD_MAX_CHARS

    def emit(self, text: str, style: tuple[str | None, frozenset[str]]) -> None:
        for index, line in enumerate(text.split("\n")):
            if index:
                self._put("\n")
                self.current = _DEFAULT_STYLE  # the card parses each line on its own
            if not line or self.full:
                continue
            if style != self.current:
                color, formats = style
                prefix = f"§{color}" if color else "§r"
                prefix += "".join(f"§{code}" for code in FORMAT_CODES.values() if code in formats)
                self._put(prefix)
                self.current = style
            self._put(line)
            if "§" in line:
                self.current = None  # legacy codes inside the text: re-emit the style next time

    def _put(self, chunk: str) -> None:
        self.parts.append(chunk)
        self.size += len(chunk)

    def text(self) -> str:
        return "".join(self.parts)[:MOTD_MAX_CHARS]


def _walk_motd(node: object, inherited, writer: _MotdWriter, depth: int) -> None:
    if depth > MOTD_MAX_DEPTH or writer.full:
        return
    if isinstance(node, str):
        writer.emit(node, inherited)
        return
    if isinstance(node, (int, float)) and not isinstance(node, bool):
        writer.emit(str(node), inherited)
        return
    if isinstance(node, list):
        # 列表形态：第一项是父组件，其余项继承它的样式。
        if node:
            _walk_motd(node[0], inherited, writer, depth + 1)
            parent = _derive_style(node[0], inherited) if isinstance(node[0], dict) else inherited
            for child in node[1:]:
                _walk_motd(child, parent, writer, depth + 1)
        return
    if not isinstance(node, dict):
        return
    style = _derive_style(node, inherited)
    text = node.get("text")
    if isinstance(text, (str, int, float)) and not isinstance(text, bool):
        writer.emit(str(text), style)
    elif "translate" in node:
        _walk_translate(node, style, writer, depth)
    extra = node.get("extra")
    if isinstance(extra, list):
        for child in extra:
            _walk_motd(child, style, writer, depth + 1)


def _walk_translate(node: dict, style, writer: _MotdWriter, depth: int) -> None:
    """只展开能在服务器这边解出来的：有 fallback，或模板本身带 ``%s`` 占位."""
    fallback = node.get("fallback")
    template = fallback if isinstance(fallback, str) else node.get("translate")
    if not isinstance(template, str):
        return
    args = node.get("with") if isinstance(node.get("with"), list) else []
    if not isinstance(fallback, str) and _TRANSLATION_KEY.fullmatch(template):
        return
    position, sequential = 0, 0
    for match in _TRANSLATE_ARG.finditer(template):
        writer.emit(template[position:match.start()], style)
        position = match.end()
        if match.group(0) == "%%":
            writer.emit("%", style)
            continue
        if match.group(1):
            index = int(match.group(1)) - 1
        else:
            index, sequential = sequential, sequential + 1
        if 0 <= index < len(args):
            _walk_motd(args[index], style, writer, depth + 1)
    writer.emit(template[position:], style)


def flatten_motd(description: object) -> str:
    """把 ``description``（纯字符串、JSON 文本组件或组件列表）展开成卡片认得的 § 代码串.

    递归展开 ``extra``，子组件继承父组件的颜色与粗体 / 斜体等；十六进制颜色就近归到原版 16 色；
    ``translate`` 只在有 ``fallback`` 或模板自带 ``%s`` 时展开。字符串形态原样返回。
    """
    if isinstance(description, str):
        return description
    writer = _MotdWriter()
    _walk_motd(description, _DEFAULT_STYLE, writer, 0)
    return writer.text()


def _bedrock_raw(response) -> dict:
    """基岩版的响应没有原始 JSON，按 Java 版的字段形状拼一份."""
    return {
        "version": {
            "name": response.version.name,
            "protocol": response.version.protocol,
            "brand": response.version.brand,
        },
        "players": {"online": response.players.online, "max": response.players.max},
        "description": response.motd.raw,
    }


def _lookup_and_status(server_address: str, server_type: str) -> dict:
    """同步执行 mcstatus 查询（在 asyncio.to_thread 中运行）"""
    if server_type == "java":
        server = JavaServer.lookup(server_address)
    elif server_type == "bedrock":
        server = BedrockServer.lookup(server_address)
    else:
        return {"type": "typeError", "data": "服务器类型错误"}
    start_time = time.time()
    response = server.status()
    status = _bedrock_raw(response) if server_type == "bedrock" else vars(response)["raw"]
    return {"server": server, "status": status, "latency": int((time.time() - start_time) * 1000)}


async def ping(server_address: str, server_type: str = "java") -> dict:
    try:
        raw = await asyncio.to_thread(_lookup_and_status, server_address, server_type)
        if raw.get("type") == "typeError":
            return raw
        status = raw["status"]
        latency = raw["latency"]

        # 判断是否为原版服务器
        vanilla_keys = {"version", "players", "description", "favicon", "enforcesSecureChat", "previewsChat"}
        flag = all(k in vanilla_keys for k in status)

        # 获取服务器图标
        favicon: str | None = status.get("favicon")
        if favicon is not None:
            favicon = re.sub("^data:image/.+;base64,", "", favicon)

        # 服务端核心名与游戏版本（version.name 形如 "Paper 1.21.4"）
        identity = server_identity(server_type, status)

        # 获取在线玩家数量
        online_players = status.get('players', {}).get('online')

        # 获取最大玩家数量
        max_players = status.get('players', {}).get('max')

        players, players_hidden = _extract_player_sample(status.get("players", {}))
        players_hidden = players_hidden and bool(online_players)

        # 获取服务器Motd
        motd = flatten_motd(status.get('description'))

        server_info = {
            "game_version": identity["game_version"] or "未知版本",
            "is_vanilla": flag,
            "online_players": online_players if online_players is not None else 0,
            "max_players": max_players if max_players is not None else 0,
            "motd": motd,
            "favicon": favicon,
            "edition": server_type,
            "software": identity["software"],
            "server_type": identity["server_type"],
            "players": players,
            "player_uuids": _extract_player_uuids(status.get("players", {})),
            "players_hidden": players_hidden,
            "latency": latency,
            "protocol": status.get('version', {}).get('protocol', 0),
        }
        return {"status": "success", "data": server_info}

    except DNSException:
        return {"status": "error", "data": "域名解析失败或请求超时，请核对服务器地址。"}
    except (OSError, ValueError):
        return {"status": "error", "data": "目标服务器尚未启动或地址填写错误。"}
    except Exception:
        logger.exception("Minecraft ping failed unexpectedly for %s", server_address)
        return {"status": "error", "data": "查询遇到未知异常，请稍后重试。"}
