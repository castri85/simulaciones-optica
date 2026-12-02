"""Restore device IDs without opening SDK handles or measurement folders."""

import os
import tempfile
import unittest
from pathlib import Path

from zscan.preferences import load_preferences, save_preferences
from zscan.instance import SingleInstance
from zscan.gui import ZScanApp


class PreferencesTests(unittest.TestCase):
    def test_tdc001_driver_and_serial_restore_without_opening_devices(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "devices.json"
            save_preferences({"backend": "Hardware", "camera_serial": "29981",
                              "stage_serial": "83820076", "stage_backend": "TDC001 / APT",
                              "save_png": "true"}, path)
            app = ZScanApp(preferences_path=path)
            app.update()
            try:
                self.assertEqual(app.controller_var.get(), "TDC001 / APT")
                self.assertEqual(app.stage_serial_var.get(), "83820076")
                self.assertTrue(app.save_png_var.get())
                self.assertIsNone(app.stage)
                self.assertIsNone(app.camera)
                self.assertIsNone(app.store)
                app.controller_var.set("KDC101 / XA")
                app._controller_changed()
                self.assertEqual(app.stage_serial_var.get(), "")
                app.controller_var.set("TDC001 / APT")
                app._controller_changed()
                self.assertEqual(app.stage_serial_var.get(), "83820076")
            finally:
                app._on_close()

    def test_restored_hardware_selection_needs_no_search(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "devices.json"
            save_preferences({"backend": "Hardware", "camera_serial": "29981",
                              "stage_serial": "27254040"}, path)
            app = ZScanApp(preferences_path=path)
            app.update()
            try:
                self.assertEqual(app.backend_var.get(), "Hardware")
                self.assertEqual(app.controller_var.get(), "KDC101 / XA")
                self.assertEqual(app.camera_serial_var.get(), "29981")
                self.assertIn("27254040", app.stage_combo.cget("values"))
                self.assertIsNone(app.camera)
                self.assertIsNone(app.stage)
                self.assertIsNone(app.store)
                app.backend_var.set("Simulation")
                app._backend_changed()
                app.backend_var.set("Hardware")
                app._backend_changed()
                self.assertEqual(app.camera_serial_var.get(), "29981")
            finally:
                app._on_close()

    def test_bad_preferences_do_not_prevent_startup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "devices.json"
            for text in ("{", "[]", '{"backend":"invalid","camera_serial":42}'):
                path.write_text(text)
                self.assertEqual(load_preferences(path), {})

    @unittest.skipUnless(os.name == "nt", "Windows named mutex")
    def test_single_instance_lock_and_release(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with SingleInstance(root) as first:
                self.assertTrue(first.acquired)
                with SingleInstance(root) as second:
                    self.assertFalse(second.acquired)
            with SingleInstance(root) as third:
                self.assertTrue(third.acquired)
