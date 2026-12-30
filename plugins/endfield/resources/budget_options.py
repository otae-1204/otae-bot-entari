"""个人攒抽的参数。未填写的库存与用户明确填写的零余额分开处理。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ..gacha.pools import SPECIAL

TARGETS = {"本期": "当前池", "当前池": "当前池", "下期": "下一池", "下一池": "下一池",
           "本版本": "版本末", "版本末": "版本末"}
TIERS = {"零氪", "小月卡", "大小月卡"}
FLAGS = {"--已清", "--含信用", "--含月签", "--含额外"}
NUMBERS = {"--玉": "diamond", "--源石": "originium", "--特许": "special_ticket",
           "--限时": "limited_ticket", "--垫抽": "pity"}
USAGE = ("用法：/ef 攒抽 [账号] [本期|下期|版本末|YYYY-MM-DD] [零氪|小月卡|大小月卡] "
         "[--已清] [--含额外|--含信用|--含月签] [--玉 N] [--源石 N] [--特许 N] [--限时 N] [--垫抽 N]")


class BudgetError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class BudgetOptions:
    selector: str = ""
    target: str | date = "版本末"
    tier: str = ""
    flags: tuple[str, ...] = ()
    diamond: int | None = None
    originium: int | None = None
    special_ticket: int | None = None
    limited_ticket: int | None = None
    pity: int | None = None

    @property
    def overrides(self) -> dict[str, int]:
        return {key: value for key in NUMBERS.values() if key != "pity" and (value := getattr(self, key)) is not None}


def parse_budget(args: tuple[str, ...]) -> BudgetOptions:
    tokens = iter(args)
    options = {}
    flags = []
    account = []
    for token in tokens:
        if token in FLAGS:
            flags.append(token)
            continue
        if token in NUMBERS:
            value = next(tokens, "")
            if not re.fullmatch(r"[0-9]{1,9}", value):
                raise BudgetError(f"{token} 后请填写 0～999999999 的整数。")
            key, value = NUMBERS[token], int(value)
            if key == "pity" and value >= SPECIAL.small_pity:
                raise BudgetError(f"垫抽数需在 0～{SPECIAL.small_pity - 1} 之间。")
        elif token.startswith("-") or token in {"帮助", "help", "?"}:
            raise BudgetError(USAGE)
        elif token in TARGETS:
            key, value = "target", TARGETS[token]
        elif re.match(r"^[0-9]{4}-", token):
            try:
                key, value = "target", date.fromisoformat(token)
            except ValueError as exc:
                raise BudgetError("请按 YYYY-MM-DD 填写有效日期。") from exc
        elif token in TIERS:
            key, value = "tier", token
        else:
            account.append(token)
            continue
        if key in options:
            raise BudgetError("同一参数只能指定一次。\n" + USAGE)
        options[key] = value
    selector = " ".join(account)
    if selector.casefold() in {"全部", "all"}:
        raise BudgetError("每次只能估算一个账号，请指定编号、昵称或 UID 后四位。")
    return BudgetOptions(selector=selector, flags=tuple(flags), **options)
