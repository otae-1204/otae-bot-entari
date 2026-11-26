"""Send Ctrl+C to the console of a Windows process: a graceful stop for the bot.

``Stop-Process -Force`` kills the bot without running its Cleanup hooks (closing clients, flushing
the disk cache's write queue). Windows has no SIGTERM; a console program stops cleanly on Ctrl+C,
which this delivers: detach from our own console, attach to the target's, raise CTRL_C_EVENT for
every process on that console (bot.py, and watchfiles when it was started by start-reload.bat),
ignoring it ourselves.

    python scripts/ops/send_ctrl_c.py <pid>

Exit code 0 when the event was raised, 1 when the process has no console to attach to (then the
caller falls back to Stop-Process). It does not wait: the caller watches the processes exit.
"""

from __future__ import annotations

import sys


def send_ctrl_c(pid: int) -> bool:
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.FreeConsole()
    if not kernel32.AttachConsole(pid):
        return False
    try:
        # Ignore Ctrl+C in this process, which now shares the target's console.
        kernel32.SetConsoleCtrlHandler(None, True)
        return bool(kernel32.GenerateConsoleCtrlEvent(0, 0))  # CTRL_C_EVENT to the whole console
    finally:
        kernel32.FreeConsole()


def main(argv: list[str]) -> int:
    if sys.platform != "win32":
        print("[ERROR] Windows only", file=sys.stderr)
        return 2
    if len(argv) != 1 or not argv[0].isdigit():
        print("usage: send_ctrl_c.py <pid>", file=sys.stderr)
        return 2
    return 0 if send_ctrl_c(int(argv[0])) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
