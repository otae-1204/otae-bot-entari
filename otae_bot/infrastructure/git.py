"""读取当前检出目录的 Git 信息。"""

from __future__ import annotations

import shutil
import subprocess

from loguru import logger

from otae_bot.config.root import PROJECT_ROOT


def read_git(*args: str, timeout: int = 3, warning: str = "") -> str:
    """仅查询本地仓库。复制部署没有 .git 时，避免读到上级仓库。"""
    # Windows 上 GitHub Desktop 提供的是 git.CMD，CreateProcess 无法直接按 git 启动。
    try:
        if not (PROJECT_ROOT / ".git").exists():
            raise FileNotFoundError("项目目录中没有 .git")
        executable = shutil.which("git")
        if not executable:
            raise FileNotFoundError("找不到 Git 可执行文件")
        return subprocess.run(
            [executable, *args],
            cwd=PROJECT_ROOT,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as error:
        if warning:
            reason = error.stderr.strip() if isinstance(error, subprocess.CalledProcessError) and error.stderr else error
            logger.warning("{}: {}", warning, reason)
        return ""
