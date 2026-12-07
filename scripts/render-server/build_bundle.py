"""Build the prebuilt Afterglow render-server bundle and pin it in bundle.json.

The render-server source (Afterglow-Frame) is private, so deployments run a prebuilt,
self-contained package instead: ``dist/`` plus a flat ``node_modules`` (no symlinks, workspace
packages copied in) holding the native takumi / resvg binaries for Windows x64, Linux x64 and
Linux arm64. It needs only Node >= 24.4.1. ``fetch_render_server.py`` downloads and unpacks it.

Dev-machine tool. Steps: a temporary ``git worktree`` of Afterglow-Frame at the commit of the
SDK wheel in ``vendor/wheels`` (the wheel and the bundle must come from the same upstream
commit), ``pnpm install`` with ``supportedArchitectures`` for all target platforms, build
``@afterglow/render-server`` and its workspace dependencies, ``pnpm deploy --prod`` with the
hoisted linker, then zip as ``afterglow-render-server-<commit7>.zip`` (one top-level folder of
the same name) with a ``.sha256`` next to it, and rewrite ``bundle.json``.

Usage::

    python scripts/render-server/build_bundle.py [--upstream ../Afterglow-Frame] [--commit <sha>]
        [--out-dir output/render-server-bundle] [--no-pin] [--keep-temp]

Needs git, Node >= 24.4.1 and pnpm on PATH. Upload the zip as the release asset named in
``bundle.json`` (tag ``render-server-<commit7>``) before pushing the new pin.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
WHEEL_DIR = ROOT / "vendor" / "wheels"
PIN = HERE / "bundle.json"
PACKAGE = "@afterglow/render-server"
REPOSITORY = "otae-1204/otae-bot-entari"
MIN_NODE = "24.4.1"
# Native packages every target platform must have. The bundle is refused if one is missing.
REQUIRED_NATIVE = {
    "win32-x64": ("@takumi-rs/core-win32-x64-msvc", "@resvg/resvg-js-win32-x64-msvc"),
    "linux-x64": ("@takumi-rs/core-linux-x64-gnu", "@resvg/resvg-js-linux-x64-gnu"),
    "linux-arm64": ("@takumi-rs/core-linux-arm64-gnu", "@resvg/resvg-js-linux-arm64-gnu"),
}
# pnpm installs the cross product of these; win32-arm64 comes along and is pruned below.
SUPPORTED_ARCHITECTURES = """
supportedArchitectures:
  os: [current, linux, win32]
  cpu: [current, x64, arm64]
  libc: [current, glibc]
"""
PRUNE_PREFIXES = ("core-win32-arm64", "resvg-js-win32-arm64", "core-linux-x64-musl", "core-linux-arm64-musl",
                  "resvg-js-linux-x64-musl", "resvg-js-linux-arm64-musl")


def log(text: str) -> None:
    print(f"[bundle] {text}", flush=True)


def run(*args: str, cwd: Path | None = None) -> None:
    log("$ " + " ".join(args))
    subprocess.run(list(args), cwd=cwd, check=True)


def git(upstream: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(upstream), *args], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def wheel_commit() -> str:
    wheels = sorted(WHEEL_DIR.glob("afterglow_frame-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"[bundle] expected one afterglow_frame wheel in {WHEEL_DIR}, found {len(wheels)}")
    match = re.search(r"\+g([0-9a-f]{7,40})-", wheels[0].name)
    if match is None:
        raise SystemExit(f"[bundle] {wheels[0].name} has no +g<commit> local version")
    return match.group(1)


def resolve_commit(upstream: Path, requested: str | None) -> str:
    pinned = wheel_commit()
    wanted = requested or pinned
    try:
        full = git(upstream, "rev-parse", "--verify", f"{wanted}^{{commit}}")
    except subprocess.CalledProcessError:
        raise SystemExit(f"[bundle] commit {wanted} is not in {upstream}; fetch it first") from None
    if not full.startswith(pinned):
        raise SystemExit(
            f"[bundle] {wanted} ({full[:7]}) is not the SDK wheel's commit {pinned}; the wheel and the "
            "bundle must come from the same upstream commit. Run scripts/sync_afterglow_sdk.py first."
        )
    return full


def check_tools() -> tuple[str, str]:
    node = shutil.which("node")
    pnpm = shutil.which("pnpm")
    if not node or not pnpm:
        raise SystemExit("[bundle] need node and pnpm on PATH")
    version = subprocess.run([node, "--version"], check=True, capture_output=True, text=True).stdout.strip()
    if tuple(int(x) for x in version.lstrip("v").split(".")) < tuple(int(x) for x in MIN_NODE.split(".")):
        raise SystemExit(f"[bundle] Node {version} is too old; need >= {MIN_NODE}")
    return node, pnpm


def build(upstream: Path, commit: str, work: Path, pnpm: str) -> Path:
    source = work / "source"
    run("git", "-C", str(upstream), "worktree", "add", "--detach", str(source), commit)
    try:
        workspace = source / "pnpm-workspace.yaml"
        workspace.write_text(workspace.read_text(encoding="utf-8") + SUPPORTED_ARCHITECTURES, encoding="utf-8")
        run(pnpm, "install", "--frozen-lockfile", cwd=source)
        run(pnpm, "--filter", f"{PACKAGE}...", "build", cwd=source)
        deployed = work / "deploy"
        # --legacy: copy workspace packages in without inject-workspace-packages; hoisted: a flat
        # node_modules with real directories, so the zip unpacks the same on Windows.
        run(pnpm, "--filter", PACKAGE, "deploy", "--prod", "--legacy", "--config.node-linker=hoisted",
            str(deployed), cwd=source)
        # dist/ is gitignored, so pnpm's file list may skip it; copy the build output explicitly.
        shutil.rmtree(deployed / "dist", ignore_errors=True)
        shutil.copytree(source / "apps" / "render-server" / "dist", deployed / "dist")
        # A legacy deploy resolves versions afresh; finish() checks them against the lockfile.
        shutil.copy2(source / "pnpm-lock.yaml", work / "pnpm-lock.yaml")
        return deployed
    finally:
        # Leave the upstream checkout as it was: drop the temporary worktree, keep the deploy output.
        subprocess.run(["git", "-C", str(upstream), "worktree", "remove", "--force", str(source)], check=False)
        subprocess.run(["git", "-C", str(upstream), "worktree", "prune"], check=False)


def locked_versions(lockfile: Path) -> dict[str, set[str]]:
    versions: dict[str, set[str]] = {}
    for match in re.finditer(r"^  '?(@?[^@\s'(]+)@([^(':\s]+)", lockfile.read_text(encoding="utf-8"), re.MULTILINE):
        versions.setdefault(match.group(1), set()).add(match.group(2))
    return versions


def check_versions(modules: Path, lockfile: Path) -> None:
    locked = locked_versions(lockfile)
    drift = []
    for manifest in modules.rglob("package.json"):
        # Package roots only: node_modules/<name>/ or node_modules/@scope/<name>/, at any depth.
        holder = manifest.parent.parent
        if holder.name.startswith("@"):
            holder = holder.parent
        if holder.name != "node_modules":
            continue
        data = json.loads(manifest.read_text(encoding="utf-8"))
        name, version = data.get("name"), data.get("version")
        if not name or not version or name.startswith("@afterglow/"):
            continue
        if version not in locked.get(name, ()):
            drift.append(f"{name}@{version} (locked: {sorted(locked.get(name, ())) or 'none'})")
    if drift:
        raise SystemExit(f"[bundle] the deploy resolved versions the lockfile does not have: {drift}")


def finish(deployed: Path, commit: str, node: str) -> None:
    modules = deployed / "node_modules"
    check_versions(modules, deployed.parent / "pnpm-lock.yaml")
    # Only what runs: drop sources, tests and pnpm's bookkeeping.
    for name in ("src", "test", "examples", "tsconfig.json"):
        target = deployed / name
        shutil.rmtree(target) if target.is_dir() else target.unlink(missing_ok=True)
    shutil.rmtree(modules / ".pnpm", ignore_errors=True)
    (modules / ".modules.yaml").unlink(missing_ok=True)
    for scope in ("@takumi-rs", "@resvg"):
        for entry in (modules / scope).iterdir() if (modules / scope).is_dir() else ():
            if entry.name.startswith(PRUNE_PREFIXES):
                shutil.rmtree(entry)
    shutil.rmtree(modules / ".bin", ignore_errors=True)
    missing = [name for names in REQUIRED_NATIVE.values() for name in names if not (modules / name).is_dir()]
    if missing:
        raise SystemExit(f"[bundle] native packages missing from the deploy: {missing}")
    links = [p for p in deployed.rglob("*") if p.is_symlink()]
    if links:
        raise SystemExit(f"[bundle] the deploy still has symlinks (first: {links[0]}); it would not unpack on Windows")
    if not (deployed / "dist" / "main.js").is_file():
        raise SystemExit("[bundle] dist/main.js missing from the deploy")
    version = subprocess.run([node, "--version"], check=True, capture_output=True, text=True).stdout.strip()
    (deployed / "BUNDLE.json").write_text(
        json.dumps(
            {
                "package": PACKAGE,
                "commit": commit,
                "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "builtWithNode": version,
                "requiresNode": f">={MIN_NODE}",
                "platforms": sorted(REQUIRED_NATIVE),
                "entry": "dist/main.js",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def make_zip(deployed: Path, archive: Path, top: str) -> str:
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.unlink(missing_ok=True)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(deployed.rglob("*")):
            if path.is_file():
                zf.write(path, f"{top}/{path.relative_to(deployed).as_posix()}")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(archive.name + ".sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return digest


def pin(commit7: str, archive: Path, digest: str) -> None:
    tag = f"render-server-{commit7}"
    PIN.write_text(
        json.dumps(
            {
                "commit": commit7,
                "file": archive.name,
                "sha256": digest,
                "size": archive.stat().st_size,
                "url": f"https://github.com/{REPOSITORY}/releases/download/{tag}/{archive.name}",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--upstream", type=Path, default=ROOT.parent / "Afterglow-Frame", help="Afterglow-Frame checkout")
    parser.add_argument("--commit", help="upstream commit (default and only allowed value: the SDK wheel's commit)")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "output" / "render-server-bundle")
    parser.add_argument("--no-pin", action="store_true", help="do not rewrite scripts/render-server/bundle.json")
    parser.add_argument("--keep-temp", action="store_true", help="keep the temporary build directory")
    args = parser.parse_args(argv)

    upstream = args.upstream.resolve()
    node, pnpm = check_tools()
    commit = resolve_commit(upstream, args.commit)
    commit7 = commit[:7]
    top = f"afterglow-render-server-{commit7}"
    work = Path(tempfile.mkdtemp(prefix="afterglow-bundle-"))
    try:
        deployed = build(upstream, commit, work, pnpm)
        finish(deployed, commit, node)
        archive = args.out_dir.resolve() / f"{top}.zip"
        digest = make_zip(deployed, archive, top)
    finally:
        if args.keep_temp:
            log(f"kept {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)
    size = archive.stat().st_size
    log(f"{archive} ({size / 1048576:.1f} MiB) sha256 {digest}")
    if not args.no_pin:
        pin(commit7, archive, digest)
        log(f"pinned in {PIN.relative_to(ROOT)}; upload {archive.name} to release tag render-server-{commit7}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
