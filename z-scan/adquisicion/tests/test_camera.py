"""Regression checks for discovery and reconnecting within one SDK session."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from zscan import camera as camera_module
from zscan.models import CameraSettings


class CameraSdkLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.device = MagicMock()
        self.device.model = "CS165CU"
        self.device.serial_number = "29981"
        self.device.sensor_width_pixels = 1440
        self.device.sensor_height_pixels = 1080
        self.device.is_armed = False
        self.device.__enter__.return_value = self.device
        self.sdk = MagicMock()
        self.sdk.discover_available_cameras.return_value = ["29981"]
        self.sdk.open_camera.return_value = self.device
        self.sdk_factory = MagicMock(return_value=self.sdk)
        settings = CameraSettings("29981", "CS165CU", 1440, 1080, 10, 50.0, 0.0)
        patches = (
            patch.object(camera_module, "_SHARED_SDK", None),
            patch.object(camera_module, "_ACTIVE_ADAPTER", None),
            patch.object(camera_module, "_sdk_types", return_value=(
                self.sdk_factory, SimpleNamespace(SOFTWARE_TRIGGERED=0))),
            patch.object(camera_module.ThorlabsCamera, "_set_controls_unarmed",
                         return_value=settings),
        )
        for mocked in patches:
            mocked.start()
            self.addCleanup(mocked.stop)
        self.addCleanup(camera_module._shutdown_sdk)

    def test_search_connect_disconnect_and_reconnect_keep_sdk_alive(self) -> None:
        for _ in range(2):
            self.assertEqual(camera_module.discover_thorlabs_cameras()[0].serial,
                             "29981")
        for _ in range(2):
            camera = camera_module.ThorlabsCamera()
            self.assertEqual(camera.open("29981").serial, "29981")
            camera.close()
        self.sdk_factory.assert_called_once_with()
        self.sdk.dispose.assert_not_called()
        self.assertEqual(self.device.dispose.call_count, 2)

    def test_open_failure_can_be_retried_without_reinitializing_sdk(self) -> None:
        self.sdk.open_camera.side_effect = [RuntimeError("camera busy"), self.device]
        camera = camera_module.ThorlabsCamera()
        with self.assertRaises(camera_module.CameraError):
            camera.open("29981")
        self.assertIsNone(camera_module._ACTIVE_ADAPTER)
        self.sdk.dispose.assert_not_called()
        self.assertEqual(camera.open("29981").serial, "29981")
        self.sdk_factory.assert_called_once_with()

    def test_search_does_not_reopen_connected_camera(self) -> None:
        camera = camera_module.ThorlabsCamera()
        camera.open("29981")
        self.sdk.open_camera.reset_mock()
        self.assertEqual(camera_module.discover_thorlabs_cameras()[0].model,
                         "CS165CU")
        self.sdk.open_camera.assert_not_called()

    def test_shutdown_closes_camera_before_sdk_and_is_idempotent(self) -> None:
        order = MagicMock()
        order.attach_mock(self.device.dispose, "camera_close")
        order.attach_mock(self.sdk.dispose, "sdk_close")
        camera = camera_module.ThorlabsCamera()
        camera.open("29981")
        camera_module._shutdown_sdk()
        camera_module._shutdown_sdk()
        self.assertEqual([call[0] for call in order.mock_calls],
                         ["camera_close", "sdk_close"])
        self.assertIsNone(camera_module._ACTIVE_ADAPTER)
        self.assertIsNone(camera_module._SHARED_SDK)

    def test_typed_serial_is_discovered_before_native_open(self) -> None:
        order = MagicMock()
        order.attach_mock(self.sdk.discover_available_cameras, "discover")
        order.attach_mock(self.sdk.open_camera, "open")
        camera_module.ThorlabsCamera().open("29981")
        self.assertEqual([call[0] for call in order.mock_calls[:2]], ["discover", "open"])

    def test_unavailable_camera_has_actionable_error_without_native_open(self) -> None:
        self.sdk.discover_available_cameras.return_value = []
        with self.assertRaisesRegex(camera_module.CameraError, "search devices again"):
            camera_module.ThorlabsCamera().open("29981")
        self.sdk.open_camera.assert_not_called()

    def test_supported_long_exposure_extends_poll_timeout(self) -> None:
        camera = camera_module.ThorlabsCamera()
        camera.open("29981")
        camera.settings = replace(camera.settings, exposure_ms=12000)
        self.device.get_pending_frame_or_null.return_value = None
        with self.assertRaises(TimeoutError):
            camera.capture(timeout_seconds=5)
        self.assertGreaterEqual(self.device.image_poll_timeout_ms, 13000)


if __name__ == "__main__":
    unittest.main()
