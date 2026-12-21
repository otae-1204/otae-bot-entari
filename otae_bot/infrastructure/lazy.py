"""Lightweight PEP 562 lazy module attribute loader for plugin startup speed."""

from __future__ import annotations

import importlib
from typing import Any, Callable


def make_lazy_loader(
    module_globals: dict[str, Any],
    package: str | None,
    mapping: dict[str, tuple[str, str]],
) -> tuple[Callable[[str], Any], Callable[..., None]]:
    """Return ``(__getattr__, _ensure)`` bound to ``module_globals``.

    - External callers and ``unittest.mock.patch.object`` trigger ``__getattr__``,
      which resolves and caches the real attribute in ``module_globals``.
    - Internal functions call ``_ensure(*names)``, which skips any name already
      present in ``module_globals`` so mock patches are never overwritten.
    """
    mod_name = module_globals.get("__name__", "<module>")

    def __getattr__(name: str) -> Any:
        target = mapping.get(name)
        if target is None:
            raise AttributeError(f"module {mod_name!r} has no attribute {name!r}")
        mod_path, attr = target
        mod = importlib.import_module(mod_path, package)
        value = getattr(mod, attr) if attr else mod
        module_globals[name] = value
        return value

    def _ensure(*names: str) -> None:
        for name in names:
            if name not in module_globals:
                module_globals[name] = __getattr__(name)

    return __getattr__, _ensure
