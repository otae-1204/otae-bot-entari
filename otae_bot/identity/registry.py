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
        self._items: dict[str, tuple[str, IdentityParticipant]] = {}
        self._lock = RLock()

    def register(self, participant: IdentityParticipant) -> None:
        with self._lock:
            # Entari may release the module behind its weak proxy before PluginUnloaded.
            self._items[participant.name] = (participant.module.__name__, participant)

    def participants(self) -> tuple[IdentityParticipant, ...]:
        with self._lock:
            return tuple(item for _, item in self._items.values())

    def unregister_owner(self, owner: str) -> None:
        with self._lock:
            for name, (module_name, item) in tuple(self._items.items()):
                if module_name == owner or module_name.startswith(owner + "."):
                    if sys.modules.get(module_name) is not item.module:
                        del self._items[name]


registry = IdentityRegistry()


async def on_identity_plugin_unloaded(event: PluginUnloaded) -> None:
    registry.unregister_owner(event.plugin_id)
