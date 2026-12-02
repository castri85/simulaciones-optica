"""Tests for the single-camera Z-scan measurement and session record."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from zscan.analysis import Roi, analyze, make_background, normalize, raw_saturation
from zscan.models import CameraSettings
from zscan.storage import SessionStore


class AnalysisTests(unittest.TestCase):
    def test_saturation_uses_adc_depth_not_uint16_storage(self):
        for bits in (8, 10, 12, 16):
            with self.subTest(bits=bits):
                limit = (1 << bits) - 1
                raw = np.array([[0, limit - 1], [limit, limit]], dtype=np.uint16)
                original = raw.copy()
                result = raw_saturation(raw, bits)
                self.assertEqual(result.level, limit)
                self.assertEqual(result.saturated_pixels, 2)
                self.assertEqual(result.fraction, 0.5)
                self.assertTrue(result.detected)
                np.testing.assert_array_equal(raw, original)

    def test_single_clipped_pixel_outside_roi_survives_dark_subtraction(self):
        raw = np.full((1080, 1440), 20, dtype=np.uint16)
        raw[-1, -1] = 1023
        dark = np.full(raw.shape, 20, dtype=np.uint16)
        metrics = analyze(raw, dark, Roi(0, 0, 10, 10), 10)
        result = raw_saturation(raw, 10)
        self.assertEqual(metrics.saturated_pixels, 1)
        self.assertEqual(metrics.saturation_fraction, 1 / raw.size)
        self.assertTrue(result.detected)
        self.assertLess(result.fraction, 0.001)
        self.assertEqual(metrics.corrected_peak, 1003)
        self.assertEqual(metrics.ca, 0)

    def test_saturation_rejects_invalid_images_and_bit_depth(self):
        for bits in (0, 33, 10.5):
            with self.subTest(bits=bits), self.assertRaises(ValueError):
                raw_saturation(np.ones((2, 2)), bits)
        for image in (np.empty((0, 2)), np.ones((2, 2, 3)),
                      np.array([[float("nan")]])):
            with self.assertRaises(ValueError):
                raw_saturation(image, 10)
        self.assertFalse(raw_saturation(np.full((2, 2), 1022), 10).detected)

    def test_dark_median_signed_subtraction_and_raw_saturation(self) -> None:
        dark = make_background(
            [
                np.full((2, 2), 10, dtype=np.uint16),
                np.full((2, 2), 10, dtype=np.uint16),
                np.full((2, 2), 100, dtype=np.uint16),
            ]
        )
        self.assertEqual(dark.dtype, np.float64)
        np.testing.assert_array_equal(dark, np.full((2, 2), 10))

        raw = np.array([[9, 11], [13, 1023]], dtype=np.uint16)
        metrics = analyze(raw, dark, Roi(0, 0, 1, 2), 10)
        self.assertEqual(metrics.oa, 1016.0)  # -1 + 1 + 3 + 1013
        self.assertEqual(metrics.ca, 2.0)  # -1 + 3; no clipping
        self.assertEqual(metrics.saturated_pixels, 1)
        self.assertEqual(metrics.saturation_fraction, 0.25)
        self.assertEqual((metrics.peak_x, metrics.peak_y), (1, 1))
        self.assertEqual(metrics.raw_peak, 1023.0)
        self.assertAlmostEqual(metrics.centroid_x, 1014 / 1017)
        self.assertAlmostEqual(metrics.centroid_y, 1016 / 1017)

    def test_both_signals_use_one_oa_reference_denominator(self) -> None:
        dark = np.full((2, 2), 10.0)
        roi = Roi(0, 0, 1, 2)
        reference = analyze(np.full((2, 2), 12, dtype=np.uint16), dark, roi, 10)
        measured = analyze(np.array([[12, 12], [14, 12]], dtype=np.uint16), dark, roi, 10)
        result = normalize(measured, reference)
        self.assertAlmostEqual(result.t_oa, 1.25)
        self.assertAlmostEqual(result.t_ca, 0.75)
        self.assertAlmostEqual(result.ratio, 0.6)
        self.assertAlmostEqual(normalize(reference, reference).t_ca, 0.5)

    def test_zero_ca_reference_does_not_block_oa_reference_scaling(self) -> None:
        dark = np.zeros((2, 2))
        roi = Roi(0, 0, 1, 1)
        reference = analyze(np.array([[0, 2], [2, 2]]), dark, roi, 10)
        measured = analyze(np.ones((2, 2)), dark, roi, 10)
        result = normalize(measured, reference)
        self.assertAlmostEqual(result.t_oa, 4 / 6)
        self.assertAlmostEqual(result.t_ca, 1 / 6)
        self.assertAlmostEqual(result.ratio, 1 / 4)

    def test_invalid_geometry_and_dark_reference_are_rejected(self) -> None:
        dark = np.zeros((2, 2))
        with self.assertRaises(ValueError):
            analyze(np.ones((2, 2)), dark, Roi(1, 1, 2, 2), 10)
        reference = analyze(np.zeros((2, 2)), dark, Roi(0, 0, 1, 1), 10)
        measured = analyze(np.ones((2, 2)), dark, Roi(0, 0, 1, 1), 10)
        with self.assertRaises(ValueError):
            normalize(measured, reference)


class SessionStoreTests(unittest.TestCase):
    def test_incremental_session_retains_reference_z_and_raw_frames(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = CameraSettings("camera-1", "CS165CU", 2, 2, 10, 50.0, 0.0)
            dark = make_background([np.full((2, 2), 10, dtype=np.uint16)] * 3)
            frame = np.full((2, 2), 12, dtype=np.uint16)
            metrics = analyze(frame, dark, Roi(0, 0, 1, 2), 10)
            normalized = normalize(metrics, metrics)
            recorded_at = datetime(2026, 10, 1, 15, 30, tzinfo=timezone.utc)

            store = SessionStore(root, {"camera_serial": "camera-1", "roi": {"x": 0}})
            other = SessionStore(root, {"camera_serial": "camera-1"})
            self.assertNotEqual(store.session_dir, other.session_dir)
            self.assertTrue((store.session_dir / "manifest.json").exists())
            store.save_background(dark, frame_count=3, settings=settings)
            store.save_reference(
                frame,
                z_commanded=20.0,
                z_actual=20.002,
                metrics=metrics,
                settings=settings,
                captured_at=recorded_at,
            )
            store.update_metadata(scan_plan={"start_mm": 1.0, "end_mm": 49.0})
            with self.assertRaises(ValueError):
                store.update_metadata(camera_serial="changed")

            saved = store.append_frame(
                frame,
                point_index=0,
                frame_index=0,
                z_commanded=1.0,
                z_actual=1.001,
                metrics=metrics,
                normalized=normalized,
                captured_at=recorded_at,
            )
            with self.assertRaises(FileExistsError):
                store.append_frame(
                    frame,
                    point_index=0,
                    frame_index=0,
                    z_commanded=1.0,
                    z_actual=1.001,
                    metrics=metrics,
                )
            store.append_point(
                point_index=0,
                z_commanded=1.0,
                z_actual=1.001,
                metrics=metrics,
                normalized=normalized,
                frame_count=1,
                oa_std=0.0,
                ca_std=0.0,
            )
            store.finalize("complete")

            np.testing.assert_array_equal(np.load(saved, allow_pickle=False), frame)
            np.testing.assert_array_equal(
                np.load(store.session_dir / "reference.npy", allow_pickle=False), frame
            )
            with (store.session_dir / "reference.json").open(encoding="utf-8") as handle:
                reference_record = json.load(handle)
            self.assertEqual(reference_record["z_commanded_mm"], 20.0)
            self.assertEqual(reference_record["z_actual_mm"], 20.002)
            self.assertEqual(reference_record["settings"]["model"], "CS165CU")

            with (store.session_dir / "frames.csv").open(encoding="utf-8", newline="") as handle:
                frames = list(csv.DictReader(handle))
            self.assertEqual(len(frames), 1)
            self.assertEqual(float(frames[0]["z_actual_mm"]), 1.001)
            self.assertEqual(float(frames[0]["t_oa"]), 1.0)
            with (store.session_dir / "points.csv").open(encoding="utf-8", newline="") as handle:
                points = list(csv.DictReader(handle))
            self.assertEqual(len(points), 1)
            self.assertEqual(float(points[0]["z_commanded_mm"]), 1.0)
            with (store.session_dir / "manifest.json").open(encoding="utf-8") as handle:
                manifest = json.load(handle)
            self.assertEqual(manifest["status"], "complete")
            self.assertEqual(manifest["frame_count"], 1)
            self.assertEqual(manifest["point_count"], 1)
            self.assertEqual(manifest["metadata"]["scan_plan"]["end_mm"], 49.0)


if __name__ == "__main__":
    unittest.main()
