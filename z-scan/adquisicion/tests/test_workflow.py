"""End-to-end checks without connecting laboratory hardware."""

import csv
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from dataclasses import asdict
from pathlib import Path

import numpy as np
from PIL import Image

from zscan.analysis import Roi
from zscan.camera import SimulatedCamera
from zscan.models import Frame
from zscan.stage import SimulatedStage
from zscan.storage import SessionStore
from zscan.workflow import MeasurementWorkflow, ScanPlan, ScanStopped, observed_extrema


class WorkflowTests(unittest.TestCase):
    def make_workflow(self, root: Path, progress=None, *, save_png=False):
        camera = SimulatedCamera(seed=42)
        stage = SimulatedStage(speed_mm_per_second=200)
        camera.open()
        stage.open()
        stage.home()
        store = SessionStore(root, {"sample": "test", "wavelength_nm": 532}, save_png=save_png)
        workflow = MeasurementWorkflow(camera, stage, store, Roi(315, 235, 10, 10), progress)
        return camera, stage, store, workflow

    def test_background_reference_z_and_two_aperture_scan_are_saved(self):
        with tempfile.TemporaryDirectory(prefix="zscan_test_") as directory:
            camera, stage, store, workflow = self.make_workflow(Path(directory))
            try:
                background = workflow.capture_background(3)
                self.assertEqual(background.shape, (480, 640))
                self.assertEqual(background.dtype, np.float64)
                _frame, reference, reference_status = workflow.capture_reference(
                    20.0, settle_seconds=0
                )
                self.assertGreater(reference.oa, 0)
                self.assertGreater(reference.ca, 0)
                self.assertAlmostEqual(reference_status.position_mm, 20.0)

                plan = ScanPlan(24.0, 26.0, 2, 2, 0)
                store.update_metadata(scan_plan=asdict(plan))
                points = workflow.run(plan)
                store.finalize("complete")

                manifest = json.loads((store.session_dir / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["status"], "complete")
                self.assertEqual(manifest["background"]["frame_count"], 3)
                self.assertEqual(manifest["reference"]["z_commanded_mm"], 20.0)
                self.assertEqual(manifest["reference"]["z_actual_mm"], 20.0)
                self.assertEqual(manifest["frame_count"], 4)
                self.assertEqual(manifest["point_count"], 2)
                self.assertEqual(len(list((store.session_dir / "raw").glob("*.npy"))), 4)
                self.assertFalse(manifest["image_exports"]["png"])
                self.assertFalse((store.session_dir / "png").exists())
                self.assertEqual(len(points), 2)
                self.assertTrue(all(np.isfinite(p.normalized.t_oa) for p in points))
                self.assertTrue(all(np.isfinite(p.normalized.t_ca) for p in points))
                self.assertTrue(all(np.isclose(p.normalized.t_ca, p.metrics.ca / reference.oa)
                                    for p in points))
                self.assertTrue(all(np.isclose(p.normalized.ratio, p.metrics.ca / p.metrics.oa)
                                    for p in points))
                self.assertGreaterEqual(observed_extrema(points)["ca"]["peak_to_valley"], 0)
                with (store.session_dir / "points.csv").open(newline="", encoding="utf-8") as handle:
                    rows = list(csv.DictReader(handle))
                self.assertEqual(len(rows), 2)
                self.assertEqual(float(rows[0]["z_commanded_mm"]), 24.0)
                self.assertEqual(float(rows[1]["z_actual_mm"]), 26.0)
            finally:
                camera.close()
                stage.close()

    def test_optional_png_exports_calibration_and_scan_frames_as_uint16(self):
        with tempfile.TemporaryDirectory(prefix="zscan_png_test_") as directory:
            camera, stage, store, workflow = self.make_workflow(Path(directory), save_png=True)
            try:
                background = workflow.capture_background(3)
                reference_frame, _metrics, _status = workflow.capture_reference(
                    20.0, settle_seconds=0
                )
                workflow.run(ScanPlan(24.0, 25.0, 2, 1, 0))
                store.finalize("complete")

                manifest = json.loads((store.session_dir / "manifest.json").read_text(encoding="utf-8"))
                self.assertTrue(manifest["image_exports"]["png"])
                for image_name, expected in (
                    ("background.png", np.rint(background).astype(np.uint16)),
                    ("reference.png", reference_frame.pixels),
                ):
                    with Image.open(store.session_dir / "png" / image_name) as image:
                        np.testing.assert_array_equal(np.asarray(image), expected)

                with (store.session_dir / "frames.csv").open(newline="", encoding="utf-8") as handle:
                    rows = list(csv.DictReader(handle))
                self.assertEqual(len(rows), 2)
                png_path = store.session_dir / rows[0]["png_path"]
                raw_path = store.session_dir / rows[0]["image_path"]
                self.assertTrue(png_path.is_file())
                with Image.open(png_path) as image:
                    np.testing.assert_array_equal(np.asarray(image), np.load(raw_path))
            finally:
                camera.close()
                stage.close()

    def test_stop_keeps_completed_points(self):
        with tempfile.TemporaryDirectory(prefix="zscan_test_") as directory:
            stop = threading.Event()

            def progress(kind, _value):
                if kind == "point":
                    stop.set()

            camera, stage, store, workflow = self.make_workflow(Path(directory), progress)
            try:
                workflow.capture_background(1)
                workflow.capture_reference(20.0, settle_seconds=0)
                with self.assertRaises(ScanStopped):
                    workflow.run(ScanPlan(21.0, 23.0, 3, 1, 0), stop)
                store.finalize("stopped")
                manifest = json.loads((store.session_dir / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["status"], "stopped")
                self.assertEqual(manifest["point_count"], 1)
                self.assertEqual(manifest["frame_count"], 1)
            finally:
                camera.close()
                stage.close()

    def test_stop_during_reference_does_not_save_invalid_reference(self):
        with tempfile.TemporaryDirectory(prefix="zscan_test_") as directory:
            camera, stage, store, workflow = self.make_workflow(Path(directory))
            stop = threading.Event()
            try:
                workflow.capture_background(1)
                timer = threading.Timer(0.15, stop.set)
                timer.start()
                try:
                    with self.assertRaises(ScanStopped):
                        workflow.capture_reference(20.0, settle_seconds=0.5,
                                                   stop_event=stop)
                finally:
                    timer.join(timeout=1)
                self.assertFalse((store.session_dir / "reference.npy").exists())
                store.finalize("emergency")
            finally:
                camera.close()
                stage.close()

    def test_saturation_never_stops_scan_and_preserves_raw_diagnostics(self):
        for saturated_reference in (True, False):
            with self.subTest(saturated_reference=saturated_reference):
                with tempfile.TemporaryDirectory(prefix="zscan_sat_test_") as directory:
                    camera, stage, store, workflow = self.make_workflow(Path(directory))
                    try:
                        workflow.capture_background(1)
                        reference = camera.capture()
                        saturated = Frame(np.full_like(reference.pixels, 1023),
                                          reference.captured_at, reference.settings)
                        plan = ScanPlan(20, 21, 2, 2, 0)
                        if not saturated_reference:
                            workflow.capture_reference(20.0, settle_seconds=0)
                        with patch.object(camera, "capture", return_value=saturated):
                            if saturated_reference:
                                workflow.capture_reference(20, settle_seconds=0)
                            points = workflow.run(plan)
                            self.assertEqual(len(points), 2)
                            self.assertTrue(all(p.metrics.saturation_fraction == 1 for p in points))
                            self.assertEqual(store.manifest["frame_count"], 4)
                        with (store.session_dir / "frames.csv").open(newline="", encoding="utf-8") as handle:
                            rows = list(csv.DictReader(handle))
                        self.assertEqual(len(rows), 4)
                        self.assertTrue(all(float(row["saturation_fraction"]) == 1 for row in rows))
                        self.assertTrue(all(float(row["raw_peak"]) == 1023 for row in rows))
                    finally:
                        camera.close()
                        stage.close()


if __name__ == "__main__":
    unittest.main()
