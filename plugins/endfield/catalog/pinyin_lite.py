"""Lightweight tone-free pinyin lookup for Endfield candidate matching.

Replaces ``pypinyin`` (~52 MiB RSS eager load) with a ~60 KiB compressed table
loaded lazily on first non-ASCII lookup (<1 MiB resident RSS).
"""

from __future__ import annotations

import array
from bisect import bisect_left
from pathlib import Path
import struct
import threading
import zlib

_TABLE_PATH = Path(__file__).with_name("_pinyin_table.bin")
_BMP_START = 0x3400
_BMP_END = 0x9FFF
_BMP_LEN = _BMP_END - _BMP_START + 1

_lock = threading.Lock()
_loaded = False
_syllables: tuple[str, ...] = ()
_bmp: array.array | None = None
_extra_cps: array.array | None = None
_extra_sids: array.array | None = None
_phrases: dict[str, tuple[str, ...]] = {}
_phrase_starts: frozenset[str] = frozenset()
_max_phrase_len: int = 0


def _ensure_loaded() -> None:
    global _loaded, _syllables, _bmp, _extra_cps, _extra_sids
    global _phrases, _phrase_starts, _max_phrase_len
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        raw = zlib.decompress(_TABLE_PATH.read_bytes())
        magic, syl_len, bmp_len, extra_cnt, phrase_len, bmp_start = struct.unpack_from("<4s5I", raw, 0)
        if magic != b"PYLT" or bmp_start != _BMP_START or bmp_len != _BMP_LEN * 2:
            raise ValueError("Corrupted pinyin table")
        pos = 24
        syls = ("",) + tuple(raw[pos : pos + syl_len].decode("ascii").split("\0"))
        pos += syl_len

        bmp = array.array("H")
        bmp.frombytes(raw[pos : pos + bmp_len])
        pos += bmp_len

        ecp_len = extra_cnt * 4
        extra_cps = array.array("I")
        extra_cps.frombytes(raw[pos : pos + ecp_len])
        pos += ecp_len

        esid_len = extra_cnt * 2
        extra_sids = array.array("H")
        extra_sids.frombytes(raw[pos : pos + esid_len])
        pos += esid_len

        phrases: dict[str, tuple[str, ...]] = {}
        starts: set[str] = set()
        max_len = 0
        if phrase_len:
            for line in raw[pos : pos + phrase_len].decode("utf-8").split("\n"):
                word, sids_str = line.split("\t")
                phrases[word] = tuple(syls[int(x)] for x in sids_str.split(","))
                starts.add(word[0])
                if len(word) > max_len:
                    max_len = len(word)

        _syllables = syls
        _bmp = bmp
        _extra_cps = extra_cps
        _extra_sids = extra_sids
        _phrases = phrases
        _phrase_starts = frozenset(starts)
        _max_phrase_len = max_len
        _loaded = True


def _char_pinyin(cp: int) -> str:
    if _BMP_START <= cp <= _BMP_END:
        sid = _bmp[cp - _BMP_START]  # type: ignore[index]
        return _syllables[sid] if sid else ""
    cps = _extra_cps
    idx = bisect_left(cps, cp)  # type: ignore[arg-type]
    if idx < len(cps) and cps[idx] == cp:  # type: ignore[arg-type,index]
        return _syllables[_extra_sids[idx]]  # type: ignore[index]
    return ""


def lazy_pinyin_normal(text: str) -> list[str]:
    """Return tone-free pinyin tokens matching ``pypinyin.lazy_pinyin(text, errors='default')``."""
    if not text:
        return []
    if text.isascii():
        return [text]
    _ensure_loaded()
    out: list[str] = []
    n = len(text)
    i = 0
    buf_start = -1
    phrases = _phrases
    starts = _phrase_starts
    max_plen = _max_phrase_len

    while i < n:
        ch = text[i]
        if ch in starts and max_plen > 1:
            end_limit = min(n, i + max_plen)
            matched = None
            for end in range(end_limit, i + 1, -1):
                matched = phrases.get(text[i:end])
                if matched is not None:
                    if buf_start >= 0:
                        out.append(text[buf_start:i])
                        buf_start = -1
                    out.extend(matched)
                    i = end
                    break
            if matched is not None:
                continue
        syl = _char_pinyin(ord(ch))
        if syl:
            if buf_start >= 0:
                out.append(text[buf_start:i])
                buf_start = -1
            out.append(syl)
        else:
            if buf_start < 0:
                buf_start = i
        i += 1
    if buf_start >= 0:
        out.append(text[buf_start:n])
    return out


def lazy_pinyin_initials(text: str) -> list[str]:
    """Return first-letter pinyin tokens matching ``Style.FIRST_LETTER``."""
    if not text:
        return []
    if text.isascii():
        return [text]
    _ensure_loaded()
    out: list[str] = []
    n = len(text)
    i = 0
    buf_start = -1
    phrases = _phrases
    starts = _phrase_starts
    max_plen = _max_phrase_len

    while i < n:
        ch = text[i]
        if ch in starts and max_plen > 1:
            end_limit = min(n, i + max_plen)
            matched = None
            for end in range(end_limit, i + 1, -1):
                matched = phrases.get(text[i:end])
                if matched is not None:
                    if buf_start >= 0:
                        out.append(text[buf_start:i])
                        buf_start = -1
                    out.extend(s[0] for s in matched)
                    i = end
                    break
            if matched is not None:
                continue
        syl = _char_pinyin(ord(ch))
        if syl:
            if buf_start >= 0:
                out.append(text[buf_start:i])
                buf_start = -1
            out.append(syl[0])
        else:
            if buf_start < 0:
                buf_start = i
        i += 1
    if buf_start >= 0:
        out.append(text[buf_start:n])
    return out


def pinyin_full_and_initials(text: str) -> tuple[str, str]:
    """Return joined full pinyin and initials in a single pass."""
    if not text:
        return "", ""
    if text.isascii():
        return text, text
    _ensure_loaded()
    full_parts: list[str] = []
    init_parts: list[str] = []
    n = len(text)
    i = 0
    buf_start = -1
    phrases = _phrases
    starts = _phrase_starts
    max_plen = _max_phrase_len

    while i < n:
        ch = text[i]
        if ch in starts and max_plen > 1:
            end_limit = min(n, i + max_plen)
            matched = None
            for end in range(end_limit, i + 1, -1):
                matched = phrases.get(text[i:end])
                if matched is not None:
                    if buf_start >= 0:
                        chunk = text[buf_start:i]
                        full_parts.append(chunk)
                        init_parts.append(chunk)
                        buf_start = -1
                    full_parts.extend(matched)
                    init_parts.extend(s[0] for s in matched)
                    i = end
                    break
            if matched is not None:
                continue
        syl = _char_pinyin(ord(ch))
        if syl:
            if buf_start >= 0:
                chunk = text[buf_start:i]
                full_parts.append(chunk)
                init_parts.append(chunk)
                buf_start = -1
            full_parts.append(syl)
            init_parts.append(syl[0])
        else:
            if buf_start < 0:
                buf_start = i
        i += 1
    if buf_start >= 0:
        chunk = text[buf_start:n]
        full_parts.append(chunk)
        init_parts.append(chunk)
    return "".join(full_parts), "".join(init_parts)
