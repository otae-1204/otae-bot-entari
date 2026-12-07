"""Download and unpack the prebuilt Afterglow render-server pinned in bundle.json.

Installs into ``data/render-server/bin/<commit7>/`` (``dist/main.js`` + ``node_modules``), so the
render-server runs with nothing but Node >= 24.4.1. Idempotent: does nothing when the pinned
bundle is already there. The zip is checked against the pinned sha256 before anything is
unpacked. Other versions under ``bin/`` are removed afterwards (best effort: a running
render-server keeps its files locked on Windows; they go on the next run).

Usage::

    python scripts/render-server/fetch_render_server.py [--zip <local zip>] [--url <mirror>] [--force]
    python scripts/render-server/fetch_render_server.py --print-main     # install if needed, print dist/main.js

``scripts/setup.ps1`` runs this. Standard library only; honours the usual proxy settings
(``HTTPS_PROXY`` or, on Windows, the system proxy).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PIN = HERE / "bundle.json"
BIN = ROOT / "data" / "render-server" / "bin"
MARKER = ".bundle-sha256"
CHUNK = 1 << 20


def log(text: str) -> None:
    print(f"[render-server] {text}", file=sys.stderr, flush=True)


def load_pin() -> dict:
    pin = json.loads(PIN.read_text(encoding="utf-8"))
    for key in ("commit", "file", "sha256", "url"):
        if not pin.get(key):
            raise SystemExit(f"[render-server] {PIN} has no {key}")
    return pin


def installed(target: Path, sha256: str) -> bool:
    marker = target / MARKER
    return (
        marker.is_file()
        and marker.read_text(encoding="ascii").strip() == sha256
        and (target / "dist" / "main.js").is_file()
    )


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, dest: Path) -> None:
    log(f"downloading {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "otae-bot-fetch-render-server"})
    partial = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        shown = -1
        while block := response.read(CHUNK):
            out.write(block)
            done += len(block)
            if total:
                percent = done * 100 // total
                if percent // 10 != shown:
                    shown = percent // 10
                    log(f"  {done / 1048576:.1f} / {total / 1048576:.1f} MiB")
    partial.replace(dest)


def unpack(archive: Path, target: Path) -> None:
    staging = target.with_name(f".{target.name}.unpacking")
    shutil.rmtree(staging, ignore_errors=True)
    with zipfile.ZipFile(archive) as zf:
        names = [PurePosixPath(n) for n in zf.namelist()]
        tops = {n.parts[0] for n in names if n.parts}
        if len(tops) != 1 or any(n.is_absolute() or ".." in n.parts for n in names):
            raise SystemExit(f"[render-server] {archive.name} is not a render-server bundle (one top-level folder)")
        zf.extractall(staging)
    shutil.rmtree(target, ignore_errors=True)
    if target.exists():
        raise SystemExit(f"[render-server] cannot replace {target}; stop the render-server and run again")
    (staging / tops.pop()).replace(target)
    shutil.rmtree(staging, ignore_errors=True)


def prune(keep: Path) -> None:
    for entry in BIN.iterdir():
        if entry == keep or not entry.is_dir() or entry.name.startswith("."):
            continue
        # Marker first, so a half-deleted folder never counts as installed.
        (entry / MARKER).unlink(missing_ok=True)
        shutil.rmtree(entry, ignore_errors=True)
        if entry.exists():
            log(f"could not remove the old {entry.name} (in use?); it goes on the next run")
        else:
            log(f"removed old version {entry.name}")


def ensure(pin: dict, *, local_zip: Path | None, url: str | None, force: bool) -> Path:
    target = BIN / pin["commit"]
    if not force and installed(target, pin["sha256"]):
        log(f"{pin['commit']} already installed")
        return target
    BIN.mkdir(parents=True, exist_ok=True)
    downloaded = None
    if local_zip is not None:
        archive = local_zip.resolve()
    else:
        archive = downloaded = BIN / pin["file"]
        download(url or pin["url"], archive)
    try:
        actual = sha256_of(archive)
        if actual != pin["sha256"]:
            raise SystemExit(
                f"[render-server] sha256 mismatch for {archive.name}: got {actual}, pinned {pin['sha256']}"
            )
        unpack(archive, target)
    finally:
        if downloaded is not None:
            downloaded.unlink(missing_ok=True)
    (target / MARKER).write_text(pin["sha256"] + "\n", encoding="ascii")
    log(f"installed {pin['commit']} in {target.relative_to(ROOT)}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--zip", type=Path, help="use this local copy of the pinned zip instead of downloading")
    parser.add_argument("--url", help="download from this URL instead of the pinned one (a mirror)")
    parser.add_argument("--force", action="store_true", help="reinstall even if already installed")
    parser.add_argument("--print-main", action="store_true", help="print the path of dist/main.js on stdout")
    args = parser.parse_args(argv)

    pin = load_pin()
    try:
        target = ensure(pin, local_zip=args.zip, url=args.url, force=args.force)
    except OSError as exc:
        log(f"failed: {exc}")
        log(f"download {pin['url']} yourself and run again with --zip <file>")
        return 1
    prune(target)
    main_js = target / "dist" / "main.js"
    if args.print_main:
        print(main_js)
    else:
        log(f"entry: {main_js}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
