"""Preparation regressions using the real Tk interface with simulated devices."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch, MagicMock

from zscan.gui import ZScanApp
from zscan.camera import SimulatedCamera
from zscan.apt import Tdc001Stage, AptTdcDevice
from tests.test_apt import FakeController


class TdcPreparationUiTests(unittest.TestCase):
    def test_hardware_route_captures_here_and_records_tdc001_driver(self):
        with tempfile.TemporaryDirectory() as directory:
            app = ZScanApp(preferences_path=Path(directory) / "devices.json")
            app.update()
            app.output_var.set(directory)
            app.dark_count_var.set("2")
            transport = FakeController()
            stage = Tdc001Stage(device_factory=lambda: AptTdcDevice(transport))
            def wait():
                deadline = time.monotonic() + 10
                while app.busy is not None and time.monotonic() < deadline:
                    app.update()
                    time.sleep(.01)
                self.assertIsNone(app.busy)
            try:
                app.backend_var.set("Hardware")
                app._backend_changed()
                app.camera_serial_var.set("SIM-CS165CU-001")
                self.assertEqual(app.stage_serial_var.get(), "83820076")
                with patch("zscan.gui.ThorlabsCamera", return_value=SimulatedCamera()), \
                     patch("zscan.gui.Tdc001Stage", return_value=stage):
                    app._connect()
                    wait()
                self.assertIsNotNone(app.camera, app.status_var.get())
                app._stop_preview()
                app._capture_background()
                wait()
                self.assertIsNotNone(app.workflow, app.status_var.get())
                app._capture_reference()
                wait()
                self.assertIsNotNone(app.workflow.reference_frame)
                self.assertEqual(app.store.manifest["reference"]["z_actual_mm"], 2.0)
                self.assertEqual(app.store.manifest["metadata"]["stage_backend"], "TDC001 / APT")
                self.assertEqual(app.store.manifest["metadata"]["stage_serial"], "83820076")
                self.assertEqual(transport.sent, [], "Stationary calibration must not enable/home/move")
            finally:
                app._on_close()
            self.assertEqual(transport.closed, 1)


class PreparationUiTests(unittest.TestCase):
    def setUp(self):
        self.output = tempfile.TemporaryDirectory(prefix="zscan_ui_test_")
        self.app = ZScanApp(preferences_path=Path(self.output.name) / "devices.json")
        self.app.geometry("1180x760")
        self.app.output_var.set(self.output.name)
        self.app.dark_count_var.set("2")
        self.app.update()
        self.app._connect()
        self.wait_idle()

    def tearDown(self):
        self.app._on_close()
        self.output.cleanup()

    def wait_idle(self):
        deadline = time.monotonic() + 10
        while self.app.busy is not None and time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.01)
        self.app.update()
        self.assertIsNone(self.app.busy, "An operation did not finish")

    def background(self):
        self.app._capture_background()
        self.wait_idle()
        self.assertIsNotNone(self.app.workflow.background)

    def reference(self):
        self.app._capture_reference()
        self.wait_idle()
        self.assertIsNotNone(self.app.workflow.reference_frame)

    def test_video_does_not_disable_reference_and_capture_does_not_move(self):
        self.background()
        self.assertFalse(self.app.stage_status.homed)
        self.app._start_preview()
        self.app._preview_tick()
        self.assertIsNone(self.app.busy)
        self.assertEqual(str(self.app.reference_button.cget("state")), "normal")
        with patch.object(self.app.stage, "move_to", side_effect=AssertionError("Must not move")):
            self.reference()
        manifest = self.app.store.manifest
        self.assertEqual(manifest["reference"]["z_actual_mm"], 0.0)
        self.assertEqual(manifest["reference"]["capture_mode"], "current_position")
        self.assertEqual(manifest["metadata"]["wavelength_nm"], None)
        self.assertEqual(self.app.image_source_var.get(), "Reference")
        self.assertTrue(self.app.reference_thumb.cget("image"))

    def test_retake_reference_and_roi_change_preserve_previous_files(self):
        self.background()
        self.reference()
        first = self.app.store.session_dir
        self.reference()
        second = self.app.store.session_dir
        self.assertNotEqual(first, second)
        self.assertTrue((first / "reference.npy").exists())
        self.assertEqual(self.app.store.manifest["metadata"]["background_reused_from"], str(first))
        self.app.roi_x_var.set("310")
        self.app._apply_roi()
        self.assertTrue((second / "reference.npy").exists())
        self.assertIsNone(self.app.workflow.reference_frame)
        self.assertEqual(self.app.workflow.roi.x, 310)
        self.assertTrue((self.app.store.session_dir / "background.npy").exists())

    def test_camera_adjustment_invalidates_calibration_but_keeps_saved_images(self):
        self.background()
        self.reference()
        previous = self.app.store.session_dir
        self.app.exposure_var.set("20")
        self.app._apply_camera()
        self.wait_idle()
        self.assertEqual(self.app.camera_settings.exposure_ms, 20)
        self.assertIsNone(self.app.workflow)
        self.assertIsNone(self.app._background_image)
        self.assertIsNone(self.app._reference_frame)
        self.assertTrue((previous / "background.npy").exists())
        manifest = json.loads((previous / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "camera_changed")

    def test_reference_movement_mode_explains_home_requirement(self):
        self.background()
        self.app.reference_move_var.set(True)
        self.app._update_controls()
        self.assertEqual(str(self.app.reference_button.cget("state")), "disabled")
        self.assertIn("uncheck movement", self.app.reference_hint_var.get())
        self.app.reference_move_var.set(False)
        self.app._update_controls()
        self.assertEqual(str(self.app.reference_button.cget("state")), "normal")

    def test_invalid_exposure_keeps_camera_and_calibration_available(self):
        self.background()
        previous = self.app.store
        self.app.exposure_var.set("0")
        self.app._apply_camera()
        self.assertIsNone(self.app.busy)
        self.assertIsNotNone(self.app.camera.settings)
        self.assertIs(self.app.store, previous)
        self.assertIn("camera-reported range", self.app.status_var.get())

    def test_homing_retains_background_and_only_archives_preexisting_reference(self):
        self.background()
        first = self.app.store.session_dir
        self.app._home()
        self.wait_idle()
        self.assertEqual(self.app.store.session_dir, first)
        self.reference()
        self.app._home()
        self.wait_idle()
        self.assertNotEqual(self.app.store.session_dir, first)
        self.assertTrue((first / "reference.npy").exists())
        self.assertIsNotNone(self.app.workflow.background)
        self.assertIsNone(self.app.workflow.reference_frame)


    def test_reference_error_closes_devices_and_manifest_before_dialog(self):
        self.background()
        path = self.app.store.session_dir
        camera, stage = self.app.camera, self.app.stage
        def check_closed(*args, **kwargs):
            self.assertIsNone(camera.settings)
            self.assertIsNone(self.app.camera)
            with self.assertRaises(RuntimeError):
                stage.status()
            manifest = json.loads((path / "manifest.json").read_text())
            self.assertEqual(manifest["status"], "error")
            self.assertIn("camera timeout", manifest["error"])
        with patch.object(camera, "capture", side_effect=TimeoutError("camera timeout")), \
                patch("zscan.gui.messagebox.showerror", side_effect=check_closed) as dialog:
            self.app._capture_reference()
            self.wait_idle()
        dialog.assert_called_once()
        self.assertIsNone(self.app.workflow)
        self.assertFalse(self.app.preview_var.get())
        self.app._connect()
        self.wait_idle()
        self.background()
        self.reference()

    def test_home_error_and_close_error_still_close_other_device(self):
        self.background()
        camera, stage = self.app.camera, self.app.stage
        original_close = camera.close
        def close_then_fail():
            original_close()
            raise RuntimeError("native close warning")
        with patch.object(stage, "home", side_effect=RuntimeError("pending homing")), \
                patch.object(camera, "close", side_effect=close_then_fail), \
                patch("zscan.gui.messagebox.showerror") as dialog:
            self.app._home()
            self.wait_idle()
        with self.assertRaises(RuntimeError):
            stage.status()
        self.assertIsNone(self.app.stage)
        self.assertIn("pending homing", dialog.call_args.args[1])
        self.assertIn("native close warning", dialog.call_args.args[1])

    def test_preview_failure_cancels_queued_calls_and_releases_devices(self):
        self.background()
        self.app.preview_var.set(False)
        deadline = time.monotonic() + 5
        while self.app._preview_pending and time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.01)
        camera = self.app.camera
        queued = MagicMock()
        with patch.object(camera, "capture", side_effect=RuntimeError("video failure")), \
                patch("zscan.gui.messagebox.showerror") as dialog:
            self.app._start_preview()
            self.app._preview_tick()
            self.app._submit("queued position", queued, lambda result: None)
            deadline = time.monotonic() + 10
            while self.app.camera is not None and time.monotonic() < deadline:
                self.app.update()
                time.sleep(0.01)
            self.app.update()
        self.assertIsNone(self.app.camera)
        queued.assert_not_called()
        dialog.assert_called_once()

    def test_stage_poll_refreshes_stale_moving_state(self):
        self.background()
        stale = replace(self.app.stage.status(), moving=True, details="homing")
        self.app._show_stage_status(stale)
        self.app._update_controls()
        self.assertEqual(str(self.app.reference_button.cget("state")), "disabled")
        self.app._stage_status_tick()
        deadline = time.monotonic() + 5
        while self.app._stage_poll_pending and time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.01)
        self.assertFalse(self.app.stage_status.moving)
        self.assertEqual(str(self.app.reference_button.cget("state")), "normal")

    def test_repeated_connect_keeps_existing_devices(self):
        camera, stage = self.app.camera, self.app.stage
        self.app._connect()
        self.assertIs(self.app.camera, camera)
        self.assertIs(self.app.stage, stage)
        self.assertIsNone(self.app.busy)

    def test_stop_failure_closes_the_connection(self):
        self.background()
        stage = self.app.stage
        with patch.object(stage, "stop", side_effect=TimeoutError("STOP timeout")), \
                patch("zscan.gui.messagebox.showerror") as dialog:
            self.app._emergency_stop()
            deadline = time.monotonic() + 5
            while self.app.stage is not None and time.monotonic() < deadline:
                self.app.update()
                time.sleep(0.01)
            self.app.update()
        self.assertIsNone(self.app.stage)
        self.assertIsNone(self.app.camera)
        dialog.assert_called_once()

    def test_fault_reported_by_polling_closes_the_connection(self):
        self.background()
        stage = self.app.stage
        fault = replace(stage.status(), faulted=True, details="position error; status bits 0x00004000")
        with patch.object(stage, "status", return_value=fault), \
                patch("zscan.gui.messagebox.showerror") as dialog:
            self.app._stage_status_tick()
            deadline = time.monotonic() + 5
            while self.app.stage is not None and time.monotonic() < deadline:
                self.app.update()
                time.sleep(0.01)
            self.app.update()
        self.assertIsNone(self.app.stage)
        self.assertIn("position error", dialog.call_args.args[1])

    def test_replaced_reference_finalizes_previous_manifest(self):
        self.background()
        self.reference()
        previous = self.app.store
        self.reference()
        self.assertTrue(previous.closed)
        self.assertEqual(previous.manifest["status"], "reference_replaced")


if __name__ == "__main__":
    unittest.main()
