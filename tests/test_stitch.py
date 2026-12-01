import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from astrbot_plugin_scrollshot.stitch import StitchError, stitch


class StitchTests(unittest.TestCase):
    width = 240
    height = 520

    def setUp(self):
        rng = np.random.default_rng(209)
        self.page = np.full((2400, self.width, 3), 238, dtype=np.uint8)
        for y in range(8, len(self.page) - 20, 23):
            for _ in range(4):
                x = int(rng.integers(15, 155))
                end = x + int(rng.integers(18, 65))
                value = int(rng.integers(15, 180))
                row = y + int(rng.integers(0, 15))
                cv2.line(self.page, (x, row), (end, row), (value,) * 3, 2)

    def render(self, position, overlay=None):
        frame = self.page[position : position + self.height].copy()
        if overlay is not None:
            y, end = overlay
            tint = np.full_like(frame[y:end], (92, 123, 65))
            frame[y:end] = cv2.addWeighted(frame[y:end], 0.22, tint, 0.78, 0)
            cv2.line(frame, (20, y + 17), (210, y + 17), (255,) * 3, 3)
        return frame

    def capture(self, positions, *, overlay=None, expect_retry=False):
        sample_rates = []

        def decode(_source, selected=None, *, sample_fps=12, extra=frozenset()):
            if selected is None:
                sample_rates.append(sample_fps)
                selected = set(range(0, len(positions), max(1, 60 // sample_fps))) | {len(positions) - 1}
                selected.update(i for i in extra if i < len(positions))
            for index in sorted(selected):
                yield index, self.render(positions[index], overlay)

        with tempfile.TemporaryDirectory() as tmp, patch("astrbot_plugin_scrollshot.stitch.frames", decode):
            result = Path(tmp) / "out.png"
            stitch(Path("fixture.mp4"), result, color={})
            if expect_retry:
                self.assertEqual(sample_rates, [12, 30])
            return cv2.imdecode(np.frombuffer(result.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)

    def test_returns_to_old_positions_and_then_goes_higher(self):
        positions = list(range(440, 801, 8)) + list(range(800, 199, -8)) + list(range(200, 681, 8))
        result = self.capture(positions)
        np.testing.assert_array_equal(result, self.page[min(positions) : max(positions) + self.height])

    def test_translucent_toolbar_crossing_the_old_seam_is_not_repeated(self):
        result = self.capture(list(range(0, 601, 5)), overlay=(292, 357))
        reference = self.page[: 600 + self.height].copy()
        reference[600 + 292 : 600 + 357] = self.render(600, (292, 357))[292:357]
        np.testing.assert_array_equal(result, reference)

    def test_fast_scroll_recovers_with_more_frames(self):
        positions = list(range(0, 1201, 60)) + [1200] * 30
        result = self.capture(positions, expect_retry=True)
        np.testing.assert_array_equal(result, self.page[: 1200 + self.height])

    def test_jump_without_overlap_is_not_joined(self):
        positions = list(range(0, 201, 10)) + [1500] * 50
        with self.assertRaisesRegex(StitchError, "无法对齐"):
            self.capture(positions)
