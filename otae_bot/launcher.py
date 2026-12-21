"""Process entry: load entari.yml first, then import and run the application.

The configuration must be in place before ``otae_bot.application`` is imported:
plugins and some shared modules read their settings at import time.
"""

from __future__ import annotations

import sys

from otae_bot.config.settings import CONFIG_FILE, ConfigFileMissing, load_config


def accept_console_ctrl_c() -> None:
    """Windows: take Ctrl+C even if the parent started us with it ignored.

    The "ignore Ctrl+C" flag is inherited (SSH sessions, some launchers set it); with it the bot
    never sees the Ctrl+C that scripts/stop.bat sends for a graceful stop, and only the forced
    kill after the grace period ends it, skipping the Cleanup hooks.
    """
    if sys.platform != "win32":
        return
    import ctypes

    ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(None, False)


def install_fast_event_loop() -> None:
    """Use uvloop on POSIX when installed for lower event-loop overhead."""
    if sys.platform == "win32":
        return
    try:
        import uvloop
    except ImportError:
        return
    uvloop.install()


def run() -> int:
    accept_console_ctrl_c()
    install_fast_event_loop()
    try:
        load_config()
    except ConfigFileMissing:
        print(f"[ERROR] {CONFIG_FILE} not found in the working directory.")
        print("[ERROR] Copy entari.example.yml to entari.yml and edit it, or convert an old")
        print("[ERROR] deployment with: python scripts/convert_config.py --apply")
        return 2
    from otae_bot.application import main

    return main()
