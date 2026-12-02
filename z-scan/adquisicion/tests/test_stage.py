"""Hardware-free checks for the stage safety contract."""

import threading
import time
import unittest
from unittest.mock import MagicMock

from zscan.stage import SimulatedStage, XaLinearStage, _DeviceInfo, _XaSdk


class XaStatusAndCleanupTests(unittest.TestCase):
    def stage_with_bits(self, bits):
        stage = XaLinearStage()
        stage._sdk = MagicMock()
        stage._handle = 7
        stage._serial = "27254040"
        stage._sdk.read_status.return_value = (11.56, bits)
        return stage

    def test_pending_homing_does_not_start_another_home(self):
        stage = self.stage_with_bits(0x90100303)
        status = stage.status()
        self.assertTrue(status.moving)
        self.assertFalse(status.faulted)
        self.assertIn("homing", status.details)
        with self.assertRaisesRegex(RuntimeError, "Cannot home:.*homing"):
            stage.home()
        stage._sdk.home_start.assert_not_called()

    def test_information_bits_and_real_faults(self):
        stage = self.stage_with_bits(0x90100500)
        stage._homed_this_session = True
        self.assertTrue(stage.status().homed)
        self.assertFalse(stage.status().moving)
        self.assertFalse(stage.status().faulted)
        for bit in (0x4000, 0x10000, 0x20000, 0x2000000, 0x40000000):
            stage._sdk.read_status.return_value = (10.0, 0x90100500 | bit)
            self.assertTrue(stage.status().faulted)
            self.assertFalse(stage.status().homed)

    def test_stop_timeout_cannot_skip_close_or_shutdown(self):
        stage = self.stage_with_bits(0x90100303)
        sdk = stage._sdk
        sdk.stop.side_effect = TimeoutError("STOP timeout")
        with self.assertRaisesRegex(RuntimeError, "Stop could not be confirmed"):
            stage.close()
        sdk.close_device.assert_called_once_with(7)
        sdk.shutdown.assert_called_once()
        self.assertIsNone(stage._sdk)
        self.assertIsNone(stage._handle)
        stage.close()
        sdk.close_device.assert_called_once()

    def test_close_failure_cannot_skip_shutdown(self):
        stage = self.stage_with_bits(0x90100100)
        sdk = stage._sdk
        sdk.close_device.side_effect = RuntimeError("transport lost")
        with self.assertRaisesRegex(RuntimeError, "Close failed"):
            stage.close()
        sdk.shutdown.assert_called_once()
        sdk.stop.assert_not_called()


class XaProductValidationTests(unittest.TestCase):
    def make_sdk(self, model: bytes, unit: int = 1, movement: int = 1) -> _XaSdk:
        sdk = _XaSdk.__new__(_XaSdk)
        sdk._lock = threading.RLock()
        sdk._dll = MagicMock()

        def open_device(serial, transport, mode, handle):
            handle._obj.value = 7
            return 0

        def product_info(handle, product):
            product._obj.productName = model
            product._obj.partNumber = model
            product._obj.movementType = movement
            product._obj.unitType = unit
            product._obj.minPosition = 0.0
            product._obj.maxPosition = 50.0
            return 0

        sdk._dll.TLMC_Open.side_effect = open_device
        sdk._dll.TLMC_LoadParams.return_value = 0
        sdk._dll.TLMC_GetConnectedProductInfo.side_effect = product_info
        sdk._dll.TLMC_SetEnableState.return_value = 0
        return sdk

    def test_accepts_vendor_model_with_and_without_hyphen(self) -> None:
        for model in (b"MTS50Z8", b"MTS50-Z8"):
            with self.subTest(model=model):
                sdk = self.make_sdk(model)
                handle, product = sdk.open(_DeviceInfo(device=b"27254040"))
                self.assertEqual(handle, 7)
                self.assertEqual(product.maxPosition, 50.0)
                sdk._dll.TLMC_SetEnableState.assert_called_once()
                # Connecting must never trigger motion or persist controller settings.
                sdk._dll.TLMC_Home.assert_not_called()
                sdk._dll.TLMC_Move.assert_not_called()
                sdk._dll.TLMC_SetSetting.assert_not_called()
                sdk._dll.TLMC_PersistParams.assert_not_called()

    def test_rejects_other_models_and_invalid_unit_or_movement_before_enable(self) -> None:
        for model, unit, movement in ((b"MTS25Z8", 1, 1), (b"MTS50Z81", 1, 1),
                                     (b"MTS50Z8", 2, 1), (b"MTS50Z8", 1, 2)):
            with self.subTest(model=model, unit=unit, movement=movement):
                sdk = self.make_sdk(model, unit, movement)
                with self.assertRaises(RuntimeError):
                    sdk.open(_DeviceInfo(device=b"27254040"))
                sdk._dll.TLMC_SetEnableState.assert_not_called()
                sdk._dll.TLMC_Close.assert_called_once()


class SimulatedStageTests(unittest.TestCase):
    def test_home_limits_and_emergency_stop(self) -> None:
        stage = SimulatedStage()
        stage.open()
        with self.assertRaises(RuntimeError):
            stage.move_to(10)
        self.assertTrue(stage.home().homed)
        result = stage.move_to(10)
        self.assertAlmostEqual(result.position_mm, 10)
        with self.assertRaises(ValueError):
            stage.move_to(50.1)
        stage.stop(immediate=True)
        self.assertFalse(stage.status().homed)
        with self.assertRaises(RuntimeError):
            stage.move_to(11)
        stage.close()

    def test_cancel_stops_motion_and_requires_rehome(self) -> None:
        stage = SimulatedStage(speed_mm_per_second=1)
        stage.open()
        stage.home()
        cancel = threading.Event()
        failures: list[BaseException] = []

        def move() -> None:
            try:
                stage.move_to(20, cancel_event=cancel)
            except BaseException as exc:
                failures.append(exc)

        worker = threading.Thread(target=move)
        worker.start()
        deadline = time.monotonic() + 1
        while not stage.status().moving and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(stage.status().moving)
        cancel.set()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(failures[0], InterruptedError)
        self.assertFalse(stage.status().moving)
        self.assertFalse(stage.status().homed)
        stage.close()


if __name__ == "__main__":
    unittest.main()
