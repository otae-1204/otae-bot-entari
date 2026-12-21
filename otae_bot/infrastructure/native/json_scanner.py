"""Fast top-level JSON object entry scanner (Rust cdylib with pure-Python fallback)."""

from __future__ import annotations

import array
import ctypes
from pathlib import Path
import re
import sys

_LIB_DIR = Path(__file__).resolve().parent
if sys.platform == "win32":
    _LIB_NAME = "otae_json_scan.dll"
elif sys.platform == "darwin":
    _LIB_NAME = "libotae_json_scan.dylib"
else:
    _LIB_NAME = "libotae_json_scan.so"

_native_lib = None
_native_checked = False


def _load_native():
    global _native_lib, _native_checked
    if _native_checked:
        return _native_lib
    _native_checked = True
    path = _LIB_DIR / _LIB_NAME
    if not path.is_file():
        return None
    try:
        lib = ctypes.CDLL(str(path))
        lib.scan_json_object_entries.argtypes = [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
            ctypes.POINTER(ctypes.c_uint32),
        ]
        lib.scan_json_object_entries.restype = ctypes.c_int64
        _native_lib = lib
    except OSError:
        _native_lib = None
    return _native_lib


def native_available() -> bool:
    return _load_native() is not None


def trim_process_heap() -> None:
    """Ask glibc to return free heap arenas back to the OS on Linux."""
    if sys.platform != "linux":
        return
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except OSError:
        pass


_TOKEN_RE = re.compile(rb'"(?:[^"\\]|\\.)*"|[{}[\],:]')


def _scan_python(raw: bytes) -> tuple[array.array, int, bool] | None:
    """Pure-Python fallback returning ``(offsets_u32_4tuple, count, already_sorted)``."""
    n = len(raw)
    i = 0
    while i < n and raw[i] in b" \t\r\n":
        i += 1
    if i >= n:
        raise ValueError("Empty JSON input")
    if raw[i] != 0x7B:  # '{'
        return None
    offsets = array.array("I")
    depth = 0
    expect_key = True
    in_value = False
    entry_start = -1
    ks = ke = 0
    end_pos = -1

    for m in _TOKEN_RE.finditer(raw, i):
        b0 = raw[m.start()]
        if depth == 0:
            if b0 != 0x7B:
                return None
            depth = 1
            expect_key = True
            continue
        if depth == 1:
            if expect_key:
                if b0 == 0x7D:
                    if offsets:
                        raise ValueError("Trailing comma in JSON object")
                    end_pos = m.end()
                    depth = 0
                    break
                if b0 != 0x22:
                    raise ValueError("Expected JSON string key")
                entry_start = ks = m.start()
                ke = m.end()
                expect_key = False
            elif not in_value:
                if b0 != 0x3A:
                    raise ValueError("Expected ':' after JSON key")
                in_value = True
            else:
                if b0 == 0x7B or b0 == 0x5B:
                    depth += 1
                elif b0 == 0x2C:
                    ee = m.start()
                    while ee > ke and raw[ee - 1] in b" \t\r\n":
                        ee -= 1
                    offsets.extend((ks, ke, entry_start, ee))
                    expect_key = True
                    in_value = False
                elif b0 == 0x7D:
                    ee = m.start()
                    while ee > ke and raw[ee - 1] in b" \t\r\n":
                        ee -= 1
                    offsets.extend((ks, ke, entry_start, ee))
                    end_pos = m.end()
                    depth = 0
                    break
        else:
            if b0 == 0x7B or b0 == 0x5B:
                depth += 1
            elif b0 == 0x7D or b0 == 0x5D:
                depth -= 1
                if depth < 1:
                    raise ValueError("Mismatched JSON brackets")

    if depth != 0 or end_pos < 0:
        raise ValueError("Unterminated JSON object")
    if raw[end_pos:].strip():
        raise ValueError("Trailing data after JSON object")
    return offsets, len(offsets) // 4, False


def scan_json_object(raw: bytes, *, force_python: bool = False) -> tuple[array.array, int, bool] | None:
    """Scan top-level members of a UTF-8 JSON object.

    Returns ``(offsets_u32, count, sorted_and_deduped)`` where each entry occupies
    4 uint32 values ``(key_start, key_end, entry_start, entry_end)``.
    Returns ``None`` if the root JSON value is not an object (e.g., list/scalar).
    Raises ``ValueError`` on malformed JSON structure.
    """
    if not raw:
        raise ValueError("Empty JSON input")
    lib = None if force_python else _load_native()
    if lib is None or len(raw) >= (1 << 32):
        return _scan_python(raw)

    n = len(raw)
    cap = max(256, n // 48)
    arr = array.array("I", [0]) * (cap * 4)
    needed = ctypes.c_size_t(0)
    flags = ctypes.c_uint32(0)
    rc = lib.scan_json_object_entries(
        raw, n, arr.buffer_info()[0], cap, ctypes.byref(needed), ctypes.byref(flags)
    )
    if rc == -3:
        cap = needed.value
        arr = array.array("I", [0]) * (cap * 4)
        rc = lib.scan_json_object_entries(
            raw, n, arr.buffer_info()[0], cap, ctypes.byref(needed), ctypes.byref(flags)
        )
    if rc == -1:
        return None
    if rc < 0:
        raise ValueError("Malformed JSON object")
    return arr, int(rc), bool(flags.value & 1)
