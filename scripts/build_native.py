"""Build optional zero-dependency Rust native accelerators in otae_bot/infrastructure/native/."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NATIVE_DIR = ROOT / "otae_bot" / "infrastructure" / "native"


def output_name() -> str:
    if sys.platform == "win32":
        return "otae_json_scan.dll"
    if sys.platform == "darwin":
        return "libotae_json_scan.dylib"
    return "libotae_json_scan.so"


def main() -> int:
    rustc = shutil.which("rustc")
    if not rustc:
        print("[build_native] rustc not found; pure-Python fallback will be used.", file=sys.stderr)
        return 1
    src = NATIVE_DIR / "json_scan.rs"
    out = NATIVE_DIR / output_name()
    cmd = [rustc, "--crate-type", "cdylib", "-C", "opt-level=3", "-C", "strip=symbols", "-o", str(out), str(src)]
    print("[build_native]", " ".join(cmd))
    subprocess.run(cmd, check=True)
    print(f"[build_native] built {out} ({out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
