"""Unit tests for CompactJsonDict and the Rust/Python JSON object scanner."""

from __future__ import annotations

import copy
import json
import unittest

from otae_bot.infrastructure.http.json_values import (
    CompactJsonDict,
    FrozenDict,
    FrozenList,
    compact_json_from_bytes,
    json_memory_size,
    mutable_json,
)
from otae_bot.infrastructure.native.json_scanner import native_available, scan_json_object


class CompactJsonDictTests(unittest.TestCase):
    def _verify_both_backends(self, payload: dict, *, chunk_size: int = 4) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        for force_python in (False, True):
            with self.subTest(force_python=force_python):
                compact = compact_json_from_bytes(raw, chunk_size=chunk_size, force_python=force_python)
                self.assertIsInstance(compact, CompactJsonDict)
                self.assertIsInstance(compact, FrozenDict)
                self.assertIsInstance(compact, dict)
                self.assertEqual(len(compact), len(payload))
                self.assertEqual(bool(compact), bool(payload))
                self.assertEqual(compact, payload)
                self.assertEqual(set(compact.keys()), set(payload.keys()))
                self.assertEqual(dict(compact.items()), payload)
                self.assertEqual(mutable_json(compact), payload)
                self.assertEqual(copy.deepcopy(compact), payload)
                for k, v in payload.items():
                    self.assertIn(k, compact)
                    self.assertEqual(compact[k], v)
                    self.assertEqual(compact.get(k), v)
                self.assertNotIn("__missing__", compact)
                self.assertIsNone(compact.get("__missing__"))
                self.assertEqual(compact.get("__missing__", "d"), "d")
                with self.assertRaises(KeyError):
                    _ = compact["__missing__"]
                with self.assertRaises(TypeError):
                    compact["x"] = 1
                with self.assertRaises(TypeError):
                    compact.clear()

    def test_flat_strings_and_nul_characters(self):
        payload = {f"id_{i:04d}": f"终末地文本_{i}" for i in range(50)}
        payload["with_nul"] = "a\x00b\x00c"
        payload["empty"] = ""
        self._verify_both_backends(payload, chunk_size=8)

    def test_nested_objects_lists_and_immutability(self):
        payload = {
            f"item_{i}": {
                "name": {"id": str(i), "text": f"武器_{i}"},
                "tags": ["a", "b", i],
                "stats": {"atk": i * 1.5, "crit": True, "extra": None},
            }
            for i in range(20)
        }
        self._verify_both_backends(payload, chunk_size=5)
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        compact = compact_json_from_bytes(raw, chunk_size=5)
        assert compact is not None
        item = compact["item_3"]
        self.assertIsInstance(item, FrozenDict)
        self.assertIsInstance(item["tags"], FrozenList)
        with self.assertRaises(TypeError):
            item["name"] = "mutated"
        with self.assertRaises(TypeError):
            item["tags"].append("mutated")

    def test_escaped_keys_and_duplicate_keys_last_wins(self):
        raw = b'{"b\\u4e2d": "first", "a": 1, "b\\u4e2d": "second", "c\\"q": {"k": [1, 2]}}'
        expected = json.loads(raw)
        for force_python in (False, True):
            compact = compact_json_from_bytes(raw, chunk_size=2, force_python=force_python)
            self.assertEqual(compact, expected)
            assert compact is not None
            self.assertEqual(compact["b中"], "second")
            self.assertEqual(compact['c"q'], {"k": [1, 2]})

    def test_duplicate_unescaped_keys_last_wins(self):
        raw = b'{"k1": "old", "k2": "v2", "k1": "new"}'
        for force_python in (False, True):
            compact = compact_json_from_bytes(raw, chunk_size=2, force_python=force_python)
            assert compact is not None
            self.assertEqual(len(compact), 2)
            self.assertEqual(compact["k1"], "new")
            self.assertEqual(compact["k2"], "v2")

    def test_empty_object_and_non_object_root(self):
        for force_python in (False, True):
            empty = compact_json_from_bytes(b" { } ", force_python=force_python)
            self.assertEqual(len(empty), 0)
            self.assertFalse(bool(empty))
            self.assertIsNone(compact_json_from_bytes(b"[1, 2, 3]", force_python=force_python))
            self.assertIsNone(compact_json_from_bytes(b'"hello"', force_python=force_python))

    def test_malformed_json_rejected(self):
        bad_inputs = [
            b"",
            b"{",
            b'{"a": 1,}',
            b'{"a": tru}',
            b'{"a": [1, 2}',
            b'{"a": 1} trailing',
            b'{123: "bad_key"}',
        ]
        for raw in bad_inputs:
            for force_python in (False, True):
                with self.subTest(raw=raw, force_python=force_python):
                    with self.assertRaises(ValueError):
                        compact_json_from_bytes(raw, force_python=force_python)

    def test_memory_size_much_smaller_than_plain_dict(self):
        payload = {f"k_{i}": f"终末地协议干员技能与装备说明文本条目编号{i}" for i in range(3000)}
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        compact = compact_json_from_bytes(raw)
        assert compact is not None
        self.assertLess(json_memory_size(compact), json_memory_size(payload) // 10)
        self.assertIsInstance(native_available(), bool)
        self.assertIsNotNone(scan_json_object(raw))


if __name__ == "__main__":
    unittest.main()
