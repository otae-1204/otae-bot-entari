from __future__ import annotations

import asyncio
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np
from PIL import Image, ImageDraw

from plugins.endfield.rendering import cards as draw
from plugins.endfield.catalog.models import (
    WeaponSkillLevelView,
    WeaponSkillView,
    WeaponView,
)
from otae_bot.infrastructure.rendering.browser import screenshot_web_element


# Captured offline from unchanged 9d0b1bb; verified byte-for-byte against this change.
# Keep fixtures network-independent: missing remote images must not alter snapshots.
EXPECTED_VISUALS: dict[str, tuple[str, str]] = {
    name: tuple(case["visual_signature"])
    for name, case in json.loads(
        (Path(__file__).parent / "fixtures" / "endfield_visual_baseline.json").read_text()
    )["cases"].items()
}


def _data_image() -> str:
    image = Image.new("RGBA", (240, 420), (0, 0, 0, 0))
    painter = ImageDraw.Draw(image)
    painter.ellipse((58, 28, 182, 152), fill=(246, 222, 196, 255))
    painter.polygon(((38, 380), (120, 130), (210, 390)), fill=(72, 98, 138, 255))
    painter.rectangle((88, 152, 154, 394), fill=(236, 195, 0, 255))
    output = io.BytesIO()
    image.save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def _weapon_sample(*, dense: bool) -> WeaponView:
    description = (
        "攻击力+{value}，命中目标后提升伤害并延长效果持续时间，叠加达到上限时追加一次攻击。"
        if dense
        else "攻击力+{value}。"
    )
    skill_count = 3 if dense else 2
    return WeaponView(
        name="视觉测试武器",
        slug="visual-weapon",
        title="武器/视觉测试武器",
        english_name="Visual Weapon",
        rarity=6,
        weapon_type="双手剑",
        max_atk=510,
        icon_url=_data_image(),
        skills=[
            WeaponSkillView(
                f"测试武器技能 {index}",
                description * (3 if dense and index == 2 else 1),
                [WeaponSkillLevelView(level, {"value": level * 10}) for level in range(1, 10)],
            )
            for index in range(skill_count)
        ],
        source_version="visual-v2",
    )


def _visual_signature(content: bytes) -> tuple[str, str]:
    image = Image.open(io.BytesIO(content)).convert("RGB")
    snapshot = image.resize((16, 16), Image.Resampling.LANCZOS).tobytes()
    gray = np.asarray(image.convert("L").resize((32, 32), Image.Resampling.LANCZOS), dtype=np.float32)
    frequency = cv2.dct(gray)[:8, :8]
    values = frequency.flatten()[1:]
    median = float(np.median(values))
    bits = [value >= median for value in values]
    packed = 0
    for bit in bits:
        packed = (packed << 1) | int(bit)
    return f"{packed:016x}", base64.b64encode(snapshot).decode("ascii")


def _hash_distance(first: str, second: str) -> int:
    return (int(first, 16) ^ int(second, 16)).bit_count()


def _normalized_pixel_error(first: str, second: str) -> float:
    current = np.frombuffer(base64.b64decode(first), dtype=np.uint8).astype(np.int16)
    expected = np.frombuffer(base64.b64decode(second), dtype=np.uint8).astype(np.int16)
    return float(np.abs(current - expected).mean() / 255 * 100)


class EndfieldVisualRegressionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def tearDownClass(cls):
        # One Chromium launch for the whole class; relaunching per test only adds startup time.
        from otae_bot.infrastructure.rendering.browser import close_browser

        asyncio.run(close_browser())
        super().tearDownClass()

    async def asyncSetUp(self):
        self.remote_assets = patch.object(draw, "fetch_many_resilient", AsyncMock(return_value=({}, {})))
        self.remote_assets.start()

    async def asyncTearDown(self):
        from otae_bot.infrastructure.http.client import close_http_client
        from otae_bot.infrastructure.rendering.executor import close_image_executor

        self.remote_assets.stop()
        await close_image_executor()
        await close_http_client()

    async def test_weapon_card_density_snapshots(self):
        cases = {
            "weapon_dense": (await draw.draw_weapon_card(_weapon_sample(dense=True)), 3200),
            "weapon_sparse": (await draw.draw_weapon_card(_weapon_sample(dense=False)), 2720),
        }
        self.assertEqual(set(EXPECTED_VISUALS), set(cases))
        for name, (content, expected_width) in cases.items():
            image = Image.open(io.BytesIO(content)).convert("RGB")
            self.assertEqual(image.width, expected_width)
            self.assertGreaterEqual(image.height, 1440)
            self.assertLessEqual(image.height, draw.CARD_MAX_HEIGHT * 2)
            near_white = np.asarray(image.resize((80, 80), Image.Resampling.BILINEAR)).mean(axis=2) > 246
            self.assertLess(float(near_white.mean()), 0.82)
            current_hash, current_snapshot = _visual_signature(content)
            expected_hash, expected_snapshot = EXPECTED_VISUALS[name]
            self.assertLessEqual(_hash_distance(current_hash, expected_hash), 12)
            self.assertLessEqual(_normalized_pixel_error(current_snapshot, expected_snapshot), 6.0)

    async def test_strict_height_rejects_oversized_element(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "oversized.html"
            path.write_text('<div id="card" style="width:100px;height:200px"></div>', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "exceeds limit"):
                await screenshot_web_element(
                    path.resolve().as_uri(),
                    "#card",
                    viewport=(100, 1),
                    max_height=100,
                    strict_max_height=True,
                    settle_ms=0,
                )

    async def test_cdp_export_captures_the_measured_element(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cdp-export.html"
            path.write_text(
                '<style>html,body{margin:0}.card{width:120px;height:80px;background:#286cd6}</style>'
                '<div class="card"></div>',
                encoding="utf-8",
            )
            content = await screenshot_web_element(
                path.resolve().as_uri(),
                ".card",
                viewport=(120, 80),
                settle_ms=0,
                wait_for_fonts=True,
                resource_wait_timeout_ms=1000,
                screenshot_backend="cdp",
            )
            image = Image.open(io.BytesIO(content))
            self.assertEqual(image.size, (120, 80))

    async def test_parallel_renders_keep_their_own_scale_factor(self):
        from otae_bot.infrastructure.rendering.browser import browser_queue_snapshot

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scale.html"
            path.write_text(
                '<style>html,body{margin:0}.card{width:120px;height:80px;background:#286cd6}</style>'
                '<div class="card"></div>',
                encoding="utf-8",
            )
            scales = (1.0, 2.0, 1.25, 2.0)
            shots = await asyncio.gather(
                *(
                    screenshot_web_element(
                        path.resolve().as_uri(),
                        ".card",
                        viewport=(120, 80),
                        settle_ms=0,
                        device_scale_factor=scale,
                    )
                    for scale in scales
                )
            )
        sizes = [Image.open(io.BytesIO(shot)).size for shot in shots]
        self.assertEqual(sizes, [(round(120 * scale), round(80 * scale)) for scale in scales])
        snapshot = browser_queue_snapshot()
        self.assertEqual(snapshot["inflight"], 0)
        self.assertLessEqual(snapshot["contexts"], snapshot["concurrency"])


if __name__ == "__main__":
    unittest.main()
