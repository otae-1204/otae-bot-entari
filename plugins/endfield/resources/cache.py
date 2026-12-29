"""只发布完整的版本快照，更新失败时仍能读取上次结果。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from loguru import logger
from pydantic import TypeAdapter

from otae_bot.infrastructure.storage.json_store import JsonStore

from ..rendering.resource_models import PermanentResources, ResourceHistory
from .budget_rules import BudgetRules

SNAPSHOT_PATH = Path("data/endfield/resource_snapshot.json")


@dataclass(frozen=True, slots=True)
class Snapshot:
    revision: str
    checked_at: float
    history: ResourceHistory
    robot_counts: dict[str, int]
    budget: BudgetRules | None = None
    permanent_details: PermanentResources | None = None


SCHEMA = TypeAdapter(Snapshot)


def load_snapshot(path: Path) -> Snapshot | None:
    if not path.is_file():
        return None
    try:
        snapshot = SCHEMA.validate_python(JsonStore(path).get("snapshot"))
        if snapshot.history.versions:
            return snapshot
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        logger.warning("[endfield] 资源快照读取失败，将重新计算：{}", type(exc).__name__)
    return None


def save_snapshot(path: Path, snapshot: Snapshot) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        new = Path(directory) / path.name
        JsonStore(new).set("snapshot", SCHEMA.dump_python(snapshot, mode="json"))
        new.replace(path)
