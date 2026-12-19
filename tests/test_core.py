"""Tests for Batch Video Studio core logic."""

import unittest
from video_studio.core import (
    VideoInfo,
    build_assignments,
    display_name,
    is_video_file,
    normalize_crop,
    safe_output_path,
)


class TestIsVideoFile(unittest.TestCase):
    def test_known_extensions(self):
        for ext in [".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".ts"]:
            self.assertTrue(is_video_file(f"clip{ext}"))

    def test_non_video(self):
        self.assertFalse(is_video_file("document.pdf"))
        self.assertFalse(is_video_file("image.jpg"))

    def test_case_insensitive(self):
        self.assertTrue(is_video_file("video.MP4"))
        self.assertTrue(is_video_file("video.Mkv"))


class TestNormalizeCrop(unittest.TestCase):
    def test_default(self):
        result = normalize_crop({})
        self.assertEqual(result["x"], 0.0)

    def test_clamp_x(self):
        result = normalize_crop({"x": -5})
        self.assertEqual(result["x"], 0.0)

    def test_minimums(self):
        result = normalize_crop({"width": 0, "height": 0})
        self.assertGreaterEqual(result["width"], 1.0)
        self.assertGreaterEqual(result["height"], 1.0)


class TestBuildAssignments(unittest.TestCase):
    def test_empty_secondaries(self):
        result = build_assignments(["a.mp4", "b.mp4"], [])
        self.assertEqual(result, {"a.mp4": "", "b.mp4": ""})

    def test_cycle_assignment(self):
        sources = ["v0.mp4", "v1.mp4", "v2.mp4", "v3.mp4"]
        secondaries = ["s0.mp4", "s1.mp4"]
        result = build_assignments(sources, secondaries, mode="cycle")
        self.assertEqual(result["v0.mp4"], "s0.mp4")
        self.assertEqual(result["v1.mp4"], "s1.mp4")
        self.assertEqual(result["v2.mp4"], "s0.mp4")
        self.assertEqual(result["v3.mp4"], "s1.mp4")

    def test_random_assignment(self):
        sources = [f"v{i}.mp4" for i in range(10)]
        secondaries = ["s0.mp4", "s1.mp4"]
        result = build_assignments(sources, secondaries, mode="random")
        self.assertEqual(set(result.keys()), set(sources))
        for v in result.values():
            self.assertIn(v, secondaries)

    def test_manual_assignment(self):
        sources = ["v0.mp4", "v1.mp4"]
        secondaries = ["s0.mp4", "s1.mp4"]
        manual = {"v0.mp4": "s0.mp4"}
        result = build_assignments(sources, secondaries, mode="manual", manual_assignments=manual)
        self.assertEqual(result["v0.mp4"], "s0.mp4")
        self.assertEqual(result["v1.mp4"], "")

    def test_mixed_assignment(self):
        sources = ["v0.mp4", "v1.mp4", "v2.mp4"]
        secondaries = ["s0.mp4", "s1.mp4"]
        manual = {"v1.mp4": "s1.mp4"}
        result = build_assignments(sources, secondaries, mode="mixed", manual_assignments=manual)
        self.assertEqual(result["v1.mp4"], "s1.mp4")
        self.assertIn(result["v0.mp4"], secondaries)
        self.assertIn(result["v2.mp4"], secondaries)

    def test_deterministic_with_rng(self):
        import random
        rng = random.Random(42)
        sources = ["v0.mp4", "v1.mp4"]
        secondaries = ["s0.mp4", "s1.mp4", "s2.mp4"]
        result = build_assignments(sources, secondaries, mode="random", rng=rng)
        rng2 = random.Random(42)
        result2 = build_assignments(sources, secondaries, mode="random", rng=rng2)
        self.assertEqual(result, result2)


class TestDisplayName(unittest.TestCase):
    def test_short_name(self):
        self.assertEqual(display_name("video.mp4"), "video.mp4")

    def test_long_name(self):
        name = display_name("a" * 30 + ".mp4", max_len=26)
        self.assertTrue(name.endswith(".mp4"))
        self.assertLessEqual(len(name), 26)

    def test_custom_max_len(self):
        name = display_name("hello_world.mp4", max_len=10)
        self.assertTrue(name.endswith(".mp4"))
        self.assertLessEqual(len(name), 10)


class TestSafeOutputPath(unittest.TestCase):
    def test_basic(self):
        result = safe_output_path("/tmp/out", "/path/to/video.mp4")
        self.assertTrue(result.endswith("_edited.mp4"))

    def test_no_collision(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            reserved: set[str] = set()
            p1 = safe_output_path(td, "v.mp4", reserved)
            p2 = safe_output_path(td, "v.mp4", reserved)
            self.assertNotEqual(p1, p2)
            self.assertTrue(p2.endswith("_edited_2.mp4"))


if __name__ == "__main__":
    unittest.main()
