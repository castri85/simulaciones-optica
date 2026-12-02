"""Raw CS165CU acquisition and a hardware-free camera for demonstrations.

The Thorlabs adapter uses the TLCamera Python SDK's single-frame software
trigger.  ``Frame.pixels`` is the untouched Bayer mosaic in uint16; no colour
processor, white balance, gamma, or 8-bit conversion is used for measurement.
"""

from __future__ import annotations

import atexit
import importlib
import math
import os
import struct
import threading
from datetime import datetime, timezone
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from .models import CameraControls, CameraDescriptor, CameraSettings, Frame


class CameraError(RuntimeError):
    """Camera connection, configuration, or acquisition failed."""


SIMULATED_SERIAL = "SIM-CS165CU-001"
_SDK_LOCK = threading.RLock()
_ACTIVE_ADAPTER: ThorlabsCamera | None = None
_SHARED_SDK: Any | None = None
_DLL_HANDLES: list[Any] = []
_DLL_PATHS: set[str] = set()


def _is_cs165cu(model: str) -> bool:
    return "CS165CU" in "".join(ch for ch in model.upper() if ch.isalnum())


def _prepare_native_libraries() -> None:
    """Make the supplied native Thorlabs DLLs visible to ctypes on Windows."""
    if os.name != "nt":
        return

    override = os.environ.get("THORLABS_TSI_DLL_DIR")
    candidates: list[Path] = []
    if override:
        specified = Path(override).expanduser()
        if not (specified / "thorlabs_tsi_camera_sdk.dll").is_file():
            raise CameraError(
                "THORLABS_TSI_DLL_DIR must contain thorlabs_tsi_camera_sdk.dll: "
                f"{specified}"
            )
        candidates.append(specified)

    christiano_root = Path(__file__).resolve().parents[5]
    native_root = (
        christiano_root
        / "SPR"
        / "NEW INTERFACE"
        / "Scientific Camera Interfaces"
        / "SDK"
        / "Native Toolkit"
        / "dlls"
    )
    folder = "Native_64_lib" if struct.calcsize("P") == 8 else "Native_32_lib"
    candidates.append(native_root / folder)

    for directory in candidates:
        if not (directory / "thorlabs_tsi_camera_sdk.dll").is_file():
            continue
        resolved = str(directory.resolve())
        if resolved in _DLL_PATHS:
            return
        if hasattr(os, "add_dll_directory"):
            _DLL_HANDLES.append(os.add_dll_directory(resolved))
        os.environ["PATH"] = resolved + os.pathsep + os.environ.get("PATH", "")
        _DLL_PATHS.add(resolved)
        return


def _sdk_types() -> tuple[Any, Any]:
    """Import only when real hardware is requested; simulation needs no SDK."""
    _prepare_native_libraries()
    try:
        module = importlib.import_module("thorlabs_tsi_sdk.tl_camera")
        enums = importlib.import_module("thorlabs_tsi_sdk.tl_camera_enums")
        return module.TLCameraSDK, enums.OPERATION_MODE
    except ImportError as exc:
        raise CameraError(
            "Thorlabs TLCamera Python SDK is not installed. Install the local "
            "thorlabs_tsi_camera_python_sdk_package.zip from Scientific Camera "
            "Interfaces/SDK/Python Toolkit, or use simulated mode."
        ) from exc


def _get_sdk(sdk_type: Any) -> Any:
    """Reuse one SDK until process exit; caller holds ``_SDK_LOCK``.

    Closing and reopening the installed native SDK in the same process makes
    camera open fail with error 1004 after discovery. Camera handles can still
    be closed and reopened while this SDK session stays alive.
    """
    global _SHARED_SDK
    if _SHARED_SDK is None:
        _SHARED_SDK = sdk_type()
    return _SHARED_SDK


def _shutdown_sdk() -> None:
    """Release the camera before the process-wide SDK at application exit."""
    global _SHARED_SDK
    with _SDK_LOCK:
        try:
            if _ACTIVE_ADAPTER is not None:
                _ACTIVE_ADAPTER.close()
        finally:
            sdk = _SHARED_SDK
            _SHARED_SDK = None
            if sdk is not None:
                sdk.dispose()


atexit.register(_shutdown_sdk)


def _list_from_sdk(sdk: Any, active: ThorlabsCamera | None = None) -> list[CameraDescriptor]:
    descriptors: list[CameraDescriptor] = []
    for serial in sdk.discover_available_cameras():
        if active is not None and serial == active.settings.serial:
            model = active.settings.model
        else:
            with sdk.open_camera(serial) as camera:
                model = camera.model
        descriptors.append(CameraDescriptor(serial=str(serial), model=str(model)))
    return descriptors


def discover_thorlabs_cameras() -> list[CameraDescriptor]:
    """Enumerate physical TLCamera devices and their reported models."""
    global _ACTIVE_ADAPTER
    sdk_type, _ = _sdk_types()
    with _SDK_LOCK:
        try:
            if _ACTIVE_ADAPTER is not None:
                return _list_from_sdk(_ACTIVE_ADAPTER._sdk, _ACTIVE_ADAPTER)
            return _list_from_sdk(_get_sdk(sdk_type))
        except Exception as exc:
            if isinstance(exc, CameraError):
                raise
            raise CameraError(f"Unable to discover Thorlabs cameras: {exc}") from exc


class ThorlabsCamera:
    """A single CS165CU using raw one-frame software triggering."""

    def __init__(self) -> None:
        self._sdk: Any | None = None
        self._camera: Any | None = None
        self.settings: CameraSettings | None = None

    def open(self, serial: str) -> CameraSettings:
        global _ACTIVE_ADAPTER
        if not serial or not serial.strip():
            raise ValueError("A camera serial number is required")
        sdk_type, operation_mode = _sdk_types()
        with _SDK_LOCK:
            if self._camera is not None:
                raise CameraError("Camera is already open")
            if _ACTIVE_ADAPTER is not None:
                raise CameraError("Another CS165CU session is already open")
            try:
                self._sdk = _get_sdk(sdk_type)
                # Native device discovery must precede opening a typed serial too;
                # otherwise a fresh SDK can report error 1004 / serial not found.
                available = self._sdk.discover_available_cameras()
                if serial.strip() not in available:
                    raise CameraError(f"Camera {serial.strip()} was not found. Check its connection and search devices again.")
                self._camera = self._sdk.open_camera(serial.strip())
                camera = self._camera
                model = str(camera.model)
                actual_serial = str(camera.serial_number)
                if actual_serial != serial.strip():
                    raise CameraError(
                        f"Requested camera {serial!r}, but SDK opened {actual_serial!r}"
                    )
                if not _is_cs165cu(model):
                    raise CameraError(
                        f"Camera {actual_serial} reports model {model!r}; CS165CU is required"
                    )
                if not camera.get_is_operation_mode_supported(
                    operation_mode.SOFTWARE_TRIGGERED
                ):
                    raise CameraError("CS165CU does not support software-triggered capture")

                camera.operation_mode = operation_mode.SOFTWARE_TRIGGERED
                camera.frames_per_trigger_zero_for_unlimited = 1
                # The camera can retain a previously selected hardware ROI/binning.
                camera.binx = 1
                camera.biny = 1
                camera.roi = (
                    0,
                    0,
                    int(camera.sensor_width_pixels) - 1,
                    int(camera.sensor_height_pixels) - 1,
                )
                settings = self._set_controls_unarmed(50.0, 0.0)
                camera.arm(2)
                self.settings = settings
                _ACTIVE_ADAPTER = self
                return settings
            except Exception as exc:
                self.close()
                if isinstance(exc, (CameraError, ValueError)):
                    raise
                raise CameraError(f"Unable to open CS165CU {serial}: {exc}") from exc

    def _set_controls_unarmed(
        self, exposure_ms: float, gain_db: float
    ) -> CameraSettings:
        camera = self._require_camera()
        if not math.isfinite(exposure_ms) or exposure_ms <= 0:
            raise ValueError("Exposure must be a positive finite number of milliseconds")
        if not math.isfinite(gain_db) or gain_db < 0:
            raise ValueError("Gain must be a nonnegative finite number of dB")

        exposure_us = round(exposure_ms * 1000)
        exposure_range = camera.exposure_time_range_us
        if not exposure_range.min <= exposure_us <= exposure_range.max:
            raise CameraError(
                f"Exposure {exposure_ms:g} ms is outside the camera range "
                f"{exposure_range.min / 1000:g}–{exposure_range.max / 1000:g} ms"
            )
        gain_range = camera.gain_range
        if gain_range.max == 0:
            if gain_db != 0:
                raise CameraError("This CS165CU does not support adjustable gain")
            actual_gain_db = 0.0
        else:
            gain_index = int(camera.convert_decibels_to_gain(gain_db))
            if not gain_range.min <= gain_index <= gain_range.max:
                raise CameraError(f"Gain {gain_db:g} dB is outside camera range")
            camera.gain = gain_index
            actual_gain_db = float(camera.convert_gain_to_decibels(camera.gain))

        camera.exposure_time_us = exposure_us
        actual_exposure_ms = float(camera.exposure_time_us) / 1000.0
        bit_depth = int(camera.bit_depth)
        if not 1 <= bit_depth <= 16:
            raise CameraError(f"Unsupported camera bit depth: {bit_depth}")
        width, height = int(camera.image_width_pixels), int(camera.image_height_pixels)
        if width <= 0 or height <= 0:
            raise CameraError(f"Invalid camera image size: {width}×{height}")
        return CameraSettings(
            serial=str(camera.serial_number),
            model=str(camera.model),
            width=width,
            height=height,
            bit_depth=bit_depth,
            exposure_ms=actual_exposure_ms,
            gain_db=actual_gain_db,
        )

    def read_controls(self) -> CameraControls:
        """Read values and supported ranges without disarming the camera."""
        with _SDK_LOCK:
            camera = self._require_camera()
            exposure_range = camera.exposure_time_range_us
            gain_range = camera.gain_range
            supported = gain_range.max != 0
            self.settings = replace(
                self.settings, exposure_ms=float(camera.exposure_time_us) / 1000.0,
                gain_db=float(camera.convert_gain_to_decibels(camera.gain)) if supported else 0.0,
            )
            return CameraControls(
                self.settings, exposure_range.min / 1000.0, exposure_range.max / 1000.0,
                float(camera.convert_gain_to_decibels(gain_range.min)) if supported else 0.0,
                float(camera.convert_gain_to_decibels(gain_range.max)) if supported else 0.0,
                supported,
            )

    def configure(self, exposure_ms: float, gain_db: float) -> CameraSettings:
        with _SDK_LOCK:
            camera = self._require_camera()
            try:
                camera.disarm()
                settings = self._set_controls_unarmed(
                    float(exposure_ms), float(gain_db)
                )
                camera.arm(2)  # clears any queued frames from the prior settings
                self.settings = settings
                return settings
            except Exception as exc:
                self.close()
                if isinstance(exc, (CameraError, ValueError)):
                    raise
                raise CameraError(f"Unable to configure CS165CU: {exc}") from exc

    def capture(self, timeout_seconds: float = 5.0) -> Frame:
        with _SDK_LOCK:
            camera = self._require_camera()
            settings = self.settings
            if settings is None:
                raise CameraError("Camera is not configured")
            if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
                raise ValueError("Capture timeout must be positive and finite")
            # A supported long exposure must not exceed its own acquisition timeout.
            wait_seconds = max(timeout_seconds, settings.exposure_ms / 1000.0 + 1.0)
            camera.image_poll_timeout_ms = max(1, int(math.ceil(wait_seconds * 1000)))
            try:
                camera.issue_software_trigger()
                received = camera.get_pending_frame_or_null()
                if received is None:
                    # A late frame must not become the next Z position's frame.
                    camera.disarm()
                    camera.arm(2)
                    raise TimeoutError(f"CS165CU produced no image in {wait_seconds:g} s")
                pixels = np.asarray(received.image_buffer)
                if pixels.dtype != np.dtype("uint16"):
                    raise CameraError(
                        f"Expected raw uint16 camera pixels; received {pixels.dtype}"
                    )
                if pixels.shape != (settings.height, settings.width):
                    raise CameraError(
                        f"Expected raw image {(settings.height, settings.width)}, "
                        f"received {pixels.shape}"
                    )
                if pixels.size and int(pixels.max()) >= (1 << settings.bit_depth):
                    raise CameraError(
                        "Raw camera value exceeds the reported ADC bit depth"
                    )
                # SDK image_buffer storage is reused on the next poll/disarm.
                copied = pixels.copy()
                return Frame(
                    pixels=copied,
                    captured_at=datetime.now(timezone.utc),
                    settings=settings,
                )
            except (CameraError, TimeoutError, ValueError):
                raise
            except Exception as exc:
                raise CameraError(f"CS165CU capture failed: {exc}") from exc

    def _require_camera(self) -> Any:
        if self._camera is None:
            raise CameraError("CS165CU is not open")
        return self._camera

    def close(self) -> None:
        global _ACTIVE_ADAPTER
        with _SDK_LOCK:
            camera = self._camera
            self._camera = None
            self._sdk = None
            self.settings = None
            if _ACTIVE_ADAPTER is self:
                _ACTIVE_ADAPTER = None
            if camera is not None:
                try:
                    if camera.is_armed:
                        camera.disarm()
                finally:
                    camera.dispose()


class SimulatedCamera:
    """Synthetic 10-bit Bayer-like beam, background, and Z-dependent contrast."""

    def __init__(self, seed: int = 1) -> None:
        self.settings: CameraSettings | None = None
        self._rng = np.random.default_rng(seed)
        self._illuminated = True
        self._z_mm = 25.0
        self._width = 640
        self._height = 480
        yy, xx = np.indices((self._height, self._width), dtype=np.float32)
        self._radius2 = (
            (xx - (self._width - 1) / 2) ** 2
            + (yy - (self._height - 1) / 2) ** 2
        )

    def open(self, serial: str = SIMULATED_SERIAL) -> CameraSettings:
        if serial != SIMULATED_SERIAL:
            raise CameraError(
                f"Simulated camera serial is {SIMULATED_SERIAL}, received {serial!r}"
            )
        if self.settings is not None:
            raise CameraError("Simulated camera is already open")
        self.settings = CameraSettings(
            serial=SIMULATED_SERIAL,
            model="CS165CU (simulated)",
            width=self._width,
            height=self._height,
            bit_depth=10,
            exposure_ms=50.0,
            gain_db=0.0,
        )
        return self.settings

    def read_controls(self) -> CameraControls:
        return CameraControls(self._require_settings(), 0.001, 100000.0, 0.0, 24.0, True)

    def configure(self, exposure_ms: float, gain_db: float) -> CameraSettings:
        settings = self._require_settings()
        if not math.isfinite(exposure_ms) or exposure_ms <= 0:
            raise ValueError("Exposure must be positive and finite")
        if not math.isfinite(gain_db) or gain_db < 0 or gain_db > 24:
            raise ValueError("Simulated gain must be between 0 and 24 dB")
        self.settings = CameraSettings(
            serial=settings.serial,
            model=settings.model,
            width=settings.width,
            height=settings.height,
            bit_depth=settings.bit_depth,
            exposure_ms=float(exposure_ms),
            gain_db=float(gain_db),
        )
        return self.settings

    def set_illumination(self, illuminated: bool) -> None:
        self._illuminated = bool(illuminated)

    def set_z(self, position_mm: float) -> None:
        if not math.isfinite(position_mm):
            raise ValueError("Simulated Z must be finite")
        self._z_mm = float(position_mm)

    def capture(self, timeout_seconds: float = 5.0) -> Frame:
        settings = self._require_settings()
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("Capture timeout must be positive and finite")
        signal = np.full((self._height, self._width), 55.0, dtype=np.float32)
        if self._illuminated:
            u = (self._z_mm - 25.0) / 4.0
            oa_factor = 1.0 - 0.16 / (1.0 + u * u)
            width = 29.0 * (1.0 + 0.22 * u / (1.0 + u * u))
            flux = 2.0e6 * oa_factor
            signal += (flux / (2.0 * math.pi * width * width)) * np.exp(
                -self._radius2 / (2.0 * width * width)
            )
        gain = 10.0 ** (settings.gain_db / 20.0)
        signal *= (settings.exposure_ms / 50.0) * gain
        noise = self._rng.normal(0.0, np.sqrt(np.maximum(signal, 1.0)))
        pixels = np.clip(np.rint(signal + noise), 0, 1023).astype(np.uint16)
        return Frame(
            pixels=pixels,
            captured_at=datetime.now(timezone.utc),
            settings=settings,
        )

    def _require_settings(self) -> CameraSettings:
        if self.settings is None:
            raise CameraError("Simulated camera is not open")
        return self.settings

    def close(self) -> None:
        self.settings = None
