"""Build the Afterglow Frame Python SDK into vendor/wheels and pin it.

The SDK is not on PyPI. This builds a wheel from an Afterglow-Frame checkout, with the
upstream commit as a local version (``0.1.0+g57c58a5``) so that every upstream change gets
a new version and pip never keeps a stale install, copies it to ``vendor/wheels/``, removes
older afterglow wheels there and rewrites the pins in ``requirements.txt`` and
``pyproject.toml``. ``scripts/setup.ps1`` then installs it like any other requirement.

Usage::

    python scripts/sync_afterglow_sdk.py [--upstream ../Afterglow-Frame] [--allow-dirty]

Needs ``uv`` on PATH (``uv build``).

The render-server that deployments run must come from the same upstream commit: after this,
build and pin the prebuilt bundle with ``python scripts/render-server/build_bundle.py`` (it
reads the commit from the wheel's version and refuses any other), upload the zip as the release
asset named in ``scripts/render-server/bundle.json``, and commit the wheel and the pin together.
See docs/operations/render_server.md.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WHEEL_DIR = ROOT / "vendor" / "wheels"
REQUIREMENTS = ROOT / "requirements.txt"
PYPROJECT = ROOT / "pyproject.toml"
SDK_SUBDIR = Path("sdks") / "python"
PACKAGE = "afterglow-frame"
WHEEL_PREFIX = "afterglow_frame-"


def _git(upstream: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(upstream), *args], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def _base_version(pyproject_text: str) -> str:
    match = re.search(r'^version\s*=\s*"([^"+]+)', pyproject_text, re.MULTILINE)
    if match is None:
        raise SystemExit("[sync] no version in the SDK's pyproject.toml")
    return match.group(1)


def build_wheel(upstream: Path, *, allow_dirty: bool) -> Path:
    sdk = upstream / SDK_SUBDIR
    if not (sdk / "pyproject.toml").is_file():
        raise SystemExit(f"[sync] {sdk} is not the Afterglow Frame Python SDK")
    if _git(upstream, "status", "--porcelain", "--", str(SDK_SUBDIR)) and not allow_dirty:
        raise SystemExit(f"[sync] {sdk} has uncommitted changes; commit them or pass --allow-dirty")
    commit = _git(upstream, "rev-parse", "--short=7", "HEAD")
    pyproject_text = (sdk / "pyproject.toml").read_text(encoding="utf-8")
    version = f"{_base_version(pyproject_text)}+g{commit}"

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "sdk"
        shutil.copytree(sdk, work, ignore=shutil.ignore_patterns("dist", "tests", "__pycache__", ".venv"))
        (work / "pyproject.toml").write_text(
            re.sub(r'^version\s*=\s*"[^"]*"', f'version = "{version}"', pyproject_text, count=1, flags=re.MULTILINE),
            encoding="utf-8",
        )
        out = Path(tmp) / "dist"
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out), str(work)], check=True)
        wheels = list(out.glob(f"{WHEEL_PREFIX}*.whl"))
        if len(wheels) != 1:
            raise SystemExit(f"[sync] expected one wheel, got {wheels}")
        WHEEL_DIR.mkdir(parents=True, exist_ok=True)
        for old in WHEEL_DIR.glob(f"{WHEEL_PREFIX}*.whl"):
            old.unlink()
        target = WHEEL_DIR / wheels[0].name
        shutil.copy2(wheels[0], target)
    return target


def pin(version: str) -> None:
    requirements = REQUIREMENTS.read_text(encoding="utf-8")
    pinned = re.sub(rf"^{PACKAGE}==\S+$", f"{PACKAGE}=={version}", requirements, flags=re.MULTILINE)
    if pinned == requirements and f"{PACKAGE}=={version}" not in requirements:
        raise SystemExit(f"[sync] requirements.txt has no '{PACKAGE}==' line to update")
    REQUIREMENTS.write_text(pinned, encoding="utf-8")

    pyproject = PYPROJECT.read_text(encoding="utf-8")
    updated = re.sub(
        rf'^{PACKAGE} = \{{path = "vendor/wheels/[^"]+"\}}$',
        f'{PACKAGE} = {{path = "vendor/wheels/{WHEEL_PREFIX}{version}-py3-none-any.whl"}}',
        pyproject,
        flags=re.MULTILINE,
    )
    if updated == pyproject and f"{WHEEL_PREFIX}{version}-" not in pyproject:
        raise SystemExit(f"[sync] pyproject.toml has no '{PACKAGE} = {{path = ...}}' line to update")
    PYPROJECT.write_text(updated, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--upstream", type=Path, default=ROOT.parent / "Afterglow-Frame", help="Afterglow-Frame checkout")
    parser.add_argument("--allow-dirty", action="store_true", help="build even if sdks/python has uncommitted changes")
    args = parser.parse_args(argv)

    wheel = build_wheel(args.upstream.resolve(), allow_dirty=args.allow_dirty)
    version = wheel.name.removeprefix(WHEEL_PREFIX).split("-", 1)[0]
    pin(version)
    print(f"[sync] {wheel.relative_to(ROOT)} pinned as {PACKAGE}=={version}")
    print("[sync] install it: .venv/bin/python -m pip install -r requirements.txt")
    print("[sync] then build the matching render-server bundle: python scripts/render-server/build_bundle.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
