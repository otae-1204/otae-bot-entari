"""Read-only JSON trees that retain dict/list type compatibility with parsers.

Large JSON object tables (e.g. AKEData ``I18nTextTable_CN`` and ``ItemTable``)
are stored as :class:`CompactJsonDict` — a ``FrozenDict`` subclass backed by
sorted, zlib-compressed 64-entry blocks with a bounded block LRU. This cuts
resident RSS by 30–60x while keeping full read-only ``dict`` compatibility.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import OrderedDict
from collections.abc import ItemsView, Iterator, KeysView, Mapping, ValuesView
import gc
import json
import sys
import threading
from typing import Any
import zlib

import pydantic_core

from otae_bot.infrastructure.native.json_scanner import scan_json_object, trim_process_heap

COMPACT_JSON_THRESHOLD = 256 * 1024  # 256 KiB raw UTF-8 bytes
_COMPACT_CHUNK_SIZE = 64
_COMPACT_LRU_BLOCKS = 96
_BLOCK_FLAT_NUL = 0
_BLOCK_JSON = 1


def _immutable(*_args, **_kwargs):
    raise TypeError("Cached JSON is read-only; request a mutable copy to edit it")


class FrozenDict(dict):
    __slots__ = ()
    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = (
        __ior__
    ) = _immutable

    def __deepcopy__(self, _memo):
        return mutable_json(self)


class FrozenList(list):
    __slots__ = ()
    __setitem__ = __delitem__ = append = clear = extend = insert = pop = remove = (
        reverse
    ) = sort = _immutable
    __iadd__ = __imul__ = _immutable

    def __deepcopy__(self, _memo):
        return mutable_json(self)


def _parse_json_chunk(raw: bytes) -> Any:
    try:
        return pydantic_core.from_json(raw, cache_strings="keys")
    except ValueError:
        # Fallback for non-standard JSON tokens (e.g. NaN/Infinity) accepted by stdlib json.
        return json.loads(raw)


def _freeze_fast(value: Any) -> Any:
    tv = type(value)
    if tv is dict:
        return FrozenDict({k: _freeze_fast(v) for k, v in value.items()})
    if tv is list:
        return FrozenList(_freeze_fast(item) for item in value)
    if isinstance(value, (FrozenDict, FrozenList)):
        return value
    if isinstance(value, dict):
        return FrozenDict({k: _freeze_fast(v) for k, v in value.items()})
    if isinstance(value, list):
        return FrozenList(_freeze_fast(item) for item in value)
    return value


class CompactJsonDict(FrozenDict):
    """Read-only ``dict`` backed by sorted zlib-compressed chunks + bounded LRU.

    Inherits from :class:`FrozenDict` (and therefore ``dict``) so existing
    ``isinstance(data, dict)`` checks, ``.get()``, ``in``, ``len()``, iteration,
    equality, and immutability guarantees work transparently at a fraction of
    the memory footprint.
    """

    __slots__ = ("_bounds", "_blocks", "_count", "_memory_bytes", "_lru", "_lock")

    def __init__(
        self,
        bounds: tuple[str, ...],
        blocks: tuple[bytes, ...],
        count: int,
    ) -> None:
        super().__init__()
        self._bounds = bounds
        self._blocks = blocks
        self._count = count
        self._memory_bytes = (
            sys.getsizeof(self)
            + sys.getsizeof(bounds)
            + sum(sys.getsizeof(k) for k in bounds)
            + sys.getsizeof(blocks)
            + sum(sys.getsizeof(b) for b in blocks)
        )
        self._lru: OrderedDict[int, FrozenDict] = OrderedDict()
        self._lock = threading.Lock()

    def memory_bytes(self) -> int:
        return self._memory_bytes

    def _decode_block(self, idx: int) -> FrozenDict:
        raw = zlib.decompress(self._blocks[idx])
        tag = raw[0]
        body = raw[1:]
        if tag == _BLOCK_FLAT_NUL:
            toks = body.decode("utf-8").split("\x00")
            return FrozenDict(zip(toks[0::2], toks[1::2]))
        return _freeze_fast(_parse_json_chunk(body))

    def _get_block(self, idx: int) -> FrozenDict:
        with self._lock:
            blk = self._lru.get(idx)
            if blk is not None:
                self._lru.move_to_end(idx)
                return blk
        decoded = self._decode_block(idx)
        with self._lock:
            existing = self._lru.get(idx)
            if existing is not None:
                self._lru.move_to_end(idx)
                return existing
            self._lru[idx] = decoded
            if len(self._lru) > _COMPACT_LRU_BLOCKS:
                self._lru.popitem(last=False)
            return decoded

    def _block_index(self, key: Any) -> int:
        if type(key) is not str or not self._bounds:
            return -1
        idx = bisect_right(self._bounds, key) - 1
        return idx

    def __len__(self) -> int:
        return self._count

    def __bool__(self) -> bool:
        return self._count > 0

    def __contains__(self, key: object) -> bool:
        idx = self._block_index(key)
        if idx < 0:
            return False
        return key in self._get_block(idx)

    def __getitem__(self, key: str) -> Any:
        idx = self._block_index(key)
        if idx < 0:
            raise KeyError(key)
        return self._get_block(idx)[key]

    def get(self, key: str, default: Any = None) -> Any:
        idx = self._block_index(key)
        if idx < 0:
            return default
        return self._get_block(idx).get(key, default)

    def __iter__(self) -> Iterator[str]:
        for idx in range(len(self._blocks)):
            yield from self._decode_block(idx).keys()

    def keys(self) -> KeysView[str]:  # type: ignore[override]
        return KeysView(self)

    def values(self) -> ValuesView[Any]:  # type: ignore[override]
        return ValuesView(self)

    def items(self) -> ItemsView[str, Any]:  # type: ignore[override]
        return ItemsView(self)

    def copy(self) -> dict[str, Any]:
        return mutable_json(self)

    def __deepcopy__(self, _memo) -> dict[str, Any]:
        return mutable_json(self)

    def __eq__(self, other: object) -> bool:
        if self is other:
            return True
        if not isinstance(other, Mapping):
            return NotImplemented
        if len(other) != self._count:
            return False
        if isinstance(other, CompactJsonDict) and self._bounds == other._bounds and self._blocks == other._blocks:
            return True
        for idx in range(len(self._blocks)):
            blk = self._decode_block(idx)
            for k, v in blk.items():
                if k not in other or other[k] != v:
                    return False
        return True

    def __ne__(self, other: object) -> bool:
        eq = self.__eq__(other)
        return NotImplemented if eq is NotImplemented else not eq

    def __repr__(self) -> str:
        return f"CompactJsonDict(entries={self._count}, blocks={len(self._blocks)}, bytes={self._memory_bytes})"


def _pack_chunk(chunk_json: bytes, parsed: dict[str, Any]) -> bytes:
    if all(type(v) is str for v in parsed.values()):
        parts: list[str] = []
        has_nul = False
        for k, v in parsed.items():
            if "\x00" in k or "\x00" in v:
                has_nul = True
                break
            parts.append(k)
            parts.append(v)
        if not has_nul:
            return zlib.compress(b"\x00" + "\x00".join(parts).encode("utf-8"), level=1)
    return zlib.compress(b"\x01" + chunk_json, level=1)


def compact_json_from_bytes(
    raw: bytes,
    *,
    chunk_size: int = _COMPACT_CHUNK_SIZE,
    force_python: bool = False,
) -> CompactJsonDict | None:
    """Parse & validate a large UTF-8 JSON object directly into a :class:`CompactJsonDict`.

    Returns ``None`` if the root JSON value is not an object (e.g. a JSON array).
    Raises ``ValueError`` if ``raw`` is not valid JSON.
    """
    scanned = scan_json_object(raw, force_python=force_python)
    if scanned is None:
        return None
    offsets, count, already_sorted = scanned
    if count == 0:
        return CompactJsonDict((), (), 0)

    bounds: list[str] = []
    blocks: list[bytes] = []

    if already_sorted:
        for i in range(0, count, chunk_size):
            end = min(count, i + chunk_size)
            ks0, ke0 = offsets[i * 4], offsets[i * 4 + 1]
            bounds.append(raw[ks0 + 1 : ke0 - 1].decode("utf-8"))
            chunk_json = b"{" + b",".join(
                raw[offsets[j * 4 + 2] : offsets[j * 4 + 3]] for j in range(i, end)
            ) + b"}"
            parsed = _parse_json_chunk(chunk_json)
            if type(parsed) is not dict:
                raise ValueError("Invalid JSON object chunk")
            blocks.append(_pack_chunk(chunk_json, parsed))
            del parsed
        del offsets
        final_count = count
    else:
        by_key: dict[str, tuple[int, int]] = {}
        for idx in range(count):
            base = idx * 4
            ks, ke, es, ee = offsets[base], offsets[base + 1], offsets[base + 2], offsets[base + 3]
            kb = raw[ks:ke]
            key = kb[1:-1].decode("utf-8") if b"\\" not in kb else _parse_json_chunk(kb)
            by_key[key] = (es, ee)
        del offsets
        sorted_items = sorted(by_key.items())
        del by_key
        final_count = len(sorted_items)
        for i in range(0, final_count, chunk_size):
            chunk = sorted_items[i : i + chunk_size]
            bounds.append(chunk[0][0])
            chunk_json = b"{" + b",".join(raw[es:ee] for _, (es, ee) in chunk) + b"}"
            parsed = _parse_json_chunk(chunk_json)
            if type(parsed) is not dict:
                raise ValueError("Invalid JSON object chunk")
            blocks.append(_pack_chunk(chunk_json, parsed))
            del parsed
        del sorted_items

    result = CompactJsonDict(tuple(bounds), tuple(blocks), final_count)
    gc.collect(0)
    trim_process_heap()
    return result


def decode_frozen_json(raw: bytes) -> Any:
    """Decode UTF-8 JSON bytes directly into a read-only representation.

    Objects >= :data:`COMPACT_JSON_THRESHOLD` are packed into :class:`CompactJsonDict`
    to avoid materializing giant Python object trees on the heap.
    """
    if len(raw) >= COMPACT_JSON_THRESHOLD:
        compact = compact_json_from_bytes(raw)
        if compact is not None:
            return compact
    return _freeze_fast(_parse_json_chunk(raw))


def freeze_json(value: Any) -> Any:
    if isinstance(value, (CompactJsonDict, FrozenDict, FrozenList)):
        return value
    return _freeze_fast(value)


def freeze_json_object(value: dict) -> FrozenDict:
    """JSON decoder hook: child objects are already frozen, avoid a second walk."""
    for key, item in value.items():
        if isinstance(item, list):
            value[key] = freeze_json(item)
    return FrozenDict(value)


def mutable_json(value: Any) -> Any:
    if isinstance(value, CompactJsonDict):
        out: dict[str, Any] = {}
        for idx in range(len(value._blocks)):
            blk = value._decode_block(idx)
            for k, v in blk.items():
                out[k] = mutable_json(v)
        return out
    if isinstance(value, dict):
        return {key: mutable_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mutable_json(item) for item in value]
    return value


def json_memory_size(value: Any) -> int:
    """Count retained tree allocations once, not just serialized UTF-8 bytes."""
    if isinstance(value, CompactJsonDict):
        return value.memory_bytes()
    _sizeof = sys.getsizeof
    pending = [value]
    seen: set[int] = set()
    size = 0
    while pending:
        item = pending.pop()
        identity = id(item)
        if identity in seen:
            continue
        seen.add(identity)
        size += _sizeof(item)
        if isinstance(item, CompactJsonDict):
            size += item.memory_bytes() - _sizeof(item)
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return size
