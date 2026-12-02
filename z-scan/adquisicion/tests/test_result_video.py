"""Video uses ordered existing images and leaves original files untouched."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from zscan.result_video import result_figures, create_result_video


@unittest.skipUnless(importlib.util.find_spec("cv2"), "OpenCV required for video encoding")
class ResultVideoTests(unittest.TestCase):
    def test_chronological_frames_and_unique_output(self):
        import cv2
        with tempfile.TemporaryDirectory(prefix="igor_video_test_") as directory:
            root = Path(directory)
            for name, session, color in (("Z", "zscan_20261101_120000", (240, 20, 20)),
                                          ("A", "zscan_20261102_120000", (20, 20, 240))):
                folder = root / "batch" / name
                folder.mkdir(parents=True)
                Image.new("RGB", (80, 60), color).save(folder / "transmitancia_vs_z.png")
                (folder / "roi_analisis.json").write_text(json.dumps({"session": session}), encoding="utf-8")
            figures = result_figures(root / "batch")
            self.assertEqual([f["folder"] for f in figures], ["Z", "A"])
            before = [Path(f["path"]).read_bytes() for f in figures]
            video, metadata = create_result_video(figures, root / "outputs", seconds_per_image=0.2,
                                                   fps=10, size=(320, 240), progress=lambda _: None)
            self.assertEqual(metadata["image_count"], 2)
            self.assertAlmostEqual(metadata["duration_seconds"], 0.4)
            capture = cv2.VideoCapture(str(video))
            self.assertEqual(round(capture.get(cv2.CAP_PROP_FRAME_COUNT)), 4)
            ok, first = capture.read()
            self.assertTrue(ok)
            capture.set(cv2.CAP_PROP_POS_FRAMES, 2)
            ok, second = capture.read()
            capture.release()
            self.assertTrue(ok)
            self.assertGreater(first[120, 160, 2], first[120, 160, 0])
            self.assertGreater(second[120, 160, 0], second[120, 160, 2])
            self.assertEqual(before, [Path(f["path"]).read_bytes() for f in figures])
            second_video, _ = create_result_video(figures, root / "outputs", seconds_per_image=0.1,
                                                    fps=10, size=(320, 240), progress=lambda _: None)
            self.assertNotEqual(video.parent, second_video.parent)

    def test_requires_at_least_two_images(self):
        with self.assertRaisesRegex(ValueError, "al menos dos"):
            create_result_video([], Path("."))
