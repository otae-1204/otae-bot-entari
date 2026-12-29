"""读取当前检出目录的 Git 信息。"""

from __future__ import annotations

import shutil
import subprocess

from otae_bot.config.root import PROJECT_ROOT


def read_git(*args: str) -> str:
    """仅查询本地仓库。复制部署没有 .git 时，避免读到上级仓库。"""
    # Windows 上 GitHub Desktop 提供的是 git.CMD，CreateProcess 无法直接按 git 启动。
    executable = shutil.which("git")
    if not executable or not (PROJECT_ROOT / ".git").exists():
        return ""
    try:
        return subprocess.run(
            [executable, *args],
            cwd=PROJECT_ROOT,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
