"""Business participants in account linking. All callbacks run in a worker thread."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from threading import RLock
from types import ModuleType

from arclet.entari.event.plugin import PluginUnloaded


@dataclass(frozen=True)
class IdentityParticipant:
    name: str
    label: str
    module: ModuleType
    summarize: Callable[[str], str]
    merge: Callable[[str, str], None]


class IdentityRegistry:
    def __init__(self):
        self._items: dict[str, IdentityParticipant] = {}
        self._lock = RLock()

    def register(self, participant: IdentityParticipant) -> None:
        with self._lock:
            self._items[participant.name] = participant

    def participants(self) -> tuple[IdentityParticipant, ...]:
        with self._lock:
            return tuple(self._items.values())

    def unregister_owner(self, owner: str) -> None:
        with self._lock:
            for name, item in tuple(self._items.items()):
                module_name = item.module.__name__
                if module_name == owner or module_name.startswith(owner + "."):
                    if sys.modules.get(module_name) is not item.module:
                        del self._items[name]


registry = IdentityRegistry()


async def on_identity_plugin_unloaded(event: PluginUnloaded) -> None:
    registry.unregister_owner(event.plugin_id)
