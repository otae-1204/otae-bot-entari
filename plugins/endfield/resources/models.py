"""版本区间左闭右开，所有日期均按北京时间。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

Table = dict[str, Any]
Tables = dict[str, Table]


@dataclass(frozen=True, slots=True)
class Period:
    name: str
    start: date
    end: date
    start_at: int = 0
    end_at: int = 0


@dataclass(frozen=True, slots=True)
class Mail:
    label: str
    diamond: int
    issued: date


@dataclass(frozen=True, slots=True)
class Release:
    version: str
    name: str
    start: date
    end: date
    pools: tuple[Period, ...]
    mail: tuple[Mail, ...]
    events: tuple[Period, ...]
    estimated_end: bool = False

    @property
    def days(self) -> int:
        return (self.end - self.start).days

    def event(self, keyword: str) -> Period:
        return next(
            (event for event in self.events if keyword in event.name),
            Period("", self.start, self.end),
        )


def dates(start: date, end: date):
    for day in range((end - start).days):
        yield start + timedelta(days=day)
