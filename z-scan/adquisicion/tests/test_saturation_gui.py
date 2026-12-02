"""Raw saturation alerts through the production Tk UI, with simulated devices."""

import csv
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import numpy as np

from tests import test_gui as support
from zscan.models import Frame


class SaturationUiTests(unittest.TestCase):
    setUp = support.PreparationUiTests.setUp
    wait_idle = support.PreparationUiTests.wait_idle
    background = support.PreparationUiTests.background
    reference = support.PreparationUiTests.reference

    def tearDown(self):
        # Theme tests queue Matplotlib draw_idle callbacks on its own canvas.
        # Let those render before the shared fixture destroys this Tk instance.
        self.app.update_idletasks()
        support.PreparationUiTests.tearDown(self)

    def frame(self, *, clipped=False):
        settings = self.app.camera_settings
        raw = np.full((settings.height, settings.width), 100, dtype=np.uint16)
        if clipped:
            raw[0, 0] = (1 << settings.bit_depth) - 1  # Outside the CA ROI.
        return Frame(raw, datetime.now(timezone.utc), settings)

    def test_one_clipped_pixel_is_red_without_stopping_and_recovers(self):
        frame = self.frame(clipped=True)
        self.app._show_frame(frame)
        self.assertEqual(self.app.saturation_label.cget("style"), "Saturation.Alert.TLabel")
        self.assertIn("SATURATION: 1 px", self.app.saturation_var.get())
        self.assertIn("1023 / 1023", self.app.saturation_var.get())
        self.assertIn("measurement continues", self.app.saturation_var.get())
        self.assertFalse(self.app.stop_event.is_set())
        # Theme changes and another image source must not hide sensor saturation.
        for theme in ("Light", "Dark"):
            self.app.theme_var.set(theme)
            self.app._apply_theme()
            self.app._select_source("Reference")
            self.assertEqual(self.app.saturation_label.cget("style"), "Saturation.Alert.TLabel")
        self.app._show_frame(self.frame())
        self.assertEqual(self.app.saturation_label.cget("style"), "Saturation.Clear.TLabel")
        self.app._latest_frame = None
        self.app._update_controls()
        self.assertEqual(self.app.saturation_label.cget("style"), "Saturation.Wait.TLabel")

    def test_display_stretch_is_not_sensor_saturation(self):
        frame = self.frame()
        frame.pixels[0, 0] = 200
        self.app.autoscale_var.set(True)
        self.app._show_frame(frame)
        self.assertEqual(self.app.saturation_label.cget("style"), "Saturation.Clear.TLabel")
        self.assertIn("0 px", self.app.saturation_var.get())
        self.assertEqual(np.max(np.asarray(self.app._display_image(frame.pixels))), 255)
        self.assertEqual(self.app._latest_frame.pixels[0, 0], 200)

    def test_subtracted_reference_retains_raw_clipping_warning(self):
        frame = self.frame(clipped=True)
        self.app._reference_frame = frame
        self.app._background_image = np.full(frame.pixels.shape, 50, dtype=np.float64)
        self.app._show_frame(self.frame())  # Healthy latest camera image.
        self.app._select_source("Reference − background")
        self.assertIn("SATURATED RAW", self.app.image_detail_var.get())
        self.assertIn("1 px; limit 1023", self.app.image_detail_var.get())
        self.assertEqual(self.app.image_detail_label.cget("style"), "SaturatedImage.TLabel")
        self.assertEqual(self.app.full_image_detail_label.cget("style"), "SaturatedImage.TLabel")
        self.assertEqual(self.app.saturation_label.cget("style"), "Saturation.Clear.TLabel")

    def test_saturated_reference_and_scan_finish_with_warning_and_saved_counts(self):
        self.background()
        self.app._home()
        self.wait_idle()
        frame = self.frame(clipped=True)
        self.app.start_var.set("1")
        self.app.stop_var.set("2")
        self.app.points_var.set("2")
        self.app.frames_var.set("2")
        self.app.settle_var.set("0")
        with (patch.object(self.app.camera, "capture", return_value=frame),
              patch("zscan.gui.messagebox.askokcancel", return_value=True),
              patch("zscan.gui.messagebox.showerror") as error):
            self.reference()
            self.app._start_scan()
            self.wait_idle()
        error.assert_not_called()
        self.assertEqual(len(self.app._points), 2)
        self.assertFalse(self.app.scan_active)
        self.assertFalse(self.app.stop_event.is_set())
        self.assertIsNotNone(self.app.camera.settings)
        self.assertEqual(self.app.saturation_label.cget("style"), "Saturation.Alert.TLabel")
        path = self.app.store.session_dir
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "complete")
        self.assertIn("warn_only", manifest["metadata"]["saturation_policy"])
        with (path / "frames.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(int(row["saturated_pixels"]) == 1 for row in rows))
        self.assertTrue(all(float(row["raw_peak"]) == 1023 for row in rows))
        self.assertEqual(len(self.app.ax_saturation.collections), 1)  # Red plot markers.


if __name__ == "__main__":
    unittest.main()
