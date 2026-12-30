from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
import re
from typing import Iterable, Sequence

from .pinyin_lite import lazy_pinyin_normal, pinyin_full_and_initials

from .aliases import aliases_for, normalize_alias_text
from ..providers.registry import normalize_source, source_labels, source_order


ROOT_ALIASES = ("终末地", "endfield", "ef", "zmd")
OPERATOR_ALIASES = {"干员", "角色", "operator", "op"}
WEAPON_ALIASES = {"武器", "weapon", "wp"}
EQUIPMENT_ALIASES = {"装备", "equipment", "equip", "eq"}
STAGE_ALIASES = {"关卡", "副本", "stage", "dungeon"}
LOADOUT_ALIASES = {"配装", "配装模拟器", "loadout", "build"}
QUICK_CALC_ALIASES = {"速算", "quickcalc", "calc"}
SEARCH_ALIASES = {"搜索", "search", "s"}
HELP_ALIASES = {"帮助", "help", "h", "?"}
RANDOM_WIKI_ALIASES = {"随机", "随机wiki", "随机百科", "random", "rand"}
SOURCE_ALIASES = {"数据源", "source", "sources"}
BUDGET_ALIASES = {"攒抽", "攒抽估算", "存抽", "budget"}
RESOURCE_ALIASES = {"版本资源", "版本玉", "资源统计", "resources"}
CALENDAR_ALIASES = {"版本日历", "日历", "calendar", "schedule"}
DEV_ALIASES = {"dev"}
ALIAS_COMMAND_ALIASES = {"别名", "alias"}
ALIAS_ADD_ALIASES = {"添加", "新增", "add"}
BIND_ALIASES = {"绑定", "添加账号", "新增账号", "bind", "add-account", "addaccount"}
ACCOUNT_ALIASES = {"账号", "账户", "account", "accounts"}
MONUMENT_ALIASES = {"影拓丰碑", "影拓", "丰碑", "monument", "indie-hard", "indiehard", "indie"}
WAR_ECHO_ALIASES = {"战争回响", "回响", "war-echoes", "war_echoes", "warechoes", "war_echo"}
CHALLENGE_HISTORY_ALIASES = {"历史", "history", "历届", "archive"}
BUILD_ALIASES = {"练度"}
INVESTMENT_ALIASES = {"养成统计", "资源消耗", "养成消耗", "investment", "resource-usage", "resourceusage"}
ACCOUNT_BASE_ALIASES = {"基建", "帝江号", "base", "infrastructure"}
PRIMARY_ALIASES = {"主账号", "主账户", "primary"}
UNBIND_ALIASES = {"解绑", "unbind"}
ATTENDANCE_ALIASES = {"签到", "checkin", "attendance"}
AUTO_ATTENDANCE_ALIASES = {"自动签到", "auto-signin", "autosignin", "auto-checkin", "autocheckin", "auto-attendance"}
DASHBOARD_ALIASES = {"日常", "每日", "仪表盘", "实时数据", "dashboard", "daily"}
EXPLORATION_ALIASES = {"探索", "地区探索", "探索统计", "exploration", "explore"}
GACHA_ALIASES = {"抽卡", "gacha"}
GACHA_HISTORY_ALIASES = {"抽卡记录", "历史抽卡", "gacha-history", "history"}
GACHA_SYNC_ALIASES = {"抽卡同步", "同步抽卡", "gacha-sync", "sync"}
GACHA_IMPORT_ALIASES = {"抽卡导入", "小黑盒导入", "xhh-import", "gacha-import", "import"}
GACHA_EXPORT_ALIASES = {"抽卡导出", "gacha-export", "export"}
CURRENCY_LOG_ALIASES = {
    "资源流水",
    "资源记录",
    "货币流水",
    "流水",
    "currency-log",
    "currencylog",
    "resource-log",
    "resourcelog",
    "logs",
}
MEDAL_ALIASES = {"奖章", "蚀刻章", "medal", "medals"}
MEDAL_REFRESH_ALIASES = {"刷新", "refresh", "update"}
MEDAL_MISSING_ALIASES = {"缺章", "未获得", "missing"}
ARCHIVE_ALIASES = {"档案", "档案库", "报告", "report", "reports"}
ARCHIVE_PROGRESS_ALIASES = {"收集", "进度", "progress", "collected"}
OWNERSHIP_ALIASES = {"持有率", "干员占比", "干员统计", "ownership", "ownership-rate"}
OWNERSHIP_GROUP_ALIASES = {"群内", "本群", "当前群", "group", "guild"}
OWNERSHIP_GLOBAL_ALIASES = {"全局", "全部", "global", "all"}
USAGE_ALIASES = {"使用率", "上场率", "登场率", "usage", "usage-rate"}
USAGE_REFRESH_ALIASES = {"刷新", "refresh", "update"}

# 子指令规格列表（单一事实来源）：从已有别名集推导出「子指令别名 → (父命令, 规范写法, 说明)」
SUBCOMMAND_SPECS: tuple[tuple[Iterable[str], str, str, str], ...] = (
    (
        MEDAL_MISSING_ALIASES,
        "奖章",
        "/ef 奖章 缺章",
        "检查当前账号未解锁、未升满或未镀层的奖章",
    ),
    (
        MEDAL_REFRESH_ALIASES,
        "奖章",
        "/ef 奖章 刷新",
        "同步 AKEData 最新奖章数据并更新版本对比基准（亦可用于 /ef 档案 刷新）",
    ),
    (
        ARCHIVE_PROGRESS_ALIASES,
        "档案",
        "/ef 档案 收集",
        "统计当前账号已解锁档案与全库收录进度",
    ),
    (
        CHALLENGE_HISTORY_ALIASES,
        "影拓",
        "/ef 影拓 历史",
        "浏览往期主题通关总览（或 /ef 回响 历史）",
    ),
    (
        USAGE_ALIASES,
        "影拓",
        "/ef 影拓 使用率",
        "统计本群已绑定成员的最佳记录阵容使用率（或 /ef 回响 使用率）；刷新用 /ef 使用率 刷新",
    ),
    (
        GACHA_SYNC_ALIASES,
        "抽卡",
        "/ef 抽卡同步",
        "统计抽卡记录与欧气分析（或 /ef 抽卡同步 [账号] [--full]）",
    ),
    (
        GACHA_HISTORY_ALIASES,
        "抽卡",
        "/ef 抽卡记录",
        "分页检视抽卡历史明细",
    ),
    (
        GACHA_IMPORT_ALIASES,
        "抽卡",
        "/ef 抽卡导入",
        "导入 AKEGF 文件的逐抽记录，或用手机验证码导入小黑盒统计（限私聊）",
    ),
    (
        GACHA_EXPORT_ALIASES,
        "抽卡",
        "/ef 抽卡导出",
        "把逐抽记录导出为 AKEGF 文件（限私聊）",
    ),
    (
        ALIAS_ADD_ALIASES,
        "别名",
        "/ef 别名 添加",
        "新增别名映射",
    ),
    (
        ACCOUNT_BASE_ALIASES,
        "账号",
        "/ef 账号 基建",
        "查看集成工业据点产出效率、票据库存与干员心情",
    ),
)

SUBCOMMAND_GUIDANCE: dict[str, tuple[str, str, str]] = {}
for _aliases, _parent_name, _cmd_str, _desc in SUBCOMMAND_SPECS:
    for _alias in sorted(_aliases, key=len, reverse=True):
        _lowered = _alias.casefold()
        if _lowered not in SUBCOMMAND_GUIDANCE:
            SUBCOMMAND_GUIDANCE[_lowered] = (_parent_name, _cmd_str, _desc)

ITEM_ALIASES = {"物品", "材料", "item", "items"}
PROP_ALIASES = {"道具", "食物", "料理", "药剂", "prop", "props", "food"}
ENEMY_ALIASES = {"敌人", "怪物", "enemy", "enemies"}
TERM_ALIASES = {"词条", "术语", "term", "terms"}

# 图鉴范围词：parse_command、_parse_optional_scope、normalize_alias_kind 三处共用这一份。
# archive_entry 复用个人解析的档案别名，不另立一套。
ENCYCLOPEDIA_SCOPES: tuple[str, ...] = ("item", "prop", "enemy", "term", "archive_entry")
ENCYCLOPEDIA_SCOPE_ALIASES: dict[str, frozenset[str]] = {
    "item": frozenset(ITEM_ALIASES),
    "prop": frozenset(PROP_ALIASES),
    "enemy": frozenset(ENEMY_ALIASES),
    "term": frozenset(TERM_ALIASES),
    "archive_entry": frozenset(ARCHIVE_ALIASES),
}
# 非交互尾句里能直接点的范围词；档案条目的入口是个人解析的「档案」，不是 scope label。
ENCYCLOPEDIA_SCOPE_WORDS: dict[str, str] = {
    "item": "物品",
    "prop": "道具",
    "enemy": "敌人",
    "term": "词条",
    "archive_entry": "档案",
}

SCOPE_LABELS = {
    "operator": "干员",
    "weapon": "武器",
    "equipment": "装备",
    "equipment_catalog": "装备套组",
    "equipment_attribute": "装备",
    "stage": "关卡",
    "stage_catalog": "关卡目录",
    "item": "物品",
    "item_catalog": "物品目录",
    "prop": "道具",
    "prop_catalog": "道具目录",
    "enemy": "敌人",
    "enemy_catalog": "敌人目录",
    "term": "词条",
    "term_catalog": "词条目录",
    "archive_entry": "档案条目",
}

EQUIPMENT_ATTRIBUTE_NAMES = {
    "力量": "力量",
    "strength": "力量",
    "str": "力量",
    "敏捷": "敏捷",
    "agility": "敏捷",
    "agi": "敏捷",
    "智识": "智识",
    "智力": "智识",
    "wisdom": "智识",
    "wisd": "智识",
    "意志": "意志",
    "will": "意志",
}
EQUIPMENT_ATTRIBUTE_SHORT_NAMES = {"力": "力量", "敏": "敏捷", "智": "智识", "意": "意志"}
EQUIPMENT_ATTRIBUTE_ROLES = {"主": "main", "副": "sub", "main": "main", "sub": "sub"}
EQUIPMENT_ATTRIBUTE_ROLE_LABELS = {"main": "主", "sub": "副"}
_EQUIPMENT_ATTRIBUTE_SEPARATORS = re.compile(r"[+＋、,，/／|｜]+")
_EQUIPMENT_ATTRIBUTE_NOISE = re.compile(r"^[-_:：·\s]*(?:属性|能力|词条)?[-_:：·\s]*")
_SERIALIZED_AT_SEGMENT = re.compile(r"<at\b[^>]*?/?>", flags=re.IGNORECASE)

SHORTCUT_COMMANDS = {
    "efop": ("query", "operator"),
    "efoperator": ("query", "operator"),
    "终末地干员": ("query", "operator"),
    "efwp": ("query", "weapon"),
    "efweapon": ("query", "weapon"),
    "终末地武器": ("query", "weapon"),
    "efeq": ("query", "equipment"),
    "efequipment": ("query", "equipment"),
    "终末地装备": ("query", "equipment"),
    "efs": ("search", "all"),
    "efsearch": ("search", "all"),
    "终末地搜索": ("search", "all"),
}

CANDIDATE_SCORE_THRESHOLD = 65
CLEAR_SCORE = 70
AMBIGUITY_MARGIN = 8


@dataclass(frozen=True)
class ParsedEndfieldCommand:
    action: str
    scope: str = "all"
    query: str = ""
    source: str = ""
    rarity: str = ""
    dev_action: str = ""
    alias_action: str = ""
    args: tuple[str, ...] = ()
    char_level: int = 90
    char_potential: int = 5
    weapon_level: int = 90
    weapon_potential: int = 5
    weapon_skill_levels: tuple[tuple[int, int], ...] = ()
    enhance: int = 3
    account_selector: str = ""
    page: int = 1
    pool_filter: str = ""
    full: bool = False
    resource_tier: str = "零氪"
    currency_version: str = ""
    currency_types: tuple[int, ...] = ()
    change_type: int = 0
    start_date: str = ""
    end_date: str = ""
    days: int = 0
    all_history: bool = False
    status_name: str = ""
    status_level: int = 0
    arts_strength: int = 0
    challenge_kind: str = ""
    challenge_view: str = ""
    challenge_terms: tuple[str, ...] = ()
    challenge_difficulty: str = ""
    error: str = ""


@dataclass(frozen=True)
class EndfieldCandidate:
    kind: str
    key: str
    display_name: str
    score: int
    source: str = ""
    reason: str = ""
    variant: str = ""
    mode: str = ""
    revision: str = ""


@dataclass(frozen=True)
class EquipmentAttributeFilter:
    attribute: str
    role: str = "any"


@dataclass(frozen=True)
class LoadoutSlotSpec:
    name: str
    forge_levels: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class ParsedLoadoutSpec:
    items: tuple[LoadoutSlotSpec, ...]


def strip_message_mentions(rest: str) -> str:
    """Remove serialized At segments before parsing a text command.

    Alconna's ``AnyString`` pattern serializes a Satori ``At`` element into an
    XML-like token.  The target user is resolved from the original event; the
    token must not accidentally become a challenge name or a history argument.
    """
    return " ".join(_SERIALIZED_AT_SEGMENT.sub(" ", str(rest or "")).split())


def parse_command(rest: str) -> ParsedEndfieldCommand:
    parts = _split(rest)
    if not parts:
        return ParsedEndfieldCommand("help")

    if parts[0].lower() in RANDOM_WIKI_ALIASES:
        if len(parts) != 1:
            return ParsedEndfieldCommand("invalid", error="用法：/zmd 随机（随机一条公开 Wiki 资料，无需附加参数）。")
        return ParsedEndfieldCommand("random_wiki")

    if parts[0].casefold() in RESOURCE_ALIASES:
        return _parse_resources(parts[1:])

    personal = _parse_personal_command(parts)
    if personal is not None:
        return personal

    parts, source, error = _parse_source_option(parts)
    if error:
        return ParsedEndfieldCommand("invalid", error=error)
    parts, rarity, error = _parse_rarity_option(parts)
    if error:
        return ParsedEndfieldCommand("invalid", error=error)
    if not parts:
        return ParsedEndfieldCommand("help")

    head = parts[0].lower()
    if head in HELP_ALIASES:
        return ParsedEndfieldCommand("help")
    if head in SOURCE_ALIASES:
        return ParsedEndfieldCommand("source")
    if head in CALENDAR_ALIASES:
        return ParsedEndfieldCommand("calendar")
    if head in {"公告", "活动提醒", "announcements"}:
        return ParsedEndfieldCommand("announcements", args=tuple(parts[1:]))
    if head in DEV_ALIASES:
        dev_action = parts[1].lower() if len(parts) > 1 else "help"
        return ParsedEndfieldCommand("dev", dev_action=dev_action, args=tuple(parts[2:]))
    if head in ALIAS_COMMAND_ALIASES:
        action = parts[1].lower() if len(parts) > 1 else "help"
        if action in ALIAS_ADD_ALIASES:
            return ParsedEndfieldCommand("alias", alias_action="add", args=tuple(parts[2:]))
        return ParsedEndfieldCommand("alias", alias_action="add", args=tuple(parts[1:]))
    if head in LOADOUT_ALIASES:
        loadout_parts, levels, weapon_skill_levels, option_error = _parse_loadout_options(parts[1:])
        if option_error:
            return ParsedEndfieldCommand("invalid", error=option_error)
        return ParsedEndfieldCommand(
            "loadout",
            query=" ".join(loadout_parts).strip(),
            char_level=levels[0],
            char_potential=levels[1],
            weapon_level=levels[2],
            weapon_potential=levels[3],
            weapon_skill_levels=weapon_skill_levels,
            enhance=levels[4],
        )
    if head in QUICK_CALC_ALIASES:
        return _parse_quick_calc_command(parts[1:])
    if head in SEARCH_ALIASES:
        scope, query_parts = _parse_optional_scope(parts[1:])
        return ParsedEndfieldCommand("search", scope=scope, query=" ".join(query_parts).strip(), source=source, rarity=rarity)
    if head in OPERATOR_ALIASES:
        return ParsedEndfieldCommand(
            "query", scope="operator", query=" ".join(parts[1:]).strip(), source=source, rarity=rarity
        )
    if head in WEAPON_ALIASES:
        return ParsedEndfieldCommand(
            "query", scope="weapon", query=" ".join(parts[1:]).strip(), source=source, rarity=rarity
        )
    if head in EQUIPMENT_ALIASES:
        return ParsedEndfieldCommand(
            "query", scope="equipment", query=" ".join(parts[1:]).strip(), source=source, rarity=rarity
        )
    if head in STAGE_ALIASES:
        return ParsedEndfieldCommand(
            "query", scope="stage", query=" ".join(parts[1:]).strip(), source=source, rarity=rarity
        )
    for scope, aliases in ENCYCLOPEDIA_SCOPE_ALIASES.items():
        if head in aliases:
            return ParsedEndfieldCommand(
                "query", scope=scope, query=" ".join(parts[1:]).strip(), source=source, rarity=rarity
            )

    return ParsedEndfieldCommand("query", scope="all", query=" ".join(parts).strip(), source=source, rarity=rarity)


def _parse_quick_calc_command(parts: list[str]) -> ParsedEndfieldCommand:
    usage = "指令格式：/ef 速算 <等级+效果> <技艺强度>（如：/ef 速算 2腐蚀 200，效果支持腐蚀、导电、碎甲，等级范围 1–4）。"
    if len(parts) != 2:
        return ParsedEndfieldCommand("quick_calc", error=usage)

    effect_text = parts[0].strip()
    match = re.fullmatch(r"(?:lv\s*)?(\d+)\s*(腐蚀|导电|碎甲)", effect_text, flags=re.I)
    if match:
        level_text, status_name = match.groups()
    else:
        match = re.fullmatch(r"(腐蚀|导电|碎甲)\s*(?:lv\s*)?(\d+)", effect_text, flags=re.I)
        if not match:
            return ParsedEndfieldCommand("quick_calc", error=usage)
        status_name, level_text = match.groups()

    level = int(level_text)
    if level not in range(1, 5):
        return ParsedEndfieldCommand("quick_calc", error="异常效果等级需介于 1 至 4 之间。")
    if not re.fullmatch(r"\d+", parts[1].strip()):
        return ParsedEndfieldCommand("quick_calc", error="源石技艺强度需为非负整数。")

    return ParsedEndfieldCommand(
        "quick_calc",
        status_name=status_name,
        status_level=level,
        arts_strength=int(parts[1]),
    )


def _parse_personal_command(parts: list[str]) -> ParsedEndfieldCommand | None:
    head = parts[0].lower()
    if head in BUDGET_ALIASES:
        return ParsedEndfieldCommand("budget", args=tuple(parts[1:]))
    if head in OWNERSHIP_ALIASES:
        return _parse_ownership_command(parts[1:])
    if head in USAGE_ALIASES:
        return _parse_usage_refresh_command(parts[1:])
    if head in MONUMENT_ALIASES:
        return _parse_challenge_command("monument", parts[1:])
    if head in WAR_ECHO_ALIASES:
        return _parse_challenge_command("war_echo", parts[1:])
    if head in BIND_ALIASES:
        return ParsedEndfieldCommand("bind")
    if head in ACCOUNT_ALIASES:
        if len(parts) > 1 and parts[1].lower() in EXPLORATION_ALIASES:
            return ParsedEndfieldCommand("exploration", account_selector=" ".join(parts[2:]).strip())
        if len(parts) > 1 and parts[1].lower() in ACCOUNT_BASE_ALIASES:
            return ParsedEndfieldCommand(
                "account_base",
                account_selector=" ".join(parts[2:]).strip(),
            )
        return ParsedEndfieldCommand("accounts", account_selector=" ".join(parts[1:]).strip())
    if head in BUILD_ALIASES:
        return _parse_build_command(parts[1:])
    if head in INVESTMENT_ALIASES:
        return ParsedEndfieldCommand("account_investment", account_selector=" ".join(parts[1:]).strip())
    if head in CURRENCY_LOG_ALIASES:
        return _parse_currency_log_command(parts[1:])
    if head in PRIMARY_ALIASES:
        selector = " ".join(parts[1:]).strip()
        return ParsedEndfieldCommand("primary", account_selector=selector, error="请提供目标账号编号。" if not selector else "")
    if head in UNBIND_ALIASES:
        selector = " ".join(parts[1:]).strip()
        return ParsedEndfieldCommand("unbind", account_selector=selector, error="请提供目标账号编号。" if not selector else "")
    if head in AUTO_ATTENDANCE_ALIASES:
        return ParsedEndfieldCommand("auto_attendance", account_selector=" ".join(parts[1:]).strip())
    if head in ATTENDANCE_ALIASES:
        return ParsedEndfieldCommand("attendance", account_selector=" ".join(parts[1:]).strip() or "全部")
    if head in DASHBOARD_ALIASES:
        return ParsedEndfieldCommand("daily", account_selector=" ".join(parts[1:]).strip() or "全部")
    if head in EXPLORATION_ALIASES:
        return ParsedEndfieldCommand("exploration", account_selector=" ".join(parts[1:]).strip())
    if head in GACHA_SYNC_ALIASES:
        remaining, full, error = _parse_full_option(parts[1:])
        return ParsedEndfieldCommand(
            "gacha_sync", account_selector=" ".join(remaining).strip(), full=full, error=error
        )
    if head in GACHA_IMPORT_ALIASES:
        return ParsedEndfieldCommand("gacha_import", account_selector=" ".join(parts[1:]).strip())
    if head in GACHA_EXPORT_ALIASES:
        return ParsedEndfieldCommand("gacha_export", account_selector=" ".join(parts[1:]).strip() or "全部")
    if head in GACHA_HISTORY_ALIASES:
        remaining, pool_filter, error = _parse_pool_option(parts[1:])
        if error:
            return ParsedEndfieldCommand("gacha_history", error=error)
        page = 1
        if len(remaining) >= 2 and remaining[-1].isdigit():
            page = int(remaining.pop())
            if page < 1:
                return ParsedEndfieldCommand("gacha_history", error="查询页码需为正整数。")
        return ParsedEndfieldCommand(
            "gacha_history",
            account_selector=" ".join(remaining).strip(),
            page=page,
            pool_filter=pool_filter,
        )
    if head in GACHA_ALIASES:
        return ParsedEndfieldCommand("gacha", account_selector=" ".join(parts[1:]).strip())
    if head in MEDAL_ALIASES:
        sub = parts[1].lower() if len(parts) > 1 else ""
        if sub in MEDAL_REFRESH_ALIASES:
            return ParsedEndfieldCommand("medal_refresh")
        if sub in MEDAL_MISSING_ALIASES:
            return ParsedEndfieldCommand(
                "medal_missing",
                account_selector=" ".join(parts[2:]).strip() or "主账号",
            )
        return ParsedEndfieldCommand("medal_view")
    if head in ARCHIVE_ALIASES:
        sub = parts[1].lower() if len(parts) > 1 else ""
        if sub in MEDAL_REFRESH_ALIASES:
            return ParsedEndfieldCommand("archive_refresh")
        if sub in ARCHIVE_PROGRESS_ALIASES:
            return ParsedEndfieldCommand(
                "archive_progress",
                account_selector=" ".join(parts[2:]).strip() or "主账号",
            )
        # 选项只在这个分支里剥：全局预解析会打坏「/ef 流水 2 --all」这类个人命令。
        remaining, archive_source, source_error = _parse_source_option(parts[1:])
        if source_error:
            return ParsedEndfieldCommand("invalid", error=source_error)
        remaining, archive_rarity, rarity_error = _parse_rarity_option(remaining)
        if rarity_error:
            return ParsedEndfieldCommand("invalid", error=rarity_error)
        if not remaining:
            return ParsedEndfieldCommand("archive_view")
        return ParsedEndfieldCommand(
            "query",
            scope="archive_entry",
            query=" ".join(remaining).strip(),
            source=archive_source,
            rarity=archive_rarity,
        )
    return None


def _parse_build_command(parts: list[str]) -> ParsedEndfieldCommand:
    if parts[:1] != ["排行"]:
        selector = ""
        if len(parts) >= 2 and parts[-2] in ACCOUNT_ALIASES:
            selector, parts = parts[-1], parts[:-2]
        elif parts and (parts[-1].isdigit() or parts[-1] in PRIMARY_ALIASES):
            selector = parts.pop()
        return ParsedEndfieldCommand("build", query=" ".join(parts), account_selector=selector)
    scope, refresh, words = "auto", False, []
    for token in parts[1:]:
        value = token.lower()
        if value in OWNERSHIP_GROUP_ALIASES or value in OWNERSHIP_GLOBAL_ALIASES:
            selected = "group" if value in OWNERSHIP_GROUP_ALIASES else "global"
            if scope not in ("auto", selected):
                return ParsedEndfieldCommand("build_rank", error="请只选择群内或全局。")
            scope = selected
        elif value in USAGE_REFRESH_ALIASES:
            refresh = True
        else:
            words.append(token)
    if len(words) > 1 and any(word in ("理智", "评级") for word in words):
        return ParsedEndfieldCommand("build_rank", error="请只选择干员、理智或评级中的一项。")
    return ParsedEndfieldCommand("build_refresh" if refresh else "build_rank", scope=scope, query=" ".join(words))


def _parse_ownership_command(parts: list[str]) -> ParsedEndfieldCommand:
    scope = "auto"
    refresh = False
    for raw in parts:
        token = raw.casefold()
        if token in MEDAL_REFRESH_ALIASES:
            if refresh:
                return ParsedEndfieldCommand("ownership_stats", error="刷新选项不可重复输入。")
            refresh = True
            continue
        if token in OWNERSHIP_GROUP_ALIASES:
            if scope != "auto":
                return ParsedEndfieldCommand("ownership_stats", error="统计范围仅可指定一次。")
            scope = "group"
            continue
        if token in OWNERSHIP_GLOBAL_ALIASES:
            if scope != "auto":
                return ParsedEndfieldCommand("ownership_stats", error="统计范围仅可指定一次。")
            scope = "global"
            continue
        return ParsedEndfieldCommand(
            "ownership_stats",
            error="指令格式：/ef 持有率 [群内|全局] 或 /ef 持有率 刷新 [群内|全局]。",
        )
    return ParsedEndfieldCommand("ownership_refresh" if refresh else "ownership_stats", scope=scope)


def _parse_usage_refresh_command(parts: list[str]) -> ParsedEndfieldCommand:
    """解析「/ef 使用率 刷新 [群内|全局]」:影拓与回响一次刷完。"""
    scope = "auto"
    refresh = False
    for raw in parts:
        token = raw.casefold()
        if token in USAGE_REFRESH_ALIASES:
            if refresh:
                return ParsedEndfieldCommand(
                    "challenge",
                    challenge_kind="",
                    challenge_view="usage_refresh",
                    error="刷新选项不可重复输入。",
                )
            refresh = True
            continue
        if token in OWNERSHIP_GROUP_ALIASES:
            if scope != "auto":
                return ParsedEndfieldCommand(
                    "challenge",
                    challenge_kind="",
                    challenge_view="usage_refresh",
                    error="统计范围仅可指定一次。",
                )
            scope = "group"
            continue
        if token in OWNERSHIP_GLOBAL_ALIASES:
            if scope != "auto":
                return ParsedEndfieldCommand(
                    "challenge",
                    challenge_kind="",
                    challenge_view="usage_refresh",
                    error="统计范围仅可指定一次。",
                )
            scope = "global"
            continue
        return ParsedEndfieldCommand(
            "challenge",
            challenge_kind="",
            challenge_view="usage_refresh",
            error="指令格式：/ef 使用率 刷新 [群内|全局]。",
        )
    if not refresh:
        return ParsedEndfieldCommand(
            "challenge",
            challenge_kind="",
            challenge_view="usage_refresh",
            error="指令格式：/ef 使用率 刷新 [群内|全局]。",
        )
    return ParsedEndfieldCommand(
        "challenge",
        challenge_kind="",
        challenge_view="usage_refresh",
        scope=scope,
    )


def _split_difficulty_suffix(token: str) -> tuple[str, str]:
    """Split ``野性旧事·残酷`` into its bare name and difficulty suffix."""
    match = re.match(r"^(?P<name>.+?)\s*[·・]\s*(?P<difficulty>[^·・]+)$", token)
    if match is None:
        return token, ""
    return match.group("name").strip(), match.group("difficulty").strip()


def _parse_usage_command(kind: str, parts: list[str]) -> ParsedEndfieldCommand:
    """解析「<玩法> 使用率 ...」:范围词、难度与刷新开关各只认一次。"""
    remaining = list(parts)
    scope = "auto"
    difficulty_aliases = {
        "monument": {
            "普通": "normal", "normal": "normal", "n": "normal",
            "苦难": "hard", "困难": "hard", "hard": "hard", "h": "hard",
        },
        "war_echo": {
            "普通": "normal", "normal": "normal", "n": "normal",
            "困难": "hard", "hard": "hard", "h": "hard",
            "残酷": "cruel", "苦难": "cruel", "cruel": "cruel", "c": "cruel",
        },
    }[kind]
    difficulty = ""
    terms: list[str] = []
    history = False
    page = 1
    for token in remaining:
        lowered = token.casefold()
        if lowered in CHALLENGE_HISTORY_ALIASES:
            if history:
                return ParsedEndfieldCommand(
                    "challenge", challenge_kind=kind, challenge_view="usage_history",
                    error="历史选项不可重复输入。",
                )
            history = True
            continue
        page_match = re.fullmatch(r"(?:第\s*)?(\d+)\s*页", token)
        if page_match is None and lowered.startswith("page"):
            page_match = re.fullmatch(r"page[-_ ]?(\d+)", lowered)
        if page_match is not None:
            # 历史总使用率一次覆盖全部期次，不再分页。
            return ParsedEndfieldCommand(
                "challenge",
                challenge_kind=kind,
                challenge_view="usage_history" if history else "usage",
                error="使用率不需要页码，历史总使用率一次给出全部期次。",
            )
        if lowered in USAGE_REFRESH_ALIASES:
            # 刷新已收成一个二级入口，玩法前缀不再单独承担刷新。
            return ParsedEndfieldCommand(
                "challenge",
                challenge_kind=kind,
                challenge_view="usage_history" if history else "usage",
                error="刷新请用 /ef 使用率 刷新 [群内|全局]，一次刷完影拓与回响。",
            )
        if lowered in OWNERSHIP_GROUP_ALIASES or lowered in OWNERSHIP_GLOBAL_ALIASES:
            resolved = "group" if lowered in OWNERSHIP_GROUP_ALIASES else "global"
            if scope != "auto" and scope != resolved:
                return ParsedEndfieldCommand(
                    "challenge", challenge_kind=kind, challenge_view="usage",
                    error="统计范围仅可指定一次。",
                )
            scope = resolved
            continue
        normalized = difficulty_aliases.get(lowered)
        if normalized is None:
            bare, suffix = _split_difficulty_suffix(token)
            if suffix and bare:
                normalized = difficulty_aliases.get(suffix.casefold())
                if normalized:
                    token = bare
        if normalized:
            if difficulty and difficulty != normalized:
                return ParsedEndfieldCommand(
                    "challenge", challenge_kind=kind, challenge_view="usage",
                    error="关卡难度仅可指定一项。",
                )
            difficulty = normalized
            continue
        terms.append(token)
    view = "usage_history" if history else "usage"
    return ParsedEndfieldCommand(
        "challenge",
        challenge_kind=kind,
        challenge_view=view,
        scope=scope,
        challenge_terms=tuple(terms),
        challenge_difficulty=difficulty,
        page=page,
    )


def _parse_challenge_command(kind: str, parts: list[str]) -> ParsedEndfieldCommand:
    """Parse personal challenge commands while keeping account selection explicit.

    Challenge names are intentionally left as tokens for the data layer: the
    API owns the canonical names and can therefore apply the same conservative
    fuzzy matching to Chinese and English aliases.
    """
    remaining = list(parts)
    account_selector = ""
    if remaining and remaining[0].casefold() in USAGE_ALIASES:
        return _parse_usage_command(kind, remaining[1:])
    for index, token in enumerate(remaining):
        lowered = token.casefold()
        if lowered in ACCOUNT_ALIASES or lowered.startswith(("账号=", "账户=", "account=")):
            if "=" in token:
                account_selector = token.split("=", 1)[1].strip()
            else:
                account_selector = " ".join(remaining[index + 1:]).strip()
            remaining = remaining[:index]
            break

    view = "overview"
    all_history = False
    page = 1
    if remaining and remaining[0].casefold() in CHALLENGE_HISTORY_ALIASES:
        view = "history"
        remaining.pop(0)
        all_history = True
        for index, token in enumerate(tuple(remaining)):
            match = re.fullmatch(r"(?:第\s*)?(\d+)\s*页", token, flags=re.IGNORECASE)
            if match is None:
                match = re.fullmatch(r"page[-_ ]?(\d+)", token, flags=re.IGNORECASE)
            if match is None and token.isdecimal() and len(remaining) == 1:
                match = re.fullmatch(r"(\d+)", token)
            if match is not None:
                page = int(match.group(1))
                if page < 1:
                    return ParsedEndfieldCommand("challenge", challenge_kind=kind, error="查询页码需为正整数。")
                all_history = False
                remaining.pop(index)
                break
        if remaining:
            return ParsedEndfieldCommand(
                "challenge",
                challenge_kind=kind,
                challenge_view=view,
                account_selector=account_selector,
                page=page,
                all_history=all_history,
                error="历史查询仅支持指定页码与账号参数。",
            )
        return ParsedEndfieldCommand(
            "challenge",
            challenge_kind=kind,
            challenge_view=view,
            account_selector=account_selector,
            page=page,
            all_history=all_history,
        )

    difficulty_aliases = {
        "monument": {
            "普通": "normal", "normal": "normal", "n": "normal",
            "苦难": "hard", "困难": "hard", "hard": "hard", "h": "hard",
        },
        "war_echo": {
            "普通": "normal", "normal": "normal", "n": "normal",
            "困难": "hard", "hard": "hard", "h": "hard",
            "残酷": "cruel", "苦难": "cruel", "cruel": "cruel", "c": "cruel",
        },
    }[kind]
    difficulty = ""
    filtered: list[str] = []
    for token in remaining:
        normalized = difficulty_aliases.get(token.casefold())
        consumed = normalized is not None
        if normalized is None:
            # AKEData ships stage names with the difficulty baked in
            # ("野性旧事·残酷"), so accept that spelling as a difficulty too
            # and keep the bare name for matching.
            bare, suffix = _split_difficulty_suffix(token)
            normalized = difficulty_aliases.get(suffix.casefold()) if suffix else None
            if normalized and bare:
                token = bare
                consumed = False
            else:
                normalized = None
        if normalized:
            if difficulty and difficulty != normalized:
                return ParsedEndfieldCommand("challenge", challenge_kind=kind, error="关卡难度仅可指定一项。")
            difficulty = normalized
        if not consumed:
            filtered.append(token)
    remaining = filtered
    if remaining:
        view = "detail"
    return ParsedEndfieldCommand(
        "challenge",
        challenge_kind=kind,
        challenge_view=view,
        challenge_terms=tuple(remaining),
        challenge_difficulty=difficulty,
        account_selector=account_selector,
        page=page,
        all_history=all_history,
    )


def _parse_resources(parts: list[str]) -> ParsedEndfieldCommand:
    from ..resources.budget_options import TIERS

    query = ""
    tier = ""
    flags = []
    for part in parts:
        if part in {"--含信用", "--含月签", "--含额外"}:
            flags.append(part)
        elif part in TIERS:
            if tier:
                return ParsedEndfieldCommand("invalid", error="每次只能选择一个档位，请选零氪、小月卡或大小月卡。")
            tier = part
        elif not query and re.fullmatch(r"[0-9]+\.[0-9]+|全部|历史|all|常驻", part.casefold()):
            query = part.casefold()
        else:
            return ParsedEndfieldCommand(
                "invalid", error="用法：/ef 版本资源 [版本号|全部|常驻] [零氪|小月卡|大小月卡] [--含额外|--含信用|--含月签]",
            )
    if query == "常驻" and tier:
        return ParsedEndfieldCommand("invalid", error="新账号常驻奖励不区分月卡档位，请发送 /ef 版本资源 常驻。")
    return ParsedEndfieldCommand("resources", query=query, resource_tier=tier or "零氪", args=tuple(flags))


def _parse_currency_log_command(parts: list[str]) -> ParsedEndfieldCommand:
    remaining: list[str] = []
    currency_types: list[int] = []
    version = ""
    date_values: list[str] = []
    start_date = ""
    end_date = ""
    days = 0
    change_type = 0
    all_history = False
    index = 0

    while index < len(parts):
        part = parts[index]
        lowered = part.casefold()
        option, equals, inline_value = part.partition("=")
        option_lower = option.casefold()
        if option_lower in {"--资源", "--币种", "--currency", "--currencies", "--resource", "-r"}:
            value, index, error = _take_currency_option_value(parts, index, inline_value if equals else "")
            if error:
                return ParsedEndfieldCommand("currency_log", error=error)
            parsed, error = _parse_currency_types(value)
            if error:
                return ParsedEndfieldCommand("currency_log", error=error)
            currency_types.extend(parsed)
            continue
        if option_lower in {"--类型", "--变动", "--change", "--change-type", "-t"}:
            value, index, error = _take_currency_option_value(parts, index, inline_value if equals else "")
            if error:
                return ParsedEndfieldCommand("currency_log", error=error)
            parsed = _parse_change_type(value)
            if parsed is None:
                return ParsedEndfieldCommand("currency_log", error=f"流水变动类型不支持 {value}，可选范围：全部、获取、消耗。")
            if change_type and change_type != parsed:
                return ParsedEndfieldCommand("currency_log", error="流水变动类型仅可指定一项。")
            change_type = parsed
            continue
        if option_lower in {"--开始", "--起始", "--from", "--start"}:
            value, index, error = _take_currency_option_value(parts, index, inline_value if equals else "")
            if error:
                return ParsedEndfieldCommand("currency_log", error=error)
            normalized = _normalize_currency_date(value)
            if normalized is None:
                return ParsedEndfieldCommand("currency_log", error=f"起始日期格式有误：{value}。")
            if start_date:
                return ParsedEndfieldCommand("currency_log", error="起始日期仅可指定一个。")
            start_date = normalized
            continue
        if option_lower in {"--结束", "--截止", "--to", "--end"}:
            value, index, error = _take_currency_option_value(parts, index, inline_value if equals else "")
            if error:
                return ParsedEndfieldCommand("currency_log", error=error)
            normalized = _normalize_currency_date(value)
            if normalized is None:
                return ParsedEndfieldCommand("currency_log", error=f"结束日期格式有误：{value}。")
            if end_date:
                return ParsedEndfieldCommand("currency_log", error="结束日期仅可指定一个。")
            end_date = normalized
            continue
        if option_lower in {"--天数", "--天", "--days", "--day", "-d"}:
            value, index, error = _take_currency_option_value(parts, index, inline_value if equals else "")
            if error:
                return ParsedEndfieldCommand("currency_log", error=error)
            if not re.fullmatch(r"\d+", value) or int(value) <= 0:
                return ParsedEndfieldCommand("currency_log", error="查询天数需为正整数。")
            parsed_days = int(value)
            if days and days != parsed_days:
                return ParsedEndfieldCommand("currency_log", error="查询天数仅可指定一次。")
            days = parsed_days
            continue
        if option_lower in {"-a", "--all", "--全部"}:
            if equals and inline_value.strip():
                return ParsedEndfieldCommand("currency_log", error=f"参数 {part} 无需提供取值。")
            all_history = True
            index += 1
            continue

        if re.fullmatch(r"[0-9]+\.[0-9]+", part):
            if version:
                return ParsedEndfieldCommand("currency_log", error="每次只能查询一个版本的流水。")
            version = part
            index += 1
            continue
        range_values = _currency_date_values(part)
        if range_values is not None:
            if not range_values:
                return ParsedEndfieldCommand("currency_log", error=f"日期格式有误：{part}。")
            date_values.extend(range_values)
            index += 1
            continue
        if lowered in _CURRENCY_TYPE_ALIASES:
            currency_types.append(_CURRENCY_TYPE_ALIASES[lowered])
        elif lowered in _CHANGE_TYPE_ALIASES:
            parsed = _CHANGE_TYPE_ALIASES[lowered]
            if change_type and change_type != parsed:
                return ParsedEndfieldCommand("currency_log", error="流水变动类型仅可指定一项。")
            change_type = parsed
        else:
            remaining.append(part)
        index += 1

    if version and (date_values or start_date or end_date or days or all_history):
        return ParsedEndfieldCommand("currency_log", error="版本号不能与日期、天数或 --all 同时使用。")
    if date_values:
        if start_date or end_date:
            return ParsedEndfieldCommand("currency_log", error="请在位置参数与 --开始/--结束 选项中二选一指定日期，不可混用。")
        if len(date_values) > 2:
            return ParsedEndfieldCommand("currency_log", error="日期范围最多指定起始与结束两个日期。")
        start_date = date_values[0]
        end_date = date_values[-1]
    if all_history and (start_date or end_date):
        return ParsedEndfieldCommand("currency_log", error="--all 选项不可与日期范围同时使用。")
    if days and (start_date or end_date):
        return ParsedEndfieldCommand("currency_log", error="查询天数不可与日期范围同时使用。")
    if all_history and days:
        return ParsedEndfieldCommand("currency_log", error="--all 选项不可与查询天数同时使用。")
    return ParsedEndfieldCommand(
        "currency_log",
        account_selector=" ".join(remaining).strip(),
        currency_version=version,
        currency_types=tuple(dict.fromkeys(currency_types)),
        change_type=change_type,
        start_date=start_date,
        end_date=end_date,
        days=days,
        all_history=all_history,
    )


_CURRENCY_TYPE_ALIASES = {
    "源石": 1,
    "衍质源石": 1,
    "originium": 1,
    "嵌晶玉": 2,
    "晶玉": 2,
    "diamond": 2,
    "crystal": 2,
    "武库配额": 3,
    "配额": 3,
    "quota": 3,
}

_CHANGE_TYPE_ALIASES = {
    "全部": 0,
    "all": 0,
    "获取": 1,
    "获得": 1,
    "收入": 1,
    "gain": 1,
    "消耗": 2,
    "支出": 2,
    "consume": 2,
    "spend": 2,
}


def _take_currency_option_value(parts: list[str], index: int, inline_value: str) -> tuple[str, int, str]:
    if inline_value.strip():
        return inline_value.strip(), index + 1, ""
    if index + 1 >= len(parts):
        return "", index + 1, f"选项 {parts[index]} 缺少对应参数。"
    return parts[index + 1].strip(), index + 2, ""


def _parse_currency_types(value: str) -> tuple[tuple[int, ...], str]:
    tokens = [token.strip() for token in re.split(r"[+,，、/／|｜]+", str(value or "")) if token.strip()]
    if not tokens:
        return (), "资源类型不可为空。"
    result: list[int] = []
    for token in tokens:
        lowered = token.casefold()
        if lowered in {"全部", "all"}:
            result.extend((1, 2, 3))
            continue
        if token.isdecimal() and int(token) in {1, 2, 3}:
            result.append(int(token))
            continue
        currency_type = _CURRENCY_TYPE_ALIASES.get(lowered)
        if currency_type is None:
            return (), f"资源类型不支持 {token}，可选范围：源石、嵌晶玉、武库配额。"
        result.append(currency_type)
    return tuple(dict.fromkeys(result)), ""


def _parse_change_type(value: str) -> int | None:
    lowered = str(value or "").strip().casefold()
    if lowered.isdecimal() and int(lowered) in {0, 1, 2}:
        return int(lowered)
    return _CHANGE_TYPE_ALIASES.get(lowered)


def _currency_date_values(value: str) -> tuple[str, ...] | None:
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", text) or text.casefold() in {"今天", "today", "昨天", "yesterday"}:
        normalized = _normalize_currency_date(text)
        return (normalized,) if normalized else ()
    match = re.fullmatch(
        r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|今天|today|昨天|yesterday)\s*(?:~|～|至|到)\s*"
        r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|今天|today|昨天|yesterday)",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return None
    start = _normalize_currency_date(match.group(1))
    end = _normalize_currency_date(match.group(2))
    return (start, end) if start and end else ()


def _normalize_currency_date(value: str) -> str | None:
    text = str(value or "").strip()
    if text.casefold() in {"今天", "today", "昨天", "yesterday"}:
        return text.casefold()
    normalized = text.replace("/", "-")
    try:
        return date.fromisoformat(normalized).isoformat()
    except ValueError:
        return None


def _parse_pool_option(parts: list[str]) -> tuple[list[str], str, str]:
    remaining: list[str] = []
    pool_filter = ""
    index = 0
    while index < len(parts):
        part = parts[index]
        lowered = part.lower()
        if lowered in {"--池", "--pool"}:
            if index + 1 >= len(parts):
                return remaining, pool_filter, f"选项 {part} 缺少卡池名称。"
            value = parts[index + 1].strip()
            index += 2
        elif lowered.startswith("--池=") or lowered.startswith("--pool="):
            value = part.split("=", 1)[1].strip()
            index += 1
        else:
            remaining.append(part)
            index += 1
            continue
        if not value:
            return remaining, pool_filter, "卡池名称不可为空。"
        if pool_filter and pool_filter != value:
            return remaining, pool_filter, "卡池筛选仅可指定一个。"
        pool_filter = value
    return remaining, pool_filter, ""


def _parse_full_option(parts: list[str]) -> tuple[list[str], bool, str]:
    remaining: list[str] = []
    full = False
    for part in parts:
        if part.lower() == "--full":
            if full:
                return remaining, full, "--full 选项仅可指定一次。"
            full = True
        else:
            remaining.append(part)
    return remaining, full, ""


def parse_shortcut_command(command_name: str, rest: str) -> ParsedEndfieldCommand:
    key = command_name.strip().lstrip("/").lower()
    action, scope = SHORTCUT_COMMANDS.get(key, ("query", "all"))
    parts, source, error = _parse_source_option(_split(rest))
    if error:
        return ParsedEndfieldCommand("invalid", error=error)
    parts, rarity, error = _parse_rarity_option(parts)
    if error:
        return ParsedEndfieldCommand("invalid", error=error)
    return ParsedEndfieldCommand(action, scope=scope, query=" ".join(parts).strip(), source=source, rarity=rarity)


def choose_candidate(candidates: Sequence[EndfieldCandidate]) -> tuple[EndfieldCandidate | None, list[EndfieldCandidate]]:
    ordered = sorted(candidates, key=lambda item: item.score, reverse=True)
    if not ordered:
        return None, []
    best = ordered[0]
    if best.score < CLEAR_SCORE:
        return None, ordered
    if len(ordered) > 1 and best.score - ordered[1].score < AMBIGUITY_MARGIN:
        return None, ordered
    return best, []


def score_candidate(query: str, *values: str) -> int:
    normalized_query = _normalize(query)
    if not normalized_query:
        return 0
    query_keys = _search_keys(query)
    query_pinyin = _pinyin_syllables(query) if not normalized_query.isascii() else ()
    best = 0
    for value in values:
        normalized_value = _normalize(value)
        if not normalized_value:
            continue
        if (
            normalized_query.isascii()
            and normalized_value.isascii()
            and _ascii_name_gap_too_large(normalized_query, value)
        ):
            continue
        pair_score = _score_normalized_pair(normalized_query, normalized_value)
        if pair_score > best:
            best = pair_score
            if best >= 100:
                return 100
        if best < 88:
            if normalized_query.isascii():
                pinyin_score = _score_ascii_pinyin_pair(query_keys[0], _pinyin_syllables(value))
                if pinyin_score > best:
                    best = min(pinyin_score, 88)
                if best < 88 and len(query_keys[1]) >= 2:
                    if query_keys[1] == _search_keys(value)[1]:
                        best = 88
            else:
                pinyin_score = _score_pinyin_syllable_pair(query_pinyin, _pinyin_syllables(value))
                if pinyin_score >= 82:
                    best = max(best, min(pinyin_score, 88))
    return best


def score_entity_candidate(kind: str, query: str, canonical_name: str, *values: str) -> int:
    return score_candidate(
        query,
        canonical_name,
        *values,
        *aliases_for(kind, canonical_name),
    )


def dev_visible_for_user(user_id: str, superusers: Iterable[str]) -> bool:
    return str(user_id) in {str(item) for item in superusers}


def normalize_alias_kind(value: str) -> str:
    lowered = str(value or "").strip().lower()
    if lowered in OPERATOR_ALIASES:
        return "operator"
    if lowered in WEAPON_ALIASES:
        return "weapon"
    if lowered in EQUIPMENT_ALIASES:
        return "equipment"
    for scope, aliases in ENCYCLOPEDIA_SCOPE_ALIASES.items():
        if lowered in aliases:
            return scope
    return ""


def format_help() -> str:
    return "\n".join(
        [
            "终末地功能指令一览：",
            "  /zmd 随机 | /ef random —— 随机一条公开 Wiki 资料，无需绑定，不含个人数据",
            "  /ef 绑定 | /ef 添加账号 —— 绑定游戏账号（限私聊；国服支持 Token 与短信验证，二维码暂未开放；国际服（亚服、欧美服）支持 SKPORT Token；可添加多个账号）",
            "  /ef 账号 [编号] —— 生成账号概览图（干员阵容、武器装备、技能与潜能阶数）",
            "  /ef 练度 [干员] [编号] —— 查看账号总览或单干员练度，群聊可 @群友查询其主账号",
            "  /ef 练度 排行 [干员|理智|评级] [群内|全局] [刷新] —— 默认按主力 9 人均分排行，含角色与武器潜能，管理员可刷新",
            "  /ef 养成统计 [编号] —— 统计当前档案内角色养成消耗与材料总览（别名：/ef 资源消耗）",
            "  /ef 影拓 [账号 <编号|昵称|UID后四位>] [@群友] —— 查询当前主题个人通关进度",
            "  /ef 影拓 历史 [第N页] [账号 ...] [@群友] —— 浏览往期主题通关总览（超 2 页合并转发）",
            "  /ef 影拓 <主题> [关卡] [普通|苦难] [账号 ...] [@群友] —— 查看指定主题关卡的详细记录",
            "  /ef 回响 [账号 ...] [@群友] —— 查看当期赛季星数、轮换进度及个人成绩",
            "  /ef 回响 历史 [第N页] [账号 ...] [@群友] —— 分页浏览往期赛季历史",
            "  /ef 回响 <赛季> [轮换] [关卡] [普通|困难|残酷] [账号 ...] [@群友] —— 查询特定赛季关卡挑战详情（不写关卡时显示该赛季总览）",
            "  /ef 影拓 使用率 [主题] [关卡] [普通|苦难] [群内|全局] —— 统计本群已绑定成员的最佳记录阵容使用率",
            "  /ef 回响 使用率 [赛季] [轮换] [关卡] [普通|困难|残酷] [群内|全局] —— 同上，统计战争回响",
            "  /ef 影拓 使用率 历史 [群内|全局] —— 跨全部期次的干员总使用率（回响同理）",
            "  /ef 影拓 使用率 @群友 —— 只看该成员的使用率，可与 历史 叠加",
            "  /ef 使用率 刷新 [群内|全局] —— 立即抓取影拓与回响快照（群管或机器人管理员），每 10 分钟也会自动补齐",
            "  群聊末尾 @群友 时查询对方绑定的主账号；未绑定时仅返回文字提示",
            "  /ef 资源流水 [账号] [版本号|日期|开始日期 结束日期|--天数 N/-d N] [@群友] —— 查询国服、亚服和欧美服的资源流水（默认近一个月，支持版本号如 1.7，群聊可 @群友查询其主账号）",
            "  /ef 资源流水 [账号] [--资源 源石|嵌晶玉|武库配额] [--类型 获取|消耗] [-a/--all] —— 按币种与变动类型筛选收支明细",
            "  /ef 账号 基建 [账号] —— 查看集成工业据点产出效率、票据库存与干员心情",
            "  /ef 主账号 <编号> | /ef 解绑 <编号> —— 设定默认主账号或解除绑定（限私聊）",
            "  /ef 签到 [全部|编号|昵称|UID后四位] —— 执行森空岛或 SKPORT 每日签到并获取奖励；若还绑定了明日方舟，会顺带签到其全部角色并合成一张图",
            "  /ef 自动签到 [开启|关闭|状态|通知 简报|仅失败|卡片|静默] —— 每日自动错峰签到已绑定的终末地与明日方舟角色（默认每日私聊文字简报）",
            "  /ef 日常 [全部|编号|昵称|UID后四位] —— 展示理智回复、日常活跃、每周事务及通行证进度看板",
            "  /ef 探索 [编号|昵称|UID后四位] —— 全部地区六类收集进度，默认主账号；/zmd 探索 同效",
            "  /ef 抽卡 [账号] | /ef 抽卡同步 [账号] [--full] —— 统计抽卡记录与欧气分析（超 3 张图合并转发）",
            "  /ef 抽卡导入 [账号] —— 导入 AKEGF 文件或小黑盒统计（限私聊）",
            "  /ef 抽卡导出 [账号] —— 把逐抽记录导出为 AKEGF 文件，默认全部账号（限私聊）",
            "  /ef 抽卡记录 [账号] [页码] [--池 <名称>] —— 分页检视抽卡历史明细",
            "  /ef 奖章 —— 统计当前版本蚀刻章总数及新增奖章",
            "  /ef 奖章 刷新 —— 同步 AKEData 最新奖章数据并更新版本对比基准",
            "  /ef 奖章 缺章 [账号] —— 检查当前账号未解锁、未升满或未镀层的奖章",
            "  /ef 档案 —— 统计中枢档案、音像存档与见闻辑录总数及新增项",
            "  /ef 档案 刷新 —— 同步 AKEData 最新档案数据并更新版本对比基准",
            "  /ef 档案 收集 [账号] —— 统计当前账号已解锁档案与全库收录进度",
            "  /ef 持有率 [群内|全局] —— 统计匿名干员持有率（群聊默认统计本群，私聊默认全局）",
            "  /ef 持有率 刷新 [群内|全局] —— 手动更新持有率快照（管理员可刷新本群，机器人管理员可刷新全局）",
            "  /ef 速算 2腐蚀 200 —— 计算异常效果与技艺强度的伤害数值（支持腐蚀、导电、碎甲）",
            "  /ef 攒抽 [账号] [本期|下期|版本末|日期] [零氪|小月卡|大小月卡] [--已清] —— 估算可用抽数和保底缺口，默认算到版本末",
            "  /ef 攒抽 --玉 N --源石 N --特许 N --限时 N --垫抽 N —— 按需填写库存和小保底进度，--已清 排除进行中活动",
            "  /ef 版本资源 [版本号|全部] [零氪|小月卡|大小月卡] —— 默认零氪，查看开服累计可发 /ef 版本资源 全部 大小月卡",
            "  /ef 版本资源 常驻 —— 查看新账号常驻奖励，不区分月卡档位",
            "  单版本或全部可加 --含额外、--含信用 或 --含月签，额外奖励不计入合计",
            "  /ef 版本日历 —— 查看当前版本各项活动与关卡开放日程表",
            "  /ef 公告 帮助 —— 订阅国服活动公告，多活动合并成一张图并提前提醒（开始/结束/维护）",
            "",
            "  /ef <关键词>",
            "  /ef 干员 <名称> | /ef op <名称>",
            "  /ef 武器 <名称> | /ef wp <名称>",
            "  /ef 装备 <名称> | /ef eq <名称>",
            "  /ef 装备（查看全部套组）| /ef 装备 <套组名>",
            "  /ef 装备 主力量 副敏捷（按主副属性筛选）",
            "  /ef 关卡 | /ef 副本（查看关卡资料目录）",
            "  /ef 副本 <关卡名> [变体名|总览]",
            "  /ef 物品 | /ef 材料（查看物品目录）",
            "  /ef 物品 <名称>（物品说明、获取途径）",
            "  /ef 道具 | /ef 食物（查看道具目录）",
            "  /ef 道具 <名称>（使用效果、冷却与恢复）",
            "  /ef 敌人 | /ef 怪物（查看敌人目录）",
            "  /ef 敌人 <名称>（抗性与出现区域）",
            "  /ef 词条 | /ef 术语（查看词条目录）",
            "  /ef 词条 <名称>（词条说明、关联词条与来源技能）",
            "  /ef 档案 <名称>（档案条目详情）",
            "  /ef 配装（交互输入干员、可选武器与装备）",
            "  /ef 配装 佩丽卡 脉冲源石配件 脉冲甲 脉冲源石配件 超轻域手 角色潜能2 武器潜能3",
            "  /ef 搜索 <关键词> | /efs <关键词>",
            "  /ef <关键词> --source <fz|akedata|warfarin>（关卡仅支持 AkeData）",
            "  /ef 数据源",
            "",
            "参数说明：-s/--source 可选 FZ Wiki、AkeData 或 Warfarin Wiki；关卡数据固定使用 AkeData。",
            "干员速览：/ef 干员；支持按属性或职业过滤，例如 /ef 干员 灼热、/ef 干员 术师。",
            "武器速览：/ef 武器；支持按类型过滤，例如 /ef 武器 单手剑。",
            "装备目录：默认筛选金色品质；--all 展示全品阶，--rarity 支持 gold、purple、blue、all。",
            "属性检索：主副词条可省略前缀，如“力量 敏捷”即匹配同时拥有这两项属性的装备。",
            "百科图鉴：物品、道具、敌人、词条与档案条目均使用 AkeData；/ef 档案 <名称> 查看详情，/ef 档案 查看版本总览。",
            "配装规则：首个名称必须为干员；武器与装备位置不限，省略武器时默认使用推荐配置。默认干员与武器 90 级、潜能 5 阶、词条 3 锻。",
            "潜能调整：在末尾追加“角色潜能2 武器潜能3”。",
            "技能调整：在末尾追加“武器技能1等级5”；支持多次输入以调整多个技能。",
            "词条锻造：在对应装备后追加“词条2锻造2”；支持单独为多件装备设定锻造层数。",
            "快捷指令：/efop <名称>、/efwp <名称>、/efeq <名称>、/终末地干员 <名称>、/终末地武器 <名称>、/终末地装备 <名称>",
        ]
    )


def format_source() -> str:
    return "\n".join(
        [
            "资料来源：各类别优先检索顺序如下。",
            f"干员：{source_labels(source_order('operator'))}",
            f"武器：{source_labels(source_order('weapon'))}",
            f"装备：{source_labels(source_order('equipment'))}",
            f"关卡：{source_labels(source_order('stage'))}",
            "关卡数据独家采用 AkeData；其他类别按顺序回退备选来源。",
            "物品、道具、敌人、词条及档案条目均固定采用 AkeData。",
        ]
    )


def format_unknown() -> str:
    return "指令不存在或输入参数有误。发送 /ef help 查看完整指令指引。"


def format_error(error: str) -> str:
    return f"输入参数有误：{error}\n发送 /ef help 查看完整指令指引。"


def _encyclopedia_catalog_scope(scope: str) -> str:
    """把 `item` / `item_catalog` 这类 scope 归到图鉴范围词，非图鉴范围返回空串。

    档案条目没有目录卡（`/ef 档案` 是版本统计），所以不在这里给目录提示。
    """
    base = str(scope or "").removesuffix("_catalog")
    if base == "archive_entry" or base not in ENCYCLOPEDIA_SCOPE_WORDS:
        return ""
    return base


def format_subcommand_guidance(query: str) -> str:
    cleaned = str(query or "").strip().casefold()
    hit = SUBCOMMAND_GUIDANCE.get(cleaned)
    if not hit:
        return ""
    parent_name, cmd_str, desc = hit
    display_alias = str(query).strip()
    return f"「{display_alias}」是「/ef {parent_name}」的子指令，正确写法：{cmd_str} —— {desc}。"


def format_not_found(scope: str, query: str, *, action: str = "query") -> str:
    label = SCOPE_LABELS.get(scope, "内容")
    sub_guide = format_subcommand_guidance(query)
    if sub_guide:
        return f"未能检索到{label}：{query}。\n{sub_guide}"
    if scope in {"stage", "stage_catalog"}:
        return f"未能检索到{label}：{query}。\n可发送 /ef 副本 翻阅关卡资料总览。"
    if scope == "equipment_attribute":
        return (
            f"未找到同时匹配 {query} 条件的装备。\n"
            "建议减少一项属性条件（如：/ef 装备 主力量），或追加 --all 参数查看全部品阶装备。"
        )
    catalog_scope = _encyclopedia_catalog_scope(scope)
    if catalog_scope:
        word = ENCYCLOPEDIA_SCOPE_WORDS[catalog_scope]
        # 用范围词拼目录名：label 对 *_catalog 已经是「物品目录」，再补一次会写成「物品目录目录」。
        return f"未能检索到{label}：{query}。\n可发送 /ef {word} 查阅{word}完整目录。"
    if action == "search":
        words = ["干员", "武器", "装备"]
        words.extend(ENCYCLOPEDIA_SCOPE_WORDS[s] for s in ENCYCLOPEDIA_SCOPES)
        return f"未能检索到{label}：{query}。\n可使用的查询入口：" + "、".join(f"/ef {w}" for w in words) + "。"
    return f"未能检索到{label}：{query}。\n可尝试使用 /ef 搜索 {query} 进行全局检索。"


def candidate_options(
    candidates: Sequence[EndfieldCandidate],
    *,
    query: str = "",
    limit: int = 8,
) -> list[EndfieldCandidate]:
    ordered = sorted(candidates, key=lambda candidate: candidate.score, reverse=True)
    normalized_query = _normalize(query)
    if normalized_query:
        literal_matches = [
            candidate
            for candidate in ordered
            if any(
                normalized_query in _normalize(value)
                for value in (candidate.display_name, candidate.key)
            )
        ]
        if literal_matches:
            ordered = literal_matches
        else:
            accurate_matches = [
                candidate
                for candidate in ordered
                if score_entity_candidate(
                    candidate.kind,
                    query,
                    candidate.display_name,
                ) >= CANDIDATE_SCORE_THRESHOLD
            ]
            ordered = accurate_matches
    return ordered[:limit]


def parse_candidate_selection(value: str, option_count: int) -> int | None:
    text = str(value or "").strip()
    if not text.isdecimal():
        return None
    index = int(text) - 1
    return index if 0 <= index < option_count else None


def format_candidates(
    candidates: Sequence[EndfieldCandidate],
    *,
    title: str = "存在多个匹配结果",
    interactive: bool = False,
    scope: str = "all",
    query: str = "",
) -> str:
    if not candidates:
        sub_guide = format_subcommand_guidance(query)
        lines = [f"{title}：{query}。" if query else f"{title}。"]
        if sub_guide:
            lines.append(sub_guide)
        if scope != "all" and scope in SCOPE_LABELS:
            label = SCOPE_LABELS[scope]
            catalog_scope = _encyclopedia_catalog_scope(scope)
            if catalog_scope:
                word = ENCYCLOPEDIA_SCOPE_WORDS[catalog_scope]
                lines.append(f"可发送 /ef {word} 查阅{word}完整目录。")
            elif scope in {"stage", "stage_catalog"}:
                lines.append("可发送 /ef 副本 翻阅关卡资料总览。")
            else:
                lines.append(f"可发送 /ef {label} 查阅相关条目。")
        else:
            words = ["干员", "武器", "装备"]
            words.extend(ENCYCLOPEDIA_SCOPE_WORDS[s] for s in ENCYCLOPEDIA_SCOPES)
            lines.append("可使用的查询入口：" + "、".join(f"/ef {w}" for w in words) + "。")
        return "\n".join(lines)
    options = candidate_options(candidates)
    lines = [f"{title}："]
    for index, item in enumerate(options, 1):
        label = SCOPE_LABELS.get(item.kind, item.kind)
        suffix = f" ({item.key})" if item.key and item.key != item.display_name else ""
        lines.append(f"{index}. [{label}] {item.display_name}{suffix}")
    if interactive:
        lines.append(f"引用本条消息并回复序号 1–{len(options)} 可查看详情，如需放弃请回复“取消”。")
    else:
        words = ["干员", "武器", "装备"]
        words.extend(ENCYCLOPEDIA_SCOPE_WORDS[scope] for scope in ENCYCLOPEDIA_SCOPES)
        lines.append("建议使用精确格式检索：" + "、".join(f"/ef {word} <名称>" for word in words) + "。")
    return "\n".join(lines)


def _parse_optional_scope(parts: list[str]) -> tuple[str, list[str]]:
    if not parts:
        return "all", []
    head = parts[0].lower()
    if head in OPERATOR_ALIASES:
        return "operator", parts[1:]
    if head in WEAPON_ALIASES:
        return "weapon", parts[1:]
    if head in EQUIPMENT_ALIASES:
        return "equipment", parts[1:]
    if head in STAGE_ALIASES:
        return "stage", parts[1:]
    for scope, aliases in ENCYCLOPEDIA_SCOPE_ALIASES.items():
        if head in aliases:
            return scope, parts[1:]
    return "all", parts


def _parse_source_option(parts: list[str]) -> tuple[list[str], str, str]:
    remaining: list[str] = []
    source = ""
    index = 0
    while index < len(parts):
        part = parts[index]
        lowered = part.lower()
        value = ""
        if lowered in {"-s", "--source"}:
            if index + 1 >= len(parts):
                return remaining, source, f"选项 {part} 缺少数据源名称。"
            value = parts[index + 1]
            index += 2
        elif lowered.startswith("--source="):
            value = part.split("=", 1)[1]
            index += 1
        else:
            remaining.append(part)
            index += 1
            continue

        normalized = normalize_source(value)
        if not normalized:
            return remaining, source, f"数据源不支持 {value}，可选范围：fz、akedata、warfarin。"
        if source and source != normalized:
            return remaining, source, "数据源选项仅可指定一项。"
        source = normalized
    return remaining, source, ""


def _parse_rarity_option(parts: list[str]) -> tuple[list[str], str, str]:
    remaining: list[str] = []
    rarity = ""
    aliases = {
        "gold": "gold",
        "金": "gold",
        "金色": "gold",
        "purple": "purple",
        "紫": "purple",
        "紫色": "purple",
        "blue": "blue",
        "蓝": "blue",
        "蓝色": "blue",
        "all": "all",
        "全部": "all",
    }
    index = 0
    while index < len(parts):
        part = parts[index]
        lowered = part.lower()
        value = ""
        if lowered == "--all":
            value = "all"
            index += 1
        elif lowered == "--rarity":
            if index + 1 >= len(parts):
                return remaining, rarity, "选项 --rarity 缺少稀有度名称。"
            value = parts[index + 1]
            index += 2
        elif lowered.startswith("--rarity="):
            value = part.split("=", 1)[1]
            index += 1
        else:
            remaining.append(part)
            index += 1
            continue
        normalized = aliases.get(str(value).strip().lower(), "")
        if not normalized:
            return remaining, rarity, f"装备稀有度不支持 {value}，可选范围：gold、purple、blue、all。"
        if rarity and rarity != normalized:
            return remaining, rarity, "装备稀有度仅可指定一项。"
        rarity = normalized
    return remaining, rarity, ""


def parse_equipment_attribute_filters(query: str) -> tuple[EquipmentAttributeFilter, ...]:
    """Read a query as 主/副属性 filters, e.g. “主力量 副敏捷”.

    Returns an empty tuple when any token is not an attribute term, so the
    caller can fall back to the normal name lookup.
    """
    tokens = _equipment_attribute_tokens(query)
    if not tokens:
        return ()
    filters: list[EquipmentAttributeFilter] = []
    for token in tokens:
        parsed = _parse_equipment_attribute_token(token)
        if parsed is None:
            return ()
        if parsed not in filters:
            filters.append(parsed)
    return tuple(filters)


def format_equipment_attribute_filters(filters: Sequence[EquipmentAttributeFilter]) -> str:
    return " · ".join(
        f"{EQUIPMENT_ATTRIBUTE_ROLE_LABELS.get(item.role, '')}{item.attribute}" for item in filters
    )


def _equipment_attribute_tokens(query: str) -> list[str]:
    parts = [
        piece
        for part in _split(query)
        for piece in _EQUIPMENT_ATTRIBUTE_SEPARATORS.split(part)
        if piece
    ]
    tokens: list[str] = []
    pending_role = ""
    for part in parts:
        if part.lower() in EQUIPMENT_ATTRIBUTE_ROLES:
            if pending_role:
                return []
            pending_role = part
            continue
        tokens.append(f"{pending_role}{part}")
        pending_role = ""
    return [] if pending_role else tokens


def _parse_equipment_attribute_token(token: str) -> EquipmentAttributeFilter | None:
    text = str(token or "").strip()
    role = "any"
    for prefix, value in EQUIPMENT_ATTRIBUTE_ROLES.items():
        if len(text) > len(prefix) and text.lower().startswith(prefix):
            role = value
            text = text[len(prefix):]
            break
    text = _EQUIPMENT_ATTRIBUTE_NOISE.sub("", text).strip()
    attribute = EQUIPMENT_ATTRIBUTE_NAMES.get(text.lower(), "")
    if not attribute and role != "any":
        attribute = EQUIPMENT_ATTRIBUTE_SHORT_NAMES.get(text, "")
    return EquipmentAttributeFilter(attribute, role) if attribute else None


def parse_loadout_spec(query: str, default_enhance: int = 3) -> tuple[ParsedLoadoutSpec | None, str]:
    del default_enhance
    items: list[LoadoutSlotSpec] = []
    for raw_token in _split(query):
        if raw_token.lower() in {"无", "none", "-"}:
            continue
        forge_syntax = re.fullmatch(r"(.*?)(?:词条)?([1-9]\d*)锻造(\d+)", raw_token)
        if forge_syntax and not 0 <= int(forge_syntax.group(3)) <= 3:
            return None, f"词条锻造等级需介于 0 至 3 之间：{raw_token}。"
        token, inline_forge = _split_inline_forge(raw_token)
        if token:
            items.append(LoadoutSlotSpec(token))
        if inline_forge is not None:
            if not items:
                return None, "设定词条锻造前需先指定装备名称。"
            item = items[-1]
            forge_levels = dict(item.forge_levels)
            forge_levels[inline_forge[0]] = inline_forge[1]
            items[-1] = LoadoutSlotSpec(item.name, tuple(sorted(forge_levels.items())))
    if not items:
        return None, "配装参数中至少需包含一名干员。"
    return ParsedLoadoutSpec(tuple(items)), ""


def _split_inline_forge(token: str) -> tuple[str, tuple[int, int] | None]:
    match = re.fullmatch(r"(.*?)(?:词条)?([1-9]\d*)锻造([0-3])", token)
    if not match:
        return token, None
    return match.group(1).strip(), (int(match.group(2)), int(match.group(3)))


def _parse_loadout_options(
    parts: list[str],
) -> tuple[list[str], tuple[int, int, int, int, int], tuple[tuple[int, int], ...], str]:
    definitions = {
        "--char-level": (0, 1, 90, "干员等级"),
        "--char-potential": (1, 0, 5, "角色潜能"),
        "--operator-potential": (1, 0, 5, "角色潜能"),
        "--weapon-level": (2, 1, 90, "武器等级"),
        "--weapon-potential": (3, 0, 5, "武器潜能"),
        "--enhance": (4, 0, 3, "装备强化档位"),
    }
    values = [90, 5, 90, 5, 3]
    weapon_skill_levels: dict[int, int] = {}
    remaining: list[str] = []
    index = 0
    while index < len(parts):
        part = parts[index]
        if re.fullmatch(r"潜能\d+", part):
            return remaining, tuple(values), tuple(sorted(weapon_skill_levels.items())), "潜能类型不明确，请明确指定角色潜能N或武器潜能N。"
        if part.lower() == "--potential" or part.lower().startswith("--potential="):
            return remaining, tuple(values), tuple(sorted(weapon_skill_levels.items())), "设定武器潜能请使用 --weapon-potential 选项。"
        skill_match = re.fullmatch(r"武器技能([1-9]\d*)等级([1-9]\d*)", part)
        if skill_match:
            skill_index = int(skill_match.group(1))
            skill_level = int(skill_match.group(2))
            if skill_level > 9:
                return remaining, tuple(values), tuple(sorted(weapon_skill_levels.items())), "武器技能等级需介于 1 至 9 之间。"
            weapon_skill_levels[skill_index] = skill_level
            index += 1
            continue
        compact_match = re.fullmatch(r"(干员等级|角色等级|干员潜能|角色潜能|武器等级|武器潜能|默认锻造|装备锻造)(\d+)", part)
        if compact_match:
            compact_definitions = {
                "干员等级": (0, 1, 90, "干员等级"),
                "角色等级": (0, 1, 90, "干员等级"),
                "干员潜能": (1, 0, 5, "角色潜能"),
                "角色潜能": (1, 0, 5, "角色潜能"),
                "武器等级": (2, 1, 90, "武器等级"),
                "武器潜能": (3, 0, 5, "武器潜能"),
                "默认锻造": (4, 0, 3, "装备强化档位"),
                "装备锻造": (4, 0, 3, "装备强化档位"),
            }
            target, minimum, maximum, label = compact_definitions[compact_match.group(1)]
            value = int(compact_match.group(2))
            if not minimum <= value <= maximum:
                return remaining, tuple(values), tuple(sorted(weapon_skill_levels.items())), f"{label}需介于 {minimum} 至 {maximum} 之间。"
            values[target] = value
            index += 1
            continue
        option = part.split("=", 1)[0].lower()
        definition = definitions.get(option)
        if definition is None:
            remaining.append(part)
            index += 1
            continue
        if "=" in part:
            raw_value = part.split("=", 1)[1]
            index += 1
        elif index + 1 < len(parts):
            raw_value = parts[index + 1]
            index += 2
        else:
            return remaining, tuple(values), tuple(sorted(weapon_skill_levels.items())), f"选项 {part} 缺少数值参数。"
        target, minimum, maximum, label = definition
        try:
            value = int(raw_value)
        except ValueError:
            return remaining, tuple(values), tuple(sorted(weapon_skill_levels.items())), f"{label}需为整数。"
        if not minimum <= value <= maximum:
            return remaining, tuple(values), tuple(sorted(weapon_skill_levels.items())), f"{label}需介于 {minimum} 至 {maximum} 之间。"
        values[target] = value
    return remaining, tuple(values), tuple(sorted(weapon_skill_levels.items())), ""


def _split(text: str) -> list[str]:
    return [part for part in str(text or "").split() if part]


@lru_cache(maxsize=4096)
def _cached_normalize(text: str) -> str:
    return normalize_alias_text(text)


def _normalize(text: str) -> str:
    text = str(text or "")
    return _cached_normalize(text) if len(text) <= 256 else normalize_alias_text(text)


def _search_keys(text: str) -> tuple[str, str]:
    text = str(text or "")
    # Do not retain arbitrarily large user messages in the process-wide cache.
    return _cached_search_keys(text) if len(text) <= 256 else _build_search_keys(text)


@lru_cache(maxsize=4096)
def _cached_search_keys(text: str) -> tuple[str, str]:
    return _build_search_keys(text)


def _build_search_keys(text: str) -> tuple[str, str]:
    normalized = _normalize(text)
    if not normalized:
        return "", ""
    raw_full, raw_initials = pinyin_full_and_initials(str(text or ""))
    return _normalize(raw_full), _normalize(raw_initials)


def _pinyin_syllables(text: str) -> tuple[str, ...]:
    text = str(text or "")
    return _cached_pinyin_syllables(text) if len(text) <= 256 else _build_pinyin_syllables(text)


@lru_cache(maxsize=4096)
def _cached_pinyin_syllables(text: str) -> tuple[str, ...]:
    return _build_pinyin_syllables(text)


def _build_pinyin_syllables(text: str) -> tuple[str, ...]:
    return tuple(
        normalized
        for part in lazy_pinyin_normal(str(text or ""))
        if (normalized := _normalize(part))
    )


def _ascii_name_gap_too_large(query: str, value: str) -> bool:
    words = tuple(part.casefold() for part in re.findall(r"[a-z0-9]+", str(value), flags=re.I))
    normalized_value = "".join(words)
    if not query or not normalized_value:
        return False
    if query == normalized_value or normalized_value.startswith(query):
        return False
    if any(word.startswith(query) or (len(query) >= 3 and query in word) for word in words):
        return False
    if len(query) >= 2 and len(words) >= 2 and query == "".join(word[0] for word in words):
        return False
    return SequenceMatcher(None, query, normalized_value).ratio() < 0.66


def _score_pinyin_syllable_pair(query: tuple[str, ...], value: tuple[str, ...]) -> int:
    if len(query) < 2 or len(query) > len(value):
        return 0
    if query == value:
        return 100
    for index in range(len(value) - len(query) + 1):
        if value[index : index + len(query)] == query:
            return 92 if index == 0 else 82
    return 0


def _score_ascii_pinyin_pair(query: str, value: tuple[str, ...]) -> int:
    if len(query) < 2 or not value:
        return 0
    joined_value = "".join(value)
    if query == joined_value:
        return 100
    start = joined_value.find(query)
    if start < 0:
        return 0
    boundaries = {0}
    offset = 0
    for syllable in value:
        offset += len(syllable)
        boundaries.add(offset)
    qlen = len(query)
    while start >= 0:
        if start in boundaries and (start + qlen) in boundaries:
            return 92 if start == 0 else 82
        start = joined_value.find(query, start + 1)
    return 0


def _score_normalized_pair(query: str, value: str) -> int:
    if not query or not value:
        return 0
    if value == query:
        return 100
    if (len(query) == 1 and not query.isascii()) or (len(value) == 1 and not value.isascii()):
        return 0
    if (
        len(query) == len(value) == 3
        and not query.isascii()
        and not value.isascii()
        and query[1:] == value[1:]
    ):
        return 0
    if value.startswith(query):
        return 92
    if query in value and (not query.isascii() or len(query) >= 3):
        return 82
    if value in query:
        return 72

    lq = len(query)
    lv = len(value)
    if lq == lv and 3 <= lq <= 4:
        if sum(left != right for left, right in zip(query, value)) == 1:
            return 82

    # Exact upper bound on SequenceMatcher.ratio() = 2 * matches / (lq + lv):
    # if even all characters of query that exist in value cannot reach 0.66, skip SequenceMatcher.
    total_len = lq + lv
    if (2 * (lq if lq < lv else lv)) < 0.66 * total_len:
        return 0
    shared_upper = 0
    for ch in query:
        if ch in value:
            shared_upper += 1
    if (2 * shared_upper) < 0.66 * total_len:
        return 0

    ratio = SequenceMatcher(None, query, value).ratio()
    if ratio >= 0.86:
        return 78
    if ratio >= 0.76:
        return 72
    if ratio >= 0.66:
        return 65
    return 0


def usage_subcommand_labels() -> dict[str, str]:
    """一级子命令（含别名）→ 指令统计里显示的名字。只收这些词，用户的其他参数不进统计。"""
    groups = (
        ("持有率", OWNERSHIP_ALIASES), ("使用率", USAGE_ALIASES), ("影拓", MONUMENT_ALIASES),
        ("回响", WAR_ECHO_ALIASES), ("抽卡", GACHA_ALIASES), ("抽卡记录", GACHA_HISTORY_ALIASES - {"history"}),
        ("抽卡同步", GACHA_SYNC_ALIASES), ("抽卡导入", GACHA_IMPORT_ALIASES),
        ("抽卡导出", GACHA_EXPORT_ALIASES), ("签到", ATTENDANCE_ALIASES), ("自动签到", AUTO_ATTENDANCE_ALIASES),
        ("日常", DASHBOARD_ALIASES), ("探索", EXPLORATION_ALIASES), ("奖章", MEDAL_ALIASES),
        ("档案", ARCHIVE_ALIASES), ("练度", BUILD_ALIASES), ("养成统计", INVESTMENT_ALIASES), ("资源流水", CURRENCY_LOG_ALIASES),
        ("基建", ACCOUNT_BASE_ALIASES), ("绑定", BIND_ALIASES), ("账号", ACCOUNT_ALIASES),
        ("主账号", PRIMARY_ALIASES), ("解绑", UNBIND_ALIASES), ("干员", OPERATOR_ALIASES),
        ("武器", WEAPON_ALIASES), ("装备", EQUIPMENT_ALIASES), ("关卡", STAGE_ALIASES),
        ("物品", ENCYCLOPEDIA_SCOPE_ALIASES["item"]), ("道具", ENCYCLOPEDIA_SCOPE_ALIASES["prop"]),
        ("敌人", ENCYCLOPEDIA_SCOPE_ALIASES["enemy"]), ("词条", ENCYCLOPEDIA_SCOPE_ALIASES["term"]),
        ("配装", LOADOUT_ALIASES), ("速算", QUICK_CALC_ALIASES), ("搜索", SEARCH_ALIASES),
        ("版本资源", RESOURCE_ALIASES), ("攒抽", BUDGET_ALIASES),
        ("随机", RANDOM_WIKI_ALIASES), ("版本日历", CALENDAR_ALIASES), ("公告", {"公告", "活动提醒", "announcements"}),
        ("数据源", SOURCE_ALIASES), ("别名", ALIAS_COMMAND_ALIASES), ("帮助", HELP_ALIASES), ("dev", DEV_ALIASES),
    )
    labels: dict[str, str] = {}
    for label, aliases in groups:
        for alias in aliases:
            labels.setdefault(alias, label)
    return labels

