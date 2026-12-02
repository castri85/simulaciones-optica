"""MTS50-Z8 linear stage through Thorlabs XA, plus a hardware-free simulator.

The XA library is loaded only when a real device is discovered or opened.  The
controller's connected-product parameters supply the distance conversion and
travel limits; this module never programs velocity, acceleration or backlash.
"""

from __future__ import annotations

import ctypes as ct
import logging
import math
import os
import struct
import threading
import time
from pathlib import Path

from .models import StageDescriptor, StageStatus


_LOGGER = logging.getLogger(__name__)


TRAVEL_MIN_MM = 0.0
TRAVEL_MAX_MM = 50.0
_POLL_SECONDS = 0.1

# Values below are taken from the installed tlmc_xa_native_api.h, not from the
# legacy Z-scan scripts' hard-coded encoder-counts-per-millimetre factor.
_SUCCESS = 0
_ALREADY_STARTED = 7
_KDC101_DEVICE_TYPE = 8
_OPERATING_MODE_DEFAULT = 0x00000100
_ENABLED = 0x01
_MOVE_ABSOLUTE = 0
_STOP_IMMEDIATE = 1
_STOP_PROFILED = 2
_SCALE_DISTANCE = 1
_UNIT_MILLIMETRES = 1
_MOVEMENT_LINEAR = 1
_NO_WAIT = 0

_MOVING_BITS = 0x00000010 | 0x00000020 | 0x00000040 | 0x00000080 | 0x00000200
_HOMED_BIT = 0x00000400
_FAULT_BITS = (
    0x00004000  # position error
    | 0x00008000  # instrument error
    | 0x00010000  # interlock
    | 0x00020000  # overtemperature
    | 0x00040000  # bus voltage fault
    | 0x00080000  # commutation error
    | 0x01000000  # overload
    | 0x02000000  # encoder fault
    | 0x04000000  # overcurrent
    | 0x08000000  # bus current fault
    | 0x40000000  # general error
)

# Keep the manufacturer's universal bits: digital inputs and enabled/power bits
# are informational, never faults. Preserve real interlock/temperature checks.
_STATUS_NAMES = {
    0x1: "clockwise hard limit", 0x2: "counterclockwise hard limit",
    0x4: "clockwise soft limit", 0x8: "counterclockwise soft limit",
    0x10: "moving clockwise", 0x20: "moving counterclockwise",
    0x40: "jogging clockwise", 0x80: "jogging counterclockwise",
    0x200: "homing", 0x800: "initializing",
    0x4000: "position error", 0x8000: "instrument error",
    0x10000: "interlock", 0x20000: "overtemperature",
    0x40000: "bus voltage fault", 0x80000: "commutation error",
    0x1000000: "overload", 0x2000000: "encoder fault",
    0x4000000: "overcurrent", 0x8000000: "bus current fault",
    0x40000000: "general error",
}


def _status_details(bits: int) -> str:
    names = [name for bit, name in _STATUS_NAMES.items() if bits & bit]
    return f"{', '.join(names) or 'stationary'}; status bits 0x{bits:08X}"


def _motion_blocked(operation: str, status: StageStatus) -> RuntimeError:
    return RuntimeError(
        f"Cannot {operation}: motor controller reports {status.details}. "
        "Press STOP and reconnect. If STOP times out or homing remains set, "
        "close other controller applications, check the stage connection and "
        "restart the controller before reconnecting."
    )


_RESULT_NAMES = {
    1: "function not supported",
    2: "device not found",
    3: "device not supported",
    4: "timeout",
    5: "failure",
    6: "insufficient firmware",
    7: "already started",
    8: "startup required",
    11: "invalid handle",
    12: "invalid argument",
    14: "parameter load error",
    15: "transport error",
    16: "transport closed",
    23: "connected product not supported",
    25: "connected product not set",
    27: "connected product unknown",
}


class XaError(RuntimeError):
    """An XA API call returned a failure result."""

    def __init__(self, operation: str, code: int) -> None:
        self.operation = operation
        self.code = code
        super().__init__(
            f"{operation} failed (XA {code}: {_RESULT_NAMES.get(code, 'unknown error')})."
        )


class _DeviceInfo(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ("deviceFamily", ct.c_uint8),
        ("deviceType", ct.c_uint32),
        ("partNumber", ct.c_char * 8),
        ("device", ct.c_char * 64),
        ("transport", ct.c_char * 128),
        ("parentDevice", ct.c_char * 64),
        ("deviceTypeDescription", ct.c_char * 256),
    ]


class _ProductInfo(ct.Structure):
    _pack_ = 1
    _fields_ = [
        ("productName", ct.c_char * 64),
        ("partNumber", ct.c_char * 16),
        ("axisType", ct.c_uint16),
        ("movementType", ct.c_uint16),
        ("unitType", ct.c_uint16),
        ("distanceScaleFactor", ct.c_double),
        ("velocityScaleFactor", ct.c_double),
        ("accelerationScaleFactor", ct.c_double),
        ("minPosition", ct.c_double),
        ("maxPosition", ct.c_double),
        ("maxVelocity", ct.c_double),
        ("maxAcceleration", ct.c_double),
    ]


def _decode(value: bytes) -> str:
    return value.split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()


def _check(code: int, operation: str) -> None:
    if int(code) != _SUCCESS:
        raise XaError(operation, int(code))


class _XaSdk:
    """Minimal ctypes binding for the calls used by this linear stage."""

    _lifecycle_lock = threading.RLock()
    _active_instances = 0
    _owns_startup = False

    def _command(self, name: str, *arguments):
        """Record requests before native calls, including failed/time-out replies."""
        values = [getattr(value, "value", value) for value in arguments]
        _LOGGER.info("Native request %s arguments=%r", name, values)
        try:
            result = getattr(self._dll, name)(*arguments)
        except BaseException:
            _LOGGER.exception("Native call raised: %s", name)
            raise
        _LOGGER.info("Native reply %s result=%s", name, result)
        return result

    def __init__(self, dll_path: str | os.PathLike[str] | None = None) -> None:
        if os.name != "nt":
            raise OSError("Thorlabs XA requires Windows.")
        bits = struct.calcsize("P") * 8
        architecture = "x64" if bits == 64 else "Win32"
        default = (
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
            / "Thorlabs XA"
            / "SDK"
            / "Native (C, C++)"
            / "Libraries"
            / architecture
            / "tlmc_xa_native.dll"
        )
        candidate = dll_path or os.environ.get("THORLABS_XA_DLL_PATH") or default
        self._dll = ct.WinDLL(str(candidate))
        self._lock = threading.RLock()
        self._started = False
        self._signatures()
        with self._lifecycle_lock:
            if self._active_instances == 0:
                code = int(self._command("TLMC_Startup", None))
                if code not in (_SUCCESS, _ALREADY_STARTED):
                    raise XaError("TLMC_Startup", code)
                type(self)._owns_startup = code == _SUCCESS
            type(self)._active_instances += 1
            self._started = True

    def _signatures(self) -> None:
        dll = self._dll
        result = ct.c_uint16
        signatures = {
            "TLMC_Startup": ([ct.c_char_p], result),
            "TLMC_Shutdown": ([], result),
            "TLMC_GetDeviceListItemCount": ([ct.POINTER(ct.c_uint16)], result),
            "TLMC_GetDeviceListItems": (
                [ct.c_uint16, ct.c_uint16, ct.POINTER(_DeviceInfo), ct.POINTER(ct.c_uint16)],
                result,
            ),
            "TLMC_Open": (
                [ct.c_char_p, ct.c_char_p, ct.c_uint32, ct.POINTER(ct.c_uint32)],
                result,
            ),
            "TLMC_Close": ([ct.c_uint32], result),
            "TLMC_LoadParams": ([ct.c_uint32], result),
            "TLMC_GetConnectedProductInfo": (
                [ct.c_uint32, ct.POINTER(_ProductInfo)],
                result,
            ),
            "TLMC_SetEnableState": ([ct.c_uint32, ct.c_uint8, ct.c_longlong], result),
            "TLMC_Home": ([ct.c_uint32, ct.c_longlong], result),
            "TLMC_Move": ([ct.c_uint32, ct.c_uint8, ct.c_int32, ct.c_longlong], result),
            "TLMC_Stop": ([ct.c_uint32, ct.c_uint8, ct.c_longlong], result),
            "TLMC_GetPositionCounter": (
                [ct.c_uint32, ct.POINTER(ct.c_int32), ct.c_longlong],
                result,
            ),
            "TLMC_GetUniversalStatusBits": (
                [ct.c_uint32, ct.POINTER(ct.c_uint32), ct.c_longlong],
                result,
            ),
            "TLMC_ConvertFromPhysicalToDevice": (
                [
                    ct.c_uint32,
                    ct.c_uint16,
                    ct.c_uint16,
                    ct.c_double,
                    ct.POINTER(ct.c_int64),
                ],
                result,
            ),
            "TLMC_ConvertFromDeviceToPhysical": (
                [
                    ct.c_uint32,
                    ct.c_uint16,
                    ct.c_int64,
                    ct.POINTER(ct.c_double),
                    ct.POINTER(ct.c_uint16),
                ],
                result,
            ),
        }
        for name, (argtypes, restype) in signatures.items():
            function = getattr(dll, name)
            function.argtypes = argtypes
            function.restype = restype

    def list_kdc101(self) -> list[_DeviceInfo]:
        with self._lock:
            count = ct.c_uint16()
            _check(
                self._dll.TLMC_GetDeviceListItemCount(ct.byref(count)),
                "TLMC_GetDeviceListItemCount",
            )
            if not count.value:
                return []
            devices = (_DeviceInfo * count.value)()
            copied = ct.c_uint16()
            _check(
                self._dll.TLMC_GetDeviceListItems(
                    0, count.value, devices, ct.byref(copied)
                ),
                "TLMC_GetDeviceListItems",
            )
            return [
                info
                for info in devices[: copied.value]
                if info.deviceType == _KDC101_DEVICE_TYPE
                and not _decode(info.parentDevice)
            ]

    def open(self, info: _DeviceInfo) -> tuple[int, _ProductInfo]:
        with self._lock:
            handle = ct.c_uint32()
            _check(
                self._command("TLMC_Open",
                    _decode(info.device).encode("utf-8"),
                    info.transport.split(b"\x00", 1)[0] or None,
                    _OPERATING_MODE_DEFAULT,
                    ct.byref(handle),
                ),
                "TLMC_Open",
            )
            try:
                _check(self._command("TLMC_LoadParams", handle), "TLMC_LoadParams")
                product = _ProductInfo()
                _check(
                    self._dll.TLMC_GetConnectedProductInfo(handle, ct.byref(product)),
                    "TLMC_GetConnectedProductInfo",
                )
                name = _decode(product.productName)
                part = _decode(product.partNumber)
                product_ids = {
                    "".join(ch for ch in value.upper() if ch.isalnum())
                    for value in (name, part)
                }
                if "MTS50Z8" not in product_ids:
                    raise RuntimeError(
                        f"KDC101 reports connected product {name or part or '(unset)'!r}; "
                        "MTS50-Z8 is required."
                    )
                if product.movementType != _MOVEMENT_LINEAR:
                    raise RuntimeError("Connected product is not configured as a linear stage.")
                if product.unitType != _UNIT_MILLIMETRES:
                    raise RuntimeError("Connected product distance unit is not millimetres.")
                if not (
                    math.isfinite(product.minPosition)
                    and math.isfinite(product.maxPosition)
                    and product.minPosition < product.maxPosition
                ):
                    raise RuntimeError("KDC101 reports invalid MTS50-Z8 travel limits.")
                _check(
                    self._command("TLMC_SetEnableState", handle, _ENABLED, 5000),
                    "TLMC_SetEnableState",
                )
                return int(handle.value), product
            except BaseException:
                self._command("TLMC_Close", handle)
                raise

    def close_device(self, handle: int) -> None:
        with self._lock:
            _check(self._command("TLMC_Close", handle), "TLMC_Close")

    def home_start(self, handle: int) -> None:
        with self._lock:
            _check(self._command("TLMC_Home", handle, _NO_WAIT), "TLMC_Home")

    def move_start(self, handle: int, position_mm: float) -> None:
        with self._lock:
            _LOGGER.info("Absolute move requested: handle=%s target_mm=%.9f", handle, position_mm)
            counts = ct.c_int64()
            _check(
                self._dll.TLMC_ConvertFromPhysicalToDevice(
                    handle,
                    _SCALE_DISTANCE,
                    _UNIT_MILLIMETRES,
                    position_mm,
                    ct.byref(counts),
                ),
                "TLMC_ConvertFromPhysicalToDevice",
            )
            if not -(2**31) <= counts.value < 2**31:
                raise OverflowError("Converted MTS50-Z8 target does not fit int32.")
            _check(
                self._command("TLMC_Move", handle, _MOVE_ABSOLUTE, counts.value, _NO_WAIT),
                "TLMC_Move",
            )

    def stop(self, handle: int, *, immediate: bool) -> None:
        mode = _STOP_IMMEDIATE if immediate else _STOP_PROFILED
        with self._lock:
            _check(self._command("TLMC_Stop", handle, mode, 5000), "TLMC_Stop")

    def read_status(self, handle: int) -> tuple[float, int]:
        with self._lock:
            bits = ct.c_uint32()
            raw = ct.c_int32()
            _check(
                self._dll.TLMC_GetUniversalStatusBits(handle, ct.byref(bits), 1000),
                "TLMC_GetUniversalStatusBits",
            )
            _check(
                self._dll.TLMC_GetPositionCounter(handle, ct.byref(raw), 1000),
                "TLMC_GetPositionCounter",
            )
            physical = ct.c_double()
            unit = ct.c_uint16()
            _check(
                self._dll.TLMC_ConvertFromDeviceToPhysical(
                    handle,
                    _SCALE_DISTANCE,
                    raw.value,
                    ct.byref(physical),
                    ct.byref(unit),
                ),
                "TLMC_ConvertFromDeviceToPhysical",
            )
            if unit.value != _UNIT_MILLIMETRES:
                raise RuntimeError("KDC101 returned a position in units other than millimetres.")
            # Record only changes so idle polling cannot flood the diagnostic log.
            previous = getattr(self, "_last_logged_status", {})
            state = (raw.value, bits.value)
            if previous.get(handle) != state:
                _LOGGER.info("Stage status: handle=%s position_mm=%.9f raw=%s bits=0x%08X details=%s",
                             handle, physical.value, raw.value, bits.value, _status_details(bits.value))
                previous[handle] = state
                self._last_logged_status = previous
            return float(physical.value), int(bits.value)

    def shutdown(self) -> None:
        with self._lock, self._lifecycle_lock:
            if not self._started:
                return
            self._started = False
            type(self)._active_instances -= 1
            if self._active_instances == 0 and self._owns_startup:
                type(self)._owns_startup = False
                _check(self._command("TLMC_Shutdown"), "TLMC_Shutdown")


def discover_xa_stages() -> list[StageDescriptor]:
    """List KDC101 controllers; the attached stage is verified by ``open``.

    Discovery reads the XA device list but does not open, enable, home or move
    the controller.  An unavailable XA installation raises ``OSError``.
    """

    sdk = _XaSdk()
    try:
        return [
            StageDescriptor(
                serial=_decode(info.device), model="KDC101 (stage to verify)"
            )
            for info in sdk.list_kdc101()
        ]
    finally:
        sdk.shutdown()


def _validate_target(position_mm: float, lower: float, upper: float) -> float:
    position = float(position_mm)
    if not math.isfinite(position):
        raise ValueError("Z position must be a finite number of millimetres.")
    if not lower <= position <= upper:
        raise ValueError(f"Z position must be within {lower:g}–{upper:g} mm.")
    return position


class XaLinearStage:
    """KDC101 with MTS50-Z8; movement requires homing in this connection."""

    def __init__(self) -> None:
        self._sdk: _XaSdk | None = None
        self._handle: int | None = None
        self._serial = ""
        self._lower_mm = TRAVEL_MIN_MM
        self._upper_mm = TRAVEL_MAX_MM
        self._homed_this_session = False
        self._motion_lock = threading.Lock()
        self._stop_requested = threading.Event()
        self._motion_active = False
        self._stop_failed = False

    def _require_open(self) -> tuple[_XaSdk, int]:
        if self._sdk is None or self._handle is None:
            raise RuntimeError("Connect the motor controller/MTS50-Z8 first.")
        return self._sdk, self._handle

    def open(self, serial: str) -> StageStatus:
        with self._motion_lock:
            if self._sdk is not None:
                raise RuntimeError("Close the connected stage before opening another.")
            sdk = _XaSdk()
            try:
                device = next(
                    (info for info in sdk.list_kdc101() if _decode(info.device) == serial),
                    None,
                )
                if device is None:
                    raise LookupError(f"KDC101 serial {serial!r} was not found.")
                handle, product = sdk.open(device)
                self._sdk = sdk
                self._handle = handle
                self._serial = serial
                self._lower_mm = max(TRAVEL_MIN_MM, product.minPosition)
                self._upper_mm = min(TRAVEL_MAX_MM, product.maxPosition)
                self._homed_this_session = False
                self._stop_requested.clear()
                if self._lower_mm >= self._upper_mm:
                    raise RuntimeError("No safe overlap with the MTS50-Z8 0–50 mm travel.")
                return self.status()
            except BaseException:
                handle_to_close = self._handle
                self._handle = None
                self._sdk = None
                self._serial = ""
                try:
                    if handle_to_close is not None:
                        sdk.close_device(handle_to_close)
                finally:
                    sdk.shutdown()
                raise

    def status(self) -> StageStatus:
        sdk, handle = self._require_open()
        position, bits = sdk.read_status(handle)
        faulted = bool(bits & _FAULT_BITS) or not math.isfinite(position)
        if faulted:
            self._homed_this_session = False
        return StageStatus(
            serial=self._serial,
            position_mm=position,
            homed=bool(bits & _HOMED_BIT) and self._homed_this_session,
            moving=bool(bits & _MOVING_BITS),
            faulted=faulted,
            status_bits=bits,
            details=_status_details(bits),
        )

    def _check_interruption(
        self, cancel_event: threading.Event | None, *, operation: str
    ) -> None:
        if self._stop_requested.is_set() or (
            cancel_event is not None and cancel_event.is_set()
        ):
            self.stop(immediate=True)
            raise InterruptedError(f"MTS50-Z8 {operation} was cancelled.")

    def home(
        self,
        timeout_seconds: float = 120,
        cancel_event: threading.Event | None = None,
    ) -> StageStatus:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("Homing timeout must be positive and finite.")
        with self._motion_lock:
            sdk, handle = self._require_open()
            self._stop_requested.clear()
            self._homed_this_session = False
            self._check_interruption(cancel_event, operation="homing")
            initial = self.status()
            if initial.faulted or initial.moving:
                raise _motion_blocked("home", initial)
            self._motion_active = True
            try:
                sdk.home_start(handle)
                deadline = time.monotonic() + timeout_seconds
                started_at = time.monotonic()
                stable_reads = 0
                while time.monotonic() < deadline:
                    self._check_interruption(cancel_event, operation="homing")
                    current = self.status()
                    if current.faulted:
                        self.stop(immediate=True)
                        raise RuntimeError("Motor controller reported a fault during homing.")
                    if (
                        time.monotonic() - started_at >= 0.25
                        and not current.moving
                        and sdk.read_status(handle)[1] & _HOMED_BIT
                    ):
                        stable_reads += 1
                        if stable_reads >= 3:
                            self._homed_this_session = True
                            return self.status()
                    else:
                        stable_reads = 0
                    time.sleep(_POLL_SECONDS)
                self.stop(immediate=False)
                raise TimeoutError("MTS50-Z8 homing did not finish before the timeout.")
            finally:
                self._motion_active = False

    def move_to(
        self,
        position_mm: float,
        timeout_seconds: float = 60,
        tolerance_mm: float = 0.005,
        cancel_event: threading.Event | None = None,
    ) -> StageStatus:
        target = _validate_target(position_mm, self._lower_mm, self._upper_mm)
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("Move timeout must be positive and finite.")
        if not math.isfinite(tolerance_mm) or tolerance_mm <= 0:
            raise ValueError("Position tolerance must be positive and finite.")
        with self._motion_lock:
            sdk, handle = self._require_open()
            self._stop_requested.clear()
            self._check_interruption(cancel_event, operation="movement")
            initial = self.status()
            if initial.faulted or initial.moving:
                raise _motion_blocked("move", initial)
            if not initial.homed:
                raise RuntimeError("Home the MTS50-Z8 in this session before moving.")
            self._motion_active = True
            try:
                sdk.move_start(handle, target)
                deadline = time.monotonic() + timeout_seconds
                stable_reads = 0
                saw_motion = False
                while time.monotonic() < deadline:
                    self._check_interruption(cancel_event, operation="movement")
                    current = self.status()
                    if current.faulted:
                        self.stop(immediate=True)
                        raise RuntimeError("Motor controller reported a fault during movement.")
                    if not current.homed:
                        self.stop(immediate=True)
                        raise RuntimeError("Motor controller lost the homed state during movement.")
                    saw_motion = saw_motion or current.moving
                    if not current.moving and abs(current.position_mm - target) <= tolerance_mm:
                        stable_reads += 1
                        if stable_reads >= 3:
                            return current
                    elif saw_motion and not current.moving and stable_reads == 0 and (
                        current.position_mm <= self._lower_mm
                        or current.position_mm >= self._upper_mm
                    ):
                        self.stop(immediate=True)
                        raise RuntimeError("MTS50-Z8 stopped at a travel limit before target.")
                    else:
                        stable_reads = 0
                    time.sleep(_POLL_SECONDS)
                self.stop(immediate=False)
                raise TimeoutError(f"MTS50-Z8 did not reach {target:.4f} mm in time.")
            finally:
                self._motion_active = False

    def stop(self, immediate: bool = True) -> None:
        sdk, handle = self._require_open()
        self._stop_requested.set()
        if immediate:
            self._homed_this_session = False
        try:
            sdk.stop(handle, immediate=immediate)
        except Exception:
            self._stop_failed = True
            raise
        else:
            self._stop_failed = False

    def close(self) -> None:
        """Release ownership even when reading status or stopping fails.

        A pending homing flag may belong to an earlier failed connection. Stop
        reported motion before closing, but never let its timeout skip Close or
        Shutdown. A previously failed STOP is not sent a second time.
        """
        self._stop_requested.set()
        errors = []
        sdk, handle = self._sdk, self._handle
        if sdk is None:
            return
        try:
            should_stop = self._motion_active
            if handle is not None and not self._stop_failed:
                try:
                    should_stop = should_stop or bool(sdk.read_status(handle)[1] & _MOVING_BITS)
                except Exception:
                    # An unavailable status cannot confirm that motion stopped.
                    should_stop = True
                if should_stop:
                    try:
                        self.stop(immediate=True)
                    except Exception as exc:
                        errors.append(f"Stop could not be confirmed: {exc}")
        finally:
            with self._motion_lock:
                self._sdk = None
                self._handle = None
                self._serial = ""
                self._homed_this_session = False
                self._motion_active = False
                try:
                    if handle is not None:
                        sdk.close_device(handle)
                except Exception as exc:
                    errors.append(f"Close failed: {exc}")
                finally:
                    try:
                        sdk.shutdown()
                    except Exception as exc:
                        errors.append(f"Shutdown failed: {exc}")
        if errors:
            raise RuntimeError("; ".join(errors))


class SimulatedStage:
    """Small deterministic stage for validating the UI without hardware."""

    def __init__(self, *, speed_mm_per_second: float = 50.0) -> None:
        if not math.isfinite(speed_mm_per_second) or speed_mm_per_second <= 0:
            raise ValueError("Simulation speed must be positive and finite.")
        self._speed = speed_mm_per_second
        self._serial = ""
        self._position = 0.0
        self._homed = False
        self._moving = False
        self._lock = threading.RLock()
        self._motion_lock = threading.Lock()
        self._stop_requested = threading.Event()

    def _status_unlocked(self) -> StageStatus:
        if not self._serial:
            raise RuntimeError("Open the simulated stage first.")
        return StageStatus(
            serial=self._serial,
            position_mm=self._position,
            homed=self._homed,
            moving=self._moving,
            faulted=False,
        )

    def open(self, serial: str = "SIM-KDC101-001") -> StageStatus:
        with self._motion_lock, self._lock:
            if self._serial:
                raise RuntimeError("Close the simulated stage before reopening.")
            self._serial = serial
            self._position = 0.0
            self._homed = False
            self._moving = False
            self._stop_requested.clear()
            return self._status_unlocked()

    def status(self) -> StageStatus:
        with self._lock:
            return self._status_unlocked()

    def _travel(
        self,
        target: float,
        timeout_seconds: float,
        cancel_event: threading.Event | None,
    ) -> StageStatus:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("Motion timeout must be positive and finite.")
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("Simulated MTS50-Z8 motion was cancelled.")
        with self._motion_lock:
            with self._lock:
                self._status_unlocked()
                self._stop_requested.clear()
                self._moving = True
                start = self._position
            distance = abs(target - start)
            duration = distance / self._speed
            begin = time.monotonic()
            try:
                while True:
                    if self._stop_requested.is_set() or (
                        cancel_event is not None and cancel_event.is_set()
                    ):
                        self.stop(immediate=True)
                        raise InterruptedError("Simulated MTS50-Z8 motion was cancelled.")
                    elapsed = time.monotonic() - begin
                    if elapsed >= timeout_seconds:
                        self.stop(immediate=False)
                        raise TimeoutError("Simulated MTS50-Z8 motion timed out.")
                    fraction = min(elapsed / duration, 1.0) if duration else 1.0
                    with self._lock:
                        self._position = start + (target - start) * fraction
                    if fraction >= 1.0:
                        with self._lock:
                            self._position = target
                            self._moving = False
                        return self.status()
                    time.sleep(min(_POLL_SECONDS, max(0.001, duration - elapsed)))
            finally:
                with self._lock:
                    self._moving = False

    def home(
        self,
        timeout_seconds: float = 120,
        cancel_event: threading.Event | None = None,
    ) -> StageStatus:
        with self._lock:
            self._status_unlocked()
            self._homed = False
        self._travel(0.0, timeout_seconds, cancel_event)
        with self._lock:
            self._homed = True
            return self._status_unlocked()

    def move_to(
        self,
        position_mm: float,
        timeout_seconds: float = 60,
        tolerance_mm: float = 0.005,
        cancel_event: threading.Event | None = None,
    ) -> StageStatus:
        target = _validate_target(position_mm, TRAVEL_MIN_MM, TRAVEL_MAX_MM)
        if not math.isfinite(tolerance_mm) or tolerance_mm <= 0:
            raise ValueError("Position tolerance must be positive and finite.")
        with self._lock:
            if not self._status_unlocked().homed:
                raise RuntimeError("Home the simulated MTS50-Z8 before moving.")
        self._travel(target, timeout_seconds, cancel_event)
        return self.status()

    def stop(self, immediate: bool = True) -> None:
        with self._lock:
            self._status_unlocked()
            self._stop_requested.set()
            if immediate:
                self._homed = False

    def close(self) -> None:
        self._stop_requested.set()
        with self._motion_lock, self._lock:
            self._serial = ""
            self._position = 0.0
            self._homed = False
            self._moving = False
